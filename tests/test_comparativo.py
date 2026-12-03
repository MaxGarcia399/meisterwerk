# -*- coding: utf-8 -*-
"""Pruebas del comparativo v1 (src/CONTRATO_comparativo_v1.md): el Excel «análisis de mercado» (POST /api/comparativo/excel)
y lo que se guarda del comparativo (GET/PUT /api/tableros y /api/comparativos) en el .config.json de la biblioteca de
cada perfil, y cómo viaja al compartir un perfil o al crear uno trayendo la configuración de otro.

Todo corre SIN red, sobre bibliotecas temporales y en puertos al azar (nunca el 8765). Los datos son inventados.

    MW_SIN_RED=1 python -I test_comparativo.py
"""
import copy
import html
import io
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
import zipfile

os.environ.setdefault("MW_SIN_RED", "1")
AQUI = os.path.dirname(os.path.abspath(__file__))
APP = os.path.normpath(os.path.join(AQUI, "..", "app"))
REVISOR = os.path.normpath(os.path.join(AQUI, "..", "..", "src", "revisar_excel_v1.py"))   # solo en la copia de desarrollo
sys.dont_write_bytecode = True
sys.path.insert(0, APP)
import excel_export as X  # noqa: E402
import mw  # noqa: E402
import openpyxl  # noqa: E402  (el de _vendor: excel_export lo puso al frente)
import perfiles as PERF  # noqa: E402

B = mw.Biblioteca
NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
RID = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
PELIGROSOS = ["=1+1", "+SUM(A1:A2)", "-2+3", "@HOY()", '=HYPERLINK("https://ejemplo.com","clic")', "=cmd|' /C calc'!A0", "#N/A", "#DIV/0!"]


def ejemplo():
    """El JSON que manda la app (como en el contrato), con un poco de todo: puntajes, nulos, pie, resaltadas y cada tipo."""
    return {"titulo": "Semiconductores", "subtitulo": "3 empresas · últimos 12 meses · 2-dic-2026",
            "hojas": [
                {"nombre": "Resumen", "nota": "Puntaje 1–10 contra el grupo por área (últimos 12 meses).",
                 "columnas": [{"t": "Empresa", "tipo": "texto"}, {"t": "Profitability", "tipo": "puntaje"}, {"t": "Liquidity", "tipo": "puntaje"},
                              {"t": "Margins", "tipo": "puntaje"}, {"t": "Total", "tipo": "puntaje"}],
                 "filas": [["NVDA", 10, 9.2, None, 9.6], ["MU", 6.5, 5, 7.25, 6.25], ["AAA", 1, 3.3, 4.9, 3.07]],
                 "pie": [["Mediana", 6.5, 5, 6.08, 6.25]], "resaltar": ["MU", "nvda"]},
                {"nombre": "Margins",
                 "columnas": [{"t": "Empresa", "tipo": "texto"}, {"t": "Gross margin", "tipo": "pct"}, {"t": "Gross margin · puntaje", "tipo": "puntaje"},
                              {"t": "P / FCF", "tipo": "x"}, {"t": "Inventory days", "tipo": "dias"}, {"t": "Revenue", "tipo": "num"}],
                 "filas": [["NVDA", 0.253, 10, 41.5, 93, 130497], ["MU", -0.051, 1, None, 150.4, 25111], ["AAA", 0.4, 5.5, 12.3, None, None]]},
                {"nombre": "Revenue growth por año", "columnas": [{"t": "Empresa"}, {"t": 2023, "tipo": "pct"}, {"t": "2024", "tipo": "pct"}],
                 "filas": [["NVDA", 1.26, 1.14], ["MU", -0.49, 0.62], ["AAA", None, 0.1]]}]}


def chica(nombre="Hoja", columnas=1, filas=1, pie=0):
    return {"nombre": nombre, "columnas": [{"t": "Empresa"}] + [{"t": "C%d" % j, "tipo": "pct"} for j in range(columnas - 1)],
            "filas": [["E%d" % i] + [0.1] * (columnas - 1) for i in range(filas)], "pie": [["P%d" % i] + [0.2] * (columnas - 1) for i in range(pie)]}


def libro_zip(datos):
    """Leído con zipfile, sin openpyxl: (nombres de hojas en orden, {nombre: XML de la hoja}, textos compartidos)."""
    z = zipfile.ZipFile(io.BytesIO(datos))
    assert z.testzip() is None
    rels = {r.get("Id"): r.get("Target") for r in ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))}
    hojas = [(s.get("name"), rels[s.get(RID)]) for s in ET.fromstring(z.read("xl/workbook.xml")).find(NS + "sheets")]
    ruta = lambda t: t.lstrip("/") if t.lstrip("/").startswith("xl/") else "xl/" + t.lstrip("/")
    xml = {n: z.read(ruta(t)).decode("utf-8") for n, t in hojas}
    textos = []
    if "xl/sharedStrings.xml" in z.namelist():
        textos = ["".join(t.text or "" for t in si.iter(NS + "t")) for si in ET.fromstring(z.read("xl/sharedStrings.xml")).findall(NS + "si")]
    return [n for n, _ in hojas], xml, textos


def celda_xml(xml, textos, ref):
    """(tipo, valor) de una celda en el XML de su hoja («texto», «n», «e»…); None si no existe. Con fórmula: (tipo, XML, «FÓRMULA»)."""
    m = re.search(r'<c r="%s"(?P<a>[^>]*?)(?:/>|>(?P<c>.*?)</c>)' % ref, xml, re.S)
    if not m:
        return None
    t = re.search(r'\bt="([^"]+)"', m.group("a"))
    t, cont = (t.group(1) if t else "n"), m.group("c") or ""
    if "<f" in cont:
        return t, cont, "FÓRMULA"
    v = re.search(r"<v>(.*?)</v>", cont, re.S)
    if t == "s":                                   # texto compartido o en línea: para Excel los dos son TEXTO
        return "texto", textos[int(v.group(1))]
    if t == "inlineStr":
        return "texto", html.unescape("".join(re.findall(r"<t[^>]*>(.*?)</t>", cont, re.S)))
    return t, v.group(1) if v else None


def abrir(datos):
    return openpyxl.load_workbook(io.BytesIO(datos))


def color(cel_color):
    return (cel_color.rgb or "")[-6:].upper() if cel_color is not None and isinstance(cel_color.rgb, str) else ""


# ---------------------------------------------------------------------------
# A) El Excel, sin servidor
# ---------------------------------------------------------------------------
class PruebaExcel(unittest.TestCase):
    def test_libro_valido_con_sus_hojas_y_celdas(self):
        datos = X.exportar_mercado(ejemplo())
        nombres, xml, textos = libro_zip(datos)
        self.assertEqual(nombres, ["Portada", "Resumen", "Margins", "Revenue growth por año"])
        for n, x in xml.items():
            self.assertIsNone(re.search(r"<f[\s>]", x), "la hoja «%s» no debe llevar fórmulas" % n)
        self.assertEqual(celda_xml(xml["Resumen"], textos, "B6"), ("texto", "NVDA"))
        self.assertEqual(celda_xml(xml["Resumen"], textos, "C6"), ("n", "10"))
        self.assertEqual(celda_xml(xml["Resumen"], textos, "E6"), ("texto", "–"), "null = celda con «–»")
        self.assertEqual(celda_xml(xml["Margins"], textos, "C7"), ("n", "-0.051"))
        wb = abrir(datos)
        self.assertEqual(wb.active.title, "Portada", "abre en la portada")
        R = wb["Resumen"]
        self.assertEqual([R.cell(5, c).value for c in range(2, 7)], ["EMPRESA", "PROFITABILITY", "LIQUIDITY", "MARGINS", "TOTAL"])
        self.assertEqual([[R.cell(r, c).value for c in range(2, 7)] for r in range(6, 10)],
                         [["NVDA", 10, 9.2, "–", 9.6], ["MU", 6.5, 5, 7.25, 6.25], ["AAA", 1, 3.3, 4.9, 3.07], ["Mediana", 6.5, 5, 6.08, 6.25]])
        self.assertEqual(R["C6"].number_format, "0.0")
        self.assertEqual(R["B4"].value, "RESUMEN")
        self.assertIn("Puntaje 1–10", " ".join(str(R.cell(4, c).value or "") for c in range(3, 12)))
        # puntaje con el color de la app: verde 8 o más, ámbar de 5 a 8, rojo menos de 5
        self.assertEqual([color(R[c].font.color) for c in ("C6", "C7", "C8", "D7", "E8")], [X.C["good"], X.C["warn"], X.C["bad"], X.C["warn"], X.C["bad"]])
        # resaltadas: las de `resaltar` (sin importar mayúsculas), y solo esas
        self.assertEqual([color(R["B%d" % r].fill.fgColor) for r in (6, 7, 8)], [X.C["sel"], X.C["sel"], X.C["panel"]])
        self.assertEqual(color(R["B9"].fill.fgColor), X.C["head"], "el pie va como renglón de total")
        self.assertEqual((R.freeze_panes, R.auto_filter.ref), ("C6", "B5:F8"))
        M = wb["Margins"]
        self.assertEqual([M.cell(6, c).value for c in range(2, 8)], ["NVDA", 0.253, 10, 41.5, 93, 130497])
        self.assertEqual([M.cell(6, c).number_format for c in range(3, 8)], [X.FMT["pct"], "0.0", X.FMT["x"], X.FMT["dias"], X.FMT["num"]])
        self.assertEqual((M["E7"].value, M["F8"].value, M["G8"].value), ("–", "–", "–"))
        A = wb["Revenue growth por año"]
        self.assertEqual([A.cell(5, c).value for c in range(2, 5)], ["EMPRESA", "2023", "2024"])
        P = wb["Portada"]
        todo = [str(c.value) for fila in P.iter_rows() for c in fila if c.value is not None]
        self.assertIn("Semiconductores", todo)
        self.assertIn("3 empresas · últimos 12 meses · 2-dic-2026", todo)
        saltos = {c.hyperlink.location for fila in P.iter_rows() for c in fila if c.hyperlink is not None}
        self.assertEqual(saltos, {"'Resumen'!A1", "'Margins'!A1", "'Revenue growth por año'!A1"}, "qué es cada hoja, con su salto")
        self.assertIn("Puntaje 1–10 contra el grupo por área (últimos 12 meses).", todo)
        self.assertIn("Columnas: Gross margin, Gross margin · puntaje, P / FCF, Inventory days, Revenue", todo)
        for ws in wb.worksheets[1:]:
            self.assertTrue(any(c.hyperlink is not None and c.hyperlink.location == "'Portada'!A1" for c in ws[1]), ws.title)

    def test_un_texto_que_parece_formula_sigue_siendo_texto(self):
        d = {"titulo": "=Titulo", "subtitulo": "+sub", "hojas": [
            {"nombre": "=Hoja", "nota": "=nota", "columnas": [{"t": "=Empresa"}, {"t": "Nota", "tipo": "texto"}, {"t": "-x", "tipo": "pct"}],
             "filas": [[p, p, 0.1] for p in PELIGROSOS], "pie": [["=pie", "@pie", None]], "resaltar": ["=1+1"]}]}
        datos = X.exportar_mercado(d)
        nombres, xml, textos = libro_zip(datos)
        self.assertEqual(nombres, ["Portada", "=Hoja"])
        for n, x in xml.items():
            self.assertIsNone(re.search(r"<f[\s>]", x), n)
        for i, p in enumerate(PELIGROSOS):
            for col in "BC":
                self.assertEqual(celda_xml(xml["=Hoja"], textos, "%s%d" % (col, 6 + i)), ("texto", p), "%s se guarda como texto" % p)
        wb = abrir(datos)
        ws = wb["=Hoja"]
        for i, p in enumerate(PELIGROSOS):
            cel = ws["C%d" % (6 + i)]
            self.assertEqual((cel.value, cel.data_type), (p, "s"))
            self.assertEqual(bool(cel.quotePrefix), p[0] in "=+-@", "Excel lo deja como texto aunque se edite: %s" % p)
        self.assertEqual((ws["B5"].value, ws["B5"].data_type, ws["B12"].data_type, ws["C14"].value), ("=EMPRESA", "s", "s", "@pie"))
        self.assertEqual(color(ws["B6"].fill.fgColor), X.C["sel"], "«resaltar» compara el texto tal cual")

    def test_json_invalido_con_mensaje_claro(self):
        for entrada in (None, [], "Semiconductores", 5):
            self.assertRaisesRegex(X.DatosInvalidos, "Falta el contenido del Excel", X.exportar_mercado, entrada)
        H = lambda d: d["hojas"][0]
        casos = [                       # (lo que se le cambia al ejemplo, lo que dice el mensaje)
            (lambda d: d.pop("titulo"), "Falta el título"),
            (lambda d: d.update(titulo="x" * 81), "muy largo"),
            (lambda d: d.update(titulo=["x"]), "debe ser texto"),
            (lambda d: d.update(subtitulo={"a": 1}), "subtítulo"),
            (lambda d: d.update(hojas=[]), "al menos una hoja"),
            (lambda d: d.update(hojas="Resumen"), "al menos una hoja"),
            (lambda d: d["hojas"].append("otra"), "La hoja 4 no es un objeto"),
            (lambda d: H(d).pop("nombre"), "La hoja 1 no tiene nombre"),
            (lambda d: H(d).update(nombre="x" * 32), "hasta 31"),
            (lambda d: H(d).update(nombre="a\nb"), "caracteres de control"),
            (lambda d: H(d).update(nombre="'x"), "apóstrofo"),
            (lambda d: H(d).update(nombre="history"), "reservado"),
            (lambda d: H(d).update(nombre="MARGINS"), "Hay dos hojas que se llaman «Margins»"),
            (lambda d: H(d).update(nombre="portada"), "portada"),
            (lambda d: H(d).update(nota=5), "nota"),
            (lambda d: H(d).update(nota="n" * 501), "máximo 500"),
            (lambda d: H(d).update(columnas=[]), "necesita `columnas`"),
            (lambda d: H(d).update(columnas="Empresa"), "necesita `columnas`"),
            (lambda d: H(d)["columnas"].__setitem__(1, "Profitability"), "La columna 2 de la hoja «Resumen» no es un objeto"),
            (lambda d: H(d)["columnas"][1].pop("t"), "título (`t`) de la columna 2"),
            (lambda d: H(d)["columnas"][1].update(t="t" * 81), "máximo 80"),
            (lambda d: H(d)["columnas"][1].update(tipo="moneda"), "tipo que no conozco («moneda»)"),
            (lambda d: H(d)["columnas"][1].update(tipo=["pct"]), "tipo que no conozco"),
            (lambda d: H(d).pop("filas"), "`filas` de la hoja «Resumen» debe ser una lista"),
            (lambda d: H(d).update(filas={"NVDA": 1}), "debe ser una lista"),
            (lambda d: H(d)["filas"].append(["X", 1, 2]), "La fila 4 de `filas` en la hoja «Resumen» debe ser una lista de 5 valores"),
            (lambda d: H(d)["filas"].append("X"), "La fila 4"),
            (lambda d: H(d)["filas"][0].__setitem__(1, "diez"), "columna «Profitability»: debe ser un número o null (llegó «diez»)"),
            (lambda d: H(d)["filas"][0].__setitem__(1, 11), "el puntaje va de 0 a 10"),
            (lambda d: H(d)["filas"][0].__setitem__(1, -1), "el puntaje va de 0 a 10"),
            (lambda d: H(d)["filas"][0].__setitem__(1, True), "número o null (llegó true)"),
            (lambda d: H(d)["filas"][0].__setitem__(1, 10 ** 400), "número o null"),
            (lambda d: H(d)["filas"][0].__setitem__(0, ["NVDA"]), "debe ser texto, número o null"),
            (lambda d: H(d)["filas"][0].__setitem__(0, "x" * 301), "el texto es muy largo"),
            (lambda d: H(d).update(pie="Mediana"), "`pie` de la hoja «Resumen» debe ser una lista"),
            (lambda d: H(d)["pie"][0].__setitem__(2, "alto"), "fila 1 de `pie`"),
            (lambda d: H(d).update(resaltar="MU"), "`resaltar`"),
            (lambda d: H(d).update(resaltar=[{"tk": "MU"}]), "`resaltar`"),
        ]
        for c in ("[", "]", ":", "*", "?", "/", "\\"):
            casos.append((lambda d, c=c: H(d).update(nombre="a%sb" % c), "no puede llevar"))
        for f, trozo in casos:
            d = ejemplo()
            f(d)
            with self.assertRaises(X.DatosInvalidos, msg=trozo) as e:
                X.exportar_mercado(d)
            self.assertIn(trozo, str(e.exception))
        self.assertTrue(X.exportar_mercado(ejemplo()).startswith(b"PK"), "el ejemplo tal cual sí sirve")

    def test_limites(self):
        ok = lambda d: self.assertTrue(X.exportar_mercado(d).startswith(b"PK"))
        mal = lambda d, trozo: self.assertRaisesRegex(X.DatosInvalidos, trozo, X.exportar_mercado, d)
        veinte = {"titulo": "T", "hojas": [chica("H%d" % i) for i in range(20)]}
        ok(veinte)
        self.assertEqual(len(libro_zip(X.exportar_mercado(veinte))[0]), 21, "20 hojas + la portada")
        mal({"titulo": "T", "hojas": [chica("H%d" % i) for i in range(21)]}, "demasiadas hojas: 21")
        ok({"titulo": "T", "hojas": [chica(filas=200, pie=20)]})
        mal({"titulo": "T", "hojas": [chica(filas=201)]}, "demasiadas filas en `filas`: 201")
        mal({"titulo": "T", "hojas": [chica(pie=21)]}, "demasiadas filas en `pie`: 21")
        ok({"titulo": "T", "hojas": [chica(columnas=40)]})
        mal({"titulo": "T", "hojas": [chica(columnas=41)]}, "demasiadas columnas: 41")
        ok({"titulo": "t" * 80, "subtitulo": "s" * 200, "hojas": [chica("n" * 31)]})
        mal({"titulo": "T", "hojas": [chica("n" * 32)]}, "hasta 31")

    def test_hoja_vacia_y_columna_sola(self):
        wb = abrir(X.exportar_mercado({"titulo": "Bancos", "hojas": [chica("Vacía", columnas=3, filas=0), chica("Una", columnas=1, filas=2)]}))
        self.assertEqual((wb["Vacía"]["B6"].value, wb["Vacía"].auto_filter.ref), ("Sin datos.", None))
        self.assertEqual([wb["Una"].cell(r, 2).value for r in (5, 6, 7)], ["EMPRESA", "E0", "E1"])

    @unittest.skipUnless(os.path.isfile(REVISOR), "el revisor de geometría (src/revisar_excel_v1.py) solo está en la copia de desarrollo")
    def test_ningun_texto_cortado_ni_numero_en_gatos(self):
        sys.path.insert(0, os.path.dirname(REVISOR))
        import revisar_excel_v1 as RV
        d = ejemplo()
        d["hojas"][1]["nota"] = "Una nota larga " * 30
        d["hojas"].append(chica("Muchas", columnas=14, filas=30, pie=1))
        carpeta = tempfile.mkdtemp(prefix="mwcmp-")
        try:
            ruta = os.path.join(carpeta, "libro.xlsx")
            with open(ruta, "wb") as f:
                f.write(X.exportar_mercado(d))
            res = RV.revisar(ruta)
        finally:
            shutil.rmtree(carpeta, ignore_errors=True)
        self.assertEqual([(hoja, k, x) for hoja, R, _ in res for k in R for x in R[k]], [])


# ---------------------------------------------------------------------------
# B) Las rutas, contra el servidor de verdad (puerto al azar)
# ---------------------------------------------------------------------------
class ConServidor(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="mwcmp-")
        self.addCleanup(shutil.rmtree, self.d, True)
        for c in ("Semis", "Bancos"):
            os.makedirs(os.path.join(self.d, c))
        self.cfg = os.path.join(self.d, ".config.json")
        self.bib = B(self.d)
        self.srv = mw.crear_servidor(self.bib, puerto=0)
        self.puerto = self.srv.server_address[1]
        self.assertNotEqual(self.puerto, 8765)
        hilo = threading.Thread(target=self.srv.serve_forever, daemon=True)
        hilo.start()
        self.addCleanup(hilo.join, 5)
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)

    def pedir(self, metodo, ruta, cuerpo=None, crudo=None, cab=None):
        """(status, encabezados, cuerpo: dict si es JSON, bytes si no)."""
        datos = crudo if crudo is not None else (json.dumps(cuerpo).encode("utf-8") if cuerpo is not None else None)
        h = {"Content-Type": "application/json"}
        h.update(cab or {})
        req = urllib.request.Request("http://127.0.0.1:%d%s" % (self.puerto, ruta), data=datos, method=metodo, headers=h)
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                b, st, hd = r.read(), r.status, r.headers
        except urllib.error.HTTPError as e:
            with e:
                b, st, hd = e.read(), e.code, e.headers
        if (hd.get("Content-Type") or "").startswith("application/json"):
            b = json.loads(b.decode("utf-8"))
        return st, hd, b

    def en_disco(self, ruta=None):
        with open(ruta or self.cfg, encoding="utf-8") as f:
            return json.load(f)

    def escribir_cfg(self, obj, ruta=None):
        with open(ruta or self.cfg, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False)

    def bytes_cfg(self):
        with open(self.cfg, "rb") as f:
            return f.read()


class PruebaExcelHTTP(ConServidor):
    def test_responde_el_xlsx_con_su_nombre(self):
        st, hd, b = self.pedir("POST", "/api/comparativo/excel", ejemplo())
        self.assertEqual((st, hd.get("Content-Type")), (200, XLSX))
        cd = hd.get("Content-Disposition")
        self.assertIn('attachment; filename="Semiconductores · análisis de mercado.xlsx"', cd)
        self.assertIn("filename*=UTF-8''Semiconductores%20%C2%B7%20an%C3%A1lisis%20de%20mercado.xlsx", cd)
        self.assertEqual(libro_zip(b)[0], ["Portada", "Resumen", "Margins", "Revenue growth por año"])
        self.assertFalse(os.path.exists(self.cfg), "bajar el Excel no escribe nada")

    def test_un_titulo_raro_no_rompe_el_nombre_del_archivo(self):
        d = ejemplo()
        d["titulo"] = 'Chips: "EE.UU." / Asia — 半導体'
        st, hd, b = self.pedir("POST", "/api/comparativo/excel", d)
        self.assertEqual(st, 200)
        cd = hd.get("Content-Disposition")
        respaldo = re.search(r'filename="([^"]*)"', cd).group(1)
        self.assertEqual(respaldo, "Chips_ _EE.UU._ _ Asia _ ___ · análisis de mercado.xlsx")
        self.assertIn("filename*=UTF-8''Chips_%20_EE.UU._%20_%20Asia%20%E2%80%94%20%E5%8D%8A%E5%B0%8E%E4%BD%93%20%C2%B7%20", cd)
        self.assertIn('Chips: "EE.UU." / Asia — 半導体', [c.value for fila in abrir(b)["Portada"].iter_rows() for c in fila])

    def test_json_invalido_da_400_con_mensaje_claro(self):
        for cuerpo, trozo in (({"titulo": "x", "hojas": "no"}, "`hojas` debe ser una lista"), ([1, 2], "Falta el contenido"),
                              ({"hojas": [chica()]}, "Falta el título"), ({"titulo": "x", "hojas": [chica("a/b")]}, "no puede llevar")):
            st, _, j = self.pedir("POST", "/api/comparativo/excel", cuerpo)
            self.assertEqual((st, j["ok"]), (400, False), cuerpo)
            self.assertIn(trozo, j["error"])
        for crudo, trozo in ((b"{no es json", "no es JSON"), (b"", "Falta el contenido")):
            st, _, j = self.pedir("POST", "/api/comparativo/excel", crudo=crudo)
            self.assertEqual(st, 400)
            self.assertIn(trozo, j["error"])
        self.assertEqual(self.pedir("GET", "/api/comparativo/excel")[0], 405)
        self.assertEqual(self.pedir("POST", "/api/comparativo/otra", ejemplo())[0], 404)

    def test_demasiado_grande_da_413(self):
        viejo = mw.MAX_CUERPO_MERCADO
        mw.MAX_CUERPO_MERCADO = 2000
        self.addCleanup(setattr, mw, "MAX_CUERPO_MERCADO", viejo)
        d = ejemplo()
        d["subtitulo"] = "x" * 1990
        st, _, j = self.pedir("POST", "/api/comparativo/excel", d)
        self.assertEqual(st, 413)
        self.assertIn("demasiado grande", j["error"])

    def test_protegida_con_la_llave_como_las_demas(self):
        mio = "http://127.0.0.1:%d" % self.puerto
        for metodo, ruta, cuerpo in (("POST", "/api/comparativo/excel", ejemplo()), ("GET", "/api/tableros", None), ("PUT", "/api/tableros", {"tableros": []}),
                                     ("GET", "/api/comparativos", None), ("PUT", "/api/comparativos", {"comparativos": {}})):
            st, _, j = self.pedir(metodo, ruta, cuerpo, cab={"Origin": mio})
            self.assertEqual(st, 403, "%s %s sin la llave" % (metodo, ruta))
            self.assertIn("llave", j["error"])
            self.assertEqual(self.pedir(metodo, ruta, cuerpo, cab={"Origin": mio, "X-MW-Token": "otra"})[0], 403)
            self.assertEqual(self.pedir(metodo, ruta, cuerpo, cab={"Origin": "https://ejemplo.com", "X-MW-Token": self.srv.token})[0], 403)
            self.assertEqual(self.pedir(metodo, ruta, cuerpo, cab={"Origin": mio, "X-MW-Token": self.srv.token})[0], 200, "%s %s con la llave" % (metodo, ruta))
        st, _, _ = self.pedir("POST", "/api/comparativo/excel", crudo=json.dumps(ejemplo()).encode("utf-8"), cab={"Content-Type": "text/plain"})
        self.assertEqual(st, 415, "una escritura que no es JSON no pasa")


TAB = [{"id": "calidad", "nombre": "Calidad y precio", "metricas": ["Gross margin", "ROE", "P / FCF"]},
       {"id": "t1abc", "nombre": "Tablero 2", "metricas": []}]
CMP = {"Semis": {"extra": ["aaa-1", "bbb-2"], "visibles": ["aaa-1"], "vista": "res", "periodo": "ult", "dist": "arriba", "tablero": "calidad",
                 "area": "Margenes", "metrica": "Gross margin", "tipo": {"res": "radar"}},
       "bancos": {"vista": "anio", "visibles": None, "tablero": None, "orden": "desc", "fijo": True, "n": 3},
       "Fantasma": {"vista": "tab"}, "*": {"extra": ["ccc-3"], "vista": "ana"}}


class PruebaTableros(ConServidor):
    def test_ida_y_vuelta_sin_tocar_el_tema_ni_otras_claves(self):
        self.assertEqual(self.pedir("GET", "/api/tableros")[2], {"ok": True, "tableros": []})
        self.assertFalse(os.path.exists(self.cfg), "leer no crea el archivo")
        self.escribir_cfg({"sec_contacto": "alguien@ejemplo.com", "tema": {"id": "hielo", "acento": "#35C3F3"}, "otra": {"ñ": [1, 2]}})
        st, _, j = self.pedir("PUT", "/api/tableros", {"tableros": TAB})
        self.assertEqual((st, j), (200, {"ok": True, "tableros": TAB}))
        self.assertEqual(self.pedir("GET", "/api/tableros")[2]["tableros"], TAB)
        self.assertEqual(self.en_disco(), {"sec_contacto": "alguien@ejemplo.com", "tema": {"id": "hielo", "acento": "#35C3F3"}, "otra": {"ñ": [1, 2]}, "tableros": TAB})
        self.assertEqual(self.pedir("PUT", "/api/tema", {"id": "rojo"})[0], 200)            # el tema tampoco borra los tableros
        self.assertEqual(self.en_disco()["tableros"], TAB)
        self.assertEqual(self.pedir("GET", "/api/tema")[2]["id"], "rojo")
        st, _, j = self.pedir("PUT", "/api/tableros", {"tableros": [{"id": "x", "nombre": "  " + "n" * 40 + " ", "metricas": [" ROE ", "ROE", "P / E"], "sobra": 1}]})
        self.assertEqual(j["tableros"], [{"id": "x", "nombre": "n" * 40, "metricas": ["ROE", "P / E"]}], "se limpia: espacios, repetidas y lo que no es del tablero")
        self.assertEqual(self.pedir("PUT", "/api/tableros", {"tableros": []})[2]["tableros"], [])
        self.assertEqual(self.en_disco()["tema"]["id"], "rojo")
        self.assertEqual([n for n in os.listdir(self.d) if n.endswith(".tmp")], [], "no quedan archivos temporales")

    def test_validacion(self):
        self.pedir("PUT", "/api/tableros", {"tableros": TAB})
        antes = self.bytes_cfg()
        uno = lambda **k: {"tableros": [dict({"id": "a", "nombre": "A", "metricas": ["ROE"]}, **k)]}
        malos = [({}, "Falta `tableros`"), ({"tableros": "calidad"}, "debe ser una lista"), ({"tableros": [1]}, "no es un objeto"),
                 ({"tableros": [{"id": "t%d" % i, "nombre": "T", "metricas": []} for i in range(31)]}, "demasiados tableros: 31"),
                 (uno(id="con espacio"), "id válido"), (uno(id=""), "id válido"), (uno(id=5), "id válido"), (uno(id="x" * 65), "id válido"), (uno(id="a\n"), "id válido"),
                 ({"tableros": [{"id": "a", "nombre": "A"}, {"id": "a", "nombre": "B"}]}, "dos tableros con el id «a»"),
                 (uno(nombre=""), "no tiene nombre"), (uno(nombre="a\nb"), "no tiene nombre"), (uno(nombre="n" * 41), "máximo 40"),
                 (uno(metricas="ROE"), "lista de nombres"), (uno(metricas=["m%d" % i for i in range(31)]), "demasiadas métricas: 31"),
                 (uno(metricas=["m" * 81]), "hasta 80"), (uno(metricas=[5]), "métrica que no sirve"), (uno(metricas=[""]), "métrica que no sirve")]
        for cuerpo, trozo in malos:
            st, _, j = self.pedir("PUT", "/api/tableros", cuerpo)
            self.assertEqual((st, j["ok"]), (400, False), cuerpo)
            self.assertIn(trozo, j["error"])
        for crudo in (b"", b"[1,2]", b"{no"):
            self.assertEqual(self.pedir("PUT", "/api/tableros", crudo=crudo)[0], 400, crudo)
        self.assertEqual(self.bytes_cfg(), antes, "nada malo se escribe")
        ok = {"tableros": [{"id": "t%d" % i, "nombre": "T%d" % i, "metricas": ["m%d" % j for j in range(30)]} for i in range(30)]}
        self.assertEqual(self.pedir("PUT", "/api/tableros", ok)[0], 200, "30 tableros de 30 métricas sí caben")
        for metodo in ("POST", "DELETE", "PATCH"):
            self.assertEqual(self.pedir(metodo, "/api/tableros", ok)[0], 405, metodo)

    def test_lo_danado_en_disco_se_ignora_al_leer(self):
        self.escribir_cfg({"tableros": [TAB[0], "basura", {"id": "mal id"}, {"id": "b", "nombre": "B", "metricas": ["ROE", 7, "x" * 99]}, dict(TAB[0], nombre="Repetido")]})
        self.assertEqual(self.pedir("GET", "/api/tableros")[2]["tableros"], [TAB[0], {"id": "b", "nombre": "B", "metricas": ["ROE"]}])
        for raro in ("no es json", {"tableros": "x"}, [1, 2]):
            self.escribir_cfg(raro)
            self.assertEqual(self.pedir("GET", "/api/tableros")[:3:2], (200, {"ok": True, "tableros": []}), repr(raro))


class PruebaComparativos(ConServidor):
    def test_ida_y_vuelta_y_carpetas_que_no_existen(self):
        self.assertEqual(self.pedir("GET", "/api/comparativos")[2], {"ok": True, "comparativos": {}})
        self.escribir_cfg({"tema": {"id": "hielo", "acento": "#35C3F3"}, "tableros": TAB, "sec_contacto": "alguien@ejemplo.com"})
        st, _, j = self.pedir("PUT", "/api/comparativos", {"comparativos": CMP})
        self.assertEqual((st, j["comparativos"]), (200, CMP), "se guarda todo lo que llega (también una carpeta que aún no existe)")
        st, _, j = self.pedir("GET", "/api/comparativos")
        self.assertEqual(j["comparativos"], {"Semis": CMP["Semis"], "Bancos": CMP["bancos"], "*": CMP["*"]},
                         "al leer: las carpetas que no existen se ignoran; el nombre, como está en disco; la selección suelta siempre")
        self.assertEqual(self.en_disco(), {"tema": {"id": "hielo", "acento": "#35C3F3"}, "tableros": TAB, "sec_contacto": "alguien@ejemplo.com", "comparativos": CMP})
        os.makedirs(os.path.join(self.d, "Fantasma"))
        self.assertIn("Fantasma", self.pedir("GET", "/api/comparativos")[2]["comparativos"], "aparece cuando la carpeta existe")
        # renombrar la carpeta desde la app: lo que se recordaba la sigue
        st, _, j = self.pedir("PATCH", "/api/carpetas/Semis", {"nombre": "Chips"})
        self.assertEqual((st, j["nombre"], j["anterior"]), (200, "Chips", "Semis"))
        c = self.pedir("GET", "/api/comparativos")[2]["comparativos"]
        self.assertEqual((c.get("Chips"), "Semis" in c), (CMP["Semis"], False))
        self.assertEqual(self.en_disco()["tableros"], TAB)

    def test_validacion(self):
        self.pedir("PUT", "/api/comparativos", {"comparativos": CMP})
        antes = self.bytes_cfg()
        en = lambda **k: {"comparativos": {"Semis": k}}
        malos = [({}, "Falta `comparativos`"), ({"comparativos": []}, "debe ser un objeto"), ({"comparativos": {"Semis": "res"}}, "debe ser un objeto"),
                 ({"comparativos": {"x" * 121: {}}}, "nombre que no sirve"), ({"comparativos": {"a\tb": {}}}, "nombre que no sirve"),
                 ({"comparativos": {"c%d" % i: {} for i in range(501)}}, "demasiadas carpetas"),
                 ({"comparativos": {"Semis": {"k%d" % i: 1 for i in range(41)}}}, "demasiados datos"),
                 (en(extra="aaa-1"), "`extra` debe ser una lista"), (en(extra=["i%d" % i for i in range(401)]), "máximo 400"),
                 (en(visibles=[5]), "`visibles` trae un id"), (en(visibles=[""]), "`visibles` trae un id"),
                 (en(tablero="mal id!"), "`tablero`"), (en(tablero="calidad\n"), "`tablero`"), ({"comparativos": {"Semis": {"vista\n": "res"}}}, "clave que no sirve"),
                 (en(tablero=3), "`tablero`"), (en(metrica="m" * 81), "`metrica`"), (en(metrica=""), "`metrica`"),
                 (en(tipo="radar"), "`tipo`"), (en(tipo={"res": 5}), "`tipo`"), (en(tipo={"v%d" % i: "x" for i in range(21)}), "`tipo`"),
                 (en(vista="v" * 41), "`vista`"), (en(periodo=2024), "`periodo`"), (en(dist=["arriba"]), "`dist`"), (en(area={}), "`area`"),
                 ({"comparativos": {"Semis": {"con espacio": 1}}}, "clave que no sirve"), (en(otra={"a": 1}), "`otra`"), (en(otra="x" * 121), "`otra`"),
                 (en(otra=10 ** 16), "`otra`"), (en(otra=[1, 2]), "`otra`")]
        for cuerpo, trozo in malos:
            st, _, j = self.pedir("PUT", "/api/comparativos", cuerpo)
            self.assertEqual((st, j["ok"]), (400, False), str(cuerpo)[:80])
            self.assertIn(trozo, j["error"])
        self.assertEqual(self.bytes_cfg(), antes, "nada malo se escribe")
        self.assertEqual(self.pedir("POST", "/api/comparativos", {"comparativos": {}})[0], 405)
        self.assertEqual(self.pedir("PUT", "/api/comparativos", {"comparativos": {"Semis": {}}})[2]["comparativos"], {"Semis": {}})

    def test_lo_danado_en_disco_se_ignora_al_leer(self):
        self.escribir_cfg({"comparativos": {"Semis": {"vista": "res", "extra": ["a", 5, "b", "a"], "tipo": {"res": "radar", "x": 3}, "malo": {"a": 1}},
                                            "Bancos": "basura", 7: {}}})
        self.assertEqual(self.pedir("GET", "/api/comparativos")[2]["comparativos"], {"Semis": {"vista": "res", "extra": ["a", "b"], "tipo": {"res": "radar"}}})
        self.escribir_cfg({"comparativos": ["no", "es", "objeto"]})
        self.assertEqual(self.pedir("GET", "/api/comparativos")[2]["comparativos"], {})


# ---------------------------------------------------------------------------
# C) Cada perfil con los suyos, y viajan al compartir o copiar un perfil
# ---------------------------------------------------------------------------
class PruebaPerfiles(ConServidor):
    def setUp(self):
        ConServidor.setUp(self)
        self.bib.crear("AAA", "Empresa A", "Semis", "USD", 1)
        self.bib.crear("BBB", "Empresa B", "Semis", "USD", 1)
        self.ids = {e["ticker"]: e["id"] for e in self.bib.escanear()[1]}
        self.per = PERF.Perfiles(self.d)
        self.cmp = {"Semis": {"extra": [self.ids["AAA"]], "visibles": [self.ids["BBB"]], "vista": "tab", "tablero": "calidad"},
                    "Fantasma": {"vista": "res"}, "*": {"vista": "ana"}}
        self.escribir_cfg({"sec_contacto": "Persona Secreta secreto@ejemplo.com", "tema": {"id": "hielo", "acento": "#35C3F3"}})

    def guardar_personal(self):
        mw.tableros_guardar(self.d, {"tableros": TAB})
        mw.comparativos_guardar(self.d, {"comparativos": self.cmp})

    def otra_instalacion(self):
        d2 = tempfile.mkdtemp(prefix="mwcmp2-")
        self.addCleanup(shutil.rmtree, d2, True)
        return d2, PERF.Perfiles(d2)

    def test_cada_perfil_con_los_suyos(self):
        self.assertEqual(self.pedir("PUT", "/api/tableros", {"tableros": TAB})[0], 200)
        otro = self.per.crear("Otro", activar=True)["id"]
        self.assertEqual(self.pedir("GET", "/api/tableros")[2]["tableros"], [], "el perfil nuevo empieza sin tableros")
        self.assertEqual(self.pedir("GET", "/api/comparativos")[2]["comparativos"], {})
        mios = [{"id": "solo-mio", "nombre": "Del otro perfil", "metricas": ["ROE"]}]
        self.assertEqual(self.pedir("PUT", "/api/tableros", {"tableros": mios})[0], 200)
        self.assertEqual(self.pedir("PUT", "/api/comparativos", {"comparativos": {"*": {"vista": "res"}}})[0], 200)
        ruta_otro = os.path.join(self.d, ".perfiles", otro, ".config.json")
        self.assertEqual(self.en_disco(ruta_otro), {"tableros": mios, "comparativos": {"*": {"vista": "res"}}})
        self.assertEqual(self.en_disco()["tableros"], TAB, "los de «Personal» no se tocan")
        self.assertNotIn("comparativos", self.en_disco())
        self.assertEqual(self.pedir("GET", "/api/tema")[2]["id"], "hielo", "el color sigue siendo de la instalación")
        self.per.activar("personal")
        self.assertEqual(self.pedir("GET", "/api/tableros")[2]["tableros"], TAB)
        self.per.activar(otro)
        self.assertEqual(self.pedir("GET", "/api/tableros")[2]["tableros"], mios)

    def test_viajan_al_compartir_y_se_importan(self):
        self.guardar_personal()
        archivo = json.loads(json.dumps(PERF.exportar(self.per, "personal", self.per.biblioteca("personal", B), con_analisis=True)))
        semis_y_sel = {"Semis": self.cmp["Semis"], "*": self.cmp["*"]}
        self.assertEqual(archivo["config"], {"tableros": TAB, "comparativos": semis_y_sel}, "solo lo del comparativo, y sin carpetas que no existen")
        texto = json.dumps(archivo, ensure_ascii=False)
        for no in ("Persona Secreta", "secreto@ejemplo.com", "sec_contacto", "hielo", "Fantasma", self.d):
            self.assertNotIn(no, texto)
        d2, per2 = self.otra_instalacion()
        r = PERF.revisar(per2, archivo, B)
        self.assertIn("2 tableros del comparativo", r["trae"])
        p = PERF.importar(per2, archivo, "nuevo", Clase=B)["perfil"]
        raiz = per2.raiz_de(p)
        self.assertEqual((mw.tableros_leer(raiz), mw.comparativos_leer(raiz, B(raiz).carpetas())), (TAB, semis_y_sel))
        self.assertFalse(os.path.exists(os.path.join(d2, ".config.json")), "lo de quien recibe no se toca")
        # un archivo sin tableros (o de una versión anterior) no crea nada
        sin = copy.deepcopy(archivo)
        sin["config"] = {"tableros": [], "comparativos": {}}
        p2 = PERF.importar(per2, sin, "nuevo", Clase=B)["perfil"]
        self.assertFalse(os.path.exists(os.path.join(per2.raiz_de(p2), ".config.json")))
        viejo = copy.deepcopy(archivo)
        del viejo["config"]
        p3 = PERF.importar(per2, viejo, "nuevo", Clase=B)["perfil"]
        self.assertEqual(mw.tableros_leer(per2.raiz_de(p3)), [])
        # lo que trae un archivo es un dato de fuera: lo que no sirve se descarta sin fallar
        raro = copy.deepcopy(archivo)
        raro["config"] = {"tableros": [TAB[0], {"id": "mal id"}, "x"], "comparativos": {"Semis": {"vista": "res", "malo": {"a": 1}}, "": {}}}
        p4 = PERF.importar(per2, raro, "nuevo", Clase=B)["perfil"]
        self.assertEqual((mw.tableros_leer(per2.raiz_de(p4)), mw.comparativos_leer(per2.raiz_de(p4))), ([TAB[0]], {"Semis": {"vista": "res"}}))
        self.assertIsNone(PERF.validar_archivo(archivo)["config"], "sin el programa (mw.py) no se toca")

    def test_actualizar_y_deshacer(self):
        mw.tableros_guardar(self.d, {"tableros": TAB[:1]})
        v1 = json.loads(json.dumps(PERF.exportar(self.per, "personal", self.per.biblioteca("personal", B))))
        d2, per2 = self.otra_instalacion()
        p = PERF.importar(per2, v1, "nuevo", Clase=B)["perfil"]
        raiz = per2.raiz_de(p)
        mw.comparativos_guardar(raiz, {"comparativos": {"*": {"vista": "res"}}})
        # quien comparte sigue trabajando: otro tablero; al actualizar llega, y deshacer regresa lo de antes
        self.guardar_personal()
        v2 = json.loads(json.dumps(PERF.exportar(self.per, "personal", self.per.biblioteca("personal", B))))
        PERF.importar(per2, v2, "actualizar", destino=p, Clase=B)
        self.assertEqual((mw.tableros_leer(raiz), mw.comparativos_leer(raiz, B(raiz).carpetas())), (TAB, {"*": self.cmp["*"]}))
        self.assertIn("Semis", mw.comparativos_leer(raiz), "se guarda aunque la carpeta aún no exista aquí")
        PERF.deshacer(per2, B)
        self.assertEqual((mw.tableros_leer(raiz), mw.comparativos_leer(raiz)), (TAB[:1], {"*": {"vista": "res"}}))
        # si antes no tenía nada, deshacer lo quita
        mw.config_comparativo_poner(raiz, {"tableros": None, "comparativos": None})
        self.assertEqual(mw.config_leer(raiz), {})
        PERF.importar(per2, v2, "actualizar", destino=p, Clase=B)
        self.assertEqual(mw.tableros_leer(raiz), TAB)
        PERF.deshacer(per2, B)
        self.assertEqual(mw.config_leer(raiz), {})
        # un archivo de una versión anterior (sin «config») no toca lo que ya tiene
        mw.tableros_guardar(raiz, {"tableros": TAB[1:]})
        del v2["config"]
        PERF.importar(per2, v2, "actualizar", destino=p, Clase=B)
        self.assertEqual(mw.tableros_leer(raiz), TAB[1:])

    def test_crear_un_perfil_trayendo_la_configuracion(self):
        self.guardar_personal()
        plantilla = mw.analisis_nuevo("", "x", "", "USD", 1)
        v = PERF.previa(self.per, {"config": True}, B)
        self.assertIn("2 tableros del comparativo.", v["lineas"])
        self.assertEqual(v["n"], {"empresas": 0, "cuentas": 0, "vistas": 0, "avisos": 0})
        a = self.per.crear("Con config", traer={"config": True}, Clase=B, plantilla=plantilla)["id"]
        self.assertEqual((mw.tableros_leer(self.per.raiz_de(a)), mw.comparativos_leer(self.per.raiz_de(a))), (TAB, {}),
                         "sin las empresas, el comparativo de cada carpeta no tiene a qué apuntar")
        b = self.per.crear("Con todo", traer={"config": True, "empresas": "datos"}, Clase=B, plantilla=plantilla)["id"]
        raiz_b = self.per.raiz_de(b)
        self.assertEqual(mw.comparativos_leer(raiz_b, B(raiz_b).carpetas()), {"Semis": self.cmp["Semis"], "*": self.cmp["*"]})
        self.assertIn("2 tableros del comparativo y cómo dejaste el comparativo de cada carpeta.", PERF.previa(self.per, {"config": True, "empresas": "datos"}, B)["lineas"])
        c = self.per.crear("Sin config", traer={"empresas": "datos"}, Clase=B, plantilla=plantilla)["id"]
        self.assertFalse(os.path.exists(os.path.join(self.per.raiz_de(c), ".config.json")))
        self.assertEqual(self.en_disco()["tema"]["id"], "hielo")


if __name__ == "__main__":
    unittest.main(verbosity=1)
