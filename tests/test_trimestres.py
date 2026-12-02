# -*- coding: utf-8 -*-
"""Pruebas de los estados trimestrales (trimestres.py y sus ganchos en mw.py).

Sin internet: los companyfacts de la SEC y la respuesta de Yahoo son recortes de datos reales guardados en
datos_trimestres/ (solo los conceptos que usa Meisterwerk y los últimos años), y las fuentes son de mentira. Si algo
intentara la red de verdad, la prueba truena. Ningún servidor usa el puerto 8765 (puerto 0). Todo en carpetas temporales.

Correr desde esta carpeta:  MW_SIN_RED=1 python -I test_trimestres.py
"""
import contextlib
import copy
import io
import json
import os
import shutil
import socket
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from unittest import mock

os.environ.setdefault("MW_SIN_RED", "1")
AQUI = os.path.dirname(os.path.abspath(__file__))
APP = os.path.abspath(os.path.join(AQUI, "..", "app"))
DATOS = os.path.join(AQUI, "datos_trimestres")
sys.dont_write_bytecode = True
sys.path.insert(0, APP)
import mw  # noqa: E402
import trimestres as TQ  # noqa: E402

CIKS = {"MU": 723125, "AAPL": 320193, "ENR": 1632790, "KO": 21344, "TSM": 1046179}
_CACHE_JSON = {}


def cargar(nombre):
    if nombre not in _CACHE_JSON:
        with open(os.path.join(DATOS, nombre), encoding="utf-8") as f:
            _CACHE_JSON[nombre] = json.load(f)
    return copy.deepcopy(_CACHE_JSON[nombre])


def sec_de(t, escala=1000000):
    return TQ.extraer_sec(cargar("sec_%s.json" % t), escala, t)


def ids(r, anio=None):
    return [p["id"] for p in r["periodos"] if anio is None or p["anio"] == anio]


def periodo(r, i):
    return next(p for p in r["periodos"] if p["id"] == i)


class SinRed(object):
    """Durante la prueba, cualquier intento de abrir una conexión de verdad truena."""

    def __enter__(self):
        def prohibido(*a, **k):
            raise AssertionError("intentó usar la red de verdad: %r" % (a[:1],))
        self._p = [mock.patch.object(socket, "create_connection", prohibido), mock.patch.object(socket, "getaddrinfo", prohibido),
                   mock.patch.object(urllib.request, "urlopen", prohibido)]
        for p in self._p:
            p.start()
        return self

    def __exit__(self, *a):
        for p in self._p:
            p.stop()


# ---------------------------------------------------------------------------
# Fuentes de mentira (con los datos reales recortados)
# ---------------------------------------------------------------------------

class SecFija(object):
    def __init__(self, caida=False):
        self.caida, self.llamadas = caida, []

    def buscar(self, ticker):
        t = mw.normalizar_ticker(ticker)
        if self.caida:
            raise mw.ErrorRed("La SEC no respondió (de mentira).")
        if t not in CIKS:
            raise mw.NoEncontrado("%s no reporta a la SEC." % t)
        return {"ticker": t, "cik": CIKS[t], "nombre": "%s Corp" % t}

    def hechos(self, cik):
        self.llamadas.append(int(cik))
        if self.caida:
            raise mw.ErrorRed("La SEC no respondió (de mentira).")
        t = {v: k for k, v in CIKS.items()}.get(int(cik))
        if t is None:
            raise mw.NoEncontrado("La SEC no tiene datos XBRL de esa empresa.")
        return cargar("sec_%s.json" % t)


class YahooFijo(object):
    """Lo que el llenado y los trimestres le piden a Yahoo. TSM y 2330.TW responden con el recorte de TSM."""
    TIENE = ("TSM", "2330.TW")

    def __init__(self, caida=False):
        self.caida, self.pedidos = caida, []

    def trimestrales(self, t):
        self.pedidos.append(t)
        if self.caida:
            raise mw.ErrorRed("Yahoo no respondió (de mentira).")
        if t not in self.TIENE:
            raise mw.NoEncontrado("Yahoo no tiene trimestres de %s." % t)
        return cargar("yahoo_q_TSM.json")

    def empresa(self, t):
        t = mw.normalizar_ticker(t)
        if t not in self.TIENE:
            raise mw.NoEncontrado("Yahoo no conoce %s" % t)
        return {"ticker": t, "nombre": "Taiwan Semiconductor Manufacturing", "bolsa": "TAI"}

    def buscar(self, texto, n=8):
        return []

    def estados(self, t):
        t = mw.normalizar_ticker(t)
        if t not in self.TIENE:
            raise mw.NoEncontrado("sin estados")
        return {"facts": {"yahoo": mw.yahoo_a_hechos(cargar("yahoo_q_TSM.json"), t)}}


class EsefNada(object):
    def entidad(self, nombre):
        raise mw.NoEncontrado("no está en ESEF")

    def hechos(self, lei, anios=10):
        raise mw.NoEncontrado("no está en ESEF")


class PreciosFijos(object):
    def precio(self, t):
        return {"ticker": t, "precio": 10, "moneda": "TWD" if t in YahooFijo.TIENE else "USD"}


def fuentes_fijas(sec=None, yahoo=None):
    return mw.Fuentes(sec=sec or SecFija(), yahoo=yahoo or YahooFijo(), esef=EsefNada(), precios=PreciosFijos())


# ---------------------------------------------------------------------------
# Una empresa inventada, para los casos que los datos reales no traen a la vista
# ---------------------------------------------------------------------------

def _h(val, fin, ini=None, filed="2025-04-30", accn="0000000001-25-000001", form="10-Q"):
    d = {"val": val, "end": fin, "filed": filed, "accn": accn, "form": form}
    if ini:
        d["start"] = ini
    return d


def sintetica():
    """Año calendario. 2024: solo el 10-K. 2025: tres 10-Q y el 10-K. 2026: el 10-Q del T1 (año en curso).
    El T1 de 2025 se reexpresó (100 → 110) en el 10-Q de 2026; el acumulado de 9 meses es el original (350).
    La utilidad no trae acumulado de 9 meses (T4 = año − T1 − T2 − T3). El flujo y el CAPEX solo vienen acumulados."""
    Q1, Q2, Q3 = ("2025-01-01", "2025-03-31"), ("2025-04-01", "2025-06-30"), ("2025-07-01", "2025-09-30")
    A24, A25, Q126 = ("2024-01-01", "2024-12-31"), ("2025-01-01", "2025-12-31"), ("2026-01-01", "2026-03-31")
    f1, f2, f3 = ("2025-04-30", "A-25-1"), ("2025-07-30", "A-25-2"), ("2025-10-30", "A-25-3")
    k24, k25, q26 = ("2025-02-15", "K-25"), ("2026-02-15", "K-26"), ("2026-04-30", "A-26-1")
    q = lambda v, p, f, form="10-Q": _h(v, p[1], p[0], f[0], f[1], form)
    i = lambda v, fin, f, form="10-Q": _h(v, fin, None, f[0], f[1], form)
    usd = lambda *xs: {"units": {"USD": list(xs)}}
    g = {
        "Revenues": usd(q(450, A24, k24, "10-K"), q(100, Q1, f1), q(110, Q1, q26), q(120, Q2, f2), q(220, ("2025-01-01", "2025-06-30"), f2),
                        q(130, Q3, f3), q(350, ("2025-01-01", "2025-09-30"), f3), q(500, A25, k25, "10-K"), q(115, Q126, q26)),
        "NetIncomeLoss": usd(q(40, A24, k24, "10-K"), q(10, Q1, f1), q(12, Q2, f2), q(14, Q3, f3), q(50, A25, k25, "10-K"), q(11, Q126, q26)),
        "NetCashProvidedByUsedInOperatingActivities": usd(q(180, A24, k24, "10-K"), q(30, Q1, f1), q(70, ("2025-01-01", "2025-06-30"), f2),
                                                          q(120, ("2025-01-01", "2025-09-30"), f3), q(200, A25, k25, "10-K"), q(33, Q126, q26)),
        "PaymentsToAcquirePropertyPlantAndEquipment": usd(q(20, A24, k24, "10-K"), q(5, Q1, f1), q(11, ("2025-01-01", "2025-06-30"), f2),
                                                          q(18, ("2025-01-01", "2025-09-30"), f3), q(25, A25, k25, "10-K"), q(6, Q126, q26)),
        "InterestExpense": usd(q(8, A24, k24, "10-K"), q(2, Q1, f1), q(2, Q2, f2), q(3, Q3, f3), q(7, ("2025-01-01", "2025-09-30"), f3),
                               q(9, A25, k25, "10-K"), q(2, Q126, q26)),
        "WeightedAverageNumberOfDilutedSharesOutstanding": {"units": {"shares": [
            q(1000000, A24, k24, "10-K"), q(1010000, Q1, f1), q(1020000, Q2, f2), q(1030000, Q3, f3), q(1025000, A25, k25, "10-K"),
            q(1040000, Q126, q26)]}},
        "Assets": usd(i(1000, "2024-12-31", k24, "10-K"), i(1010, "2025-03-31", f1), i(1020, "2025-06-30", f2), i(1030, "2025-09-30", f3),
                      i(1040, "2025-12-31", k25, "10-K"), i(1050, "2026-03-31", q26)),
        "Liabilities": usd(i(600, "2024-12-31", k24, "10-K"), i(600, "2025-03-31", f1), i(600, "2025-06-30", f2), i(600, "2025-09-30", f3),
                           i(600, "2025-12-31", k25, "10-K"), i(600, "2026-03-31", q26)),
        "StockholdersEquity": usd(i(400, "2024-12-31", k24, "10-K"), i(410, "2025-03-31", f1), i(420, "2025-06-30", f2),
                                  i(430, "2025-09-30", f3), i(440, "2025-12-31", k25, "10-K"), i(450, "2026-03-31", q26)),
    }
    return {"cik": 999, "entityName": "Empresa Inventada", "facts": {"us-gaap": g}}


# ---------------------------------------------------------------------------
# 1. De companyfacts a trimestres (SEC)
# ---------------------------------------------------------------------------

class PruebaSec(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mu, cls.aapl, cls.enr, cls.ko = sec_de("MU"), sec_de("AAPL"), sec_de("ENR"), sec_de("KO")

    def test_forma_del_contrato(self):
        r = self.mu
        self.assertEqual((r["ticker"], r["moneda"], r["escala"], r["clase"], r["cierreFiscal"]), ("MU", "USD", 1000000, "oficial", {"mes": 8}))
        self.assertEqual(r["fuente"], "SEC XBRL 10-Q/10-K · CIK 723125 · último 10-Q 2026-06-25")
        self.assertEqual(r["ultimoAnual"], {"anio": "2026", "cierre": "2026-09-03"})
        self.assertRegex(r["actualizado"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+00:00$")
        for k in ("periodos", "cuentas", "derivadas", "avisos", "faltan"):
            self.assertIn(k, r)
        self.assertEqual(periodo(r, "2026T1"), {"id": "2026T1", "anio": "2026", "t": 1, "ini": "2025-08-29", "fin": "2025-11-27",
                                                "forma": "10-Q", "presentado": "2025-12-18", "derivado": []})
        self.assertEqual(periodo(r, "2026T4"), {"id": "2026T4", "anio": "2026", "t": 4, "ini": "2026-05-29", "fin": "2026-09-03",
                                                "forma": "10-K", "presentado": "2026-10-09", "derivado": ["t4"]})
        self.assertEqual(ids(r), sorted(ids(r)))                       # orden ascendente
        self.assertEqual(ids(r, "2025"), ["2025T1", "2025T2", "2025T3", "2025T4"])
        json.dumps(r, allow_nan=False)                                 # JSON limpio

    def test_t1_a_t3_sueltos_y_t4_derivado(self):
        rev = self.mu["cuentas"]["rev"]
        self.assertEqual([rev["2026T%d" % n] for n in (1, 2, 3)], [13643, 23860, 41456])   # los de 3 meses del 10-Q
        self.assertEqual(rev["2026T4"], 133188 - 78959)                                     # año (10-K) − 9 meses
        self.assertIn("T4 = año completo − 9 meses (2024–2026)", self.mu["derivadas"])

    def test_flujo_diferenciado(self):
        cfo = self.mu["cuentas"]["cfo"]
        self.assertEqual([cfo["2026T%d" % n] for n in (1, 2, 3, 4)], [8411, 20314 - 8411, 45702 - 20314, 89675 - 45702])
        self.assertEqual(periodo(self.mu, "2026T2")["derivado"], ["flujo"])
        self.assertIn("flujo por trimestre = acumulado − acumulado anterior", self.mu["derivadas"])

    def test_balance_t4_es_el_cierre_anual_y_acciones(self):
        anual = mw.extraer_sec(cargar("sec_MU.json"), 3, 1000000)["cuentas"]
        for k in ("ta", "tl", "eq", "cash", "ca", "cl"):
            self.assertEqual(self.mu["cuentas"][k]["2026T4"], anual[k]["2026"], k)
            self.assertEqual(self.mu["cuentas"][k]["2025T4"], anual[k]["2025"], k)
        self.assertNotEqual(self.mu["cuentas"]["ta"]["2026T3"], anual["ta"]["2026"])
        sh = self.mu["cuentas"]["shares"]
        self.assertEqual((sh["2026T1"], sh["2026T4"]), (1138000000, anual["shares"]["2026"]))   # T4: promedio del año
        self.assertTrue(any(x.startswith("acciones del T4 = promedio del año completo") for x in self.mu["derivadas"]))

    def test_suma_de_4_trimestres_igual_al_anual(self):
        for t, r in (("MU", self.mu), ("AAPL", self.aapl), ("ENR", self.enr), ("KO", self.ko)):
            anual = mw.extraer_sec(cargar("sec_%s.json" % t), 5, 1000000)["cuentas"]
            revisados = 0
            for y in {p["anio"] for p in r["periodos"]}:
                q = ids(r, y)
                if len(q) != 4 or y not in anual["rev"]:
                    continue
                for k in ("rev", "ni", "cfo", "capex", "tax"):
                    if k in anual and y in anual[k]:
                        s = sum(r["cuentas"][k][i] for i in q)
                        self.assertLessEqual(abs(s - anual[k][y]), 0.005 * abs(anual[k][y]) + 0.001, (t, y, k, s, anual[k][y]))
                        revisados += 1
            self.assertGreaterEqual(revisados, 10, t)
            self.assertFalse([x for x in r["avisos"] if "no cuadra" in x], t)

    def test_signos_negativos(self):
        for k in ("capex", "div", "int"):
            vals = list(self.mu["cuentas"][k].values())
            self.assertTrue(vals and all(v <= 0 for v in vals), k)
        self.assertEqual(self.mu["cuentas"]["capex"]["2026T1"], -5389)

    def test_escala(self):
        r = sec_de("MU", 1000)
        self.assertEqual((r["escala"], r["cuentas"]["rev"]["2026T1"], r["cuentas"]["cfo"]["2026T2"]), (1000, 13643000, 11903000))
        self.assertEqual(r["cuentas"]["shares"]["2026T1"], 1138000000)                     # acciones en unidades
        with self.assertRaises(mw.MWError):
            TQ.extraer_sec(cargar("sec_MU.json"), 0)

    def test_septiembre_y_semanas(self):
        a = self.aapl
        self.assertEqual((a["cierreFiscal"], a["ultimoAnual"]["cierre"]), ({"mes": 9}, "2026-09-26"))
        self.assertEqual((periodo(a, "2026T1")["ini"], periodo(a, "2026T1")["fin"]), ("2025-09-28", "2025-12-27"))
        self.assertEqual(a["cuentas"]["rev"]["2026T1"], 143756)
        self.assertEqual(ids(a, "2026"), ["2026T1", "2026T2", "2026T3", "2026T4"])
        # MU: año de 53 semanas (cierra el 3 de septiembre): su T4 dura 98 días y sigue siendo de 2026
        self.assertEqual(periodo(self.mu, "2025T4")["fin"], "2025-08-28")

    def test_anio_calendario_y_anio_en_curso(self):
        k = self.ko
        self.assertEqual((k["cierreFiscal"], k["ultimoAnual"]), ({"mes": 12}, {"anio": "2025", "cierre": "2025-12-31"}))
        self.assertEqual(ids(k, "2026"), ["2026T1", "2026T2", "2026T3"])                     # después del último 10-K
        self.assertEqual((periodo(k, "2026T1")["fin"], periodo(k, "2026T3")["fin"]), ("2026-04-03", "2026-10-02"))
        self.assertNotIn("2026T4", ids(k))
        self.assertEqual(k["cuentas"]["rev"]["2026T1"], 12472)

    def test_sin_utilidad_de_operacion_queda_en_faltan(self):
        self.assertIn("opInc", self.enr["faltan"])
        self.assertNotIn("opInc", self.enr["cuentas"])                                        # ni en cero
        self.assertGreater(self.enr["cuentas"]["rev"]["2026T1"], 0)

    def test_20f_no_tiene_trimestres(self):
        self.assertFalse(TQ.tiene_10q(cargar("sec_TSM.json")))
        with self.assertRaises(mw.NoEncontrado):
            TQ.extraer_sec(cargar("sec_TSM.json"))


class PruebaSintetica(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.r = TQ.extraer_sec(sintetica(), 1, "INV")

    def test_reexpresion_gana_el_mas_reciente_y_se_avisa(self):
        r = self.r
        self.assertEqual(r["cuentas"]["rev"]["2025T1"], 110)                                   # el reexpresado (presentado en 2026)
        self.assertEqual(r["cuentas"]["rev"]["2025T4"], 500 - 350)                             # año − 9 meses (original)
        self.assertTrue(any(x.startswith("2025: la suma de los 4 trimestres no cuadra") and "(rev)" in x for x in r["avisos"]))
        self.assertEqual(periodo(r, "2025T1")["presentado"], "2025-04-30")                    # se presentó primero en su 10-Q

    def test_t4_sin_9_meses_y_flujo(self):
        r = self.r
        self.assertEqual([r["cuentas"]["ni"]["2025T%d" % n] for n in (1, 2, 3, 4)], [10, 12, 14, 50 - 36])
        self.assertIn("T4 = año completo − (T1 + T2 + T3) (2025)", r["derivadas"])
        self.assertEqual([r["cuentas"]["cfo"]["2025T%d" % n] for n in (1, 2, 3, 4)], [30, 40, 50, 80])
        self.assertEqual([r["cuentas"]["capex"]["2025T%d" % n] for n in (1, 2, 3, 4)], [-5, -6, -7, -7])
        self.assertEqual([r["cuentas"]["int"]["2025T%d" % n] for n in (1, 2, 3, 4)], [-2, -2, -3, -2])
        self.assertEqual(periodo(r, "2025T2")["derivado"], ["flujo"])
        self.assertEqual(periodo(r, "2025T4")["derivado"], ["t4"])

    def test_anio_en_curso_con_etiqueta_proyectada(self):
        r = self.r
        self.assertEqual(ids(r), ["2025T1", "2025T2", "2025T3", "2025T4", "2026T1"])           # 2024 no tiene 10-Q
        self.assertEqual(periodo(r, "2026T1"), {"id": "2026T1", "anio": "2026", "t": 1, "ini": "2026-01-01", "fin": "2026-03-31",
                                                "forma": "10-Q", "presentado": "2026-04-30", "derivado": []})
        self.assertEqual((r["ultimoAnual"]["anio"], r["cuentas"]["ta"]["2026T1"], r["cuentas"]["ta"]["2025T4"]), ("2025", 1050, 1040))

    def test_cierre_de_inicios_de_enero_es_del_anio_anterior(self):
        """52/53 semanas que cierran el 2 de enero: el año fiscal es el anterior (misma regla que los años del anual)."""
        d = sintetica()
        for arr in d["facts"]["us-gaap"].values():
            for lst in arr["units"].values():
                for x in lst:
                    x["end"] = {"2025-12-31": "2026-01-02", "2024-12-31": "2025-01-03"}.get(x["end"], x["end"])
                    x["start"] = {"2025-01-01": "2025-01-04", "2026-01-01": "2026-01-03"}.get(x.get("start"), x.get("start"))
                    if x["start"] is None:
                        del x["start"]
        r = TQ.extraer_sec(d, 1, "INV")
        self.assertEqual(ids(r), ["2025T1", "2025T2", "2025T3", "2025T4", "2026T1"])
        self.assertEqual((r["ultimoAnual"], r["cierreFiscal"]), ({"anio": "2025", "cierre": "2026-01-02"}, {"mes": 12}))


# ---------------------------------------------------------------------------
# 2. Yahoo (agregador) y el orden de las fuentes
# ---------------------------------------------------------------------------

class PruebaYahoo(unittest.TestCase):
    def test_yahoo_quarterly(self):
        r = TQ.extraer_yahoo(cargar("yahoo_q_TSM.json"), "TSM")
        self.assertEqual((r["clase"], r["moneda"], r["cierreFiscal"], r["ultimoAnual"]["anio"]), ("agregador", "TWD", {"mes": 12}, "2025"))
        self.assertEqual(ids(r), ["2025T3", "2025T4", "2026T1", "2026T2", "2026T3"])
        self.assertIn(TQ.AVISO_YAHOO, r["avisos"])
        self.assertEqual(r["cuentas"]["rev"]["2026T3"], 1494243.284)
        self.assertEqual(r["cuentas"]["capex"]["2026T3"], -448472.395)
        self.assertEqual(r["cuentas"]["shares"]["2026T3"], 5186390400)
        self.assertEqual((periodo(r, "2026T2")["forma"], periodo(r, "2026T2")["ini"], periodo(r, "2025T4")["derivado"]), ("Yahoo", "2026-04-01", []))
        self.assertTrue(r["fuente"].startswith("Yahoo Finance (agregador) · TSM"))
        with self.assertRaises(mw.NoEncontrado):
            TQ.extraer_yahoo({"timeseries": {"result": []}}, "TSM")

    def test_mw_yahoo_a_hechos_sigue_igual_para_los_anios(self):
        d = cargar("yahoo_q_TSM.json")
        anual = mw.yahoo_a_hechos(d, "TSM")
        self.assertEqual(sorted(anual), sorted(["NetIncome", "OperatingCashFlow", "TotalAssets", "TotalRevenue"]))
        x = anual["TotalRevenue"]["units"]["TWD"][0]
        self.assertEqual((mw._fecha(x["end"]) - mw._fecha(x["start"])).days, 364)
        q = mw.yahoo_a_hechos(d, "TSM", "quarterly")["TotalRevenue"]["units"]["TWD"][0]
        self.assertEqual((mw._fecha(q["end"]) - mw._fecha(q["start"])).days, 90)

    def test_orden_sec_luego_yahoo(self):
        f = fuentes_fijas()
        with SinRed():
            self.assertEqual(TQ.obtener("MU", fuentes=f)["clase"], "oficial")
            self.assertEqual(f.yahoo.pedidos, [])
            r = TQ.obtener("TSM", fuentes=f)                                   # 20-F: la SEC no tiene 10-Q → Yahoo
            self.assertEqual((r["clase"], f.yahoo.pedidos), ("agregador", ["TSM"]))
            self.assertEqual(TQ.obtener("2330.TW", fuentes=f)["clase"], "agregador")   # otra bolsa: directo a Yahoo
            self.assertEqual(f.sec.llamadas, [723125, 1046179])
            self.assertEqual(TQ.obtener(None, cik=723125, fuentes=f)["ticker"], "")       # solo con CIK
            with self.assertRaises(mw.NoEncontrado):
                TQ.obtener("NADA", fuentes=f)
            with self.assertRaises(mw.MWError):
                TQ.obtener("", fuentes=f)
            with self.assertRaises(mw.MWError):
                TQ.obtener("MU", cik="x", fuentes=f)

    def test_errores_de_red(self):
        with SinRed():
            f = fuentes_fijas(sec=SecFija(caida=True))
            with self.assertRaises(mw.ErrorRed):                               # la SEC no respondió: no se cambia por Yahoo
                TQ.obtener("MU", fuentes=f)
            self.assertEqual(f.yahoo.pedidos, [])
            self.assertEqual(TQ.obtener("2330.TW", fuentes=f)["clase"], "agregador")   # otra bolsa: no depende de la SEC
            with self.assertRaises(mw.ErrorRed):
                TQ.obtener("NADA", fuentes=fuentes_fijas(yahoo=YahooFijo(caida=True)))

    def test_con_mw_sin_red_las_fuentes_de_verdad_no_salen(self):
        with SinRed(), mock.patch.dict(os.environ, {"MW_SIN_RED": "1"}):
            with self.assertRaises(mw.ErrorRed):
                TQ.obtener("MU", fuentes=mw.Fuentes())
            with self.assertRaises(mw.ErrorRed):
                TQ.obtener("2330.TW", fuentes=mw.Fuentes())

    def test_cache_de_6_horas_por_ticker_y_escala(self):
        f = fuentes_fijas()
        a = TQ.obtener("MU", escala=1000000, fuentes=f)
        a["cuentas"]["rev"]["2026T1"] = -1                                    # quien lo recibe no ensucia la caché
        b = TQ.obtener("MU", escala=1000000, fuentes=f)
        self.assertEqual((len(f.sec.llamadas), b["cuentas"]["rev"]["2026T1"]), (1, 13643))
        TQ.obtener("MU", escala=1000, fuentes=f)
        self.assertEqual(len(f.sec.llamadas), 2)
        with mock.patch.object(TQ.time, "time", lambda: 1e12):
            TQ.obtener("MU", escala=1000000, fuentes=f)
        self.assertEqual(len(f.sec.llamadas), 3)
        TQ.obtener("MU", fuentes=f, cache=False)
        self.assertEqual(len(f.sec.llamadas), 4)


# ---------------------------------------------------------------------------
# 3. El llenado automático guarda los trimestres en el mismo guardado
# ---------------------------------------------------------------------------

class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="mw-trim-")
        self.bib = mw.Biblioteca(self.tmp)
        self._red = SinRed()
        self._red.__enter__()

    def tearDown(self):
        self._red.__exit__()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def contar_guardados(self):
        n, original = [0], self.bib.guardar

        def guardar(*a, **k):
            n[0] += 1
            return original(*a, **k)
        self.bib.guardar = guardar
        return n


class PruebaLlenado(Base):
    def test_llenar_sec_guarda_trimestres(self):
        r = self.bib.llenar_sec("MU", sec=SecFija())
        self.assertTrue(r["creado"])
        self.assertEqual(r["trimestres"], {"n": 12, "desde": "2024T1", "hasta": "2026T4", "clase": "oficial",
                                           "fuente": "SEC XBRL 10-Q/10-K · CIK 723125 · último 10-Q 2026-06-25"})
        e, a = self.bib.leer("MU")
        t = a["trimestres"]
        self.assertEqual((t["escala"], t["cuentas"]["rev"]["2026T1"], a["escala"]), (1000000, 13643, 1000000))
        self.assertTrue(r["validacion"]["ok"], r["validacion"])
        # «Actualizar datos» con el análisis ya creado: un solo guardado con el anual y los trimestres juntos
        a["trimestres"]["cuentas"]["rev"]["2026T1"] = 1
        self.bib.guardar(a)
        n = self.contar_guardados()
        self.bib.llenar_sec(e["id"], sec=SecFija())
        self.assertEqual(n[0], 1)
        self.assertEqual(self.bib.leer("MU")[1]["trimestres"]["cuentas"]["rev"]["2026T1"], 13643)

    def test_si_los_trimestres_fallan_el_anual_se_guarda_igual(self):
        self.bib.llenar_sec("MU", sec=SecFija())
        viejo = self.bib.leer("MU")[1]["trimestres"]
        with mock.patch.object(TQ, "extraer_sec", side_effect=RuntimeError("se rompió")):
            r = self.bib.llenar_sec("MU", sec=SecFija())
        self.assertTrue(any(x.startswith("No pude armar los trimestres") for x in r["avisos"]), r["avisos"])
        self.assertIsNone(r["trimestres"])
        e, a = self.bib.leer("MU")
        self.assertEqual(mw.calcular_cuentas(a)["rev"]["2026"], 133188)       # el anual, intacto
        self.assertEqual(a["trimestres"], viejo)                              # los trimestres de antes no se borran
        # el módulo nunca lanza: datos rotos dan un aviso
        crudo = TQ.crudo_para_llenado({"origen": "sec", "datos": {"facts": {"us-gaap": "roto"}}}, "MU")
        self.assertIn("error", crudo)
        self.assertEqual(TQ.para_llenado(crudo, 1)[0], None)
        self.assertEqual(TQ.para_llenado({"sec": {"facts": 5}}, 1)[0], None)

    def test_20f_por_sec_avisa_y_por_auto_usa_yahoo(self):
        r = self.bib.llenar_sec("TSM", sec=SecFija())
        self.assertTrue(any(x.startswith("Sin trimestres") for x in r["avisos"]), r["avisos"])
        self.assertNotIn("trimestres", self.bib.leer("TSM")[1])
        f = fuentes_fijas()
        r = self.bib.llenar_auto("TSM", fuentes=f)
        self.assertEqual((r["origen"], r["trimestres"]["clase"]), ("sec", "agregador"))
        t = self.bib.leer("TSM")[1]["trimestres"]
        self.assertEqual((t["moneda"], ids(t)[-1]), ("TWD", "2026T3"))
        self.assertIn(TQ.AVISO_YAHOO, t["avisos"])

    def test_auto_de_otra_bolsa(self):
        r = self.bib.llenar_auto("2330.TW", fuentes=fuentes_fijas())
        self.assertEqual((r["origen"], r["tipo_fuente"], r["trimestres"]["clase"]), ("yahoo", "agregador", "agregador"))
        e, a = self.bib.leer("2330.TW")
        self.assertEqual(a["trimestres"]["cuentas"]["rev"]["2026T3"], 1494243.284)
        # unos trimestres de agregador nunca pisan los oficiales que ya había
        a["trimestres"] = dict(a["trimestres"], clase="oficial", fuente="SEC (de mentira)")
        self.bib.guardar(a)
        r = self.bib.llenar_auto("2330.TW", fuentes=fuentes_fijas())
        self.assertIsNone(r["trimestres"])
        self.assertTrue(any(x.startswith("No reemplacé los trimestres oficiales") for x in r["avisos"]), r["avisos"])
        self.assertEqual(self.bib.leer("2330.TW")[1]["trimestres"]["fuente"], "SEC (de mentira)")

    def test_auto_oficial_con_10q(self):
        f = fuentes_fijas()
        r = self.bib.llenar_auto("KO", fuentes=f)
        self.assertEqual((r["trimestres"]["clase"], r["trimestres"]["hasta"]), ("oficial", "2026T3"))
        self.assertEqual(f.yahoo.pedidos, [])                                  # con 10-Q no hace falta Yahoo
        self.assertEqual(len(f.sec.llamadas), 1)                              # y no se pide nada más a la SEC


# ---------------------------------------------------------------------------
# 4. Ruta HTTP, MCP y comando
# ---------------------------------------------------------------------------

class PruebaRuta(Base):
    def setUp(self):
        super().setUp()
        self._red.__exit__()                                                  # el servidor local sí usa sockets (127.0.0.1)
        self.f = fuentes_fijas()
        self.srv = mw.crear_servidor(self.bib, 0, html=os.path.join(self.tmp, "no-existe.html"), fuentes=self.f)
        self.url = "http://127.0.0.1:%d" % self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.abrir = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        self._red.__enter__()
        super().tearDown()

    def pedir(self, ruta, cabeceras=None):
        req = urllib.request.Request(self.url + ruta, headers=cabeceras or {})
        try:
            with self.abrir.open(req, timeout=15) as r:
                return r.status, json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            cuerpo = e.read()
            e.close()
            return e.code, json.loads(cuerpo.decode("utf-8")) if cuerpo else None

    def test_ruta(self):
        st, r = self.pedir("/api/trimestres?ticker=mu&escala=1000000")
        self.assertEqual((st, r["ticker"], r["clase"], ids(r)[-1], r["cuentas"]["rev"]["2026T1"]), (200, "MU", "oficial", "2026T4", 13643))
        st, r2 = self.pedir("/api/trimestres?ticker=MU&cik=723125&escala=1000")
        self.assertEqual((st, r2["escala"], r2["cuentas"]["rev"]["2026T1"]), (200, 1000, 13643000))
        self.assertEqual(self.pedir("/api/trimestres?ticker=MU")[0], 200)
        self.assertEqual(len(self.f.sec.llamadas), 2)                         # la tercera salió de la caché
        self.assertEqual(self.pedir("/api/trimestres?ticker=2330.TW")[1]["clase"], "agregador")
        self.assertEqual(self.pedir("/api/trimestres?ticker=NADA")[0], 404)
        self.assertEqual(self.pedir("/api/trimestres")[0], 400)
        self.assertEqual(self.pedir("/api/trimestres?ticker=MU&cik=abc")[0], 400)

    def test_token_como_las_demas(self):
        ruta = "/api/trimestres?ticker=MU"
        st, r = self.pedir(ruta, {"Origin": self.url})
        self.assertEqual((st, "llave" in r["error"]), (403, True))            # desde un navegador, sin llave: no
        self.assertEqual(self.pedir(ruta, {"Origin": self.url, "X-MW-Token": "otra"})[0], 403)
        self.assertEqual(self.pedir(ruta, {"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "no-cors"})[0], 403)
        self.assertEqual(self.pedir(ruta, {"Origin": "https://pagina-cualquiera.example"})[0], 403)
        st, r = self.pedir(ruta, {"Origin": self.url, "X-MW-Token": self.srv.token})
        self.assertEqual((st, r["clase"]), (200, "oficial"))
        self.assertEqual(self.pedir(ruta, {"Sec-Fetch-Site": "same-origin"})[0], 200)   # un GET del propio origen, igual que las demás
        for otra in ("/api/biblioteca", "/api/historico?ticker=MU"):          # la misma regla que el resto de /api
            self.assertEqual(self.pedir(otra, {"Origin": self.url})[0], 403, otra)
        req = urllib.request.Request(self.url + "/api/trimestres?ticker=MU", data=b"{}", method="POST",
                                     headers={"Content-Type": "application/json"})
        with self.assertRaises(urllib.error.HTTPError) as cm:
            self.abrir.open(req, timeout=15)
        self.assertEqual(cm.exception.code, 405)                               # solo lectura
        cm.exception.close()


class PruebaMCP(Base):
    def llamar(self, srv, args):
        r = srv.manejar({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "trimestres", "arguments": args}})["result"]
        return bool(r.get("isError")), json.loads(r["content"][0]["text"])

    def test_leer_y_refrescar(self):
        srv = mw.ServidorMCP(self.bib)
        srv.fuentes = fuentes_fijas()
        lista = srv.manejar({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]
        h = [t for t in lista if t["name"] == "trimestres"][0]
        self.assertEqual(sorted(h["inputSchema"]["properties"]), ["refrescar", "ticker_o_id", "todos"])
        self.bib.crear("MU", "Micron", "", "USD", 1000000)
        mal, r = self.llamar(srv, {"ticker_o_id": "MU"})
        self.assertTrue(mal and "refrescar" in r["error"], r)                 # sin refrescar: solo lo guardado (no hay)
        antes = self.bib.leer("MU")[1]
        mal, r = self.llamar(srv, {"ticker_o_id": "MU", "refrescar": True})
        self.assertFalse(mal, r)
        self.assertEqual((r["guardado"], r["total"], len(r["trimestres"]), r["trimestres"][-1]), (True, 12, 8, "2026T4"))
        self.assertEqual(list(r["cuentas"])[:3], ["rev", "cogs", "opex"])
        self.assertEqual(r["cuentas"]["rev"][-1], 54229)
        self.assertEqual(r["derivados"]["2026T4"], ["t4"])
        self.assertIn("todos: true", r["nota"])
        despues = self.bib.leer("MU")[1]
        self.assertEqual(len(despues["trimestres"]["periodos"]), 12)
        self.assertEqual(despues["actualizado"], antes["actualizado"])         # solo el campo de los trimestres
        self.assertEqual({k: v for k, v in despues.items() if k != "trimestres"}, antes)
        n = len(self.f_llamadas(srv))
        mal, r = self.llamar(srv, {"ticker_o_id": "MU", "todos": True})       # leer: sin red
        self.assertEqual((mal, len(r["trimestres"]), "nota" in r), (False, 12, False))
        self.assertEqual(len(self.f_llamadas(srv)), n)
        mal, r = self.llamar(srv, {"ticker_o_id": "TSM", "refrescar": True})  # sin análisis: los trae y no los guarda
        self.assertEqual((mal, r["guardado"], r["clase"]), (False, False, "agregador"))
        self.assertEqual(len(self.bib.listar()["analisis"]), 1)
        mal, r = self.llamar(srv, {"ticker_o_id": "NADA"})
        self.assertTrue(mal)
        self.assertTrue(self.llamar(srv, {"ticker_o_id": "MU", "refrescar": "si"})[0])   # tipos revisados

    @staticmethod
    def f_llamadas(srv):
        return srv.fuentes.sec.llamadas


class PruebaComando(Base):
    def correr(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            codigo = mw.main(["--datos", self.tmp] + list(args))
        return codigo, out.getvalue(), err.getvalue()

    def test_comando(self):
        self.bib.llenar_sec("MU", sec=SecFija())
        codigo, txt, _ = self.correr("--json", "trimestres", "MU")           # lee lo guardado: sin red
        r = json.loads(txt)
        self.assertEqual((codigo, r["trimestres"][-1], len(r["trimestres"]), r["guardado"]), (0, "2026T4", 8, True))
        codigo, txt, _ = self.correr("trimestres", "MU", "--todos")
        self.assertEqual(codigo, 0)
        for x in ("2024T1", "rev", "13,643", "Cómo: T4 = año completo − 9 meses"):
            self.assertIn(x, txt)
        codigo, _, err = self.correr("trimestres", "NADA")                    # sin análisis: los pediría, pero la red está apagada
        self.assertEqual(codigo, 1)
        self.assertIn("MW_SIN_RED", err)


# ---------------------------------------------------------------------------
# 5. Lo demás que toca los trimestres
# ---------------------------------------------------------------------------

class PruebaOtros(unittest.TestCase):
    def test_mapa_y_perfiles(self):
        import mapa
        import perfiles
        self.assertIn("trimestres", mapa.PESADAS)
        a = mw.analisis_nuevo("MU", "Micron", "", "USD", 1000000)
        a["trimestres"] = {"periodos": [{"id": "2026T1"}], "cuentas": {"rev": {"2026T1": 1}}}
        s = perfiles.solo_datos(a)
        self.assertEqual(s["trimestres"], a["trimestres"])                    # «solo los datos descargados» los copia
        b = dict(a, trimestres={"periodos": [], "cuentas": {}})
        self.assertEqual(perfiles._huella_analisis(a), perfiles._huella_analisis(b))   # se renuevan solos: no cuentan como cambio

    def test_texto(self):
        t = TQ.tabla(sec_de("ENR"), n=4)
        txt = TQ.texto(t)
        self.assertIn("ENR · SEC XBRL 10-Q/10-K", txt)
        self.assertIn("Sin dato en la fuente: opex, opInc", txt)
        self.assertEqual(t["trimestres"], ["2026T1", "2026T2", "2026T3", "2026T4"])


if __name__ == "__main__":
    unittest.main()
