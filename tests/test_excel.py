# -*- coding: utf-8 -*-
"""Pruebas de excel_export.py (unittest).

Uso:  python -I test_excel.py        (desde la carpeta tests)

No escriben nada en la carpeta del programa ni en la de datos. La prueba de cruce con la librería `formulas`
(solo de desarrollo) se salta sola si esa librería no está instalada.
"""

import copy
import io
import json
import os
import re
import shutil
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile

AQUI = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app"))
sys.path.insert(0, AQUI)
import excel_export as X  # noqa: E402
import mw  # noqa: E402
import valuacion  # noqa: E402
import openpyxl  # noqa: E402  (el de _vendor: excel_export lo puso al frente)

REPO = os.path.dirname(AQUI)
DNUT = os.path.join(REPO, "ejemplos", "DNUT.mwk.json")
MU = os.path.join(os.path.dirname(REPO), "sistema", "analisis", "Semiconductores", "MU.mwk.json")  # solo en la copia de desarrollo
HOJAS = ["Guía", "Dashboard", "Ver cálculo", "Resultados", "Balance", "Flujo", "Profitability", "Liquidity", "Margins", "Dividends", "Growth",
         "FCF & Capex", "Market", "Efficiency", "Debt", "Cableado", "_precios"]
# Dónde está cada cosa del Dashboard: lo dice el propio módulo (`donde`), así las pruebas no dependen de la rejilla.
_D = X._libro_analisis({}).donde["Dashboard"]
PRECIO, IV, SM, VEREDICTO, TICKER = _D["precio"], _D["iv"], _D["sm"], _D["veredicto"], _D["ticker"]   # nombres: Precio, ValorIntrinsecoSel, CompraSel, Veredicto, Ticker
IV_VS, SM_VS = _D["iv_vs"], _D["sm_vs"]                                 # «+118.1% vs precio»
ESC_FILA, ESC_NOMBRE, ESC_5, ESC_10, ESC_COMPRA = _D["esc_fila"], _D["esc_nombre"], _D["esc_5"], _D["esc_10"], _D["esc_compra"]   # tabla «valor intrínseco por escenario»
CRE_FILA, CRE_CAGR = _D["cre_fila"], _D["cre_cagr"]                     # Financials · crecimiento
CAL_FILA, CAL_RES = _D["cal_fila"], _D["cal_res"]                       # calificaciones: resultado de la primera área
LEC = X.A_LEC + 1                                                       # hojas de área: primer renglón de «Lectura» (el último dato)
CAL_AREA = X.A_LEC + 11                                                 # hojas de área: calificación histórica, industria y resultado
MERCADO = {"Market cap": "cap", "P / E": "pe", "P / Sales": "ps", "P / Book": "pb", "P / FCF": "pfcf", "EV / EBITDA": "evEbitda", "EV / Sales": "evSales",
           "Earnings yield": "ey", "FCF yield": "fcfy", "Dividend yield": "dy", "Payout ratio": "payout"}       # hoja Market → series de valuacion.mercado()
REVISOR = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "src", "revisar_excel_v1.py"))   # solo en la copia de desarrollo

try:
    import formulas  # noqa: F401
    HAY_FORMULAS = True
except Exception:
    HAY_FORMULAS = False


def cargar(ruta):
    with open(ruta, encoding="utf-8") as f:
        return json.load(f)


def abrir(datos, valores=True):
    return openpyxl.load_workbook(io.BytesIO(datos), data_only=valores)


def anchos_px(ws):
    """Píxeles de cada columna de la página (sin el resto de la hoja, que solo lleva el fondo), con la cuenta de Excel."""
    out = []
    for dim in sorted(ws.column_dimensions.values(), key=lambda d: d.min):
        if dim.max < 1000:
            out += [int((256 * dim.width + 18) / 256 * 7)] * (dim.max - dim.min + 1)
    return out


def cerca(a, b, tol=1e-9):
    return isinstance(a, (int, float)) and isinstance(b, (int, float)) and abs(a - b) <= tol * max(abs(a), abs(b), 1e-300)


def veredicto(iv, sm, precio):
    """El del screener de la app, escrito aparte para comparar."""
    if iv is None:
        return "SIN VALUAR"
    if iv <= 0:
        return "REVISAR"
    if precio <= sm:
        return "● COMPRA"
    if precio < iv * 0.9:
        return "SUBVALUADA"
    return "PRECIO JUSTO" if precio <= iv * 1.1 else "SOBREVALUADA"


def celdas_con_formula(datos):
    """{(hoja, celda): (tipo, valor guardado o None si no hay <v>)} leyendo el XML tal cual quedó en el archivo."""
    z = zipfile.ZipFile(io.BytesIO(datos))
    rels = z.read("xl/_rels/workbook.xml.rels").decode("utf-8")
    destino = {}
    for m in re.finditer(r"<Relationship\b[^>]*>", rels):
        destino[re.search(r'\bId="([^"]+)"', m.group(0)).group(1)] = "xl/" + re.search(r'\bTarget="/?(?:xl/)?([^"]+)"', m.group(0)).group(1)
    ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    rid = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
    out = {}
    for sh in ET.fromstring(z.read("xl/workbook.xml")).iter("{%s}sheet" % ns["m"]):
        raiz = ET.fromstring(z.read(destino[sh.get(rid)]))
        for c in raiz.iter("{%s}c" % ns["m"]):
            if c.find("m:f", ns) is not None:
                v = c.find("m:v", ns)
                out[(sh.get("name"), c.get("r"))] = (c.get("t"), None if v is None else (v.text or ""))
    return out


def revisar_libro(prueba, L, datos):
    """Lo que todo libro debe cumplir: XML bien formado y cada fórmula con su valor guardado, del tipo correcto."""
    z = zipfile.ZipFile(io.BytesIO(datos))
    prueba.assertIsNone(z.testzip())
    for nombre in z.namelist():
        if nombre.endswith((".xml", ".rels", ".vml")):
            try:
                ET.fromstring(z.read(nombre))
            except ET.ParseError as err:
                prueba.fail("XML mal formado en %s: %s" % (nombre, err))
    en_archivo = celdas_con_formula(datos)
    prueba.assertEqual(set(en_archivo), set(L.sombras), "las fórmulas del archivo y las sombras no son las mismas celdas")
    for clave, (tipo, v) in en_archivo.items():
        s = L.sombras[clave]
        prueba.assertIsNotNone(v, "fórmula sin <v>: %s" % (clave,))
        if isinstance(s, X.Err):
            prueba.assertEqual((tipo, v), ("e", str(s)), clave)
        elif isinstance(s, bool):
            prueba.assertEqual((tipo, v), ("b", str(int(s))), clave)
        elif isinstance(s, str):
            prueba.assertEqual((tipo, v), ("str", s), clave)       # un resultado "" se queda vacío
        else:
            prueba.assertIsNone(tipo, clave)
            prueba.assertEqual(float(v), float(s), clave)
    return en_archivo


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dnut = cargar(DNUT)
        cls.mu = cargar(MU) if os.path.isfile(MU) else None

    def necesita_mu(self):
        if self.mu is None:
            self.skipTest("el análisis de MU solo existe en la copia de desarrollo")
        return copy.deepcopy(self.mu)


# ------------------------------------------------------------------ el libro de un análisis
class Analisis(Base):
    def test_usa_el_openpyxl_incluido(self):
        self.assertTrue(os.path.normcase(openpyxl.__file__).startswith(os.path.normcase(os.path.join(AQUI, "_vendor"))), openpyxl.__file__)
        self.assertEqual(openpyxl.__version__, "3.1.5")
        for carpeta, licencia in (("openpyxl", "LICENCE.rst"), ("et_xmlfile", "LICENCE.rst"), ("et_xmlfile", "LICENCE.python")):
            self.assertTrue(os.path.isfile(os.path.join(AQUI, "_vendor", carpeta, licencia)), licencia)
        self.assertTrue(os.path.isfile(os.path.join(AQUI, "_vendor", "LEEME.md")))

    def test_abre_y_tiene_el_diseno(self):
        e = self.necesita_mu()
        datos = X.exportar_analisis(e)
        self.assertIsInstance(datos, bytes)
        wb = abrir(datos, valores=False)
        self.assertEqual(wb.sheetnames, HOJAS)
        self.assertEqual(wb["_precios"].sheet_state, "hidden")
        anchos = set()
        for ws in wb.worksheets[:-1]:
            self.assertFalse(ws.sheet_view.showGridLines, ws.title)
            self.assertFalse(ws.sheet_view.showRowColHeaders, ws.title)
            self.assertEqual(ws.sheet_view.zoomScale, X.ZOOM, ws.title)
            self.assertIn("PrimeraPantalla", ws.defined_names, ws.title)                               # la vista principal de la hoja
            self.assertIn(ws["A1"].fill.fgColor.rgb[-6:], (X.C["bg"], X.C["editBg"]), ws.title)     # la banda de arriba
            self.assertEqual(ws.column_dimensions["A"].fill.fgColor.rgb[-6:], X.C["bg"], ws.title)   # el fondo de toda la hoja
            self.assertEqual(ws.page_setup.orientation, "landscape", ws.title)
            self.assertTrue(ws.print_area, ws.title)
            px = anchos_px(ws)
            self.assertEqual(px[0], X.MARGEN, ws.title)
            self.assertTrue(all(p % 10 == 0 for p in px), (ws.title, px))                           # múltiplos de 10 px: al 90 % dan píxeles enteros
            anchos.add(sum(px))
        self.assertEqual(anchos, {X.MARGEN * 2 + X.PX_PAG})                                          # todas las hojas, la misma página
        self.assertLessEqual((X.MARGEN * 2 + X.PX_PAG) * X.ZOOM / 100, 1480)                         # cabe a lo ancho en 1920×1080 al 125 %
        self.assertEqual(len({tuple(anchos_px(wb[a])) for a, _ in X.AREAS}), 1)                      # las 9 áreas: mismas columnas
        self.assertEqual(wb.active.title, "Dashboard")
        h = wb["Dashboard"]
        self.assertTrue(str(h[IV].value).startswith("=IF(Periodo=10,INDEX("))
        for nombre, celda in (("Precio", PRECIO), ("ValorIntrinsecoSel", IV), ("CompraSel", SM), ("Veredicto", VEREDICTO), ("Ticker", TICKER)):
            self.assertEqual(wb.defined_names[nombre].attr_text.replace("$", ""), "Dashboard!" + celda)
        for nombre in ("Escenario", "InitialCash", "Metodo", "Periodo", "Tipo", "Precio", "PerFin", "Compra", "ValorIntrinsecoSel", "CompraSel"):
            self.assertIn(nombre, wb.defined_names)
        self.assertGreaterEqual(len(h.data_validations.dataValidation), 6)
        self.assertGreater(len(h.conditional_formatting), 10)
        self.assertEqual(len(h._charts), 2)                    # precio vs valor + radar
        self.assertEqual(len(wb["Margins"]._charts), 1)
        self.assertEqual(h.freeze_panes, "A4")
        for ws in wb.worksheets[:-1]:                           # las gráficas van ancladas a dos celdas: ocupan justo su panel
            for ch in ws._charts:
                self.assertEqual(type(ch.anchor).__name__, "TwoCellAnchor", ws.title)
        self.assertTrue(wb.calculation.fullCalcOnLoad)

    def test_valuacion_igual_que_el_motor_mu(self):
        base = self.necesita_mu()
        for escenario in valuacion.ESCENARIOS:
            for periodo in (5, 10):
                e = copy.deepcopy(base)
                e["sel"].update({"escenario": escenario, "periodo": periodo})
                V = valuacion.valuacion(e)
                h = abrir(X.exportar_analisis(e))["Dashboard"]
                self.assertTrue(cerca(h[IV].value, V["iv"]), (escenario, periodo, h[IV].value, V["iv"]))
                self.assertTrue(cerca(h[SM].value, V["sm"]), (escenario, periodo, h[SM].value, V["sm"]))
                self.assertEqual(h[VEREDICTO].value, veredicto(V["iv"], V["sm"], e["ultimoPrecio"]["p"]))
                for i, esc in enumerate(valuacion.ESCENARIOS):     # la tabla por escenario
                    met = V["escenarios"][esc]["metodos"][e["sel"]["metodo"]]
                    self.assertEqual(h["%s%d" % (ESC_NOMBRE, ESC_FILA + i)].value, esc)
                    self.assertTrue(cerca(h["%s%d" % (ESC_5, ESC_FILA + i)].value, met["iv5"]))
                    self.assertTrue(cerca(h["%s%d" % (ESC_10, ESC_FILA + i)].value, met["iv10"]))
                    self.assertTrue(cerca(h["%s%d" % (ESC_COMPRA, ESC_FILA + i)].value, met["sm10" if periodo == 10 else "sm5"]))
        h = abrir(X.exportar_analisis(base))["Dashboard"]        # tal como está guardado: Normal, 5 años
        self.assertTrue(cerca(h[IV].value, 1411.3043112524035, 1e-12), h[IV].value)
        self.assertTrue(cerca(h[SM].value, 1129.043449001923, 1e-12), h[SM].value)
        precio = base["ultimoPrecio"]["p"]                       # el precio guardado cambia cada vez que la app lo actualiza
        self.assertEqual(h[PRECIO].value, precio)
        self.assertEqual(h[VEREDICTO].value, veredicto(1411.3043112524035, 1129.043449001923, precio))
        self.assertEqual(h[IV_VS].value, "%+.1f%% vs precio" % ((1411.3043112524035 / precio - 1) * 100))
        self.assertEqual(h[SM_VS].value, "%+.1f%% vs precio" % ((1129.043449001923 / precio - 1) * 100))
        e = copy.deepcopy(base)                                  # con el precio de cuando se fijó esta prueba: los textos de entonces
        e["ultimoPrecio"] = {"p": 601.25}
        h = abrir(X.exportar_analisis(e))["Dashboard"]
        self.assertEqual(h[VEREDICTO].value, "● COMPRA")
        self.assertEqual(h[IV_VS].value, "+134.7% vs precio")
        self.assertEqual(h[SM_VS].value, "+87.8% vs precio")

    def test_metodos_tipos_y_veredictos(self):
        base = copy.deepcopy(self.mu or self.dnut)
        base.pop("compatExcel", None)
        for metodo, inicial, tipo in (("Dividend", "Revenue", "Shares"), ("Dividend", "Net Income", "Cashflows"), ("Cash Flow", "Net Income", "Shares"),
                                      ("Cash Flow", "Revenue", "Cashflows"), ("Value", "Free Cash Flow", "Cashflows"), ("Value", "Revenue", "Shares")):
            e = copy.deepcopy(base)
            e["sel"].update({"metodo": metodo, "inicial": inicial, "tipo": tipo, "periodo": 10})
            V = valuacion.valuacion(e)
            h = abrir(X.exportar_analisis(e))["Dashboard"]
            self.assertTrue(cerca(h[IV].value, V["iv"]), (metodo, inicial, tipo, h[IV].value, V["iv"]))
            self.assertTrue(cerca(h[SM].value, V["sm"]), (metodo, inicial, tipo))
        V = valuacion.valuacion(base)
        for factor, esperado in ((0.5, "● COMPRA"), (0.85, "SUBVALUADA"), (1.0, "PRECIO JUSTO"), (1.5, "SOBREVALUADA")):
            e = copy.deepcopy(base)
            e["ultimoPrecio"] = {"p": V["iv"] * factor}
            h = abrir(X.exportar_analisis(e))["Dashboard"]
            self.assertEqual(h[VEREDICTO].value, esperado)
            self.assertEqual(h[VEREDICTO].value, veredicto(V["iv"], V["sm"], V["iv"] * factor))

    def test_cada_formula_trae_su_valor_y_el_xml_esta_bien(self):
        for e in [x for x in (self.mu, self.dnut) if x]:
            L = X._libro_analisis(e)
            en_archivo = revisar_libro(self, L, L.bytes())
            self.assertGreater(len(en_archivo), 2000)
            sin_valores = celdas_con_formula(L.bytes(con_valores=False))
            self.assertEqual(set(sin_valores), set(en_archivo))

    def test_textos_como_los_muestra_excel(self):
        for v, fmt, esperado in ((0.807, '0.0%', "80.7%"), (3.3129, '0.00"x"', "3.31x"), (45.4, '0" d"', "45 d"), (1.347, "+0.0%;-0.0%", "+134.7%"),
                                 (-0.2741, "+0.0%;-0.0%", "-27.4%"), (1234567.891, "#,##0", "1,234,568"), (0, "#,##0", "0"), (12.3456, "#,##0.000", "12.346"),
                                 (-0.0, "0.0%", "0.0%"), (0.125, "0.00", "0.13"), (-1234.5, "#,##0.00", "-1,234.50"), ("texto", "0.0%", "texto")):
            self.assertEqual(X.texto(v, fmt), esperado, (v, fmt))
        self.assertEqual(X.texto(X.NA, "0.0%"), X.NA)
        wb = abrir(X.exportar_analisis(self.dnut))
        m = wb["Margins"]                                   # Lectura: «Último» de la métrica elegida, como texto con su formato
        etiquetas = {m.cell(row=r, column=2).value: m.cell(row=r, column=3).value for r in range(LEC, LEC + 12)}
        self.assertRegex(etiquetas["Último (2023)"], r"^-?\d+\.\d%$")
        self.assertEqual(wb["Efficiency"]["B%d" % LEC].value, "Último (2023)")       # las 9 áreas tienen la misma forma: la Lectura empieza en el mismo renglón
        self.assertEqual(wb["Market"]["B%d" % LEC].value, "Hoy")
        self.assertRegex(wb["Efficiency"]["C%d" % LEC].value + "|" + wb["Liquidity"]["C%d" % LEC].value, r"^\d+\.\d\dx\|\d+\.\d\dx$")

    def test_dnut_exporta_igual_que_el_motor(self):
        e = copy.deepcopy(self.dnut)                         # análisis importado del Excel original (modo compatible)
        L = X._libro_analisis(e)
        datos = L.bytes()
        revisar_libro(self, L, datos)
        wb = abrir(datos)
        self.assertEqual(wb.sheetnames, HOJAS)
        V = valuacion.valuacion(e)
        self.assertTrue(cerca(wb["Dashboard"][IV].value, V["iv"]), (wb["Dashboard"][IV].value, V["iv"]))
        self.assertTrue(cerca(wb["Dashboard"][SM].value, V["sm"]))
        self.assertTrue(cerca(wb["Dashboard"][IV].value, e["resumen"]["iv"]))
        self.assertTrue(cerca(wb["Dashboard"]["%s%d" % (CAL_RES, CAL_FILA)].value, 9 * 0.55 + 1 * 0.45))      # calificación de Profitability
        self.assertTrue(cerca(wb["Profitability"]["C%d" % (CAL_AREA + 2)].value, 9 * 0.55 + 1 * 0.45))   # y se ve en su hoja
        c = wb["Cableado"]                                                              # el cableado, a la vista
        estados = [c.cell(row=r, column=2).value for r in range(20, 80)]
        self.assertIn("✓ completa", estados)
        self.assertIn("ƒ calculada", estados)
        textos = [str(c.cell(row=r, column=2).value) for r in range(60, 90)]
        self.assertTrue(any("Pasivo circulante y no circulante usan la misma línea" in t for t in textos))   # el hallazgo conocido del Excel original
        for periodo in (5, 10):
            for esc in valuacion.ESCENARIOS:
                e["sel"].update({"escenario": esc, "periodo": periodo})
                V = valuacion.valuacion(e)
                self.assertTrue(cerca(abrir(X.exportar_analisis(e))["Dashboard"][IV].value, V["iv"]), (esc, periodo))

    def test_no_deja_archivos(self):
        carpeta = tempfile.mkdtemp()
        antes = os.getcwd()
        try:
            os.chdir(carpeta)
            X.exportar_analisis(self.dnut)
            X.exportar_cartera({}, [], None, 2026)
            X.exportar_varios([self.dnut])
            self.assertEqual(os.listdir(carpeta), [])
        finally:
            os.chdir(antes)
            shutil.rmtree(carpeta, ignore_errors=True)


# ------------------------------------------------------------------ análisis incompletos: nunca truena
class Robustez(Base):
    def casos(self):
        vacio = mw.analisis_nuevo("ZZZ", "Prueba", "", "USD", 1000000)
        d = self.dnut
        un_anio = copy.deepcopy(d)
        un_anio["anios"] = d["anios"][-1:]
        tres = copy.deepcopy(d)
        tres["anios"] = d["anios"][-3:]
        sin_estados = dict(copy.deepcopy(d), estados={}, mapeo=None)
        sin_mapeo = dict(copy.deepcopy(d), mapeo={})
        sin_precios = dict(copy.deepcopy(d), precios=None, ultimoPrecio=None, resumen=None, precioActual=None)
        cero_acciones = copy.deepcopy(d)
        for l in cero_acciones["estados"]["is"] + cero_acciones["estados"]["bs"] + cero_acciones["estados"]["cf"]:
            if l["id"] in {p["l"] for p in d["mapeo"].get("shares", [])}:
                l["v"] = {a: 0 for a in d["anios"]}
        nulos = copy.deepcopy(d)
        for k in nulos["estados"]:
            for l in nulos["estados"][k]:
                l["v"] = {a: None for a in d["anios"]}
                l["label"] = None
        nulos.update({"supuestos": {"Normal": {"g5": None, "dr": "x"}}, "sel": {"escenario": None, "periodo": "diez", "metodo": 7}, "calif": None, "pesos": None,
                      "escala": None, "moneda": None, "nombre": None, "ticker": None, "historial": [None, 5], "precios": [{"f": "malo", "c": 1}, {"c": 2}, None, {"f": "2024-01-02"}]})
        raros = copy.deepcopy(d)
        raros.update({"nombre": "=HYPERLINK(\"x\")\x07 & <Cía>", "ticker": "=1+1"})
        raros["estados"]["is"][1]["label"] = "=SUM(A1:A9)"
        raros["sel"].update({"escenario": "Otro", "metodo": "Otro", "inicial": "Otro", "tipo": "Otro"})
        return {"vacío (analisis_nuevo)": vacio, "diccionario vacío": {}, "un año": un_anio, "tres años": tres, "sin estados": sin_estados, "sin mapeo": sin_mapeo,
                "sin precios": sin_precios, "cero acciones": cero_acciones, "valores nulos": nulos, "textos raros": raros}

    def test_exportan_sin_error(self):
        for nombre, e in self.casos().items():
            with self.subTest(caso=nombre):
                L = X._libro_analisis(e)
                datos = L.bytes()
                revisar_libro(self, L, datos)
                wb = abrir(datos)
                self.assertEqual(wb.sheetnames, HOJAS)
                self.assertIn(wb["Dashboard"][VEREDICTO].value, ("SIN VALUAR", "REVISAR", "● COMPRA", "SUBVALUADA", "PRECIO JUSTO", "SOBREVALUADA"))

    def test_analisis_vacio(self):
        e = mw.analisis_nuevo("ZZZ", "Prueba", "", "USD", 1000000)
        self.assertIsNone(valuacion.valuacion(e))               # el motor no valúa sin años
        wb = abrir(X.exportar_analisis(e))
        h = wb["Dashboard"]
        self.assertEqual(h[TICKER].value, "ZZZ")
        self.assertEqual(h[IV].value, 0)                        # sin datos: valor 0 → «REVISAR», nada de errores a la vista
        self.assertEqual(h[VEREDICTO].value, "REVISAR")
        self.assertIsNone(h[PRECIO].value)                      # sin precio
        self.assertIn(h[IV_VS].value, ("", None))              # un texto vacío guardado: openpyxl lo lee como None
        for r in range(CRE_FILA, CRE_FILA + 6):                 # crecimiento: sin años, vacío
            self.assertIn(h["%s%d" % (CRE_CAGR, r)].value, ("", None))
        self.assertEqual(wb["Profitability"]["C%d" % LEC].value, "—")        # Lectura sin datos
        self.assertEqual(wb["Profitability"]["C%d" % (LEC + 2)].value, "—")  # tampoco hay máximo
        self.assertEqual(wb["Profitability"]["C%d" % CAL_AREA].value, "–")   # sin calificación: raya, no un cero
        self.assertEqual(wb["Market"]["C%d" % LEC].value, "—")               # Market sin precio ni datos: la hoja existe, vacía y explicada

    def test_cero_acciones_y_un_anio(self):
        casos = self.casos()
        h = abrir(X.exportar_analisis(casos["cero acciones"]))["Dashboard"]
        self.assertEqual(h[IV].value, 0)
        self.assertEqual(h[VEREDICTO].value, "REVISAR")
        wb = abrir(X.exportar_analisis(casos["un año"]), valores=False)
        self.assertEqual(wb["Resultados"]["D5"].value, "Δ 2023")
        self.assertIsNone(wb["Resultados"]["D6"].value)         # con un año no hay Δ ni CAGR (serían referencias circulares)
        self.assertIsNone(wb["Resultados"]["E6"].value)

    def test_un_texto_nunca_se_vuelve_formula(self):
        e = self.casos()["textos raros"]
        L = X._libro_analisis(e)
        wb = abrir(L.bytes(), valores=False)
        self.assertEqual(wb["Dashboard"][TICKER].value, "=1+1")
        self.assertEqual(wb["Dashboard"][TICKER].data_type, "s")
        self.assertEqual(wb["Resultados"]["B7"].value, "=SUM(A1:A9)")
        self.assertEqual(wb["Resultados"]["B7"].data_type, "s")
        V = valuacion.valuacion(e)                              # lo elegido no es válido: mismas salidas que la app
        h = abrir(L.bytes())["Dashboard"]
        self.assertTrue(cerca(h[IV].value, V["iv"]), (h[IV].value, V["iv"]))


# ------------------------------------------------------------------ la cartera
CARTERA = {
    "perfil": {"nombre": "Prueba", "residencia": "MX"},
    "cuentas": [{"id": "c1", "nombre": "Casa de bolsa", "pais": "MX", "tipo": "bolsa", "moneda": "MXN"},
                {"id": "c2", "nombre": "Broker USA", "pais": "US", "tipo": "bolsa", "moneda": "USD"}],
    "operaciones": [
        {"id": "o1", "fecha": "2026-01-10", "tipo": "compra", "cuenta": "c2", "ticker": "MU", "cantidad": 10, "precio": 100.0, "comision": 1.5, "moneda": "USD", "tc": 18.0,
         "retencion_ext": None, "retencion_local": None, "nota": "primera"},
        {"id": "o2", "fecha": "2026-06-01", "tipo": "venta", "cuenta": "c2", "ticker": "MU", "cantidad": 4, "precio": 150.0, "comision": 1.0, "moneda": "USD", "tc": 19.0,
         "retencion_ext": None, "retencion_local": None, "nota": "=cmd|' /C calc'!A0"},
        {"id": "o3", "fecha": "2026-03-15", "tipo": "dividendo", "cuenta": "c2", "ticker": "MU", "cantidad": 10, "precio": 0.5, "comision": 0, "moneda": "USD", "tc": 18.5,
         "retencion_ext": 0.5, "retencion_local": 0.25, "nota": ""},
        {"id": "o4", "fecha": "2026-02-01", "tipo": "compra", "cuenta": "c1", "ticker": "WALMEX", "cantidad": 100, "precio": 60.0, "comision": 15.0, "moneda": "MXN", "tc": None,
         "retencion_ext": None, "retencion_local": None, "nota": None},
    ],
}
POSICIONES = [{"cuenta": "c2", "ticker": "MU", "acciones": 6, "costo_promedio": 100.15, "moneda": "USD", "costo_local": 10816.2},
              {"cuenta": "c1", "ticker": "WALMEX", "acciones": 100, "costo_promedio": 60.15, "moneda": "MXN", "costo_local": 6015.0}]
IMPUESTOS = {"residencia": "MX", "anio": 2026, "moneda": "MXN",
             "regimenes": [
                 {"clave": "ext", "titulo": "Ganancias en el extranjero", "explicacion": "10% sobre la ganancia", "base": 3795.2, "impuesto": 379.52, "retenido": 0, "por_pagar": 379.52,
                  "detalle": [{"op_id": "o2", "tipo": "venta", "fecha": "2026-06-01", "ticker": "MU", "cantidad": 4, "costo": 7210.8, "producto": 11381.0, "ganancia": 4170.2}], "avisos": ["Revisa el tipo de cambio."]},
                 {"clave": "div", "titulo": "Dividendos del extranjero", "explicacion": "Se acumulan", "base": 92.5, "impuesto": 27.75, "retenido": 9.25, "por_pagar": 18.5,
                  "detalle": [{"tipo": "dividendo", "fecha": "2026-03-15", "ticker": "MU", "bruto": 92.5, "costo": 0, "producto": 92.5, "ganancia": 92.5}], "avisos": []}],
             "avisos": ["Faltan operaciones de 2025."], "nota": "Estimado con tus operaciones; no es asesoría fiscal."}


class Cartera(unittest.TestCase):
    def test_cartera_completa(self):
        L = X._libro_cartera(CARTERA, POSICIONES, IMPUESTOS, 2026)
        datos = X.exportar_cartera(CARTERA, POSICIONES, IMPUESTOS, 2026)
        revisar_libro(self, L, datos)
        wb = abrir(datos)
        self.assertEqual(wb.sheetnames, ["Operaciones", "Posiciones", "Ganancias", "Dividendos", "Impuestos"])
        for ws in wb.worksheets:
            self.assertFalse(ws.sheet_view.showGridLines)
            self.assertFalse(ws.sheet_view.showRowColHeaders)
            self.assertIn(ws["A1"].fill.fgColor.rgb[-6:], (X.C["bg"], X.C["editBg"]))
            self.assertEqual(ws.column_dimensions["A"].fill.fgColor.rgb[-6:], X.C["bg"])
            self.assertEqual(ws.freeze_panes, "A6" if ws.title == "Impuestos" else "C6")     # título en el 4, encabezados en el 5, datos desde el 6
        o = wb["Operaciones"]
        self.assertEqual([c.value for c in o[5]][1:13], ["FECHA", "TIPO", "CUENTA", "TICKER", "CANTIDAD", "PRECIO", "COMISIÓN", "MONEDA", "TIPO DE CAMBIO", "TOTAL", "TOTAL MXN", "NOTA"])
        self.assertEqual([o["B%d" % r].value for r in range(6, 10)], ["2026-06-01", "2026-03-15", "2026-02-01", "2026-01-10"])   # la más nueva primero
        self.assertEqual(o.auto_filter.ref, "B5:M9")
        self.assertEqual([o["%s6" % c].value for c in "CDEFGHIJ"], ["venta", "Broker USA", "MU", 4, 150, 1, "USD", 19])
        self.assertAlmostEqual(o["K6"].value, 599.0)            # venta: 4 × 150 − 1
        self.assertAlmostEqual(o["L6"].value, 599.0 * 19)
        self.assertAlmostEqual(o["K9"].value, 1001.5)           # compra: 10 × 100 + 1.5
        self.assertAlmostEqual(o["K8"].value, 6015.0)
        self.assertAlmostEqual(o["L8"].value, 6015.0)           # misma moneda que la local: tipo de cambio 1
        self.assertIsNone(o["J8"].value)
        self.assertEqual(o["M6"].value, "=cmd|' /C calc'!A0")
        self.assertEqual(abrir(datos, valores=False)["Operaciones"]["M6"].data_type, "s")      # la nota es texto, no fórmula
        p = wb["Posiciones"]
        self.assertEqual([p["%s6" % c].value for c in "BCDEFG"], ["Broker USA", "MU", 6, 100.15, "USD", 10816.2])
        self.assertEqual(abrir(datos, valores=False)["Posiciones"]["G8"].value, "=SUM(G6:G7)")
        self.assertAlmostEqual(p["G8"].value, 16831.2)
        g = wb["Ganancias"]
        self.assertEqual([g["%s6" % c].value for c in "BCDEFGH"], ["2026-06-01", "MU", 4, 7210.8, 11381, 4170.2, "Ganancias en el extranjero"])
        self.assertEqual(g["B7"].value, "TOTAL")
        self.assertAlmostEqual(g["G7"].value, 4170.2)
        d = wb["Dividendos"]
        self.assertEqual([d["%s6" % c].value for c in "BCDE"], ["2026-03-15", "Broker USA", "MU", "USD"])
        self.assertEqual([d["%s6" % c].value for c in "FGHIJ"], [5, 0.5, 0.25, 4.25, 18.5])
        self.assertAlmostEqual(d["K6"].value, 92.5)
        self.assertAlmostEqual(d["L7"].value, 4.25 * 18.5)
        i = wb["Impuestos"]
        self.assertEqual([i["%s6" % c].value for c in "BCDEF"], ["Ganancias en el extranjero", 3795.2, 379.52, 0, 379.52])
        self.assertEqual(i["B8"].value, "TOTAL")
        self.assertAlmostEqual(i["D8"].value, 407.27)
        self.assertAlmostEqual(i["F8"].value, 398.02)
        self.assertEqual(abrir(datos, valores=False)["Impuestos"]["F8"].value, "=SUM(F6:F7)")
        textos = [str(c.value) for fila in i.iter_rows(min_row=9, max_row=30, min_col=2, max_col=2) for c in fila if c.value]
        self.assertIn("•  Faltan operaciones de 2025.", textos)
        self.assertIn("•  Ganancias en el extranjero: Revisa el tipo de cambio.", textos)
        self.assertTrue(any("no es asesoría fiscal" in t for t in textos))

    def test_cartera_vacia(self):
        for cartera, posiciones, impuestos in (({}, [], None), ({"perfil": {}, "cuentas": [], "operaciones": []}, [], None), (None, None, {}),
                                               (CARTERA, [], {"regimenes": [], "avisos": []}), ({"operaciones": [{}, None, {"tipo": "dividendo"}]}, [{}], {"regimenes": [{}]})):
            L = X._libro_cartera(cartera, posiciones, impuestos, 2026)
            datos = L.bytes()
            revisar_libro(self, L, datos)
            wb = abrir(datos)
            self.assertEqual(wb.sheetnames, ["Operaciones", "Posiciones", "Ganancias", "Dividendos", "Impuestos"])
            self.assertEqual(wb["Impuestos"]["C%d" % (7 + max(len((impuestos or {}).get("regimenes") or []), 1) - 1)].value, 0)
        wb = abrir(X.exportar_cartera({}, [], None, 2026))
        self.assertEqual(wb["Operaciones"]["B6"].value, "Todavía no hay operaciones.")
        self.assertEqual(wb["Impuestos"]["B6"].value, "Sin cálculo de impuestos para 2026.")
        textos = [str(c.value) for fila in wb["Impuestos"].iter_rows(min_row=7, max_row=20, min_col=2, max_col=2) for c in fila if c.value]
        self.assertTrue(any("no es asesoría fiscal" in t for t in textos))


# ------------------------------------------------------------------ la hoja Market: lo mismo que valuacion.mercado()
class Mercado(Base):
    """Market cap, P/E, P/S, P/B, P/FCF, EV/EBITDA, EV/Sales y rendimientos por año fiscal y «Hoy», con fórmulas vivas."""

    def comparar(self, e, minimo=1):
        L = X._libro_analisis(e)
        datos = L.bytes()
        revisar_libro(self, L, datos)
        ws, wf = abrir(datos)["Market"], abrir(datos, valores=False)["Market"]
        D = L.donde["Market"]
        precio = (e.get("ultimoPrecio") or {}).get("p") or (e.get("resumen") or {}).get("precio")
        M = valuacion.mercado(e, precio)
        n = len(M["anios"])
        self.assertEqual([ws.cell(row=X.A_LEC + 1, column=7 + j).value for j in range(n + 1)], M["lab"])
        iguales = 0
        filas = [(D["metricas"][nombre], M[k], nombre) for nombre, k in MERCADO.items()]
        filas += [(D["componentes"]["precio"], M["precio"], "precio"), (D["componentes"]["ev"], M["ev"], "ev"), (D["componentes"]["ebitda"], M["ebitda"], "ebitda")]
        for fila, serie, nombre in filas:
            for j in range(n + 1):
                v = ws.cell(row=fila, column=7 + j).value
                if serie[j] is None:
                    self.assertIn(v, ("", None), (nombre, M["lab"][j], v))
                else:
                    self.assertTrue(cerca(v, serie[j]), (nombre, M["lab"][j], v, serie[j]))
                    iguales += 1
                if nombre != "precio" or j == n:                                         # todo es fórmula; el cierre de cada año es un dato editable
                    self.assertTrue(str(wf.cell(row=fila, column=7 + j).value).startswith("="), (nombre, j))
        self.assertGreaterEqual(iguales, minimo)
        self.assertEqual(len(D["metricas"]), 11)
        return L, ws, M

    def test_mu_igual_que_el_motor(self):
        e = self.necesita_mu()
        L, ws, M = self.comparar(e, minimo=60)                  # trae 5 años de cierres diarios: 2021–2025 y «Hoy»
        self.assertEqual(M["falta"], [])
        self.assertTrue(cerca(ws["C%d" % X.A_MET].value, M["cap"][-1]))          # la lista de la izquierda: «Hoy»
        e["ultimoPrecio"]["p"] *= 1.5                           # otro precio en el Dashboard: cambia «Hoy», no los años
        self.comparar(e, minimo=60)
        e["ultimoPrecio"], e["resumen"] = None, None            # sin precio de hoy
        L, ws, M = self.comparar(e, minimo=40)
        self.assertIn("Sin precio de hoy.", M["falta"])

    def test_cierre_fiscal_splits_y_precios_mensuales(self):
        e = self.necesita_mu()                                  # año fiscal a agosto, cierres mensuales y un split 2 a 1 en 2020
        e["cierreFiscal"] = {"mes": 8}
        e["preciosMes"] = [{"f": "%d-08-31" % (2017 + i), "c": 30.0 + 7.5 * i} for i in range(10)]
        e["preciosMesMeta"] = {"ticker": "MU", "moneda": "USD", "splits": [{"f": "2020-06-01", "r": 2}]}
        ids = {p["l"] for p in e["mapeo"]["shares"]}            # antes del split se reportaba la mitad de acciones
        for l in e["estados"]["is"] + e["estados"]["bs"] + e["estados"]["cf"]:
            if l["id"] in ids:
                for a in ("2017", "2018", "2019"):
                    l["v"][a] = l["v"][a] / 2
        L, ws, M = self.comparar(e, minimo=150)
        self.assertEqual(M["mes"], 8)
        self.assertTrue(any(M["ajuste"]))                       # el motor llevó acciones viejas a la base de hoy; el libro da lo mismo
        self.assertIn("agosto", str(ws["B5"].value))

    def test_dnut_sin_historico_y_con_trimestres(self):
        e = copy.deepcopy(self.dnut)
        L, ws, M = self.comparar(e, minimo=13)                  # sin cierres por año guardados: solo «Hoy» (y payout, que no usa precio)
        self.assertTrue(any("Falta el histórico de precios" in f for f in M["falta"]))
        self.assertIn("Sin precio histórico guardado", str(ws["B5"].value))
        r0 = L.donde["Market"]["trimestres"]                    # sus trimestres: precio ÷ utilidad de los últimos 4
        q = sorted(e["trimestral"], key=lambda t: t["periodo"])
        self.assertEqual(ws["F%d" % r0].value, q[0]["periodo"])
        self.assertIn(ws["J%d" % r0].value, ("", None))        # con menos de 4 trimestres no hay PER
        self.assertTrue(cerca(ws["J%d" % (r0 + 3)].value, q[3]["precio"] / sum(t["eps"] for t in q[:4])))
        sin = dict(e, trimestral=[])
        self.assertIsNone(X._libro_analisis(sin).donde["Market"]["trimestres"])

    def test_el_dashboard_lleva_a_market(self):
        e = copy.deepcopy(self.dnut)
        wb = abrir(X.exportar_analisis(e), valores=False)
        h = wb["Dashboard"]
        i = [a for a, _ in X.AREAS].index("Market")
        celdas = [c for fila in h.iter_rows(min_row=CAL_FILA + i, max_row=CAL_FILA + i) for c in fila if getattr(c, "hyperlink", None) is not None]
        self.assertTrue(celdas and all(c.hyperlink.location == "'Market'!A1" for c in celdas), [c.coordinate for c in celdas])
        self.assertEqual(celdas[0].value, "Market")
        self.assertEqual(len(wb["Market"]._charts), 1)
        self.assertEqual(len(wb["Market"].data_validations.dataValidation), 1)


# ------------------------------------------------------------------ el diseño, medido como lo pinta Excel
@unittest.skipUnless(os.path.isfile(REVISOR), "el revisor de geometría (src/revisar_excel_v1.py) solo está en la copia de desarrollo")
class Geometria(Base):
    """Ningún texto cortado, ningún ####, ninguna gráfica encimada ni fuera de su panel, nada fuera de la página: ni con
    las fuentes del diseño (Calibri y Consolas) ni con las de reserva (Arial o Segoe UI y Courier New, más anchas)."""

    def revisar(self, datos):
        sys.path.insert(0, os.path.dirname(REVISOR))
        import revisar_excel_v1 as RV
        carpeta = tempfile.mkdtemp()
        try:
            ruta = os.path.join(carpeta, "libro.xlsx")
            with open(ruta, "wb") as f:
                f.write(datos)
            res = RV.revisar(ruta)
        finally:
            shutil.rmtree(carpeta, ignore_errors=True)
        malos = [(hoja, k, x) for hoja, R, _ in res for k in R for x in R[k]]
        self.assertEqual(malos, [], "%d problemas de geometría" % len(malos))
        for hoja, _, info in res:
            self.assertEqual(info["ancho_px"], X.MARGEN * 2 + X.PX_PAG, hoja)             # llena la página y no se pasa
        return res

    def test_analisis_sin_problemas(self):
        for e in [x for x in (self.mu, self.dnut) if x]:
            res = self.revisar(X.exportar_analisis(e))
            self.assertEqual(len(res), 16)
            for hoja, _, info in res:                                                    # la vista principal de cada hoja cabe en 1480 × 590 px
                self.assertIn("«PrimeraPantalla»", info["primera"], hoja)
                self.assertLessEqual(info["primera_px"][2], 1480, hoja)
                self.assertLessEqual(info["primera_px"][3], 590, hoja)
            dash = [info for hoja, _, info in res if hoja == "Dashboard"][0]
            self.assertEqual(dash["alto_px"], dash["primera_px"][1])                     # el Dashboard entero es una sola pantalla

    def test_pocos_anios_y_vacio(self):
        tres = copy.deepcopy(self.dnut)
        tres["anios"] = tres["anios"][-3:]
        uno = copy.deepcopy(self.dnut)
        uno["anios"] = uno["anios"][-1:]
        for e in (tres, uno, mw.analisis_nuevo("ZZZ", "Prueba", "", "USD", 1000000), {}):
            self.revisar(X.exportar_analisis(e))

    def test_cartera_sin_problemas(self):
        self.revisar(X.exportar_cartera(CARTERA, POSICIONES, IMPUESTOS, 2026))
        self.revisar(X.exportar_cartera({}, [], None, 2026))


# ------------------------------------------------------------------ varios análisis en un .zip
class Varios(Base):
    def test_zip_con_un_libro_por_analisis(self):
        otro = dict(copy.deepcopy(self.dnut), ticker="a/b:c")
        sin = mw.analisis_nuevo("", "Sin ticker", "", "USD", 1)
        z = zipfile.ZipFile(io.BytesIO(X.exportar_varios([self.dnut, self.dnut, otro, sin, self.dnut])))
        self.assertEqual(z.namelist(), ["Meisterwerk_DNUT.xlsx", "Meisterwerk_DNUT_2.xlsx", "Meisterwerk_A_B_C.xlsx", "Meisterwerk_SIN_TICKER.xlsx", "Meisterwerk_DNUT_3.xlsx"])
        self.assertIsNone(z.testzip())
        for nombre in z.namelist()[:2]:
            self.assertEqual(abrir(z.read(nombre)).sheetnames, HOJAS)
        self.assertEqual(zipfile.ZipFile(io.BytesIO(X.exportar_varios([]))).namelist(), [])


# ------------------------------------------------------------------ cruce con la librería `formulas` (solo desarrollo)
@unittest.skipUnless(HAY_FORMULAS, "la librería `formulas` no está instalada (solo se usa para este cruce)")
class Cruce(Base):
    """Calcula el libro con una librería independiente y compara cada sombra: números a 1e-9, textos iguales.

    Diferencias conocidas de TEXT() en esa librería (Excel muestra lo que dice la sombra):
      1. formato con dos secciones «+0.0%;-0.0%»: la librería pone mal el signo ("-134.7%" para un positivo, "--10.4%" para un negativo);
      2. un cero negativo (−0.0) con «0.0%»: la librería escribe "-0.0%", Excel "0.0%";
      3. «#,##0» con un valor menor que mil: la librería deja una coma al final ("0,").
    """

    def diferencia_conocida(self, formula, sombra, lib):
        if "TEXT(" not in formula or not isinstance(sombra, str) or not isinstance(lib, str):
            return False
        if '"+0.0%;-0.0%"' in formula and lib.lstrip("+-") == sombra.lstrip("+-"):
            return True                                                     # 1
        if lib == "-" + sombra and not re.search(r"[1-9]", sombra):
            return True                                                     # 2
        return '"#,##0"' in formula and lib == sombra + ","                # 3

    def cruzar(self, e):
        L = X._libro_analisis(e)
        carpeta = tempfile.mkdtemp()
        try:
            ruta = os.path.join(carpeta, "libro.xlsx")
            with open(ruta, "wb") as f:
                f.write(L.bytes(con_valores=False))
            sol = formulas.ExcelModel().loads(ruta).finish().calculate()
            wb = openpyxl.load_workbook(ruta)
        finally:
            shutil.rmtree(carpeta, ignore_errors=True)
        malos, conocidas = [], 0
        for (hoja, celda), s in L.sombras.items():
            r = sol.get("'[libro.xlsx]%s'!%s" % (hoja.upper(), celda))
            if r is None:
                malos.append((hoja, celda, s, "la librería no la calculó"))
                continue
            x = r.value
            try:
                x = x[0][0]
            except Exception:
                pass
            x = x.item() if hasattr(x, "item") else x
            if isinstance(s, X.Err):
                bien = str(x) == str(s)
            elif isinstance(s, str):
                x = "" if str(x) == "empty" else str(x)
                bien = x == s
                if not bien and self.diferencia_conocida(str(wb[hoja][celda].value), s, x):
                    bien, conocidas = True, conocidas + 1
            else:
                bien = not isinstance(x, bool) and cerca(x, s) or (isinstance(x, (int, float)) and x == s == 0)
            if not bien:
                malos.append((hoja, celda, s, x))
        self.assertEqual(malos, [], "%d sombras distintas a la librería" % len(malos))
        return len(L.sombras), conocidas

    def test_cruce_mu(self):
        total, conocidas = self.cruzar(self.necesita_mu())
        self.assertGreater(total, 2000)
        self.assertLessEqual(conocidas, 2)

    def test_cruce_dnut(self):
        total, conocidas = self.cruzar(self.dnut)
        self.assertGreater(total, 2000)
        self.assertLessEqual(conocidas, 3)

    def test_cruce_variantes(self):
        e = copy.deepcopy(self.dnut)
        e["anios"] = e["anios"][-3:]
        e["sel"].update({"periodo": 10, "metodo": "Cash Flow", "tipo": "Cashflows", "inicial": "Net Income", "escenario": "Pesimista"})
        e.update({"ultimoPrecio": None, "resumen": None, "precios": [], "compatExcel": False})
        self.cruzar(e)
        self.cruzar(mw.analisis_nuevo("ZZZ", "Prueba", "", "USD", 1000000))
        e = copy.deepcopy(self.dnut)
        e["anios"] = e["anios"][-1:]
        self.cruzar(e)


if __name__ == "__main__":
    unittest.main(verbosity=1)
