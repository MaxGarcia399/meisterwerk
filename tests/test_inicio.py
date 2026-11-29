"""Pruebas del Inicio: cartera (archivo, validación, posiciones), screener de compra y venta, tipo de cambio y rutas.
Correr desde esta carpeta:  python -I test_inicio.py   (no usa internet: las fuentes son de mentira)."""
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(AQUI, "..", "app"))
import cartera as CAR  # noqa: E402
import mw  # noqa: E402


def cartera_ejemplo():
    c = CAR.vacia()
    c["cuentas"] = [{"id": "c1", "nombre": "IBKR", "pais": "US", "tipo": "broker_extranjero", "moneda": "USD"}]
    c["operaciones"] = [
        {"fecha": "2026-05-21", "tipo": "venta", "cuenta": "c1", "ticker": "mu", "cantidad": 8, "precio": 410, "comision": 1, "moneda": "USD", "tc": 18.0},
        {"fecha": "2025-03-14", "tipo": "compra", "cuenta": "c1", "ticker": "MU", "cantidad": 20, "precio": 92.4, "comision": 1, "moneda": "USD", "tc": 20.0},
        {"fecha": "2026-06-30", "tipo": "dividendo", "cuenta": "c1", "ticker": "MU", "cantidad": 12, "precio": 0.5, "moneda": "USD", "tc": 18.5, "retencion_ext": 0.6},
    ]
    return c


class PreciosFalsos:
    def __init__(self, tabla):
        self.tabla = tabla

    def precio(self, t, *a, **k):
        if t not in self.tabla:
            raise mw.NoEncontrado("sin precio")
        return {"ticker": t, "precio": self.tabla[t], "moneda": "MXN", "hora": "", "fuente": "prueba"}  # DNUT de ejemplo lleva estados en MXN


class PruebaCartera(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="mwt-")
        self.addCleanup(shutil.rmtree, self.d, True)

    def test_normaliza_y_ordena(self):
        c = CAR.normalizar(cartera_ejemplo())
        self.assertEqual([o["tipo"] for o in c["operaciones"]], ["compra", "venta", "dividendo"])
        self.assertEqual(c["operaciones"][1]["ticker"], "MU")
        self.assertTrue(all(o["id"] for o in c["operaciones"]))

    def test_rechaza_datos_malos(self):
        for cambio, texto in (({"fecha": "2026-13-01"}, "calendario"), ({"cantidad": 0}, "mayor que cero"), ({"cuenta": "zz"}, "no existe"),
                              ({"tipo": "regalo"}, "compra, venta o dividendo"), ({"moneda": "dolar"}, "3 letras"), ({"precio": "abc"}, "número")):
            c = cartera_ejemplo()
            c["operaciones"][0].update(cambio)
            with self.assertRaises(CAR.ErrorCartera) as e:
                CAR.normalizar(c)
            self.assertIn(texto, e.exception.mensaje)
        c = cartera_ejemplo()
        c["perfil"]["residencia"] = "FR"
        with self.assertRaises(CAR.ErrorCartera):
            CAR.normalizar(c)

    def test_posiciones_costo_promedio(self):
        r = CAR.resumen(CAR.normalizar(cartera_ejemplo()))
        p = r["posiciones"][0]
        # compra: 20 × 92.40 + 1 = 1,849 → promedio 92.45; quedan 12 → costo 1,109.40; en pesos 1,849 × 20 × 12/20 = 22,188
        self.assertAlmostEqual(p["acciones"], 12)
        self.assertAlmostEqual(p["costo_promedio"], 92.45)
        self.assertAlmostEqual(p["costo_local"], 22188.0)
        v = r["ventas"][0]
        # venta: 8 × 410 − 1 = 3,279; costo 8 × 92.45 = 739.60 → ganancia 2,539.40; en pesos 3,279 × 18 − 739.60 × 20 = 44,230
        self.assertAlmostEqual(v["ganancia"], 2539.4)
        self.assertAlmostEqual(v["ganancia_local"], 44230.0)
        d = r["dividendos"][0]
        self.assertAlmostEqual(d["bruto"], 6.0)
        self.assertAlmostEqual(d["neto"], 5.4)
        self.assertAlmostEqual(d["neto_local"], 5.4 * 18.5)
        self.assertEqual(r["avisos"], [])
        self.assertEqual(CAR.tenencia(CAR.normalizar(cartera_ejemplo())), {"MU": 12.0})

    def test_avisa_si_vendes_de_mas(self):
        c = cartera_ejemplo()
        c["operaciones"][0]["cantidad"] = 50
        r = CAR.resumen(CAR.normalizar(c))
        self.assertEqual(len(r["avisos"]), 1)
        self.assertEqual(r["posiciones"], [])

    def test_archivo_versiones_y_sello(self):
        k = CAR.Cartera(self.d)
        self.assertEqual(k.leer()["operaciones"], [])
        self.assertEqual(k.sello(), "")
        k.guardar(cartera_ejemplo())
        s1 = k.sello()
        self.assertTrue(s1)
        with self.assertRaises(CAR.ErrorCartera) as e:
            k.guardar(cartera_ejemplo(), sello="otro")
        self.assertEqual(e.exception.status, 409)
        k.guardar(k.leer(), sello=s1)
        self.assertEqual(len(os.listdir(os.path.join(self.d, ".versiones", "_cartera"))), 1)
        self.assertEqual(len(k.leer()["operaciones"]), 3)
        # la biblioteca de análisis no confunde la cartera con un análisis ni con una carpeta
        b = mw.Biblioteca(self.d)
        self.assertEqual(b.listar()["analisis"], [])
        self.assertEqual(b.carpetas(), [])

    def test_estado_del_screener(self):
        e = CAR.estado
        self.assertEqual(e(None, 100, 80, 115, False), "espera")
        self.assertEqual(e(50, None, None, None, True), "sinv")
        self.assertEqual(e(50, -3, None, None, True), "rev")
        self.assertEqual(e(80, 100, 80, 115, False), "compra")
        self.assertEqual(e(85, 100, 80, 115, False), "sub")
        self.assertEqual(e(105, 100, 80, 115, False), "justa")
        self.assertEqual(e(120, 100, 80, 115, False), "sobre")      # sin acciones nunca dice «venta»
        self.assertEqual(e(120, 100, 80, 115, True), "venta")
        self.assertEqual(e(114, 100, 80, 115, True), "sobre")
        self.assertEqual(e(108, 100, 80, 115, True, 0.05), "sobre")

    def test_screener_con_biblioteca(self):
        os.makedirs(os.path.join(self.d, "Ej"))
        shutil.copy(os.path.join(AQUI, "..", "ejemplos", "DNUT.mwk.json"), os.path.join(self.d, "Ej", "DNUT.mwk.json"))
        bib, k = mw.Biblioteca(self.d), CAR.Cartera(self.d)
        r = CAR.screener(bib, k, PreciosFalsos({"DNUT": 2.0}))
        f = r["filas"][0]
        self.assertTrue(f["tuya"])
        self.assertEqual(f["estado"], "compra")           # 2.00 está debajo de su precio de compra
        self.assertAlmostEqual(f["venta"], f["iv"] * 1.15)
        self.assertEqual(f["tengo"], 0)
        c = k.leer()
        c["cuentas"] = [{"id": "c1", "nombre": "IBKR", "pais": "US", "tipo": "broker_us", "moneda": "USD"}]
        c["operaciones"] = [{"fecha": "2025-01-02", "tipo": "compra", "cuenta": "c1", "ticker": "DNUT", "cantidad": 10, "precio": 2, "moneda": "USD", "tc": 20}]
        c["objetivos"] = {f["id"]: {"venta": 3.0}}
        k.guardar(c)
        f2 = CAR.screener(bib, k, PreciosFalsos({"DNUT": 3.1}))["filas"][0]
        self.assertEqual((f2["estado"], f2["venta"], f2["venta_manual"], f2["tengo"]), ("venta", 3.0, True, 10.0))
        # sin cotización en vivo usa el último precio que guardó la app (y lo marca); sin ninguno, «sin precio»
        f3 = CAR.screener(bib, k, PreciosFalsos({}))["filas"][0]
        _, e = bib.leer(f["id"], solo_id=True)
        guardado = (e.get("resumen") or {}).get("precio")
        self.assertEqual((f3["precio"], f3["precio_guardado"]), (guardado, True))
        self.assertFalse(f2["precio_guardado"])
        e.pop("resumen", None)
        bib.guardar(e, id_url=f["id"])
        f4 = CAR.screener(bib, k, None, con_precios=False)["filas"][0]
        self.assertIsNone(f4["precio"])
        self.assertEqual(f4["estado"], "espera")

    def test_sin_valuar_no_opina(self):
        e = mw.analisis_nuevo("ZZZ", "Prueba", "", "USD", 1000000)
        self.assertFalse(CAR.valuada_por_ti(e))
        e["supuestos"]["Normal"]["g5"] = 0.07
        self.assertTrue(CAR.valuada_por_ti(e))
        e["valuacion"] = {"tuya": False}
        self.assertFalse(CAR.valuada_por_ti(e))

    def test_tipo_de_cambio(self):
        self.assertEqual(CAR.tipo_cambio("2025-03-14", "usd", "USD")["tc"], 1.0)
        with self.assertRaises(CAR.ErrorCartera):
            CAR.tipo_cambio("2999-01-01", "USD", "MXN")
        with self.assertRaises(CAR.ErrorCartera):
            CAR.tipo_cambio("2025-03-14", "dolar", "MXN")
        viejo = CAR._get_json
        pedidos = []

        def falso(url, timeout=12):
            pedidos.append(url)
            if "sidof" in url:
                return {"ListaIndicadores": [{"fecha": "13-03-2025", "valor": "20.1828"}, {"fecha": "12-03-2025", "valor": "20.3388"}]}
            raise OSError("sin red")
        CAR._get_json = falso
        CAR._TC.clear()
        try:
            r = CAR.tipo_cambio("2025-03-14", "USD", "MXN")
            self.assertEqual(r["tc"], 20.1828)             # el publicado el día anterior (CFF art. 20)
            self.assertIn("2025-03-13", r["fuente"])
            self.assertIn("/158/04-03-2025/13-03-2025", pedidos[0])
            r2 = CAR.tipo_cambio("2025-03-14", "EUR", "GBP")
            self.assertIsNone(r2["tc"])                    # sin dato no inventa: lo escribe la persona
            self.assertIn("Escríbelo", r2["aviso"])
        finally:
            CAR._get_json = viejo
            CAR._TC.clear()


class PruebaRutas(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="mwt-")
        self.addCleanup(shutil.rmtree, self.d, True)
        os.makedirs(os.path.join(self.d, "Ej"))
        shutil.copy(os.path.join(AQUI, "..", "ejemplos", "DNUT.mwk.json"), os.path.join(self.d, "Ej", "DNUT.mwk.json"))
        self.srv = mw.crear_servidor(mw.Biblioteca(self.d), puerto=0, precios=PreciosFalsos({"DNUT": 3.0}))
        self.puerto = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)

    def api(self, metodo, ruta, cuerpo=None):
        req = urllib.request.Request("http://127.0.0.1:%d%s" % (self.puerto, ruta), method=metodo,
                                     data=json.dumps(cuerpo).encode("utf-8") if cuerpo is not None else None, headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                datos = r.read()
                return r.status, (json.loads(datos) if r.headers.get("Content-Type", "").startswith("application/json") else datos), r.headers
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read()), e.headers

    def test_cartera_ida_y_vuelta(self):
        st, j, _ = self.api("GET", "/api/estado")
        self.assertTrue(j["inicio"])
        st, j, _ = self.api("GET", "/api/cartera")
        self.assertEqual((st, j["cartera"]["operaciones"], j["moneda_local"]), (200, [], "MXN"))
        st, j, _ = self.api("PUT", "/api/cartera", {"cartera": cartera_ejemplo()})
        self.assertEqual(st, 200)
        self.assertEqual(len(j["resumen"]["posiciones"]), 1)
        st, j2, _ = self.api("PUT", "/api/cartera?sello=viejo", {"cartera": j["cartera"]})
        self.assertEqual(st, 409)
        mala = cartera_ejemplo()
        mala["operaciones"][0]["fecha"] = "ayer"
        st, j3, _ = self.api("PUT", "/api/cartera?sello=" + j["sello"], {"cartera": mala})
        self.assertEqual(st, 400)
        self.assertIn("AAAA-MM-DD", j3["error"])
        st, j4, _ = self.api("GET", "/api/cartera")
        self.assertEqual(len(j4["cartera"]["operaciones"]), 3)   # lo malo no se guardó
        self.assertEqual(self.api("DELETE", "/api/cartera")[0], 405)

    def test_screener_y_tc(self):
        st, j, _ = self.api("GET", "/api/screener")
        self.assertEqual(st, 200)
        self.assertEqual(j["filas"][0]["precio"], 3.0)
        self.assertIn(j["filas"][0]["estado"], ("sobre", "justa"))
        st, j, _ = self.api("GET", "/api/tc?fecha=2025-03-14&de=MXN&a=MXN")
        self.assertEqual((st, j["tc"]), (200, 1.0))
        self.assertEqual(self.api("GET", "/api/tc?fecha=hoy&de=USD&a=MXN")[0], 400)

    def test_impuestos_por_ruta(self):
        if mw._modulo("impuestos") is None:
            self.skipTest("sin impuestos.py")
        self.api("PUT", "/api/cartera", {"cartera": cartera_ejemplo()})
        st, j, _ = self.api("GET", "/api/impuestos?anio=2026")
        self.assertEqual(st, 200)
        self.assertEqual((j["residencia"], j["anio"], j["moneda"]), ("MX", 2026, "MXN"))
        self.assertTrue(any(r["operaciones"] for r in j["regimenes"]))
        self.assertIn("no es asesoría", j["nota"].lower())
        self.assertEqual(self.api("GET", "/api/impuestos?anio=mil")[0], 400)

    def test_excel_por_ruta(self):
        if mw._modulo("excel_export") is None:
            self.skipTest("sin excel_export.py")
        self.api("PUT", "/api/cartera", {"cartera": cartera_ejemplo()})
        ident = self.api("GET", "/api/biblioteca")[1]["analisis"][0]["id"]
        for ruta in ("/api/excel/analisis/" + ident, "/api/excel/cartera?anio=2026", "/api/excel/varios?ids=" + ident):
            st, datos, cab = self.api("GET", ruta)
            self.assertEqual(st, 200, ruta)
            self.assertEqual(datos[:2], b"PK")
            self.assertIn("attachment", cab.get("Content-Disposition", ""))
        self.assertEqual(self.api("GET", "/api/excel/analisis/no-existe")[0], 404)
        self.assertEqual(self.api("GET", "/api/excel/varios")[0], 400)


if __name__ == "__main__":
    unittest.main(verbosity=1)
