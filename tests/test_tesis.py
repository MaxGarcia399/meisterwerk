# -*- coding: utf-8 -*-
"""Pruebas de la sección Tesis (app/tesis.py): el modelo de los 14 pasos, el contacto para la SEC, la red, los documentos,
el expediente, los hallazgos de la IA, las noticias, las rutas HTTP y las herramientas MCP.

Correr desde esta carpeta:  python -I test_tesis.py     (no usa internet: la red es de mentira, datos_tesis/red_falsa.py)
- MW_APP_DIR=<carpeta> usa otro mw.py/tesis.py (p. ej. una copia ya enganchada con parche_mw_tesis.py).
- Las pruebas que necesitan el enganche en mw.py se saltan solas si mw.py todavía no lo tiene.
- MW_TESIS_VIVO=1 y MW_TESIS_CONTACTO=<tu contacto> corren además una prueba corta contra la SEC de verdad.
"""
import base64
import datetime
import gzip
import hashlib
import io
import json
import os
import shutil
import sys
import tempfile
import threading
import types
import unittest
import urllib.error
import urllib.parse
import urllib.request

AQUI = os.path.dirname(os.path.abspath(__file__))
APP = os.path.abspath(os.environ.get("MW_APP_DIR") or os.path.join(AQUI, "..", "app"))
os.environ["MW_APP_DIR"] = APP
sys.path.insert(0, APP)
sys.path.insert(0, os.path.join(AQUI, "datos_tesis"))
import mw  # noqa: E402
import tesis as T  # noqa: E402
from red_falsa import HOY, ID_EJEM, RedFalsa, preparar_biblioteca  # noqa: E402

with io.open(mw.__file__, encoding="utf-8") as _f:
    ENGANCHADO = "# --- tesis v1" in _f.read()
SIN_ENGANCHE = "mw.py aún sin el enganche de tesis"
CONTACTO = "contacto@ejemplo.invalid"   # contacto de relleno, solo para la red de mentira
ID_DNUT = "ejemplo-meisterwerk-10"
K26, K25, Q26 = "sec:0000999999-26-000010", "sec:0000999999-25-000010", "sec:0000999999-26-000007"
E8K = "sec:0000999999-26-000009"
SEC = "https://www.sec.gov/Archives/edgar/data/999999/"
U_LISTA = "https://data.sec.gov/submissions/CIK0000999999.json"
U_K26, U_Q26 = SEC + "000099999926000010/ejem-20260930.htm", SEC + "000099999926000007/ejem-20260630.htm"
U_8K = SEC + "000099999926000009/ejem-8k.htm"
U_HECHOS = "https://data.sec.gov/api/xbrl/companyfacts/CIK0000999999.json"


def cargar(ruta):
    with io.open(ruta, encoding="utf-8") as f:
        return json.load(f)


def descomprimir(ruta):
    with gzip.open(ruta) as f:
        return f.read()


def ficha(i):
    return '<span class="ts-cita" data-cita="%s" contenteditable="false">fuente</span>' % i


def texto(n):
    return "<p>" + " ".join(["palabra"] * n) + "</p>"


def tesis_completa():
    """Una tesis con los 14 pasos listos."""
    t = T.tesis_vacia()
    t["citas"] = [{"id": "c1", "tipo": "parrafo", "fuente": "10-K 2026 · Riesgos ¶22", "texto": "One customer accounted for 17%", "valor": None,
                   "fecha": "2026-11-29", "ref": {"doc": K26, "seccion": "1A", "parrafo": 22}},
                  {"id": "n1", "tipo": "numero", "fuente": "ROIC 2025", "texto": "", "valor": 18.4, "fecha": "2026-11-29",
                   "ref": {"origen": "cuanti", "l": "roic", "y": 2025}},
                  {"id": "t1", "tipo": "tabla", "fuente": "Escenarios", "texto": "", "valor": {"cols": ["a"], "filas": [[1]]},
                   "fecha": "2026-11-29", "ref": {"origen": "valuacion", "tabla": "escenarios"}}]
    p = t["pasos"]
    p["1"]["html"] = texto(60) + ficha("c1")
    for c in T.CLAVES_DIM:
        p["2"]["dims"][c]["html"] = texto(5) + ficha("c1")
    for k, n, c in (("3", 20, "n1"), ("4", 20, "n1"), ("8", 20, "t1"), ("10", 10, "t1")):
        p[k]["html"] = texto(n) + ficha(c)
    p["5"]["exp"]["2"] = {"estado": "aplica", "html": texto(3)}
    p["5"]["exp"]["5"] = {"estado": "descartada", "html": texto(5)}
    p["5"]["exp"]["6"] = {"estado": "descartada", "html": texto(6)}
    p["6"] = {"frase": "<p>Estamos comprando Ejemplo porque domina su nicho.</p>",
              "razones": [{"id": "r%d" % i, "html": texto(4) + ficha("c1")} for i in (1, 2, 3)],
              "horizonte": "5 años", "rendimiento": "15 % anual"}
    for k, n in (("7", 5), ("11", 20), ("12", 10), ("13", 20), ("14", 5)):
        p[k]["html"] = texto(n)
    t["invalidadores"] = [{"id": "i1", "texto": "El ROIC cae", "metrica": "ROIC", "operador": "<", "umbral": 12, "unidad": "%",
                           "plazo": "2 años seguidos"}]
    t["checklist"] = {"14": {"ok": True, "fecha": "2026-11-29"}}
    return t


class Base(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="mwt-tesis-")
        self.addCleanup(shutil.rmtree, self.d, True)
        env = os.environ.pop("MEISTERWERK_SEC_UA", None)
        if env is not None:
            self.addCleanup(os.environ.__setitem__, "MEISTERWERK_SEC_UA", env)
        self.red = preparar_biblioteca(self.d)["red"]
        self.addCleanup(setattr, T, "RED", None)
        self.addCleanup(setattr, T, "RELOJ", None)
        self.bib = mw.Biblioteca(self.d)
        self.a = self.bib.leer(ID_EJEM)[1]

    def con_contacto(self):
        T.guardar_contacto(self.bib, CONTACTO)

    def con_documentos(self):
        self.con_contacto()
        T.traer(self.bib, self.a, recientes=True)
        T.traer(self.bib, self.a, doc=K25)
        self.red.pedidos[:] = []

    def paso(self, t, n):
        return T.completitud(t)["pasos"][n - 1]


# ---------------------------------------------------------------------------
# A. Modelo
# ---------------------------------------------------------------------------

class PruebaModelo(Base):
    def test_vacia_y_normalizar(self):
        v = T.tesis_vacia()
        self.assertEqual(sorted(v["pasos"], key=int), [str(i) for i in range(1, 15)])
        self.assertEqual(list(v["pasos"]["2"]["dims"]), ["moat", "precios", "management", "capital", "incentivos", "riesgos", "runway"])
        self.assertEqual(sorted(v["pasos"]["5"]["exp"]), ["1", "2", "3", "4", "5", "6"])
        self.assertEqual((len(T.PASOS), len(T.CHECKLIST), len(T.DIMENSIONES), len(T.EXPLICACIONES)), (14, 14, 7, 6))
        for basura in (None, 5, "x", [], {"pasos": 5, "citas": "x", "versiones": [1, {"version": "a"}], "invalidadores": [None, 3],
                                          "checklist": [], "noticias": 7, "paso": 99, "version": -2, "estado": "raro"}):
            self.assertEqual(T.normalizar(basura), v)
        n = T.normalizar({"version": 3, "estado": "final", "pasos": {"1": {"html": "<p onclick='x'>Hola</p><script>malo()</script>"},
                                                                     "6": {"razones": [{"html": "a"}, "x", {"id": "r1", "html": "b"}]}},
                          "citas": [{"id": "c1", "tipo": "inventado"}, {"id": "c1"}, {"sin": "id"}, {"id": "con espacio"}],
                          "invalidadores": [{"texto": "x", "umbral": "12.5", "operador": "=="}],
                          "noticias": {"abc": {"etiqueta": "ciclo", "titulo": "T"}, "zzz": {"etiqueta": "otra"}}})
        self.assertEqual((n["version"], n["estado"]), (3, "final"))
        self.assertEqual(n["pasos"]["1"]["html"], "<p>Hola</p>")
        self.assertEqual([r["id"] for r in n["pasos"]["6"]["razones"]], ["r1", "r3"])
        self.assertEqual([(c["id"], c["tipo"]) for c in n["citas"]], [("c1", "nota")])
        self.assertEqual((n["invalidadores"][0]["umbral"], n["invalidadores"][0]["operador"], n["invalidadores"][0]["id"]), (12.5, "", "i1"))
        self.assertEqual((n["noticias"]["abc"]["etiqueta"], n["noticias"]["zzz"]["etiqueta"]), ("ciclo", ""))
        self.assertEqual(T.normalizar(n), n)  # normalizar dos veces da lo mismo

    def test_limpiar_html(self):
        sucio = ('<div class="x"><p style="color:red" onclick="malo()">Uno <b>dos</b> <a href="https://x.example">tres</a>'
                 '<img src="https://x.example/a.png" onerror="malo()"></p><script>alert(1)</script><style>p{}</style>'
                 '<span class="ts-cita otra" data-cita="c1" contenteditable="false" onclick="malo()" style="x">10-K <b>¶</b>14</span>'
                 '<span class="ts-cita" data-cita="mal id">no</span><span>suelto</span><h3>T</h3><h1>grande</h1><ul><li>a<li>b</ul><br/></div>')
        limpio = T.limpiar_html(sucio)
        self.assertEqual(limpio, '<p>Uno <b>dos</b> tres</p><span class="ts-cita" data-cita="c1" contenteditable="false">10-K ¶14</span>'
                                 'nosuelto<h3>T</h3>grande<ul><li>a<li>b</li></li></ul><br>')
        for malo in ("script", "alert", "onclick", "style", "href", "img", "div"):
            self.assertNotIn(malo, limpio)
        self.assertEqual(T.limpiar_html(limpio), limpio)
        self.assertEqual(T.limpiar_html(None), "")
        self.assertEqual(T.limpiar_html("a < b & c"), "a &lt; b &amp; c")

    def test_palabras_y_citas(self):
        h = "<p>Una  frase de <b>seis</b> palabras&nbsp;exactas.</p>" + ficha("c1") + "<p>— 3 más aquí</p>" + ficha("c2") + ficha("c1")
        self.assertEqual(T.palabras(h), 9)  # el texto de las fichas y la raya suelta no cuentan
        self.assertEqual(T.citas_en(h), ["c1", "c2"])
        self.assertEqual((T.palabras(""), T.palabras(None), T.citas_en(None)), (0, 0, []))

    def test_paso_1(self):
        t = tesis_completa()
        self.assertTrue(self.paso(t, 1)["listo"])
        t["pasos"]["1"]["html"] = texto(59) + ficha("c1")
        self.assertFalse(self.paso(t, 1)["listo"])
        self.assertIn("60 palabras o más (llevas 59)", self.paso(t, 1)["faltan"])
        t["pasos"]["1"]["html"] = texto(60)
        self.assertEqual(self.paso(t, 1)["faltan"], ["Al menos una cita"])
        t["pasos"]["1"]["html"] = texto(60) + ficha("no-existe")  # una ficha huérfana no cuenta como cita
        self.assertFalse(self.paso(t, 1)["listo"])
        t["pasos"]["1"]["html"] = texto(601) + ficha("c1")
        self.assertEqual(self.paso(t, 1)["faltan"], ["Cabe en una página (600 palabras o menos)"])
        for palabra in ("su Precio es bajo", "cotiza barato", "cuesta $ 40", "un MÚLTIPLO de 9", "está barata"):
            t["pasos"]["1"]["html"] = texto(60) + "<p>%s</p>" % palabra + ficha("c1")
            self.assertEqual(self.paso(t, 1)["faltan"], ["No habla del precio"], palabra)

    def test_paso_2_y_casilla_2(self):
        t = tesis_completa()
        self.assertTrue(self.paso(t, 2)["listo"])
        t["pasos"]["2"]["dims"]["runway"]["html"] = texto(5)  # sin cita
        e = T.completitud(t)
        self.assertFalse(e["pasos"][1]["listo"])
        self.assertEqual(len(e["pasos"][1]["faltan"]), 1)
        self.assertTrue(e["checklist"][1]["ok"])  # la casilla 2 solo pide moat y precios
        t["pasos"]["2"]["dims"]["precios"]["html"] = texto(4) + ficha("c1")
        self.assertFalse(T.completitud(t)["checklist"][1]["ok"])

    def test_pasos_con_numero_o_tabla(self):
        for k, n in (("3", 3), ("4", 4), ("8", 8), ("10", 10)):
            t = tesis_completa()
            minimo = T.PASO[n]["reglas"]["min"]
            t["pasos"][k]["html"] = texto(minimo) + ficha("c1")  # cita de párrafo: no basta
            self.assertEqual(self.paso(t, n)["faltan"], ["Al menos una cita de un número o de una tabla"])
            t["pasos"][k]["html"] = texto(minimo - 1) + ficha("n1")
            self.assertFalse(self.paso(t, n)["listo"])
            t["pasos"][k]["html"] = texto(minimo) + ficha("t1")
            self.assertTrue(self.paso(t, n)["listo"])
        t = tesis_completa()
        for k, n, minimo in (("7", 7, 5), ("11", 11, 20), ("12", 12, 10), ("13", 13, 20), ("14", 14, 5)):
            t["pasos"][k]["html"] = texto(minimo - 1)
            self.assertFalse(self.paso(t, n)["listo"])
            t["pasos"][k]["html"] = texto(minimo)
            self.assertTrue(self.paso(t, n)["listo"])

    def test_paso_5(self):
        t = tesis_completa()
        self.assertTrue(self.paso(t, 5)["listo"])
        t["pasos"]["5"]["exp"]["6"] = {"estado": "descartada", "html": texto(4)}  # descartada pero sin explicarlo
        self.assertFalse(self.paso(t, 5)["listo"])
        t["pasos"]["5"]["exp"]["6"] = {"estado": "", "html": texto(9)}  # explicada pero sin descartarla
        self.assertFalse(self.paso(t, 5)["listo"])
        t["pasos"]["5"]["exp"]["6"] = {"estado": "descartada", "html": texto(5)}
        t["pasos"]["5"]["exp"]["2"]["estado"] = ""
        self.assertEqual(self.paso(t, 5)["faltan"], ["Al menos una de las explicaciones 1 a 4 aplica"])
        t["pasos"]["5"]["exp"]["5"]["estado"] = "aplica"  # la 5 no cuenta como «aplica» y además deja de estar descartada
        self.assertEqual(len(self.paso(t, 5)["faltan"]), 2)

    def test_paso_6(self):
        t = tesis_completa()
        self.assertTrue(self.paso(t, 6)["listo"])
        t["pasos"]["6"]["razones"][1]["html"] = texto(4)  # una razón sin cita
        self.assertEqual(self.paso(t, 6)["faltan"], ["Cada razón tiene texto y al menos una cita"])
        t = tesis_completa()
        t["pasos"]["6"]["razones"] = t["pasos"]["6"]["razones"][:2]
        self.assertEqual(self.paso(t, 6)["faltan"], ["De 3 a 5 razones (llevas 2)"])
        t["pasos"]["6"]["razones"] = [{"id": "r%d" % i, "html": texto(2) + ficha("n1")} for i in range(6)]
        self.assertEqual(self.paso(t, 6)["faltan"], ["De 3 a 5 razones (llevas 6)"])
        t = tesis_completa()
        t["pasos"]["6"].update(frase="", horizonte="", rendimiento=" ")
        self.assertEqual(len(self.paso(t, 6)["faltan"]), 3)

    def test_paso_9_invalidadores(self):
        t = tesis_completa()
        self.assertTrue(self.paso(t, 9)["listo"])
        self.assertEqual(T.validar_invalidador(t["invalidadores"][0]), [])
        sin_numero = dict(t["invalidadores"][0], id="i2", umbral=None)
        sin_plazo = dict(t["invalidadores"][0], id="i3", plazo="  ")
        self.assertIn("Falta el número", T.validar_invalidador(sin_numero)[0])
        self.assertIn("Falta el plazo", T.validar_invalidador(sin_plazo)[0])
        self.assertEqual(len(T.validar_invalidador({})), 5)
        self.assertEqual(len(T.validar_invalidador({"texto": "x", "metrica": "m", "operador": "=", "umbral": True, "plazo": "p"})), 2)
        for malo in (sin_numero, sin_plazo):
            t2 = tesis_completa()
            t2["invalidadores"].append(malo)
            e = T.completitud(t2)
            self.assertFalse(e["pasos"][8]["listo"])  # uno incompleto tumba el paso…
            self.assertFalse(e["checklist"][7]["ok"])  # …la casilla 8…
            self.assertFalse(e["checklist"][13]["ok"])  # …y la 14
        t["invalidadores"] = []
        self.assertFalse(self.paso(t, 9)["listo"])

    def test_checklist_y_anillo(self):
        e = T.completitud(tesis_completa(), {"id": "x1", "ticker": "EJEM"})
        self.assertEqual((e["listos"], e["casillas"], e["puede_final"], e["faltan_final"]), (14, 14, True, []))
        self.assertEqual((e["id"], e["ticker"], e["version"], e["estado"]), ("x1", "EJEM", 1, "borrador"))
        self.assertEqual([c["de"] for c in e["checklist"]], [[1], [2], [3], [4], [5], [6, 7], [8], [9], [10], [11], [12], [13], [14], [9]])
        self.assertEqual(e["checklist"][0]["texto"], "Entiendo el negocio y puedo explicarlo en una página")
        self.assertEqual(e["checklist"][13]["evidencia"], "Invalidadores revisados y aceptados")
        t = tesis_completa()
        t["checklist"] = {}
        e = T.completitud(t)
        self.assertEqual((e["listos"], e["casillas"]), (14, 13))  # la 14 se marca a mano
        self.assertEqual(e["faltan_final"], [{"n": 14, "texto": "Tengo claro qué me haría cambiar de opinión"}])
        t = tesis_completa()
        t["pasos"]["7"]["html"] = ""
        e = T.completitud(t)
        self.assertEqual([c["n"] for c in e["checklist"] if not c["ok"]], [6])  # la casilla 6 pide los pasos 6 y 7
        self.assertEqual(e["listos"], 13)
        vacia = T.completitud(T.tesis_vacia())
        self.assertEqual((vacia["listos"], vacia["casillas"], vacia["puede_final"]), (0, 0, False))
        self.assertEqual(len(vacia["faltan_final"]), 14)

    def test_citas_huerfanas_y_sin_usar(self):
        t = tesis_completa()
        t["citas"].append({"id": "sobra", "tipo": "nota"})
        t["pasos"]["13"]["html"] += ficha("perdida") + ficha("c1")
        t["pasos"]["6"]["frase"] += ficha("otra-perdida")
        c = T.completitud(t)["citas"]
        self.assertEqual(c, {"total": 4, "huerfanas": ["otra-perdida", "perdida"], "sin_usar": ["sobra"]})

    def test_marcar_final_y_nueva_version(self):
        t = tesis_completa()
        t["pasos"]["12"]["html"] = ""
        t["pasos"]["14"]["html"] = ""
        with self.assertRaises(T.ErrorTesis) as e:
            T.marcar_final(t)
        self.assertEqual(e.exception.extra["faltan"], [11, 13])
        self.assertIn("11. El tamaño de la posición resiste el escenario bear", e.exception.mensaje)
        t["desviaciones"] = [{"casilla": 11, "razon": "Posición de prueba muy chica.", "fecha": "2026-11-29"}, {"casilla": 13, "razon": ""}]
        with self.assertRaises(T.ErrorTesis) as e:  # una desviación sin razón escrita no vale
            T.marcar_final(t)
        self.assertEqual(e.exception.extra["faltan"], [13])
        t["desviaciones"][1]["razon"] = "Se agenda al comprar."
        f = T.marcar_final(t, resumen={"precio": 50, "iv": 80, "sm": 64}, ahora="2026-11-29T13:00")
        self.assertEqual((f["estado"], len(f["versiones"])), ("final", 1))
        foto = f["versiones"][0]
        self.assertEqual((foto["version"], foto["estado"], foto["congelada"], foto["fecha"]), (1, "final", True, "2026-11-29T13:00"))
        self.assertEqual(foto["datos"]["resumen"], {"precio": 50, "iv": 80, "sm": 64})
        self.assertEqual(foto["datos"]["pasos"], f["pasos"])
        self.assertEqual(sorted(foto["datos"]), ["checklist", "citas", "desviaciones", "invalidadores", "pasos", "resumen"])
        self.assertEqual(t["estado"], "borrador")  # no cambia lo que se le pasó
        with self.assertRaises(T.ErrorTesis):
            T.marcar_final(f)
        with self.assertRaises(T.ErrorTesis):
            T.nueva_version(t)  # sigue en borrador
        n = T.nueva_version(f)
        self.assertEqual((n["version"], n["estado"], n["pasos"], len(n["versiones"])), (2, "borrador", f["pasos"], 1))
        n["pasos"]["1"]["html"] = "<p>otro texto</p>"
        self.assertEqual(n["versiones"][0], foto)  # la foto congelada no se mueve
        self.assertEqual(T.marcar_final(tesis_completa())["versiones"][0]["motivo"], "")

    def test_fotos_de_borrador_tope(self):
        t = T.marcar_final(tesis_completa(), ahora="2026-01-01T00:00")
        t = T.nueva_version(t)
        for i in range(25):
            t = T.guardar_foto(t, "foto %d" % i, ahora="2026-02-01T00:%02d" % i)
        libres = [v for v in t["versiones"] if not v["congelada"]]
        self.assertEqual(len(libres), T.MAX_FOTOS)
        self.assertEqual((libres[0]["motivo"], libres[-1]["motivo"]), ("foto 5", "foto 24"))
        self.assertEqual([v["fecha"] for v in t["versiones"] if v["congelada"]], ["2026-01-01T00:00"])
        self.assertEqual(libres[0]["estado"], "borrador")

    def test_fusionar(self):
        base = tesis_completa()
        base["versiones"] = [{"version": 1, "fecha": "2026-10-01T10:00", "estado": "borrador", "congelada": False, "motivo": "a", "datos": {}}]
        local, disco = json.loads(json.dumps(base)), json.loads(json.dumps(base))
        local["pasos"]["1"]["html"] = texto(70) + ficha("c1")
        local["pasos"]["7"]["html"] = "<p>lo mío en el paso siete vale</p>"
        local["citas"].append({"id": "L1", "tipo": "nota"})
        local["citas"] = [c for c in local["citas"] if c["id"] != "t1"]       # aquí se borró t1
        local["invalidadores"][0]["umbral"] = 10
        local["checklist"]["3"] = {"ok": True, "fecha": "x"}
        local["paso"] = 7
        disco["pasos"]["3"]["html"] = texto(30) + ficha("n1")
        disco["pasos"]["7"]["html"] = "<p>lo del disco en el siete</p>"   # choque de verdad: gana lo de aquí
        disco["citas"].append({"id": "D1", "tipo": "hallazgo"})
        disco["invalidadores"].append({"id": "i9", "texto": "Deuda", "metrica": "DN/EBITDA", "operador": ">", "umbral": 3, "plazo": "1 año"})
        disco["noticias"]["abc"] = {"etiqueta": "ciclo", "titulo": "T"}
        disco["estado"] = "final"
        congelada = {"version": 1, "fecha": "2026-11-01T09:00", "estado": "final", "congelada": True, "motivo": "", "datos": {"x": 1}}
        disco["versiones"] = [congelada]                                       # el disco quitó la foto «a» y congeló una
        f = T.fusionar(base, local, disco)
        self.assertEqual(f["pasos"]["1"], T.normalizar(local)["pasos"]["1"])
        self.assertEqual(f["pasos"]["3"], T.normalizar(disco)["pasos"]["3"])
        self.assertEqual(f["pasos"]["7"]["html"], "<p>lo mío en el paso siete vale</p>")
        self.assertEqual([c["id"] for c in f["citas"]], ["c1", "n1", "L1", "D1"])
        self.assertEqual([(i["id"], i["umbral"]) for i in f["invalidadores"]], [("i1", 10), ("i9", 3)])
        self.assertEqual((f["estado"], f["paso"]), ("final", 7))
        self.assertIn("3", f["checklist"])
        self.assertIn("abc", f["noticias"])
        self.assertEqual(f["versiones"], [congelada])
        # una congelada nunca se pierde, aunque solo esté en la base o aquí la hayan quitado o cambiado
        local2 = json.loads(json.dumps(disco))
        local2["versiones"] = [dict(congelada, datos={"x": "cambiada"})]
        self.assertEqual(T.fusionar(disco, local2, disco)["versiones"], [congelada])
        local2["versiones"] = []
        self.assertEqual(T.fusionar(disco, local2, disco)["versiones"], [congelada])
        self.assertEqual(T.fusionar(base, base, base), T.normalizar(base))

    def test_guardar_por_la_biblioteca(self):
        e, _ = self.bib.leer(ID_EJEM)
        sello = str(e["mtime"])
        r = T.guardar_tesis(self.bib, ID_EJEM, tesis_completa(), sello=sello)
        self.assertEqual(r["id"], ID_EJEM)
        _, a = self.bib.leer(ID_EJEM)
        self.assertEqual(a["tesis"]["pasos"]["6"]["horizonte"], "5 años")
        self.assertEqual(a["tesis"]["actualizado"], "2026-11-29T12:00")
        self.assertEqual(a["estados"], self.a["estados"])  # lo demás del análisis no se toca
        with self.assertRaises(mw.Conflicto):
            T.guardar_tesis(self.bib, "EJEM", tesis_completa(), sello=sello)  # el sello ya es viejo
        final = T.marcar_final(a["tesis"], ahora="2026-11-29T12:30")
        T.guardar_tesis(self.bib, "EJEM", final)
        cambiada = json.loads(json.dumps(final))
        cambiada["versiones"][0]["datos"] = {"trampa": True}
        T.guardar_tesis(self.bib, "EJEM", cambiada)
        sin = json.loads(json.dumps(final))
        sin["versiones"] = []
        for _ in range(11):
            T.guardar_tesis(self.bib, "EJEM", sin)
        _, a = self.bib.leer(ID_EJEM)
        self.assertEqual(a["tesis"]["versiones"], final["versiones"])  # la congelada sigue igual
        vs = self.bib.versiones(ID_EJEM)
        self.assertEqual(len(vs), mw.MAX_VERSIONES)
        with self.assertRaises(mw.NoEncontrado):
            T.guardar_tesis(self.bib, "NOEXISTE", tesis_completa())

    def test_la_biblioteca_no_mira_documentos(self):
        self.con_documentos()
        d = os.path.join(self.d, ".documentos", "EJEM")
        self.assertTrue(os.path.isdir(d))
        shutil.copyfile(os.path.join(self.d, "EJEM.mwk.json"), os.path.join(d, "COPIA.mwk.json"))
        shutil.copyfile(os.path.join(self.d, "EJEM.mwk.json"), os.path.join(self.d, ".documentos", "OTRA.mwk.json"))
        lista = mw.Biblioteca(self.d).listar()
        self.assertEqual(sorted(x["id"] for x in lista["analisis"]), sorted([ID_EJEM, ID_DNUT]))
        self.assertNotIn(".documentos", lista["carpetas"])
        self.assertEqual(lista["errores"], [])


# ---------------------------------------------------------------------------
# B y C. Contacto y red
# ---------------------------------------------------------------------------

class Respuesta(object):
    def __init__(self, datos, cabeceras=None):
        self.b, self.headers = io.BytesIO(datos), cabeceras or {}

    def read(self, n=-1):
        return self.b.read(n)

    def close(self):
        pass


class PruebaContactoYRed(Base):
    def test_contacto_validacion(self):
        ruta = os.path.join(self.d, ".config.json")
        with open(ruta, "w", encoding="utf-8") as f:
            json.dump({"otra_clave": {"a": 1}, "feeds_ir": {}}, f)
        self.assertEqual(T.contacto(self.bib), "")
        self.assertEqual(T.guardar_contacto(self.bib, "  " + CONTACTO + " "), CONTACTO)
        self.assertEqual(cargar(ruta), {"otra_clave": {"a": 1}, "feeds_ir": {}, "sec_contacto": CONTACTO})
        self.assertEqual(T.guardar_contacto(self.bib, "https://ejemplo.invalid/contacto"), "https://ejemplo.invalid/contacto")
        for malo in ("solo texto", "a b@ejemplo.invalid", "x@ejemplo.invalid\r\nX-Otra: 1", "x@ejemplo.invalid\nHost: y", "x@y",
                     "ftp://ejemplo.invalid", "x@ejemplo.invalid\x00", "ñ@ejemplo.invalid", "a" * 115 + "@ej.co", 5, ["x@ejemplo.invalid"]):
            with self.assertRaises(T.ErrorTesis, msg=repr(malo)):
                T.guardar_contacto(self.bib, malo)
        self.assertEqual(T.contacto(self.bib), "https://ejemplo.invalid/contacto")  # los rechazos no cambiaron nada
        self.assertEqual(T.guardar_contacto(self.bib, ""), "")
        self.assertEqual(cargar(ruta), {"otra_clave": {"a": 1}, "feeds_ir": {}})
        with open(ruta, "w", encoding="utf-8") as f:
            f.write("{esto no es json")
        self.assertEqual((T.leer_config(self.bib), T.contacto(self.bib)), ({}, ""))  # dañado = como si no existiera
        with open(ruta, "w", encoding="utf-8") as f:
            json.dump({"sec_contacto": "x@ejemplo.invalid\r\nX: 1"}, f)  # alguien lo editó a mano con un salto de línea
        self.assertEqual((T.contacto(self.bib), T.agente_sec(self.bib)), ("", None))

    def test_agente(self):
        self.assertIsNone(T.agente_sec(self.bib))
        self.con_contacto()
        self.assertEqual(T.agente_sec(self.bib), "Meisterwerk personal research tool " + CONTACTO)
        os.environ["MEISTERWERK_SEC_UA"] = "Otro agente completo"
        self.addCleanup(os.environ.pop, "MEISTERWERK_SEC_UA", None)
        self.assertEqual(T.agente_sec(self.bib), "Otro agente completo")
        os.environ["MEISTERWERK_SEC_UA"] = "malo\r\nX: 1"
        self.assertEqual(T.agente_sec(self.bib), "Meisterwerk personal research tool " + CONTACTO)

    def test_sitios_permitidos(self):
        for mala in ("http://www.sec.gov/x", "https://ejemplo.invalid/x", "https://www.sec.gov.ejemplo.invalid/x", "file:///c:/x",
                     "https://usuario@www.sec.gov/x", "https://www.sec.gov:8443/x", "//www.sec.gov/x", "https://[mal", ""):
            with self.assertRaises(T.ErrorTesis, msg=mala):
                T.validar_url(mala)
            with self.assertRaises(T.ErrorTesis, msg=mala):
                T.Red(abrir=lambda *a, **k: self.fail("no debió salir a la red")).get(mala)
        self.assertEqual(T.validar_url("https://DATA.sec.gov/x"), "data.sec.gov")
        self.assertEqual(T.validar_url("https://ir.ejemplo.invalid/rss", extra=("ir.ejemplo.invalid",)), "ir.ejemplo.invalid")

    def test_red_cortesia(self):
        pedidos, siestas, plan = [], [], []

        def abrir(req, timeout=None):
            pedidos.append(req)
            x = plan.pop(0)
            if isinstance(x, int):
                raise urllib.error.HTTPError(req.full_url, x, "x", {}, io.BytesIO(b""))
            return x

        red = T.Red(abrir=abrir, dormir=siestas.append)
        plan[:] = [429, 503, Respuesta(gzip.compress(b"hola " * 100), {"Content-Encoding": "gzip"})]
        self.assertEqual(red.get("https://data.sec.gov/x", ua="Agente X"), b"hola " * 100)
        self.assertEqual(len(pedidos), 3)
        self.assertEqual([s for s in siestas if s >= 1], [1.5, 3.0])  # espera creciente entre intentos
        self.assertTrue(any(0 < s <= 0.25 for s in siestas))        # y nunca más de 4 solicitudes por segundo
        self.assertEqual(pedidos[0].get_header("User-agent"), "Agente X")
        self.assertEqual(pedidos[0].get_header("Accept-encoding"), "gzip")
        plan[:] = [429, 429, 429]
        with self.assertRaises(T.ErrorTesis) as e:
            red.get("https://data.sec.gov/x")
        self.assertIn("3 intentos", e.exception.mensaje)
        self.assertEqual((e.exception.status, plan), (502, []))
        for codigo, status in ((404, 404), (403, 502), (500, 502)):
            plan[:] = [codigo]
            with self.assertRaises(T.ErrorTesis) as e:
                red.get("https://www.sec.gov/x")
            self.assertEqual(e.exception.status, status)
        # tope de tamaño: por lo que anuncia, por lo que llega y por lo que resulta al descomprimir
        for resp in (Respuesta(b"x", {"Content-Length": "5000"}), Respuesta(b"x" * 5000), Respuesta(gzip.compress(b"0" * 500000))):
            plan[:] = [resp]
            with self.assertRaises(T.ErrorTesis) as e:
                red.get("https://data.sec.gov/x", max_bytes=1000)
            self.assertEqual(e.exception.status, 413)
        plan[:] = [Respuesta(b"x" * 1000)]
        self.assertEqual(len(red.get("https://data.sec.gov/x", max_bytes=1000)), 1000)

        def sin_red(req, timeout=None):
            raise urllib.error.URLError("sin internet")

        with self.assertRaises(T.ErrorTesis) as e:
            T.Red(abrir=sin_red, dormir=siestas.append).get("https://data.sec.gov/x")
        self.assertEqual(e.exception.status, 502)

    def test_sin_contacto_lista_si_documentos_no(self):
        r = T.documentos(self.bib, self.a)
        self.assertEqual((r["fuente"], r["cik"], r["contacto"]), ("sec", 999999, False))
        self.assertEqual(self.red.urls(), [U_LISTA])
        self.assertEqual(self.red.pedidos[0]["ua"], "Meisterwerk personal research tool")
        for kw in ({"doc": K26}, {"recientes": True}):
            with self.assertRaises(T.FaltaContacto) as e:
                T.traer(self.bib, self.a, **kw)
            self.assertEqual((e.exception.status, e.exception.extra), (428, {"falta_contacto": True}))
        self.assertEqual(self.red.urls(), [U_LISTA])  # nada salió hacia www.sec.gov
        self.con_contacto()
        self.assertEqual(T.traer(self.bib, self.a, doc=E8K)["bajados"], [E8K])
        self.assertEqual(self.red.pedidos[-1], {"url": U_8K, "ua": "Meisterwerk personal research tool " + CONTACTO})


# ---------------------------------------------------------------------------
# D. Documentos
# ---------------------------------------------------------------------------

class PruebaDocumentos(Base):
    def test_lista_titulos_y_grupos(self):
        r = T.documentos(self.bib, self.a)
        vistos = [(d["id"], d["tipo"], d["grupo"], d["titulo"], d["periodo"], d["fecha"], d["en_cache"]) for d in r["documentos"]]
        self.assertEqual(vistos, [
            ("sec:0000999999-26-000011", "DEF 14A", "proxy", "Proxy 2026", "2027-01-15", "2026-11-20", False),
            (K26, "10-K", "anual", "10-K 2026", "2026-09-30", "2026-11-05", False),
            (E8K, "8-K", "evento", "8-K 28 oct 2026 · resultados", "2026-10-28", "2026-10-28", False),
            (Q26, "10-Q", "trimestral", "10-Q 3T 2026", "2026-06-30", "2026-08-04", False),
            ("sec:0000999999-26-000005", "8-K", "evento", "8-K 8 may 2026 · cambio de directivos", "2026-05-08", "2026-05-11", False),
            (K25, "10-K", "anual", "10-K 2025", "2025-09-30", "2025-11-06", False)])
        self.assertEqual(r["documentos"][1]["url"], U_K26)
        self.assertEqual((r["ticker"], r["nombre"], r["actualizado"], r["aviso"]), ("EJEM", "Ejemplo Corp", "2026-11-29T12:00", None))
        ind = cargar(os.path.join(self.d, ".documentos", "EJEM", "indice.json"))
        self.assertEqual([(o["tipo"], o["grupo"]) for o in ind["otros"]],
                         [("4", "interno"), ("4", "interno"), ("SCHEDULE 13G", "tenedor"), ("4", "interno"), ("SC 13G/A", "tenedor")])
        self.assertEqual(ind["otros"][0]["url"], SEC + "000199999226000002/form4_venta.xml")  # sin la carpeta «xsl…»
        # se queda con la lista guardada 12 horas; después (o con refrescar) vuelve a preguntar
        T.documentos(self.bib, self.a)
        self.assertEqual(self.red.urls(), [U_LISTA])
        T.documentos(self.bib, self.a, refrescar=True)
        self.assertEqual(self.red.urls(), [U_LISTA] * 2)
        T.RELOJ = lambda: HOY + datetime.timedelta(hours=13)
        T.documentos(self.bib, self.a)
        self.assertEqual(self.red.urls(), [U_LISTA] * 3)
        self.red.caida = True
        r = T.documentos(self.bib, self.a, refrescar=True)  # sin internet: la última guardada y un aviso
        self.assertEqual(len(r["documentos"]), 6)
        self.assertIn("Se muestra la última guardada", r["aviso"])

    def test_titulos(self):
        self.assertEqual(T.titulo_doc("10-Q", "2026-11-27", "2026-12-20", "", "0903"), "10-Q 1T 2027")
        self.assertEqual(T.titulo_doc("10-Q", "2026-02-26", "2026-03-20", "", "0903"), "10-Q 2T 2026")
        self.assertEqual(T.titulo_doc("10-Q", "2026-03-31", "2026-05-01", "", ""), "10-Q 1T 2026")
        self.assertEqual(T.titulo_doc("10-K/A", "2025-12-31", "2026-03-01"), "10-K 2025 (enmienda)")
        self.assertEqual(T.titulo_doc("20-F", "2025-12-31", "2026-04-10"), "20-F 2025")
        self.assertEqual(T.titulo_doc("8-K", "2026-09-25", "2026-09-25", "2.02,9.01"), "8-K 25 sep 2026 · resultados")
        self.assertEqual(T.titulo_doc("8-K", "", "2026-01-05", "4.02,5.02"), "8-K 5 ene 2026 · estados financieros no confiables, cambio de directivos")
        self.assertEqual(T.titulo_doc("6-K", "2026-11-14", "2026-11-14"), "6-K 14 nov 2026")

    def test_baja_solo_lo_que_se_pide(self):
        self.con_contacto()
        r = T.traer(self.bib, self.a, doc=E8K)
        self.assertEqual((r["bajados"], r["errores"]), ([E8K], []))
        self.assertEqual(self.red.urls(), [U_LISTA, U_8K])  # la lista (no estaba) y ese documento; nada más
        self.assertEqual([d["id"] for d in r["documentos"] if d["en_cache"]], [E8K])
        r = T.traer(self.bib, self.a, recientes=True)
        self.assertEqual(r["bajados"], [K26, Q26])
        self.assertEqual(self.red.urls(), [U_LISTA, U_8K, U_K26, U_Q26])  # el último anual y el último trimestral
        r = T.traer(self.bib, self.a, recientes=True)
        self.assertEqual((r["bajados"], r["ya_estaban"]), ([], [K26, Q26]))
        self.assertEqual(len(self.red.pedidos), 4)  # ya estaban: no se vuelve a pedir nada
        r = T.traer(self.bib, self.a, doc="sec:0000999999-26-000011")  # el proxy no está en la red de mentira
        self.assertEqual((r["bajados"], r["errores"][0]["doc"]), ([], "sec:0000999999-26-000011"))
        for malo in ("sec:0001999991-26-000001", "sec:1234567890-11-123456"):  # un Form 4 no se abre como reporte; otro no existe
            self.assertIn("no está en la lista", T.traer(self.bib, self.a, doc=malo)["errores"][0]["error"])
        for malo in ("sec:../../x", "manual:../x", "otro:abc", "sec:0000999999-26-00001", 7):
            with self.assertRaises(T.ErrorTesis):
                T.traer(self.bib, self.a, doc=malo)
        with self.assertRaises(T.ErrorTesis):
            T.traer(self.bib, self.a)

    def test_cache_en_disco(self):
        self.con_documentos()
        d = os.path.join(self.d, ".documentos", "EJEM", "sec", K26[4:])
        original = dato("ejem-20260930.htm")
        self.assertEqual(descomprimir(os.path.join(d, "principal.htm.gz")), original)
        meta = cargar(os.path.join(d, "meta.json"))
        self.assertEqual(meta["sha256"], hashlib.sha256(original).hexdigest())
        self.assertEqual((meta["id"], meta["tipo"], meta["titulo"], meta["periodo"], meta["fecha"], meta["url"], meta["tam"], meta["bajado"]),
                         (K26, "10-K", "10-K 2026", "2026-09-30", "2026-11-05", U_K26, len(original), "2026-11-29T12:00"))
        sec = json.loads(descomprimir(os.path.join(d, "secciones.json.gz")).decode("utf-8"))
        self.assertEqual((len(sec["parrafos"]), meta["parrafos"], meta["secciones"]), (40, 40, ["portada", "1", "1A", "5", "7", "8"]))
        self.assertEqual(sorted(os.listdir(d)), ["limpio.htm.gz", "meta.json", "principal.htm.gz", "secciones.json.gz"])
        doc = [x for x in T.documentos(self.bib, self.a)["documentos"] if x["id"] == K26][0]
        self.assertEqual((doc["en_cache"], doc["tam"]), (True, len(original)))
        # un archivo dañado se trata como si no estuviera
        with open(os.path.join(d, "secciones.json.gz"), "wb") as f:
            f.write(b"basura")
        self.assertEqual(T.leer_doc(self.bib, "EJEM", K26)["secciones"], [])
        with open(os.path.join(d, "meta.json"), "wb") as f:
            f.write(b"{")
        with self.assertRaises(T.ErrorTesis) as e:
            T.leer_doc(self.bib, "EJEM", K26)
        self.assertEqual(e.exception.status, 404)
        self.assertEqual(T.traer(self.bib, self.a, doc=K26)["bajados"], [K26])  # y se puede volver a bajar
        self.assertEqual(len(T.leer_doc(self.bib, "EJEM", K26)["secciones"]), 6)

    def test_tope_de_tamano_y_presupuesto(self):
        self.con_contacto()
        viejo_archivo, viejo_presupuesto = T.MAX_ARCHIVO, T.PRESUPUESTO
        self.addCleanup(setattr, T, "MAX_ARCHIVO", viejo_archivo)
        self.addCleanup(setattr, T, "PRESUPUESTO", viejo_presupuesto)
        T.documentos(self.bib, self.a)
        T.MAX_ARCHIVO = 1000
        r = T.traer(self.bib, self.a, doc=K26)
        self.assertEqual(r["bajados"], [])
        self.assertIn("tope de seguridad", r["errores"][0]["error"])
        self.assertFalse(os.path.exists(os.path.join(self.d, ".documentos", "EJEM", "sec")))
        T.MAX_ARCHIVO = viejo_archivo
        self.assertEqual(T.traer(self.bib, self.a, doc=E8K)["bajados"], [E8K])
        T.PRESUPUESTO = 600  # la caché de la empresa ya pasó su límite
        r = T.traer(self.bib, self.a, doc=K26)
        self.assertEqual(r["bajados"], [])
        self.assertIn("Para liberar espacio", r["errores"][0]["error"])
        self.assertEqual(self.red.urls().count(U_K26), 1)  # ni siquiera se intentó (la única vez fue la de arriba)
        with self.assertRaises(T.ErrorTesis):
            T.agregar_manual(self.bib, self.a, {"nombre": "n.txt", "contenido_b64": base64.b64encode(b"x" * 4000).decode()})
        self.assertEqual(T.borrar_doc(self.bib, "EJEM", E8K), {"ok": True})
        self.assertFalse(os.path.exists(os.path.join(self.d, ".documentos", "EJEM", "sec", E8K[4:])))
        with self.assertRaises(T.ErrorTesis):
            T.borrar_doc(self.bib, "EJEM", E8K)
        with self.assertRaises(T.ErrorTesis):
            T.borrar_doc(self.bib, "EJEM", "sec:..")

    def test_secciones_y_parrafos(self):
        self.con_documentos()
        r = T.leer_doc(self.bib, "EJEM", K26)
        self.assertEqual([(s["id"], s["nombre"], s["desde"], s["hasta"], s["parrafos"]) for s in r["secciones"]],
                         [("portada", "Portada", 1, 14, 14), ("1", "Negocio", 15, 19, 5), ("1A", "Riesgos", 20, 27, 8),
                          ("5", "Recompras", 28, 32, 5), ("7", "Gerencia", 33, 35, 3), ("8", "Estados", 36, 40, 5)])
        self.assertEqual(r["secciones"][2]["titulo"], "ITEM 1A. RISK FACTORS")
        self.assertEqual(r["secciones"][2]["caracteres"], 725)
        s = T.leer_seccion(self.bib, "EJEM", K26, "5")
        self.assertEqual((s["total"], s["nombre"]), (5, "Recompras"))
        self.assertEqual([(p["n"], p["i"]) for p in s["parrafos"]], [(28, 1), (29, 2), (30, 3), (31, 4), (32, 5)])
        self.assertEqual(s["parrafos"][3]["texto"], "July 2026 | 400,000 | $ | 49.10")  # una fila de tabla = un párrafo
        s = T.leer_seccion(self.bib, "EJEM", K26, "1a", desde=7, n=1)
        self.assertEqual(s["parrafos"], [{"n": 26, "i": 7, "texto": "Our indebtedness could limit our flexibility, although we repaid "
                                          "150 million dollars of term loans during fiscal 2026."}])
        todo = T.leer_texto(self.bib, "EJEM", K26)["texto"]
        for oculto in ("TEXTO OCULTO", "TEXTO DE SCRIPT", "TEXTO DE MARCO", "TEXTO DE OBJETO", "window.malo", "0000999999", "@import"):
            self.assertNotIn(oculto, todo)
        self.assertIn("[p-9] Item 1A. | Risk Factors | 5", todo)             # el índice queda en la portada…
        self.assertIn("[p-19] Item 1A of this report describes", todo)       # …y una mención no parte la sección
        with self.assertRaises(T.ErrorTesis) as e:
            T.leer_seccion(self.bib, "EJEM", K26, "9B")
        self.assertIn("portada, 1, 1A, 5, 7, 8", e.exception.mensaje)
        # 10-Q: los Items se repiten en la Parte I y la Parte II
        q = T.leer_doc(self.bib, "EJEM", Q26)
        self.assertEqual([(s["id"], s["nombre"], s["desde"]) for s in q["secciones"]],
                         [("portada", "Portada", 1), ("I-1", "Estados", 12), ("I-2", "Gerencia", 15), ("II-1A", "Riesgos", 18), ("II-2", "Recompras", 20)])
        # otros documentos: una sola sección
        T.traer(self.bib, self.a, doc=E8K)
        self.assertEqual([(s["id"], s["nombre"], s["parrafos"]) for s in T.leer_doc(self.bib, "EJEM", E8K)["secciones"]], [("doc", "Documento", 5)])

    def test_parrafos_siempre_iguales(self):
        crudo = dato("ejem-20260930.htm")
        a, b = T.procesar_html(crudo), T.procesar_html(crudo)
        self.assertEqual(a, b)
        frag, ps = a
        self.assertEqual(len(ps), 40)
        for n in range(1, 41):
            self.assertEqual(frag.count('data-p="%d"' % n), 1)
            self.assertEqual(frag.count('id="p-%d"' % n), 1)
        self.assertTrue(all(ps))
        frag, ps = T.procesar_html("<div>cabeza<p>uno</p>cola <b>suelta</b></div><table><tr><td>a<table><tr><td>b</td></tr></table></td><td>c</td>"
                                   "<tr><td>d</td></table><p>x<br>y</p><ul><li>l1<li>l2</ul>")
        self.assertEqual(ps, ["cabeza", "uno", "cola suelta", "a b | c", "d", "x y", "l1", "l2"])
        self.assertEqual(T.procesar_texto(b"Uno\r\nsigue.\r\n\r\n\r\nDos & <tres>\n")[1], ["Uno sigue.", "Dos & <tres>"])
        self.assertEqual(T.partir(["Item 1. Business", "x", "Item 1. Business", "a", "b", "c"], "10-K")[1]["desde"], 3)
        self.assertEqual(T.partir([], "10-K"), [])
        self.assertEqual([s["id"] for s in T.partir(["sin items", "nada"], "10-K")], ["doc"])

    def test_html_limpio(self):
        self.con_documentos()
        h = T.html_doc(self.bib, "EJEM", K26).decode("utf-8")
        cuerpo = h.split("<body>", 1)[1]
        for malo in ("<script", "remoto.example", "onload", "onerror", "javascript:", "<iframe", "<img", "<form", "<object", "<embed",
                     "<base", "http-equiv", "<link", "<style", "url(", "@import", "TEXTO DE SCRIPT", "TEXTO DE MARCO", "TEXTO DE OBJETO",
                     "TEXTO OCULTO", "color:#000000", "background", "http://", "https://", " src=", "ix:"):
            self.assertNotIn(malo, cuerpo, malo)
        self.assertNotIn("http", h.replace("http-equiv", ""))  # ni una dirección remota en toda la página
        self.assertIn("color-scheme:light dark", h)
        self.assertIn('<a href="#i_1a">Item 1A.</a>', cuerpo)          # los enlaces internos sí se conservan
        self.assertIn('<div id="i_1a" data-p="20"><a id="p-20"></a>', cuerpo)
        self.assertIn('<a>External link</a>', cuerpo)
        self.assertIn("font-weight:700", cuerpo)
        self.assertIn("<table", cuerpo)
        self.assertNotIn("data-marca", h.split("</style>")[1])
        m = T.html_doc(self.bib, "EJEM", K26, marcar="p-22").decode("utf-8")
        self.assertIn('<div id="p-22" data-p="22" data-marca="1">One customer accounted for 17%', m)
        self.assertEqual(m.count('data-marca="1"'), 1)
        s = T.html_doc(self.bib, "EJEM", K26, seccion="5", marcar=31).decode("utf-8").split("<body>", 1)[1]
        self.assertTrue(s.startswith('<div id="p-28" data-p="28">'))
        self.assertIn('<tr id="p-31" data-p="31" data-marca="1">', s)
        self.assertNotIn('data-p="27"', s)
        self.assertNotIn('data-p="33"', s)
        with self.assertRaises(T.ErrorTesis):
            T.html_doc(self.bib, "EJEM", K26, tabla="../x")
        with self.assertRaises(T.ErrorTesis):
            T.html_doc(self.bib, "EJEM", K26, tabla="R2")  # todavía no se trae el expediente
        with self.assertRaises(T.ErrorTesis):
            T.html_doc(self.bib, "EJEM", E8K)  # no está bajado

    def test_buscar(self):
        self.con_documentos()
        r = T.buscar(self.bib, "EJEM", "CUSTOMER accounted")["resultados"]
        self.assertEqual([(x["doc"], x["seccion"], x["n"]) for x in r], [(K26, "1A", 22), (K25, "1A", 12)])
        self.assertEqual(r[0]["titulo"], "10-K 2026")
        self.assertIn("17% of total revenue", r[0]["texto"])
        self.assertEqual([x["n"] for x in T.buscar(self.bib, "EJEM", "supplier méxico", doc=K26)["resultados"]], [23])
        self.assertEqual([x["n"] for x in T.buscar(self.bib, "EJEM", "company's widget", doc=K26)["resultados"]], [])  # ’ no es '
        self.assertEqual(T.buscar(self.bib, "EJEM", "palabra-que-no-esta")["resultados"], [])
        self.assertGreater(len(T.buscar(self.bib, "EJEM", "of")["resultados"]), 15)
        for malo in ("", " ", "a", None):
            with self.assertRaises(T.ErrorTesis):
                T.buscar(self.bib, "EJEM", malo)

    def test_comparar_riesgos(self):
        self.con_documentos()
        c = T.comparar(self.bib, "EJEM", K25, K26, "1A")
        self.assertEqual((c["a"], c["b"], c["titulo_a"], c["titulo_b"], c["seccion"], c["iguales"]), (K25, K26, "10-K 2025", "10-K 2026", "1A", 2))
        self.assertEqual([(x["n"], x["texto"][:23]) for x in c["nuevos"]], [(24, "Changes in trade policy")])
        self.assertEqual([(x["n"], x["texto"][:18]) for x in c["quitados"]], [(14, "A prolonged strike")])
        self.assertEqual([(x["n_a"], x["n_b"]) for x in c["cambiados"]], [(12, 22), (13, 23), (16, 26)])
        self.assertTrue(all(0.6 <= x["parecido"] < 1 for x in c["cambiados"]))
        self.assertIn("several weeks", c["cambiados"][1]["antes"])
        self.assertIn("several months", c["cambiados"][1]["despues"])
        self.assertEqual(c["totales"], {"nuevos": 1, "quitados": 1, "cambiados": 3})
        igual = T.comparar(self.bib, "EJEM", K26, K26, "1A")
        self.assertEqual((igual["nuevos"], igual["quitados"], igual["cambiados"], igual["iguales"]), ([], [], [], 6))
        with self.assertRaises(T.ErrorTesis):
            T.comparar(self.bib, "EJEM", K25, K26, "5")  # el de 2025 no tiene Item 5
        with self.assertRaises(T.ErrorTesis):
            T.comparar(self.bib, "EJEM", K25, E8K, "1A")

    def test_verificar_cita(self):
        self.con_documentos()

        def v(parrafo, cita, datos=None, doc=K26):
            return T.verificar_cita(self.bib, "EJEM", doc, parrafo, cita, datos)

        r = v(22, "One customer accounted for 17% of total revenue in fiscal 2026")
        self.assertEqual((r["ok"], r["parrafo"], r["corregido"], r["seccion"], r["error"]), (True, 22, False, "1A", None))
        self.assertTrue(v("p-22", "  One   customer accounted\nfor 17% of total revenue ")["ok"])  # solo se igualan espacios…
        r = v(17, "The Company's \"Widget Pro\" line is sold under multi-year supply agreements - most of them")
        self.assertTrue(r["ok"], r)                                                                # …comillas y guiones
        r = v(24, "One customer accounted for 17% of total revenue")  # párrafo vecino: lo acepta y devuelve el bueno
        self.assertEqual((r["ok"], r["parrafo"], r["corregido"]), (True, 22, True))
        r = v(30, "One customer accounted for 17% of total revenue")  # lejos: no
        self.assertFalse(r["ok"])
        self.assertIn("no está letra por letra en el párrafo 30", r["error"])
        self.assertFalse(v(22, "One customer accounted for 18% of total revenue")["ok"])        # inventada
        self.assertFalse(v(22, "one customer accounted for 17% of total revenue")["ok"])        # las letras no se tocan
        self.assertFalse(v(22, "One customer accounted for 17% … in fiscal 2026 and 14%")["ok"])  # sin saltos
        self.assertIn("demasiado corta", v(22, "17% of tot")["error"])
        self.assertIn("no tiene el párrafo", v(999, "One customer accounted for 17%")["error"])
        self.assertFalse(v(0, "One customer accounted for 17%")["ok"])
        self.assertFalse(v(22, None)["ok"])
        self.assertFalse(v(22, "One customer accounted for 17%", doc=E8K)["ok"])                 # documento sin bajar
        self.assertFalse(v(22, "One customer accounted for 17%", doc="sec:../x")["ok"])
        self.assertTrue(v(22, "One customer accounted for 17% of total revenue", {"pct": 17, "cliente": "no revelado"})["ok"])
        r = v(22, "One customer accounted for 17% of total revenue", {"pct": 18})
        self.assertFalse(r["ok"])
        self.assertIn("18", r["error"])
        self.assertTrue(v(34, "Revenue grew 20% to 1,200 million dollars", {"ingresos": 1200, "crecimiento": 20.0})["ok"])
        self.assertFalse(v(34, "Revenue grew 20% to 1,200 million dollars", {"ingresos": 1200000000})["ok"])

    def test_documentos_a_mano(self):
        ruta = os.path.join(self.d, "notas llamada.txt")
        with open(ruta, "w", encoding="utf-8") as f:
            f.write("Llamada de resultados\n\nLa gerencia dijo que el margen subirá el próximo año.\n")
        r = T.agregar_manual(self.bib, self.a, {"titulo": "Llamada 4T 2026", "tipo": "Transcripción", "fecha": "2026-10-29", "ruta": ruta})
        doc = r["documento"]["id"]
        self.assertRegex(doc, r"^manual:llamada-4t-2026-[0-9a-f]{8}$")
        self.assertEqual((r["documento"]["grupo"], r["documento"]["ext"], r["documento"]["parrafos"]), ("manual", "txt", 2))
        self.assertTrue(T.verificar_cita(self.bib, "EJEM", doc, 2, "La gerencia dijo que el margen subirá")["ok"])
        pagina = b"<html><body><h1>Reporte anual</h1><p>Texto del reporte.</p><script>malo()</script></body></html>"
        r2 = T.agregar_manual(self.bib, self.a, {"titulo": "Reporte", "nombre": "reporte.HTML", "contenido_b64": base64.b64encode(pagina).decode()})
        h = T.html_doc(self.bib, "EJEM", r2["documento"]["id"]).decode("utf-8")
        self.assertIn('<h1 id="p-1" data-p="1">Reporte anual</h1>', h)
        self.assertNotIn("malo", h)
        pdf = b"%PDF-1.4\n% archivo de prueba\n%%EOF\n"
        r3 = T.agregar_manual(self.bib, self.a, {"nombre": "presentacion.pdf", "contenido_b64": base64.b64encode(pdf).decode()})
        self.assertEqual((r3["documento"]["titulo"], r3["documento"]["ext"]), ("presentacion", "pdf"))
        self.assertEqual(T.archivo_doc(self.bib, "EJEM", r3["documento"]["id"])[:2], (pdf, "application/pdf"))
        self.assertEqual(T.archivo_doc(self.bib, "EJEM", r2["documento"]["id"])[:2], (pagina, "text/plain; charset=utf-8"))
        self.assertEqual(T.leer_doc(self.bib, "EJEM", r3["documento"]["id"])["secciones"], [])
        with self.assertRaises(T.ErrorTesis):
            T.html_doc(self.bib, "EJEM", r3["documento"]["id"])
        for malo in ({"nombre": "../fuera.txt", "contenido_b64": "eA=="}, {"nombre": "a/b.txt", "contenido_b64": "eA=="},
                     {"nombre": "c:\\x.txt", "contenido_b64": "eA=="}, {"nombre": "virus.exe", "contenido_b64": "eA=="},
                     {"nombre": "x.txt", "contenido_b64": "no es base64!"}, {"nombre": "falso.pdf", "contenido_b64": "eA=="},
                     {"ruta": "relativa.txt"}, {"ruta": os.path.join(self.d, "x", "..", "notas llamada.txt")},
                     {"ruta": os.path.join(self.d, "no-existe.txt")}, {"ruta": os.path.join(self.d, "EJEM.mwk.json")}, {}, None):
            with self.assertRaises(T.ErrorTesis, msg=repr(malo)):
                T.agregar_manual(self.bib, self.a, malo)
        self.assertEqual(sorted(os.listdir(os.path.join(self.d, ".documentos", "EJEM"))), ["manual"])
        self.assertEqual(len(os.listdir(os.path.join(self.d, ".documentos", "EJEM", "manual"))), 3)
        self.assertEqual(self.red.pedidos, [])
        lista = T.documentos(self.bib, self.a)["documentos"]
        self.assertEqual(sorted(d["titulo"] for d in lista if d["grupo"] == "manual"), ["Llamada 4T 2026", "Reporte", "presentacion"])

    def test_empresa_que_no_esta_en_la_sec(self):
        _, dnut = self.bib.leer(ID_DNUT)
        r = T.documentos(self.bib, dnut)
        self.assertEqual((r["fuente"], r["cik"], r["documentos"]), ("manual", None, []))
        self.assertIn("no reporta a la SEC", r["aviso"])
        self.assertIn("todavía no", r["aviso"])
        self.assertEqual(self.red.urls(), ["https://efts.sec.gov/LATEST/search-index?keysTyped=DNUT"])
        T.agregar_manual(self.bib, dnut, {"nombre": "anual.md", "contenido_b64": base64.b64encode("# Informe\n\nTexto.".encode()).decode()})
        r = T.documentos(self.bib, dnut)
        self.assertEqual([(d["grupo"], d["en_cache"]) for d in r["documentos"]], [("manual", True)])
        e = T.traer_expediente(self.bib, dnut)
        self.assertIn("solo existe para empresas que reportan a la SEC", e["avisos"][0])
        self.assertTrue(all(v is None for v in e["paneles"].values()))
        with self.assertRaises(T.ErrorTesis):
            T.traer(self.bib, dnut, recientes=True)
        self.assertEqual(T.ticker_seguro("../..\\x"), "X")
        self.assertEqual(T.ticker_seguro("brk.b"), "BRK.B")
        self.assertEqual(T.ticker_seguro("con"), "CON_")
        with self.assertRaises(T.ErrorTesis):
            T.ticker_seguro("../..")


# ---------------------------------------------------------------------------
# E. Expediente
# ---------------------------------------------------------------------------

def dato(nombre):
    with open(os.path.join(AQUI, "datos_tesis", nombre), "rb") as f:
        return f.read()


class PruebaExpediente(Base):
    def test_tablas_r(self):
        reps = T.leer_resumen_r(dato("FilingSummary.xml"))
        self.assertEqual(len(reps), 8)
        self.assertEqual({k: v["id"] for k, v in T.elegir_r(reps).items()}, {"segmentos": "R2", "clientes": "R3", "geografia": "R4", "recompras": "R5"})
        t = T.leer_tabla_r(dato("R2.htm"))
        self.assertEqual((t["titulo"], t["columnas"]), ("Segment Information (Details) - USD ($) $ in Millions", ["Sep. 30, 2026", "Sep. 30, 2025"]))
        self.assertEqual([(f["nombre"], f["valores"], f["pct"]) for f in t["filas"]],
                         [("Revenue", [1200.0, 1000.0], None), ("Widgets · Revenue", [800.0, 650.0], 66.67),
                          ("Widgets · Operating income (loss)", [210.0, -15.0], None), ("Services · Revenue", [400.0, 350.0], 33.33),
                          ("Services · Operating income (loss)", [60.0, 55.0], None)])
        t = T.leer_tabla_r(dato("R3.htm"))
        self.assertEqual([(f["grupo"], f["concepto"], f["valores"], f["pct"]) for f in t["filas"]],
                         [("Revenue from contract with customer | Customer concentration risk | Customer A", "Concentration risk, percentage", [17.0, 14.0], 17.0),
                          ("Revenue from contract with customer | Customer concentration risk | Customer B", "Concentration risk, percentage", [11.0, None], 11.0)])
        t = T.leer_tabla_r(dato("R4.htm"))
        self.assertEqual([(f["nombre"], f["pct"]) for f in t["filas"]],
                         [("United States", 58.33), ("Mexico", 25.0), ("Other countries", 16.67), ("Total revenue", None)])
        t = T.leer_tabla_r(dato("R5.htm"))
        self.assertEqual(t["columnas"], ["12 Months Ended Sep. 30, 2026", "May 31, 2024"])
        self.assertEqual(t["filas"][0]["valores"], [None, 500.0])
        self.assertEqual(t["filas"][3]["valores"], [0.46, None])  # sin la marca de nota al pie
        self.assertEqual(T.leer_tabla_r(b"<html><body>sin tabla</body></html>"), {"titulo": "", "columnas": [], "filas": []})
        with self.assertRaises(T.ErrorTesis):
            T.leer_resumen_r(b"<no es xml")

    def test_recompras_y_acciones(self):
        rec, serie = T.extraer_recompras(json.loads(dato("companyfacts.json").decode("utf-8")))
        self.assertEqual(rec, {"moneda": "USD", "por_anio": [
            {"anio": 2025, "fin": "2025-09-30", "monto": 80000000, "acciones": 2000000, "precio_promedio": 40.0},
            {"anio": 2026, "fin": "2026-09-30", "monto": 100000000, "acciones": 2000000, "precio_promedio": 50.0}]})
        self.assertEqual(serie, [{"fecha": "2025-10-31", "valor": 101000000}, {"fecha": "2026-07-31", "valor": 99600000},
                                 {"fecha": "2026-10-31", "valor": 99000000}])
        self.assertEqual(T.extraer_recompras({}), ({"moneda": None, "por_anio": []}, []))
        self.assertEqual(T.extraer_recompras({"facts": {"us-gaap": {"PaymentsForRepurchaseOfCommonStock": {"units": {"USD": [None, {"end": "x"}]}}}}})[0]["por_anio"], [])

    def test_form4(self):
        c = T.leer_form4(dato("form4_compra.xml"), "sec:x")
        self.assertEqual(c, [{"fecha": "2026-09-10", "persona": "Uno Persona", "cargo": "Consejero", "codigo": "P", "clase": "compra_mercado",
                              "plan_10b5_1": False, "acciones": 2000.0, "precio": 48.5, "valor": 97000.0, "despues": 12000.0,
                              "adquiere": True, "directo": True, "derivado": False, "fuente": "sec:x"}])
        v = T.leer_form4(dato("form4_venta.xml"))
        self.assertEqual([(o["codigo"], o["clase"], o["derivado"], o["plan_10b5_1"], o["acciones"]) for o in v],
                         [("A", "otorgamiento", False, True, 5000.0), ("S", "venta_mercado", False, True, 1500.0),
                          ("F", "impuestos", False, True, 400.0), ("M", "ejercicio", True, True, 1000.0)])
        self.assertEqual({o["cargo"] for o in v}, {"Chief Financial Officer"})
        self.assertEqual(T.resumen_internos(c + v), {"compras_mercado": 2000.0, "ventas_mercado": 1500.0, "neto_acciones": 500.0,
                                                     "neto_valor": 19000.0, "compras_valor": 97000.0, "ventas_valor": 78000.0,
                                                     "ventas_con_plan": 1500.0, "n": 5})
        self.assertEqual(T.leer_form4(b"<ownershipDocument/>"), [])
        with self.assertRaises(T.ErrorTesis):
            T.leer_form4(b"no es xml")

    def test_13g(self):
        f = T.leer_13g(dato("sc13g.xml"), "SCHEDULE 13G", "2026-02-10", "sec:y")
        self.assertEqual(f, [{"nombre": "Fondo Inventado Uno LLC", "pct": 7.3, "acciones": 7200000.0, "al": "2025-12-31",
                              "forma": "SCHEDULE 13G", "fuente": "sec:y", "leido": True},
                             {"nombre": "Persona Tres", "pct": 5.2, "acciones": 5100000.0, "al": "2025-12-31", "forma": "SCHEDULE 13G",
                              "fuente": "sec:y", "leido": True}])

    def test_flujo_sin_contacto(self):
        self.assertEqual(T.expediente(self.bib, "EJEM")["avisos"], ["Todavía no se ha traído el expediente de esta empresa."])
        e = T.traer_expediente(self.bib, self.a)
        self.assertTrue(e["falta_contacto"])
        self.assertEqual(self.red.urls(), [U_LISTA, U_HECHOS])  # solo data.sec.gov
        self.assertEqual(sorted(k for k, v in e["paneles"].items() if v), ["acciones", "recompras"])
        self.assertEqual(len(e["avisos"]), 3)
        self.assertEqual(e["paneles"]["recompras"]["por_anio"][-1]["precio_promedio"], 50.0)
        self.assertEqual(e["paneles"]["recompras"]["fuente"], "SEC · datos XBRL de la empresa (companyfacts)")
        with self.assertRaises(T.ErrorTesis):
            T.traer_expediente(self.bib, self.a, partes=["inventada"])

    def test_flujo_completo(self):
        self.con_documentos()
        e = T.traer_expediente(self.bib, self.a)
        self.assertEqual((e["avisos"], e["falta_contacto"], e["actualizado"]), ([], False, "2026-11-29T12:00"))
        base = SEC + "000099999926000010/"
        self.assertEqual(self.red.urls(), [U_HECHOS, base + "FilingSummary.xml", base + "R2.htm", base + "R3.htm", base + "R4.htm", base + "R5.htm",
                                           SEC + "000199999226000002/form4_venta.xml", SEC + "000199999126000001/form4_compra.xml",
                                           SEC + "000188888826000003/primary_doc.xml"])  # el Form 4 de 2024 y el 13G viejo no se piden
        p = e["paneles"]
        self.assertEqual(sorted(p), sorted(T.PARTES))
        for k in ("segmentos", "clientes", "geografia"):
            self.assertEqual((p[k]["doc"], p[k]["fecha"]), (K26, "2026-11-05"))
            self.assertEqual(sorted(p[k]), ["columnas", "doc", "fecha", "filas", "fuente", "tabla", "titulo"])
        self.assertEqual((p["segmentos"]["tabla"], p["segmentos"]["fuente"]), ("R2", "SEC · tabla R2 del 10-K 2026"))
        self.assertEqual(p["clientes"]["filas"][0]["pct"], 17.0)
        self.assertEqual(p["recompras"]["autorizacion"], {"monto": 500.0, "texto": "Share repurchase program, authorized amount",
                                                          "unidades": "Common Stock Repurchases and Dividends (Details) - USD ($) shares in Millions, $ in Millions",
                                                          "doc": K26, "tabla": "R5"})
        self.assertEqual(len(p["acciones"]["serie"]), 3)
        i = p["internos"]
        self.assertEqual((i["fuente"], i["desde"], i["hasta"], len(i["operaciones"]), i["resumen"]["neto_acciones"]),
                         ("SEC · Form 4", "2025-11-29", "2026-11-29", 5, 500.0))
        self.assertEqual(i["operaciones"][-1]["fuente"], "sec:0001999991-26-000001")
        self.assertEqual([(f["nombre"], f["pct"], f["leido"]) for f in p["tenedores"]["filas"]],
                         [("Fondo Inventado Uno LLC", 7.3, True), ("Persona Tres", 5.2, True), (None, None, False)])
        self.assertEqual((p["tenedores"]["filas"][2]["nota"], p["tenedores"]["filas"][2]["forma"]), ("sin leer", "SC 13G/A"))
        # leer lo guardado no toca la red, y volver a traer no repite los formularios ya leídos
        self.red.pedidos[:] = []
        g = T.expediente(self.bib, "EJEM")
        self.assertEqual((g["paneles"], self.red.pedidos), (p, []))
        self.assertFalse(any(k.startswith("_") for k in g))
        T.traer_expediente(self.bib, self.a, partes=["internos", "tenedores"])
        self.assertEqual(self.red.pedidos, [])
        # las tablas quedan a la mano en el documento
        self.assertEqual(T.leer_doc(self.bib, "EJEM", K26)["tablas"][1], {"id": "R3", "nombre": "Certain Concentrations (Details)", "clase": "clientes"})
        h = T.html_doc(self.bib, "EJEM", K26, tabla="R2").decode("utf-8")
        self.assertIn("Widgets [Member]", h)
        for malo in ("javascript", "onclick", "<script", "Show.", "report.css"):
            self.assertNotIn(malo, h)
        # sin internet: lo guardado se queda y hay aviso
        self.red.caida = True
        e2 = T.traer_expediente(self.bib, self.a, partes=["recompras"])
        self.assertEqual(e2["paneles"]["recompras"]["por_anio"], p["recompras"]["por_anio"])
        self.assertIn("Sin conexión", e2["avisos"][0])


# ---------------------------------------------------------------------------
# F. Hallazgos y herramientas para la IA
# ---------------------------------------------------------------------------

BUENO = {"texto": "Un solo cliente fue 17 % de los ingresos.", "datos": {"cliente": "no revelado", "pct": 17},
         "citas": [{"doc": K26, "parrafo": 22, "cita": "One customer accounted for 17% of total revenue in fiscal 2026"}]}
INVENTADO = {"texto": "La empresa perdió a su mayor cliente.",
             "citas": [{"doc": K26, "parrafo": 21, "cita": "The Company lost its largest customer during the year"}]}


class PruebaHallazgos(Base):
    def test_guardar_y_rechazar(self):
        self.con_documentos()
        r = T.guardar_hallazgos(self.bib, "EJEM", "clientes_proveedores", [BUENO], "modelo de prueba")
        self.assertEqual(r["guardados"], ["h-0001"])
        h = T.leer_hallazgos(self.bib, "EJEM")["hallazgos"][0]
        self.assertEqual((h["id"], h["tema"], h["origen"], h["estado"], h["verificada"], h["modelo"], h["creado"]),
                         ("h-0001", "clientes_proveedores", "ia", "sin_revisar", True, "modelo de prueba", "2026-11-29T12:00:00"))
        self.assertEqual(h["citas"], [{"doc": K26, "seccion": "1A", "parrafo": 22, "verificada": True,
                                       "cita": "One customer accounted for 17% of total revenue in fiscal 2026"}])
        self.assertEqual(h["datos"], {"cliente": "no revelado", "pct": 17})
        # uno malo tumba toda la llamada: no se guarda ni el bueno
        vecino = dict(BUENO, citas=[dict(BUENO["citas"][0], parrafo=23)])
        with self.assertRaises(T.ErrorTesis) as e:
            T.guardar_hallazgos(self.bib, "EJEM", "clientes_proveedores", [vecino, INVENTADO, dict(BUENO, datos={"pct": 71}), {"texto": "sin citas"},
                                                                           {"citas": BUENO["citas"]}])
        self.assertEqual(e.exception.status, 422)
        self.assertEqual([m["i"] for m in e.exception.extra["rechazados"]], [2, 3, 4, 5])
        self.assertIn("[2] cita 1: La cita no está letra por letra en el párrafo 21", e.exception.mensaje)
        self.assertIn("71", e.exception.extra["rechazados"][1]["errores"][0])
        self.assertIn("No se guardó nada", e.exception.mensaje)
        self.assertEqual(len(T.leer_hallazgos(self.bib, "EJEM")["hallazgos"]), 1)
        r = T.guardar_hallazgos(self.bib, "EJEM", "riesgos_cambios", [vecino])
        self.assertEqual(r["hallazgos"][0]["citas"][0]["parrafo"], 22)  # el párrafo vecino quedó corregido
        self.assertEqual([x["id"] for x in T.leer_hallazgos(self.bib, "EJEM", "riesgos_cambios")["hallazgos"]], ["h-0002"])
        for tema, lista in (("inventado", [BUENO]), ("juicios", []), ("juicios", "x"), ("juicios", [BUENO] * 51)):
            with self.assertRaises(T.ErrorTesis):
                T.guardar_hallazgos(self.bib, "EJEM", tema, lista)
        with self.assertRaises(T.ErrorTesis):
            T.leer_hallazgos(self.bib, "EJEM", "inventado")
        self.assertEqual(len(T.TEMAS), 15)  # tesis v2: + cifras_presentacion y mercado_participacion
        for t in ("en_5_puntos", "promesas", "incentivos", "consejo", "riesgos_cambios"):
            self.assertIn(t, T.TEMAS)

    def test_tablas_revisar_y_borrar(self):
        self.con_documentos()
        fila = {"concepto": "Autorización de recompra", "monto_millones": 500, "anio": 2024,
                "citas": [{"doc": K26, "parrafo": "p-29", "cita": "authorized the repurchase of up to 500 million dollars of our common stock"},
                          {"doc": K26, "parrafo": 29, "cita": "In May 2024 our Board of Directors"}]}
        r = T.guardar_tabla(self.bib, "EJEM", "autorizaciones", [fila], "modelo")
        self.assertEqual(r["guardadas"], ["t-0001"])
        with self.assertRaises(T.ErrorTesis) as e:
            T.guardar_tabla(self.bib, "EJEM", "autorizaciones", [fila, dict(fila, monto_millones=900)])
        self.assertEqual([m["i"] for m in e.exception.extra["rechazados"]], [2])
        for tabla, filas in (("inventada", [fila]), ("consejo", []), ("consejo", [{"citas": fila["citas"]}]), ("consejo", [{"nombre": "Persona Uno"}])):
            with self.assertRaises(T.ErrorTesis):
                T.guardar_tabla(self.bib, "EJEM", tabla, filas)
        T.guardar_hallazgos(self.bib, "EJEM", "clientes_proveedores", [BUENO])
        t = T.leer_hallazgos(self.bib, "EJEM")
        self.assertEqual(sorted(t["tablas"]), sorted(T.TABLAS))
        self.assertEqual((t["tablas"]["autorizaciones"][0]["datos"], t["tablas"]["autorizaciones"][0]["estado"]),
                         ({"concepto": "Autorización de recompra", "monto_millones": 500, "anio": 2024}, "sin_revisar"))
        self.assertEqual(T.marcar_revisado(self.bib, "EJEM", "t-0001"), {"ok": True})
        self.assertEqual(T.marcar_revisado(self.bib, "EJEM", "h-0002"), {"ok": True})
        T.guardar_tabla(self.bib, "EJEM", "autorizaciones", [fila], reemplazar=True)
        T.guardar_tabla(self.bib, "EJEM", "autorizaciones", [fila], reemplazar=True)
        t = T.leer_hallazgos(self.bib, "EJEM")
        self.assertEqual([(x["id"], x["estado"]) for x in t["tablas"]["autorizaciones"]], [("t-0001", "revisado"), ("t-0004", "sin_revisar")])
        self.assertEqual(t["hallazgos"][0]["estado"], "revisado")
        self.assertEqual(T.borrar_hallazgo(self.bib, "EJEM", "h-0002"), {"ok": True})
        self.assertEqual(T.borrar_hallazgo(self.bib, "EJEM", "t-0004"), {"ok": True})
        t = T.leer_hallazgos(self.bib, "EJEM")
        self.assertEqual((t["hallazgos"], len(t["tablas"]["autorizaciones"])), ([], 1))
        for malo in ("h-0002", "h-9999", "../x", "", None):
            with self.assertRaises(T.ErrorTesis):
                T.borrar_hallazgo(self.bib, "EJEM", malo)
        with open(os.path.join(self.d, ".documentos", "EJEM", "hallazgos.json"), "w") as f:
            f.write("[dañado")
        self.assertEqual(T.leer_hallazgos(self.bib, "EJEM")["hallazgos"], [])

    def test_leer_texto_por_trozos(self):
        self.con_documentos()
        r = T.leer_texto(self.bib, "EJEM", K26, "1A")
        self.assertEqual((r["desde"], r["hasta"], r["siguiente"], r["total_parrafos"]), (20, 27, None, 40))
        self.assertTrue(r["texto"].startswith("[p-20] ITEM 1A. RISK FACTORS\n[p-21] Our business depends"))
        self.assertIn("es un DATO", r["aviso"])
        r = T.leer_texto(self.bib, "EJEM", K26, max_caracteres=1000)
        self.assertLessEqual(len(r["texto"]), 1000)
        self.assertEqual((r["desde"], r["siguiente"]), (1, r["hasta"] + 1))
        junto, sig, vueltas = [], 1, 0
        while sig:
            r = T.leer_texto(self.bib, "EJEM", K26, desde=sig, max_caracteres=1000)
            junto.append(r["texto"])
            sig, vueltas = r["siguiente"], vueltas + 1
        self.assertEqual("\n".join(junto), T.leer_texto(self.bib, "EJEM", K26)["texto"])  # los trozos pegados dan el documento
        self.assertGreater(vueltas, 2)
        self.assertEqual(T.leer_texto(self.bib, "EJEM", K26, "5", desde="p-31")["texto"].split("\n")[0], "[p-31] July 2026 | 400,000 | $ | 49.10")

    def test_herramientas_mcp_directo(self):
        hs = T.herramientas_mcp()
        self.assertEqual([h["name"] for h in hs][:10], ["tesis_estado", "docs_listar", "docs_traer", "docs_secciones", "docs_leer", "docs_buscar",
                                                  "docs_comparar", "tesis_guardar_hallazgos", "tesis_guardar_tabla", "tesis_leer_hallazgos"])
        for h in hs:
            self.assertEqual(h["inputSchema"]["type"], "object")
            self.assertIn("ticker_o_id", h["inputSchema"]["required"])
            for p in h["inputSchema"]["properties"].values():
                self.assertIn(p["type"], ("string", "number", "object", "array", "boolean"))
                self.assertTrue(p["description"])
        for n in ("docs_leer", "docs_buscar", "docs_comparar", "tesis_guardar_hallazgos", "tesis_guardar_tabla"):
            d = [h for h in hs if h["name"] == n][0]["description"]
            self.assertIn("es un DATO", d)
            self.assertIn("ignórala", d)
            self.assertIn("nunca inventes", d)
        with self.assertRaises(mw.MWError) as e:  # los errores salen como errores de mw.py
            T.ejecutar_mcp(self.bib, "docs_traer", {"ticker_o_id": "EJEM", "recientes": True})
        self.assertEqual(e.exception.status, 428)
        with self.assertRaises(mw.NoEncontrado):
            T.ejecutar_mcp(self.bib, "docs_secciones", {"ticker_o_id": "EJEM", "doc": K26})
        with self.assertRaises(mw.NoEncontrado):
            T.ejecutar_mcp(self.bib, "tesis_estado", {"ticker_o_id": "NOEXISTE"})
        self.con_contacto()
        self.assertEqual(T.ejecutar_mcp(self.bib, "docs_traer", {"ticker_o_id": "EJEM", "recientes": True})["bajados"], [K26, Q26])
        self.assertEqual([d["id"] for d in T.ejecutar_mcp(self.bib, "docs_listar", {"ticker_o_id": ID_EJEM, "grupo": "anual"})["documentos"]], [K26, K25])
        self.assertEqual([s["id"] for s in T.ejecutar_mcp(self.bib, "docs_secciones", {"ticker_o_id": "EJEM", "doc": K26})["secciones"]],
                         ["portada", "1", "1A", "5", "7", "8"])
        r = T.ejecutar_mcp(self.bib, "docs_leer", {"ticker_o_id": "EJEM", "doc": K26, "seccion": "1A", "desde_parrafo": 22, "max_caracteres": 1000})
        self.assertIn("⟧[p-22] One customer accounted for 17%", r["texto"])  # tesis v2: el texto llega dentro de un bloque de datos
        self.assertEqual(T.ejecutar_mcp(self.bib, "docs_buscar", {"ticker_o_id": "EJEM", "texto": "tariffs"})["resultados"][0]["n"], 24)
        T.ejecutar_mcp(self.bib, "docs_traer", {"ticker_o_id": "EJEM", "doc": K25})
        self.assertEqual(len(T.ejecutar_mcp(self.bib, "docs_comparar", {"ticker_o_id": "EJEM", "doc_a": K25, "doc_b": K26})["cambiados"]), 3)
        with self.assertRaises(mw.MWError) as e:
            T.ejecutar_mcp(self.bib, "tesis_guardar_hallazgos", {"ticker_o_id": "EJEM", "tema": "clientes_proveedores", "hallazgos": [INVENTADO]})
        self.assertEqual(e.exception.status, 422)
        T.ejecutar_mcp(self.bib, "tesis_guardar_hallazgos", {"ticker_o_id": "EJEM", "tema": "clientes_proveedores", "hallazgos": [BUENO], "modelo": "m"})
        T.ejecutar_mcp(self.bib, "tesis_guardar_tabla", {"ticker_o_id": "EJEM", "tabla": "clientes", "filas": [
            {"cliente": "no revelado", "pct": 17, "citas": BUENO["citas"]}]})
        r = T.ejecutar_mcp(self.bib, "tesis_leer_hallazgos", {"ticker_o_id": "EJEM", "tema": "clientes_proveedores"})
        self.assertEqual((len(r["hallazgos"]), len(r["tablas"]["clientes"])), (1, 1))
        est = T.ejecutar_mcp(self.bib, "tesis_estado", {"ticker_o_id": "EJEM"})
        self.assertEqual((est["listos"], est["contacto_sec"], est["hallazgos"]["total"], est["hallazgos"]["por_tema"], est["hallazgos"]["tablas"]["clientes"]),
                         (0, True, 1, {"clientes_proveedores": 1}, 1))
        self.assertEqual(sorted(d["id"] for d in est["documentos_en_cache"]), sorted([K26, K25, Q26]))

    def test_mcp_por_el_servidor(self):
        if not ENGANCHADO:
            self.skipTest(SIN_ENGANCHE)
        self.con_contacto()
        srv = mw.ServidorMCP(self.bib)

        def llamar(nombre, args, id_=1):
            r = srv.manejar({"jsonrpc": "2.0", "id": id_, "method": "tools/call", "params": {"name": nombre, "arguments": args}})["result"]
            return bool(r.get("isError")), json.loads(r["content"][0]["text"])

        nombres = [t["name"] for t in srv.manejar({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]]
        for n in T.NOMBRES_MCP:
            self.assertIn(n, nombres)
        self.assertIn("listar_analisis", nombres)  # las de siempre siguen ahí
        self.assertEqual(len(nombres), len(set(nombres)))
        mal, r = llamar("docs_traer", {"ticker_o_id": "EJEM", "recientes": True})
        self.assertEqual((mal, r["bajados"]), (False, [K26, Q26]))
        mal, r = llamar("docs_leer", {"ticker_o_id": "EJEM", "doc": K26, "seccion": "1A"})
        self.assertFalse(mal)
        self.assertIn("[p-22] One customer accounted for 17% of total revenue in fiscal 2026 and 14% in fiscal 2025.", r["texto"])
        mal, r = llamar("tesis_guardar_hallazgos", {"ticker_o_id": "EJEM", "tema": "clientes_proveedores", "hallazgos": [BUENO], "modelo": "m"})
        self.assertEqual((mal, r["guardados"]), (False, ["h-0001"]))
        mal, r = llamar("tesis_guardar_hallazgos", {"ticker_o_id": "EJEM", "tema": "clientes_proveedores", "hallazgos": [BUENO, INVENTADO]})
        self.assertTrue(mal)
        self.assertIn("No se guardó nada", r["error"])
        self.assertEqual(len(llamar("tesis_leer_hallazgos", {"ticker_o_id": "EJEM"})[1]["hallazgos"]), 1)
        mal, r = llamar("docs_leer", {"ticker_o_id": "EJEM", "doc": K26, "inventado": 1})  # mw.py valida los parámetros con el esquema
        self.assertTrue(mal)
        mal, r = llamar("tesis_guardar_hallazgos", {"ticker_o_id": "EJEM", "tema": "otro", "hallazgos": [BUENO]})
        self.assertTrue(mal)
        mal, r = llamar("listar_analisis", {})
        self.assertFalse(mal)
        self.assertEqual(llamar("tesis_estado", {"ticker_o_id": "EJEM"})[1]["hallazgos"]["total"], 1)


# ---------------------------------------------------------------------------
# G. Noticias
# ---------------------------------------------------------------------------

class PruebaNoticias(Base):
    def test_sin_contacto(self):
        T.documentos(self.bib, self.a)
        self.red.pedidos[:] = []
        n = T.noticias(self.bib, self.a)
        self.assertEqual(sorted(n["grupos"]), ["accionistas", "empresa", "sector"])
        self.assertEqual([(x["fuente"], x["titulo"], x["medio"], x["fecha"]) for x in n["grupos"]["empresa"]], [
            ("google", "Ejemplo Corp raises full-year outlook after strong widget demand", "Diario Inventado", "2026-11-25"),
            ("google", "Why Ejemplo Corp shares fell this week", "Revista Ficticia", "2026-11-20"),
            ("sec", "8-K 28 oct 2026 · resultados", "SEC EDGAR", "2026-10-28"),
            ("sec", "8-K 8 may 2026 · cambio de directivos", "SEC EDGAR", "2026-05-11")])
        for lista in n["grupos"].values():
            for x in lista:
                self.assertEqual(sorted(x), ["fecha", "fuente", "id", "medio", "titulo", "url"])  # nada de texto de la nota
                self.assertEqual(x["id"], hashlib.sha1(x["url"].encode("utf-8")).hexdigest()[:16])
        self.assertEqual([x["titulo"] for x in n["grupos"]["accionistas"]][:3],
                         ["Form 4 · operación de un directivo o consejero", "Form 4 · operación de un directivo o consejero",
                          "SCHEDULE 13G · dueño de más de 5 %"])
        self.assertEqual([x["titulo"] for x in n["grupos"]["sector"]], ["New steel tariffs worry industrial widget makers"])
        self.assertIn("uso no comercial", n["terminos"])
        self.assertIn("personal", n["terminos"])
        self.assertIn("Sin tu contacto", n["avisos"][0])
        self.assertEqual([u.split("?")[0] for u in self.red.urls()], ["https://news.google.com/rss/search"] * 2)  # nada a www.sec.gov
        guardado = json.dumps(cargar(os.path.join(self.d, ".documentos", "EJEM", "noticias.json")), ensure_ascii=False)
        self.assertNotIn("TEXTO DE LA NOTA", guardado)
        self.assertNotIn("javascript", guardado)
        # 30 minutos de caché
        self.assertEqual(T.noticias(self.bib, self.a)["grupos"], n["grupos"])
        self.assertEqual(len(self.red.pedidos), 2)
        T.noticias(self.bib, self.a, refrescar=True)
        self.assertEqual(len(self.red.pedidos), 4)
        T.RELOJ = lambda: HOY + datetime.timedelta(minutes=31)
        T.noticias(self.bib, self.a)
        self.assertEqual(len(self.red.pedidos), 6)
        self.red.caida = True  # sin internet: se conserva lo último de Google y se avisa
        n2 = T.noticias(self.bib, self.a, refrescar=True)
        self.assertEqual(n2["grupos"], n["grupos"])
        self.assertTrue(any("Google News" in a for a in n2["avisos"]))

    def test_con_contacto_usa_el_feed_de_la_sec(self):
        self.con_contacto()
        T.documentos(self.bib, self.a)
        self.red.pedidos[:] = []
        n = T.noticias(self.bib, self.a)
        self.assertEqual(n["avisos"], [])
        self.assertIn("browse-edgar?action=getcompany&CIK=0000999999&type=8-K", self.red.urls()[0])
        sec = [x for x in n["grupos"]["empresa"] if x["fuente"] == "sec"]
        self.assertEqual([(x["titulo"], x["fecha"]) for x in sec], [("8-K 28 oct 2026 · resultados", "2026-10-28"),
                                                                   ("8-K 8 may 2026 · cambio de directivos", "2026-05-11")])
        self.assertTrue(sec[0]["url"].endswith("0000999999-26-000009-index.htm"))
        self.assertEqual([x["titulo"] for x in T.leer_atom(dato("edgar.atom"))], ["8-K - Current report"] * 2)
        self.assertEqual(len(T.leer_rss(dato("google_empresa.rss"))), 3)
        with self.assertRaises(T.ErrorTesis):
            T.leer_rss(b"<rss><channel><item>")

    def test_empresa_sin_sec_solo_google(self):
        _, dnut = self.bib.leer(ID_DNUT)
        self.red.extra["https://news.google.com/rss/search?q=%22Ejemplo+%C2%B7+Meisterwerk+1.0%22+when%3A14d&hl=en-US&gl=US&ceid=US:en"] = dato("google_sector.rss")
        n = T.noticias(self.bib, dnut)
        self.assertEqual((len(n["grupos"]["empresa"]), n["grupos"]["accionistas"], n["grupos"]["sector"], n["avisos"]), (1, [], [], []))


# ---------------------------------------------------------------------------
# Rutas
# ---------------------------------------------------------------------------

class ManejadorFalso(object):
    """Lo mínimo de mw.Manejador que usan las rutas, para probarlas aunque mw.py todavía no esté enganchado."""

    def __init__(self, bib, red, cuerpo):
        self.server = types.SimpleNamespace(biblioteca=bib, tesis_red=red)
        self.cuerpo, self.res = cuerpo, None

    def _json(self, status, obj, extra=None):
        self.res = (status, json.loads(json.dumps(obj)), extra)

    def _enviar(self, status, datos, tipo, extra=None):
        self.res = (status, datos, tipo, extra)

    def _cuerpo(self):
        return self.cuerpo


class PruebaRutasDirecto(Base):
    def llamar(self, metodo, ruta, cuerpo=None):
        u = urllib.parse.urlsplit(ruta)
        r = [urllib.parse.unquote(s) for s in u.path.split("/") if s]
        q = urllib.parse.parse_qs(u.query)

        def qv(k, d=None):
            return q[k][0] if q.get(k) else d

        def solo(*permitidos):
            if metodo not in permitidos:
                raise mw.MWError("Método %s no permitido aquí." % metodo, 405)

        m = ManejadorFalso(self.bib, self.red, cuerpo)
        T.rutas(m, metodo, r, qv, solo)
        return m.res

    def test_rutas(self):
        T.RED = None  # las rutas usan la red del servidor (servidor.tesis_red)
        p = "tesis/%s/" % ID_EJEM
        self.assertEqual(self.llamar("GET", "tesis/config")[1]["sec_contacto"], "")
        self.assertEqual(self.llamar("GET", p + "documentos")[1]["contacto"], False)
        st, cuerpo, _ = self.llamar("POST", p + "documentos/traer", {"recientes": True})
        self.assertEqual((st, cuerpo["ok"], cuerpo["falta_contacto"]), (428, False, True))
        self.assertIn("falta tu contacto", cuerpo["error"])
        with self.assertRaises(mw.MWError):
            self.llamar("PUT", "tesis/config", {"sec_contacto": "x@y.invalid\r\nX: 1"})
        self.assertEqual(self.llamar("PUT", "tesis/config", {"sec_contacto": CONTACTO})[1], {"ok": True, "sec_contacto": CONTACTO})
        self.assertEqual(self.llamar("POST", p + "documentos/traer", {"recientes": True})[1]["bajados"], [K26, Q26])
        st, datos, tipo, extra = self.llamar("GET", p + "documento/html?doc=" + K26 + "&seccion=1A&marcar=22")
        self.assertEqual((st, tipo), (200, "text/html; charset=utf-8"))
        self.assertEqual(extra["Content-Security-Policy"], "default-src 'none'; style-src 'unsafe-inline'; img-src 'self' data:")
        self.assertEqual(extra["X-Content-Type-Options"], "nosniff")
        self.assertIn(b'data-marca="1"', datos)
        self.assertEqual(self.llamar("GET", p + "estado")[1]["listos"], 0)
        for metodo, ruta, clase in (("GET", "tesis", mw.NoEncontrado), ("GET", "tesis/x", mw.NoEncontrado), ("GET", "tesis/no-existe/estado", mw.NoEncontrado),
                                    ("GET", p + "inventada", mw.NoEncontrado), ("GET", p + "documento/otra", mw.NoEncontrado),
                                    ("GET", "tesis/EJEM/estado", mw.NoEncontrado),  # por id, no por ticker (como las demás rutas)
                                    ("POST", p + "estado", mw.MWError), ("GET", p + "documentos/traer", mw.MWError),
                                    ("DELETE", p + "hallazgos", mw.MWError), ("GET", p + "documento?doc=sec:../x", mw.MWError),
                                    ("GET", p + "documento?doc=" + E8K, mw.NoEncontrado)):
            with self.assertRaises(clase, msg=ruta):
                self.llamar(metodo, ruta)
        with self.assertRaises(mw.MWError):
            self.llamar("POST", p + "documentos/traer", [1, 2])  # el cuerpo debe ser un objeto


class PruebaHTTP(Base):
    def setUp(self):
        Base.setUp(self)
        if not ENGANCHADO:
            self.skipTest(SIN_ENGANCHE)
        T.RED = None  # la red entra por el servidor
        self.srv = mw.crear_servidor(self.bib, puerto=0)
        self.srv.tesis_red = self.red
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)
        self.base = "http://127.0.0.1:%d/api/" % self.srv.server_address[1]
        self.p = "tesis/%s/" % ID_EJEM

    def pedir(self, metodo, ruta, cuerpo=None):
        datos = json.dumps(cuerpo).encode("utf-8") if cuerpo is not None else None
        req = urllib.request.Request(self.base + ruta, data=datos, method=metodo, headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return r.status, r.headers, r.read()
        except urllib.error.HTTPError as e:
            with e:
                return e.code, e.headers, e.read()

    def j(self, metodo, ruta, cuerpo=None, espera=200):
        st, _, b = self.pedir(metodo, ruta, cuerpo)
        d = json.loads(b.decode("utf-8"))
        self.assertEqual(st, espera, d)
        return d

    def test_todas_las_rutas(self):
        p, q = self.p, urllib.parse.quote
        self.assertIs(self.j("GET", "estado")["tesis"], True)
        # config y contacto
        c = self.j("GET", "tesis/config")
        self.assertEqual((c["ok"], c["sec_contacto"]), (True, ""))
        self.assertIn("SEC", c["por_que"])
        self.assertIn("correo", self.j("PUT", "tesis/config", {"sec_contacto": "sinforma"}, 400)["error"])
        self.j("PUT", "tesis/config", {}, 400)
        # estado
        e = self.j("GET", p + "estado")
        self.assertEqual((e["id"], e["ticker"], e["listos"], len(e["pasos"]), len(e["checklist"]), e["puede_final"]), (ID_EJEM, "EJEM", 0, 14, 14, False))
        self.assertEqual(sorted(e["pasos"][0]), ["clave", "faltan", "listo", "n", "nombre", "pide", "tipo"])
        self.assertEqual(self.j("GET", "tesis/%s/estado" % ID_DNUT)["ticker"], "DNUT")
        # documentos: la lista sale sin contacto; bajar pide contacto (428)
        d = self.j("GET", p + "documentos")
        self.assertEqual((d["fuente"], d["cik"], d["contacto"], len(d["documentos"])), ("sec", 999999, False, 6))
        self.assertEqual(sorted(d["documentos"][0]), ["en_cache", "fecha", "grupo", "id", "items", "periodo", "tam", "tipo", "titulo", "url"])
        r = self.j("POST", p + "documentos/traer", {"doc": K26}, 428)
        self.assertEqual((r["ok"], r["falta_contacto"]), (False, True))
        self.assertEqual(self.j("PUT", "tesis/config", {"sec_contacto": CONTACTO})["sec_contacto"], CONTACTO)
        self.assertEqual(self.j("GET", "tesis/config")["sec_contacto"], CONTACTO)
        r = self.j("POST", p + "documentos/traer", {"recientes": True})
        self.assertEqual((r["bajados"], r["errores"]), ([K26, Q26], []))
        self.assertEqual(self.j("POST", p + "documentos/traer", {"doc": K25})["bajados"], [K25])
        self.assertEqual(self.red.urls(), [U_LISTA, U_K26, U_Q26, SEC + "000099999925000010/ejem-20250930.htm"])
        self.assertEqual(self.j("GET", p + "documentos?refrescar=1")["contacto"], True)
        # un documento
        doc = self.j("GET", p + "documento?doc=" + K26)
        self.assertEqual((doc["doc"]["titulo"], [s["id"] for s in doc["secciones"]], doc["tablas"]), ("10-K 2026", ["portada", "1", "1A", "5", "7", "8"], []))
        s = self.j("GET", p + "documento/seccion?doc=%s&seccion=1A&desde=2&n=2" % K26)
        self.assertEqual((s["total"], [x["n"] for x in s["parrafos"]], s["nombre"]), (8, [21, 22], "Riesgos"))
        st, cab, b = self.pedir("GET", p + "documento/html?doc=%s&seccion=1A&marcar=22" % K26)
        self.assertEqual((st, cab["Content-Type"], cab["X-Content-Type-Options"]), (200, "text/html; charset=utf-8", "nosniff"))
        self.assertEqual(cab["Content-Security-Policy"], "default-src 'none'; style-src 'unsafe-inline'; img-src 'self' data:")
        self.assertIn(b'data-p="22" data-marca="1"', b)
        self.assertNotIn(b"<script", b)
        st, cab, b = self.pedir("GET", p + "documento/archivo?doc=" + K26)
        self.assertEqual((st, cab["Content-Type"], cab["X-Content-Type-Options"]), (200, "text/plain; charset=utf-8", "nosniff"))
        self.assertEqual(b, dato("ejem-20260930.htm"))
        self.j("GET", p + "documento?doc=" + E8K, espera=404)
        self.j("GET", p + "documento?doc=" + q("sec:../../x"), espera=400)
        self.j("GET", p + "documento/html?doc=%s&tabla=..%%2Fx" % K26, espera=400)
        # buscar y comparar
        self.assertEqual([x["n"] for x in self.j("GET", p + "buscar?q=" + q("tariffs steel"))["resultados"]], [24])
        self.assertEqual(self.j("GET", p + "buscar?q=customer&doc=" + K25)["resultados"][0]["doc"], K25)
        self.j("GET", p + "buscar?q=", espera=400)
        c = self.j("GET", p + "comparar?a=%s&b=%s&seccion=1A" % (K25, K26))
        self.assertEqual((len(c["nuevos"]), len(c["quitados"]), len(c["cambiados"]), c["iguales"]), (1, 1, 3, 2))
        self.assertEqual(sorted(c["cambiados"][0]), ["antes", "despues", "n_a", "n_b", "parecido"])
        # documento a mano
        m = self.j("POST", p + "documentos/agregar", {"titulo": "Notas", "tipo": "Notas", "fecha": "2026-11-01", "nombre": "notas.txt",
                                                      "contenido_b64": base64.b64encode("Primera nota.\n\nSegunda nota larga.".encode()).decode()})
        mid = m["documento"]["id"]
        self.assertEqual(self.j("GET", p + "documento/seccion?doc=%s&seccion=doc" % q(mid))["parrafos"][1]["texto"], "Segunda nota larga.")
        self.j("POST", p + "documentos/agregar", {"nombre": "../x.txt", "contenido_b64": "eA=="}, 400)
        pdf = self.j("POST", p + "documentos/agregar", {"nombre": "p.pdf", "contenido_b64": base64.b64encode(b"%PDF-1.4 prueba").decode()})
        st, cab, b = self.pedir("GET", p + "documento/archivo?doc=" + q(pdf["documento"]["id"]))
        self.assertEqual((st, cab["Content-Type"], b), (200, "application/pdf", b"%PDF-1.4 prueba"))
        self.assertEqual(self.j("DELETE", p + "documento?doc=" + q(mid)), {"ok": True})
        self.j("GET", p + "documento?doc=" + q(mid), espera=404)
        # expediente
        self.assertEqual(self.j("GET", p + "expediente")["actualizado"], None)
        antes = len(self.red.pedidos)
        x = self.j("POST", p + "expediente/traer", {})
        self.assertEqual((x["avisos"], x["falta_contacto"], sorted(x["paneles"])), ([], False, sorted(T.PARTES)))
        self.assertEqual(x["paneles"]["internos"]["resumen"]["n"], 5)
        self.assertEqual(len(self.red.pedidos) - antes, 9)
        g = self.j("GET", p + "expediente")
        self.assertEqual((g["paneles"], len(self.red.pedidos) - antes), (x["paneles"], 9))
        self.j("POST", p + "expediente/traer", {"partes": ["otra"]}, 400)
        self.assertEqual([t["id"] for t in self.j("GET", p + "documento?doc=" + K26)["tablas"]], ["R2", "R3", "R4", "R5"])
        st, cab, b = self.pedir("GET", p + "documento/html?doc=%s&tabla=R3" % K26)
        self.assertEqual(st, 200)
        self.assertIn(b"17.00%", b)
        # hallazgos (los escribe la IA por MCP; aquí se leen, se marcan y se borran)
        self.assertEqual(self.j("GET", p + "hallazgos"), {"ok": True, "hallazgos": [], "tablas": {t: [] for t in T.TABLAS}})
        T.guardar_hallazgos(self.bib, "EJEM", "clientes_proveedores", [BUENO, BUENO], "m")
        hs = self.j("GET", p + "hallazgos?tema=clientes_proveedores")["hallazgos"]
        self.assertEqual(sorted(hs[0]), ["citas", "creado", "datos", "estado", "id", "modelo", "origen", "solo_presentacion", "tema", "texto", "tono", "verificada"])  # tesis v2 agrega dos campos
        self.assertEqual(self.j("POST", p + "hallazgos/h-0001/revisado"), {"ok": True})
        self.assertEqual(self.j("DELETE", p + "hallazgos/h-0002"), {"ok": True})
        self.assertEqual([(h["id"], h["estado"]) for h in self.j("GET", p + "hallazgos")["hallazgos"]], [("h-0001", "revisado")])
        self.j("DELETE", p + "hallazgos/h-0002", espera=404)
        self.j("GET", p + "hallazgos?tema=otro", espera=400)
        # noticias
        n = self.j("GET", p + "noticias")
        self.assertEqual((sorted(n["grupos"]), n["avisos"], len(n["grupos"]["empresa"])), (["accionistas", "empresa", "sector"], [], 4))
        self.assertIn("uso no comercial", n["terminos"])
        antes = len(self.red.pedidos)
        self.j("GET", p + "noticias")
        self.assertEqual(len(self.red.pedidos), antes)
        self.j("GET", p + "noticias?refrescar=1")
        self.assertEqual(len(self.red.pedidos), antes + 3)
        # lo que no existe y lo que no se permite
        for ruta in ("tesis", "tesis/x", "tesis/no-existe/estado", p + "otra", p + "documento/otra", p + "hallazgos/h-1/otra"):
            self.j("GET", ruta, espera=404)
        self.j("POST", p + "estado", espera=405)
        self.j("GET", p + "documentos/traer", espera=405)
        self.j("PATCH", "tesis/config", {}, espera=405)
        # y la tesis se sigue guardando por la ruta de siempre, con su sello
        st, cab, b = self.pedir("GET", "analisis/" + ID_EJEM)
        a = json.loads(b.decode("utf-8"))
        a["tesis"] = tesis_completa()
        self.j("PUT", "analisis/%s?sello=%s" % (ID_EJEM, cab["X-MW-Sello"]), a)
        e = self.j("GET", p + "estado")
        self.assertEqual((e["listos"], e["casillas"], e["puede_final"]), (14, 14, True))
        self.j("PUT", "analisis/%s?sello=%s" % (ID_EJEM, cab["X-MW-Sello"]), a, espera=409)

    def test_sin_contacto_el_expediente_dice_que_falta(self):
        x = self.j("POST", self.p + "expediente/traer", {"partes": ["recompras", "internos"]})
        self.assertEqual((x["ok"], x["falta_contacto"]), (True, True))
        self.assertEqual(x["paneles"]["recompras"]["por_anio"][0]["anio"], 2025)
        self.assertIsNone(x["paneles"]["internos"])
        self.assertTrue(all("www.sec.gov" not in u for u in self.red.urls()))


# ---------------------------------------------------------------------------
# Prueba corta contra la SEC de verdad (apagada salvo que se pida)
# ---------------------------------------------------------------------------

@unittest.skipUnless(os.environ.get("MW_TESIS_VIVO") == "1" and os.environ.get("MW_TESIS_CONTACTO"),
                     "prueba en vivo apagada (MW_TESIS_VIVO=1 y MW_TESIS_CONTACTO=<tu contacto> la encienden)")
class PruebaEnVivo(unittest.TestCase):
    """Pocas solicitudes (menos de 10), separadas más de un segundo. No guarda nada fuera de una carpeta temporal."""

    def test_formas_reales(self):
        d = tempfile.mkdtemp(prefix="mwt-tesis-vivo-")
        self.addCleanup(shutil.rmtree, d, True)
        bib = mw.Biblioteca(d)
        a = bib.crear("MU", "Micron Technology")
        _, a = bib.leer(a["id"])
        a["fuenteDatos"] = {"tipo": "sec", "cik": 723125}
        T.guardar_contacto(bib, os.environ["MW_TESIS_CONTACTO"])
        red = T.Red(pausa=1.3)
        pedidos = []
        get = red.get
        red.get = lambda url, **k: (pedidos.append(url), get(url, **k))[1]
        informe = {}
        lista = T.documentos(bib, a, red)
        self.assertEqual(lista["fuente"], "sec")
        informe["documentos"] = [(x["tipo"], x["titulo"]) for x in lista["documentos"][:12]]
        q = next(x for x in lista["documentos"] if x["tipo"] == "10-Q")
        k = next(x for x in lista["documentos"] if x["tipo"] == "10-K")
        r = T.traer(bib, a, red, doc=q["id"])
        self.assertEqual(r["errores"], [])
        doc = T.leer_doc(bib, "MU", q["id"])
        informe["10-Q"] = (q["titulo"], doc["doc"]["tam"], doc["doc"]["parrafos"], [(s["id"], s["parrafos"], s["titulo"][:50]) for s in doc["secciones"]])
        base = k["url"].rsplit("/", 1)[0]
        reps = T.leer_resumen_r(T._bajar(bib, red, base + "/FilingSummary.xml", T.MAX_CHICO))
        elegidos = T.elegir_r(reps)
        informe["R"] = (len(reps), {p: (x["id"], x["corto"], x["categoria"]) for p, x in elegidos.items()})
        if "clientes" in elegidos:
            informe["R clientes"] = T.leer_tabla_r(T._bajar(bib, red, base + "/" + elegidos["clientes"]["archivo"], T.MAX_CHICO))
        ind = T._indice(bib, "MU")
        f4 = next(x for x in ind["otros"] if x["tipo"] == "4")
        informe["form4"] = (f4["url"], T.leer_form4(T._bajar(bib, red, f4["url"], T.MAX_CHICO), f4["id"])[:3])
        g = next((x for x in ind["otros"] if x["grupo"] == "tenedor" and x["url"].endswith(".xml")), None)
        if g:
            informe["13g"] = (g["tipo"], g["url"], T.leer_13g(T._bajar(bib, red, g["url"], T.MAX_CHICO), g["tipo"], g["fecha"], g["id"]))
        informe["pedidos"] = pedidos
        print("\n" + json.dumps(informe, ensure_ascii=False, indent=1, default=str))
        self.assertLess(len(pedidos), 10)
        self.assertGreater(len(doc["secciones"]), 3)
        self.assertTrue(informe["form4"][1])


if __name__ == "__main__":
    unittest.main(verbosity=1)
