# -*- coding: utf-8 -*-
"""Pruebas de exportar v1 (app/exportar.py): un HTML a PDF con el navegador de la computadora (POST /api/pdf,
GET /api/pdf/capacidad) y «todo en una carpeta» en .zip (POST /api/exportar, GET /api/exportar/resumen).

Todo corre SIN red, sobre bibliotecas temporales y en puertos al azar (nunca el 8765). Los datos son inventados.
Las pruebas con un navegador de verdad (Edge, Chrome, Chromium o Brave) se saltan si no hay ninguno.

    MW_SIN_RED=1 python -I test_exportar.py
"""
import html.parser
import http.server
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
import urllib.error
import urllib.request
import zipfile

os.environ.setdefault("MW_SIN_RED", "1")
AQUI = os.path.dirname(os.path.abspath(__file__))
APP = os.path.normpath(os.path.join(AQUI, "..", "app"))
sys.dont_write_bytecode = True
sys.path.insert(0, APP)
import mw  # noqa: E402
import exportar as EX  # noqa: E402
import excel_export as X  # noqa: E402

for _k in ("MEISTERWERK_SIN_PDF", "MEISTERWERK_NAVEGADOR"):
    os.environ.pop(_k, None)
NAV = EX.buscar_navegador()
HOY = time.strftime("%Y-%m-%d")
FALTA = object()


def paginas(pdf):
    return len(re.findall(rb"/Type\s*/Page(?![A-Za-z])", pdf))


def caja(pdf):
    m = re.search(rb"/MediaBox\s*\[\s*([\d.]+)\s+([\d.]+)\s+([\d.]+)\s+([\d.]+)\s*\]", pdf)
    return (round(float(m.group(3))), round(float(m.group(4)))) if m else None


def doc(cuerpo, pagina="letter", cabeza=""):
    return ('<!DOCTYPE html><html lang="es"><head><meta charset="utf-8"><title>Mi tesis</title>%s'
            "<style>@page{size:%s;margin:18mm} body{font-family:Georgia,serif}</style></head><body>%s</body></html>"
            % (cabeza, pagina, cuerpo))


def comparativo():
    """Lo que manda la app al Excel del comparativo (como en test_comparativo.py, más chico)."""
    return {"titulo": "Semis", "subtitulo": "3 empresas · últimos 12 meses",
            "hojas": [{"nombre": "Resumen", "columnas": [{"t": "Empresa", "tipo": "texto"}, {"t": "Total", "tipo": "puntaje"}],
                       "filas": [["MU", 6.5], ["NVDA", 9.1]]},
                      {"nombre": "Margins", "columnas": [{"t": "Empresa"}, {"t": "Gross margin", "tipo": "pct"}],
                       "filas": [["MU", 0.25], ["NVDA", 0.7]]}]}


def nombres_meta_http_equiv(texto):
    """Las <meta http-equiv> que ve el parser de Python (otra lectura, independiente de la de exportar.py)."""
    vistos = []

    class P(html.parser.HTMLParser):
        def handle_starttag(self, tag, attrs):
            if tag == "meta" and any(k == "http-equiv" for k, _ in attrs):
                vistos.append(dict(attrs).get("http-equiv"))
        handle_startendtag = handle_starttag

    P().feed(texto)
    return vistos


# ---------------------------------------------------------------------------
# A) Nombres de archivo y el HTML que entra al navegador (sin navegador)
# ---------------------------------------------------------------------------
class PruebaNombres(unittest.TestCase):
    def test_nombre_seguro(self):
        casos = {"../../etc/passwd": "etc_passwd", "..": "Def", "  . .  ": "Def", "": "Def", None: "Def",
                 "CON": "_CON", "aux.txt": "_aux.txt", "Lpt1": "_Lpt1", "COM¹": "_COM¹", "CONOUT$": "_CONOUT$",
                 'a/b\\c:d*e?f"g<h>i|j': "a_b_c_d_e_f_g_h_i_j", "\u202etxt.exe": "txt.exe", "x\x00y\x1fz\x7f": "x_y_z",
                 "Bancos   México\t\n": "Bancos México", "nombre.": "nombre", ".oculto": "oculto", "BRK.B": "BRK.B"}
        for entrada, salida in casos.items():
            self.assertEqual(EX.nombre_seguro(entrada, "Def", 40), salida, repr(entrada))
        largo = EX.nombre_seguro("x" * 500, "Def", 40)
        self.assertEqual(len(largo), 40)
        for raro in ("..", "../a", "a/..", "\\\\servidor\\c$", "C:\\Windows", "/abs", "a\u2028b", "a\u200bb"):
            n = EX.nombre_seguro(raro, "Def", 40)
            self.assertNotIn("/", n)
            self.assertNotIn("\\", n)
            self.assertNotIn(":", n)
            self.assertFalse(n.startswith(".") or n.endswith(".") or n.endswith(" "), n)

    def test_libre_no_repite_y_respeta_el_largo(self):
        usados = set()
        self.assertEqual([EX._libre("MU", usados) for _ in range(3)], ["MU", "MU (2)", "MU (3)"])
        self.assertEqual(EX._libre("mu", usados, ".xlsx"), "mu.xlsx")
        self.assertEqual(EX._libre("MU", usados, ".XLSX"), "MU (2).XLSX")
        self.assertLessEqual(len(EX._libre("x" * 300, set(), ".pdf")), EX.LARGO_NOMBRE)
        self.assertEqual(EX.nombre_zip("Bancos México", time.mktime((2026, 12, 3, 10, 0, 0, 0, 0, -1))),
                         "Meisterwerk_Bancos_México_2026-12-03.zip")
        self.assertEqual(EX.nombre_zip("../x"), "Meisterwerk_x_%s.zip" % HOY)

    def test_preparar_html_pone_la_csp_al_principio(self):
        for entrada, inicio in (("<!DOCTYPE html><html><body>Hola</body></html>", "<!DOCTYPE html>"),
                                ("\ufeff  <!-- c1 --> <!--c2--><!doctype HTML><p>x", "\ufeff  <!-- c1 --> <!--c2--><!doctype HTML>"),
                                ("<html><body>sin doctype</body></html>", ""),
                                ("<!-- sin cerrar <!DOCTYPE html>", "")):
            s = EX.preparar_html(entrada).decode("utf-8")
            self.assertTrue(s.startswith(inicio + EX.CABEZA), s[:120])
            self.assertEqual(s.replace(EX.CABEZA, "", 1), entrada)
        self.assertIn("script-src 'none'", EX.CSP)
        self.assertIn("default-src 'none'", EX.CSP)

    def test_quita_toda_meta_http_equiv_aunque_venga_disfrazada(self):
        trampas = ['<meta http-equiv="refresh" content="0;url=file:///C:/secreto.txt">',
                   "<META HTTP-EQUIV=Refresh CONTENT='0;url=file:///etc/passwd'>",
                   '<meta/http-equiv=refresh/content="0">',
                   '<meta content="a>b" http-equiv="refresh">',
                   '<meta a"b=">" http-equiv=refresh content=0>',
                   '<meta x=a\'b http-equiv=refresh>',
                   "<<meta http-equiv=x>meta http-equiv=refresh content=0>",
                   '<meta\nhttp-equiv\n=\n"&#114;efresh" content="0">',
                   '<meta http-equiv="Content-Security-Policy" content="script-src *">']
        for t in trampas:
            s = EX.preparar_html("<!DOCTYPE html><html><head>%s</head><body>Hola</body></html>" % t).decode("utf-8")
            self.assertEqual(nombres_meta_http_equiv(s), ["Content-Security-Policy"], t)
            self.assertEqual(len(re.findall(r"(?i)<meta[\s/][^>]*http-equiv", s)), 1, t)   # solo la nuestra
            self.assertIn("Hola", s)
        normal = '<meta name="viewport" content="width=device-width"><meta charset="utf-8">'
        self.assertIn(normal, EX.preparar_html(normal).decode("utf-8"))

    def test_un_texto_raro_no_lo_hace_tardar(self):
        for raro in ("<meta" * 200000, "<!--" * 200000, '<meta a="' * 100000, "<meta " + "a=b " * 200000, "<" * 500000):
            t = time.monotonic()
            EX.preparar_html(raro)
            self.assertLess(time.monotonic() - t, 3, raro[:20])


# ---------------------------------------------------------------------------
# B) Una biblioteca de prueba y el servidor de verdad (puerto al azar)
# ---------------------------------------------------------------------------
def analisis(ticker, nombre, carpeta, tesis_doc=None, sufijo=""):
    a = mw.analisis_nuevo(ticker, nombre, carpeta, "USD", 1)
    a["id"] = (re.sub(r"[^a-z0-9]+", "-", (ticker or nombre).lower()).strip("-") or "x") + "-prueba" + sufijo
    if tesis_doc is not None:
        a["tesisDoc"] = tesis_doc
    return a


class ConServidor(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="mwexp-")
        self.addCleanup(shutil.rmtree, self.d, True)
        self.a = {}
        for a in (analisis("MU", "Micron Technology", "Semis", {"bloques": [{"tipo": "p", "texto": "Compro."}]}),
                  analisis("NVDA", "NVIDIA", "Semis"),
                  analisis("MU", "Micron Zeta (copia)", "Semis", sufijo="-2"),
                  analisis("CON", "Con Corp", "Semis", ""),
                  analisis("../EVIL:X", "Malo/Nombre", "Semis"),
                  analisis("BBVA", "BBVA México", "Bancos"),
                  analisis("AAPL", "Apple", "")):
            self.escribir(a)
        os.makedirs(os.path.join(self.d, "Vacia"))
        self.bib = mw.Biblioteca(self.d)
        self.srv = mw.crear_servidor(self.bib, puerto=0)
        self.puerto = self.srv.server_address[1]
        self.assertNotEqual(self.puerto, 8765)
        hilo = threading.Thread(target=self.srv.serve_forever, daemon=True)
        hilo.start()
        self.addCleanup(hilo.join, 5)
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)
        self.poner_ia(None)          # por defecto, sin tesis_ia (aunque ya exista el archivo de verdad)

    def escribir(self, a):
        self.a[a["id"]] = a
        d = os.path.join(self.d, a["carpeta"]) if a["carpeta"] else self.d
        os.makedirs(d, exist_ok=True)
        base = re.sub(r"[^A-Za-z0-9]+", "_", a["ticker"] or a["nombre"]) + "-" + a["id"][-6:]
        with open(os.path.join(d, base + mw.EXT), "w", encoding="utf-8") as f:
            json.dump(a, f, ensure_ascii=False)

    def poner_ia(self, modulo):
        previo = sys.modules.get("tesis_ia", FALTA)
        sys.modules["tesis_ia"] = modulo

        def volver():
            if previo is FALTA:
                sys.modules.pop("tesis_ia", None)
            else:
                sys.modules["tesis_ia"] = previo
        self.addCleanup(volver)

    def ia_falsa(self, corridas, rompe=()):
        m = types.ModuleType("tesis_ia")
        m.llamadas = []

        def listar(bib, tk):
            m.llamadas.append(("listar", tk))
            self.assertIs(bib, self.srv.biblioteca)
            return corridas.get(tk, corridas.get("*", []))

        def documento_html(bib, tk, corrida):
            m.llamadas.append(("documento_html", tk, corrida))
            if corrida in rompe:
                raise RuntimeError("se rompió la corrida")
            return doc("<h1>Tesis de la IA</h1><p>%s · %s</p>" % (tk, corrida))
        m.listar, m.documento_html = listar, documento_html
        self.poner_ia(m)
        return m

    def sin_navegador(self):
        viejo = EX.buscar_navegador
        EX.buscar_navegador = lambda: None
        self.addCleanup(setattr, EX, "buscar_navegador", viejo)

    def tope(self, nombre, valor, modulo=EX):
        viejo = getattr(modulo, nombre)
        setattr(modulo, nombre, valor)
        self.addCleanup(setattr, modulo, nombre, viejo)

    def pedir(self, metodo, ruta, cuerpo=None, crudo=None, cab=None):
        datos = crudo if crudo is not None else (json.dumps(cuerpo).encode("utf-8") if cuerpo is not None else None)
        h = {"Content-Type": "application/json"}
        h.update(cab or {})
        req = urllib.request.Request("http://127.0.0.1:%d%s" % (self.puerto, ruta), data=datos, method=metodo, headers=h)
        try:
            with urllib.request.urlopen(req, timeout=300) as r:
                b, st, hd = r.read(), r.status, r.headers
        except urllib.error.HTTPError as e:
            with e:
                b, st, hd = e.read(), e.code, e.headers
        if (hd.get("Content-Type") or "").startswith("application/json"):
            b = json.loads(b.decode("utf-8"))
        return st, hd, b

    def zip_de(self, cuerpo):
        st, hd, b = self.pedir("POST", "/api/exportar", cuerpo)
        self.assertEqual(st, 200, b if isinstance(b, dict) else b[:300])
        self.assertEqual(hd.get("Content-Type"), "application/zip")
        z = zipfile.ZipFile(io.BytesIO(b))
        self.assertIsNone(z.testzip())
        return z, hd

    def revisar_rutas(self, z):
        for n in z.namelist():
            partes = n.split("/")
            self.assertFalse(n.startswith("/") or "\\" in n or ":" in n, n)
            for p in partes:
                self.assertTrue(p and p not in (".", "..") and p == p.strip(" .") and not re.search(r'[<>:"|?*\x00-\x1f]', p), n)
                self.assertLessEqual(len(p), EX.LARGO_NOMBRE, n)
            self.assertLessEqual(len(n), 200, n)
            self.assertTrue(z.getinfo(n).flag_bits & 0x800 or n.isascii(), "nombre en UTF-8 marcado: %s" % n)

    def leeme(self, z, carpeta):
        return z.read(carpeta + "/LEEME.txt").decode("utf-8")


class PruebaZipCarpeta(ConServidor):
    def test_carpeta_sin_navegador_con_comparativo_tesis_y_tesis_ia(self):
        self.sin_navegador()
        ia = self.ia_falsa({"MU": [{"id": "c2", "estado": "lista", "modelo": "Claude Opus", "creada": "2026-12-01T10:00:00"},
                                   {"id": "c1", "estado": "lista", "modelos": ["GPT", "Gemini"], "terminada": "2026-11-20T09:00:00"},
                                   {"id": "c3", "estado": "abierta", "modelo": "Claude"},
                                   {"id": "c4", "estado": "lista", "modelo": "../../x:<y>", "fecha": "2026-12-02"},
                                   {"id": "c5", "estado": "lista", "modelo": "Rota", "fecha": "2026-12-02"},
                                   "basura", {"estado": "lista"}],
                            "NVDA": {"corridas": [{"id": "n1", "estado": "pausada"}]}}, rompe=("c5",))
        tesis = {"mu-prueba": doc("<h1>Mi tesis de MU</h1><script>document.body.innerHTML='mal'</script>"),
                 "nvda-prueba": doc("<h1>NVDA</h1>"), "no-existe": doc("x"), "bbva-prueba": doc("fuera de la carpeta")}
        z, hd = self.zip_de({"tipo": "carpeta", "carpeta": "semis", "comparativo": comparativo(), "tesis": tesis})
        self.assertIn("filename*=UTF-8''Meisterwerk_Semis_%s.zip" % HOY, hd.get("Content-Disposition"))
        esperado = ["Semis/00 Comparativo Semis.xlsx",
                    "Semis/EVIL_X/EVIL_X · Análisis.xlsx",
                    "Semis/_CON/_CON · Análisis.xlsx",
                    "Semis/MU/MU · Análisis.xlsx",
                    "Semis/MU/MU · Mi tesis.html",
                    "Semis/MU/Tesis IA/MU · Tesis IA · GPT + Gemini · 2026-11-20.html",
                    "Semis/MU/Tesis IA/MU · Tesis IA · Claude Opus · 2026-12-01.html",
                    "Semis/MU/Tesis IA/MU · Tesis IA · x__y · 2026-12-02.html",
                    "Semis/MU (2)/MU (2) · Análisis.xlsx",
                    "Semis/MU (2)/Tesis IA/MU (2) · Tesis IA · GPT + Gemini · 2026-11-20.html",
                    "Semis/MU (2)/Tesis IA/MU (2) · Tesis IA · Claude Opus · 2026-12-01.html",
                    "Semis/MU (2)/Tesis IA/MU (2) · Tesis IA · x__y · 2026-12-02.html",
                    "Semis/NVDA/NVDA · Análisis.xlsx",
                    "Semis/NVDA/NVDA · Mi tesis.html",
                    "Semis/LEEME.txt"]
        self.assertEqual(z.namelist(), esperado)
        self.revisar_rutas(z)
        self.assertEqual([n.split("/")[0] for n in z.namelist()], ["Semis"] * len(esperado))
        # el Excel del comparativo es el mismo que da POST /api/comparativo/excel; el del análisis, el de /api/excel/analisis
        st, _, xlsx = self.pedir("POST", "/api/comparativo/excel", comparativo())
        self.assertEqual(st, 200)
        self.assertEqual(self.hojas(z.read("Semis/00 Comparativo Semis.xlsx")), self.hojas(xlsx))
        st, _, xlsx = self.pedir("GET", "/api/excel/analisis/mu-prueba")
        self.assertEqual(self.hojas(z.read("Semis/MU/MU · Análisis.xlsx")), self.hojas(xlsx))
        # Mi tesis en HTML: con la CSP al principio (sin scripts ni red) y el documento tal cual detrás
        mi = z.read("Semis/MU/MU · Mi tesis.html").decode("utf-8")
        self.assertTrue(mi.startswith("<!DOCTYPE html>" + EX.CABEZA))
        self.assertIn("<h1>Mi tesis de MU</h1>", mi)
        self.assertIn("MU · c2", z.read("Semis/MU/Tesis IA/MU · Tesis IA · Claude Opus · 2026-12-01.html").decode("utf-8"))
        txt = self.leeme(z, "Semis")
        for trozo in ("Carpeta: Semis (5 empresas)", "00 Comparativo Semis.xlsx", "PDF no disponible", "ábrelo en tu navegador e imprime a PDF",
                      "MU · Mi tesis", "MU: no se pudo armar la tesis de la IA c5 (se rompió la corrida)", "3 tesis de la IA"):
            self.assertIn(trozo, txt)
        self.assertNotIn("BBVA", txt)
        self.assertNotIn("fuera de la carpeta", "".join(z.read(n).decode("utf-8", "replace") for n in z.namelist() if n.endswith(".html")))
        T = mw._modulo("tesis")                 # el ticker con que la Tesis guarda sus cosas (CON → CON_, ../EVIL:X → EVILX)
        self.assertEqual(set(x[1] for x in ia.llamadas if x[0] == "listar"),
                         {T.ticker_de(a) for a in self.a.values() if a["carpeta"] == "Semis"})
        self.assertIn("MU", set(x[1] for x in ia.llamadas if x[0] == "listar"))
        self.assertNotIn(("documento_html", "MU", "c3"), ia.llamadas)      # la abierta no se pide

    def hojas(self, datos):
        z = zipfile.ZipFile(io.BytesIO(datos))
        return re.findall(r'<sheet [^>]*name="([^"]+)"', z.read("xl/workbook.xml").decode("utf-8"))

    def test_sin_comparativo_ni_tesis_ia_y_lo_que_se_apaga_con_incluir(self):
        self.sin_navegador()
        z, _ = self.zip_de({"tipo": "carpeta", "carpeta": "Semis"})
        self.assertNotIn("Semis/00 Comparativo Semis.xlsx", z.namelist())
        self.assertFalse(any("Tesis IA" in n or "Mi tesis" in n for n in z.namelist()))
        txt = self.leeme(z, "Semis")
        self.assertIn("Comparativo: la app no lo mandó", txt)
        self.assertIn("MU: tiene Mi tesis pero la app no la mandó", txt)     # tesisDoc lleno y sin HTML
        self.ia_falsa({"MU": [{"id": "c1", "estado": "lista", "modelo": "Claude", "fecha": "2026-12-01"}]})
        z, _ = self.zip_de({"tipo": "carpeta", "carpeta": "Semis", "comparativo": comparativo(), "tesis": {"mu-prueba": doc("x")},
                            "incluir": {"analisis": False, "tesis": False, "tesis_ia": False, "comparativo": False}})
        self.assertEqual(z.namelist(), ["Semis/LEEME.txt"])
        z, _ = self.zip_de({"tipo": "carpeta", "carpeta": "Semis", "incluir": {"analisis": False, "tesis": False, "comparativo": False}})
        self.assertEqual(z.namelist(), ["Semis/MU/Tesis IA/MU · Tesis IA · Claude · 2026-12-01.html",
                                        "Semis/MU (2)/Tesis IA/MU (2) · Tesis IA · Claude · 2026-12-01.html", "Semis/LEEME.txt"])

    def test_tesis_ia_ausente_se_omite_sin_avisar(self):
        self.sin_navegador()
        self.poner_ia(None)
        z, _ = self.zip_de({"tipo": "carpeta", "carpeta": "Semis"})
        self.assertFalse(any("Tesis IA/" in n for n in z.namelist()))
        self.assertNotIn("tesis de la IA", self.leeme(z, "Semis").split("Notas:")[-1])
        m = types.ModuleType("tesis_ia")          # un tesis_ia a medias (sin documento_html) también se omite
        m.listar = lambda bib, tk: [{"id": "c1", "estado": "lista"}]
        self.poner_ia(m)
        z, _ = self.zip_de({"tipo": "carpeta", "carpeta": "Semis"})
        self.assertFalse(any("Tesis IA/" in n for n in z.namelist()))

    def test_orden_fijo_y_carpeta_vacia_y_sin_carpeta(self):
        self.sin_navegador()
        uno, _ = self.zip_de({"tipo": "carpeta", "carpeta": "Semis", "tesis": {"nvda-prueba": doc("a"), "mu-prueba": doc("b")}})
        dos, _ = self.zip_de({"tipo": "carpeta", "carpeta": "SEMIS", "tesis": {"mu-prueba": doc("b"), "nvda-prueba": doc("a")}})
        self.assertEqual(uno.namelist(), dos.namelist())
        z, hd = self.zip_de({"tipo": "carpeta", "carpeta": "Vacia"})
        self.assertEqual(z.namelist(), ["Vacia/LEEME.txt"])
        self.assertIn("Carpeta: Vacia (0 empresas)", self.leeme(z, "Vacia"))
        z, hd = self.zip_de({"tipo": "carpeta", "carpeta": ""})
        self.assertEqual(z.namelist(), ["Sin carpeta/AAPL/AAPL · Análisis.xlsx", "Sin carpeta/LEEME.txt"])
        self.assertIn("Meisterwerk_Sin_carpeta_%s.zip" % HOY, hd.get("Content-Disposition"))


class PruebaZipEmpresa(ConServidor):
    def test_empresa_con_su_carpeta_y_mi_tesis(self):
        self.sin_navegador()
        z, hd = self.zip_de({"tipo": "empresa", "id": "mu-prueba", "tesis": {"mu-prueba": doc("<h1>MU</h1>"), "nvda-prueba": doc("no")}})
        self.assertEqual(z.namelist(), ["Semis/MU/MU · Análisis.xlsx", "Semis/MU/MU · Mi tesis.html", "Semis/LEEME.txt"])
        self.assertIn('filename="Meisterwerk_MU_%s.zip"' % HOY, hd.get("Content-Disposition"))
        txt = self.leeme(z, "Semis")
        self.assertIn("Empresa: Micron Technology (MU) · carpeta Semis", txt)
        self.assertNotIn("Comparativo: la app no lo mandó", txt)       # en una empresa, el comparativo es opcional
        z, _ = self.zip_de({"tipo": "empresa", "id": "aapl-prueba"})
        self.assertEqual(z.namelist(), ["Sin carpeta/AAPL/AAPL · Análisis.xlsx", "Sin carpeta/LEEME.txt"])
        z, _ = self.zip_de({"tipo": "empresa", "id": "bbva-prueba", "comparativo": comparativo()})
        self.assertEqual(z.namelist(), ["Bancos/00 Comparativo Bancos.xlsx", "Bancos/BBVA/BBVA · Análisis.xlsx", "Bancos/LEEME.txt"])

    def test_nombres_peligrosos(self):
        self.sin_navegador()
        self.ia_falsa({"*": [{"id": "../../../x", "estado": "lista", "modelo": "..\\..\\CON", "fecha": "2026-12-02"}]})
        z, hd = self.zip_de({"tipo": "empresa", "id": "evil-x-prueba", "tesis": {"evil-x-prueba": doc("x")}})
        self.revisar_rutas(z)
        for n in z.namelist():
            self.assertTrue(n.startswith("Semis/EVIL_X/") or n == "Semis/LEEME.txt", n)
        self.assertIn("Semis/EVIL_X/EVIL_X · Mi tesis.html", z.namelist())
        ia = [n for n in z.namelist() if "/Tesis IA/" in n]
        self.assertEqual(len(ia), 1)
        self.assertEqual(ia[0], "Semis/EVIL_X/Tesis IA/EVIL_X · Tesis IA · _CON · 2026-12-02.html")
        z, _ = self.zip_de({"tipo": "empresa", "id": "con-prueba"})
        self.assertEqual(z.namelist()[0], "Semis/_CON/_CON · Análisis.xlsx")

    def test_pedidos_que_no_sirven(self):
        for cuerpo, st, trozo in (([1], 400, "Falta el pedido"), ({"tipo": "todo"}, 400, "`tipo`"),
                                  ({"tipo": "empresa"}, 400, "Falta `id`"), ({"tipo": "empresa", "id": "no-existe"}, 404, "No existe"),
                                  ({"tipo": "carpeta", "carpeta": "Fantasma"}, 404, "No existe la carpeta"),
                                  ({"tipo": "carpeta", "carpeta": 5}, 400, "texto"),
                                  ({"tipo": "carpeta", "carpeta": "Semis", "incluir": []}, 400, "`incluir`"),
                                  ({"tipo": "carpeta", "carpeta": "Semis", "tesis": ["x"]}, 400, "`tesis`"),
                                  ({"tipo": "carpeta", "carpeta": "Semis", "tesis": {"mu-prueba": 5}}, 400, "HTML"),
                                  ({"tipo": "carpeta", "carpeta": "Semis", "comparativo": "x"}, 400, "`comparativo`"),
                                  ({"tipo": "carpeta", "carpeta": "Semis", "comparativo": {"titulo": "x", "hojas": "no"}}, 400, "El comparativo no sirve")):
            s, _, j = self.pedir("POST", "/api/exportar", cuerpo)
            self.assertEqual((s, j["ok"]), (st, False), cuerpo)
            self.assertIn(trozo, j["error"], cuerpo)
        self.assertEqual(self.pedir("GET", "/api/exportar")[0], 405)
        self.assertEqual(self.pedir("POST", "/api/exportar/otra", {})[0], 404)
        self.assertEqual(self.pedir("POST", "/api/pdf/capacidad", {})[0], 405)
        self.assertEqual(self.pedir("GET", "/api/pdf")[0], 405)
        s, _, j = self.pedir("POST", "/api/exportar", crudo=b"{no es json")
        self.assertEqual(s, 400)

    def test_topes(self):
        self.sin_navegador()
        self.tope("MAX_EMPRESAS", 3)
        s, _, j = self.pedir("POST", "/api/exportar", {"tipo": "carpeta", "carpeta": "Semis"})
        self.assertEqual(s, 400)
        self.assertIn("demasiadas", j["error"])
        self.tope("MAX_EMPRESAS", 200)
        self.tope("MAX_ZIP", 50000)
        s, _, j = self.pedir("POST", "/api/exportar", {"tipo": "carpeta", "carpeta": "Semis"})
        self.assertEqual(s, 413)
        self.assertIn("pasa de", j["error"])
        self.tope("MAX_ZIP", 400 * EX.MB)
        self.tope("MAX_HTML", 1000)
        s, _, j = self.pedir("POST", "/api/exportar", {"tipo": "empresa", "id": "mu-prueba", "tesis": {"mu-prueba": "x" * 2000}})
        self.assertEqual(s, 413)
        s, _, j = self.pedir("POST", "/api/exportar", {"tipo": "empresa", "id": "mu-prueba", "tesis": {"mu-prueba": "ñ" * 600}})
        self.assertEqual(s, 413, "el tope es en bytes UTF-8")
        self.tope("MAX_CUERPO_EXPORTAR", 3000)
        s, _, j = self.pedir("POST", "/api/exportar", {"tipo": "empresa", "id": "mu-prueba", "tesis": {"mu-prueba": "x" * 5000}})
        self.assertEqual(s, 413)
        self.assertIn("demasiado grande", j["error"])
        self.tope("MAX_CUERPO_PDF", 3000)
        s, _, j = self.pedir("POST", "/api/pdf", {"html": "x" * 5000})
        self.assertEqual(s, 413)
        self.tope("MAX_CUERPO_PDF", 40 * EX.MB)
        s, _, j = self.pedir("POST", "/api/pdf", {"html": "x" * 1500})
        self.assertEqual(s, 413)
        self.assertIn("demasiado grande", j["error"])

    def test_protegida_con_la_llave(self):
        mio = "http://127.0.0.1:%d" % self.puerto
        for metodo, ruta, cuerpo in (("POST", "/api/exportar", {"tipo": "empresa", "id": "mu-prueba"}), ("GET", "/api/exportar/resumen?carpeta=Semis", None),
                                     ("POST", "/api/pdf", {"html": "<p>x</p>"}), ("GET", "/api/pdf/capacidad", None)):
            self.assertEqual(self.pedir(metodo, ruta, cuerpo, cab={"Origin": mio})[0], 403, ruta)
            self.assertEqual(self.pedir(metodo, ruta, cuerpo, cab={"Origin": "https://ejemplo.com", "X-MW-Token": self.srv.token})[0], 403, ruta)
        st, _, _ = self.pedir("GET", "/api/pdf/capacidad", cab={"Origin": mio, "X-MW-Token": self.srv.token})
        self.assertEqual(st, 200)
        st, _, _ = self.pedir("POST", "/api/exportar", crudo=b'{"tipo": "empresa", "id": "mu-prueba"}', cab={"Content-Type": "text/plain"})
        self.assertEqual(st, 415)


class PruebaPresupuesto(ConServidor):
    """El tope del .zip se cuenta parte por parte: si no cabe, se para en cuanto se nota (revisión Greptile P2)."""

    def contar(self, modulo, nombre, envolver=None):
        llamadas, viejo = [], getattr(modulo, nombre)

        def f(*a, **k):
            llamadas.append(a)
            return (envolver or viejo)(*a, **k)
        setattr(modulo, nombre, f)
        self.addCleanup(setattr, modulo, nombre, viejo)
        return llamadas

    def temporales(self):
        return set(n for n in os.listdir(tempfile.gettempdir()) if n.startswith(("mw-zip-", "mw-pdf-")))

    def test_excel_para_en_cuanto_no_cabe(self):
        self.sin_navegador()
        excels = self.contar(X, "exportar_analisis")
        self.tope("MAX_ZIP", 150000)                       # cabe un Excel (~100 KB), no dos
        antes = self.temporales()
        st, _, j = self.pedir("POST", "/api/exportar", {"tipo": "carpeta", "carpeta": "Semis"})
        self.assertEqual((st, j["ok"]), (413, False))
        self.assertIn("La descarga pasa de 1 MB", j["error"])
        self.assertEqual(len(excels), 2, "se paró en el segundo Excel, no armó los 5")
        self.assertEqual(self.temporales() - antes, set())

    def test_pdf_para_en_cuanto_no_cabe_y_no_convierte_todo(self):
        ia = self.ia_falsa({"MU": [{"id": "c%02d" % i, "estado": "lista", "modelo": "M%d" % i, "fecha": "2026-12-01"} for i in range(20)]})
        nav = {"nombre": "Falso", "ruta": "no-se-usa"}
        viejo = EX.buscar_navegador
        EX.buscar_navegador = lambda: nav
        self.addCleanup(setattr, EX, "buscar_navegador", viejo)
        pdfs = self.contar(EX, "_imprimir", lambda n, datos, tiempo=None: b"%PDF-1.4 " + b"x" * 60000)
        self.tope("MAX_ZIP", 100000)                       # cabe un PDF (~60 KB), no dos
        st, _, j = self.pedir("POST", "/api/exportar", {"tipo": "carpeta", "carpeta": "Semis",
                                                        "incluir": {"analisis": False, "tesis": False, "comparativo": False}})
        self.assertEqual(st, 413)
        self.assertIn("pasa de", j["error"])
        pedidos = [x for x in ia.llamadas if x[0] == "documento_html"]
        self.assertLessEqual(len(pdfs), EX.VENTANA_PDF + 2, "son 40 documentos: solo se convierten los de la ventana")
        self.assertLessEqual(len(pedidos), EX.VENTANA_PDF + 2)
        # y sin tope, los 40 salen en PDF, en orden
        self.tope("MAX_ZIP", 400 * EX.MB)
        del pdfs[:]
        z, _ = self.zip_de({"tipo": "carpeta", "carpeta": "Semis", "incluir": {"analisis": False, "tesis": False, "comparativo": False}})
        ia_pdf = [n for n in z.namelist() if "/Tesis IA/" in n]
        self.assertEqual(len(ia_pdf), 40)
        self.assertEqual(len(pdfs), 40)
        self.assertTrue(all(n.endswith(".pdf") for n in ia_pdf))
        self.assertEqual(ia_pdf[:2], ["Semis/MU/Tesis IA/MU · Tesis IA · M0 · 2026-12-01.pdf",
                                      "Semis/MU/Tesis IA/MU · Tesis IA · M1 · 2026-12-01.pdf"])

    def test_lo_que_mando_la_app_ya_no_cabe_ni_empieza(self):
        self.sin_navegador()
        excels = self.contar(X, "exportar_analisis")
        self.tope("MAX_ZIP", 1000)
        st, _, j = self.pedir("POST", "/api/exportar", {"tipo": "empresa", "id": "mu-prueba", "tesis": {"mu-prueba": doc("x" * 2000)}})
        self.assertEqual(st, 413)
        self.assertEqual(excels, [], "no se armó nada")

    def test_un_zip_grande_va_a_disco_y_se_borra(self):
        self.sin_navegador()
        self.tope("ZIP_EN_MEMORIA", 10000)                 # pasa a un archivo temporal casi de inmediato
        antes = self.temporales()
        z, _ = self.zip_de({"tipo": "carpeta", "carpeta": "Semis", "tesis": {"mu-prueba": doc("<h1>MU</h1>")}})
        self.assertEqual(len([n for n in z.namelist() if n.endswith("Análisis.xlsx")]), 5)
        self.assertIn("Semis/MU/MU · Mi tesis.html", z.namelist())
        time.sleep(0.2)
        self.assertEqual(self.temporales() - antes, set(), "el .zip temporal se borra al terminar de mandarlo")


class PruebaResumen(ConServidor):
    def test_resumen_de_carpeta_y_de_empresa(self):
        self.ia_falsa({"MU": [{"id": "c1", "estado": "lista", "modelo": "Claude", "fecha": "2026-12-01"}, {"id": "c2", "estado": "abierta"}]})
        st, _, j = self.pedir("GET", "/api/exportar/resumen?carpeta=semis")
        self.assertEqual(st, 200)
        self.assertEqual((j["tipo"], j["carpeta"]), ("carpeta", "Semis"))
        self.assertEqual(j["conteos"], {"empresas": 5, "analisis": 5, "mi_tesis": 1, "tesis_ia": 2})
        self.assertEqual([(e["ticker"], e["mi_tesis"], e["tesis_ia"]) for e in j["empresas"]],
                         [("../EVIL:X", False, 0), ("CON", False, 0), ("MU", True, 1), ("MU", False, 1), ("NVDA", False, 0)])
        self.assertEqual(j["empresas"][2]["tesis_ia_lista"], [{"id": "c1", "modelo": "Claude", "fecha": "2026-12-01"}])
        self.assertEqual(j["nombre_zip"], "Meisterwerk_Semis_%s.zip" % HOY)
        self.assertTrue(j["tesis_ia_disponible"])
        self.assertEqual((j["pdf"], j["navegador"]), (NAV is not None, NAV and NAV["nombre"]))
        st, _, j = self.pedir("GET", "/api/exportar/resumen?id=bbva-prueba")
        self.assertEqual((st, j["tipo"], j["carpeta"], j["conteos"]["empresas"], j["nombre_zip"]),
                         (200, "empresa", "Bancos", 1, "Meisterwerk_BBVA_%s.zip" % HOY))
        self.poner_ia(None)
        self.sin_navegador()
        st, _, j = self.pedir("GET", "/api/exportar/resumen?carpeta=")
        self.assertEqual((j["carpeta"], j["conteos"]["empresas"], j["tesis_ia_disponible"], j["pdf"], j["navegador"]), ("", 1, False, False, None))
        for q, st_ in (("", 400), ("?carpeta=Fantasma", 404), ("?id=no-existe", 404), ("?id=", 400)):
            self.assertEqual(self.pedir("GET", "/api/exportar/resumen" + q)[0], st_, q)

    def test_una_tesis_ia_que_falla_al_listar_no_tumba_nada(self):
        m = types.ModuleType("tesis_ia")

        def listar(bib, tk):
            raise RuntimeError("índice dañado")
        m.listar, m.documento_html = listar, lambda bib, tk, c: ""
        self.poner_ia(m)
        st, _, j = self.pedir("GET", "/api/exportar/resumen?id=mu-prueba")
        self.assertEqual((st, j["conteos"]["tesis_ia"]), (200, 0))
        self.assertIn("índice dañado", " ".join(j["avisos"]))
        self.sin_navegador()
        z, _ = self.zip_de({"tipo": "empresa", "id": "mu-prueba"})
        self.assertIn("No pude leer las tesis de la IA: índice dañado", self.leeme(z, "Semis"))


class PruebaPDFSinNavegador(ConServidor):
    def test_501_y_capacidad(self):
        self.sin_navegador()
        st, _, j = self.pedir("POST", "/api/pdf", {"html": doc("<p>Hola</p>"), "nombre": "Mi tesis"})
        self.assertEqual((st, j["ok"], j["sin_navegador"]), (501, False, True))
        self.assertIn("Guardar como PDF", j["error"])
        st, _, j = self.pedir("GET", "/api/pdf/capacidad")
        self.assertEqual((st, j), (200, {"ok": True, "pdf": False, "navegador": None}))
        for cuerpo in ({"html": ""}, {"html": 5}, {}, {"nombre": "x"}):
            st, _, j = self.pedir("POST", "/api/pdf", cuerpo)
            self.assertEqual(st, 400, cuerpo)
            self.assertIn("Falta `html`", j["error"])

    def test_buscar_navegador_por_sistema_y_a_mano(self):
        nombres = [n for n, _ in EX.candidatos()]
        if os.name == "nt":
            self.assertEqual(list(dict.fromkeys(nombres)), ["Microsoft Edge", "Google Chrome", "Chromium", "Brave"])
            self.assertTrue(all(r.lower().endswith(".exe") for _, r in EX.candidatos()))
        os.environ["MEISTERWERK_SIN_PDF"] = "1"
        try:
            self.assertIsNone(EX.buscar_navegador())
        finally:
            del os.environ["MEISTERWERK_SIN_PDF"]
        os.environ["MEISTERWERK_NAVEGADOR"] = os.path.join(self.d, "no-existe.exe")
        try:
            self.assertIsNone(EX.buscar_navegador())
            os.environ["MEISTERWERK_NAVEGADOR"] = sys.executable
            self.assertEqual(EX.buscar_navegador(), {"nombre": "Navegador elegido", "ruta": sys.executable})
        finally:
            del os.environ["MEISTERWERK_NAVEGADOR"]

    def falso(self, modo):
        """Un «navegador» de mentira (Python): `modo` = dormir (y deja un nieto dormido), basura o enorme."""
        guion = os.path.join(self.d, "navegador_falso.py")
        pids = os.path.join(self.d, "pids.txt")
        with open(guion, "w", encoding="utf-8") as f:
            f.write("import os, subprocess, sys, time\n"
                    "modo, pids = sys.argv[1], sys.argv[2]\n"
                    "salida = [a.split('=', 1)[1] for a in sys.argv if a.startswith('--print-to-pdf=')][0]\n"
                    "if modo == 'dormir':\n"
                    "    hijo = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'])\n"
                    "    open(pids, 'w').write('%d %d' % (os.getpid(), hijo.pid))\n"
                    "    time.sleep(120)\n"
                    "elif modo == 'basura':\n"
                    "    open(salida, 'wb').write(b'<html>no soy un PDF</html>')\n"
                    "elif modo == 'enorme':\n"
                    "    open(salida, 'wb').write(b'%PDF-1.4 ' + b'x' * 5000)\n")
        return {"nombre": "Falso", "ruta": sys.executable, "prefijo": ["-I", guion, modo, pids]}, pids

    def vivo(self, pid):
        if os.name == "nt":
            r = subprocess.run(["tasklist", "/FI", "PID eq %d" % pid, "/NH"], capture_output=True, text=True, timeout=30)
            return str(pid) in r.stdout
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False

    def test_tiempo_agotado_mata_el_arbol_y_borra_lo_temporal(self):
        nav, pids = self.falso("dormir")
        antes = set(n for n in os.listdir(tempfile.gettempdir()) if n.startswith("mw-pdf-"))
        t = time.monotonic()
        with self.assertRaises(EX.ErrorPDF) as cm:
            EX._imprimir(nav, b"<p>x</p>", tiempo=5)
        self.assertTrue(cm.exception.tiempo_agotado)
        self.assertLess(time.monotonic() - t, 30)
        with open(pids) as f:
            padre, hijo = (int(x) for x in f.read().split())
        fin = time.monotonic() + 10
        while (self.vivo(padre) or self.vivo(hijo)) and time.monotonic() < fin:
            time.sleep(0.3)
        self.assertFalse(self.vivo(padre), "el navegador sigue vivo")
        self.assertFalse(self.vivo(hijo), "un proceso que abrió el navegador sigue vivo")
        despues = set(n for n in os.listdir(tempfile.gettempdir()) if n.startswith("mw-pdf-"))
        self.assertEqual(despues - antes, set(), "quedó una carpeta temporal")

    def test_salida_que_no_es_pdf_o_muy_grande(self):
        nav, _ = self.falso("basura")
        with self.assertRaises(EX.ErrorPDF) as cm:
            EX._imprimir(nav, b"<p>x</p>", tiempo=30)
        self.assertIn("no es un PDF", cm.exception.mensaje)
        nav, _ = self.falso("enorme")
        self.tope("MAX_PDF", 1000)
        with self.assertRaises(EX.ErrorPDF) as cm:
            EX._imprimir(nav, b"<p>x</p>", tiempo=30)
        self.assertIn("demasiado grande", cm.exception.mensaje)
        # en el .zip, lo que el navegador no pudo convertir va en HTML con su nota (y no se insiste sin fin)
        nav, _ = self.falso("basura")
        viejo = EX.buscar_navegador
        EX.buscar_navegador = lambda: nav
        self.addCleanup(setattr, EX, "buscar_navegador", viejo)
        z, _ = self.zip_de({"tipo": "empresa", "id": "mu-prueba", "tesis": {"mu-prueba": doc("<h1>x</h1>")}, "incluir": {"analisis": False}})
        self.assertEqual(z.namelist(), ["Semis/MU/MU · Mi tesis.html", "Semis/LEEME.txt"])
        self.assertIn("MU · Mi tesis: PDF no disponible (Lo que hizo el navegador no es un PDF.): se incluyó el HTML; ábrelo e imprime a PDF.",
                      self.leeme(z, "Semis"))


# ---------------------------------------------------------------------------
# C) Con un navegador de verdad (Edge, Chrome, Chromium o Brave)
# ---------------------------------------------------------------------------
class _Contador(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.server.pedidos.append(self.path)
        cuerpo = b"body{background:#f00}" if self.path.endswith(".css") else b"x"
        self.send_response(200)
        self.send_header("Content-Length", str(len(cuerpo)))
        self.end_headers()
        self.wfile.write(cuerpo)

    do_POST = do_GET

    def log_message(self, *a):
        pass


@unittest.skipUnless(NAV, "no hay Edge, Chrome, Chromium ni Brave en esta computadora")
class PruebaPDFReal(ConServidor):
    def test_pdf_por_http_respeta_el_tamano_de_pagina(self):
        for pagina, medida in (("letter", (612, 792)), ("A4", (595, 842))):
            st, hd, b = self.pedir("POST", "/api/pdf", {"html": doc("<h1>Mi tesis · Análisis ñ</h1><p>Texto.</p>", pagina), "nombre": "MU · Mi tesis.pdf"})
            self.assertEqual((st, hd.get("Content-Type")), (200, "application/pdf"), b if isinstance(b, dict) else "")
            self.assertTrue(b.startswith(b"%PDF"))
            self.assertEqual(caja(b), medida, pagina)
            self.assertEqual(paginas(b), 1)
            self.assertIn("filename*=UTF-8''MU%20%C2%B7%20Mi%20tesis.pdf", hd.get("Content-Disposition"))
        st, _, j = self.pedir("GET", "/api/pdf/capacidad")
        self.assertEqual(j, {"ok": True, "pdf": True, "navegador": NAV["nombre"]})

    def test_los_scripts_no_corren(self):
        control = EX.html_a_pdf(doc("<p>uno</p>" + "<div style='page-break-before:always'>otra</div>" * 3))
        self.assertEqual(paginas(control), 4, "el conteo de páginas funciona")
        guion = ("<p>ORIGINAL</p><script>for (var i = 0; i < 6; i++) { var d = document.createElement('div');"
                 " d.style.pageBreakBefore = 'always'; d.textContent = 'script ' + i; document.body.appendChild(d); }</script>")
        pdf = EX.html_a_pdf(doc(guion))
        self.assertEqual(paginas(pdf), 1, "si el script hubiera corrido serían 7 páginas")
        pdf = EX.html_a_pdf(doc("<p>x</p><img src='x' onerror=\"document.body.innerHTML=Array(9).join('<div style=page-break-before:always>z</div>')\">"))
        self.assertEqual(paginas(pdf), 1)

    def test_sin_red_y_sin_colgarse(self):
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Contador)
        srv.pedidos = []
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        p = srv.server_address[1]
        urllib.request.urlopen("http://127.0.0.1:%d/control" % p, timeout=10).read()
        self.assertEqual(srv.pedidos, ["/control"], "el contador funciona")
        srv.pedidos.clear()
        trampa = ("<p>texto</p><img src='http://example.com/x.png'><img src='http://127.0.0.1:{p}/a.png'>"
                  "<link rel='stylesheet' href='http://localhost:{p}/b.css'><iframe src='http://127.0.0.1:{p}/c'></iframe>"
                  "<div style=\"background:url('http://127.0.0.1:{p}/d.png')\">fondo</div>"
                  "<script>fetch('http://127.0.0.1:{p}/e'); new Image().src = 'http://127.0.0.1:{p}/f';</script>").format(p=p)
        t = time.monotonic()
        pdf = EX.html_a_pdf(doc(trampa))                                     # con la CSP
        self.assertTrue(pdf.startswith(b"%PDF"))
        # sin la CSP: solo las banderas del navegador (nombres → NOTFOUND, todo a un proxy muerto, 127.0.0.1 incluido)
        crudo = EX._imprimir(NAV, doc(trampa).encode("utf-8"), tiempo=60)
        self.assertTrue(crudo.startswith(b"%PDF"))
        self.assertLess(time.monotonic() - t, 50, "no se cuelga esperando la red")
        time.sleep(0.5)
        self.assertEqual(srv.pedidos, [], "el navegador no debe pedir nada a la red")

    def test_meta_refresh_se_quita_y_el_pdf_sale(self):
        secreto = os.path.join(self.d, "secreto.txt")
        with open(secreto, "w") as f:
            f.write("SECRETO")
        url = "file:///" + secreto.replace("\\", "/").lstrip("/")
        pdf = EX.html_a_pdf(doc("<p>Hola</p>", cabeza='<meta http-equiv="refresh" content="0;url=%s">' % url))
        self.assertTrue(pdf.startswith(b"%PDF"))
        self.assertEqual(paginas(pdf), 1)

    def test_zip_con_pdf_de_verdad(self):
        self.ia_falsa({"MU": [{"id": "c1", "estado": "lista", "modelo": "Claude", "fecha": "2026-12-01"},
                              {"id": "c2", "estado": "lista", "modelo": "GPT", "fecha": "2026-12-02"}]})
        z, _ = self.zip_de({"tipo": "carpeta", "carpeta": "Semis", "comparativo": comparativo(),
                            "tesis": {"mu-prueba": doc("<h1>Mi tesis de MU</h1>"), "nvda-prueba": doc("<h1>NVDA</h1>", "A4")}})
        nombres = z.namelist()
        for n in ("Semis/MU/MU · Mi tesis.pdf", "Semis/NVDA/NVDA · Mi tesis.pdf",
                  "Semis/MU/Tesis IA/MU · Tesis IA · Claude · 2026-12-01.pdf", "Semis/MU/Tesis IA/MU · Tesis IA · GPT · 2026-12-02.pdf"):
            self.assertIn(n, nombres)
            self.assertTrue(z.read(n).startswith(b"%PDF"), n)
        self.assertEqual(caja(z.read("Semis/NVDA/NVDA · Mi tesis.pdf")), (595, 842))
        self.assertFalse(any(n.endswith(".html") for n in nombres))
        txt = self.leeme(z, "Semis")
        self.assertIn("Los PDF los hizo %s" % NAV["nombre"], txt)
        self.assertNotIn("PDF no disponible", txt)


if __name__ == "__main__":
    unittest.main(verbosity=1)
