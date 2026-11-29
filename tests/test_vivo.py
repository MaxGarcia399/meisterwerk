# -*- coding: utf-8 -*-
"""Pruebas de los precios EN VIVO (v18): estado del mercado, caché que se adapta, pausa cuando la fuente pide
calma, varias cotizaciones de una vez, barras dentro del día y el modo «Replicar el Excel».

Todo corre SIN red y sin esperar (el paso del tiempo se simula envejeciendo la caché). Al final hay dos pruebas
EN VIVO, marcadas, que se saltan sin internet o con MW_SIN_RED=1. Ninguna prueba se queda consultando en bucle.

    python -I test_vivo.py
"""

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

AQUI = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app"))
PRUEBAS = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, AQUI)
sys.path.insert(0, PRUEBAS)
import mw  # noqa: E402
import valuacion as VAL  # noqa: E402
import test_precios as TP  # noqa: E402


def sesion(desde, hasta, pre=0, post=0):
    """currentTradingPeriod como lo da Yahoo; los segundos son relativos a ahora."""
    a = time.time()
    return {"pre": {"start": a + desde - pre, "end": a + desde}, "regular": {"start": a + desde, "end": a + hasta},
            "post": {"start": a + hasta, "end": a + hasta + post}}


def meta(simbolo, precio, moneda, ctp=None, hace=30, previo=None, zona="America/Mexico_City"):
    m = TP.meta(simbolo, precio, moneda, hora=time.time() - hace)
    m.update({"chartPreviousClose": previo, "exchangeTimezoneName": zona})
    if ctp:
        m["currentTradingPeriod"] = ctp
    return m


class PreciosVivos(TP.PreciosDePrueba):
    """Fuente falsa con horario de bolsa. `fichas` = {símbolo: meta}; lo demás, como en test_precios."""

    def __init__(self, fichas, caido=()):
        super().__init__(caido=caido)
        self.fichas = fichas
        self.dia = {}

    def _get(self, url):
        u = urllib.parse.urlparse(url)
        if "finance.yahoo.com" in u.netloc and "yahoo" not in self.caido and "/v8/finance/chart/" in u.path:
            sim = urllib.parse.unquote(u.path.rsplit("/", 1)[1])
            if sim in self.fichas:
                self.pedidos.append(url)
                cuerpo = {"meta": self.fichas[sim], "timestamp": [], "indicators": {"quote": [{}]}}
                if sim in self.dia:
                    cuerpo.update(self.dia[sim])
                return json.dumps({"chart": {"result": [cuerpo]}}).encode()
        return super()._get(url)

    def envejecer(self, segundos):
        """Hace como si hubieran pasado `segundos`: toda la caché se vuelve así de vieja."""
        with self._lock:
            self._cache = {k: (t - segundos, v) for k, (t, v) in self._cache.items()}


# ---------------------------------------------------------------------------
# Estado del mercado (sale de lo que informa la fuente)
# ---------------------------------------------------------------------------

class PruebaEstadoMercado(unittest.TestCase):
    def test_abierto_cerrado_pre_y_post(self):
        a = time.time()
        f = lambda ctp, hace: mw.mercado_de({"currentTradingPeriod": ctp, "regularMarketTime": a - hace, "chartPreviousClose": 10}, 1)
        m = f(sesion(-3600, 3600), 30)
        self.assertEqual((m["estado_mercado"], m["fresco"], m["previo"]), ("abierto", True, 10))
        self.assertEqual((m["abre"], m["cierra"]), (int(a - 3600), int(a + 3600)))
        self.assertEqual(f(sesion(-30000, -7200), 7300)["estado_mercado"], "cerrado")          # ya cerró
        self.assertEqual(f(sesion(3600, 20000), 60000)["estado_mercado"], "cerrado")           # todavía no abre
        self.assertEqual(f(sesion(1800, 20000, pre=7200), 60000)["estado_mercado"], "pre")
        self.assertEqual(f(sesion(-30000, -600, post=7200), 700)["estado_mercado"], "post")
        self.assertFalse(f(sesion(-30000, -600, post=7200), 700)["fresco"])
        # abierta según el horario, pero la acción no ha operado hoy: no es «en vivo»
        m = f(sesion(-3600, 3600), 90000)
        self.assertEqual((m["estado_mercado"], m["fresco"]), ("abierto", False))

    def test_sin_horario_no_se_inventa(self):
        m = mw.mercado_de({"regularMarketTime": time.time() - 5}, 1)
        self.assertEqual((m["estado_mercado"], m["fresco"], m["abre"], m["previo"]), (None, False, None, None))
        self.assertIsNone(mw.mercado_de({"currentTradingPeriod": {"regular": {"start": 5, "end": 5}}}, 1)["estado_mercado"])

    def test_horario_corrido_de_la_fuente(self):
        # Yahoo da a México un horario que acaba una hora antes: si acaba de haber una operación, está abierta
        m = mw.mercado_de({"currentTradingPeriod": sesion(-27000, -1800), "regularMarketTime": time.time() - 20}, 1)
        self.assertEqual((m["estado_mercado"], m["fresco"]), ("abierto", True))

    def test_peniques(self):
        self.assertEqual(mw.mercado_de({"chartPreviousClose": 5000}, 100)["previo"], 50)

    def test_duracion_de_la_cache(self):
        a = time.time()
        self.assertEqual(mw.ttl_precio({"estado_mercado": "abierto"}), mw.TTL_ABIERTO)
        self.assertEqual(mw.ttl_precio({"estado_mercado": "cerrado"}), mw.TTL_CERRADO)
        self.assertEqual(mw.ttl_precio({"estado_mercado": "pre"}), mw.TTL_DUDA)
        self.assertEqual(mw.ttl_precio({}), mw.TTL_DUDA)
        self.assertLessEqual(mw.ttl_precio({"estado_mercado": "cerrado", "abre": a + 40}, a), 41)   # no se pasa de la apertura
        self.assertEqual(mw.ttl_precio({"estado_mercado": "cerrado", "abre": a + 2}, a), mw.TTL_ABIERTO)
        self.assertLessEqual(mw.TTL_ABIERTO, 15)
        self.assertGreaterEqual(mw.TTL_ABIERTO, 10)


# ---------------------------------------------------------------------------
# Caché que se adapta y varias cotizaciones de una vez
# ---------------------------------------------------------------------------

def fuentes():
    return {"ABRE.MX": meta("ABRE.MX", 100, "MXN", sesion(-3600, 3600), previo=98),
            "CIERRA.MX": meta("CIERRA.MX", 50, "MXN", sesion(-30000, -7200), hace=7300, previo=51),
            "PRE": meta("PRE", 20, "USD", sesion(1800, 20000, pre=7200), hace=60000, zona="America/New_York"),
            "KOFUBL.MX": meta("KOFUBL.MX", 233.9, "MXN", sesion(-3600, 3600), previo=227.91)}


class PruebaCacheAdaptable(unittest.TestCase):
    def test_abierta_se_refresca_pronto_y_cerrada_no(self):
        p = PreciosVivos(fuentes())
        r = p.precio("ABRE.MX")
        self.assertEqual((r["estado_mercado"], r["fresco"], r["previo"], r["zona"]), ("abierto", True, 98, "America/Mexico_City"))
        self.assertEqual(p.precio("CIERRA.MX")["estado_mercado"], "cerrado")
        n = len(p.pedidos)
        p.precio("ABRE.MX"); p.precio("CIERRA.MX")
        self.assertEqual(len(p.pedidos), n)                       # enseguida: todo sale de la caché
        p.fichas["ABRE.MX"]["regularMarketPrice"] = 101
        p.envejecer(mw.TTL_ABIERTO + 1)
        self.assertEqual(p.precio("ABRE.MX")["precio"], 101)      # bolsa abierta: a los 13 s ya pregunta de nuevo
        p.precio("CIERRA.MX")
        self.assertEqual(len(p.pedidos), n + 1)                   # bolsa cerrada: sigue en caché
        p.envejecer(mw.TTL_CERRADO + 1)
        p.precio("CIERRA.MX")
        self.assertEqual(len(p.pedidos), n + 2)                   # a los 5 minutos sí

    def test_simbolo_resuelto_tambien_se_mueve(self):
        p = PreciosVivos(fuentes())
        r = p.precio("KOFUBL", moneda="MXN")
        self.assertEqual((r["ticker"], r["precio"], r["estado_mercado"], r["resuelto"]), ("KOFUBL.MX", 233.9, "abierto", True))
        buscadas = p.cuenta("/v1/finance/search")
        p.fichas["KOFUBL.MX"]["regularMarketPrice"] = 235.5
        p.envejecer(mw.TTL_ABIERTO + 1)
        r = p.precio("KOFUBL", moneda="MXN")
        self.assertEqual((r["precio"], r["ticker_usado"]), (235.5, "KOFUBL.MX"))
        self.assertEqual(p.cuenta("/v1/finance/search"), buscadas)  # el precio se mueve sin volver a buscar el símbolo


class PruebaVarios(unittest.TestCase):
    def test_varios_con_fallas_parciales(self):
        p = PreciosVivos(fuentes())
        r = p.precios_varios(["abre.mx", "CIERRA.MX", "NOEXISTE9", "ABRE.MX", "no vale!", "KOFUBL"], {"KOFUBL": {"moneda": "MXN"}})
        self.assertEqual(set(r), {"precios", "siguiente", "hora"})
        q = r["precios"]
        self.assertEqual(set(q), {"ABRE.MX", "CIERRA.MX", "NOEXISTE9", "NO VALE!", "KOFUBL"})
        self.assertEqual((q["ABRE.MX"]["precio"], q["CIERRA.MX"]["precio"], q["KOFUBL"]["ticker"]), (100, 50, "KOFUBL.MX"))
        self.assertIn("No encontré", q["NOEXISTE9"]["error"])
        self.assertNotIn("red", q["NOEXISTE9"])
        self.assertIn("no parece un ticker", q["NO VALE!"]["error"])
        self.assertEqual(r["siguiente"], 15)                      # hay una bolsa abierta

    def test_cuando_volver_a_preguntar(self):
        p = PreciosVivos(fuentes())
        self.assertEqual(p.precios_varios(["CIERRA.MX"])["siguiente"], mw.TTL_CERRADO)   # todo cerrado: 5 minutos
        self.assertEqual(p.precios_varios(["CIERRA.MX", "PRE"])["siguiente"], 60)         # antes de abrir: cada minuto
        self.assertEqual(p.precios_varios(["CIERRA.MX", "ABRE.MX"])["siguiente"], 15)
        f = fuentes()
        f["YA.MX"] = meta("YA.MX", 5, "MXN", sesion(40, 20000), hace=60000)               # abre en 40 s
        s = PreciosVivos(f).precios_varios(["YA.MX"])["siguiente"]
        self.assertTrue(15 <= s <= 41, s)

    def test_sin_red_espera_cada_vez_mas(self):
        p = PreciosVivos(fuentes(), caido=["yahoo", "ft"])
        esperas = []
        for _ in range(6):
            r = p.precios_varios(["ABRE.MX"])
            self.assertTrue(r["precios"]["ABRE.MX"]["red"])
            esperas.append(r["siguiente"])
            p.envejecer(1000)
        self.assertEqual(esperas, [30, 60, 120, 240, 480, 600])
        p.caido.clear()
        self.assertEqual(p.precios_varios(["ABRE.MX"])["siguiente"], 15)                  # vuelve la red: vuelve el ritmo
        self.assertEqual(p._fallos, 0)

    def test_pausa_cuando_la_fuente_pide_calma(self):
        """HTTP 429: no se le vuelve a preguntar hasta que pase la pausa, y la pausa crece si insiste."""
        p = mw.Precios(timeout=1)
        llamadas = []

        def falso(req, timeout=None):
            llamadas.append(req.full_url)
            raise urllib.error.HTTPError(req.full_url, 429, "Too Many Requests", {}, io.BytesIO(b""))

        real = mw.urllib.request.urlopen
        mw.urllib.request.urlopen = falso
        try:
            url = mw.YAHOO % ("AAPL", "1d", "1m")
            with self.assertRaises(mw._FallaRed):
                p._get(url)
            self.assertEqual(len(llamadas), 1)
            self.assertTrue(25 < p._en_pausa("query1.finance.yahoo.com") <= 30)
            with self.assertRaises(mw._FallaRed) as c:
                p._get(url)
            self.assertEqual(len(llamadas), 1)                    # en pausa: ni siquiera sale a la red
            self.assertIn("pausa", str(c.exception))
            self.assertGreaterEqual(p.siguiente([{"error": "x", "red": True}]), 60)
            with p._lock:                                         # pasa la pausa y la fuente vuelve a decir 429
                p._pausa = {k: (time.time() - 1, n) for k, (h, n) in p._pausa.items()}
            with self.assertRaises(mw._FallaRed):
                p._get(url)
            self.assertEqual(len(llamadas), 2)
            self.assertTrue(55 < p._en_pausa() <= 60)             # la segunda pausa dura el doble
            mw.urllib.request.urlopen = lambda req, timeout=None: io.BytesIO(b"{}")
            with p._lock:
                p._pausa = {k: (time.time() - 1, n) for k, (h, n) in p._pausa.items()}
            self.assertEqual(p._get(url), b"{}")
            self.assertEqual(p._en_pausa(), 0)                    # una respuesta buena borra la cuenta
        finally:
            mw.urllib.request.urlopen = real


# ---------------------------------------------------------------------------
# Dentro del día
# ---------------------------------------------------------------------------

class PruebaIntradia(unittest.TestCase):
    def setUp(self):
        self.p = PreciosVivos(fuentes())
        a = int(time.time())
        self.t0 = a - 3600
        self.p.dia["ABRE.MX"] = {"timestamp": [self.t0, self.t0 + 60, self.t0 + 120, self.t0 + 180],
                                 "indicators": {"quote": [{"close": [99.5, None, 100.25, 100.0]}]}}
        self.p.fichas["ABRE.MX"].update({"gmtoffset": -21600, "tradingPeriods": [[{"start": self.t0, "end": self.t0 + 7200}]]})

    def test_forma(self):
        h = self.p.intradia("abre.mx")
        self.assertEqual((h["ticker"], h["moneda"], h["rango"], h["intervalo"], h["zona"], h["gmtoffset"]), ("ABRE.MX", "MXN", "1d", "1m", "America/Mexico_City", -21600))
        self.assertEqual(h["puntos"], [{"t": self.t0, "c": 99.5}, {"t": self.t0 + 120, "c": 100.25}, {"t": self.t0 + 180, "c": 100}])
        self.assertEqual((h["previo"], h["estado_mercado"], h["fresco"], h["precio"]), (98, "abierto", True, 100))
        self.assertEqual(set(h["sesion"]), {"abre", "cierra"})
        self.assertLess(h["sesion"]["abre"], h["sesion"]["cierra"])
        self.assertEqual(h["sesiones"], [[self.t0, self.t0 + 7200]])
        self.assertRegex(h["hora"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}-06:00$")
        self.assertEqual(self.p.intradia("ABRE.MX", "5d")["intervalo"], "5m")

    def test_cache_y_errores(self):
        self.p.intradia("ABRE.MX")
        n = len(self.p.pedidos)
        self.p.intradia("ABRE.MX")
        self.assertEqual(len(self.p.pedidos), n)                  # 30 s de caché con la bolsa abierta
        self.p.envejecer(31)
        self.p.intradia("ABRE.MX")
        self.assertEqual(len(self.p.pedidos), n + 1)
        with self.assertRaises(mw.MWError):
            self.p.intradia("ABRE.MX", "1y")
        with self.assertRaises(mw.NoEncontrado):
            self.p.intradia("NOEXISTE9")
        with self.assertRaises(mw.ErrorRed):
            PreciosVivos(fuentes(), caido=["yahoo"]).intradia("ABRE.MX")


# ---------------------------------------------------------------------------
# Rutas HTTP
# ---------------------------------------------------------------------------

class SoloPrecio:
    """Una fuente mínima, como las de otras pruebas: solo sabe precio(t)."""

    def precio(self, t):
        if t.upper() == "MALO":
            raise mw.NoEncontrado("No encontré precio para MALO.")
        return {"ticker": t.upper(), "precio": 10, "moneda": "MXN"}


class PruebaHTTPVivo(unittest.TestCase):
    def servidor(self, precios):
        tmp = tempfile.mkdtemp(prefix="mw-vivo-")
        srv = mw.crear_servidor(mw.Biblioteca(tmp), 0, html=os.path.join(tmp, "no.html"), precios=precios)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(shutil.rmtree, tmp, True)
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        self.url = "http://127.0.0.1:%d" % srv.server_address[1]
        self.abrir = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def get(self, ruta):
        try:
            with self.abrir.open(self.url + ruta, timeout=15) as r:
                return r.status, json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            raw = e.read()
            e.close()
            return e.code, json.loads(raw.decode("utf-8"))

    def test_rutas(self):
        p = PreciosVivos(fuentes())
        a = int(time.time()) - 600
        p.dia["ABRE.MX"] = {"timestamp": [a, a + 60], "indicators": {"quote": [{"close": [99.0, 100.0]}]}}
        self.servidor(p)
        st, d = self.get("/api/precios?tickers=ABRE.MX,CIERRA.MX,NOEXISTE9,KOFUBL&monedas=,,,MXN&nombres=" + urllib.parse.quote("|||Coca Cola Femsa"))
        self.assertEqual(st, 200)
        self.assertEqual(d["siguiente"], 15)
        self.assertEqual((d["precios"]["ABRE.MX"]["estado_mercado"], d["precios"]["CIERRA.MX"]["estado_mercado"]), ("abierto", "cerrado"))
        self.assertEqual((d["precios"]["KOFUBL"]["ticker"], d["precios"]["KOFUBL"]["resuelto"]), ("KOFUBL.MX", True))
        self.assertIn("error", d["precios"]["NOEXISTE9"])
        self.assertEqual(self.get("/api/precios")[0], 400)
        self.assertEqual(self.get("/api/precios?tickers=" + ",".join("T%d" % i for i in range(81)))[0], 400)
        st, d = self.get("/api/historico?ticker=ABRE.MX&rango=1d")
        self.assertEqual((st, len(d["puntos"]), d["previo"], d["intervalo"]), (200, 2, 98, "1m"))
        st, d = self.get("/api/precio?ticker=ABRE.MX")           # la ruta de siempre, ahora con el estado
        self.assertEqual((st, d["precio"], d["estado_mercado"]), (200, 100, "abierto"))

    def test_fuente_sencilla(self):
        self.servidor(SoloPrecio())
        st, d = self.get("/api/precios?tickers=aaa,malo")
        self.assertEqual((st, d["precios"]["AAA"]["precio"], d["siguiente"]), (200, 10, mw.TTL_DUDA))
        self.assertIn("error", d["precios"]["MALO"])


# ---------------------------------------------------------------------------
# Modo «Replicar el Excel» (el ejemplo DNUT): no convierte de moneda por su cuenta
# ---------------------------------------------------------------------------

class PruebaModoExcel(unittest.TestCase):
    def test_ejemplo_como_antes(self):
        with open(os.path.join(os.path.dirname(AQUI), "ejemplos", "DNUT.mwk.json"), encoding="utf-8") as f:
            e = json.load(f)
        self.assertTrue(e["compatExcel"])
        q = {"ticker": "DNUT", "moneda": "USD"}                   # DNUT cotiza en dólares y el ejemplo está en pesos
        V, c, aviso = VAL.valorar(e, None, q)
        self.assertEqual((c["moneda"], c["convierte"], aviso), ("MXN", False, ""))
        self.assertAlmostEqual(V["iv"], e["resumen"]["iv"], places=9)   # el valor de siempre (2.82), no 0.14
        # tampoco lo cambia lo que el programa haya guardado solo, ni un sufijo de bolsa
        auto = dict(e, fuenteDatos={"cotizacion": {"ticker": "DNUT", "moneda": "USD", "tickerAnterior": "DNUT", "modo": "auto"}})
        self.assertFalse(VAL.contexto(auto)["convierte"])
        self.assertFalse(VAL.contexto(dict(e, ticker="DNUT.MX", moneda="USD"))["convierte"])

    def test_eleccion_a_mano_si_convierte(self):
        e = TP.analisis("PRUE", "MXN", compatExcel=True, fuenteDatos=TP.cot("PRUE", "USD", "PRUE"))
        c = VAL.contexto(e)
        self.assertEqual((c["moneda"], c["cruzada"], c["via"]), ("USD", True, "elegido"))
        # y sin modo Excel todo sigue como en la v17
        self.assertTrue(VAL.contexto(TP.analisis("CEMEXCPO.MX", "USD"))["cruzada"])
        self.assertFalse(VAL.contexto(TP.analisis("CEMEXCPO.MX", "USD", compatExcel=True))["cruzada"])


# ---------------------------------------------------------------------------
# EN VIVO (opcional): se salta sin internet o con MW_SIN_RED=1. Dos consultas, sin bucles.
# ---------------------------------------------------------------------------

class PruebaVivoEnVivo(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not TP.hay_red():
            raise unittest.SkipTest("sin red: pruebas en vivo saltadas")
        cls.p = mw.Precios()

    def test_un_mercado_que_nunca_cierra_y_una_bolsa(self):
        r = self.p.precios_varios(["BTC-USD", "AAPL", "KOFUBL"], {"KOFUBL": {"moneda": "MXN", "nombre": "Coca Cola Femsa"}})
        q = r["precios"]
        if any(x.get("red") for x in q.values()):
            self.skipTest("la red no dejó consultar")
        self.assertEqual((q["BTC-USD"]["estado_mercado"], q["BTC-USD"]["fresco"]), ("abierto", True))
        self.assertEqual(r["siguiente"], 15)
        self.assertIn(q["AAPL"]["estado_mercado"], ("abierto", "cerrado", "pre", "post"))
        self.assertEqual((q["KOFUBL"]["ticker"], q["KOFUBL"]["zona"]), ("KOFUBL.MX", "America/Mexico_City"))
        for x in q.values():
            self.assertGreater(x["previo"], 0)

    def test_dia_minuto_a_minuto(self):
        try:
            h = self.p.intradia("AAPL")
        except mw.ErrorRed as e:
            self.skipTest(e.mensaje)
        self.assertEqual((h["moneda"], h["intervalo"], h["zona"]), ("USD", "1m", "America/New_York"))
        self.assertGreater(len(h["puntos"]), 30)
        self.assertEqual(h["puntos"], sorted(h["puntos"], key=lambda x: x["t"]))
        self.assertGreater(h["sesion"]["cierra"], h["sesion"]["abre"])


if __name__ == "__main__":
    unittest.main(verbosity=1)
