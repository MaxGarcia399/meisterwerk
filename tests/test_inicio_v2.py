# -*- coding: utf-8 -*-
"""Pruebas del Inicio v2: cartera versión 2 (efectivo, comisiones, documentos, planes), el mapa del Screener,
patrimonio, rendimiento, plan de ventas, impuestos por cuenta y simulador, documentos, las herramientas para la IA
y las rutas por HTTP.

Todo corre SIN internet: la fuente de precios es de mentira (se cambia Precios._get, como en test_precios.py), las
bibliotecas son carpetas temporales y los servidores usan un puerto al azar. Las cuentas esperadas están hechas a
mano y van escritas en los comentarios.

    python -I test_inicio_v2.py
    python -I test_inicio_v2.py PruebaMapa
"""
import copy
import datetime
import io
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(AQUI, "..", "app"))
import cartera as CAR  # noqa: E402
import documentos as DOC  # noqa: E402
import impuestos as IMP  # noqa: E402
import mapa as MAPA  # noqa: E402
import mw  # noqa: E402
import patrimonio as PAT  # noqa: E402
import rutas_v2 as V2  # noqa: E402
import valuacion as VAL  # noqa: E402

HOY = datetime.date(2026, 11, 29)          # el «hoy» de las pruebas con cuentas a mano
# Inflación plana (INPC = 100 todos los meses): el factor de actualización es 1 y las cuentas se pueden hacer a mano.
SIN_INFLACION = {"inpc": {"serie": {"%04d-%02d" % (a, m): 100.0 for a in range(2015, 2029) for m in range(1, 13)}}}


def _ts(fecha, hora=15):
    d = datetime.date.fromisoformat(fecha) if isinstance(fecha, str) else fecha
    return int(datetime.datetime(d.year, d.month, d.day, hora, tzinfo=datetime.timezone.utc).timestamp())


class YahooFalso(mw.Precios):
    """La fuente de precios de mentira. Contesta lo que pediría Yahoo:
    fichas = {símbolo: (precio, moneda, cierre anterior)} · diarios = {símbolo: [(fecha, cierre[, mínimo, máximo])]}
    mensual = {símbolo: [(«AAAA-MM», cierre)]} · perfiles = {símbolo: (sector, industria)} (en inglés, como los da)."""

    def __init__(self, fichas=None, diarios=None, mensual=None, perfiles=None, caido=False):
        super().__init__(timeout=1)
        self.fichas, self.diarios, self.mensual, self.perfiles = fichas or {}, diarios or {}, mensual or {}, perfiles or {}
        self.caido = caido
        self.pedidos = []

    def cuenta(self, trozo):
        return sum(1 for x in self.pedidos if trozo in x)

    def _get(self, url):
        self.pedidos.append(url)
        if self.caido:
            raise mw._FallaRed("sin conexión (prueba)")
        u = urllib.parse.urlparse(url)
        q = urllib.parse.parse_qs(u.query)
        if "finance.yahoo.com" not in u.netloc:
            raise mw._SinDatos("no conoce el ticker")
        if u.path.startswith("/v1/finance/search"):
            t = q["q"][0].upper()
            sec, ind = self.perfiles.get(t, (None, None))
            lista = [{"symbol": t, "longname": t, "exchDisp": "NASDAQ", "exchange": "NMS", "quoteType": "EQUITY", "sector": sec, "industry": ind}] if t in self.fichas else []
            return json.dumps({"quotes": lista}).encode()
        sim = urllib.parse.unquote(u.path.rsplit("/", 1)[1])
        if sim not in self.fichas:
            raise mw._SinDatos("no conoce el ticker")
        precio, moneda, previo = self.fichas[sim]
        meta = {"symbol": sim, "regularMarketPrice": precio, "currency": moneda, "regularMarketTime": int(time.time()) - 30, "gmtoffset": 0,
                "chartPreviousClose": previo, "exchangeName": "NMS", "instrumentType": "EQUITY"}
        ts, cierres, bajos, altos = [], [], [], []
        if q.get("interval") == ["1mo"]:
            for f, c in self.mensual.get(sim, []):
                ts.append(_ts(f + "-01"))
                cierres.append(c)
            if not ts:
                raise mw._SinDatos("sin historia mensual")
        elif "period1" in q or (q.get("interval") == ["1d"] and q.get("range") != ["1d"]):
            p1, p2 = int(q.get("period1", ["0"])[0]), int(q.get("period2", ["99999999999"])[0])
            for fila in self.diarios.get(sim, []):
                s = _ts(fila[0])
                if p1 <= s <= p2:
                    ts.append(s)
                    cierres.append(fila[1])
                    bajos.append(fila[2] if len(fila) > 2 else fila[1])
                    altos.append(fila[3] if len(fila) > 3 else fila[1])
            if not ts and "period1" not in q:
                raise mw._SinDatos("sin historia")
        return json.dumps({"chart": {"result": [{"meta": meta, "timestamp": ts, "indicators": {"quote": [{"close": cierres, "low": bajos, "high": altos}]}}]}}).encode()


def leer_bytes(ruta):
    with open(ruta, "rb") as f:
        return f.read()


def cartera_base():
    """Una cuenta en dólares (broker extranjero) de alguien que reside en México, con depósito, compra, venta y dividendo."""
    c = CAR.vacia()
    c["cuentas"] = [{"id": "c1", "nombre": "Interactive Brokers", "pais": "US", "tipo": "broker_extranjero", "moneda": "USD"}]
    c["valores"] = {"MU": {"sic": True, "pais": "US"}, "VST": {"sic": True, "pais": "US"}}
    c["operaciones"] = [
        {"id": "dep", "fecha": "2026-08-10", "tipo": "deposito", "cuenta": "c1", "cantidad": 2000, "moneda": "USD", "tc": 19.0},
        {"id": "com", "fecha": "2026-08-15", "tipo": "compra", "cuenta": "c1", "ticker": "MU", "cantidad": 10, "precio": 80, "moneda": "USD", "tc": 19.0},
    ]
    return c


def cartera_con_venta():
    c = cartera_base()
    c["operaciones"] += [
        {"id": "ven", "fecha": "2026-10-10", "tipo": "venta", "cuenta": "c1", "ticker": "MU", "cantidad": 4, "precio": 95, "moneda": "USD", "tc": 19.8},
        {"id": "div", "fecha": "2026-11-05", "tipo": "dividendo", "cuenta": "c1", "ticker": "MU", "cantidad": 6, "precio": 0.5, "moneda": "USD", "tc": 20.0, "retencion_ext": 0.3},
    ]
    return c


def fuente_cartera():
    """Precios de hoy: MU 100 USD (ayer 98), dólar a 20 pesos. Cierres de fin de mes de MU y del dólar."""
    return YahooFalso(
        fichas={"MU": (100.0, "USD", 98.0), "MXN=X": (20.0, "MXN", 20.0), "VST": (150.0, "USD", 150.0), "^GSPC": (6000.0, "USD", 5990.0)},
        diarios={"MU": [("2026-07-31", 70.0), ("2026-08-31", 90.0), ("2026-09-30", 85.0), ("2026-10-30", 100.0), ("2026-11-27", 99.0)],
                 "MXN=X": [("2026-07-31", 19.0), ("2026-08-31", 19.5), ("2026-09-30", 20.0), ("2026-10-30", 20.0), ("2026-11-27", 20.0)],
                 "VST": [("2026-08-31", 200.0), ("2026-09-30", 180.0), ("2026-10-30", 160.0)],
                 "^GSPC": [("2025-11-28", 5000.0), ("2026-10-30", 5900.0)]})


def vivo_listo(c, fuente, historia=True):
    v = MAPA.Vivo(fuente)
    for _ in range(3):      # dos vueltas: la segunda pide lo que se conoce al llegar las cotizaciones (monedas, símbolos)
        PAT.preparar(c, v, historia=historia, referencia=True)
        assert v.esperar(10)
    return v


# ---------------------------------------------------------------------------
# A) Cartera versión 2
# ---------------------------------------------------------------------------
class PruebaCarteraV2(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="mwt-")
        self.addCleanup(shutil.rmtree, self.d, True)

    def test_un_archivo_version_1_se_migra_al_leer_y_se_escribe_al_guardar(self):
        viejo = {"schema": 1, "perfil": {"residencia": "MX", "w8ben_firma": "2025-03-02"}, "ajustes": {"margen_venta": 0.2},
                 "cuentas": [{"id": "c1", "nombre": "Interactive Brokers", "pais": "US", "tipo": "broker_extranjero", "moneda": "USD"},
                             {"id": "c2", "nombre": "GBM", "pais": "MX", "tipo": "casa_bolsa_mx", "moneda": "MXN"}],
                 "operaciones": [{"id": "o1", "fecha": "2025-03-14", "tipo": "compra", "cuenta": "c1", "ticker": "MU", "cantidad": 20, "precio": 92.4,
                                  "comision": 1, "moneda": "USD", "tc": 20.0}],
                 "valores": {"MU": {"sic": True}}, "objetivos": {"x": {"venta": 10}}}
        ruta = os.path.join(self.d, CAR.ARCHIVO)
        with open(ruta, "w", encoding="utf-8") as f:
            json.dump(viejo, f)
        antes = leer_bytes(ruta)
        k = CAR.Cartera(self.d)
        c = k.leer()
        self.assertEqual(c["schema"], 2)
        self.assertEqual(leer_bytes(ruta), antes)                            # leer NO reescribe el archivo
        ib, gbm = c["cuentas"]
        self.assertEqual((ib["abrev"], gbm["abrev"]), ("IB", "GBM"))         # abreviatura propuesta
        self.assertEqual(ib["comision"], {"por_accion": 0.0, "minimo": 0.0, "pct": 0.0, "maximo_pct": None, "fija": 0.0, "iva": 0.0})
        self.assertEqual((ib["tc"], ib["efectivo"], ib["comision_venta"], ib["fuentes"], ib["color"]), ("dof", None, None, [], None))
        self.assertEqual((ib["constancia"], gbm["constancia"]), (False, True))   # una casa de bolsa mexicana sí da constancia
        self.assertEqual((c["documentos"], c["planes"]), ([], []))
        # nada de lo viejo se pierde
        self.assertEqual((c["ajustes"]["margen_venta"], c["perfil"]["w8ben_firma"], c["objetivos"], len(c["operaciones"])), (0.2, "2025-03-02", {"x": {"venta": 10.0}}, 1))
        k.guardar(c)
        self.assertEqual(json.loads(leer_bytes(ruta).decode("utf-8"))["schema"], 2)
        versiones = os.listdir(os.path.join(self.d, ".versiones", "_cartera"))
        self.assertEqual(len(versiones), 1)                                  # el archivo anterior quedó respaldado tal cual
        self.assertEqual(leer_bytes(os.path.join(self.d, ".versiones", "_cartera", versiones[0])), antes)

    def test_se_conservan_20_versiones(self):
        k = CAR.Cartera(self.d)
        for i in range(24):
            c = cartera_base()
            c["ajustes"]["margen_venta"] = 0.10 + i / 1000.0
            k.guardar(c)
        self.assertEqual(len(os.listdir(os.path.join(self.d, ".versiones", "_cartera"))), 20)

    def test_depositos_retiros_y_mensajes_claros(self):
        c = cartera_base()
        c["operaciones"].append({"fecha": "2026-09-01", "tipo": "retiro", "cuenta": "c1", "cantidad": 300})
        n = CAR.normalizar(c)
        ret = [o for o in n["operaciones"] if o["tipo"] == "retiro"][0]
        self.assertEqual((ret["ticker"], ret["precio"], ret["moneda"], ret["cantidad"]), ("", 1.0, "USD", 300.0))   # la moneda sale de la cuenta
        malos = (({"operaciones": [{"fecha": "2026-09-01", "tipo": "deposito", "cuenta": "c1", "cantidad": 0}]}, "monto de un depósito debe ser mayor"),
                 ({"operaciones": [{"fecha": "2026-09-01", "tipo": "retiro", "cuenta": "zz", "cantidad": 5}]}, "un retiro apunta a una cuenta que no existe"),
                 ({"cuentas": [dict(c["cuentas"][0], comision={"pct": 0.25})]}, None),                    # 0.25 = 25 %: raro, pero es una fracción válida
                 ({"cuentas": [dict(c["cuentas"][0], comision={"iva": 16})]}, "va como fracción"),
                 ({"cuentas": [dict(c["cuentas"][0], color="rojo")]}, "#RRGGBB"),
                 ({"cuentas": [dict(c["cuentas"][0], tc="banxico")]}, "«dof» o «propio»"),
                 ({"cuentas": [dict(c["cuentas"][0], ret_dividendos=10)]}, "0.10 es 10"),
                 ({"cuentas": [dict(c["cuentas"][0], efectivo={"saldo": "mucho", "fecha": "2026-11-12"})]}, "no es un número"),
                 ({"documentos": [{"tipo": "pasaporte"}]}, "No conozco el tipo de documento"),
                 ({"documentos": [{"tipo": "w8ben", "cuenta": "zz"}]}, "cuenta que no existe"),
                 ({"documentos": [{"tipo": "w8ben", "estado": "listo"}]}, "por_hacer, vigente, por_llegar o guardado"),
                 ({"planes": [{"nombre": "x", "ventas": [{"ticker": "MU", "cuenta": "c1", "cantidad": 0, "fecha": "2026-12-15"}]}]}, "mayor que cero"))
        for cambio, texto in malos:
            x = cartera_base()
            x.update(cambio)
            if texto is None:
                CAR.normalizar(x)
                continue
            with self.assertRaises(CAR.ErrorCartera, msg=texto) as e:
                CAR.normalizar(x)
            self.assertIn(texto, e.exception.mensaje)

    def test_documentos_y_planes_se_guardan(self):
        c = cartera_base()
        c["documentos"] = [{"tipo": "w8ben", "cuenta": "c1", "firmado": "2025-03-02", "estado": "vigente"}]
        c["planes"] = [{"nombre": "Vender MU", "ventas": [{"ticker": "mu", "cuenta": "c1", "cantidad": 5, "precio": None, "fecha": "2026-12-15"}]}]
        n = CAR.Cartera(self.d).guardar(c)
        d = n["documentos"][0]
        self.assertEqual((d["vence"], d["subido"], d["anio"]), ("2028-12-31", None, None))     # firmado en 2025 → vale hasta el 31-dic de 2025 + 3
        self.assertTrue(d["id"].startswith("d-"))
        self.assertEqual(n["planes"][0]["ventas"], [{"ticker": "MU", "cuenta": "c1", "cantidad": 5.0, "precio": None, "fecha": "2026-12-15"}])
        self.assertEqual(CAR.Cartera(self.d).leer()["documentos"], n["documentos"])

    def test_efectivo_con_saldo_declarado(self):
        c = cartera_base()
        c["cuentas"][0]["efectivo"] = {"saldo": 628.80, "fecha": "2026-11-12"}
        c["operaciones"] += [
            {"fecha": "2026-11-12", "tipo": "deposito", "cuenta": "c1", "cantidad": 999},                    # el mismo día del saldo: ya viene incluido
            {"fecha": "2026-11-13", "tipo": "deposito", "cuenta": "c1", "cantidad": 1500},                   # +1,500.00
            {"fecha": "2026-11-14", "tipo": "compra", "cuenta": "c1", "ticker": "THC", "cantidad": 5, "precio": 100, "comision": 1, "moneda": "USD", "tc": 20},  # −501.00
            {"fecha": "2026-11-15", "tipo": "dividendo", "cuenta": "c1", "ticker": "MU", "cantidad": 12, "precio": 0.5, "moneda": "USD", "tc": 20, "retencion_ext": 0.6},  # +5.40
            {"fecha": "2026-11-16", "tipo": "retiro", "cuenta": "c1", "cantidad": 100},                      # −100.00
        ]
        n = CAR.normalizar(c)
        e = CAR.efectivo(n)["c1"]
        # 628.80 + 1,500 − 501 + 5.40 − 100 = 1,533.20 (lo anterior al 12-nov y lo del propio 12-nov no cuenta)
        self.assertAlmostEqual(e["saldo"], 1533.20)
        self.assertEqual((e["declarado"], e["fecha"], e["avisos"]), (628.80, "2026-11-12", []))
        self.assertEqual([m["monto"] for m in e["movimientos"][:2]], [-100.0, 5.4])                          # lo más nuevo primero
        self.assertEqual(sum(1 for m in e["movimientos"] if m["cuenta_en_saldo"]), 4)
        # foto al 14-nov: 628.80 + 1,500 − 501 = 1,627.80
        self.assertAlmostEqual(CAR.efectivo(n, hasta="2026-11-14")["c1"]["saldo"], 1627.80)
        # foto al 31-ago (antes del saldo declarado): se deshace lo que pasó entre el 31-ago y el 12-nov: el depósito de 999 → 628.80 − 999 = −370.20
        self.assertAlmostEqual(CAR.efectivo(n, hasta="2026-08-31")["c1"]["saldo"], -370.20)

    def test_efectivo_sin_saldo_declarado(self):
        n = CAR.normalizar(cartera_con_venta())
        # +2,000 depósito − 800 compra (10 × 80) + 380 venta (4 × 95) + 2.70 dividendo (6 × 0.5 − 0.30) = 1,582.70
        self.assertAlmostEqual(CAR.efectivo(n)["c1"]["saldo"], 1582.70)
        sin_dep = cartera_con_venta()
        sin_dep["operaciones"] = [o for o in sin_dep["operaciones"] if o["tipo"] != "deposito"]
        e = CAR.efectivo(CAR.normalizar(sin_dep))["c1"]
        self.assertAlmostEqual(e["saldo"], -417.30)                          # −800 + 380 + 2.70: sale negativo → aviso
        self.assertIn("Actualiza tu saldo", e["avisos"][0])

    def test_comision_sugerida(self):
        c = cartera_base()
        c["cuentas"][0]["comision"] = {"por_accion": 0.005, "minimo": 1.0, "maximo_pct": 0.01}
        c["cuentas"].append({"id": "c2", "nombre": "GBM", "pais": "MX", "tipo": "casa_bolsa_mx", "moneda": "MXN", "comision": {"pct": 0.0025, "iva": 0.16},
                             "comision_venta": {"fija": 2.0}, "cargos_venta": "ninguno"})
        n = CAR.normalizar(c)
        f = lambda *a: CAR.comision_sugerida(n, *a)
        # 5 × 0.005 = 0.025 → no llega al mínimo → 1.00
        r = f("c1", "compra", 5, 646.95)
        self.assertEqual((r["comision"], r["moneda"], r["detalle"]), (1.0, "USD", "1.00 (mínimo)"))
        # 1,000 × 0.005 = 5.00 (monto 50,000; tope 1 % = 500: no aplica)
        self.assertEqual(f("IB", "compra", 1000, 50)["comision"], 5.0)
        # 1,000 × 0.005 = 5.00 pero el monto es 300 → tope 1 % = 3.00
        r = f("Interactive Brokers", "venta", 1000, 0.3)
        self.assertEqual((r["comision"], r["detalle"]), (3.0, "3.00 (tope de 1 % del monto)"))
        # GBM: 0.25 % de 200 × 60 = 12,000 → 30.00, más 16 % de IVA = 4.80 → 34.80
        r = f("c2", "compra", 200, 60)
        self.assertEqual((r["comision"], r["sin_iva"], r["iva"], r["detalle"]), (34.8, 30.0, 4.8, "30.00 (calculada) + 4.80 de IVA"))
        # la venta en GBM tiene su propia regla: 2.00 fijos
        r = f("gbm", "venta", 200, 60)
        self.assertEqual((r["comision"], r["regla"], r["cargos_venta"]), (2.0, "venta", "ninguno"))
        with self.assertRaises(CAR.ErrorCartera):
            f("no-existe", "compra", 1, 1)
        with self.assertRaises(CAR.ErrorCartera):
            f("c1", "dividendo", 1, 1)
        self.assertEqual(CAR.comision_sugerida(CAR.normalizar(cartera_base()), "c1", "compra", 5, 10)["detalle"], "sin comisión configurada")

    def test_los_impuestos_no_ven_depositos_ni_retiros(self):
        con = CAR.normalizar(cartera_con_venta())
        sin = copy.deepcopy(con)
        sin["operaciones"] = [o for o in sin["operaciones"] if o["tipo"] not in CAR.TIPOS_EFECTIVO]
        a, b = IMP.calcular(con, 2026, SIN_INFLACION), IMP.calcular(sin, 2026, SIN_INFLACION)
        self.assertEqual(a["totales"], b["totales"])
        self.assertEqual(a["avisos"], b["avisos"])
        self.assertFalse(any("incompletos" in x for x in a["avisos"]))       # ni siquiera avisa: no es una operación fiscal
        self.assertEqual(len(IMP.posiciones(con)["posiciones"]), 1)
        self.assertEqual(len(CAR.resumen(con)["posiciones"]), 1)             # un depósito tampoco es una posición


# ---------------------------------------------------------------------------
# B) El mapa
# ---------------------------------------------------------------------------
def biblioteca_mapa(d):
    """AAA: valuada por la persona (ingresos 1,000 → 1,200; utilidad 240; capital 800; pasivo 400; 100 acciones).
    BBB: mismos números, pero con los supuestos de fábrica (sin valuar)."""
    bib = mw.Biblioteca(d)
    cuentas = {"rev": {"2023": 1000, "2024": 1200}, "ni": {"2023": 200, "2024": 240}, "eq": {"2023": 700, "2024": 800},
               "tl": {"2023": 400, "2024": 400}, "ta": {"2023": 1100, "2024": 1200}, "cfo": {"2023": 250, "2024": 300},
               "capex": {"2023": -100, "2024": -100}, "shares": {"2023": 100, "2024": 100}, "div": {"2023": -20, "2024": -24}}
    ids = {}
    for t in ("AAA", "BBB"):
        r = bib.crear(t, "Empresa %s" % t, "Carpeta", "USD", 1)
        bib.guardar_cuentas(r["id"], cuentas, "prueba")
        ids[t] = r["id"]
    _, e = bib.leer(ids["AAA"], solo_id=True)
    e["supuestos"]["Normal"]["g5"] = 0.07                # la persona puso su supuesto → ya opina
    e["calif"]["Profitability"] = {"hist": 8, "ind": 6}  # 8 × 0.55 + 6 × 0.45 = 7.1
    e["calif"]["Growth"] = {"hist": 6, "ind": 4}         # 6 × 0.55 + 4 × 0.45 = 5.1   → promedio 6.1
    bib.guardar(e, id_url=ids["AAA"])
    return bib, ids


def fuente_mapa(precio=50.0, perfiles=None):
    return YahooFalso(
        fichas={"AAA": (precio, "USD", 49.0), "BBB": (30.0, "USD", 30.0), "MXN=X": (20.0, "MXN", 20.0)},
        # un cierre en cada fecha contra la que se compara el 29-nov-2026
        diarios={"AAA": [("2025-11-28", 10.0), ("2025-12-31", 80.0), ("2026-05-29", 100.0), ("2026-08-28", 20.0), ("2026-10-29", 25.0),
                         ("2026-11-20", 40.0), ("2026-11-27", 49.0)]},
        mensual={"AAA": [("2023-11", 12.5), ("2026-10", 26.0)]},
        perfiles=perfiles if perfiles is not None else {"AAA": ("Technology", "Semiconductors"), "BBB": ("Healthcare", "Una industria nueva")})


class PruebaMapa(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="mwt-")
        self.addCleanup(shutil.rmtree, self.d, True)
        self.bib, self.ids = biblioteca_mapa(self.d)
        self.cart = CAR.Cartera(self.d)

    def mapa(self, fuente):
        v = MAPA.Vivo(fuente)
        m = MAPA.Mapa(self.bib, self.cart, v)
        m.filas(hoy=HOY)                 # la primera vez no espera: encarga precios, historia y perfiles
        self.assertTrue(v.esperar(15))
        m.filas(hoy=HOY)                 # segunda vuelta: con los precios ya se encargan los perfiles
        self.assertTrue(v.esperar(15))
        return m, v

    def fila(self, m, t):
        return [f for f in m.filas(hoy=HOY)["filas"] if f["ticker"] == t][0]

    def valor(self):
        _, e = self.bib.leer(self.ids["AAA"], solo_id=True)
        V, _, _ = VAL.valorar(e)
        return V["iv"], V["sm"]

    def test_la_primera_llamada_no_espera_y_luego_se_completa(self):
        f = fuente_mapa()
        v = MAPA.Vivo(f)
        m = MAPA.Mapa(self.bib, self.cart, v)
        r = m.filas(hoy=HOY)
        self.assertEqual([x["ticker"] for x in r["filas"]], ["AAA", "BBB"])
        self.assertIsNone(r["filas"][0]["precio"])                           # todavía no llega nada: nunca se inventa
        self.assertEqual((r["filas"][0]["estado"], r["siguiente"]), ("sin_precio", 2))
        self.assertGreater(r["pendientes"], 0)
        self.assertEqual(r["periodos"], list(MAPA.PERIODOS))
        self.assertTrue(v.esperar(15))
        self.assertEqual(self.fila(m, "AAA")["precio"], 50.0)

    def test_fila_valuada_metricas_y_rendimientos(self):
        m, v = self.mapa(fuente_mapa(50.0))
        a = self.fila(m, "AAA")
        iv, sm = self.valor()
        self.assertTrue(a["tuya"])
        self.assertAlmostEqual(a["valor"], iv)
        self.assertAlmostEqual(a["compra"], sm)
        self.assertAlmostEqual(a["venta"], iv * 1.15)                        # tu valor + 15 % de margen
        self.assertEqual(a["dist"], round((50 / sm - 1) * 100, 1))
        self.assertEqual(a["potencial"], round((iv / 50 - 1) * 100, 1))
        # del último año del análisis: ROE 240/800 = 30 %; crecimiento 1,200/1,000 − 1 = 20 %; margen 240/1,200 = 20 %;
        # deuda 400/800 = 0.5; flujo libre 300 − 100 = 200 (el año anterior 150: creció); pagó dividendo; calificación 6.1.
        # con el precio: capitalización 50 × 100 = 5,000 → P/E 5,000/240 = 20.8; P/FCF 5,000/200 = 25.0
        # contra el cierre más alto del año (100): 50/100 − 1 = −50 %
        self.assertEqual(a["m"], {"roe": 30.0, "crec": 20.0, "margen": 20.0, "deuda": 0.5, "fcf_pos": True, "fcf_crece": True, "dividendo": True,
                                  "calif": 6.1, "pe": 20.8, "pfcf": 25.0, "max52": -50.0})
        self.assertEqual(a["cap_usd"], 5000.0)
        # rendimiento del precio (50) contra: ayer 49 → 2.04 %; hace una semana (cierre del 20-nov, el hábil anterior al 22) 40 → 25 %;
        # 29-oct 25 → 100 %; 28-ago (hábil anterior al 29) 20 → 150 %; 29-may 100 → −50 %; 31-dic-2025 80 → −37.5 %;
        # 28-nov-2025 10 → 400 %; hace 3 años, cierre de nov-2023 12.5 → 300 %; 5 y 10 años: sin historia → None
        self.assertEqual(a["perf"], {"1D": 2.04, "1S": 25.0, "1M": 100.0, "3M": 150.0, "6M": -50.0, "YTD": -37.5, "1A": 400.0, "3A": 300.0,
                                     "5A": None, "10A": None})
        self.assertEqual((a["tesis"], a["moneda"], a["cotiza"], a["carpeta"], a["tengo"], a["cuentas"], a["posicion_local"]),
                         ("sin", "USD", "AAA", "Carpeta", 0.0, [], None))
        # las mismas definiciones que la pestaña Mercado de la app («Hoy»)
        _, e = self.bib.leer(self.ids["AAA"], solo_id=True)
        M = VAL.mercado(e, 50.0)
        self.assertAlmostEqual(M["pe"][-1], 5000 / 240)
        self.assertAlmostEqual(M["pfcf"][-1], 25.0)
        self.assertAlmostEqual(M["cap"][-1], 5000.0)
        # solo los periodos que se piden
        self.assertEqual(list(m.filas(["1d", "YTD", "raro"], hoy=HOY)["filas"][0]["perf"]), ["1D", "YTD"])

    def test_veredicto_solo_si_la_valuo(self):
        m, _ = self.mapa(fuente_mapa())
        b = self.fila(m, "BBB")
        self.assertFalse(b["tuya"])
        self.assertEqual((b["estado"], b["valor"], b["compra"], b["venta"], b["dist"], b["potencial"]), ("sin_valuar", None, None, None, None, None))
        self.assertEqual(b["precio"], 30.0)                                  # el precio y las métricas sí salen
        self.assertEqual(b["m"]["roe"], 30.0)
        self.assertIsNone(b["m"]["calif"])                                   # sin calificar

    def test_estados_compra_casi_todavia_no_y_venta_solo_con_acciones(self):
        iv, sm = self.valor()
        venta = iv * 1.15
        casos = ((round(sm * 0.9, 2), "compra"), (round(sm * 1.10, 2), "casi"), (round(sm * 1.16, 2), "todavia_no"), (round(venta * 1.05, 2), "todavia_no"))
        for precio, esperado in casos:        # sin acciones nunca dice «venta», aunque el precio pase tu venta
            m, _ = self.mapa(fuente_mapa(precio))
            self.assertEqual(self.fila(m, "AAA")["estado"], esperado, precio)
        c = cartera_base()
        c["operaciones"] = [{"fecha": "2026-01-05", "tipo": "compra", "cuenta": "c1", "ticker": "AAA", "cantidad": 7, "precio": 20, "moneda": "USD", "tc": 18}]
        self.cart.guardar(c)
        p = round(venta * 1.05, 2)
        m, _ = self.mapa(fuente_mapa(p))
        a = self.fila(m, "AAA")
        self.assertEqual((a["estado"], a["tengo"], a["cuentas"]), ("venta", 7.0, ["c1"]))
        self.assertAlmostEqual(a["posicion_local"], round(7 * p * 20, 2))    # 7 acciones × precio × 20 pesos por dólar
        # un precio de venta puesto a mano manda
        c = self.cart.leer()
        c["objetivos"] = {self.ids["AAA"]: {"venta": p * 2}}
        self.cart.guardar(c)
        a = self.fila(m, "AAA")
        self.assertEqual((a["estado"], a["venta"], a["venta_manual"]), ("todavia_no", p * 2, True))

    def test_sin_precio_usa_el_guardado_y_lo_dice(self):
        _, e = self.bib.leer(self.ids["AAA"], solo_id=True)
        e["resumen"] = {"precio": 44.0, "tickerCotizacion": "AAA"}
        self.bib.guardar(e, id_url=self.ids["AAA"])
        v = MAPA.Vivo(YahooFalso(caido=True))
        m = MAPA.Mapa(self.bib, self.cart, v)
        m.filas(hoy=HOY)
        v.esperar(15)
        a, b = self.fila(m, "AAA"), self.fila(m, "BBB")
        self.assertEqual((a["precio"], a["precio_guardado"], a["fresco"], a["perf"]["1D"]), (44.0, True, False, None))
        self.assertEqual((b["precio"], b["estado"]), (None, "sin_valuar"))
        _, e = self.bib.leer(self.ids["AAA"], solo_id=True)
        self.assertNotIn("perfilEmpresa", e)                                 # sin red no se guarda un perfil vacío

    def test_perfil_se_guarda_una_vez_y_no_pisa_lo_corregido_a_mano(self):
        f = fuente_mapa()
        m, v = self.mapa(f)
        a, b = self.fila(m, "AAA"), self.fila(m, "BBB")
        self.assertEqual((a["industria"], a["sector"], a["pais"]), ("Semiconductores", "Tecnología", "Estados Unidos"))
        self.assertEqual((b["industria"], b["sector"]), ("Una industria nueva", "Salud"))     # lo que no tiene traducción se deja como viene
        _, e = self.bib.leer(self.ids["AAA"], solo_id=True)
        pe = e["perfilEmpresa"]
        self.assertEqual((pe["industria"], pe["sector"], pe["pais"], pe["cap_usd"], pe["manual"], pe["fecha"]),
                         ("Semiconductores", "Tecnología", "Estados Unidos", 5000, [], datetime.date.today().isoformat()))
        self.assertIn("Yahoo", pe["fuente"])
        self.assertEqual(e["supuestos"]["Normal"]["g5"], 0.07)               # guardar el perfil no toca nada más
        n = f.cuenta("/v1/finance/search")
        self.assertEqual(n, 2)                                               # una consulta por empresa
        m.filas(hoy=HOY)
        v.esperar(15)
        self.assertEqual(f.cuenta("/v1/finance/search"), n)                  # ya está guardado: no se vuelve a pedir este mes
        # la persona corrige el sector; un mes después la fuente dice otra cosa
        pe = MAPA.corregir_perfil(self.bib, self.ids["AAA"], {"sector": "Chips de memoria"})
        self.assertEqual(pe["manual"], ["sector"])
        _, e = self.bib.leer(self.ids["AAA"], solo_id=True)
        e["perfilEmpresa"]["fecha"] = "2026-01-01"                           # hace más de 30 días
        self.bib.guardar(e, id_url=self.ids["AAA"])
        f.perfiles["AAA"] = ("Healthcare", "Biotechnology")
        m.filas(hoy=HOY)
        self.assertTrue(v.esperar(15))
        a = self.fila(m, "AAA")
        self.assertEqual((a["sector"], a["industria"], a["perfil_manual"]), ("Chips de memoria", "Biotecnología", ["sector"]))
        self.assertEqual(f.cuenta("/v1/finance/search"), n + 1)
        # volver al automático
        self.assertEqual(MAPA.corregir_perfil(self.bib, self.ids["AAA"], {"sector": None})["manual"], [])
        with self.assertRaises(CAR.ErrorCartera):
            MAPA.corregir_perfil(self.bib, self.ids["AAA"], {"cap_usd": -1})

    def test_fusionar_perfil_y_pais(self):
        viejo = {"industria": "A", "sector": "B", "pais": "México", "cap_usd": 10.0, "manual": ["pais"]}
        n = MAPA.fusionar_perfil(viejo, {"industria": None, "sector": "C", "pais": "Estados Unidos", "cap_usd": 20.0}, "fuente", HOY)
        # industria: la fuente no trae nada → se queda; sector: cambia; país: corregido a mano → se queda
        self.assertEqual((n["industria"], n["sector"], n["pais"], n["cap_usd"], n["manual"], n["fecha"]), ("A", "C", "México", 20.0, ["pais"], "2026-11-29"))
        self.assertEqual(MAPA.pais_de("WALMEX.MX", "MXN")[0], "México")
        self.assertEqual(MAPA.pais_de("NEX.PA", "EUR")[0], "Francia")
        self.assertEqual(MAPA.pais_de("TSM", "TWD")[0], "Taiwán")            # cotiza en EE. UU. pero reporta en dólares taiwaneses
        self.assertEqual(MAPA.pais_de("MU", "USD")[0], "Estados Unidos")
        self.assertEqual(MAPA.pais_de("XYZ", "EUR")[0], None)                # el euro no dice de qué país: no se inventa
        self.assertEqual(MAPA.pais_de("XYZ", "EUR", "ES")[0], "España")      # salvo que la persona lo haya registrado

    def test_un_ticker_sin_sufijo_usa_el_simbolo_que_si_cotiza(self):
        # el análisis dice «ZZZ» con estados en pesos; la fuente solo conoce «ZZZ.MX»: precio, historia y país salen de ese símbolo
        r = self.bib.crear("ZZZ", "Empresa Zeta", "Carpeta", "MXN", 1)
        f = fuente_mapa()
        f.fichas["ZZZ.MX"] = (60.0, "MXN", 59.0)
        f.diarios["ZZZ.MX"] = [("2026-10-29", 40.0), ("2026-11-27", 59.0)]
        f.perfiles["ZZZ.MX"] = ("Consumer Defensive", "Discount Stores")
        m, v = self.mapa(f)
        m.filas(hoy=HOY)
        self.assertTrue(v.esperar(15))
        z = self.fila(m, "ZZZ")
        # 60 contra 40 del 29-oct → 50 % en un mes
        self.assertEqual((z["precio"], z["moneda"], z["perf"]["1M"], z["estado"]), (60.0, "MXN", 50.0, "sin_valuar"))
        self.assertEqual((z["industria"], z["sector"], z["pais"]), ("Tiendas de descuento", "Consumo básico", "México"))
        self.assertEqual(f.cuenta("/chart/ZZZ?range=2y"), 0)                 # no se pide historia de un símbolo que no existe

    def test_tesis(self):
        _, e = self.bib.leer(self.ids["BBB"], solo_id=True)
        e["tesis"] = {"estado": "final", "texto": "…"}
        self.bib.guardar(e, id_url=self.ids["BBB"])
        m, _ = self.mapa(fuente_mapa())
        self.assertEqual((self.fila(m, "AAA")["tesis"], self.fila(m, "BBB")["tesis"]), ("sin", "final"))


class PruebaHistoria(unittest.TestCase):
    def test_cierre_del_dia_habil_anterior_y_fin_de_mes(self):
        v = MAPA.Vivo(None)
        v.sembrar("X", diarios=[{"f": "2026-11-20", "c": 40.0}, {"f": "2026-11-23", "c": 41.0}], mensuales=[{"f": "2023-11-01", "c": 12.5}, {"f": "2023-10-01", "c": 11.0}])
        self.assertEqual(v.cierre("X", "2026-11-22"), (40.0, "2026-11-20"))  # domingo → el viernes
        self.assertEqual(v.cierre("X", "2026-11-23"), (41.0, "2026-11-23"))
        self.assertIsNone(v.cierre("X", "2026-12-15"))                       # más de 7 días sin dato: no se estira
        self.assertEqual(v.cierre("X", "2023-11-29"), (12.5, "2023-11"))     # fuera de la historia diaria: el fin de mes más cercano
        self.assertEqual(v.cierre("X", "2023-11-10"), (11.0, "2023-10"))     # a principios de mes, el cierre del mes anterior
        self.assertIsNone(v.cierre("X", "2020-01-15"))
        self.assertIsNone(v.cierre("NADA", "2026-11-22"))

    def test_fechas_de_cada_periodo(self):
        f = lambda p: MAPA.fecha_periodo(p, HOY).isoformat()
        self.assertEqual([f(p) for p in ("1S", "1M", "3M", "6M", "YTD", "1A", "3A", "5A", "10A")],
                         ["2026-11-22", "2026-10-29", "2026-08-29", "2026-05-29", "2025-12-31", "2025-11-29", "2023-11-29", "2021-11-29", "2016-11-29"])
        self.assertEqual(MAPA.fecha_periodo("1M", datetime.date(2026, 3, 31)).isoformat(), "2026-02-28")   # febrero no tiene 31
        self.assertIsNone(MAPA.fecha_periodo("1D", HOY))

    def test_tipo_de_cambio_en_los_dos_sentidos(self):
        v = MAPA.Vivo(None)
        v.poner("MXN=X", {"precio": 20.0, "moneda": "MXN"})                  # pesos por dólar
        v.poner("GBPUSD=X", {"precio": 1.25, "moneda": "USD"})               # dólares por libra
        self.assertEqual((v.fx("USD", "MXN"), v.fx("MXN", "USD"), v.fx("GBP", "USD"), v.fx("USD", "GBP"), v.fx("USD", "USD")), (20.0, 0.05, 1.25, 0.8, 1.0))
        self.assertIsNone(v.fx("USD", "JPY"))                                # sin dato no se inventa


# ---------------------------------------------------------------------------
# C) Patrimonio, rendimiento y plan de ventas
# ---------------------------------------------------------------------------
class PruebaPatrimonio(unittest.TestCase):
    def test_cuentas_y_patrimonio_de_hoy(self):
        c = CAR.normalizar(cartera_base())
        v = vivo_listo(c, fuente_cartera())
        rc = PAT.cuentas(c, v)
        f = rc["cuentas"][0]
        # invertido: 10 MU × 100 USD × 20 = 20,000 · efectivo: (2,000 − 800) = 1,200 USD × 20 = 24,000 · total 44,000
        # ganancia sin vender: 20,000 − costo (800 USD × 19 = 15,200) = 4,800
        self.assertEqual((f["invertido_local"], f["efectivo"], f["efectivo_local"], f["total_local"], f["ganancia_local"], f["peso"], f["avisos"]),
                         (20000.0, 1200.0, 24000.0, 44000.0, 4800.0, 1.0, []))
        self.assertEqual(rc["patrimonio"], {"invertido_local": 20000.0, "efectivo_local": 24000.0, "total_local": 44000.0, "completo": True, "moneda": "MXN"})

    def test_sin_precio_no_inventa(self):
        c = CAR.normalizar(cartera_base())
        v = MAPA.Vivo(YahooFalso(caido=True))
        PAT.preparar(c, v)
        v.esperar(10)
        rc = PAT.cuentas(c, v)
        self.assertEqual((rc["cuentas"][0]["invertido_local"], rc["cuentas"][0]["total_local"], rc["patrimonio"]["total_local"], rc["patrimonio"]["completo"]),
                         (None, None, None, False))
        self.assertIn("Sin precio de hoy de MU", " ".join(rc["cuentas"][0]["avisos"]))

    def test_patrimonio_en_el_tiempo(self):
        c = CAR.normalizar(cartera_base())
        v = vivo_listo(c, fuente_cartera())
        p = PAT.patrimonio(c, v, "6M", {"MU": "Tecnología"}, hoy=HOY)
        self.assertEqual([x["f"] for x in p["puntos"]], ["2026-08-31", "2026-09-30", "2026-10-31", "2026-11-29"])   # desde el mes de la primera operación
        ago, sep, octu, hoy = p["puntos"]
        # 31-ago: 10 × 90 × 19.5 = 17,550 invertido + 1,200 × 19.5 = 23,400 de efectivo = 40,950; aportado 2,000 × 19 = 38,000
        self.assertEqual((ago["valor"], ago["invertido"], ago["efectivo"], ago["aportado"]), (40950.0, 17550.0, 23400.0, 38000.0))
        # 30-sep: 10 × 85 × 20 = 17,000 + 24,000 = 41,000 · 31-oct (sábado → cierre del viernes 30): 10 × 100 × 20 + 24,000 = 44,000
        self.assertEqual((sep["valor"], octu["valor"], hoy["valor"], hoy["aportado"]), (41000.0, 44000.0, 44000.0, 38000.0))
        h = p["hoy"]
        # ganancia 44,000 − 38,000 = 6,000 → 15.79 % de lo aportado
        # hoy: MU subió de 98 a 100 → 20,000 × (1 − 98/100) = 400 → 400 / (44,000 − 400) = 0.92 %
        self.assertEqual((h["valor"], h["invertido"], h["efectivo"], h["aportado"], h["ganancia"], h["pct"], h["dia"], h["dia_pct"]),
                         (44000.0, 20000.0, 24000.0, 38000.0, 6000.0, 15.79, 400.0, 0.92))
        # 12 meses: hace un año no había nada (0) y entraron 38,000 → ganancia 6,000 sobre 0 + 38,000/2 = 31.58 %
        self.assertEqual(h["doce_meses"], {"ganancia": 6000.0, "pct": 31.58})
        self.assertEqual(p["reparto"]["cuenta"], [{"k": "IB", "pct": 100.0, "valor": 44000.0}])
        self.assertEqual([(x["k"], x["pct"]) for x in p["reparto"]["tipo"]], [("Efectivo", 54.5), ("Acciones", 45.5)])    # 24,000 y 20,000 de 44,000
        self.assertEqual([(x["k"], x["pct"]) for x in p["reparto"]["moneda"]], [("USD", 100.0)])
        self.assertEqual([(x["k"], x["pct"]) for x in p["reparto"]["sector"]], [("Efectivo", 54.5), ("Tecnología", 45.5)])
        self.assertEqual(p["concentracion"], {"ticker": "MU", "pct": 45.5, "alerta": True, "umbral": 25.0})
        self.assertTrue(p["completo"])
        self.assertEqual((p["moneda"], p["avisos"]), ("MXN", []))
        with self.assertRaises(CAR.ErrorCartera):
            PAT.patrimonio(c, v, "2 semanas", hoy=HOY)
        self.assertEqual(len(PAT.patrimonio(c, v, "1M", hoy=HOY)["puntos"]), 32)       # 31 días + hoy

    def test_sin_depositos_registrados_lo_aportado_sale_de_las_compras(self):
        c = cartera_base()
        c["operaciones"] = [o for o in c["operaciones"] if o["tipo"] != "deposito"]
        c = CAR.normalizar(c)
        v = vivo_listo(c, fuente_cartera())
        ap, avisos = PAT.aportado(c, v)
        self.assertEqual(ap, 15200.0)                                        # la compra: 800 USD × 19
        self.assertIn("no registraste depósitos", avisos[0])
        p = PAT.patrimonio(c, v, "6M", hoy=HOY)
        # el efectivo calculado sale negativo (−800 USD): no se resta; patrimonio = 20,000 invertido; ganancia 20,000 − 15,200
        self.assertEqual((p["hoy"]["valor"], p["hoy"]["efectivo"], p["hoy"]["ganancia"]), (20000.0, 0.0, 4800.0))
        self.assertTrue(any("Actualiza tu saldo" in a for a in p["avisos"]))

    def test_falta_historia_deja_el_punto_vacio(self):
        c = CAR.normalizar(cartera_base())
        f = fuente_cartera()
        f.diarios["MU"] = [("2026-10-30", 100.0), ("2026-11-27", 99.0)]      # no hay cierres de agosto ni septiembre
        v = vivo_listo(c, f)
        p = PAT.patrimonio(c, v, "6M", hoy=HOY)
        self.assertEqual([x["valor"] for x in p["puntos"]], [None, None, 44000.0, 44000.0])
        self.assertFalse(p["completo"])
        self.assertIn("MU", p["avisos"][0])

    def test_rendimiento_por_mes(self):
        c = CAR.normalizar(cartera_con_venta())
        v = vivo_listo(c, fuente_cartera())
        r = PAT.rendimiento(c, v, 2026, IMP, hoy=HOY)
        m = {x["m"]: x for x in r["meses"]}
        self.assertEqual(len(m), 11)                                         # enero a noviembre (el año va en noviembre)
        cero = {"sube_valor": 0.0, "ventas": 0.0, "dividendos": 0.0, "total": 0.0}
        self.assertEqual({k: m["2026-07"][k] for k in cero}, cero)
        # ganancia sin vender = valor − costo (1,520 pesos por acción: 80 USD × 19)
        # ago: 10 × 90 × 19.5 − 15,200 = 2,350                    → sube 2,350
        # sep: 10 × 85 × 20 − 15,200 = 1,800                      → sube −550
        # oct: quedan 6: 6 × 100 × 20 − 9,120 = 2,880             → sube 1,080; venta de 4: 4 × 95 × 19.8 − 4 × 1,520 = 1,444 → total 2,524
        # nov: igual que octubre (2,880)                          → sube 0; dividendo (6 × 0.5 − 0.3) × 20 = 54 → total 54
        self.assertEqual((m["2026-08"]["sube_valor"], m["2026-08"]["total"]), (2350.0, 2350.0))
        self.assertEqual((m["2026-09"]["sube_valor"], m["2026-09"]["total"]), (-550.0, -550.0))
        self.assertEqual((m["2026-10"]["sube_valor"], m["2026-10"]["ventas"], m["2026-10"]["total"]), (1080.0, 1444.0, 2524.0))
        self.assertEqual((m["2026-11"]["sube_valor"], m["2026-11"]["dividendos"], m["2026-11"]["total"]), (0.0, 54.0, 54.0))
        # por empresa: 2,880 sin vender + 1,444 de la venta + 54 de dividendo = 4,378
        self.assertEqual(r["empresas"], [{"ticker": "MU", "cuenta": "c1", "ganancia_local": 4378.0}])
        k = r["kpis"]
        self.assertEqual((k["sin_vender"], k["realizado"], k["ganancia_total"], k["realizado_anio"]), (2880.0, 1498.0, 4378.0, 2026))
        # 12 meses: valor de hoy = 6 × 100 × 20 + 1,582.70 × 20 = 43,654; entraron 38,000 → 5,654 / 19,000 = 29.76 %
        self.assertEqual(k["pct_12m"], 29.76)
        self.assertEqual(k["impuesto_estimado"], IMP.calcular(c, 2026)["totales"]["impuesto"])
        self.assertEqual(k["referencia"]["pct_12m"], 20.0)                   # S&P 500: 6,000 contra 5,000 de hace un año
        self.assertIn("S&P 500", k["referencia"]["nombre"])
        # sin año: los últimos 12 meses
        self.assertEqual([x["m"] for x in PAT.rendimiento(c, v, None, None, hoy=HOY)["meses"]][::11], ["2025-12", "2026-11"])

    def test_referencia_solo_si_se_puede(self):
        c = CAR.normalizar(cartera_con_venta())
        f = fuente_cartera()
        del f.fichas["^GSPC"]
        r = PAT.rendimiento(c, vivo_listo(c, f), 2026, None, hoy=HOY)
        self.assertIsNone(r["kpis"]["referencia"])
        self.assertIsNone(r["kpis"]["impuesto_estimado"])

    def test_si_vendieras_hoy(self):
        c = cartera_con_venta()
        c["operaciones"].append({"id": "vst", "fecha": "2026-09-01", "tipo": "compra", "cuenta": "c1", "ticker": "VST", "cantidad": 5, "precio": 200, "moneda": "USD", "tc": 20.0})
        c = CAR.normalizar(c)
        v = vivo_listo(c, fuente_cartera(), historia=False)
        estados = {"MU": {"estado": "todavia_no", "venta": 125.0}}
        r = PAT.vender_hoy(c, v, IMP, estados, hoy=HOY, tablas=SIN_INFLACION)
        mu, vst = r["posiciones"]
        # MU: 6 × 100 × 20 = 12,000; costo 6 × 1,520 = 9,120 → ganancia 2,880 → 10 % = 288 más de impuesto; te quedan 11,712
        self.assertEqual((mu["ticker"], mu["cuentas"], mu["acciones"], mu["vale_local"], mu["ganancia_local"], mu["impuesto"], mu["te_queda"], mu["plan"]),
                         ("MU", ["c1"], 6.0, 12000.0, 2880.0, 288.0, 11712.0, "mantener"))
        self.assertIn("25 %", mu["motivo"])                                  # le falta 25 % para tu venta (125 contra 100)
        # VST: 5 × 150 × 20 = 15,000; costó 5 × 200 × 20 = 20,000 → pérdida de 5,000. Con ella, la ganancia del año (1,444 de la
        # venta de octubre) queda en pérdida → el impuesto de esa venta (144.40) desaparece: «impuesto» −144.40; te quedan 15,144.40
        self.assertEqual((vst["vale_local"], vst["ganancia_local"], vst["impuesto"], vst["te_queda"], vst["plan"]), (15000.0, -5000.0, -144.4, 15144.4, "perdida_que_compensa"))
        # todo junto: 1,444 + 2,880 − 5,000 < 0 → tampoco hay impuesto por ventas: −144.40 (no es la suma de 288 y −144.40)
        t = r["total"]
        self.assertEqual((t["vale_local"], t["impuesto"]), (27000.0, -144.4))
        # efectivo: 2,000 − 800 + 380 + 2.70 − 1,000 = 582.70 USD × 20 = 11,654 → te queda 27,000 + 11,654 + 144.40
        self.assertEqual((t["efectivo_local"], t["te_queda"]), (11654.0, 38798.4))
        self.assertEqual(len(r["ideas"]), 1)
        self.assertIn("Estimado", r["nota"])
        # llegó a tu precio de venta → el plan dice vender
        r = PAT.vender_hoy(c, v, IMP, {"MU": {"estado": "venta", "venta": 95.0}}, hoy=HOY, tablas=SIN_INFLACION)
        self.assertEqual(r["posiciones"][0]["plan"], "vender")


# ---------------------------------------------------------------------------
# D) Impuestos: por cuenta, fechas y simulador
# ---------------------------------------------------------------------------
class PruebaImpuestosV2(unittest.TestCase):
    def setUp(self):
        self.c = CAR.normalizar(cartera_con_venta())

    def test_por_cuenta_y_paso_a_paso(self):
        r = IMP.calcular(self.c, 2026, SIN_INFLACION)
        d = IMP.detalle_cuentas(self.c, 2026, r, hoy=HOY)
        self.assertEqual(len(d["por_cuenta"]), 1)
        k = d["por_cuenta"][0]
        self.assertEqual((k["cuenta"], k["nombre"], k["quien_calcula"], k["regla"]),
                         ("c1", "Interactive Brokers", "Tú calculas · no da constancia", "México · 10 % · acción en el SIC"))
        venta, div, anual = k["renglones"]
        # venta de 4 MU: recibiste 4 × 95 × 19.8 = 7,524; costó 4 × 1,520 = 6,080; ganancia 1,444 → 10 % = 144.40
        self.assertEqual((venta["op_id"], venta["gano"], venta["impuesto"], venta["retenido"], venta["texto"]), ("ven", 1444.0, 144.4, 0.0, "Venta de 4 MU · 10 oct 2026"))
        self.assertEqual([(p["n"], p["texto"], p["valor"]) for p in venta["pasos"]],
                         [(1, "Lo que recibiste", 7524.0), (2, "Tu costo promedio", 6080.0), (3, "Costo actualizado por inflación", 6080.0),
                          (4, "Ganancia", 1444.0), (5, "Impuesto", 144.4), (6, "Cuándo se paga", None)])
        self.assertIn("4 × 95.00 = 380.00 USD × 19.8000", venta["pasos"][0]["detalle"])
        self.assertIn("30 abr 2027", venta["pasos"][5]["detalle"])
        # dividendo: 6 × 0.5 = 3 USD × 20 = 60; retenido afuera 0.3 × 20 = 6; base 54 → 10 % = 5.40, a pagar el 17-dic
        self.assertEqual((div["op_id"], div["gano"], div["impuesto"], div["por_pagar"], div["fecha_limite"]), ("div", 60.0, 5.4, 5.4, "2026-12-17"))
        # el mismo dividendo en la anual: no se pudo calcular (no diste tus demás ingresos) y no cuenta dos veces en «ganaste»
        self.assertEqual((anual["gano"], anual["impuesto"], anual["regimen"]), (0.0, None, "mx_dividendos_extranjeros_anual"))
        self.assertEqual((k["gano"], k["impuesto"], k["retenido"], k["completo"]), (1504.0, 149.8, 6.0, False))
        self.assertEqual(k["impuesto"], r["totales"]["impuesto"])            # la suma por cuenta da el total del motor
        self.assertEqual(d["resumen"], {"ventas": 1444.0, "dividendos": 60.0, "gano": 1504.0})
        pago = [t for t in k["te_toca"] if t["tipo"] == "pago"][0]
        self.assertEqual((pago["fecha"], pago["monto"], pago["vencido"], pago["dias"]), ("2026-12-17", 5.4, False, 18))
        fechas = {t["tipo"]: t for t in d["fechas"]}
        self.assertEqual(fechas["cierre"]["fecha"], "2026-12-31")
        # anual: lo que falta por pagar según el motor menos lo del día 17
        self.assertEqual((fechas["anual"]["fecha"], fechas["anual"]["monto"]), ("2027-04-30", round(r["totales"]["por_pagar"] - 5.4, 2)))
        self.assertEqual([t["fecha"] for t in d["fechas"]], sorted(t["fecha"] for t in d["fechas"]))

    def test_casa_de_bolsa_y_sic_por_confirmar(self):
        c = cartera_con_venta()
        c["valores"] = {}
        c["cuentas"].append({"id": "c2", "nombre": "GBM", "pais": "MX", "tipo": "casa_bolsa_mx", "moneda": "MXN"})
        c["operaciones"] += [{"fecha": "2026-01-10", "tipo": "compra", "cuenta": "c2", "ticker": "WALMEX", "cantidad": 100, "precio": 50, "moneda": "MXN"},
                             {"fecha": "2026-02-12", "tipo": "venta", "cuenta": "c2", "ticker": "WALMEX", "cantidad": 100, "precio": 60, "moneda": "MXN"}]
        c = CAR.normalizar(c)
        d = IMP.detalle_cuentas(c, 2026, IMP.calcular(c, 2026, SIN_INFLACION), hoy=HOY)
        ib, gbm = d["por_cuenta"]
        self.assertEqual(ib["regla"], "México · 10 % · SIC por confirmar")
        self.assertTrue(any(t["tipo"] == "confirmar" and "MU" in t["texto"] for t in ib["te_toca"]))
        # GBM: 100 × (60 − 50) = 1,000 de ganancia → 100 de impuesto
        self.assertEqual((gbm["quien_calcula"], gbm["regla"], gbm["gano"], gbm["impuesto"]), ("GBM calcula · te da constancia", "México · 10 % (art. 129)", 1000.0, 100.0))
        doc = [t for t in gbm["te_toca"] if t["tipo"] == "documento"][0]
        self.assertEqual((doc["fecha"], doc["fecha_aproximada"]), ("2027-02-15", True))

    def test_simular_diciembre_contra_enero(self):
        ventas = [{"ticker": "MU", "cuenta": "c1", "cantidad": 6, "precio": 100, "fecha": "2026-12-15", "tc": 20.0}]
        antes = json.dumps(self.c, sort_keys=True)
        s = IMP.simular(self.c, ventas, hoy=HOY, tablas=SIN_INFLACION)
        self.assertEqual(json.dumps(self.c, sort_keys=True), antes)          # no cambia la cartera
        hoy, dic, ene = s["escenarios"]
        # hoy: 144.40 de la venta de octubre + 5.40 del dividendo = 149.80
        self.assertEqual((s["base"]["impuesto_anio"], s["base"]["ganancia_anio"], hoy["clave"], hoy["efectivo_recibes"], hoy["se_paga"]),
                         (149.8, 1504.0, "hoy", None, "2027-04"))
        # diciembre: 6 × 100 × 20 = 12,000 − 9,120 = 2,880 de ganancia → +288 → 437.80 en 2026, se paga en abril de 2027
        self.assertEqual((dic["clave"], dic["anio"], dic["impuesto_anio"], dic["impuesto_extra"], dic["efectivo_recibes"], dic["se_paga"], dic["ganancia_anio"]),
                         ("fecha", 2026, 437.8, 288.0, 12000.0, "2027-04", 4384.0))
        # enero: 2026 se queda igual y los 288 pasan a 2027, que se paga en abril de 2028
        self.assertEqual((ene["clave"], ene["impuesto_anio"], ene["impuesto_extra"], ene["anio_siguiente"], ene["impuesto_anio_siguiente"], ene["se_paga_siguiente"],
                          ene["fecha_venta"]), ("enero", 149.8, 0.0, 2027, 288.0, "2028-04", "2027-01-02"))
        self.assertIn("sube 288.00 MXN", s["texto"][0])
        self.assertIn("abril de 2028", s["texto"][1])
        self.assertIn("No es asesoría fiscal", s["texto"][-1])

    def test_simular_con_venta_a_perdida(self):
        c = cartera_con_venta()
        c["operaciones"].append({"id": "vst", "fecha": "2026-09-01", "tipo": "compra", "cuenta": "c1", "ticker": "VST", "cantidad": 5, "precio": 200, "moneda": "USD", "tc": 20.0})
        c = CAR.normalizar(c)
        ventas = [{"ticker": "MU", "cuenta": "c1", "cantidad": 6, "precio": 100, "fecha": "2026-12-15", "tc": 20.0}]
        perdidas = [{"ticker": "VST", "cuenta": "c1", "cantidad": 5, "precio": 150, "tc": 20.0}]
        s = IMP.simular(c, ventas, perdidas, hoy=HOY, tablas=SIN_INFLACION)
        dic, ene = s["escenarios"][1], s["escenarios"][2]
        # 1,444 + 2,880 − 5,000 = −676 → sin impuesto por ventas: baja 144.40; recibes 12,000 + 15,000
        self.assertEqual((dic["impuesto_extra"], dic["efectivo_recibes"], dic["impuesto_anio"]), (-144.4, 27000.0, 5.4))
        self.assertIn("te ahorra 432.40 MXN", s["texto"][1])                 # 288 que no pagas + 144.40 que baja
        # en enero la pérdida se queda en 2026 (−3,556 pendientes) y se resta de la ganancia de 2027: 2,880 − 3,556 < 0 → 0
        self.assertEqual((ene["impuesto_extra"], ene["impuesto_anio_siguiente"]), (-144.4, 0.0))

    def test_simular_avisa_lo_que_falta(self):
        for ventas, texto in (([], "al menos una venta"),
                              ([{"ticker": "MU", "cuenta": "c1", "cantidad": 6, "precio": None, "fecha": "2026-12-15"}], "Falta el precio"),
                              ([{"ticker": "MU", "cuenta": "c1", "cantidad": 6, "precio": 100, "fecha": "2026-12-15"}], "Falta el tipo de cambio USD→MXN"),
                              ([{"ticker": "MU", "cuenta": "c1", "cantidad": 60, "precio": 100, "fecha": "2026-12-15", "tc": 20}], "tienes 6"),
                              ([{"ticker": "MU", "cuenta": "c1", "cantidad": 1, "precio": 100, "fecha": "pronto", "tc": 20}], "AAAA-MM-DD")):
            with self.assertRaises(ValueError) as e:
                IMP.simular(self.c, ventas, hoy=HOY, tablas=SIN_INFLACION)
            self.assertIn(texto, str(e.exception))


# ---------------------------------------------------------------------------
# E) Documentos
# ---------------------------------------------------------------------------
class PruebaDocumentos(unittest.TestCase):
    def cartera(self):
        c = cartera_con_venta()
        c["cuentas"] += [{"id": "c2", "nombre": "Charles Schwab", "pais": "US", "tipo": "broker_extranjero", "moneda": "USD"},
                         {"id": "c3", "nombre": "GBM", "pais": "MX", "tipo": "casa_bolsa_mx", "moneda": "MXN"}]
        c["documentos"] = [{"id": "d1", "tipo": "w8ben", "cuenta": "c2", "firmado": "2023-02-14", "estado": "vigente"},
                           {"id": "d2", "tipo": "w8ben", "cuenta": "c1", "firmado": "2025-03-02", "estado": "vigente"},
                           {"id": "d3", "tipo": "declaracion_anual", "anio": 2025, "estado": "guardado", "subido": "2026-04-22"}]
        return CAR.normalizar(c)

    def test_vencimiento_del_w8ben(self):
        self.assertEqual(CAR.vencimiento_w8ben("2015-09-30"), "2018-12-31")  # el ejemplo de las instrucciones del IRS
        self.assertEqual(CAR.vencimiento_w8ben("2023-02-14"), "2026-12-31")
        self.assertEqual(CAR.vencimiento_w8ben("2024-12-31"), "2027-12-31")
        self.assertIsNone(CAR.vencimiento_w8ben("ayer"))
        self.assertEqual(IMP.vencimiento_w8ben("2023-02-14").isoformat(), "2026-12-31")     # la misma regla que usa el motor de impuestos

    def test_dias_para_vencer_y_columnas(self):
        r = DOC.listar(self.cartera(), hoy=HOY)
        d = {x["id"]: x for x in r["documentos"]}
        # firmado el 14-feb-2023 → vence el 31-dic-2026: del 29-nov al 31-dic son 32 días → ya toca renovarlo (avisa 60 días antes)
        self.assertEqual((d["d1"]["vence"], d["d1"]["dias_para_vencer"], d["d1"]["columna"], d["d1"]["cuenta_nombre"]), ("2026-12-31", 32, "te_toca", "Charles Schwab"))
        # firmado el 02-mar-2025 → 31-dic-2028: 32 + 365 (2027) + 366 (2028, bisiesto) = 763 días
        self.assertEqual((d["d2"]["dias_para_vencer"], d["d2"]["columna"], d["d2"]["vencido"]), (763, "vigentes", False))
        self.assertEqual((d["d3"]["columna"], d["d3"]["titulo_completo"], d["d3"]["cuenta_nombre"]), ("guardados", "Declaración anual 2025", "SAT"))
        self.assertEqual(r["documentos"][0]["id"], "d1")                     # lo que toca hacer va primero
        vencido = DOC.listar(self.cartera(), hoy=datetime.date(2027, 1, 5))["documentos"]
        d1 = [x for x in vencido if x["id"] == "d1"][0]
        self.assertEqual((d1["dias_para_vencer"], d1["vencido"], d1["columna"]), (-5, True, "te_toca"))

    def test_sugeridos_no_se_guardan(self):
        c = self.cartera()
        c["documentos"] = [d for d in c["documentos"] if d["id"] != "d2"]    # Interactive Brokers se queda sin W-8BEN registrado
        pagos = [{"fecha": "2026-12-17", "monto": 5.4, "cuenta": "c1", "texto": "Pagar 5.40 MXN…"}]
        r = DOC.listar(c, hoy=HOY, pagos=pagos, fecha_anual=lambda a: IMP.fecha_anual("MX", a))
        sug = {(x["tipo"], x["cuenta"], x["anio"]): x for x in r["documentos"] if x["sugerido"]}
        w = sug[("w8ben", "c1", None)]
        self.assertEqual((w["estado"], w["columna"], w["sugerido"]), ("por_hacer", "te_toca", True))
        self.assertIn("30 %", w["motivo"])
        self.assertNotIn(("w8ben", "c2", None), sug)                         # Schwab ya tiene el suyo
        self.assertEqual(sug[("1042s", "c1", 2026)]["esperado"], "2027-03-15")              # cobró dividendos en 2026
        self.assertEqual((sug[("pago_dia_17", "c1", 2026)]["vence"], sug[("pago_dia_17", "c1", 2026)]["monto"], sug[("pago_dia_17", "c1", 2026)]["dias_para_vencer"]),
                         ("2026-12-17", 5.4, 18))
        self.assertEqual(sug[("declaracion_anual", None, 2026)]["vence"], "2027-04-30")
        self.assertNotIn(("declaracion_anual", None, 2025), sug)             # la de 2025 ya está guardada
        self.assertEqual(len(c["documentos"]), 2)                            # nada de lo sugerido entró a la cartera
        # con la fecha de firma del perfil (cartera versión 1) se propone ya llena, para confirmar
        c["perfil"]["w8ben_firma"] = "2025-03-02"
        w = [x for x in DOC.listar(c, hoy=HOY)["documentos"] if x["sugerido"] and x["tipo"] == "w8ben"][0]
        self.assertEqual((w["firmado"], w["vence"], w["estado"]), ("2025-03-02", "2028-12-31", "vigente"))

    def test_guia_del_w8ben(self):
        g = DOC.guia("W-8BEN")
        self.assertEqual((g["tipo"], g["url_descarga"]), ("w8ben", "https://www.irs.gov/pub/irs-pdf/fw8ben.pdf"))
        self.assertEqual([c["casilla"] for c in g["casillas"]], ["1", "2", "3", "4", "5", "6a", "6b", "7", "8", "9", "10", "Firma"])   # las del formato oficial
        for c in g["casillas"]:
            self.assertTrue(c["fuente"]["url"].startswith("https://www.irs.gov/"), c["casilla"])
            self.assertIn("Line" if c["casilla"] != "Firma" else "Part III", c["fuente"]["seccion"])
            self.assertFalse(c["sin_verificar"])
        self.assertIn("VACÍA", [c for c in g["casillas"] if c["casilla"] == "10"][0]["que_poner"])     # lo que dicen las instrucciones oficiales
        self.assertTrue([c for c in g["casillas"] if c["casilla"] == "6a"][0]["pista"]["sin_verificar"])
        for tipo in ("constancia_mx", "1042s", "pago_dia_17", "declaracion_anual"):
            x = DOC.guia(tipo)
            self.assertTrue(x["que_es"] and x["cuando"] and x["donde"] and x["fuentes"], tipo)
            self.assertTrue(all(f["url"].startswith("https://") for f in x["fuentes"]))
        self.assertEqual(DOC.guia("1042-S")["tipo"], "1042s")
        with self.assertRaises(CAR.ErrorCartera) as e:
            DOC.guia("pasaporte")
        self.assertEqual(e.exception.status, 404)
        self.assertEqual(set(DOC.guias()["guias"]) | {"otro"}, set(CAR.TIPOS_DOC))


# ---------------------------------------------------------------------------
# F) Lo que tu IA puede hacer (MCP): proponer, nunca aplicar
# ---------------------------------------------------------------------------
class PruebaIA(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="mwt-")
        self.addCleanup(shutil.rmtree, self.d, True)
        self.cart = CAR.Cartera(self.d)
        self.cart.guardar(cartera_base())
        self.mcp = mw.ServidorMCP(mw.Biblioteca(self.d), precios=YahooFalso())

    def llama(self, nombre, **args):
        r = self.mcp.manejar({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": nombre, "arguments": args}})["result"]
        return json.loads(r["content"][0]["text"]), bool(r.get("isError"))

    def test_las_herramientas_nuevas_estan_y_las_de_siempre_tambien(self):
        nombres = {t["name"] for t in self.mcp.manejar({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]}
        self.assertTrue({"cuentas_listar", "cuenta_proponer_config", "documento_guia", "listar_analisis", "guardar_cuentas", "precio"} <= nombres)
        r, err = self.llama("listar_analisis")
        self.assertFalse(err)

    def test_proponer_aceptar_por_partes_y_rechazar(self):
        r, err = self.llama("cuentas_listar")
        self.assertEqual((err, r["cuentas"][0]["nombre"]), (False, "Interactive Brokers"))
        self.assertNotIn("efectivo", r["cuentas"][0])                        # no enseña saldos
        sello = self.cart.sello()
        campos = {"plan": "Fijo", "comision.por_accion": 0.005, "comision.minimo": 1.0, "comision.maximo_pct": 0.01, "ret_dividendos": 0.10}
        # sin fuente no pasa; con una fuente que no es oficial, tampoco; un campo inventado, tampoco
        r, err = self.llama("cuenta_proponer_config", cuenta="Interactive Brokers", campos=campos, fuentes=[{"campo": "comision", "url": "https://www.interactivebrokers.com/en/pricing/commissions-stocks.php"}])
        self.assertTrue(err)
        self.assertIn("plan", r["error"])
        self.assertIn("ret_dividendos", r["error"])
        fuentes = [{"campo": "comision", "url": "https://www.interactivebrokers.com/en/pricing/commissions-stocks.php"},
                   {"campo": "plan", "url": "https://www.interactivebrokers.com/en/pricing/commissions-stocks.php"},
                   {"campo": "ret_dividendos", "url": "https://www.irs.gov/pub/irs-trty/mexico.pdf"}]
        r, err = self.llama("cuenta_proponer_config", cuenta="IB", campos=campos, fuentes=[dict(fuentes[0], url="https://www.reddit.com/r/ibkr")] + fuentes[1:])
        self.assertTrue(err)
        self.assertIn("no es una página oficial", r["error"])
        r, err = self.llama("cuenta_proponer_config", cuenta="IB", campos={"saldo": 5}, fuentes=fuentes)
        self.assertIn("No conozco estos campos", r["error"])
        r, err = self.llama("cuenta_proponer_config", cuenta="IB", campos={"comision.iva": 16}, fuentes=fuentes)
        self.assertIn("fracción", r["error"])                                # 16 no es una fracción: se rechaza antes de guardar
        r, err = self.llama("cuenta_proponer_config", cuenta="IB", campos=campos, fuentes=fuentes, nota="No encontré si cobra por inactividad.")
        self.assertFalse(err)
        self.assertEqual((r["estado"], r["propuesta"]["cuenta"], len(r["propuesta"]["campos"])), ("pendiente", "c1", 5))
        self.assertIn("No se aplicó nada", r["mensaje"])
        # la cartera NO cambió: ni su contenido ni su sello
        self.assertEqual(self.cart.sello(), sello)
        self.assertEqual(self.cart.leer()["cuentas"][0]["comision"]["por_accion"], 0.0)
        prop = CAR.Propuestas(self.d)
        pid = prop.pendientes()[0]["id"]
        self.assertEqual(self.llama("cuentas_listar")[0]["propuestas_pendientes"][0]["id"], pid)
        # la persona acepta «uno por uno»: primero solo el mínimo
        c = prop.resolver(self.cart, pid, "aceptar", ["comision.minimo"])
        q = c["cuentas"][0]
        self.assertEqual((q["comision"]["minimo"], q["comision"]["por_accion"], q["plan"]), (1.0, 0.0, ""))
        self.assertEqual([(f["campo"], f["url"], f["por"]) for f in q["fuentes"]],
                         [("comision.minimo", "https://www.interactivebrokers.com/en/pricing/commissions-stocks.php", "IA")])
        self.assertEqual(len(prop.pendientes()[0]["campos"]), 4)             # lo demás sigue pendiente
        c = prop.resolver(self.cart, pid, "aceptar")                         # y luego todo lo que falta
        q = c["cuentas"][0]
        self.assertEqual((q["comision"]["por_accion"], q["comision"]["maximo_pct"], q["plan"], q["ret_dividendos"], len(q["fuentes"])), (0.005, 0.01, "Fijo", 0.10, 5))
        self.assertEqual(prop.pendientes(), [])
        with self.assertRaises(CAR.ErrorCartera):
            prop.resolver(self.cart, pid, "aceptar")                         # ya no está pendiente
        # otra propuesta, y se rechaza: nada cambia
        self.llama("cuenta_proponer_config", cuenta="IB", campos={"plan": "Escalonado"}, fuentes=fuentes)
        pid2 = prop.pendientes()[0]["id"]
        c = prop.resolver(self.cart, pid2, "rechazar")
        self.assertEqual((c["cuentas"][0]["plan"], prop.pendientes()), ("Fijo", []))

    def test_guia_para_la_ia(self):
        r, err = self.llama("documento_guia")
        self.assertEqual((err, {g["tipo"] for g in r["guias"]}), (False, {"w8ben", "constancia_mx", "1042s", "pago_dia_17", "declaracion_anual"}))
        r, err = self.llama("documento_guia", tipo="w8ben")
        self.assertEqual((err, r["url_instrucciones"], len(r["casillas"])), (False, "https://www.irs.gov/instructions/iw8ben", 12))
        r, err = self.llama("documento_guia", tipo="visa")
        self.assertTrue(err)


# ---------------------------------------------------------------------------
# G) Rutas por HTTP sobre una biblioteca temporal
# ---------------------------------------------------------------------------
class PruebaRutasV2(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="mwt-")
        self.addCleanup(shutil.rmtree, self.d, True)
        self.bib, self.ids = biblioteca_mapa(self.d)
        hoy = datetime.date.today()
        self.hoy = hoy
        dia = lambda n: (hoy - datetime.timedelta(days=n)).isoformat()
        self.fuente = YahooFalso(
            fichas={"AAA": (50.0, "USD", 49.0), "BBB": (30.0, "USD", 30.0), "MXN=X": (20.0, "MXN", 20.0), "^GSPC": (6000.0, "USD", 5990.0)},
            diarios={"AAA": [(dia(400), 10.0, 9.0, 11.0), (dia(40), 40.0, 39.0, 42.5), (dia(3), 48.0, 47.0, 49.5)],
                     "MXN=X": [(dia(400), 19.0), (dia(40), 19.5), (dia(3), 20.0)], "^GSPC": [(dia(366), 5000.0)]},
            perfiles={"AAA": ("Technology", "Semiconductors")})
        self.srv = mw.crear_servidor(self.bib, puerto=0, precios=self.fuente)
        self.puerto = self.srv.server_address[1]
        self.assertNotEqual(self.puerto, 8765)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)
        self.c = CAR.vacia()
        self.c["cuentas"] = [{"id": "c1", "nombre": "Interactive Brokers", "pais": "US", "tipo": "broker_extranjero", "moneda": "USD",
                              "comision": {"por_accion": 0.005, "minimo": 1.0}}]
        self.c["valores"] = {"AAA": {"sic": True, "pais": "US"}}
        self.c["operaciones"] = [{"fecha": dia(60), "tipo": "deposito", "cuenta": "c1", "cantidad": 1000, "moneda": "USD", "tc": 19.0},
                                 {"fecha": dia(50), "tipo": "compra", "cuenta": "c1", "ticker": "AAA", "cantidad": 10, "precio": 40, "moneda": "USD", "tc": 19.0}]

    def api(self, metodo, ruta, cuerpo=None):
        req = urllib.request.Request("http://127.0.0.1:%d%s" % (self.puerto, ruta), method=metodo,
                                     data=json.dumps(cuerpo).encode("utf-8") if cuerpo is not None else None, headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            with e:
                return e.code, json.loads(e.read())

    def test_estado_y_cartera(self):
        self.assertTrue(self.api("GET", "/api/estado")[1]["inicio_v2"])
        st, j = self.api("GET", "/api/cartera")
        self.assertEqual((st, j["cartera"]["schema"], j["propuestas"], j["resumen"]["cuentas"]), (200, 2, [], []))
        st, j = self.api("PUT", "/api/cartera?espera=10", {"cartera": self.c})
        self.assertEqual(st, 200)
        f = j["resumen"]["cuentas"][0]
        # 10 × 50 × 20 = 10,000 invertido; efectivo 1,000 − 400 = 600 USD × 20 = 12,000; total 22,000; ganancia 10,000 − 400 × 19 = 2,400
        self.assertEqual((f["id"], f["invertido_local"], f["efectivo"], f["efectivo_local"], f["total_local"], f["ganancia_local"], f["peso"]),
                         ("c1", 10000.0, 600.0, 12000.0, 22000.0, 2400.0, 1.0))
        self.assertEqual(j["resumen"]["patrimonio"]["total_local"], 22000.0)
        self.assertEqual(j["resumen"]["efectivo"]["c1"]["saldo"], 600.0)
        self.assertEqual(len(j["resumen"]["posiciones"]), 1)                 # lo de siempre sigue ahí
        self.assertIn("banco", j["tipos_cuenta"])
        self.assertEqual(self.api("PUT", "/api/cartera?sello=viejo", {"cartera": j["cartera"]})[0], 409)
        mala = copy.deepcopy(self.c)
        mala["operaciones"][0]["cantidad"] = 0
        st, j2 = self.api("PUT", "/api/cartera", {"cartera": mala})
        self.assertEqual(st, 400)
        self.assertIn("depósito", j2["error"])
        # una cartera escrita como versión 1 se acepta igual
        v1 = {"schema": 1, "perfil": {"residencia": "MX"}, "cuentas": [{"id": "c1", "nombre": "X", "pais": "US", "tipo": "broker_us", "moneda": "USD"}], "operaciones": []}
        st, j3 = self.api("PUT", "/api/cartera", {"cartera": v1})
        self.assertEqual((st, j3["cartera"]["schema"], j3["cartera"]["cuentas"][0]["abrev"]), (200, 2, "X"))

    def test_comision_por_ruta(self):
        self.api("PUT", "/api/cartera", {"cartera": self.c})
        st, j = self.api("GET", "/api/cartera/comision?cuenta=c1&tipo=compra&cantidad=5&precio=646.95")
        self.assertEqual((st, j["comision"], j["moneda"], j["detalle"]), (200, 1.0, "USD", "1.00 (mínimo)"))
        st, j = self.api("GET", "/api/cartera/comision?cuenta=IB&cantidad=1000&precio=50")
        self.assertEqual((st, j["comision"]), (200, 5.0))
        self.assertEqual(self.api("GET", "/api/cartera/comision?cuenta=c1&cantidad=5")[0], 400)
        self.assertEqual(self.api("GET", "/api/cartera/comision?cuenta=zz&cantidad=5&precio=1")[0], 404)

    def test_mapa_y_perfil_por_ruta(self):
        self.api("PUT", "/api/cartera", {"cartera": self.c})
        st, j = self.api("GET", "/api/mapa?espera=15&periodos=1D,1M,1A")
        self.assertEqual((st, j["periodos"], [f["ticker"] for f in j["filas"]]), (200, ["1D", "1M", "1A"], ["AAA", "BBB"]))
        a, b = j["filas"]
        self.assertEqual((a["precio"], a["tuya"], a["tengo"], a["cuentas"], a["posicion_local"], a["perf"]["1D"], a["moneda"]),
                         (50.0, True, 10.0, ["c1"], 10000.0, 2.04, "USD"))
        self.assertIn(a["estado"], ("compra", "casi", "todavia_no", "venta"))
        self.assertEqual((b["estado"], b["valor"], b["dist"]), ("sin_valuar", None, None))
        self.assertIsInstance(j["siguiente"], int)
        for k in ("id", "ticker", "cotiza", "nombre", "carpeta", "industria", "sector", "pais", "moneda", "cap_usd", "precio", "mercado", "fresco", "tuya",
                  "valor", "compra", "venta", "dist", "potencial", "estado", "tengo", "posicion_local", "cuentas", "perf", "m", "tesis"):
            self.assertIn(k, a)                                              # todos los campos del contrato
        for k in ("roe", "crec", "margen", "deuda", "pe", "pfcf", "fcf_pos", "fcf_crece", "dividendo", "calif", "max52"):
            self.assertIn(k, a["m"])
        self.srv.v2["vivo"].esperar(15)
        st, j = self.api("GET", "/api/mapa?espera=15")                       # el perfil ya se guardó en el análisis
        a = j["filas"][0]
        self.assertEqual((a["industria"], a["sector"], a["pais"], a["cap_usd"]), ("Semiconductores", "Tecnología", "Estados Unidos", 5000.0))
        st, j = self.api("PUT", "/api/mapa/perfil/" + self.ids["AAA"], {"sector": "Mi sector"})
        self.assertEqual((st, j["perfilEmpresa"]["sector"], j["perfilEmpresa"]["manual"]), (200, "Mi sector", ["sector"]))
        self.assertEqual(self.api("GET", "/api/mapa")[1]["filas"][0]["sector"], "Mi sector")
        self.assertEqual(self.api("PUT", "/api/mapa/perfil/no-existe", {"sector": "x"})[0], 404)
        self.assertEqual(self.api("PUT", "/api/mapa/perfil/" + self.ids["AAA"], {})[0], 400)
        self.assertEqual(self.api("POST", "/api/mapa")[0], 405)

    def test_patrimonio_rendimiento_y_plan_por_ruta(self):
        self.api("PUT", "/api/cartera?espera=10", {"cartera": self.c})
        st, p = self.api("GET", "/api/patrimonio?rango=3M&espera=15")
        self.assertEqual(st, 200)
        # hoy: 22,000; aportado 1,000 × 19 = 19,000; ganancia 3,000
        self.assertEqual((p["moneda"], p["hoy"]["valor"], p["hoy"]["aportado"], p["hoy"]["ganancia"], p["hoy"]["dia"]), ("MXN", 22000.0, 19000.0, 3000.0, 200.0))
        self.assertEqual(p["puntos"][-1]["f"], self.hoy.isoformat())
        self.assertEqual(p["concentracion"]["ticker"], "AAA")
        for k in ("cuenta", "tipo", "moneda", "sector"):
            self.assertTrue(p["reparto"][k], k)
        self.assertIn("siguiente", p)
        self.assertEqual(self.api("GET", "/api/patrimonio?rango=siempre")[0], 400)
        st, r = self.api("GET", "/api/rendimiento?espera=15")
        self.assertEqual((st, len(r["meses"])), (200, 12))
        self.assertEqual((r["kpis"]["sin_vender"], r["kpis"]["referencia"]["pct_12m"]), (2400.0, 20.0))
        self.assertEqual(r["empresas"][0]["ticker"], "AAA")
        self.assertEqual(self.api("GET", "/api/rendimiento?anio=dosmil")[0], 400)
        st, v = self.api("GET", "/api/plan/vender-hoy?espera=15")
        self.assertEqual(st, 200)
        f = v["posiciones"][0]
        self.assertEqual((f["ticker"], f["cuentas"], f["vale_local"], f["ganancia_local"]), ("AAA", ["c1"], 10000.0, 2400.0))
        self.assertIn(f["plan"], ("mantener", "vender", "perdida_que_compensa"))
        self.assertIsNotNone(f["impuesto"])
        self.assertAlmostEqual(f["te_queda"], 10000.0 - f["impuesto"])
        self.assertIn("vale_local", v["total"])

    def test_impuestos_y_simular_por_ruta(self):
        c = copy.deepcopy(self.c)
        c["operaciones"].append({"fecha": (self.hoy - datetime.timedelta(days=5)).isoformat(), "tipo": "venta", "cuenta": "c1", "ticker": "AAA", "cantidad": 4,
                                 "precio": 48, "moneda": "USD", "tc": 20.0})
        self.api("PUT", "/api/cartera", {"cartera": c})
        anio = (self.hoy - datetime.timedelta(days=5)).year
        st, j = self.api("GET", "/api/impuestos?anio=%d" % anio)
        self.assertEqual(st, 200)
        self.assertTrue(j["regimenes"] and j["totales"])                     # lo de siempre
        k = j["por_cuenta"][0]
        self.assertEqual((k["cuenta"], k["quien_calcula"], len(k["renglones"])), ("c1", "Tú calculas · no da constancia", 1))
        self.assertEqual(k["renglones"][0]["pasos"][0]["texto"], "Lo que recibiste")
        self.assertEqual(k["renglones"][0]["pasos"][0]["valor"], 3840.0)      # 4 × 48 × 20
        self.assertTrue(any(t["tipo"] == "anual" for t in j["fechas"]))
        self.assertIn("te_toca", j)
        sello = self.api("GET", "/api/cartera")[1]["sello"]
        st, s = self.api("POST", "/api/impuestos/simular", {"ventas": [{"ticker": "AAA", "cuenta": "c1", "cantidad": 6, "precio": None, "fecha": self.hoy.isoformat()}]})
        self.assertEqual(st, 200, s)
        self.assertEqual([e["clave"] for e in s["escenarios"]], ["hoy", "fecha", "enero"])
        self.assertEqual(s["escenarios"][1]["efectivo_recibes"], 6000.0)      # 6 × 50 (precio de hoy) × 20 (tipo de cambio de hoy)
        self.assertEqual(len(s["supuestos"]), 2)                             # dice qué puso él: el precio y el tipo de cambio de hoy
        self.assertFalse(s["guardado"])
        self.assertEqual(self.api("GET", "/api/cartera")[1]["sello"], sello)  # simular no guarda nada
        st, s = self.api("POST", "/api/impuestos/simular", {"ventas": [{"ticker": "AAA", "cuenta": "c1", "cantidad": 60, "precio": 50, "fecha": self.hoy.isoformat()}]})
        self.assertEqual(st, 400)
        self.assertIn("tienes 6", s["error"])
        self.assertEqual(self.api("POST", "/api/impuestos/simular", {})[0], 400)
        self.assertEqual(self.api("GET", "/api/impuestos/simular")[0], 405)

    def test_documentos_por_ruta(self):
        c = copy.deepcopy(self.c)
        c["documentos"] = [{"tipo": "w8ben", "cuenta": "c1", "firmado": "%d-03-02" % (self.hoy.year - 1), "estado": "vigente"}]
        self.api("PUT", "/api/cartera", {"cartera": c})
        st, j = self.api("GET", "/api/documentos")
        self.assertEqual(st, 200)
        d = [x for x in j["documentos"] if not x["sugerido"]][0]
        vence = datetime.date(self.hoy.year + 2, 12, 31)
        self.assertEqual((d["tipo"], d["vence"], d["dias_para_vencer"], d["columna"]), ("w8ben", vence.isoformat(), (vence - self.hoy).days, "vigentes"))
        self.assertEqual(set(j["guias"]), {"w8ben", "constancia_mx", "1042s", "pago_dia_17", "declaracion_anual"})
        st, g = self.api("GET", "/api/documentos/guia/w8ben")
        self.assertEqual((st, g["url_descarga"], len(g["casillas"])), (200, "https://www.irs.gov/pub/irs-pdf/fw8ben.pdf", 12))
        self.assertEqual(self.api("GET", "/api/documentos/guia/visa")[0], 404)

    def test_precio_de_un_dia(self):
        d40, d38 = (self.hoy - datetime.timedelta(days=40)).isoformat(), (self.hoy - datetime.timedelta(days=38)).isoformat()
        st, j = self.api("GET", "/api/precio/dia?ticker=AAA&fecha=" + d40)
        self.assertEqual((st, j["fecha_usada"], j["cierre"], j["minimo"], j["maximo"], j["moneda"]), (200, d40, 40.0, 39.0, 42.5, "USD"))
        st, j = self.api("GET", "/api/precio/dia?ticker=AAA&fecha=" + d38)   # dos días después no hubo operaciones → el día hábil anterior
        self.assertEqual((st, j["fecha_usada"], j["cierre"]), (200, d40, 40.0))
        self.assertIn("día hábil anterior", j["nota"])
        self.assertEqual(self.api("GET", "/api/precio/dia?ticker=AAA&fecha=2999-01-01")[0], 400)
        self.assertEqual(self.api("GET", "/api/precio/dia?ticker=AAA&fecha=ayer")[0], 400)
        self.assertEqual(self.api("GET", "/api/precio/dia?ticker=NOEXISTE&fecha=" + d40)[0], 404)
        self.assertEqual(self.api("GET", "/api/precio/dia?ticker=AAA&fecha=%s" % (self.hoy - datetime.timedelta(days=900)).isoformat())[0], 404)
        self.assertEqual(self.api("GET", "/api/precio?ticker=AAA")[1]["precio"], 50.0)     # la ruta de precio de siempre sigue igual

    def test_propuesta_de_la_ia_se_acepta_en_la_app(self):
        self.api("PUT", "/api/cartera", {"cartera": self.c})
        mcp = mw.ServidorMCP(mw.Biblioteca(self.d), precios=self.fuente)
        r = mcp.manejar({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "cuenta_proponer_config", "arguments": {
            "cuenta": "Interactive Brokers", "campos": {"comision.maximo_pct": 0.01, "cargos_venta": "SEC + FINRA"},
            "fuentes": [{"campo": "comision", "url": "https://www.interactivebrokers.com/en/pricing/commissions-stocks.php"},
                        {"campo": "cargos_venta", "url": "https://www.sec.gov/"}]}}})["result"]
        self.assertFalse(r.get("isError"), r)
        st, j = self.api("GET", "/api/cartera")
        self.assertEqual(len(j["propuestas"]), 1)
        p = j["propuestas"][0]
        self.assertEqual((p["cuenta"], p["estado"], [(x["campo"], x["valor"], x["actual"]) for x in p["campos"]]),
                         ("c1", "pendiente", [("comision.maximo_pct", 0.01, None), ("cargos_venta", "SEC + FINRA", "")]))
        self.assertIsNone(j["cartera"]["cuentas"][0]["comision"]["maximo_pct"])           # todavía no se aplicó
        st, j = self.api("POST", "/api/cartera/propuestas/%s" % p["id"], {"accion": "aceptar"})
        self.assertEqual((st, j["propuestas"], j["cartera"]["cuentas"][0]["comision"]["maximo_pct"], j["cartera"]["cuentas"][0]["cargos_venta"]),
                         (200, [], 0.01, "SEC + FINRA"))
        self.assertEqual(len(j["cartera"]["cuentas"][0]["fuentes"]), 2)
        self.assertEqual(self.api("POST", "/api/cartera/propuestas/%s" % p["id"], {"accion": "aceptar"})[0], 404)
        self.assertEqual(self.api("POST", "/api/cartera/propuestas/x", {"accion": "quizá"})[0], 400)

    def test_lo_de_antes_sigue_funcionando(self):
        st, j = self.api("GET", "/api/screener")
        self.assertEqual((st, len(j["filas"])), (200, 2))
        self.assertEqual(self.api("GET", "/api/tc?fecha=2025-03-14&de=MXN&a=MXN")[1]["tc"], 1.0)
        self.assertEqual(self.api("GET", "/api/biblioteca")[0], 200)
        self.assertEqual(self.api("GET", "/api/no-existe")[0], 404)


# ---------------------------------------------------------------------------
# H) Velocidad con 200 análisis
# ---------------------------------------------------------------------------
class PruebaVelocidad(unittest.TestCase):
    def test_mapa_con_200_analisis(self):
        d = tempfile.mkdtemp(prefix="mwt-")
        self.addCleanup(shutil.rmtree, d, True)
        with open(os.path.join(AQUI, "..", "ejemplos", "DNUT.mwk.json"), encoding="utf-8-sig") as f:
            base = json.load(f)
        os.makedirs(os.path.join(d, "Muchas"))
        fichas = {"MXN=X": (20.0, "MXN", 20.0)}
        t0 = time.time()
        for i in range(200):
            a = dict(base, id="copia-%03d" % i, ticker="T%03d" % i, nombre="Copia %d" % i, carpeta="Muchas")
            a.pop("resumen", None)
            with open(os.path.join(d, "Muchas", "T%03d.mwk.json" % i), "w", encoding="utf-8") as f:
                json.dump(a, f)
            fichas["T%03d" % i] = (2.0 + i / 100.0, "MXN", 2.0)
        fuente = YahooFalso(fichas=fichas, perfiles={k: ("Consumer Cyclical", "Restaurants") for k in fichas})
        bib = mw.Biblioteca(d)
        v = MAPA.Vivo(fuente)
        m = MAPA.Mapa(bib, CAR.Cartera(d), v)
        t1 = time.time()
        r = m.filas()                      # en frío: lee los 200 archivos y NO espera a los precios
        frio = time.time() - t1
        self.assertEqual(len(r["filas"]), 200)
        self.assertGreater(r["pendientes"], 0)
        t2 = time.time()
        self.assertTrue(v.esperar(120))
        m.filas(perfiles=False)
        fondo = time.time() - t2
        tiempos = []
        for _ in range(5):
            t3 = time.time()
            r = m.filas(perfiles=False)
            tiempos.append(time.time() - t3)
        tibio = sorted(tiempos)[2]
        self.assertEqual(sum(1 for f in r["filas"] if f["precio"]), 200)
        self.assertTrue(all(f["tuya"] and f["valor"] for f in r["filas"]))
        sys.stderr.write("\n  [200 análisis de 110 KB] armar %.2f s · mapa en frío %.2f s · precios de fondo %.2f s · mapa ya caliente %.3f s\n"
                         % (t1 - t0, frio, fondo, tibio))
        self.assertLess(frio, 15.0)
        self.assertLess(tibio, 1.5)
        # los perfiles se guardan en segundo plano, de pocos en pocos, sin frenar al mapa
        t4 = time.time()
        m.filas()
        self.assertLess(time.time() - t4, 3.0)
        self.assertTrue(v.esperar(180))
        sys.stderr.write("  [200 perfiles guardados en segundo plano] %.2f s\n" % (time.time() - t4))
        self.assertEqual(sum(1 for f in m.filas(perfiles=False)["filas"] if f["sector"] == "Consumo discrecional"), 200)


# ---------------------------------------------------------------------------
# I) EN VIVO (opcional): solo corre si pones MW_EN_VIVO=1. Tres consultas a la fuente pública, ningún dato personal.
# ---------------------------------------------------------------------------
@unittest.skipUnless(os.environ.get("MW_EN_VIVO") == "1", "en vivo: corre con MW_EN_VIVO=1")
class PruebaEnVivo(unittest.TestCase):
    def test_perfil_historia_y_precio_de_un_dia(self):
        p = mw.Precios()
        try:
            perfil = MAPA.perfil_de_fuente(p, "MU")
            dia = V2.precio_dia(p, mw, "MU", (datetime.date.today() - datetime.timedelta(days=30)).isoformat())
        except (mw.MWError, mw._FallaRed) as e:
            self.skipTest("la red no dejó consultar: %s" % e)
        self.assertEqual((perfil["sector"], perfil["industria"]), ("Tecnología", "Semiconductores"))
        self.assertTrue(dia["minimo"] <= dia["cierre"] <= dia["maximo"])
        self.assertEqual(dia["moneda"], "USD")


if __name__ == "__main__":
    unittest.main(verbosity=1)
