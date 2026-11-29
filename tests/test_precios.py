# -*- coding: utf-8 -*-
"""Pruebas de los precios v17: encontrar solo el símbolo correcto, elegir entre bolsas, precio a mano,
conversión de moneda y razones de mercado por año fiscal.

Todo corre SIN red, con fuentes falsas (se cambia Precios._get). Al final hay unas pruebas EN VIVO, marcadas,
que se saltan solas si no hay internet o si pones MW_SIN_RED=1.

    python -I test_precios.py
    python -I test_precios.py PruebaResolver

La paridad con el motor de la app corre si hay Node y una app con el parche v17: la de repo/app/Meisterwerk.html
o la que diga la variable MW_HTML_PRECIOS.
"""

import copy
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request

AQUI = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app"))
PRUEBAS = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, AQUI)
import mw  # noqa: E402
import valuacion as VAL  # noqa: E402


# ---------------------------------------------------------------------------
# Fuentes falsas
# ---------------------------------------------------------------------------

def meta(simbolo, precio, moneda, bolsa="Mexico", nombre="", volumen=1000000, hora=None):
    return {"symbol": simbolo, "regularMarketPrice": precio, "currency": moneda, "fullExchangeName": bolsa, "exchangeName": bolsa[:3].upper(),
            "longName": nombre, "regularMarketVolume": volumen, "instrumentType": "EQUITY",
            "regularMarketTime": int(hora or time.time()), "gmtoffset": 0}


FICHAS = {
    "KOFUBL.MX": meta("KOFUBL.MX", 233.9, "MXN", "Mexico", "Coca-Cola FEMSA, S.A.B. de C.V."),
    "KOF": meta("KOF", 119.42, "USD", "NYSE", "Coca-Cola FEMSA, S.A.B. de C.V.", 300000),
    "COCSF": meta("COCSF", 11.9, "USD", "OTC Markets OTCPK", "Coca-Cola FEMSA S.A.B de CV", 500),
    "CFS5.F": meta("CFS5.F", 10.3, "EUR", "Frankfurt", "Coca-Cola FEMSA, S.A.B. de C.V.", 200),
    "ASURB.MX": meta("ASURB.MX", 534.04, "MXN", "Mexico", "Grupo Aeroportuario del Sureste, S. A. B. de C. V."),
    "ASR": meta("ASR", 271.5, "USD", "NYSE", "Grupo Aeroportuario del Sureste, S. A. B. de C. V.", 90000),
    "CEMEXCPO.MX": meta("CEMEXCPO.MX", 19.83, "MXN", "Mexico", "CEMEX, S.A.B. de C.V."),
    "SAP.DE": meta("SAP.DE", 195.64, "EUR", "XETRA", "SAP SE"),
    "SAP.TO": meta("SAP.TO", 44.75, "CAD", "Toronto", "Saputo Inc."),
    "ULVR.L": meta("ULVR.L", 5040, "GBp", "LSE", "Unilever PLC"),
    "MXN=X": meta("MXN=X", 19.627, "MXN", "CCY", "USD/MXN"),
    "VIEJA.MX": meta("VIEJA.MX", 50, "MXN", "Mexico", "Empresa Vieja", 10, hora=time.time() - 40 * 86400),
}
BUSCA_YAHOO = {
    "kofubl": [("KOFUBL.MX", "COCA-COLA FEMSA S.A.B. DE C.V.", "Mexico", "MEX")],
    "coca-cola femsa": [("KOF", "Coca Cola Femsa S.A.B. de C.V.", "NYSE", "NYQ"), ("KOFUBL.MX", "COCA-COLA FEMSA S.A.B. DE C.V.", "Mexico", "MEX"),
                        ("COCSF", "Coca-Cola FEMSA S.A.B de CV", "OTC Markets", "PNK"), ("CFS5.F", "Coca-Cola FEMSA", "Frankfurt", "FRA")],
    "asurb": [("ASURB.MX", "GPO AEROPORTUARIO DEL SURESTE S", "Mexico", "MEX")],
    "grupo aeroportuario del sureste": [("ASURB.MX", "GPO AEROPORTUARIO DEL SURESTE S", "Mexico", "MEX"), ("ASR", "Grupo Aeroportuario del Sureste", "NYSE", "NYQ")],
    "sapx": [("SAP.TO", "Saputo Inc.", "Toronto", "TOR")],
}
FT_HTML = ('<h1 class="mod-tearsheet-overview__header__name mod-tearsheet-overview__header__name--large">%s</h1>'
           '<div class="mod-tearsheet-overview__quote"><ul><li><span class="mod-ui-data-list__label" title="x">Price (%s)</span>'
           '<span class="mod-ui-data-list__value">%s</span></li></ul></div>'
           '<div class="mod-disclaimer">Data delayed at least 20 minutes, as of Nov 27 2026 20:59 GMT.</div>')
FT_FICHAS = {"KOFUBL:MEX": ("Coca-Cola Femsa SAB de CV", "MXN", "234.57"), "ULVR:LSE": ("Unilever PLC", "GBX", "5,040.00"),
             "RARA:MEX": ("Empresa Rara SAB", "MXN", "12.50")}
FT_BUSCA = {"empresa rara": [{"symbol": "RARA:MEX", "name": "Empresa Rara SAB", "isPrimary": True, "assetClass": "Equities"}]}


class PreciosDePrueba(mw.Precios):
    """Precios con Yahoo, Stooq y FT de mentira. `caido` = fuentes que fallan por red."""

    def __init__(self, caido=()):
        super().__init__(timeout=1)
        self.caido = set(caido)
        self.pedidos = []
        self.mensual = {}

    def _get(self, url):
        self.pedidos.append(url)
        u = urllib.parse.urlparse(url)
        q = urllib.parse.parse_qs(u.query)
        if "finance.yahoo.com" in u.netloc:
            if "yahoo" in self.caido:
                raise mw._FallaRed("sin conexión (prueba)")
            if u.path.startswith("/v1/finance/search"):
                lista = BUSCA_YAHOO.get(q["q"][0].lower(), [])
                return json.dumps({"quotes": [{"symbol": s, "longname": n, "exchDisp": b, "exchange": c, "quoteType": "EQUITY"} for s, n, b, c in lista]}).encode()
            sim = urllib.parse.unquote(u.path.rsplit("/", 1)[1])
            if q.get("interval") == ["1mo"]:
                if sim not in self.mensual:
                    raise mw._SinDatos("no conoce el ticker")
                return json.dumps({"chart": {"result": [self.mensual[sim]]}}).encode()
            if sim not in FICHAS:
                raise mw._SinDatos("no conoce el ticker")
            return json.dumps({"chart": {"result": [{"meta": FICHAS[sim], "timestamp": [], "indicators": {"quote": [{}]}}]}}).encode()
        if "markets.ft.com" in u.netloc:
            if "ft" in self.caido:
                raise mw._FallaRed("sin conexión (prueba)")
            if "searchsecurities" in u.path:
                return json.dumps({"data": {"security": FT_BUSCA.get(q["query"][0].lower(), [])}}).encode()
            s = q["s"][0]
            return (FT_HTML % FT_FICHAS[s]).encode() if s in FT_FICHAS else b"<html>sin datos</html>"
        if "stooq" in u.netloc:
            raise mw._FallaRed("no respondió a tiempo")
        raise AssertionError("URL inesperada en la prueba: " + url)

    def cuenta(self, trozo):
        return sum(1 for x in self.pedidos if trozo in x)


# ---------------------------------------------------------------------------
# A) Encontrar el símbolo
# ---------------------------------------------------------------------------

class PruebaResolver(unittest.TestCase):
    def test_sufijo_por_la_moneda_de_los_estados(self):
        p = PreciosDePrueba()
        r = p.precio("KOFUBL", moneda="MXN")
        self.assertEqual((r["ticker"], r["moneda"], r["precio"]), ("KOFUBL.MX", "MXN", 233.9))
        self.assertTrue(r["resuelto"])
        self.assertEqual((r["ticker_usado"], r["pedido"], r["fuente"]), ("KOFUBL.MX", "KOFUBL", "yahoo"))

    def test_sin_pistas_se_comporta_como_antes(self):
        p = PreciosDePrueba()
        with self.assertRaises(mw.NoEncontrado):
            p.precio("KOFUBL")
        self.assertEqual(p.cuenta("/v1/finance/search"), 0)  # sin pistas no busca en otras bolsas
        r = p.precio("KOFUBL.MX")  # un ticker que sí existe: directo, sin «resuelto»
        self.assertEqual(r["precio"], 233.9)
        self.assertNotIn("resuelto", r)

    def test_busca_por_ticker_aunque_la_moneda_sea_otra(self):
        # ASURB: estados en USD, pero la acción con ese símbolo cotiza en México, en pesos
        r = PreciosDePrueba().precio("ASURB", moneda="USD", nombre="Grupo Aeroportuario del Sureste")
        self.assertEqual((r["ticker"], r["moneda"]), ("ASURB.MX", "MXN"))
        self.assertIn("ASR", r["alternativas"])

    def test_orden_de_los_candidatos(self):
        p = PreciosDePrueba()
        mxn = p.buscar("Coca-Cola FEMSA", moneda="MXN")
        self.assertEqual(mxn[0]["ticker"], "KOFUBL.MX")           # misma moneda que los estados, primero
        self.assertEqual(mxn[-1]["ticker"], "COCSF")              # el mercado extrabursátil (OTC), al final
        self.assertEqual(set(mxn[0]), {"ticker", "nombre", "bolsa", "moneda", "precio", "hora", "fuente", "puntos"})
        usd = p.buscar("Coca-Cola FEMSA", moneda="USD")
        self.assertEqual(usd[0]["ticker"], "KOF")                 # con estados en dólares gana el listado en dólares
        self.assertLess([x["ticker"] for x in usd].index("KOF"), [x["ticker"] for x in usd].index("COCSF"))

    def test_cotizacion_vieja_baja_puntos(self):
        p = PreciosDePrueba()
        nueva, vieja = dict(p._ficha("KOFUBL.MX")), dict(p._ficha("VIEJA.MX"))
        self.assertGreater(p._puntos(nueva, "", "MXN", None, 0), p._puntos(dict(vieja, volumen=nueva["volumen"], precio=nueva["precio"]), "", "MXN", None, 0))

    def test_no_inventa(self):
        p = PreciosDePrueba()
        with self.assertRaises(mw.NoEncontrado) as c:
            p.precio("NOEXISTE9", moneda="MXN", nombre="Empresa Que No Existe")
        self.assertIn("No encontré", c.exception.mensaje)
        # el buscador devuelve OTRA empresa (Saputo) para «SAPX»: no se acepta, ni por símbolo ni por nombre
        with self.assertRaises(mw.NoEncontrado):
            p.precio("SAPX", moneda="EUR", nombre="SAP SE")
        with self.assertRaises(mw.MWError):
            p.buscar("")

    def test_cache_de_la_resolucion(self):
        p = PreciosDePrueba()
        p.precio("KOFUBL", moneda="MXN")
        n = p.cuenta("/v1/finance/search")
        self.assertGreater(n, 0)
        p._cache = {k: v for k, v in p._cache.items() if k[0] != "p"}  # se vence solo el precio (60 s), no la resolución
        r = p.precio("KOFUBL", moneda="MXN")
        self.assertEqual(r["ticker"], "KOFUBL.MX")
        self.assertEqual(p.cuenta("/v1/finance/search"), n)       # no volvió a buscar
        with self.assertRaises(mw.NoEncontrado):
            p.resolver("NOEXISTE9", moneda="MXN")
        m = p.cuenta("/v1/finance/search")
        with self.assertRaises(mw.NoEncontrado):
            p.resolver("NOEXISTE9", moneda="MXN")
        self.assertEqual(p.cuenta("/v1/finance/search"), m)       # lo que no existe también se recuerda un rato

    def test_financial_times_de_respaldo(self):
        p = PreciosDePrueba(caido=["yahoo"])
        r = p.precio("KOFUBL.MX")
        self.assertEqual((r["precio"], r["moneda"], r["fuente"], r["ticker"]), (234.57, "MXN", "ft", "KOFUBL.MX"))
        self.assertEqual(r["hora"], "2026-11-27T20:59+00:00")
        r = p.precio("ULVR.L")  # el FT da Londres en peniques (GBX): se pasa a libras
        self.assertEqual((r["precio"], r["moneda"]), (50.4, "GBP"))
        with self.assertRaises(mw.ErrorRed):  # todo caído: es un error de red, no «no existe»
            PreciosDePrueba(caido=["yahoo", "ft"]).precio("KOFUBL.MX")

    def test_candidato_que_solo_tiene_el_ft(self):
        r = PreciosDePrueba().buscar("Empresa Rara", moneda="MXN")
        self.assertEqual([(x["ticker"], x["precio"], x["moneda"], x["fuente"]) for x in r], [("RARA.MX", 12.5, "MXN", "ft")])

    def test_peniques_de_yahoo(self):
        r = PreciosDePrueba().precio("ULVR.L")
        self.assertEqual((r["precio"], r["moneda"]), (50.4, "GBP"))

    def test_historico_mensual_y_splits(self):
        p = PreciosDePrueba()
        t = lambda a, m, d, h=0: int((mw.datetime(a, m, d, h) - mw.datetime(1970, 1, 1)).total_seconds())
        off = -18000  # Nueva York en invierno; las barras de verano empiezan una hora «antes»
        p.mensual["ZZZ"] = {"meta": {"currency": "USD", "gmtoffset": off},
                            "timestamp": [t(2022, 6, 1, 4), t(2022, 7, 1, 4), t(2022, 12, 1, 5), t(2022, 12, 30, 21)],
                            "indicators": {"quote": [{"close": [10.0, 11.0, None, 13.5]}]},
                            "events": {"splits": {"1": {"date": t(2022, 6, 6, 13), "numerator": 20.0, "denominator": 1.0}}}}
        h = p.historico_mensual("zzz")
        self.assertEqual(h["precios"], [{"f": "2022-06-01", "c": 10}, {"f": "2022-07-01", "c": 11}, {"f": "2022-12-01", "c": 13.5}])
        self.assertEqual((h["ticker"], h["moneda"], h["splits"]), ("ZZZ", "USD", [{"f": "2022-06-06", "r": 20}]))
        with self.assertRaises(mw.NoEncontrado):
            p.historico_mensual("NOEXISTE9")
        self.assertIsNone(p.cierre_fiscal("no-es-un-cik"))


# ---------------------------------------------------------------------------
# Rutas HTTP
# ---------------------------------------------------------------------------

class PruebaHTTPPrecios(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="mw-precios-")
        self.precios = PreciosDePrueba()
        self.srv = mw.crear_servidor(mw.Biblioteca(self.tmp), 0, html=os.path.join(self.tmp, "no.html"), precios=self.precios)
        self.url = "http://127.0.0.1:%d" % self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.abrir = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def get(self, ruta):
        try:
            with self.abrir.open(self.url + ruta, timeout=15) as r:
                return r.status, json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            raw = e.read()
            e.close()
            return e.code, json.loads(raw.decode("utf-8"))

    def test_rutas(self):
        st, d = self.get("/api/precio?ticker=KOFUBL.MX")
        self.assertEqual((st, d["precio"], d["moneda"]), (200, 233.9, "MXN"))
        st, d = self.get("/api/precio?ticker=KOFUBL")
        self.assertEqual(st, 404)
        self.assertIn("No encontré precio", d["error"])
        st, d = self.get("/api/precio?ticker=KOFUBL&moneda=MXN&nombre=" + urllib.parse.quote("Coca Cola Femsa"))
        self.assertEqual((st, d["resuelto"], d["ticker_usado"], d["ticker"]), (200, True, "KOFUBL.MX", "KOFUBL.MX"))
        st, d = self.get("/api/precio/buscar?q=" + urllib.parse.quote("Coca-Cola FEMSA") + "&moneda=MXN")
        self.assertEqual(st, 200)
        self.assertEqual(d[0]["ticker"], "KOFUBL.MX")
        self.assertEqual({"ticker", "nombre", "bolsa", "moneda", "precio", "fuente"} - set(d[0]), set())
        st, d = self.get("/api/precio/buscar?q=")
        self.assertEqual(st, 400)
        st, d = self.get("/api/historico?ticker=NOEXISTE9&intervalo=1mo")
        self.assertEqual(st, 404)


# ---------------------------------------------------------------------------
# B) y C) Lo que se guarda en el análisis y la conversión de moneda
# ---------------------------------------------------------------------------

def ahora_iso():
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime())


def analisis(ticker="PRUE", moneda="MXN", escala=1000, anios=("2021", "2022", "2023"), **mas):
    """Un análisis mínimo y redondo: utilidad 50, 60 y 70 (en miles) y 1,000 acciones cada año."""
    n = len(anios)
    v = lambda *xs: dict(zip(anios, xs))
    serie = lambda a, paso: v(*[a + paso * i for i in range(n)])
    e = {"id": "prueba-" + ticker.lower(), "ticker": ticker, "nombre": "Empresa de Prueba", "moneda": moneda, "escala": escala, "anios": list(anios),
         "estados": {"is": [{"id": "rev", "v": serie(500, 100)}, {"id": "ni", "v": serie(50, 10)}, {"id": "op", "v": serie(80, 10)},
                            {"id": "sh", "v": v(*[1000] * n)}],
                     "bs": [{"id": "eq", "v": serie(200, 50)}, {"id": "tl", "v": serie(300, 0)}, {"id": "cash", "v": serie(100, 0)}],
                     "cf": [{"id": "cfo", "v": serie(90, 10)}, {"id": "capex", "v": serie(-30, 0)}, {"id": "div", "v": serie(-10, -2)},
                            {"id": "da", "v": serie(20, 0)}]},
         "mapeo": {"rev": [{"l": "rev"}], "ni": [{"l": "ni"}], "opInc": [{"l": "op"}], "shares": [{"l": "sh"}], "eq": [{"l": "eq"}],
                   "tl": [{"l": "tl"}], "cash": [{"l": "cash"}], "cfo": [{"l": "cfo"}], "capex": [{"l": "capex"}], "div": [{"l": "div"}],
                   "da": [{"l": "da"}]},
         "supuestos": {}, "sel": {}}
    e.update(mas)
    return e


def cot(ticker, moneda, anterior, modo="manual", **mas):
    return {"cotizacion": dict({"ticker": ticker, "moneda": moneda, "tickerAnterior": anterior, "modo": modo}, **mas)}


class PruebaContexto(unittest.TestCase):
    def test_directo_y_sufijo(self):
        c = VAL.contexto(analisis("KOFUBL", "MXN"))
        self.assertEqual((c["ticker"], c["moneda"], c["convierte"], c["tickerFX"], c["via"]), ("KOFUBL", "MXN", False, "", "directo"))
        c = VAL.contexto(analisis("CEMEXCPO.MX", "USD"))  # la bolsa cotiza en pesos y los estados están en dólares
        self.assertEqual((c["moneda"], c["monedaEstados"], c["cruzada"], c["tickerFX"], c["fxInversa"], c["via"]),
                         ("MXN", "USD", True, "MXN=X", True, "sufijo"))
        c = VAL.contexto(analisis("WALMEX.MX", "MXN"))
        self.assertFalse(c["convierte"])
        c = VAL.contexto(analisis("BRK.B", "USD"))  # «.B» no es una bolsa
        self.assertEqual((c["moneda"], c["convierte"]), ("USD", False))

    def test_la_eleccion_manual_siempre_gana(self):
        e = analisis("KOFUBL", "MXN", fuenteDatos=cot("KOF", "USD", "KOFUBL"))
        c = VAL.contexto(e)
        self.assertEqual((c["ticker"], c["moneda"], c["cruzada"], c["tickerFX"], c["fxInversa"], c["via"]), ("KOF", "USD", True, "MXN=X", False, "elegido"))
        # ni una cotización recién llegada de otro símbolo, ni el sufijo, la cambian
        self.assertEqual(VAL.contexto(e, {"ticker": "KOFUBL.MX", "pedido": "KOFUBL", "moneda": "MXN"})["ticker"], "KOF")
        e = analisis("SAP.DE", "EUR", fuenteDatos=cot("SAP", "USD", "SAP.DE"))
        self.assertEqual(VAL.contexto(e)["moneda"], "USD")
        # lo que encontró el programa solo (auto) también se usa, y se distingue de lo elegido
        self.assertEqual(VAL.contexto(analisis("KOFUBL", "MXN", fuenteDatos=cot("KOFUBL.MX", "MXN", "KOFUBL", "auto")))["via"], "auto")

    def test_la_eleccion_es_de_ese_ticker(self):
        # si en Propiedades se cambia el ticker, una elección hecha para el anterior ya no aplica
        c = VAL.contexto(analisis("OTRA", "MXN", fuenteDatos=cot("KOF", "USD", "KOFUBL")))
        self.assertEqual((c["ticker"], c["moneda"], c["via"]), ("OTRA", "MXN", "directo"))
        self.assertEqual(VAL.contexto(analisis("X", "MXN", fuenteDatos="texto viejo"))["ticker"], "X")
        self.assertEqual(VAL.contexto(analisis("X", "MXN", fuenteDatos=None))["ticker"], "X")

    def test_referencias_que_ya_existian(self):
        # como las de la biblioteca: misma moneda, con tickerAnterior (TSM → 2330.TW)
        e = analisis("2330.TW", "TWD", fuenteDatos={"cotizacion": {"ticker": "2330.TW", "moneda": "TWD", "tickerAnterior": "TSM"}})
        c = VAL.contexto(e)
        self.assertEqual((c["ticker"], c["moneda"], c["convierte"], c["via"]), ("2330.TW", "TWD", False, "guardado"))
        c = VAL.contexto(analisis("TSM", "TWD"))  # el ADR de fábrica sigue igual
        self.assertEqual((c["adr"], c["ratio"], c["tickerFX"], c["moneda"], c["fxInversa"]), (True, 5, "TWD=X", "USD", False))

    def test_la_cotizacion_en_vivo_corrige_la_moneda(self):
        e = analisis("ASURB", "USD")
        self.assertFalse(VAL.contexto(e)["convierte"])
        c = VAL.contexto(e, {"ticker": "ASURB.MX", "pedido": "ASURB", "moneda": "MXN"})
        self.assertEqual((c["ticker"], c["moneda"], c["tickerFX"], c["fxInversa"]), ("ASURB", "MXN", "MXN=X", True))

    def test_par_de_monedas(self):
        self.assertEqual(VAL.par_fx("USD", "TWD"), ("TWD=X", False))      # TWD por 1 USD
        self.assertEqual(VAL.par_fx("MXN", "USD"), ("MXN=X", True))       # MXN por 1 USD: hay que voltearlo
        self.assertEqual(VAL.par_fx("EUR", "USD"), ("EURUSD=X", False))
        self.assertEqual(VAL.par_fx("DKK", "EUR"), ("EURDKK=X", True))
        self.assertEqual(VAL.par_fx("KRW", "JPY"), ("JPYKRW=X", True))


class PruebaConversion(unittest.TestCase):
    def setUp(self):
        self.base = VAL.valuacion(analisis("PRUE", "USD"))

    def test_bolsa_en_otra_moneda(self):
        e = analisis("CEMEXCPO.MX", "USD")
        V, c, aviso = VAL.valorar(e, 19.627)  # el precio de MXN=X: pesos por dólar
        self.assertEqual(aviso, "")
        self.assertAlmostEqual(V["iv"], self.base["iv"] * 19.627, places=9)
        self.assertAlmostEqual(V["sm"], self.base["sm"] * 19.627, places=9)
        m = V["escenarios"]["Pesimista"]["metodos"]["Value"]
        self.assertAlmostEqual(m["iv10"], self.base["escenarios"]["Pesimista"]["metodos"]["Value"]["iv10"] * 19.627, places=9)
        # número a mano: FCF 2023 = 110 − 30 = 80 mil ÷ 1,000 acciones = 80 USD por acción; 5 años al 10 %, múltiplo 15, descuento 12 %
        cf = [80 * 1.1 ** t for t in range(1, 6)]
        iv = sum(x / 1.12 ** (i + 1) for i, x in enumerate(cf)) + cf[4] * 15 / 1.12 ** 5
        self.assertAlmostEqual(self.base["iv"], iv, places=9)
        self.assertAlmostEqual(V["iv"], iv * 19.627, places=6)

    def test_sin_tipo_de_cambio_no_inventa(self):
        V, c, aviso = VAL.valorar(analisis("CEMEXCPO.MX", "USD"))
        self.assertIsNone(V["iv"])
        self.assertIsNone(V["sm"])
        self.assertIn("tipo de cambio", aviso)
        V, c, aviso = VAL.valorar(analisis("CEMEXCPO.MX", "USD", sel={"tipo": "Cashflows"}), 19.627)
        self.assertIsNone(V["iv"])
        self.assertIn("Shares", aviso)

    def test_tipo_de_cambio_guardado(self):
        fx = {"ticker": "MXN=X", "base": "MXN", "cotizada": "USD", "tasa": 1 / 19.627, "hora": ahora_iso(), "inversa": True}
        V, _, _ = VAL.valorar(analisis("CEMEXCPO.MX", "USD", cambioCotizacion=fx))
        self.assertAlmostEqual(V["iv"], self.base["iv"] * 19.627, places=6)
        viejo = dict(fx, hora="2020-01-01T10:00:00")
        self.assertIsNone(VAL.valorar(analisis("CEMEXCPO.MX", "USD", cambioCotizacion=viejo))[0]["iv"])          # caducó
        otro = dict(fx, base="EUR")
        self.assertIsNone(VAL.valorar(analisis("CEMEXCPO.MX", "USD", cambioCotizacion=otro))[0]["iv"])           # es de otro par
        mano = {"ticker": "MANUAL", "base": "MXN", "cotizada": "USD", "tasa": 0.05, "hora": "2020-01-01T10:00:00", "manual": True}
        V, _, _ = VAL.valorar(analisis("CEMEXCPO.MX", "USD", cambioCotizacion=mano))                              # el escrito a mano no caduca
        self.assertAlmostEqual(V["iv"], self.base["iv"] / 0.05, places=6)

    def test_gdr_con_otra_moneda_y_acciones_por_titulo(self):
        e = analisis("SMSNN", "USD", fuenteDatos=cot("SMSN.IL", "USD", "SMSNN", accionesPorUnidad=25))
        V, c, _ = VAL.valorar(e)
        self.assertEqual((c["ratio"], c["cruzada"], c["convierte"]), (25, False, True))
        self.assertAlmostEqual(V["iv"], self.base["iv"] * 25, places=9)
        e = analisis("SMSNN", "USD", fuenteDatos=cot("SMSNN.MX", "MXN", "SMSNN", accionesPorUnidad=25))
        self.assertAlmostEqual(VAL.valorar(e, 20.0)[0]["iv"], self.base["iv"] * 25 * 20, places=6)

    def test_adr_como_siempre(self):
        e = analisis("TSM", "TWD")
        local = VAL.valuacion(e)
        V, c, _ = VAL.valorar(e, 32.979)
        self.assertAlmostEqual(V["iv"], local["iv"] * 5 / 32.979, places=9)
        V, _, aviso = VAL.valorar(e)
        self.assertIsNone(V["iv"])
        self.assertIn("USD", aviso)

    def test_cotizacion_recibida_en_otra_moneda(self):
        e = analisis("ASURB", "USD")
        q = {"ticker": "ASURB.MX", "pedido": "ASURB", "moneda": "MXN"}
        V, c, aviso = VAL.valorar(e, None, q)   # sin tipo de cambio: no compara pesos contra dólares
        self.assertIsNone(V["iv"])
        self.assertTrue(aviso)
        V, c, aviso = VAL.valorar(e, 19.627, q)
        self.assertAlmostEqual(V["iv"], self.base["iv"] * 19.627, places=6)


class PruebaEleccionEstable(unittest.TestCase):
    def test_actualizar_datos_no_borra_la_eleccion(self):
        """Volver a traer los estados (SEC) reescribe fuenteDatos, pero la cotización elegida se queda."""
        sys.path.insert(0, PRUEBAS)
        import test_mw
        tmp = tempfile.mkdtemp(prefix="mw-precios-")
        self.addCleanup(shutil.rmtree, tmp, True)
        bib, sec = mw.Biblioteca(tmp), test_mw.SecFalsa()
        bib.llenar_sec("PRUE", sec=sec)
        _, e = bib.leer("PRUE")
        elegida = {"ticker": "PRUE.MX", "moneda": "MXN", "tickerAnterior": "PRUE", "modo": "manual", "precioManual": True}
        e["fuenteDatos"]["cotizacion"] = dict(elegida)
        e["precioActual"], e["precioManualMeta"] = 12.5, {"ticker": "PRUE.MX", "moneda": "MXN"}
        bib.guardar(e)
        bib.llenar_sec("PRUE", sec=sec)
        _, e2 = bib.leer("PRUE")
        self.assertEqual(e2["fuenteDatos"]["cotizacion"], elegida)
        self.assertEqual(e2["fuenteDatos"]["tipo"], "sec")
        self.assertEqual((e2["precioActual"], e2["precioManualMeta"]["ticker"]), (12.5, "PRUE.MX"))
        c = VAL.contexto(e2)
        self.assertEqual((c["ticker"], c["moneda"], c["via"], c["precioManual"]), ("PRUE.MX", "MXN", "elegido", True))


# ---------------------------------------------------------------------------
# E) Razones de mercado por año fiscal
# ---------------------------------------------------------------------------

def meses(pares):
    return [{"f": f + "-01", "c": c} for f, c in pares]


class PruebaMercado(unittest.TestCase):
    def test_pe_historico_por_anio(self):
        e = analisis("PRUE", "MXN", preciosMes=meses([("2021-12", 1000), ("2022-12", 1500), ("2023-11", 9999), ("2023-12", 2100)]),
                     preciosMesMeta={"ticker": "PRUE", "moneda": "MXN", "splits": []})
        m = VAL.mercado(e, precio=2800)
        self.assertEqual(m["lab"], ["2021", "2022", "2023", "Hoy"])
        # cap = precio × 1,000 acciones ÷ escala 1,000 → igual al precio; utilidad 50, 60, 70
        self.assertEqual(m["cap"], [1000, 1500, 2100, 2800])
        self.assertEqual(m["pe"], [20, 25, 30, 40])
        self.assertEqual(m["ps"], [2, 2.5, 3, 4])                       # ventas 500, 600, 700
        self.assertEqual(m["pb"], [5, 6, 7, 2800 / 300])                # capital 200, 250, 300
        self.assertEqual(m["pfcf"], [1000 / 60, 1500 / 70, 2100 / 80, 2800 / 80])
        self.assertEqual(m["ev"], [1200, 1700, 2300, 3000])             # + pasivo 300 − efectivo 100
        self.assertEqual(m["ebitda"], [100, 110, 120, 120])             # operación + D&A 20
        self.assertEqual(m["evEbitda"], [12, 1700 / 110, 2300 / 120, 25])
        self.assertEqual(m["evSales"][0], 2.4)
        self.assertEqual(m["ey"], [0.05, 0.04, 70 / 2100, 0.025])
        self.assertEqual(m["dy"], [0.01, 0.008, 14 / 2100, 0.005])      # dividendos 10, 12, 14
        self.assertEqual(m["payout"], [0.2, 0.2, 0.2, 0.2])
        self.assertEqual(m["fcfy"][3], 80 / 2800)
        self.assertEqual(m["precio"], [1000, 1500, 2100, 2800])
        self.assertEqual(m["falta"], [])

    def test_mes_de_cierre_fiscal(self):
        e = analisis("PRUE", "MXN", cierreFiscal={"mes": 6},
                     preciosMes=meses([("2021-06", 500), ("2021-12", 1000), ("2022-06", 600), ("2023-06", 700)]),
                     preciosMesMeta={"ticker": "PRUE", "moneda": "MXN"})
        m = VAL.mercado(e)
        self.assertEqual((m["mes"], m["cap"]), (6, [500, 600, 700, None]))
        self.assertIn("Sin precio de hoy.", m["falta"])

    def test_splits(self):
        # split 2 a 1 en junio de 2022. Los cierres de la fuente ya vienen ajustados (2021 a la mitad).
        # El año 2021 quedó como se reportó (500 acciones); 2022 y 2023 ya traen 1,000.
        e = analisis("PRUE", "MXN", preciosMes=meses([("2021-12", 1000), ("2022-12", 1500), ("2023-12", 2100)]),
                     preciosMesMeta={"ticker": "PRUE", "moneda": "MXN", "splits": [{"f": "2022-06-06", "r": 2}]})
        e["estados"]["is"][3]["v"]["2021"] = 500
        m = VAL.mercado(e)
        self.assertEqual(m["acciones"][:3], [1000, 1000, 1000])
        self.assertEqual(m["ajuste"], [True, False, False, False])
        self.assertEqual(m["cap"][:3], [1000, 1500, 2100])              # el valor real de la empresa cada año
        self.assertEqual(m["precio"][0], 2000)                          # como cotizaba entonces: el doble por acción
        # si ese año YA venía reexpresado (1,000 acciones), no se toca
        e["estados"]["is"][3]["v"]["2021"] = 1000
        m = VAL.mercado(e)
        self.assertEqual((m["ajuste"][0], m["cap"][0], m["precio"][0]), (False, 1000, 1000))

    def test_otra_moneda_usa_el_tipo_de_cambio_de_cada_anio(self):
        # estados en USD, acción en MXN: MXN=X (pesos por dólar) de cada cierre
        e = analisis("CEMEXCPO.MX", "USD", preciosMes=meses([("2021-12", 20000), ("2022-12", 30000), ("2023-12", 37800)]),
                     preciosMesMeta={"ticker": "CEMEXCPO.MX", "moneda": "MXN"},
                     cambioMes=meses([("2021-12", 20.0), ("2022-12", 20.0), ("2023-12", 18.0)]), cambioMesMeta={"ticker": "MXN=X"})
        m = VAL.mercado(e, precio=36000, tasa_fx=18.0)
        for a, b in zip(m["cap"], [1000, 1500, 2100, 2000]):
            self.assertAlmostEqual(a, b, places=9)
        for a, b in zip(m["pe"], [20, 25, 30, 2000 / 70]):
            self.assertAlmostEqual(a, b, places=9)
        self.assertEqual(m["precio"][:3], [20000, 30000, 37800])       # el precio se enseña en pesos
        self.assertEqual((m["moneda"], m["monedaEstados"]), ("MXN", "USD"))
        sin = VAL.mercado(dict(e, cambioMes=[]), precio=36000, tasa_fx=18.0)
        self.assertEqual(sin["cap"][:3], [None, None, None])            # sin el cambio de esos años no se inventa
        self.assertAlmostEqual(sin["cap"][3], 2000, places=9)
        self.assertTrue(any("tipo de cambio" in x for x in sin["falta"]))

    def test_precios_de_otro_simbolo_no_se_usan(self):
        e = analisis("PRUE", "MXN", preciosMes=meses([("2021-12", 1000)]), preciosMesMeta={"ticker": "OTRA", "moneda": "MXN"})
        m = VAL.mercado(e, precio=10)
        self.assertEqual(m["cap"][:3], [None, None, None])
        self.assertTrue(any("histórico de precios" in x for x in m["falta"]))
        # sin mensuales, sirve el último cierre diario de ese mes (si es del mismo símbolo y moneda)
        e = analisis("PRUE", "MXN", precios=[{"f": "2023-12-28", "c": 2000}, {"f": "2023-12-29", "c": 2100}], preciosMeta={"ticker": "PRUE", "moneda": "MXN"})
        self.assertEqual(VAL.mercado(e)["cap"][2], 2100)

    def test_perdidas_y_vacios(self):
        e = analisis("PRUE", "MXN", preciosMes=meses([("2021-12", 1000)]), preciosMesMeta={"ticker": "PRUE", "moneda": "MXN"})
        e["estados"]["is"][1]["v"]["2021"] = -50   # con pérdida no hay P/E, pero el rendimiento sale negativo
        m = VAL.mercado(e)
        self.assertIsNone(m["pe"][0])
        self.assertEqual(m["ey"][0], -0.05)
        vacio = VAL.mercado({"ticker": "X", "moneda": "USD"})
        self.assertEqual((vacio["lab"], vacio["cap"]), (["Hoy"], [None]))


# ---------------------------------------------------------------------------
# Paridad con el motor de la app (Node)
# ---------------------------------------------------------------------------

def html_con_parche():
    for p in (os.environ.get("MW_HTML_PRECIOS"), os.path.join(AQUI, "Meisterwerk.html")):
        if p and os.path.isfile(p):
            with open(p, encoding="utf-8") as f:
                if "/* MW v17 precios */" in f.read():
                    return p
    return None


def casi(a, b):
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool) and not isinstance(b, bool):
        return abs(a - b) <= 1e-9 * max(1.0, abs(a), abs(b))
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(casi(x, y) for x, y in zip(a, b))
    if isinstance(a, dict) and isinstance(b, dict):
        return set(a) == set(b) and all(casi(a[k], b[k]) for k in a)
    return a == b


class PruebaParidadApp(unittest.TestCase):
    def test_python_igual_que_la_app(self):
        html, node = html_con_parche(), shutil.which("node")
        if not html or not node:
            self.skipTest("hace falta Node y una app con el parche v17 (MW_HTML_PRECIOS)")
        tmp = tempfile.mkdtemp(prefix="mw-paridad-")
        self.addCleanup(shutil.rmtree, tmp, True)
        fx = {"ticker": "MXN=X", "base": "MXN", "cotizada": "USD", "tasa": 1 / 19.627, "hora": ahora_iso(), "inversa": True}
        mens = dict(preciosMes=meses([("2021-12", 1000), ("2022-06", 1234.5), ("2022-12", 1500), ("2023-12", 2100)]), cambioMes=meses([("2021-12", 20.5), ("2022-12", 19.4), ("2023-12", 17.0)]))
        casos = [
            analisis("PRUE", "MXN", preciosMesMeta={"ticker": "PRUE", "moneda": "MXN", "splits": [{"f": "2022-06-06", "r": 2}]}, **mens),
            analisis("CEMEXCPO.MX", "USD", cambioCotizacion=fx, preciosMesMeta={"ticker": "CEMEXCPO.MX", "moneda": "MXN"}, cambioMesMeta={"ticker": "MXN=X"}, **mens),
            analisis("SINFX.MX", "USD"),
            analisis("KOFUBL", "MXN", fuenteDatos=cot("KOF", "USD", "KOFUBL"), cambioCotizacion={"ticker": "MXN=X", "base": "USD", "cotizada": "MXN", "tasa": 19.627, "hora": ahora_iso()}),
            analisis("AUTO", "MXN", fuenteDatos=cot("AUTO.MX", "MXN", "AUTO", "auto"), cierreFiscal={"mes": 6}, preciosMesMeta={"ticker": "AUTO.MX", "moneda": "MXN"}, **mens),
            analisis("SMSNN", "USD", fuenteDatos=cot("SMSNN.MX", "MXN", "SMSNN", accionesPorUnidad=25),
                     cambioCotizacion={"ticker": "MANUAL", "base": "MXN", "cotizada": "USD", "tasa": 0.05, "hora": "2020-01-01T10:00:00", "manual": True}),
            analisis("GDR", "USD", fuenteDatos=cot("GDR.IL", "USD", "GDR", accionesPorUnidad=25)),
            analisis("TSM", "TWD", cambioCotizacion={"ticker": "TWD=X", "base": "USD", "cotizada": "TWD", "tasa": 32.979, "hora": ahora_iso()}),
            analisis("FLUJOS.MX", "USD", cambioCotizacion=fx, sel={"tipo": "Cashflows"}),
            analisis("OTRA", "MXN", fuenteDatos=cot("KOF", "USD", "KOFUBL")),
            analisis("2330.TW", "TWD", fuenteDatos={"cotizacion": {"ticker": "2330.TW", "moneda": "TWD", "tickerAnterior": "TSM"}}),
            analisis("EXCEL.MX", "USD", compatExcel=True, cambioCotizacion=fx),
            analisis("EXCEL2", "MXN", compatExcel=True, fuenteDatos=cot("EXCEL2.MX", "USD", "EXCEL2", "auto")),
            analisis("EXCEL3", "MXN", compatExcel=True, fuenteDatos=cot("EXCEL3", "USD", "EXCEL3"),
                     cambioCotizacion={"ticker": "MXN=X", "base": "USD", "cotizada": "MXN", "tasa": 19.627, "hora": ahora_iso()}),
            analisis("NKT.CO", "EUR", cambioCotizacion={"ticker": "EURDKK=X", "base": "DKK", "cotizada": "EUR", "tasa": 1 / 7.4736, "hora": ahora_iso(), "inversa": True}),
        ]
        ejemplo = os.path.join(os.path.dirname(AQUI), "ejemplos", "DNUT.mwk.json")
        if os.path.isfile(ejemplo):
            with open(ejemplo, encoding="utf-8") as f:
                casos.append(json.load(f))
        for i, e in enumerate(casos):
            e["id"] = "caso-%02d-%s" % (i, e["ticker"])
            with open(os.path.join(tmp, "%02d.mwk.json" % i), "w", encoding="utf-8") as f:
                json.dump(e, f)
        salida = os.path.join(tmp, "app.json")
        r = subprocess.run([node, os.path.join(PRUEBAS, "paridad_precios.cjs"), html, tmp, salida, "2800"], capture_output=True, encoding="utf-8", timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(salida, encoding="utf-8") as f:
            app = json.load(f)
        self.assertEqual(len(app), len(casos))
        for e in casos:
            a = app[e["id"]]
            self.assertNotIn("error", a, a.get("error"))
            c = VAL.contexto(e)
            self.assertEqual(a["ctx"], c, e["ticker"])
            V, _, _ = VAL.valorar(e)
            for k in ("iv", "sm"):
                self.assertTrue(casi(a[k], V[k]), "%s %s: app %r · python %r" % (e["ticker"], k, a[k], V[k]))
            for esc, mets in a["esc"].items():
                for met, (iv5, iv10) in mets.items():
                    py = V["escenarios"][esc]["metodos"][met]
                    self.assertTrue(casi([iv5, iv10], [py["iv5"], py["iv10"]]), "%s %s %s" % (e["ticker"], esc, met))
            m = VAL.mercado(e, precio=a["precio"])
            for k, serie in a["mercado"].items():
                self.assertTrue(casi(serie, m[k]), "%s mercado.%s: app %r · python %r" % (e["ticker"], k, serie, m[k]))
            self.assertEqual((a["mes"], a["falta"]), (m["mes"], m["falta"]), e["ticker"])


# ---------------------------------------------------------------------------
# G) EN VIVO (opcional): se salta sin internet o con MW_SIN_RED=1
# ---------------------------------------------------------------------------

def hay_red():
    if os.environ.get("MW_SIN_RED"):
        return False
    import socket
    try:
        socket.create_connection(("query1.finance.yahoo.com", 443), timeout=3).close()
        return True
    except OSError:
        return False


class PruebaPreciosEnVivo(unittest.TestCase):
    """EN VIVO: consulta fuentes públicas de verdad (solo tickers, ningún dato personal)."""

    @classmethod
    def setUpClass(cls):
        if not hay_red():
            raise unittest.SkipTest("sin red: pruebas en vivo saltadas")
        cls.p = mw.Precios()

    def pedir(self, *a, **k):
        try:
            return self.p.precio(*a, **k)
        except mw.ErrorRed as e:
            self.skipTest("la red no dejó consultar: %s" % e.mensaje)

    def test_mexicanas_sin_sufijo(self):
        for t, moneda, nombre in (("KOFUBL", "MXN", "Coca Cola Femsa Sab De Cv"), ("ASURB", "USD", "Grupo Aeroportuario del Sureste"),
                                  ("SMSNN", "USD", "Samsung Electronics")):
            r = self.pedir(t, moneda=moneda, nombre=nombre)
            self.assertEqual((r["ticker"], r["moneda"], r.get("resuelto")), (t + ".MX", "MXN", True), t)
            self.assertGreater(r["precio"], 0)

    def test_moneda_distinta_a_los_estados(self):
        r = self.pedir("CEMEXCPO.MX", moneda="USD")
        self.assertEqual(r["moneda"], "MXN")   # el análisis está en USD: valuacion.contexto ya sabe que hay que convertir
        c = VAL.contexto({"ticker": "CEMEXCPO.MX", "moneda": "USD"})
        fx = self.pedir(c["tickerFX"])
        self.assertEqual(fx["moneda"], "MXN")
        self.assertTrue(10 < fx["precio"] < 40, fx)

    def test_otros_paises(self):
        for t, moneda in (("7203.T", "JPY"), ("ULVR.L", "GBP"), ("SAP.DE", "EUR"), ("NESN.SW", "CHF"), ("005930.KS", "KRW")):
            r = self.pedir(t, moneda=moneda)
            self.assertEqual((r["ticker"], r["moneda"]), (t, moneda))
            self.assertGreater(r["precio"], 0)
        r = self.pedir("TOYOTA", moneda="JPY", nombre="Toyota Motor Corporation")   # por nombre
        self.assertEqual(r["ticker"], "7203.T")

    def test_financial_times(self):
        try:
            r = self.p._ft_precio_ticker("KOFUBL.MX")
        except mw._FallaRed as e:
            self.skipTest("el FT no respondió: %s" % e)
        self.assertEqual((r["moneda"], r["fuente"]), ("MXN", "ft"))
        self.assertGreater(r["precio"], 0)

    def test_mensual_con_splits(self):
        try:
            h = self.p.historico_mensual("AMZN", cik=1018724)
        except mw.ErrorRed as e:
            self.skipTest(e.mensaje)
        self.assertGreater(len(h["precios"]), 120)
        self.assertIn({"f": "2022-06-06", "r": 20}, h["splits"])
        self.assertEqual(len({x["f"] for x in h["precios"]}), len(h["precios"]))
        self.assertIn(h.get("cierreFiscal"), (12, None))


if __name__ == "__main__":
    unittest.main(verbosity=1)
