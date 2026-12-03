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
from unittest import mock

AQUI = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app"))
PRUEBAS = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, AQUI)
sys.path.insert(0, PRUEBAS)
import mw  # noqa: E402
import mapa as MAPA  # noqa: E402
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
# Pulso por lotes (vivo v1): el spark de Yahoo trae muchos precios con una consulta
# ---------------------------------------------------------------------------

def chispa(sim, cierres, previo, hace=0, desde=-3600, hasta=3600):
    """Lo que da hoy el spark de un símbolo: cierres por minuto que acaban `hace` segundos (None = minuto sin operación)."""
    a = int(time.time()) - hace
    n = len(cierres)
    return {"timestamp": [a - 60 * (n - 1 - i) for i in range(n)], "symbol": sim, "close": list(cierres),
            "previousClose": previo, "chartPreviousClose": previo, "start": a + desde, "end": a + hasta, "dataGranularity": 300}


class SparkFalso(PreciosVivos):
    """PreciosVivos + el spark. `chispas` = {símbolo: como lo da hoy el spark}; `falla_spark` = None, "400", "raro" o "red".
    `reloj` = [segundos] para anotar cuándo salió cada consulta (pruebas con el tiempo simulado)."""

    def __init__(self, fichas, chispas=None, sin_cache=False):
        super().__init__(fichas)
        self.chispas = chispas or {}
        self.lotes = []
        self.falla_spark = None
        self.reloj = None
        self.marcas = []
        self.sin_cache = sin_cache      # con el tiempo simulado, la caché de precios (en tiempo real) escondería las consultas

    def _cache_precio(self, clave):
        return None if self.sin_cache else super()._cache_precio(clave)

    def _get(self, url):
        self.marcas.append((self.reloj[0] if self.reloj else time.time(), url))
        u = urllib.parse.urlparse(url)
        if u.path.endswith("/v8/finance/spark"):
            self.pedidos.append(url)
            sims = urllib.parse.parse_qs(u.query)["symbols"][0].split(",")
            if len(sims) > 20 or self.falla_spark == "400":
                e = mw._FallaRed("respondió HTTP 400")
                e.codigo = 400
                raise e
            self.lotes.append(sims)
            if self.falla_spark == "red":
                raise mw._FallaRed("sin conexión (prueba)")
            if self.falla_spark == "raro":
                return b'{"finance": {"result": null, "error": {"code": "Not Found"}}}'
            return json.dumps({s: self.chispas[s] for s in sims if s in self.chispas}).encode()
        return super()._get(url)


def abiertas(tickers, base=10.0, moneda="USD"):
    return {t: meta(t, base + i, moneda, sesion(-7200, 7200), previo=base + i - 1, zona="America/New_York") for i, t in enumerate(tickers)}


def vivo_a_mano(p, tickers, reloj=None, acomp=()):
    """Un Vivo con el pulso a mano (sin hilo) y, si se da, con el reloj simulado. Ya trae la primera cotización."""
    v = MAPA.Vivo(p)
    v.auto_pulso = False
    if reloj is not None:
        v.reloj = lambda: reloj[0]
    v.pedir(list(tickers) + list(acomp))
    assert v.esperar(15)
    v.mirar(tickers, acomp)
    return v


class PruebaPulso(unittest.TestCase):
    def test_lotes_de_20_nulos_al_final_y_peniques(self):
        tickers = ["T%02d" % i for i in range(45)] + ["VOD.L"]
        fichas = abiertas(tickers[:45])
        fichas["VOD.L"] = meta("VOD.L", 108.0, "GBp", sesion(-7200, 7200), previo=105.95, zona="Europe/London")
        chispas = {t: chispa(t, [20.0 + i, 21.0 + i, None, None], 19.0 + i, hace=-120) for i, t in enumerate(tickers[:45])}
        chispas["VOD.L"] = chispa("VOD.L", [108.45, 109.45, None], 105.95, hace=-60)
        p = SparkFalso(fichas, chispas)
        bases = {t: p.precio(t) for t in tickers}
        self.assertEqual((bases["VOD.L"]["moneda"], bases["VOD.L"]["precio"], bases["VOD.L"]["divisor"]), ("GBP", 1.08, 100))
        r = p.pulso(tickers, bases)
        self.assertEqual(len(p.lotes), 3)                                     # 46 símbolos → 3 consultas
        self.assertTrue(all(len(l) <= 20 for l in p.lotes))
        self.assertEqual(sorted(s for l in p.lotes for s in l), sorted(tickers))
        self.assertEqual(set(r), set(tickers))
        self.assertEqual((r["T00"]["precio"], r["T07"]["precio"], r["T07"]["previo"]), (21.0, 28.0, 26.0))   # el último cierre no nulo
        self.assertEqual(r["T00"]["hora_ts"], chispas["T00"]["timestamp"][1])
        v = r["VOD.L"]
        self.assertEqual((v["precio"], v["previo"], v["moneda"], v["fuente"]), (1.0945, 1.0595, "GBP", "yahoo"))   # peniques → libras
        self.assertEqual((v["estado_mercado"], v["fresco"]), ("abierto", True))
        self.assertEqual(r["T03"]["zona"], "America/New_York")                # lo demás sale de la cotización completa

    def test_simbolo_resuelto_y_lo_que_yahoo_no_conoce(self):
        f = fuentes()
        p = SparkFalso(f, {"KOFUBL.MX": chispa("KOFUBL.MX", [236.1], 227.91)})
        base = p.precio("KOFUBL", moneda="MXN")                                # KOFUBL → KOFUBL.MX
        r = p.pulso(["KOFUBL", "OTRA"], {"KOFUBL": base, "OTRA": {"ticker": "OTRA", "precio": 5, "fuente": "ft"}})
        self.assertEqual(p.lotes, [["KOFUBL.MX"]])                            # se pide con el símbolo que cotiza
        self.assertEqual((r["KOFUBL"]["precio"], r["KOFUBL"]["ticker"]), (236.1, "KOFUBL.MX"))
        self.assertNotIn("OTRA", r)                                           # su base no es de Yahoo: no se pulsa

    def test_sin_base_pide_primero_la_completa(self):
        p = SparkFalso(fuentes(), {"ABRE.MX": chispa("ABRE.MX", [100.5], 98)})
        r = p.pulso(["ABRE.MX"])
        self.assertEqual(p.cuenta("/v8/finance/chart/ABRE.MX"), 1)
        self.assertEqual((r["ABRE.MX"]["precio"], r["ABRE.MX"]["moneda"]), (100.5, "MXN"))

    def test_lee_el_spark_de_hoy_y_el_de_antes(self):
        with open(os.path.join(PRUEBAS, "spark_yahoo.json"), encoding="utf-8") as f:
            d = json.load(f)                                                  # respuesta real recortada (2-dic-2026)
        s = mw.leer_spark(d)
        self.assertEqual(set(s), {"NVDA", "WALMEX.MX", "VOD.L", "MXN=X", "7203.T", "0700.HK", "BTC-USD", "^GSPC"})
        self.assertEqual((s["NVDA"]["cierre"], s["NVDA"]["ts"], s["NVDA"]["previo"]), (151.72, 1796245200, 156.42))
        self.assertEqual((s["NVDA"]["inicio"], s["NVDA"]["fin"]), (1796221800, 1796245200))
        self.assertEqual(s["VOD.L"]["cierre"], 108.15)                       # sin dividir: el divisor lo pone la base
        base = {"ticker": "VOD.L", "precio": 1.0815, "moneda": "GBP", "divisor": 100, "estado_mercado": "abierto",
                "hora": "2026-12-02T15:00+00:00", "fuente": "yahoo"}
        q = mw.aplicar_pulso(base, s["VOD.L"], ahora=s["VOD.L"]["fin"] + 3600)
        self.assertEqual((q["precio"], q["previo"], q["estado_mercado"], q["fresco"], q["hora"]), (1.0815, 1.0595, "cerrado", False, "2026-12-02T16:30+00:00"))
        q = mw.aplicar_pulso(dict(base, precio=1.06), s["VOD.L"], ahora=s["VOD.L"]["fin"] - 600)
        self.assertEqual((q["precio"], q["estado_mercado"], q["fresco"], q["abre"], q["cierra"]), (1.0815, "abierto", True, 1796198400, 1796229000))
        pre = mw.aplicar_pulso(dict(base, estado_mercado="pre"), s["VOD.L"], ahora=s["VOD.L"]["fin"] + 7200)
        self.assertEqual(pre["estado_mercado"], "pre")                       # pre y post no los dice el pulso: se conservan
        # Tokio en su pausa: la última barra empieza antes que la última operación que ya se sabía → manda la completa
        t = s["7203.T"]
        toyota = {"ticker": "7203.T", "precio": 3425.0, "moneda": "JPY", "divisor": 1, "estado_mercado": "abierto",
                  "hora": "2026-12-03T11:30+09:00", "hora_ts": t["ts"] + 30, "fuente": "yahoo"}
        q = mw.aplicar_pulso(toyota, dict(t, cierre=3424.0), ahora=t["ts"] + 600)
        self.assertEqual((q["precio"], q["hora"], q["hora_ts"]), (3425.0, "2026-12-03T11:30+09:00", t["ts"] + 30))
        # México: la fuente cree que la sesión acabó a las 14:00 y pega ahí su último punto, pero se sigue operando
        w = s["WALMEX.MX"]
        walmex = {"ticker": "WALMEX.MX", "precio": 53.90, "moneda": "MXN", "divisor": 1, "estado_mercado": "abierto",
                  "hora": "2026-12-02T14:35-06:00", "hora_ts": w["fin"] + 2100, "fuente": "yahoo"}
        q = mw.aplicar_pulso(walmex, w, ahora=w["fin"] + 2400)
        self.assertEqual((q["precio"], q["hora"], q["estado_mercado"]), (53.98, "2026-12-02T14:35-06:00", "abierto"))
        q2 = mw.aplicar_pulso(q, w, ahora=w["fin"] + 2700)                   # cinco minutos sin moverse: ya cerró
        self.assertEqual(q2["estado_mercado"], "cerrado")
        # la forma anterior del spark (con meta) también se entiende
        a = 1796221800
        viejo = {"spark": {"result": [{"symbol": "AAA", "response": [{"meta": {"chartPreviousClose": 9.5, "currentTradingPeriod": {"regular": {"start": a, "end": a + 23400}}},
                                                                     "timestamp": [a, a + 60, a + 120], "indicators": {"quote": [{"close": [9.8, 10.1, None]}]}}]}], "error": None}}
        self.assertEqual(mw.leer_spark(viejo)["AAA"], {"cierre": 10.1, "ts": a + 60, "previo": 9.5, "inicio": a, "fin": a + 23400})
        for raro in ({"spark": {"result": None, "error": {"description": "Number of symbols needs to be less than or equal to 20"}}},
                     {"finance": {"error": {"code": "Not Found"}}}, ["NVDA"]):
            with self.assertRaises(mw._FallaRed) as c:
                mw.leer_spark(raro)
            self.assertTrue(getattr(c.exception, "formato", False))
        self.assertEqual(mw.leer_spark({}), {})                               # nadie conocido: no es un error
        self.assertIsNone(mw.aplicar_pulso(base, {"cierre": None, "ts": a}))

    def test_falla_del_spark(self):
        p = SparkFalso(fuentes(), {})
        b = {"ABRE.MX": p.precio("ABRE.MX")}
        for modo, tipo in (("red", mw.ErrorRed), ("400", mw.MWError), ("raro", mw.MWError)):
            p.falla_spark = modo
            with self.assertRaises(tipo) as c:
                p.pulso(["ABRE.MX"], b)
            self.assertEqual(isinstance(c.exception, mw.ErrorRed), modo == "red")
            self.assertIn("pulso", c.exception.mensaje)

    def test_403_tambien_pide_calma(self):
        p = mw.Precios(timeout=1)

        def falso(req, timeout=None):
            raise urllib.error.HTTPError(req.full_url, 403, "Forbidden", {}, io.BytesIO(b""))

        with mock.patch.object(mw.urllib.request, "urlopen", falso):
            with self.assertRaises(mw._FallaRed) as c:
                p._get(mw.YAHOO_SPARK % "AAPL")
        self.assertEqual(c.exception.codigo, 403)
        self.assertTrue(25 < p._en_pausa("query1.finance.yahoo.com") <= 30)
        self.assertEqual(p.uso_yahoo(), 1)                                   # y se contó la consulta


class PruebaPulsoVivo(unittest.TestCase):
    def test_cada_5_s_todos_juntos(self):
        tickers = ["T%02d" % i for i in range(10)]
        p = SparkFalso(abiertas(tickers), {t: chispa(t, [50.0 + i], 9.0 + i) for i, t in enumerate(tickers)}, sin_cache=True)
        reloj = [time.time()]
        v = vivo_a_mano(p, tickers, reloj)
        self.assertEqual(v.siguiente(), 5)                                   # alguien mira y la bolsa está abierta
        self.assertEqual(v.vuelta_pulso(), 5.0)
        self.assertEqual(len(p.lotes), 1)                                     # 10 tickers, una consulta
        self.assertEqual((v.cot("T03")["precio"], v.cot("T03")["previo"], v.cot("T03")["moneda"]), (53.0, 12.0, "USD"))
        self.assertEqual(v.estado_pulso(), {"modo": "lotes", "cada": 5.0, "aviso": ""})
        reloj[0] += 2
        self.assertAlmostEqual(v.vuelta_pulso(), 3.0, places=3)              # todavía no toca
        self.assertEqual(len(p.lotes), 1)
        reloj[0] += 3
        v.vuelta_pulso()
        self.assertEqual(len(p.lotes), 2)
        # la cotización completa baja a metadatos: a los 13 s no se vuelve a pedir (antes, cada 12 s)
        n = p.cuenta("/v8/finance/chart/")
        reloj[0] += 8
        v.vuelta_pulso()
        v.esperar(5)
        self.assertEqual(p.cuenta("/v8/finance/chart/"), n)
        # nadie mira más de un minuto: el pulso se apaga y el ritmo vuelve al de siempre
        reloj[0] += 61
        self.assertIsNone(v.vuelta_pulso())
        self.assertEqual(v.estado_pulso()["modo"], "apagado")
        self.assertEqual(v.siguiente(), 15)

    def test_techo_de_30_por_minuto(self):
        tickers = ["T%02d" % i for i in range(46)]
        p = SparkFalso(abiertas(tickers), {t: chispa(t, [50.0 + i], 49.0 + i) for i, t in enumerate(tickers)}, sin_cache=True)
        reloj = [float(int(time.time()))]                                   # segundos enteros: las sumas de 7.5 s son exactas
        p.reloj = reloj
        t0 = reloj[0]
        v = vivo_a_mano(p, tickers, reloj)
        # el arranque (la primera cotización de los 46) ya gastó el minuto: el pulso espera a que haya cupo
        e = v.vuelta_pulso()
        self.assertEqual(p.lotes, [])
        self.assertGreater(e, 55)
        fin = t0 + 300
        while reloj[0] < fin:
            reloj[0] += max(0.2, e or 1.0)
            v.mirar(tickers)                                                  # la app sigue preguntando
            e = v.vuelta_pulso()
            v.esperar(5)
        marcas = [t for t, _ in p.marcas]
        for a in marcas:
            if a >= t0 + 60:                                                  # ya sin el arranque
                self.assertLessEqual(sum(1 for t in marcas if a <= t < a + 60), MAPA.TECHO)   # ≤ 30 en cualquier minuto
        pulsos = sorted({t for t, u in p.marcas if "/spark" in u})
        self.assertGreater(len(pulsos), 25)
        self.assertTrue(all(abs((b - a) - 7.5) < 0.3 for a, b in zip(pulsos, pulsos[1:])), pulsos)   # 3 consultas cada 7.5 s
        self.assertTrue(all(len(l) <= 20 for l in p.lotes))
        self.assertEqual(v.siguiente(), 8)
        # y las cotizaciones completas (metadatos) siguen llegando con lo que deja el pulso
        completas = [t for t, u in p.marcas if "/chart/" in u and t > t0 + 60]
        self.assertGreater(len(completas), 10)

    def test_con_pocos_tickers_cada_5_s(self):
        tickers = ["T%02d" % i for i in range(20)]
        p = SparkFalso(abiertas(tickers), {t: chispa(t, [50.0], 49.0) for t in tickers})
        reloj = [time.time() + 61]                                           # el arranque ya pasó
        v = MAPA.Vivo(p)
        v.auto_pulso, v.reloj = False, (lambda: reloj[0])
        for t in tickers:
            v.poner(t, p.precio(t))
        v.mirar(tickers)
        v.vuelta_pulso()
        self.assertEqual((v._intervalo, len(p.lotes), v.siguiente()), (5.0, 1, 5))

    def test_si_otros_gastan_el_cupo_el_pulso_espera(self):
        tickers = ["T%02d" % i for i in range(5)]
        p = SparkFalso(abiertas(tickers), {t: chispa(t, [50.0], 49.0) for t in tickers})
        reloj = [time.time() + 61]
        v = MAPA.Vivo(p)
        v.auto_pulso, v.reloj = False, (lambda: reloj[0])
        for t in tickers:
            v.poner(t, p.precio(t))
        v.mirar(tickers)
        p.uso_yahoo = lambda segundos=60: 30                                # la app y la historia ya usaron las 30
        e = v.vuelta_pulso()
        self.assertEqual(p.lotes, [])
        self.assertGreater(e, 0)
        p.uso_yahoo = lambda segundos=60: 29
        v.vuelta_pulso()
        self.assertEqual(len(p.lotes), 1)

    def test_si_el_spark_falla_sigue_uno_por_uno(self):
        tickers = ["T%02d" % i for i in range(4)]
        p = SparkFalso(abiertas(tickers), {}, sin_cache=True)
        p.falla_spark = "400"
        reloj = [time.time()]
        v = vivo_a_mano(p, tickers, reloj)
        self.assertEqual(v.vuelta_pulso(), 60.0)
        e = v.estado_pulso()
        self.assertEqual(e["modo"], "uno_por_uno")
        self.assertIn("una consulta por empresa", e["aviso"])
        self.assertEqual(v.siguiente(), 15)                                  # el ritmo de siempre
        n = p.cuenta("/v8/finance/chart/")
        reloj[0] += mw.TTL_ABIERTO + 1
        v.mirar(tickers)
        self.assertGreater(v.vuelta_pulso(), 0)
        v.esperar(5)
        self.assertEqual(p.cuenta("/v8/finance/chart/"), n + 4)              # el camino de siempre: una por ticker
        self.assertEqual(p.cuenta("/spark"), 1)                               # y no se insiste con el spark
        reloj[0] += MAPA.REINTENTO_RARO
        v.mirar(tickers)
        p.falla_spark = None
        p.chispas = {t: chispa(t, [70.0], 49.0) for t in tickers}
        for t in tickers:                                                     # la completa dice lo mismo (llegue antes o después)
            p.fichas[t]["regularMarketPrice"] = 70.0
        v.vuelta_pulso()
        v.esperar(5)
        self.assertEqual((v.estado_pulso()["modo"], v.cot("T00")["precio"]), ("lotes", 70.0))   # quince minutos después vuelve a probar
        # por la red se vuelve a probar en un minuto
        p.falla_spark = "red"
        reloj[0] += 10
        v.mirar(tickers)
        v.vuelta_pulso()
        self.assertEqual(v._spark["espera"], MAPA.REINTENTO_RED)

    def test_siguiente_5_60_300(self):
        f = {"ABRE": meta("ABRE", 10, "USD", sesion(-3600, 3600), previo=9),
             "PRE": meta("PRE", 20, "USD", sesion(1800, 20000, pre=7200), hace=60000),
             "CIERRA": meta("CIERRA", 50, "USD", sesion(-30000, -7200), hace=7300)}
        for t, esperado in (("ABRE", 5), ("PRE", 60), ("CIERRA", mw.TTL_CERRADO)):
            v = vivo_a_mano(SparkFalso(f), [t])
            self.assertEqual(v.siguiente(), esperado, t)
            self.assertEqual(v.estado_pulso()["modo"], "lotes" if t == "ABRE" else "apagado")
        # una bolsa abierta y otra cerrada: hay pulso (y la cerrada va en él)
        self.assertEqual(vivo_a_mano(SparkFalso(f), ["ABRE", "CIERRA"]).siguiente(), 5)
        # el dólar cotiza casi siempre: por sí solo no enciende el pulso
        g = dict(f, **{"MXN=X": meta("MXN=X", 19.5, "MXN", sesion(-3600, 3600))})
        self.assertEqual(vivo_a_mano(SparkFalso(g), ["CIERRA"], acomp=["MXN=X"]).siguiente(), mw.TTL_CERRADO)

    def test_cambio_de_sesion_pide_la_completa(self):
        f = {"AAA": meta("AAA", 11.0, "USD", sesion(-7200, 7200), hace=900, previo=9.0)}
        p = SparkFalso(f, {"AAA": chispa("AAA", [11.0], 9.0, hace=900, desde=-6300, hasta=8100)}, sin_cache=True)
        reloj = [time.time()]
        v = vivo_a_mano(p, ["AAA"], reloj)
        v.vuelta_pulso()
        self.assertEqual(v.cot("AAA")["estado_mercado"], "abierto")
        n = p.cuenta("/v8/finance/chart/AAA")
        p.chispas["AAA"] = chispa("AAA", [11.0], 9.0, hace=600, desde=-6600, hasta=0)   # la sesión cerró hace 10 minutos
        reloj[0] += 5
        v.vuelta_pulso()
        self.assertEqual(v.cot("AAA")["estado_mercado"], "cerrado")
        v.pedir(["AAA"])
        v.esperar(5)
        self.assertEqual(p.cuenta("/v8/finance/chart/AAA"), n + 1)            # para saber si sigue post o cuándo abre

    def test_hilo_de_fondo(self):
        tickers = ["T%02d" % i for i in range(3)]
        p = SparkFalso(abiertas(tickers), {t: chispa(t, [77.0], 49.0) for t in tickers})
        v = MAPA.Vivo(p)
        self.addCleanup(v.parar)
        v.pedir(tickers)
        v.esperar(10)
        v.mirar(tickers)                                                      # con auto_pulso, el pulso corre solo
        fin = time.time() + 5
        while time.time() < fin and v.cot("T01")["precio"] != 77.0:
            time.sleep(0.05)
        self.assertEqual(v.cot("T01")["precio"], 77.0)
        v.parar()
        fin = time.time() + 3
        while time.time() < fin and v._hilo_pulso is not None:
            time.sleep(0.05)
        self.assertIsNone(v._hilo_pulso)


# ---------------------------------------------------------------------------
# /api/mapa/precios: lo ligero, cada pocos segundos
# ---------------------------------------------------------------------------

class PruebaRutaPrecios(unittest.TestCase):
    def setUp(self):
        import test_inicio_v2 as TI
        self.dir = tempfile.mkdtemp(prefix="mw-vivo-mapa-")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.bib, self.ids = TI.biblioteca_mapa(self.dir)                   # AAA (valuada) y BBB, en dólares
        self.p = SparkFalso({"AAA": meta("AAA", 50.0, "USD", sesion(-3600, 3600), previo=49.0, zona="America/New_York"),
                             "BBB": meta("BBB", 30.0, "USD", sesion(-3600, 3600), previo=30.0, zona="America/New_York")})

    def servidor(self):
        srv = mw.crear_servidor(self.bib, 0, html=os.path.join(self.dir, "no.html"), precios=self.p)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        self.addCleanup(lambda: getattr(srv, "v2", None) and srv.v2["vivo"].parar())
        self.srv = srv
        self.url = "http://127.0.0.1:%d" % srv.server_address[1]
        self.abrir = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def get(self, ruta, cab=None, metodo="GET"):
        req = urllib.request.Request(self.url + ruta, headers=cab or {}, method=metodo)
        try:
            with self.abrir.open(req, timeout=15) as r:
                return r.status, json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            raw = e.read()
            e.close()
            return e.code, json.loads(raw.decode("utf-8"))

    def test_todo_y_luego_solo_lo_que_cambio(self):
        with mock.patch.dict(os.environ, {"MW_PRECIOS_SIMULADOS": ""}):
            self.servidor()
            st, m = self.get("/api/mapa?espera=10")
            self.assertEqual(st, 200)
            self.assertTrue(m["siguiente"] == 2 or m["siguiente"] >= 15, m["siguiente"])   # el mapa completo, a su ritmo de siempre
            st, d = self.get("/api/mapa/precios")
        self.assertEqual(st, 200)
        self.assertEqual(set(d), {"hora", "siguiente", "mercado", "precios", "simulado", "pulso"})
        self.assertIsInstance(d["hora"], int)
        self.assertEqual((d["siguiente"], d["mercado"], d["simulado"]), (5, "abierto", False))
        a = d["precios"][self.ids["AAA"]]
        self.assertEqual(a, {"ticker": "AAA", "precio": 50.0, "perf1D": 2.04, "hora": a["hora"], "retraso_min": 0})
        self.assertEqual(d["precios"][self.ids["BBB"]]["perf1D"], 0.0)
        self.assertEqual(m["filas"][0]["perf"]["1D"], a["perf1D"])           # el mismo 1D que el mapa
        # nada cambió: nada viene
        st, d2 = self.get("/api/mapa/precios?desde=%d" % d["hora"])
        self.assertEqual((st, d2["precios"]), (200, {}))
        self.assertEqual(d2["mercado"], "abierto")
        # llega un precio nuevo de AAA (y uno de 20 minutos de retraso, como la BMV): solo viene AAA
        v = self.srv.v2["vivo"]
        q = v.cot("AAA")
        v.poner("AAA", dict(q, precio=51.0, hora_ts=int(time.time()) - 1200))
        st, d3 = self.get("/api/mapa/precios?desde=%d" % d2["hora"])
        self.assertEqual(list(d3["precios"]), [self.ids["AAA"]])
        self.assertEqual((d3["precios"][self.ids["AAA"]]["precio"], d3["precios"][self.ids["AAA"]]["perf1D"],
                          d3["precios"][self.ids["AAA"]]["retraso_min"]), (51.0, 4.08, 20))
        # errores de forma y de método
        self.assertEqual(self.get("/api/mapa/precios?desde=ayer")[0], 400)
        self.assertEqual(self.get("/api/mapa/precios", metodo="POST")[0], 405)

    def test_protegida_con_la_llave(self):
        self.servidor()
        self.assertEqual(self.get("/api/mapa/precios")[0], 200)              # un programa de esta computadora
        self.assertEqual(self.get("/api/mapa/precios", {"Sec-Fetch-Site": "cross-site"})[0], 403)
        self.assertEqual(self.get("/api/mapa/precios", {"Origin": "https://evil.example"})[0], 403)
        self.assertEqual(self.get("/api/mapa/precios", {"Origin": self.url, "Sec-Fetch-Site": "same-origin", "Sec-Fetch-Mode": "cors",
                                                         "X-MW-Token": "no-es"})[0], 200)   # un GET del propio origen
        self.assertEqual(self.get("/api/mapa/precios", {"Origin": self.url, "Sec-Fetch-Site": "same-site", "X-MW-Token": "no-es"})[0], 403)
        self.assertEqual(self.get("/api/mapa/precios", {"Origin": self.url, "Sec-Fetch-Site": "same-site", "X-MW-Token": self.srv.token})[0], 200)

    def test_cuesta_milisegundos(self):
        self.servidor()
        self.get("/api/mapa?espera=10")
        mapa = self.srv.v2["mapa"]
        with mock.patch.object(MAPA.VAL, "valorar", side_effect=AssertionError("no debe valuar")):
            t = time.time()
            for _ in range(50):
                mapa.precios_vivos()
            self.assertLess((time.time() - t) / 50, 0.02)

    def test_sin_mapa_previo_tambien_contesta(self):
        import cartera as CAR
        m = MAPA.Mapa(self.bib, CAR.Cartera(self.dir), MAPA.Vivo(self.p))
        m.vivo.auto_pulso = False
        d = m.precios_vivos()
        self.assertEqual(d["precios"], {})                                   # todavía no llega nada: nunca se inventa
        m.vivo.esperar(10)
        d = m.precios_vivos()
        self.assertEqual(sorted(x["ticker"] for x in d["precios"].values()), ["AAA", "BBB"])

    def test_retraso_y_mercado_junto(self):
        a = time.time()
        self.assertEqual(MAPA.retraso_min({"estado_mercado": "abierto", "hora_ts": a - 5 * 60}, a), 0)
        self.assertEqual(MAPA.retraso_min({"estado_mercado": "abierto", "hora_ts": a - 20 * 60}, a), 20)
        self.assertEqual(MAPA.retraso_min({"estado_mercado": "cerrado", "hora_ts": a - 600 * 60}, a), 0)
        self.assertEqual(MAPA.retraso_min({"estado_mercado": "abierto", "hora": "2026-12-02T10:00-06:00"},
                                          mw.datetime.fromisoformat("2026-12-02T10:31-06:00").timestamp()), 31)
        self.assertEqual([MAPA.mercado_junto(x) for x in (["abierto", "abierto", None], ["abierto", "cerrado"], ["post"], [None], [])],
                         ["abierto", "mixto", "post", None, None])


class PruebaSimulador(unittest.TestCase):
    def test_apagado_por_defecto(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("MW_PRECIOS_SIMULADOS", None)
            self.assertFalse(MAPA.Vivo(None).simulado)
        with mock.patch.dict(os.environ, {"MW_PRECIOS_SIMULADOS": "0"}):
            self.assertFalse(MAPA.Vivo(None).simulado)

    def test_mueve_poquito_con_la_bolsa_cerrada_y_no_toca_lo_demas(self):
        f = {"CIERRA": meta("CIERRA", 50.0, "USD", sesion(-30000, -7200), hace=7300, previo=51.0)}
        with mock.patch.dict(os.environ, {"MW_PRECIOS_SIMULADOS": "1"}):
            p = SparkFalso(f)
            v = vivo_a_mano(p, ["CIERRA"])
        self.assertTrue(v.simulado)
        self.assertEqual(v.siguiente(), 5)                                   # aunque la bolsa esté cerrada
        precios = set()
        for _ in range(8):
            self.assertEqual(v.vuelta_pulso(), 5.0)
            q, cuando = v.cot_viva("CIERRA")
            self.assertTrue(q["simulado"])
            self.assertLessEqual(abs(q["precio"] / 50.0 - 1), 0.003 + 1e-9)    # ±0.3 % sobre la última real
            self.assertIsNotNone(cuando)
            precios.add(q["precio"])
        self.assertGreater(len(precios), 1)
        self.assertEqual(p.lotes, [])                                         # no le pregunta a Yahoo
        self.assertEqual(v.cot("CIERRA")["precio"], 50.0)                    # valuaciones, cartera e impuestos ven el real
        self.assertEqual(v.estado_pulso()["modo"], "simulado")


# ---------------------------------------------------------------------------
# Terminal: el screener se mueve al ritmo del pulso
# ---------------------------------------------------------------------------

class PruebaTerminalVivo(unittest.TestCase):
    def test_vuelta_de_precios_y_ritmo(self):
        import terminal as T
        import test_inicio_v2 as TI
        d0 = tempfile.mkdtemp(prefix="mw-vivo-term-")
        self.addCleanup(shutil.rmtree, d0, True)
        bib, _ = TI.biblioteca_mapa(d0)
        with mock.patch.object(mw, "ias_conectadas", lambda: []):
            d = T.Datos(bib, hilos=False)
        p = SparkFalso({"AAA": meta("AAA", 50.0, "USD", sesion(-3600, 3600), previo=49.0),
                        "BBB": meta("BBB", 30.0, "USD", sesion(-3600, 3600), previo=30.0),
                        "^GSPC": meta("^GSPC", 7400.0, "USD", sesion(-3600, 3600), previo=7404.2)},
                       {"AAA": chispa("AAA", [52.0], 49.0), "BBB": chispa("BBB", [31.0], 30.0)})
        d.vivo = MAPA.Vivo(p)
        d.vivo.auto_pulso = False
        self.addCleanup(d.vivo.parar)
        self.assertEqual(d._vuelta_precios(espera=15), 5)                    # bolsa abierta: cada 5 s
        self.assertEqual((d.precio["AAA"]["p"], d.precio["AAA"]["prev"], d.precio["AAA"]["moneda"]), (50.0, 49.0, "USD"))
        self.assertRegex(d.precio["AAA"]["hora"], r"^\d{2}:\d{2}$")
        self.assertEqual(d.mercados["^GSPC"]["p"], 7400.0)                   # la franja de mercados va en el mismo pulso
        d.vivo.vuelta_pulso()
        d._vuelta_precios(espera=5)
        self.assertEqual((d.precio["AAA"]["p"], d.precio["BBB"]["p"]), (52.0, 31.0))
        self.assertEqual(d.ritmo, 5)
        self.assertEqual([T.texto_ritmo(s) for s in (5, 15, 60, 300)], ["cada 5 s", "cada 15 s", "cada 1 min", "cada 5 min"])
        self.assertIn("5 s", T.texto_ritmo(None))
        txt = "".join(T.Pantalla(d).ayuda(120, 60).filas)
        self.assertIn("Los precios se revisan cada 5 s", txt)
        self.assertNotIn("90 s", txt)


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
