# -*- coding: utf-8 -*-
"""Pruebas de mw.py (unittest).

Uso:  python pruebas_mw.py        (macOS: python3 pruebas_mw.py)

Nunca tocan la carpeta real de datos: cada prueba trabaja en una carpeta temporal
que se borra al terminar. La prueba de precios se salta sola si no hay red.
"""

import copy
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request

AQUI = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app"))
sys.path.insert(0, AQUI)
import mw  # noqa: E402

MW = os.path.join(AQUI, "mw.py")
SRC = os.path.join(os.path.dirname(AQUI), "src")  # solo existe en la copia de desarrollo

# Dos años que cuadran (escala millones, acciones en unidades)
CUENTAS_OK = {
    "rev": {"2022": 1000, "2023": 1100},
    "cogs": {"2022": 600, "2023": 650},
    "opex": {"2022": 200, "2023": 210},
    "opInc": {"2022": 200, "2023": 240},
    "int": {"2022": -20, "2023": -18},
    "tax": {"2022": 40, "2023": 50},
    "ni": {"2022": 140, "2023": 172},
    "shares": {"2022": 50000000, "2023": 49000000},
    "cash": {"2022": 300, "2023": 320},
    "ar": {"2022": 150, "2023": 160},
    "inv": {"2022": 100, "2023": 110},
    "prepaid": {"2022": 10, "2023": 12},
    "ca": {"2022": 560, "2023": 602},
    "intang": {"2022": 90, "2023": 85},
    "nca": {"2022": 1440, "2023": 1598},
    "ta": {"2022": 2000, "2023": 2200},
    "ap": {"2022": 120, "2023": 125},
    "cl": {"2022": 400, "2023": 420},
    "ncl": {"2022": 800, "2023": 830},
    "tl": {"2022": 1200, "2023": 1250},
    "eq": {"2022": 800, "2023": 950},
    "da": {"2022": 50, "2023": 55},
    "cfo": {"2022": 180, "2023": 210},
    "capex": {"2022": -60, "2023": -70},
    "div": {"2022": -30, "2023": -35},
}


def hay_red():
    try:
        socket.create_connection(("query1.finance.yahoo.com", 443), timeout=3).close()
        return True
    except OSError:
        return False


def correr(args, datos=None, entrada=None, env_extra=None):
    env = dict(os.environ)
    env.pop("MEISTERWERK_DATOS", None)
    if env_extra:
        env.update(env_extra)
    cmd = [sys.executable, MW] + (["--datos", datos] if datos else []) + args
    return subprocess.run(cmd, input=entrada, capture_output=True, encoding="utf-8", env=env, timeout=60)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="mw-prueba-")
        self.bib = mw.Biblioteca(self.tmp)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def tmp_aparte(self):
        d = tempfile.mkdtemp(prefix="mw-prueba-")
        self.addCleanup(shutil.rmtree, d, True)
        return d

    def crear_con_datos(self, ticker="AAPL", carpeta="", cuentas=None):
        r = self.bib.crear(ticker, ticker + " Inc.", carpeta, "USD", 1000000)
        self.bib.guardar_cuentas(r["id"], copy.deepcopy(cuentas or CUENTAS_OK), "10-K 2023")
        return r["id"]


# ---------------------------------------------------------------------------

class PruebaFormato(unittest.TestCase):
    """La plantilla y las cuentas de mw.py son las mismas de app.js y engine.js."""

    def test_plantilla_igual_a_app_js(self):
        ruta = os.path.join(SRC, "app.js")
        if not os.path.exists(ruta):
            self.skipTest("no está src/app.js")
        with open(ruta, encoding="utf-8") as f:
            js = f.read()
        cuerpo = js[js.index("function plantilla("):js.index("function nuevaEmpresa(")]
        lineas = re.findall(r"L\('(is|bs|cf)', (\d+), '([^']*)'(?:, '(\w+)')?\)", cuerpo)
        esperado = {k: [(int(f), lab, t or "linea") for e, f, lab, t in lineas if e == k] for k in mw.ESTADOS}
        self.assertEqual(esperado, mw.PLANTILLA)
        bloque = cuerpo[cuerpo.index("const mapeo = {"):]
        mapeo = {}
        for clave, refs in re.findall(r"(\w+): \[((?:p\('\w+'(?:, -1)?\)(?:, )?)+)\]", bloque):
            mapeo[clave] = [{"l": l, "s": -1 if neg else 1} for l, neg in re.findall(r"p\('(\w+)'(, -1)?\)", refs)]
        self.assertEqual(mapeo, mw.MAPEO_ESTANDAR)
        llenar = js[js.index("function llenarDesdeCuentas("):]
        linea = dict(re.findall(r"(\w+): '(\w+)'", llenar[llenar.index("const linea = {"):llenar.index("};")]))
        self.assertEqual(linea, mw.LINEA_DE_CUENTA)

    def test_cuentas_y_areas_igual_a_engine_js(self):
        ruta = os.path.join(SRC, "engine.js")
        if not os.path.exists(ruta):
            self.skipTest("no está src/engine.js")
        with open(ruta, encoding="utf-8") as f:
            js = f.read()
        bloque = js[js.index("const CUENTAS = ["):js.index("const AREAS")]
        cuentas = re.findall(r"\['(\w+)', '([^']*)', '([^']*)'\]", bloque)
        self.assertEqual([(k, en, es) for k, en, es, _ in mw.CUENTAS], cuentas)
        self.assertEqual(len(mw.CUENTAS), 27)
        areas = re.findall(r"'([^']+)'", js[js.index("const AREAS"):js.index("const PERIODOS")])
        self.assertEqual(areas, mw.AREAS)

    def test_parse_num_como_app_js(self):
        self.assertEqual(mw.parse_num("(1,234)"), -1234)
        self.assertEqual(mw.parse_num("$12.5"), 12.5)
        self.assertEqual(mw.parse_num("(-3)"), 3)
        self.assertEqual(mw.parse_num("-(3)"), -3)
        self.assertIsNone(mw.parse_num("—"))
        self.assertIsNone(mw.parse_num("abc"))
        self.assertIsNone(mw.parse_num(True))
        self.assertEqual(mw.parse_num(5.0), 5)


class PruebaBiblioteca(Base):
    def test_crear_y_listar(self):
        r = self.bib.crear("aapl", "Apple Inc.", "", "usd", 1000000)
        self.assertEqual(r["ticker"], "AAPL")
        self.assertEqual(r["archivo"], "AAPL.mwk.json")
        self.assertTrue(os.path.isfile(os.path.join(self.tmp, "AAPL.mwk.json")))
        e, a = self.bib.leer("AAPL")
        self.assertEqual(a["plantilla"], "estandar")
        self.assertEqual(a["moneda"], "USD")
        self.assertEqual(a["escala"], 1000000)
        self.assertEqual(set(a["supuestos"]), {"Optimista", "Normal", "Pesimista"})
        self.assertEqual(a["supuestos"]["Normal"], mw.SUPUESTOS_DEF)
        self.assertEqual(set(a["calif"]), set(mw.AREAS))
        self.assertTrue(all(v == {"hist": None, "ind": None} for v in a["calif"].values()))
        self.assertEqual(a["historial"][0]["nota"], "Creada")
        self.assertEqual(a["sel"]["metodo"], "Cash Flow")
        self.assertRegex(a["actualizado"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$")
        self.assertEqual([l["id"] for l in a["estados"]["is"]], ["is%d" % i for i in range(1, 10)])
        self.assertEqual(len(a["estados"]["bs"]), 13)
        self.assertEqual(len(a["estados"]["cf"]), 4)
        self.bib.crear("MSFT", "Microsoft", "Tecnología")
        d = self.bib.listar()
        self.assertEqual(d["carpetas"], ["Tecnología"])
        self.assertEqual([x["ticker"] for x in d["analisis"]], ["AAPL", "MSFT"])
        self.assertEqual(d["analisis"][1]["carpeta"], "Tecnología")
        self.assertEqual(d["analisis"][1]["archivo"], "Tecnología/MSFT.mwk.json")
        self.assertEqual(len(self.bib.listar(buscar="micro")["analisis"]), 1)
        self.assertEqual(len(self.bib.listar(buscar="TECNO")["analisis"]), 0)
        self.assertEqual([x["ticker"] for x in self.bib.listar(carpeta="")["analisis"]], ["AAPL"])

    def test_resumen_va_en_la_lista(self):
        r = self.bib.crear("AAPL", "Apple")
        e, a = self.bib.leer(r["id"])
        a["resumen"] = {"iv": 210.5, "sm": 168.4, "precio": 190, "ultimoAnio": "2023", "escenario": "Normal"}
        self.bib.guardar(a)
        x = self.bib.listar()["analisis"][0]
        self.assertEqual(x["resumen"]["iv"], 210.5)

    def test_duplicado_y_choque_de_nombre(self):
        self.bib.crear("AAPL", "Apple")
        with self.assertRaises(mw.Conflicto):
            self.bib.crear("AAPL", "Apple otra vez")
        r2 = self.bib.crear("AAPL", "Apple escenario 2", permitir_duplicado=True)
        self.assertNotEqual(r2["archivo"], "AAPL.mwk.json")
        self.assertRegex(r2["archivo"], r"^AAPL-[a-z0-9]{4}\.mwk\.json$")
        with self.assertRaises(mw.Conflicto):  # ticker ambiguo
            self.bib.leer("AAPL")
        self.assertEqual(self.bib.leer(r2["id"])[1]["nombre"], "Apple escenario 2")
        r3 = self.bib.crear("", "Compañía Ñandú")
        self.assertEqual(r3["archivo"], "compania-nandu.mwk.json")
        r4 = self.bib.crear("PRN", "Nombre reservado en Windows")
        self.assertEqual(r4["archivo"], "PRN_.mwk.json")

    def test_guardar_cuentas(self):
        r = self.bib.crear("AAPL", "Apple", escala=1000000)
        res = self.bib.guardar_cuentas("AAPL", {"rev": {"2023": "1,100", "2021": 900}, "cogs": {"2023": 650},
                                                "capex": {"2023": "(70)"}, "tangEq": {"2023": 1}}, "10-K 2023")
        self.assertEqual(res["valores"], 4)
        self.assertEqual(res["anios"], ["2021", "2023"])
        self.assertEqual(res["ignoradas"], ["tangEq"])
        e, a = self.bib.leer(r["id"])
        lin = mw.lineas_por_id(a)
        self.assertEqual(lin["is1"]["v"], {"2023": 1100, "2021": 900})
        self.assertEqual(lin["is3"]["v"], {"2023": 450})  # utilidad bruta
        self.assertEqual(lin["cf3"]["v"], {"2023": -70})
        self.assertEqual(a["historial"][-1]["nota"], "Datos: 10-K 2023")
        self.assertEqual(a["sel"]["mAnio"], "2023")
        res = self.bib.guardar_cuentas("AAPL", {"rev": {"2022": 1000}}, "10-K 2022")
        e, a = self.bib.leer(r["id"])
        self.assertEqual(a["anios"], ["2021", "2022", "2023"])
        self.assertEqual(mw.lineas_por_id(a)["is1"]["v"]["2023"], 1100)  # no se pierde lo anterior
        c = mw.calcular_cuentas(a)
        self.assertEqual(c["rev"], {"2021": 900, "2022": 1000, "2023": 1100})
        self.assertIsNone(c["ni"]["2023"])

    def test_guardar_cuentas_rechaza_datos_malos(self):
        self.bib.crear("AAPL", "Apple")
        with self.assertRaises(mw.MWError) as cm:
            self.bib.guardar_cuentas("AAPL", {"revenue": {"2023": 1}}, "x")
        self.assertIn("revenue", cm.exception.mensaje)
        with self.assertRaises(mw.MWError):
            self.bib.guardar_cuentas("AAPL", {"rev": {"FY23": 1}}, "x")
        with self.assertRaises(mw.MWError):
            self.bib.guardar_cuentas("AAPL", {"rev": {"2023": "mucho"}}, "x")
        with self.assertRaises(mw.MWError):
            self.bib.guardar_cuentas("AAPL", {"rev": {"2023": 1}}, "")
        self.assertEqual(self.bib.leer("AAPL")[1]["anios"], [])  # no guardó nada

    def test_guardar_estado_y_plantilla_propia(self):
        r = self.bib.crear("WALMEX", "Walmart de México", moneda="MXN", escala=1000)
        lineas = [{"label": "Ingresos:", "tipo": "titulo"},
                  {"label": "Ventas netas", "v": {"2023": 800}},
                  {"label": "Otros ingresos", "v": {"2023": "20"}},
                  {"label": "Total de ingresos", "tipo": "total", "v": {"2023": 820}},
                  {"label": "Utilidad neta", "tipo": "total", "v": {"2023": 50}}]
        res = self.bib.guardar_estado("WALMEX", "is", lineas, {"rev": [{"l": "is4", "s": 1}], "ni": [{"l": "is5"}]})
        self.assertEqual([l["id"] for l in res["lineas"]], ["is1", "is2", "is3", "is4", "is5"])
        e, a = self.bib.leer(r["id"])
        self.assertEqual(a["plantilla"], "propia")
        self.assertEqual(a["anios"], ["2023"])
        self.assertEqual(a["mapeo"]["rev"], [{"l": "is4", "s": 1}])
        c = mw.calcular_cuentas(a)
        self.assertEqual(c["rev"]["2023"], 820)
        self.assertEqual(c["ni"]["2023"], 50)
        # las cuentas que apuntaban a líneas viejas del estado (cogs→is2 «Costo de ventas») quedan sin mapeo
        self.assertEqual(a["mapeo"]["cogs"], [])
        self.assertIn("cogs", res["sinMapeo"])
        self.assertEqual(a["mapeo"]["ta"], [{"l": "bs8", "s": 1}])  # otros estados intactos
        with self.assertRaises(mw.MWError) as cm:
            self.bib.guardar_cuentas("WALMEX", {"rev": {"2024": 1}}, "x")
        self.assertIn("guardar_estado", cm.exception.mensaje)
        with self.assertRaises(mw.MWError):
            self.bib.guardar_estado("WALMEX", "is", lineas, {"rev": [{"l": "is99"}]})
        with self.assertRaises(mw.MWError):
            self.bib.guardar_estado("WALMEX", "xx", lineas)

    def test_validar_cuadra(self):
        id_ = self.crear_con_datos()
        e, a = self.bib.leer(id_)
        v = mw.validar_analisis(a)
        self.assertTrue(v["ok"], v["problemas"])
        self.assertEqual(v["problemas"], [])

    def test_validar_no_cuadra(self):
        malas = copy.deepcopy(CUENTAS_OK)
        malas["eq"]["2023"] = 500          # 2200 ≠ 1250 + 500
        malas["capex"]["2022"] = 60        # signo
        malas["shares"]["2023"] = 49       # acciones en millones
        malas["cfo"] = {"2022": 180}       # falta 2023
        malas["rev"]["2025"] = 1300        # hueco: falta 2024
        id_ = self.crear_con_datos(cuentas=malas)
        v = mw.validar_analisis(self.bib.leer(id_)[1])
        self.assertFalse(v["ok"])
        p = v["problemas"]
        self.assertTrue(any(x.get("anio") == "2023" and x.get("cuenta") == "ta" and "No cuadra" in x["texto"] for x in p), p)
        self.assertFalse(any(x.get("anio") == "2022" and x.get("cuenta") == "ta" for x in p))
        self.assertTrue(any(x.get("anio") == "2022" and x.get("cuenta") == "capex" for x in p))
        self.assertTrue(any(x.get("anio") == "2023" and x.get("cuenta") == "shares" for x in p))
        self.assertTrue(any(x.get("anio") == "2023" and x.get("cuenta") == "cfo" for x in p))
        self.assertTrue(any("2024" in x["texto"] and "Faltan" in x["texto"] for x in p))
        vacio = mw.validar_analisis(mw.analisis_nuevo("X", "X"))
        self.assertFalse(vacio["ok"])

    def test_mover_de_carpeta_y_renombrar_por_ticker(self):
        r = self.bib.crear("AAPL", "Apple")
        m = self.bib.mover("AAPL", "Tecnología")
        self.assertEqual(m["archivo"], "Tecnología/AAPL.mwk.json")
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "AAPL.mwk.json")))
        self.assertEqual(mw.leer_json(os.path.join(self.tmp, "Tecnología", "AAPL.mwk.json"))["carpeta"], "Tecnología")
        m = self.bib.mover(r["id"], "tecnología")  # mismo nombre con otra capitalización = misma carpeta
        self.assertEqual(m["carpeta"], "Tecnología")
        e, a = self.bib.leer(r["id"])
        a["ticker"] = "AAPL.MX"
        s = self.bib.guardar(a)
        self.assertEqual(s["archivo"], "Tecnología/AAPL.MX.mwk.json")
        self.assertEqual(len(self.bib.listar()["analisis"]), 1)
        self.bib.mover(r["id"], "")
        self.assertEqual(self.bib.listar()["analisis"][0]["carpeta"], "")

    def test_papelera_y_restaurar(self):
        r = self.bib.crear("AAPL", "Apple", "Tecnología")
        b = self.bib.borrar("AAPL")
        self.assertEqual(b["carpeta"], "Tecnología")
        self.assertEqual(self.bib.listar()["analisis"], [])
        self.assertEqual(self.bib.listar()["carpetas"], ["Tecnología"])  # .papelera no aparece
        pap = self.bib.papelera()
        self.assertEqual(len(pap), 1)
        self.assertTrue(os.path.isfile(pap[0]["_ruta"]))
        with self.assertRaises(mw.NoEncontrado):
            self.bib.leer("AAPL")
        res = self.bib.restaurar(r["id"])
        self.assertEqual(res["archivo"], "Tecnología/AAPL.mwk.json")
        self.assertEqual(self.bib.papelera(), [])
        with self.assertRaises(mw.NoEncontrado):
            self.bib.restaurar(r["id"])
        # si ya hay otro activo con el mismo id, no lo sobrescribe
        e, a = self.bib.leer(r["id"])
        self.bib.borrar(r["id"])
        self.bib.guardar(a)
        with self.assertRaises(mw.Conflicto):
            self.bib.restaurar(r["id"])
        # restaurar a una carpeta que ya no existe la vuelve a crear (y trae el borrado más reciente)
        self.bib.borrar(r["id"])
        shutil.rmtree(os.path.join(self.tmp, "Tecnología"))
        self.assertEqual(len(self.bib.papelera()), 2)
        res = self.bib.restaurar("AAPL")
        self.assertEqual(res["carpeta"], "Tecnología")
        self.assertEqual(len(self.bib.papelera()), 1)

    def test_versiones(self):
        r = self.bib.crear("AAPL", "Apple")
        self.assertEqual(self.bib.versiones(r["id"]), [])
        for i in range(12):
            e, a = self.bib.leer(r["id"])
            a["notas"] = {"Growth": {"t": str(i)}}
            self.bib.guardar(a)
        vs = self.bib.versiones(r["id"])
        self.assertEqual(len(vs), mw.MAX_VERSIONES)
        ultima = mw.leer_json(os.path.join(self.tmp, vs[-1]["archivo"]))
        self.assertEqual(ultima["notas"]["Growth"]["t"], "10")
        self.assertEqual(self.bib.leer(r["id"])[1]["notas"]["Growth"]["t"], "11")
        self.assertTrue(vs[0]["archivo"].startswith(".versiones/"))

    def test_carpetas_crear_renombrar_borrar(self):
        self.assertEqual(self.bib.crear_carpeta("Tech")["nombre"], "Tech")
        with self.assertRaises(mw.Conflicto):
            self.bib.crear_carpeta("tech")
        for malo in (".oculta", "a/b", "CON", "", "x?"):
            with self.assertRaises(mw.MWError):
                self.bib.crear_carpeta(malo)
        self.bib.crear_carpeta("Vacía")
        self.assertEqual(self.bib.listar()["carpetas"], ["Tech", "Vacía"])
        r = self.bib.crear("AAPL", "Apple", "Tech")
        res = self.bib.renombrar_carpeta("Tech", "Tecnología")
        self.assertEqual(res["analisis"], 1)
        self.assertEqual(mw.leer_json(os.path.join(self.tmp, "Tecnología", "AAPL.mwk.json"))["carpeta"], "Tecnología")
        self.assertEqual(self.bib.leer(r["id"])[0]["carpeta"], "Tecnología")
        with self.assertRaises(mw.Conflicto):
            self.bib.renombrar_carpeta("Tecnología", "Vacía")
        with self.assertRaises(mw.NoEncontrado):
            self.bib.renombrar_carpeta("NoExiste", "Otra")
        self.bib.renombrar_carpeta("Vacía", "vacía")  # solo cambia mayúsculas
        self.assertIn("vacía", self.bib.carpetas())
        with self.assertRaises(mw.Conflicto) as cm:
            self.bib.borrar_carpeta("Tecnología")
        self.assertEqual(cm.exception.status, 409)
        with open(os.path.join(self.tmp, "vacía", ".DS_Store"), "w") as f:
            f.write("x")  # basura del sistema no cuenta
        self.bib.borrar_carpeta("vacía")
        self.bib.mover(r["id"], "")
        self.bib.borrar_carpeta("Tecnología")
        self.assertEqual(self.bib.carpetas(), [])

    def test_exportar_importar(self):
        a1 = self.crear_con_datos("AAPL", "Tecnología")
        a2 = self.crear_con_datos("MSFT", "Tecnología")
        paq = self.bib.exportar(["AAPL", "MSFT", a1])
        self.assertEqual(paq["formato"], "meisterwerk")
        self.assertEqual(paq["version"], 1)
        self.assertEqual([a["id"] for a in paq["analisis"]], [a1, a2])
        paq = json.loads(mw.json_bytes(paq).decode("utf-8"))  # ida y vuelta por disco
        # en la misma biblioteca: copias con id nuevo, nada se sobrescribe
        r = self.bib.importar(paq)
        self.assertEqual(len(r["importados"]), 2)
        self.assertTrue(all(x["copia"] for x in r["importados"]))
        self.assertNotIn(r["importados"][0]["id"], (a1, a2))
        self.assertEqual(len(self.bib.listar()["analisis"]), 4)
        self.assertEqual(self.bib.leer(a1)[1]["historial"][-1]["nota"], "Datos: 10-K 2023")
        # en otra biblioteca: mismos ids, en la carpeta pedida
        otra = mw.Biblioteca(self.tmp_aparte())
        r = otra.importar(paq, carpeta="Importados")
        self.assertEqual([x["id"] for x in r["importados"]], [a1, a2])
        self.assertFalse(any(x["copia"] for x in r["importados"]))
        self.assertEqual({x["carpeta"] for x in otra.listar()["analisis"]}, {"Importados"})
        self.assertEqual(mw.calcular_cuentas(otra.leer(a1)[1])["rev"]["2023"], 1100)
        with self.assertRaises(mw.MWError):
            self.bib.importar({"hola": 1})

    def test_archivo_corrupto_no_truena(self):
        self.bib.crear("AAPL", "Apple")
        with open(os.path.join(self.tmp, "ROTO.mwk.json"), "w", encoding="utf-8") as f:
            f.write("{ esto no es json")
        os.makedirs(os.path.join(self.tmp, ".oculta"))
        d = self.bib.listar()
        self.assertEqual(len(d["analisis"]), 1)
        self.assertEqual(d["errores"][0]["archivo"], "ROTO.mwk.json")
        self.assertNotIn(".oculta", d["carpetas"])

    def test_ejemplo_json(self):
        ruta = os.path.join(SRC, "ejemplo.json")
        if not os.path.exists(ruta):
            self.skipTest("no está src/ejemplo.json")
        ej = mw.leer_json(ruta)
        s = self.bib.guardar(copy.deepcopy(ej))
        self.assertEqual(s["archivo"], "Ejemplos/DNUT.mwk.json")
        e, a = self.bib.leer("DNUT")
        c = mw.calcular_cuentas(a)
        self.assertEqual(c["rev"]["2023"], 195991623)
        self.assertEqual(c["ta"]["2023"], 259154171)
        self.assertEqual(c["tangEq"]["2023"], 147499719 - 15612080)
        v = mw.validar_analisis(a)
        self.assertFalse(any(x.get("cuenta") == "ta" for x in v["problemas"]), v["problemas"])
        with self.assertRaises(mw.MWError):  # no es plantilla estándar
            self.bib.guardar_cuentas("DNUT", {"rev": {"2024": 1}}, "x")

    def test_carpeta_de_datos(self):
        viejo = os.environ.get("MEISTERWERK_DATOS")
        try:
            os.environ["MEISTERWERK_DATOS"] = self.tmp
            self.assertEqual(mw.resolver_datos(), os.path.abspath(self.tmp))
            self.assertEqual(mw.resolver_datos(os.path.join(self.tmp, "x")), os.path.join(os.path.abspath(self.tmp), "x"))
            del os.environ["MEISTERWERK_DATOS"]
            self.assertEqual(mw.resolver_datos(), os.path.join(AQUI, "analisis"))
        finally:
            if viejo is None:
                os.environ.pop("MEISTERWERK_DATOS", None)
            else:
                os.environ["MEISTERWERK_DATOS"] = viejo


# ---------------------------------------------------------------------------

class PruebaHTTP(Base):
    def setUp(self):
        super().setUp()
        self.html = os.path.join(self.tmp, "no-existe.html")
        self.srv = mw.crear_servidor(self.bib, 0, html=self.html)
        self.url = "http://127.0.0.1:%d" % self.srv.server_address[1]
        self.hilo = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.hilo.start()
        self.abrir = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        super().tearDown()

    def pedir(self, metodo, ruta, cuerpo=None, cabeceras=None):
        datos = json.dumps(cuerpo).encode("utf-8") if cuerpo is not None else None
        h = {"Content-Type": "application/json"} if datos else {}
        h.update(cabeceras or {})
        ruta = urllib.parse.quote(ruta, safe="/?=&%")  # como encodeURIComponent en el HTML
        req = urllib.request.Request(self.url + ruta, data=datos, method=metodo, headers=h)
        try:
            with self.abrir.open(req, timeout=15) as r:
                raw = r.read()
                return r.status, (json.loads(raw.decode("utf-8")) if raw and "json" in r.headers.get("Content-Type", "") else raw), r.headers
        except urllib.error.HTTPError as e:
            raw = e.read()
            e.close()
            return e.code, (json.loads(raw.decode("utf-8")) if raw else None), e.headers

    def test_api_completa(self):
        st, d, h = self.pedir("GET", "/api/estado")
        self.assertEqual(st, 200)
        base = {"ok": True, "version": "1", "datos": os.path.abspath(self.tmp), "servidor": "mw.py",
                "sistema": mw.AQUI, "sec": True, "auto": True, "huella": mw.HUELLA}
        self.assertEqual({k: d[k] for k in base}, base)
        self.assertTrue(d["inicio"])  # v11: cartera, screener e impuestos
        self.assertLessEqual({"inicio", "excel", "impuestos"}, set(d) - set(base))  # se aceptan agregados (inicio_v2, tesis…)
        self.assertNotIn("Access-Control-Allow-Origin", h)  # sin Origin no hace falta
        self.assertIn("utf-8", h["Content-Type"])

        st, d, _ = self.pedir("GET", "/api/biblioteca")
        self.assertEqual(d, {"carpetas": [], "analisis": [], "errores": []})

        st, d, _ = self.pedir("POST", "/api/carpetas", {"nombre": "Tecnología"})
        self.assertEqual(st, 201)
        st, d, _ = self.pedir("POST", "/api/carpetas", {"nombre": "tecnología"})
        self.assertEqual(st, 409)

        a = mw.analisis_nuevo("AAPL", "Apple", "Tecnología", "USD", 1000000)
        a["resumen"] = {"iv": 1, "sm": 0.8, "precio": 2, "ultimoAnio": None, "escenario": "Normal"}
        id_ = a["id"]
        ruta = "/api/analisis/" + urllib.parse.quote(id_)
        st, d, _ = self.pedir("PUT", ruta, a)
        self.assertEqual(st, 200)
        self.assertEqual(d["archivo"], "Tecnología/AAPL.mwk.json")
        self.assertEqual(d["resumen"]["iv"], 1)

        st, d, _ = self.pedir("GET", ruta)
        self.assertEqual(st, 200)
        self.assertEqual(d["estados"], a["estados"])
        self.assertEqual(d["carpeta"], "Tecnología")

        d["carpeta"] = "Otra"
        d["ticker"] = "AAPL2"
        st, s, _ = self.pedir("PUT", ruta, d)
        self.assertEqual(s["archivo"], "Otra/AAPL2.mwk.json")
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "Tecnología", "AAPL.mwk.json")))
        self.assertEqual(len(self.bib.versiones(id_)), 1)

        st, d, _ = self.pedir("GET", "/api/biblioteca")
        self.assertEqual(d["carpetas"], ["Otra", "Tecnología"])
        self.assertEqual(d["analisis"][0]["id"], id_)
        self.assertEqual(set(d["analisis"][0]), {"id", "ticker", "nombre", "carpeta", "moneda", "actualizado",
                                                 "ultimoAnio", "archivo", "precioActual", "resumen"})

        st, d, _ = self.pedir("PUT", ruta, dict(a, id="otro-id"))
        self.assertEqual(st, 400)

        st, d, _ = self.pedir("DELETE", "/api/carpetas/Otra")
        self.assertEqual(st, 409)
        st, d, _ = self.pedir("PATCH", "/api/carpetas/Otra", {"nombre": "Renombrada"})
        self.assertEqual((st, d["nombre"]), (200, "Renombrada"))

        st, d, _ = self.pedir("DELETE", ruta)
        self.assertEqual(st, 200)
        st, d, _ = self.pedir("GET", ruta)
        self.assertEqual(st, 404)
        self.assertIn("error", d)
        st, d, _ = self.pedir("GET", "/api/papelera")
        self.assertEqual(d["papelera"][0]["id"], id_)
        st, d, _ = self.pedir("POST", ruta + "/restaurar")
        self.assertEqual((st, d["archivo"]), (200, "Renombrada/AAPL2.mwk.json"))

        st, d, _ = self.pedir("DELETE", "/api/carpetas/Tecnología")
        self.assertEqual(st, 200)
        st, d, _ = self.pedir("DELETE", "/api/carpetas/NoExiste")
        self.assertEqual(st, 404)

    def test_cors_html_y_errores(self):
        st, d, h = self.pedir("OPTIONS", "/api/analisis/x", cabeceras={"Origin": self.url})
        self.assertEqual(st, 204)
        self.assertEqual(h["Access-Control-Allow-Origin"], self.url)  # seguridad v1: solo la app que sirve este servidor
        st, d, h0 = self.pedir("OPTIONS", "/api/analisis/x", cabeceras={"Origin": "null"})
        self.assertNotIn("Access-Control-Allow-Origin", h0)  # «null» (un <iframe sandbox> de cualquier sitio) ya no
        st, d, h2 = self.pedir("GET", "/api/biblioteca", cabeceras={"Origin": "https://pagina-cualquiera.example"})
        self.assertEqual(st, 403)
        self.assertNotIn("Access-Control-Allow-Origin", h2)  # una página de internet no puede leerla
        self.assertIn("PUT", h["Access-Control-Allow-Methods"])
        st, d, h = self.pedir("GET", "/")
        self.assertEqual(st, 200)
        self.assertIn(b"Meisterwerk.html", d)
        with open(self.html, "w", encoding="utf-8") as f:
            f.write("<!doctype html><title>App</title>")
        st, d, h = self.pedir("GET", "/")
        self.assertEqual(d, b"<!doctype html><title>App</title>")
        st, d, _ = self.pedir("GET", "/api/nada")
        self.assertEqual(st, 404)
        st, d, _ = self.pedir("POST", "/api/biblioteca")
        self.assertEqual(st, 405)
        st, d, _ = self.pedir("GET", "/api/historico?ticker=AAPL&rango=3y")
        self.assertEqual(st, 400)
        st, d, _ = self.pedir("GET", "/api/precio")
        self.assertEqual(st, 400)
        st, d, _ = self.pedir("GET", "/api/estado", cabeceras={"Host": "malicioso.example"})
        self.assertEqual(st, 403)
        req = urllib.request.Request(self.url + "/api/analisis/x", data=b"{no json", method="PUT", headers={"Content-Type": "application/json"})  # seguridad v1: sin esto, 415
        try:
            self.abrir.open(req, timeout=15)
            self.fail("debió fallar")
        except urllib.error.HTTPError as e:
            e.close()
            self.assertEqual(e.code, 400)


# ---------------------------------------------------------------------------

class PruebaMCP(Base):
    def test_mcp_por_stdio(self):
        msgs = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize",
             "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "prueba", "version": "0"}}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "esquema", "arguments": {}}},
            {"jsonrpc": "2.0", "id": 4, "method": "tools/call",
             "params": {"name": "crear_analisis", "arguments": {"ticker": "AAPL", "nombre": "Apple", "escala": 1000000}}},
            {"jsonrpc": "2.0", "id": 5, "method": "tools/call",
             "params": {"name": "guardar_cuentas", "arguments": {"id_o_ticker": "AAPL", "cuentas": CUENTAS_OK, "fuente": "10-K 2023"}}},
            {"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "validar", "arguments": {"id_o_ticker": "AAPL"}}},
            {"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "leer_analisis", "arguments": {"id_o_ticker": "NOPE"}}},
            {"jsonrpc": "2.0", "id": 8, "method": "ping"},
            {"jsonrpc": "2.0", "id": 9, "method": "metodo/raro"},
            {"jsonrpc": "2.0", "id": 10, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}},
            {"jsonrpc": "2.0", "id": 11, "method": "tools/call", "params": {"name": "listar_analisis", "arguments": {"buscar": "apple"}}},
            {"jsonrpc": "2.0", "id": 12, "method": "tools/call", "params": {"name": "crear_carpeta", "arguments": {"nombre": "Tech"}}},
            {"jsonrpc": "2.0", "id": 13, "method": "tools/call",
             "params": {"name": "mover_analisis", "arguments": {"id_o_ticker": "AAPL", "carpeta": "Tech"}}},
            {"jsonrpc": "2.0", "id": 14, "method": "tools/call", "params": {"name": "leer_analisis", "arguments": {"id_o_ticker": "AAPL"}}},
            {"jsonrpc": "2.0", "id": 15, "method": "tools/call", "params": {"name": "no_existe", "arguments": {}}},
            {"jsonrpc": "2.0", "id": 16, "method": "tools/call", "params": {"name": "validar", "arguments": {}}},
        ]
        entrada = "\n".join(json.dumps(m, ensure_ascii=False) for m in msgs) + "\n{roto\n"
        p = correr(["mcp"], datos=self.tmp, entrada=entrada)
        self.assertEqual(p.returncode, 0, p.stderr)
        salidas = [json.loads(l) for l in p.stdout.splitlines() if l.strip()]  # todo stdout es JSON-RPC
        self.assertTrue(all(s.get("jsonrpc") == "2.0" for s in salidas))
        r = {s["id"]: s for s in salidas}
        self.assertEqual(len(salidas), 17)  # 16 peticiones con id + 1 error de parseo; la notificación no responde
        self.assertEqual(r[None]["error"]["code"], -32700)
        ini = r[1]["result"]
        self.assertEqual(ini["protocolVersion"], "2025-06-18")
        self.assertEqual(ini["serverInfo"]["name"], "meisterwerk")
        self.assertIn("tools", ini["capabilities"])
        self.assertEqual(r[10]["result"]["protocolVersion"], "2024-11-05")
        nombres = {t["name"] for t in r[2]["result"]["tools"]}
        self.assertLessEqual({"listar_analisis", "leer_analisis", "esquema", "crear_analisis", "guardar_cuentas",
                              "guardar_estado", "validar", "precio", "historico", "mover_analisis", "crear_carpeta",
                              "llenar_desde_sec", "llenar_auto"}, nombres)  # se aceptan agregados (cartera, tesis…)
        self.assertTrue(all(t["description"] and t["inputSchema"]["type"] == "object" for t in r[2]["result"]["tools"]))
        esq = json.loads(r[3]["result"]["content"][0]["text"])
        self.assertEqual(r[3]["result"]["content"][0]["type"], "text")
        self.assertEqual(len(esq["cuentas"]), 27)
        self.assertEqual({c["clave"]: c["estado"] for c in esq["cuentas"]}["capex"], "cf")
        self.assertIn("escala", esq)
        self.assertFalse(r[4]["result"].get("isError"))
        self.assertFalse(r[5]["result"].get("isError"))
        self.assertTrue(json.loads(r[6]["result"]["content"][0]["text"])["ok"])
        self.assertTrue(r[7]["result"]["isError"])
        self.assertIn("NOPE", json.loads(r[7]["result"]["content"][0]["text"])["error"])
        self.assertEqual(r[8]["result"], {})
        self.assertEqual(r[9]["error"]["code"], -32601)
        self.assertEqual(len(json.loads(r[11]["result"]["content"][0]["text"])["analisis"]), 1)
        self.assertFalse(r[12]["result"].get("isError"))
        self.assertEqual(json.loads(r[13]["result"]["content"][0]["text"])["analisis"]["carpeta"], "Tech")
        leido = json.loads(r[14]["result"]["content"][0]["text"])
        self.assertEqual(leido["cuentas"]["rev"]["2023"], 1100)
        self.assertEqual(leido["analisis"]["carpeta"], "Tech")
        self.assertEqual(r[15]["error"]["code"], -32602)
        self.assertTrue(r[16]["result"]["isError"])
        self.assertTrue(os.path.isfile(os.path.join(self.tmp, "Tech", "AAPL.mwk.json")))


# ---------------------------------------------------------------------------

class PruebaCLI(Base):
    def test_ayuda(self):
        p = correr(["--help"])
        self.assertEqual(p.returncode, 0)
        self.assertIn("ejemplos", p.stdout)
        self.assertIn("nuevo", p.stdout)
        p = correr(["nuevo"], datos=self.tmp)
        self.assertEqual(p.returncode, 2)
        self.assertIn("faltan", p.stderr)

    def test_flujo_por_comandos(self):
        p = correr(["nuevo", "AAPL", "--nombre", "Apple Inc.", "--carpeta", "Tecnología", "--escala", "1000000", "--json"], self.tmp)
        self.assertEqual(p.returncode, 0, p.stderr)
        id_ = json.loads(p.stdout)["id"]
        f = os.path.join(self.tmp, "datos.json")
        with open(f, "w", encoding="utf-8-sig") as fh:  # con BOM, como lo deja PowerShell
            json.dump({"cuentas": CUENTAS_OK}, fh)
        p = correr(["cuentas", "AAPL", "--archivo", f, "--fuente", "10-K 2023"], self.tmp)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("Guardé", p.stdout)
        p = correr(["validar", "AAPL"], self.tmp)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("todo en orden", p.stdout)
        p = correr(["leer", "AAPL"], self.tmp)
        self.assertEqual(p.returncode, 0)
        self.assertIn("1,100", p.stdout)
        malas = {"eq": {"2023": 100}}
        p = correr(["cuentas", id_, "--archivo", "-", "--fuente", "prueba", "--json"], self.tmp, entrada=json.dumps(malas))
        self.assertEqual(p.returncode, 0, p.stderr)
        p = correr(["validar", "AAPL", "--json"], self.tmp)
        self.assertEqual(p.returncode, 1)
        self.assertFalse(json.loads(p.stdout)["ok"])
        p = correr(["leer", "NOEXISTE"], self.tmp)
        self.assertEqual(p.returncode, 1)
        self.assertIn("Error:", p.stderr)
        self.assertNotIn("Traceback", p.stderr)
        p = correr(["leer", "NOEXISTE", "--json"], self.tmp)
        self.assertEqual((p.returncode, json.loads(p.stdout)["ok"]), (1, False))
        p = correr(["esquema", "--json"], self.tmp)
        self.assertEqual(len(json.loads(p.stdout)["cuentas"]), 27)
        paq = os.path.join(self.tmp_aparte(), "fuera", "paquete.mwk")
        p = correr(["exportar", "AAPL", "--salida", paq], self.tmp)
        self.assertEqual(p.returncode, 0, p.stderr)
        p = correr(["importar", paq, "--carpeta", "Importados", "--json"], self.tmp)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue(json.loads(p.stdout)["importados"][0]["copia"])
        p = correr(["listar", "--json"], None, env_extra={"MEISTERWERK_DATOS": self.tmp})
        d = json.loads(p.stdout)
        self.assertEqual(d["datos"], os.path.abspath(self.tmp))
        self.assertEqual(len(d["analisis"]), 2)
        p = correr(["borrar", "AAPL", "--json"], self.tmp)
        self.assertEqual(p.returncode, 1)  # hay dos AAPL: pide el id
        p = correr(["borrar", id_], self.tmp)
        self.assertEqual(p.returncode, 0, p.stderr)
        p = correr(["papelera", "--json"], self.tmp)
        self.assertEqual(json.loads(p.stdout)[0]["id"], id_)
        p = correr(["restaurar", id_], self.tmp)
        self.assertEqual(p.returncode, 0, p.stderr)
        p = correr(["listar"], self.tmp)
        self.assertIn("Importados", p.stdout)
        self.assertIn("(2 análisis)", p.stdout)

    def test_estado_por_comando(self):
        correr(["nuevo", "BIMBOA.MX", "--nombre", "Bimbo", "--moneda", "MXN", "--escala", "1000"], self.tmp)
        f = os.path.join(self.tmp, "is.json")
        with open(f, "w", encoding="utf-8") as fh:
            json.dump({"lineas": [{"label": "Ventas", "v": {"2023": 100}}], "mapeo": {"rev": [{"l": "is1", "s": 1}]}}, fh)
        p = correr(["estado", "BIMBOA.MX", "--estado", "is", "--archivo", f], self.tmp)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("Cuentas sin mapeo", p.stdout)


# ---------------------------------------------------------------------------

RED = hay_red()


@unittest.skipUnless(RED, "sin red: no se prueban precios en vivo")
class PruebaPrecio(unittest.TestCase):
    def test_precio_e_historico(self):
        pr = mw.Precios()
        try:
            r = pr.precio("aapl")
        except mw.ErrorRed as e:
            self.skipTest("la red no dejó consultar precios: %s" % e.mensaje)
        self.assertEqual(r["ticker"], "AAPL")
        self.assertGreater(r["precio"], 0)
        self.assertIn(r["fuente"], ("yahoo", "stooq"))
        self.assertEqual(pr.precio("AAPL"), r)  # sale de la caché (60 s)
        try:
            h = pr.historico("AAPL", "1y")
        except mw.ErrorRed as e:
            self.skipTest("la red no dejó consultar el histórico: %s" % e.mensaje)
        self.assertGreater(len(h), 100)
        self.assertRegex(h[-1]["f"], r"^\d{4}-\d{2}-\d{2}$")
        self.assertEqual(h, sorted(h, key=lambda x: x["f"]))
        with self.assertRaises(mw.MWError):
            pr.precio("ZZZZNOEXISTE123")


# ---------------------------------------------------------------------------
# SEC (sin red: datos sintéticos con la forma de companyfacts)
# ---------------------------------------------------------------------------

def _h(val, fin, ini=None, filed="2025-01-30", accn="0000000001-25-000001", form="10-K"):
    d = {"val": val, "end": fin, "filed": filed, "accn": accn, "form": form, "fy": int(filed[:4]), "fp": "FY"}
    if ini:
        d["start"] = ini
    return d


def hechos_sinteticos():
    """Dos años fiscales (cierres 2023-12-31 y 2024-12-31) con un dato reexpresado, un trimestre que debe
    ignorarse, intereses en positivo (se guardan en negativo) y participación no controladora."""
    A, B = ("2023-01-01", "2023-12-31"), ("2024-01-01", "2024-12-31")
    v = lambda *xs: {"units": {"USD": list(xs)}}
    g = {
        "Revenues": v(_h(1000e6, A[1], A[0], "2024-02-01", "0000000001-24-000001"),
                      _h(1010e6, A[1], A[0]),  # reexpresado en el 10-K siguiente: gana
                      _h(1200e6, B[1], B[0]),
                      _h(300e6, B[1], "2024-10-01")),  # trimestre dentro del 10-K: se ignora
        "CostOfRevenue": v(_h(600e6, A[1], A[0]), _h(700e6, B[1], B[0])),
        "OperatingIncomeLoss": v(_h(250e6, A[1], A[0]), _h(300e6, B[1], B[0])),
        "InterestExpense": v(_h(20e6, A[1], A[0]), _h(25e6, B[1], B[0])),
        "IncomeTaxExpenseBenefit": v(_h(40e6, A[1], A[0]), _h(50e6, B[1], B[0])),
        "NetIncomeLoss": v(_h(180e6, A[1], A[0]), _h(220e6, B[1], B[0])),
        "WeightedAverageNumberOfDilutedSharesOutstanding": {"units": {"shares": [_h(50e6, A[1], A[0]), _h(48e6, B[1], B[0])]}},
        "CashAndCashEquivalentsAtCarryingValue": v(_h(300e6, A[1]), _h(350e6, B[1])),
        "AssetsCurrent": v(_h(600e6, A[1]), _h(700e6, B[1])),
        "Assets": v(_h(2000e6, A[1]), _h(2200e6, B[1])),
        "LiabilitiesCurrent": v(_h(400e6, A[1]), _h(420e6, B[1])),
        "Liabilities": v(_h(1150e6, A[1]), _h(1250e6, B[1])),
        "StockholdersEquity": v(_h(800e6, A[1]), _h(900e6, B[1])),
        "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest": v(_h(850e6, A[1]), _h(950e6, B[1])),
        "NetCashProvidedByUsedInOperatingActivities": v(_h(260e6, A[1], A[0]), _h(310e6, B[1], B[0])),
        "PaymentsToAcquirePropertyPlantAndEquipment": v(_h(60e6, A[1], A[0]), _h(70e6, B[1], B[0])),
        "PaymentsOfDividends": v(_h(30e6, A[1], A[0]), _h(35e6, B[1], B[0])),
        "DepreciationDepletionAndAmortization": v(_h(50e6, A[1], A[0]), _h(55e6, B[1], B[0])),
    }
    return {"cik": 1234, "entityName": "Empresa Prueba Inc.", "facts": {"us-gaap": g}}


class SecFalsa:
    def __init__(self):
        self.llamadas = 0

    def buscar(self, ticker):
        t = mw.normalizar_ticker(ticker).replace(".", "-")
        if t != "PRUE":
            raise mw.NoEncontrado("%s no reporta a la SEC; usa la IA." % t)
        return {"ticker": t, "cik": 1234, "nombre": "EMPRESA PRUEBA INC"}

    def hechos(self, cik):
        self.llamadas += 1
        return hechos_sinteticos()


class PruebaSec(Base):
    def test_extraer(self):
        r = mw.extraer_sec(hechos_sinteticos(), 10, 1000000)
        c = r["cuentas"]
        self.assertEqual(r["anios"], ["2023", "2024"])
        self.assertEqual((r["moneda"], r["nombre"]), ("USD", "Empresa Prueba Inc."))
        self.assertEqual(c["rev"], {"2023": 1010, "2024": 1200})  # el reexpresado, no el trimestre
        self.assertEqual(c["int"], {"2023": -20, "2024": -25})
        self.assertEqual(c["capex"]["2024"], -70)
        self.assertEqual(c["div"]["2024"], -35)
        self.assertEqual(c["shares"]["2024"], 48000000)  # acciones sin escala
        self.assertEqual(c["opex"], {"2023": 160, "2024": 200})  # derivada: rev − cogs − opInc
        self.assertEqual(c["nca"]["2024"], 1500)
        self.assertEqual(c["tl"], {"2023": 1200, "2024": 1300})  # + participación no controladora
        self.assertEqual(c["ncl"]["2024"], 880)
        self.assertIn("prepaid", r["faltan"])
        self.assertTrue(any(d.startswith("tl incluye") for d in r["derivadas"]))
        self.assertIn("0000000001-25-000001", r["fuente"])
        self.assertEqual(mw.extraer_sec(hechos_sinteticos(), 1, 1000)["anios"], ["2024"])

    def test_cierre_de_enero_es_del_anio_anterior(self):
        self.assertEqual(mw._etiqueta_anio(mw.date(2023, 1, 1)), "2022")
        self.assertEqual(mw._etiqueta_anio(mw.date(2025, 1, 31)), "2025")
        self.assertEqual(mw._etiqueta_anio(mw.date(2026, 9, 26)), "2026")

    def test_crear_actualizar_y_no_duplicar(self):
        sec = SecFalsa()
        r = self.bib.llenar_sec("prue", carpeta="Estados Unidos", sec=sec)
        self.assertTrue(r["creado"])
        self.assertTrue(r["validacion"]["ok"], r["validacion"])
        e, a = self.bib.leer("PRUE")
        self.assertEqual((a["nombre"], a["escala"], a["moneda"], a["carpeta"]), ("Empresa Prueba Inc.", 1000000, "USD", "Estados Unidos"))
        self.assertEqual(a["anios"], ["2023", "2024"])
        self.assertEqual(a["fuenteDatos"]["tipo"], "sec")
        self.assertEqual(mw.calcular_cuentas(a)["rev"]["2024"], 1200)
        with self.assertRaises(mw.Conflicto):
            self.bib.llenar_sec("PRUE", sec=sec, solo_nuevo=True)
        a["supuestos"]["Normal"]["g5"] = 0.07
        a["notas"] = {"Growth": {"t": "mi apunte"}}
        self.bib.guardar(a)
        r2 = self.bib.llenar_sec("PRUE", sec=sec)
        self.assertFalse(r2["creado"])
        e, b = self.bib.leer("PRUE")
        self.assertEqual(b["supuestos"]["Normal"]["g5"], 0.07)  # no toca el criterio del usuario
        self.assertEqual(b["notas"]["Growth"]["t"], "mi apunte")
        self.assertEqual(len(self.bib.listar()["analisis"]), 1)
        with self.assertRaises(mw.NoEncontrado):
            self.bib.llenar_sec("WALMEX.MX", sec=sec)

    def test_analisis_vacio_de_la_app_toma_los_anios_de_la_sec(self):
        a = mw.analisis_nuevo("PRUE", "PRUE", "", "USD", 1)
        a["anios"] = [str(y) for y in range(2015, 2025)]  # la app crea 10 años vacíos
        self.bib.guardar(a)
        self.bib.llenar_sec(a["id"], sec=SecFalsa())
        e, b = self.bib.leer(a["id"])
        self.assertEqual((b["anios"], b["escala"], b["nombre"]), (["2023", "2024"], 1000000, "Empresa Prueba Inc."))

    def test_sello_evita_pisar_cambios_de_otro(self):
        id_ = self.crear_con_datos("SELL")
        sello = self.bib.sellos()[id_]
        e, a = self.bib.leer(id_)
        r = self.bib.guardar(a, sello=sello)
        self.assertNotEqual(r["sello"], "")
        with self.assertRaises(mw.Conflicto):
            self.bib.guardar(a, sello=sello)  # el archivo ya cambió
        self.bib.guardar(a, sello=r["sello"])


class PruebaHTTPSec(PruebaHTTP):
    def setUp(self):
        Base.setUp(self)
        self.html = os.path.join(self.tmp, "no-existe.html")
        self.srv = mw.crear_servidor(self.bib, 0, html=self.html, sec=SecFalsa())
        self.url = "http://127.0.0.1:%d" % self.srv.server_address[1]
        self.hilo = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.hilo.start()
        self.abrir = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def test_api_completa(self):
        pass  # ya corre en PruebaHTTP

    def test_cors_html_y_errores(self):
        pass

    def test_sec_y_sellos(self):
        st, d, _ = self.pedir("GET", "/api/sec/buscar?ticker=prue")
        self.assertEqual((st, d["cik"]), (200, 1234))
        st, d, _ = self.pedir("GET", "/api/sec/buscar?ticker=WALMEX.MX")
        self.assertEqual(st, 404)
        self.assertIn("IA", d["error"])
        st, d, _ = self.pedir("POST", "/api/sec/nuevo", {"ticker": "PRUE", "carpeta": "Estados Unidos"})
        self.assertEqual(st, 201)
        self.assertTrue(d["creado"])
        id_ = d["analisis"]["id"]
        st, d, _ = self.pedir("POST", "/api/sec/nuevo", {"ticker": "PRUE"})
        self.assertEqual(st, 409)
        ruta = "/api/analisis/" + urllib.parse.quote(id_)
        st, a, h = self.pedir("GET", ruta, cabeceras={"Origin": self.url, "X-MW-Token": self.srv.token})  # seguridad v1
        sello = h["X-MW-Sello"]
        self.assertIn("X-MW-Sello", h["Access-Control-Expose-Headers"])
        st, d, _ = self.pedir("GET", "/api/sellos")
        self.assertEqual(d[id_], sello)
        st, d, _ = self.pedir("POST", ruta + "/sec", {"anios": 5})
        self.assertEqual((st, d["creado"]), (200, False))
        st, d, _ = self.pedir("PUT", ruta + "?sello=" + sello, a)  # el archivo cambió por la SEC
        self.assertEqual(st, 409)
        st, d, _ = self.pedir("GET", "/api/sellos")
        st, d2, _ = self.pedir("PUT", ruta + "?sello=" + d[id_], a)
        self.assertEqual(st, 200)
        self.assertNotEqual(d2["sello"], d[id_])


@unittest.skipUnless(RED, "sin red: no se prueba la SEC en vivo")
class PruebaSecEnVivo(Base):
    def test_apple(self):
        try:
            r = self.bib.llenar_sec("AAPL", anios=3)
        except mw.ErrorRed as e:
            self.skipTest("la SEC no respondió: %s" % e.mensaje)
        self.assertTrue(r["creado"])
        self.assertEqual(len(r["anios"]), 3)
        self.assertEqual(r["moneda"], "USD")
        self.assertTrue(r["validacion"]["ok"], r["validacion"])
        e, a = self.bib.leer("AAPL")
        c = mw.calcular_cuentas(a)
        u = a["anios"][-1]
        self.assertGreater(c["rev"][u], 100000)  # millones
        self.assertGreater(c["shares"][u], 1e9)  # unidades
        self.assertLess(c["capex"][u], 0)


# ---------------------------------------------------------------------------
# Cualquier país: ESEF, Yahoo y el enrutador `auto` (sin red: fuentes falsas)
# ---------------------------------------------------------------------------

def xbrl_json_sintetico():
    P = lambda a, b: "%s-01-01T00:00:00/%s-01-01T00:00:00" % (a, b)
    I = lambda a: "%s-01-01T00:00:00" % a
    f, n = {}, [0]

    def h(concepto, valor, periodo, unidad="iso4217:EUR", **dims):
        n[0] += 1
        d = {"concept": concepto, "entity": "scheme:LEI0001", "period": periodo, "unit": unidad}
        d.update(dims)
        f["f-%d" % n[0]] = {"value": str(valor), "decimals": -5, "dimensions": d}

    for a, rev, ni in ((2023, 900e6, 90e6), (2024, 1000e6, 100e6)):
        h("ifrs-full:RevenueFromContractsWithCustomers", rev, P(a, a + 1))
        h("ifrs-full:CostOfSales", rev * 0.6, P(a, a + 1))
        h("ifrs-full:ProfitLossFromOperatingActivities", rev * 0.2, P(a, a + 1))
        h("ifrs-full:ProfitLoss", ni, P(a, a + 1))
        h("ifrs-full:FinanceCosts", 10e6, P(a, a + 1))
        h("ifrs-full:CashFlowsFromUsedInOperatingActivities", ni * 1.5, P(a, a + 1))
        h("ifrs-full:PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities", 40e6, P(a, a + 1))
        h("ifrs-full:AdjustedWeightedAverageShares", 50e6, P(a, a + 1), "xbrli:shares")
        h("ifrs-full:Assets", 2000e6, I(a + 1))
        h("ifrs-full:CurrentAssets", 700e6, I(a + 1))
        h("ifrs-full:Equity", 900e6, I(a + 1))
        h("ifrs-full:EquityAndLiabilities", 2000e6, I(a + 1))
        h("ifrs-full:Revenue", 1, P(a, a + 1), **{"ifrs-full:SegmentsAxis": "x:Europa"})  # con eje: se ignora
        h("empresa:VentasDeSistemas", 5, P(a, a + 1))  # extensión propia: se ignora
    return {"documentInfo": {"namespaces": {"ifrs-full": "https://xbrl.ifrs.org/taxonomy/2024-03-27/ifrs-full"}}, "facts": f}


def yahoo_sintetico(moneda="MXN", A=(2024, 2025)):
    def serie(tag, valores, unidad=moneda):
        return {"meta": {"type": ["annual" + tag]}, "annual" + tag: [
            {"asOfDate": "%d-12-31" % a, "reportedValue": {"raw": v}, "currencyCode": unidad} for a, v in valores]}
    res = [serie("DepreciationAndAmortization", [(a, 30e6) for a in A]),serie("TotalRevenue", [(a, 1000e6 + i * 100e6) for i, a in enumerate(A)]),
           serie("CostOfRevenue", [(a, 600e6) for a in A]),
           serie("OperatingIncome", [(a, 200e6) for a in A]),
           serie("NetIncomeCommonStockholders", [(a, 120e6) for a in A]),
           serie("DilutedAverageShares", [(a, 17e9) for a in A]),
           serie("TotalAssets", [(a, 3000e6) for a in A]),
           serie("TotalLiabilitiesNetMinorityInterest", [(a, 1000e6) for a in A]),
           serie("StockholdersEquity", [(a, 1900e6) for a in A]),
           serie("TotalEquityGrossMinorityInterest", [(a, 2000e6) for a in A]),
           serie("CurrentAssets", [(a, 900e6) for a in A]),
           serie("OperatingCashFlow", [(a, 150e6) for a in A]),
           serie("CapitalExpenditure", [(a, -50e6) for a in A]),
           serie("CashDividendsPaid", [(a, -60e6) for a in A]),
           {"meta": {"type": ["annualPrepaidAssets"]}, "annualPrepaidAssets": [None]}]
    return {"timeseries": {"result": res}}


class YahooFalso:
    NOMBRES = {"PRUE.DE": "Empresa Prueba SE", "OTRA.PA": "Otra Compañía S.A.", "MEX.MX": "Mexicana, S.A.B. de C.V."}

    def empresa(self, t):
        t = mw.normalizar_ticker(t)
        if t not in self.NOMBRES:
            raise mw.NoEncontrado("Yahoo no conoce %s" % t)
        return {"ticker": t, "nombre": self.NOMBRES[t], "bolsa": "X"}

    def buscar(self, texto, n=8):
        if "Prueba" in texto:
            return [{"symbol": "VALE", "exchange": "NYQ", "quoteType": "EQUITY"},
                    {"symbol": "PRUE", "exchange": "NYQ", "quoteType": "EQUITY"}]
        return [{"symbol": "VIST", "exchange": "NYQ", "quoteType": "EQUITY"}]

    def estados(self, t):
        if mw.normalizar_ticker(t) == "OTRA.PA":
            return {"facts": {"yahoo": mw.yahoo_a_hechos(yahoo_sintetico("EUR", (2023, 2024)), "OTRA.PA")}}
        if mw.normalizar_ticker(t) != "MEX.MX":
            raise mw.NoEncontrado("sin estados")
        return {"facts": {"yahoo": mw.yahoo_a_hechos(yahoo_sintetico(), "MEX.MX")}}


class SecFalsaIntl(SecFalsa):
    def buscar(self, ticker):
        t = mw.normalizar_ticker(ticker)
        if t == "VALE":
            return {"ticker": t, "cik": 9, "nombre": "Vale S.A."}
        if t == "VIST":
            return {"ticker": t, "cik": 8, "nombre": "Vista Energy, S.A.B. de C.V."}
        return super().buscar(ticker)


class EsefFalso:
    def entidad(self, nombre):
        if "Otra" not in nombre:
            raise mw.NoEncontrado("no está en ESEF")
        return {"lei": "LEI0001", "nombre": "OTRA COMPANIA SA"}

    def hechos(self, lei, anios=10):
        return {"facts": {"ifrs-full": mw.esef_a_hechos(xbrl_json_sintetico(), {"published": "2025-03-01", "fxo_id": "LEI0001-2024-12-31-ESEF-FR-0"})}}


class PreciosFalsos:
    def __init__(self, moneda):
        self.moneda = moneda

    def precio(self, t):
        return {"ticker": t, "precio": 10, "moneda": self.moneda}


def fuentes_falsas(moneda_precio="EUR"):
    return mw.Fuentes(sec=SecFalsaIntl(), yahoo=YahooFalso(), esef=EsefFalso(), precios=PreciosFalsos(moneda_precio))


class PruebaIntl(Base):
    def test_parecido_y_sufijos(self):
        self.assertEqual(mw._parecido("SAP SE", "SAP SE (SAP, SAPGF)"), 1)
        self.assertEqual(mw._parecido("Toyota Motor Corporation", "TOYOTA MOTOR CORP/"), 1)
        self.assertEqual(mw._parecido("Banco Bilbao Vizcaya Argentaria, S.A.", "Vale S.A."), 0)
        self.assertEqual(mw._parecido("Wal-Mart de México, S.A.B. de C.V.", "Vista Energy, S.A.B. de C.V."), 0)
        self.assertEqual((mw.sufijo_bolsa("SAP.DE"), mw.sufijo_bolsa("BRK.B"), mw.sufijo_bolsa("AAPL")), ("DE", None, None))

    def test_esef_a_hechos_y_extraer(self):
        r = mw.extraer_sec({"facts": {"ifrs-full": mw.esef_a_hechos(xbrl_json_sintetico(), {"published": "2025-03-01", "fxo_id": "X-1"})}},
                           10, 1000000, aviso_moneda=False)
        c = r["cuentas"]
        self.assertEqual((r["anios"], r["moneda"], r["avisos"]), (["2023", "2024"], "EUR", []))
        self.assertEqual(c["rev"], {"2023": 900, "2024": 1000})  # el eje y la extensión no cuentan
        self.assertEqual(c["int"]["2024"], -10)
        self.assertEqual(c["capex"]["2024"], -40)
        self.assertEqual(c["shares"]["2024"], 50000000)
        self.assertEqual(c["tl"]["2024"], 1100)  # pasivo + capital − capital
        self.assertEqual(r["ultimo"], "X-1")

    def test_yahoo_a_hechos_y_extraer(self):
        d = {"facts": {"yahoo": mw.yahoo_a_hechos(yahoo_sintetico(), "MEX.MX")}}
        r = mw.extraer_sec(d, 10, 1000000, tags=mw.TAGS_YAHOO, extra=mw.EXTRA_YAHOO, aviso_moneda=False)
        c = r["cuentas"]
        self.assertEqual((r["anios"], r["moneda"]), (["2024", "2025"], "MXN"))
        self.assertEqual(c["rev"], {"2024": 1000, "2025": 1100})
        self.assertEqual(c["shares"]["2025"], 17e9)
        self.assertEqual(c["div"]["2025"], -60)
        self.assertEqual(c["tl"]["2025"], 1100)  # + participación no controladora para que cuadre
        self.assertNotIn("prepaid", c)

    def test_auto_elige_la_fuente(self):
        f = fuentes_falsas()
        r = self.bib.llenar_auto("PRUE", fuentes=f)
        self.assertEqual((r["origen"], r["tipo_fuente"], r["creado"]), ("sec", "oficial", True))
        r = self.bib.llenar_auto("PRUE.DE", fuentes=f)  # VALE no se parece: usa el ADR PRUE
        self.assertEqual((r["origen"], r["tipo_fuente"]), ("sec", "oficial"))
        self.assertIn("ADR PRUE", r["fuente"])
        e, a = self.bib.leer("PRUE.DE")
        self.assertEqual((a["nombre"], a["fuenteDatos"]["tipo"]), ("Empresa Prueba SE", "sec"))
        self.assertTrue(any("EUR" in x and "USD" in x for x in r["avisos"]))  # precio en EUR, estados en USD
        r = self.bib.llenar_auto("OTRA.PA", carpeta="Europa", fuentes=f)
        self.assertEqual((r["origen"], r["tipo_fuente"], r["moneda"]), ("esef", "oficial", "EUR"))
        self.assertIn("LEI0001", r["fuente"])
        self.assertIn("+ Yahoo (", r["fuente"])  # D&A y dividendos no vienen en el ESEF: se completan y se dice
        self.assertNotIn("da", r["faltan"])
        self.assertTrue(any(x.startswith("Completé con Yahoo") for x in r["avisos"]))
        e, a = self.bib.leer("OTRA.PA")
        self.assertEqual(mw.calcular_cuentas(a)["rev"]["2024"], 1000)  # lo oficial no se toca
        self.assertTrue(r["validacion"]["ok"], r["validacion"])
        r = self.bib.llenar_auto("MEX.MX", fuentes=fuentes_falsas("MXN"))
        self.assertEqual((r["origen"], r["tipo_fuente"], r["moneda"]), ("yahoo", "agregador", "MXN"))
        self.assertTrue(any("agregador" in x for x in r["avisos"]))
        with self.assertRaises(mw.NoEncontrado) as cm:
            self.bib.llenar_auto("NADA.MX", fuentes=f)
        self.assertIn("IA", cm.exception.mensaje)

    def test_agregador_no_pisa_datos_oficiales(self):
        a = mw.analisis_nuevo("MEX.MX", "Mexicana", "", "MXN", 1000000)
        self.bib.guardar(a)
        self.bib.guardar_cuentas(a["id"], {"rev": {"2024": 999}, "ta": {"2024": 5}}, "Reporte anual 2024")
        r = self.bib.llenar_auto(a["id"], fuentes=fuentes_falsas("MXN"))
        e, b = self.bib.leer(a["id"])
        c = mw.calcular_cuentas(b)
        self.assertEqual((c["rev"]["2024"], c["rev"]["2025"]), (999, 1100))
        self.assertTrue(any("No reemplacé" in x for x in r["avisos"]))


class PruebaHTTPAuto(PruebaHTTP):
    def setUp(self):
        Base.setUp(self)
        self.html = os.path.join(self.tmp, "no-existe.html")
        self.srv = mw.crear_servidor(self.bib, 0, html=self.html, fuentes=fuentes_falsas())
        self.url = "http://127.0.0.1:%d" % self.srv.server_address[1]
        self.hilo = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.hilo.start()
        self.abrir = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def test_api_completa(self):
        pass

    def test_cors_html_y_errores(self):
        pass

    def test_auto(self):
        st, d, _ = self.pedir("POST", "/api/auto/nuevo", {"ticker": "otra.pa", "carpeta": "Europa"})
        self.assertEqual((st, d["origen"], d["creado"]), (201, "esef", True))
        st, d2, _ = self.pedir("POST", "/api/auto/nuevo", {"ticker": "OTRA.PA"})
        self.assertEqual(st, 409)
        st, d3, _ = self.pedir("POST", "/api/analisis/" + urllib.parse.quote(d["analisis"]["id"]) + "/auto", {})
        self.assertEqual((st, d3["creado"]), (200, False))
        st, d4, _ = self.pedir("POST", "/api/auto/nuevo", {"ticker": "NADA.MX"})
        self.assertEqual(st, 404)
        self.assertIn("IA", d4["error"])


@unittest.skipUnless(RED, "sin red: no se prueba el llenado internacional en vivo")
class PruebaAutoEnVivo(Base):
    def test_suiza_por_yahoo(self):
        try:
            r = self.bib.llenar_auto("NESN.SW", anios=4)
        except mw.ErrorRed as e:
            self.skipTest("la red no dejó: %s" % e.mensaje)
        self.assertEqual((r["origen"], r["tipo_fuente"], r["moneda"]), ("yahoo", "agregador", "CHF"))
        self.assertGreaterEqual(len(r["anios"]), 3)



class PruebaAcceso(Base):
    def test_icono_es_ico_valido(self):
        r = mw.crear_icono(os.path.join(self.tmp, "m.ico"))
        with open(r, "rb") as f:
            b = f.read()
        self.assertEqual(b[:6], b"\x00\x00\x01\x00\x04\x00")
        self.assertIn(b"\x89PNG", b)

    def test_apagar_y_cierre_por_inactividad(self):
        srv = mw.crear_servidor(self.bib, 0)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        url = "http://127.0.0.1:%d/api/apagar" % srv.server_address[1]
        op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with self.assertRaises(urllib.error.HTTPError) as e:
            op.open(urllib.request.Request(url, data=b"", method="POST"), timeout=5)
        self.assertEqual(e.exception.code, 403)  # sin la cabecera no apaga
        e.exception.close()
        srv.ultimo_uso -= 10
        h = mw.vigilar_inactividad(srv, 5, paso=0.1)
        h.join(5)
        self.assertFalse(h.is_alive())  # se cerró solo
        srv.server_close()

    @unittest.skipUnless(os.name == "nt", "los accesos directos son de Windows")
    def test_instalar_crea_acceso(self):
        d = self.tmp_aparte()
        b = self.tmp_aparte()
        r = correr(["--json", "icono", "--carpeta", d], datos=self.tmp)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(os.listdir(b), [])  # `icono` ya no escribe el comando
        lnk = os.path.join(d, "Meisterwerk.lnk")
        self.assertTrue(os.path.isfile(lnk))
        ps = ("$l = (New-Object -ComObject WScript.Shell).CreateShortcut('%s'); $l.TargetPath; $l.Arguments" % lnk)
        o = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True, timeout=60).stdout
        self.assertIn("pythonw.exe", o)
        self.assertIn("serve --salir-inactivo 30", o)

    def test_relevo_de_servidor_viejo(self):
        srv = mw.crear_servidor(self.bib, 0)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        p = srv.server_address[1]
        self.assertEqual(mw._estado_de(p)["huella"], mw.HUELLA)
        self.assertTrue(mw._apagar_viejo(p))
        self.assertIsNone(mw._estado_de(p))
        srv.server_close()



class PruebaInstalar(Base):
    """`instalar`, `conectar` y el comando, con una casa falsa: nunca toca la configuración real de tus IA."""

    def entorno(self):
        casa = self.tmp_aparte()
        for d in (".codex", ".cursor"):
            os.makedirs(os.path.join(casa, d))
        ad = self.tmp_aparte()
        os.makedirs(os.path.join(ad, "Claude"))
        with open(os.path.join(casa, ".codex", "config.toml"), "w", encoding="utf-8") as f:
            f.write('model = "x"\n\n[mcp_servers.otro]\ncommand = "y"\n')
        return casa, ad, {"MEISTERWERK_CASA": casa, "MEISTERWERK_APPDATA": ad, "MEISTERWERK_SIN_CLI": "1",
                          "MEISTERWERK_CONFIG": os.path.join(self.tmp_aparte(), "instalado.json")}

    def test_instalar_y_conectar(self):
        casa, ad, env = self.entorno()
        b = self.tmp_aparte()
        r = correr(["--json", "instalar", "--todas", "--bin", b], env_extra=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        d = json.loads(r.stdout)
        self.assertTrue(d["datos"].startswith(os.path.join(casa, "Documents")))
        self.assertTrue(os.path.isdir(d["datos"]))
        nombres = sorted(os.listdir(b))
        self.assertIn("meisterwerk", nombres)
        if os.name == "nt":
            self.assertIn("meisterwerk.cmd", nombres)
            v = subprocess.run([os.path.join(b, "meisterwerk.cmd"), "--version"], capture_output=True, text=True, timeout=60, env=dict(os.environ, **env))
            self.assertIn("Meisterwerk mw.py", v.stdout)  # con argumentos es mw.py
            with open(os.path.join(b, "meisterwerk.cmd"), encoding="utf-8") as f:
                self.assertIn('mw.py" menu', f.read())  # solo, abre el menú
        toml = open(os.path.join(casa, ".codex", "config.toml"), encoding="utf-8").read()
        self.assertIn("[mcp_servers.otro]", toml)  # lo que ya tenías sigue ahí
        self.assertIn("[mcp_servers.meisterwerk]", toml)
        self.assertTrue(any(f.startswith("config.toml.respaldo-meisterwerk-") for f in os.listdir(os.path.join(casa, ".codex"))))
        cur = json.load(open(os.path.join(casa, ".cursor", "mcp.json"), encoding="utf-8"))
        self.assertEqual(cur["mcpServers"]["meisterwerk"]["args"][-1], "mcp")
        cd = json.load(open(os.path.join(ad, "Claude", "claude_desktop_config.json"), encoding="utf-8"))
        self.assertIn("meisterwerk", cd["mcpServers"])
        r = correr(["--json", "conectar", "--lista"], env_extra=env)
        lista = {x["id"]: x for x in json.loads(r.stdout)}
        self.assertTrue(lista["codex"]["conectado"] and lista["cursor"]["conectado"] and lista["claude-desktop"]["conectado"])
        self.assertFalse(lista["vscode"]["detectado"])
        r = correr(["conectar", "codex", "cursor", "--quitar"], env_extra=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("meisterwerk", open(os.path.join(casa, ".codex", "config.toml"), encoding="utf-8").read())
        self.assertIn("[mcp_servers.otro]", open(os.path.join(casa, ".codex", "config.toml"), encoding="utf-8").read())

    def test_no_toca_un_json_con_comentarios(self):
        casa, ad, env = self.entorno()
        p = os.path.join(casa, ".cursor", "mcp.json")
        with open(p, "w", encoding="utf-8") as f:
            f.write('{ // mío\n "mcpServers": {} }')
        r = correr(["conectar", "cursor"], env_extra=env)
        self.assertEqual(r.returncode, 1)
        self.assertIn("no lo toqué", r.stdout)
        self.assertEqual(open(p, encoding="utf-8").read(), '{ // mío\n "mcpServers": {} }')

    def test_conector_usa_tu_biblioteca(self):
        """La IA guarda donde tú ves: el conector lleva --datos, y si apunta a otra biblioteca se arregla solo."""
        import unittest.mock
        sys.path.insert(0, AQUI)
        import instalador
        casa, ad, env = self.entorno()
        mia = self.tmp_aparte()
        r = correr(["--datos", mia, "conectar", "codex", "cursor"], env_extra=env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        toml = open(os.path.join(casa, ".codex", "config.toml"), encoding="utf-8").read()
        self.assertIn("'--datos', '%s', 'mcp'" % os.path.abspath(mia), toml)
        cur = json.load(open(os.path.join(casa, ".cursor", "mcp.json"), encoding="utf-8"))
        self.assertEqual(cur["mcpServers"]["meisterwerk"]["args"][-3:], ["--datos", os.path.abspath(mia), "mcp"])
        with unittest.mock.patch.dict(os.environ, env):
            usa = {b["id"]: b["datos"] for b in instalador.bibliotecas_de_ias()}
            self.assertEqual(usa, {"codex": os.path.abspath(mia), "cursor": os.path.abspath(mia)})
            self.assertEqual(instalador.revisar_conectores(mia), [])  # ya está bien: no toca nada
            otra = self.tmp_aparte()
            arregladas = instalador.revisar_conectores(otra)
            self.assertEqual(sorted(x["id"] for x in arregladas), ["codex", "cursor"])
            self.assertEqual({b["datos"] for b in instalador.bibliotecas_de_ias()}, {os.path.abspath(otra)})
        # el conector, tal como lo arranca la IA, lee y escribe en esa biblioteca
        args = json.load(open(os.path.join(casa, ".cursor", "mcp.json"), encoding="utf-8"))["mcpServers"]["meisterwerk"]["args"]
        msgs = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "prueba", "version": "1"}}},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "listar_analisis", "arguments": {}}}]
        p = subprocess.run([sys.executable] + args, input="\n".join(json.dumps(m) for m in msgs) + "\n", capture_output=True,
                           encoding="utf-8", timeout=60, env=dict({k: v for k, v in os.environ.items() if k != "MEISTERWERK_DATOS"}, **env))
        resp = [json.loads(l) for l in p.stdout.splitlines() if l.strip().startswith("{")]
        texto = next(x for x in resp if x.get("id") == 2)["result"]["content"][0]["text"]
        self.assertEqual(os.path.normcase(json.loads(texto)["datos"]), os.path.normcase(os.path.abspath(otra)))

    def test_desinstalar_copia_de_desarrollo(self):
        casa, ad, env = self.entorno()
        env["MEISTERWERK_SIN_PATH"] = "1"
        with open(env["MEISTERWERK_CONFIG"], "w", encoding="utf-8") as f:
            json.dump({"datos": self.tmp}, f)  # «instalado», pero su configuración no vive en este programa
        self.assertEqual(correr(["conectar", "codex", "cursor"], env_extra=env).returncode, 0)
        r = correr(["desinstalar"], env_extra=env, entrada="")
        self.assertEqual(r.returncode, 1)  # sin terminal y sin --si no hace nada
        self.assertIn("[mcp_servers.meisterwerk]", open(os.path.join(casa, ".codex", "config.toml"), encoding="utf-8").read())
        r = correr(["--json", "desinstalar", "--si"], env_extra=env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        textos = [p["texto"] for p in json.loads(r.stdout)["pasos"]]
        self.assertTrue(any(t.startswith("IA desconectada: ") for t in textos))
        self.assertTrue(any(t.startswith("Copia de desarrollo") for t in textos))  # nunca borra el código de desarrollo
        self.assertIn("Tus análisis se quedan en %s" % self.tmp, textos)
        self.assertNotIn("meisterwerk", open(os.path.join(casa, ".codex", "config.toml"), encoding="utf-8").read())
        self.assertTrue(os.path.isfile(MW))

    @unittest.skipUnless(os.name == "nt", "solo Windows")
    def test_desinstalar_borra_una_instalacion(self):
        import time
        import unittest.mock
        sys.path.insert(0, AQUI)
        import instalador
        casa, ad, env = self.entorno()
        prog = os.path.join(self.tmp_aparte(), "Meisterwerk")
        os.makedirs(os.path.join(prog, "app"))
        os.makedirs(os.path.join(prog, "bin"))
        for f in ("app/mw.py", "app/instalado.json", "bin/meisterwerk.cmd"):
            with open(os.path.join(prog, f), "w", encoding="utf-8") as h:
                h.write("{}")
        esc = self.tmp_aparte()
        with open(os.path.join(esc, "Meisterwerk.lnk"), "w") as h:
            h.write("x")
        env.update({"MEISTERWERK_SIN_PATH": "1", "MEISTERWERK_BIN": os.path.join(prog, "bin")})
        env.pop("MEISTERWERK_CONFIG")
        with unittest.mock.patch.dict(os.environ, env), unittest.mock.patch.object(instalador, "CONFIG", os.path.join(prog, "app", "instalado.json")):
            self.assertFalse(instalador.es_instalacion(os.path.dirname(prog)))  # solo la carpeta exacta
            hecho = instalador.desinstalar(programa=prog, accesos=[esc])
        self.assertTrue(all(o for o, _ in hecho), hecho)
        self.assertFalse(os.path.exists(os.path.join(esc, "Meisterwerk.lnk")))
        for _ in range(40):
            if not os.path.exists(prog):
                break
            time.sleep(0.25)
        self.assertFalse(os.path.exists(prog))  # se borró al salir, sin ventana

    def test_migrar_copia_sin_mover(self):
        casa, ad, env = self.entorno()
        viejo = self.tmp_aparte()
        os.makedirs(os.path.join(viejo, "Tecnología"))
        a = mw.analisis_nuevo("ZZZ", "Prueba", "", "USD", 1000000)
        with open(os.path.join(viejo, "Tecnología", "ZZZ.mwk.json"), "w", encoding="utf-8") as f:
            json.dump(a, f)
        r = correr(["--json", "instalar", "--sin-ia", "--migrar-de", viejo, "--bin", self.tmp_aparte()], env_extra=env)
        d = json.loads(r.stdout)
        self.assertEqual(d["copiados"], 1)
        self.assertTrue(os.path.isfile(os.path.join(d["datos"], "Tecnología", "ZZZ.mwk.json")))
        self.assertTrue(os.path.isfile(os.path.join(viejo, "Tecnología", "ZZZ.mwk.json")))  # el original sigue

    def test_menu_sin_terminal_y_texto_para_chat(self):
        r = correr(["menu"], entrada="")
        self.assertEqual(r.returncode, 1)
        self.assertIn("necesita una terminal", r.stdout)
        t = mw.pedido_chat("NESN.SW", "Nestlé", "CHF")
        for x in ('"ticker": "NESN.SW"', '"moneda": "CHF"', "- capex:", "- shares:", "NEGATIVO"):
            self.assertIn(x, t)

    def test_valuacion_igual_a_la_app(self):
        sys.path.insert(0, AQUI)
        import valuacion
        ej = os.path.join(os.path.dirname(AQUI), "ejemplos", "DNUT.mwk.json")
        e = json.load(open(ej, encoding="utf-8"))
        r = valuacion.valuacion(e)
        self.assertAlmostEqual(r["iv"], e["resumen"]["iv"], places=9)  # el valor que calculó la app
        self.assertAlmostEqual(r["sm"], e["resumen"]["sm"], places=9)
        self.assertIsNone(valuacion.valuacion(dict(e, anios=[])))

    def test_aplicar_zip_de_actualizacion(self):
        sys.path.insert(0, AQUI)
        import instalador
        base = self.tmp_aparte()
        os.makedirs(os.path.join(base, "app"))
        for f in ("mw.py", "instalado.json"):
            with open(os.path.join(base, "app", f), "w") as h:
                h.write("viejo")
        z = os.path.join(self.tmp_aparte(), "m.zip")
        import zipfile
        with zipfile.ZipFile(z, "w") as zz:
            zz.writestr("meisterwerk/app/mw.py", "nuevo")
            zz.writestr("meisterwerk/app/instalado.json", "NO")
        viejo = instalador.AQUI
        instalador.AQUI = os.path.join(base, "app")
        try:
            instalador.aplicar_zip(z)
        finally:
            instalador.AQUI = viejo
        self.assertEqual(open(os.path.join(base, "app", "mw.py")).read(), "nuevo")
        self.assertEqual(open(os.path.join(base, "app", "instalado.json")).read(), "viejo")  # tu configuración no se toca
        with zipfile.ZipFile(z, "w") as zz:
            zz.writestr("meisterwerk/../fuera.txt", "x")
        with self.assertRaises(RuntimeError):
            instalador.aplicar_zip(z)


class PruebaTerminal(Base):
    """El screener de la terminal: veredictos, riel, alertas, teclas y ratón (sin terminal ni red)."""

    def setUp(self):
        super().setUp()
        import terminal
        self.T = terminal
        self.salida = []
        self._esc, self._tam = terminal.escribir, terminal.shutil.get_terminal_size
        terminal.escribir = lambda s: self.salida.append(s)
        terminal.shutil.get_terminal_size = lambda d=None: os.terminal_size((141, 40))
        self._ias = mw.ias_conectadas
        mw.ias_conectadas = lambda: []

    def tearDown(self):
        self.T.escribir, self.T.shutil.get_terminal_size = self._esc, self._tam
        mw.ias_conectadas = self._ias
        super().tearDown()

    def precio(self, d, ticker, p):
        d.poner_precio(ticker, {"p": p, "prev": p, "moneda": "USD", "hora": "16:00"})

    def valuar(self, i, g5=0.11):
        """Como si la valuaras tú en la app: cambias un supuesto."""
        _, e = self.bib.leer(i, solo_id=True)
        e["supuestos"]["Normal"]["g5"] = g5
        self.bib.guardar(e)

    def pantalla(self, d, ancho=141, alto=40):
        self.T.shutil.get_terminal_size = lambda d_=None: os.terminal_size((ancho, alto))
        self.salida.clear()
        pan = self.T.Pantalla(d)
        return pan

    def texto(self):
        return re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", "".join(self.salida))

    def test_veredicto(self):
        v = self.T.veredicto
        self.assertEqual(v(80, 100, 80), "compra")
        self.assertEqual(v(85, 100, 80), "sub")
        self.assertEqual(v(95, 100, 80), "justa")
        self.assertEqual(v(110, 100, 80), "justa")
        self.assertEqual(v(111, 100, 80), "sobre")
        self.assertEqual(v(50, None, None), "sinv")
        self.assertEqual(v(50, -3, -2.4), "rev")
        self.assertEqual(v(None, 100, 80), "espera")
        self.assertTrue(self.T.importa("sub", "compra") and self.T.importa("compra", "sobre") and self.T.importa("justa", "sobre"))
        self.assertFalse(self.T.importa(None, "compra") or self.T.importa("sinv", "sobre") or self.T.importa("sub", "espera"))

    def test_riel(self):
        T = self.T
        limpio = lambda s: re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", s)
        r = limpio(T.riel(100, 100, 80, 21))
        self.assertEqual(len(r), 21)
        self.assertEqual(r.index("◆"), 10)  # en tu valor = a la mitad
        self.assertEqual(limpio(T.riel(500, 100, 80, 21))[-1], "▶")
        self.assertEqual(limpio(T.riel(10, 100, 80, 21))[0], "◀")
        self.assertEqual(set(limpio(T.riel(10, None, None, 8))), {"┄"})
        riel, marcas = [limpio(x) for x in T.riel_grande({"p": 180.0, "iv": 100.0, "sm": 80.0}, 60)]
        for t in ("180.00 ◆", "compra 80.00", "valor 100.00"):
            self.assertIn(t, marcas)
        self.assertEqual((len(riel), len(marcas)), (60, 60))
        marcas = limpio(T.riel_grande({"p": 120.0, "iv": 100.0, "sm": 80.0}, 60)[1])  # no caben las tres: valor y compra mandan
        self.assertTrue("valor 100.00" in marcas and "compra 80.00" in marcas)

    def test_teclas_y_raton_vt(self):
        ev, resto = self.T.parsear_vt("a\x1b[A\x1bOP\x1b[15~\r\x7f\x1b[<0;11;6M\x1b[<0;11;6m\x1b[<64;2;3M\x1b[<65;2;3M\x1b[1;5B\x1b[<0;4")
        self.assertEqual(ev, ["a", "arriba", "F1", "F5", "enter", "atras", ("clic", 10, 5), ("rueda", -1, 1, 2), ("rueda", 1, 1, 2), "abajo"])
        self.assertEqual(resto, "\x1b[<0;4")  # a medias: espera el resto
        self.assertEqual(self.T.parsear_vt("\x1b")[0], ["esc"])

    def test_alertas_y_ultima_visita(self):
        T = self.T
        i = self.crear_con_datos("ACME")
        self.valuar(i)
        d = T.Datos(self.bib, hilos=False)
        x = d.empresas[0]
        iv, sm = x["V"]["iv"], x["V"]["sm"]
        self.assertTrue(iv > 0 and sm > 0 and x["tuya"])
        self.precio(d, "ACME", iv * 1.5)
        self.assertEqual(d.ult[i], "sobre")
        self.assertEqual(d.alertas, [])  # la primera vez solo aprende
        self.precio(d, "ACME", sm * 0.95)
        self.assertEqual([(a["de"], a["a"]) for a in d.alertas], [("sobre", "compra")])
        self.assertTrue(d.campana and not d.alertas[-1]["ausente"])
        self.precio(d, "ACME", sm * 0.94)
        self.assertEqual(len(d.alertas), 1)  # sigue en compra: no repite
        with open(os.path.join(self.tmp, ".screener.json"), encoding="utf-8") as h:
            g = json.load(h)
        self.assertEqual(g["estados"][i], "compra")
        self.assertEqual(self.bib.listar()["analisis"][0]["id"], i)  # el archivo del screener no es un análisis
        # Otra sesión: el precio subió con la terminal cerrada → alerta «desde tu última visita»
        d2 = T.Datos(self.bib, hilos=False)
        self.assertEqual(d2.sin_ver(), 1)
        self.precio(d2, "ACME", iv * 0.85)
        self.assertEqual((d2.alertas[-1]["de"], d2.alertas[-1]["a"], d2.alertas[-1]["ausente"]), ("compra", "sub", True))
        d2.marcar_vistas()
        self.assertEqual(T.Datos(self.bib, hilos=False).sin_ver(), 0)

    def test_valuacion_consciente(self):
        """Con los supuestos de fábrica no hay veredicto, ni valor, ni riel; al poner los tuyos, sí."""
        T = self.T
        i = self.crear_con_datos("ACME")
        d = T.Datos(self.bib, hilos=False)
        self.assertFalse(d.empresas[0]["tuya"])
        iv_fabrica = d.empresas[0]["V"]["iv"]
        self.precio(d, "ACME", iv_fabrica * 0.3)  # baratísima con los de fábrica… pero no la has valuado
        f = T.fila(d.empresas[0], d.precio["ACME"])
        self.assertEqual((f["est"], f["iv"], f["pot"]), ("sinv", None, None))
        self.assertEqual(d.alertas, [])
        pan = self.pantalla(d)
        pan.vista, pan.sel_id = "monitor", i
        pan.dibujar()
        txt = self.texto()
        self.assertIn("SIN VALUAR", txt)
        self.assertIn("supuestos de fábrica", txt)
        self.assertNotIn("● COMPRA", txt.replace("● COMPRA ≤", ""))  # solo la leyenda
        self.assertNotIn("━ tu valor", txt)  # la gráfica no dibuja tu valor
        self.valuar(i, 0.12)
        d.cargar()  # lo hace solo el vigilante cuando la app guarda
        self.assertTrue(d.empresas[0]["tuya"])
        self.assertIn(T.fila(d.empresas[0], d.precio["ACME"])["est"], ("compra", "sub", "justa", "sobre"))
        self.assertTrue(T.valuada_por_ti({"supuestos": {}, "valuacion": {"tuya": True}}))
        self.assertFalse(T.valuada_por_ti({"supuestos": {"Normal": {"g5": 0.3}}, "valuacion": {"tuya": False}}))

    def test_pantalla_raton_filtro_y_orden(self):
        T = self.T
        a = self.crear_con_datos("AAA", "Uno")
        b = self.crear_con_datos("BBB", "Dos")
        c = self.bib.crear("CCC", "Sin datos", "Dos", "USD", 1)["id"]
        self.valuar(a)
        self.valuar(b)
        d = T.Datos(self.bib, hilos=False)
        iv = d.empresas[0]["V"]["iv"]
        self.precio(d, "AAA", iv * 0.5)   # en compra
        self.precio(d, "BBB", iv * 2.0)   # sobrevaluada
        pan = self.pantalla(d)
        pan.vista = "monitor"
        pan.dibujar()
        txt = self.texto()
        for t in ("SCREENER", "● COMPRA", "SOBREVALUADA", "SIN VALUAR", "En compra 1", "Sobrevaluadas 1", "‹ Inicio",
                  "↗ Meisterwerk en el navegador", "↗ Abrir BBB en el navegador"):
            self.assertIn(t, txt)
        self.assertNotIn("F1 Ayuda", txt)  # sin la barra de teclas F
        zona = lambda acc: next(z for z in pan.zonas if z[3] == acc)
        y, x0, _, _ = zona(("sel", b))
        T.raton(d, pan, None, ("clic", x0 + 3, y))
        self.assertEqual(pan.sel_id, b)
        pan.dibujar()
        y, x0, _, _ = zona(("filtro", "compra"))
        T.raton(d, pan, None, ("clic", x0 + 1, y))
        self.assertEqual(pan.filtro, "compra")
        self.assertEqual([x["id"] for x, _ in pan.lista()[0]], [a])
        pan.dibujar()
        y, x0, _, _ = zona(("orden", "ticker"))
        T.raton(d, pan, None, ("clic", x0, y))
        self.assertEqual(pan.orden, "ticker")
        with open(os.path.join(self.tmp, ".screener.json"), encoding="utf-8") as h:
            self.assertEqual(json.load(h)["prefs"], {"filtro": "compra", "orden": "ticker"})
        T.tecla(d, pan, None, "tab")
        self.assertNotEqual(pan.filtro, "compra")
        pan.poner_filtro("todas")
        pan.cambiar_orden("estado")
        self.assertEqual([x["id"] for x, _ in pan.lista()[0]], [a, b, c])
        # angosta: un clic solo elige; «Ver ›» abre su página; «‹ Volver» regresa; Esc lleva al menú
        T.shutil.get_terminal_size = lambda d_=None: os.terminal_size((100, 34))
        pan.dibujar()
        y, x0, _, _ = zona(("sel", pan.sel_id))
        T.raton(d, pan, None, ("clic", x0 + 2, y))
        self.assertEqual(pan.vista, "monitor")
        y, x0, _, _ = zona(("ver", pan.sel_id))
        T.raton(d, pan, None, ("clic", x0 + 1, y))
        self.assertEqual(pan.vista, "empresa")
        pan.dibujar()
        y, x0, _, _ = zona(("volver",))
        T.raton(d, pan, None, ("clic", x0, y))
        self.assertEqual(pan.vista, "monitor")
        T.tecla(d, pan, None, "esc")
        self.assertEqual(pan.vista, "menu")
        self.assertEqual(T.tecla(d, pan, None, "esc"), "salir")
        T.tecla(d, pan, None, "Q")  # escribir una Q ya no sale (QCOM)
        self.assertEqual(pan.cmd, "Q")

    def test_clic_no_abre_la_app_solo(self):
        T = self.T
        a = self.crear_con_datos("AAA")
        d = T.Datos(self.bib, hilos=False)
        abiertas = []
        viejo = T.abrir_app
        T.abrir_app = lambda d_, id_=None: abiertas.append(id_) or "abierta"
        try:
            pan = self.pantalla(d)
            pan.vista = "monitor"
            pan.dibujar()
            y, x0, _, _ = next(z for z in pan.zonas if z[3] == ("sel", a))
            for ev in (("clic", x0 + 2, y), ("doble", x0 + 2, y), ("clic", x0 + 2, y), ("doble", x0 + 2, y)):
                T.raton(d, pan, None, ev)
            T.tecla(d, pan, None, "enter")  # Enter sin texto tampoco
            self.assertEqual(abiertas, [])
            y, x0, _, _ = next(z for z in pan.zonas if z[3] == ("tecla", "F8"))
            T.raton(d, pan, None, ("clic", x0 + 1, y))  # el botón de su página sí, y directo en ESE análisis
            self.assertEqual(abiertas, [a])
            y, x0, _, _ = next(z for z in pan.zonas if z[3] == ("app",))
            T.raton(d, pan, None, ("clic", x0 + 1, y))  # el de arriba abre la app sin elegir
            self.assertEqual(abiertas, [a, None])
        finally:
            T.abrir_app = viejo

    def test_menu_y_configuracion(self):
        T = self.T
        self.crear_con_datos("AAA")
        d = T.Datos(self.bib, hilos=False)
        pan = self.pantalla(d)
        self.assertEqual(pan.vista, "menu")  # meisterwerk abre en el menú
        pan.dibujar()
        txt = self.texto()
        for t in ("ABRIR MEISTERWERK EN EL NAVEGADOR", "SCREENER", "CONFIGURACIÓN", "TU CARTERA", "1 empresa · 0 valuadas por ti",
                  "TE FALTA VALUAR"):
            self.assertIn(t, txt)
        item = lambda clave, i: next(z for z in pan.zonas if z[3] == (clave, i))
        y, x0, _, _ = item("menu", [k for k, _, _ in T.MENU].index("screener"))
        T.raton(d, pan, None, ("clic", x0 + 3, y))
        self.assertEqual(pan.vista, "monitor")
        pan.dibujar()
        y, x0, _, _ = next(z for z in pan.zonas if z[3] == ("ir_menu",))
        T.raton(d, pan, None, ("clic", x0 + 1, y))
        self.assertEqual(pan.vista, "menu")
        pan.dibujar()
        y, x0, _, _ = item("menu", [k for k, _, _ in T.MENU].index("config"))
        T.raton(d, pan, None, ("clic", x0 + 3, y))
        self.assertEqual(pan.vista, "config")
        claves = [k for k, _, _, _ in pan.opciones_config()]
        pan.dibujar()
        self.assertIn("PRECIO JUSTO", self.texto())
        self.assertIn("TUS IA", self.texto())
        y, x0, _, _ = item("cfg", claves.index("sonido"))
        T.raton(d, pan, None, ("clic", x0 + 3, y))
        self.assertIs(d.prefs["sonido"], False)
        pan.cfg_sel = claves.index("banda")
        T.tecla(d, pan, None, "enter")
        self.assertEqual((T.BANDA, d.prefs["banda"]), (0.15, 0.15))
        self.assertEqual(T.veredicto(114, 100, 80), "justa")
        pan.cfg_sel = claves.index("nav")
        T.tecla(d, pan, None, "enter")
        self.assertIn("navegador", d.prefs)
        T.tecla(d, pan, None, "esc")
        self.assertEqual(pan.vista, "menu")
        d2 = T.Datos(self.bib, hilos=False)  # se guarda para la próxima vez
        self.assertEqual((d2.prefs["sonido"], T.BANDA), (False, 0.15))
        T.poner_banda(0.10)
        pan.vista, pan.cmd = "menu", ""
        for k in ("2", "enter"):  # como en una terminal: el número y Enter
            T.tecla(d, pan, None, k)
        self.assertEqual(pan.vista, "monitor")
        pan.vista = "menu"
        for k in ("9", "enter"):
            T.tecla(d, pan, None, k)
        self.assertEqual(pan.vista, "menu")  # no existe: avisa y no hace nada

    def test_tamanos_de_ventana(self):
        """Cualquier tamaño: ninguna fila se pasa del ancho, y si es muy chica lo dice."""
        T = self.T
        a = self.crear_con_datos("AAA", "Una carpeta con nombre largo")
        self.valuar(a)
        d = T.Datos(self.bib, hilos=False)
        self.precio(d, "AAA", 10)
        for ancho, alto in ((30, 10), (46, 12), (60, 16), (81, 24), (101, 30), (121, 30), (141, 40), (201, 60)):
            for vista in ("menu", "config", "monitor", "empresa", "ayuda", "alertas"):
                pan = self.pantalla(d, ancho, alto)
                pan.vista = vista
                pan.dibujar()
                lineas = re.split(r"\x1b\[\d+;1H", "".join(self.salida))[1:]
                self.assertEqual(len(lineas), alto, (ancho, alto, vista))
                for l in lineas:
                    limpia = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", l)
                    self.assertLessEqual(len(limpia), ancho - 1, (ancho, alto, vista, limpia))
                if ancho < 45:
                    self.assertIn("Agranda la ventana", self.texto())

    @unittest.skipUnless(os.name == "nt", "solo Windows")
    def test_raton_en_consola_de_windows(self):
        """Clic, doble clic, rueda y teclas como los manda la consola de Windows (una consola real, sin ventana)."""
        prog = (
            "import sys, ctypes, json; sys.path.insert(0, %r); import terminal as T\n"
            "from ctypes import wintypes\n"
            "k = T._k32(); k.WriteConsoleInputW.argtypes = [wintypes.HANDLE, ctypes.POINTER(T._REGISTRO), wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]\n"
            "k.CreateFileW.restype = wintypes.HANDLE; k.SetStdHandle.argtypes = [wintypes.DWORD, wintypes.HANDLE]\n"
            "h = k.CreateFileW('CONIN$', 0xC0000000, 3, None, 3, 0, None)\n"
            "if not h or h == wintypes.HANDLE(-1).value: print('SINCONSOLA'); sys.exit(0)\n"
            "k.SetStdHandle(-10, h)\n"
            "tec = T.Teclado(); tec.activar()\n"
            "if tec.modo != 'win': print('SINCONSOLA'); sys.exit(0)\n"
            "regs = (T._REGISTRO * 7)()\n"
            "def raton(r, x, y, bot, ban): r.tipo = 2; r.ev.raton.pos.X = x; r.ev.raton.pos.Y = y; r.ev.raton.botones = bot; r.ev.raton.banderas = ban\n"
            "def tecla(r, vk, ch): r.tipo = 1; r.ev.tecla.bajada = 1; r.ev.tecla.repite = 1; r.ev.tecla.vk = vk; r.ev.tecla.ch = ch\n"
            "raton(regs[0], 12, 7, 1, 0); raton(regs[1], 12, 7, 0, 0); raton(regs[2], 12, 7, 1, 2)\n"
            "raton(regs[3], 3, 4, (120 << 16), 4); raton(regs[4], 3, 4, ((-120 & 0xFFFF) << 16), 4)\n"
            "tecla(regs[5], 0x74, '\\x00'); tecla(regs[6], 0x41, 'a')\n"
            "n = wintypes.DWORD(); k.WriteConsoleInputW(tec.h, regs, 7, ctypes.byref(n))\n"
            "ev = [tec.leer() for _ in range(6)]; tec.restaurar(); print(json.dumps(ev))\n") % AQUI
        r = subprocess.run([sys.executable, "-I", "-c", prog], capture_output=True, encoding="utf-8", timeout=60,
                           stdin=subprocess.DEVNULL, creationflags=0x08000000)  # CREATE_NO_WINDOW: consola propia, invisible
        self.assertEqual(r.returncode, 0, r.stderr)
        if "SINCONSOLA" in r.stdout:
            self.skipTest("sin consola propia en este entorno")
        self.assertEqual(json.loads(r.stdout), [["clic", 12, 7], ["doble", 12, 7], ["rueda", -1, 3, 4], ["rueda", 1, 3, 4], "F5", "a"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
