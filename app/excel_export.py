# -*- coding: utf-8 -*-
"""Meisterwerk → Excel: un análisis (o la cartera) como libro de Excel con el diseño de la app (Latón, sin cuadrícula).

Análisis · hojas: Guía · Dashboard (precio, valuación editable y calificaciones) · Ver cálculo (DCF año por año) ·
Resultados · Balance · Flujo · las 9 áreas de análisis (Market: razones de mercado por año fiscal y «Hoy», con el precio
de cierre de cada año editable) · Cableado (qué línea de los estados alimenta cada cuenta estándar).
Todo con fórmulas vivas: si cambias un supuesto, un dato de los estados o una calificación, se recalcula igual que en la app.

Cartera · hojas: Operaciones · Posiciones · Ganancias · Dividendos · Impuestos.

Diseño (v3) · una sola página para todas las hojas, pensada para que la vista principal de cada hoja quepa SIN barras
en una portátil de 1920×1080 con Windows al 125 % (≈1 480 × 590 px de cuadrícula): la página mide 1 610 px (53 módulos de
30 px entre dos márgenes de 10) y se guarda al 90 % de zoom → 1 449 px en pantalla; la primera pantalla de cada hoja mide
a lo más 655 px de alto (590 ÷ 0.9). Todas las columnas son múltiplos de 10 px: al 90 % dan píxeles enteros.
El Dashboard y la Guía usan los módulos sueltos y combinan celdas para cada caja; las tablas largas (estados, áreas,
Cableado, Ver cálculo, cartera) usan columnas reales, sin combinar, para que se puedan editar y pegar datos.
Fuentes: Calibri (texto) y Consolas (números): vienen con Excel en Windows y en Mac.
Las gráficas van ancladas a dos celdas (ocupan exactamente su panel aunque cambien los píxeles de la computadora).
Cada hoja guarda el nombre «PrimeraPantalla» (su vista principal); src/revisar_excel_v1.py comprueba que quepa y revisa
la geometría (texto cortado, ####, gráficas encimadas) sin abrir Excel.

Cada fórmula se guarda junto con su valor ya calculado (su «sombra»): la «vista protegida» de Excel no recalcula, y así
de todos modos se ven los números y los textos. La sombra se calcula aquí mismo, en Python, al escribir cada fórmula.

No necesita instalar nada: openpyxl viene en la carpeta _vendor (ver _vendor/LEEME.md).

    exportar_analisis(e)                                   -> bytes de un .xlsx
    exportar_cartera(cartera, posiciones, impuestos, anio) -> bytes de un .xlsx
    exportar_varios(lista_de_analisis)                     -> bytes de un .zip con un libro por análisis
"""
import datetime
import html
import io
import math
import os
import re
import sys
import zipfile
from decimal import ROUND_HALF_UP, Decimal
from xml.sax.saxutils import escape

# ---------------------------------------------------------------- openpyxl incluido (sin pip)
_VENDOR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_vendor")
if _VENDOR in sys.path:
    sys.path.remove(_VENDOR)
sys.path.insert(0, _VENDOR)
# openpyxl usa lxml/defusedxml si la computadora los tiene; aquí se apagan para que se comporte igual en todas
_ENV = {k: os.environ.get(k) for k in ("OPENPYXL_LXML", "OPENPYXL_DEFUSEDXML")}
os.environ.update({k: "False" for k in _ENV})
try:
    from openpyxl import Workbook
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
    from openpyxl.cell.rich_text import CellRichText, TextBlock
    from openpyxl.cell.text import InlineFont
    from openpyxl.chart import LineChart, RadarChart, Reference
    from openpyxl.chart.series import SeriesLabel
    from openpyxl.chart.shapes import GraphicalProperties
    from openpyxl.chart.text import RichText
    from openpyxl.drawing.line import LineProperties
    from openpyxl.drawing.spreadsheet_drawing import AnchorMarker, TwoCellAnchor
    from openpyxl.drawing.text import CharacterProperties, Paragraph, ParagraphProperties
    from openpyxl.drawing.text import Font as FuenteDibujo
    from openpyxl.formatting.rule import FormulaRule
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import column_index_from_string
    from openpyxl.utils import get_column_letter as COL
    from openpyxl.workbook.defined_name import DefinedName
    from openpyxl.worksheet.datavalidation import DataValidation
    from openpyxl.worksheet.dimensions import ColumnDimension
    from openpyxl.worksheet.hyperlink import Hyperlink
    from openpyxl.worksheet.properties import PageSetupProperties  # noqa: F401
finally:
    for _k, _v in _ENV.items():
        if _v is None:
            os.environ.pop(_k, None)
        else:
            os.environ[_k] = _v

try:                        # el motor de la app: de ahí salen el precio de cierre de cada año y la conversión de moneda de Market
    if os.path.dirname(os.path.abspath(__file__)) not in sys.path:
        sys.path.append(os.path.dirname(os.path.abspath(__file__)))
    import valuacion as _VAL
except Exception:           # sin el motor a la mano, Market sale solo con la columna «Hoy»
    _VAL = None

# ---------------------------------------------------------------- marca (paleta Latón de la app)
C = {"bg": "0B0D10", "panel": "14171B", "panel2": "101317", "head": "1C2026", "line": "2A2F36", "line2": "1E2228", "ink": "E9ECEF",
     "ink2": "B2B8C0", "mu": "858C96", "edit": "F2CF6B", "editBg": "050607", "editBd": "3E4550", "acc": "C9A45C", "accDeep": "8F7136",
     "good": "3FC380", "bad": "F25F5C", "warn": "F0A830", "sel": "2A2410", "selTx": "F0A830"}
# Fuentes: las que trae Excel en Windows y en Mac (una fuente que falta se sustituye por otra más ancha y el texto se corta)
F_TIT = "Calibri"
F_TXT = "Calibri"
F_NUM = "Consolas"
# ---- la rejilla de la página (igual en todas las hojas)
U = 30          # px de un módulo
PAG = 53        # módulos de la página: 53 × 30 = 1 590 px
PX_PAG = U * PAG
MARGEN = 10     # px de la columna A y de la columna que cierra la página
ZOOM = 90       # zoom guardado: 1 610 px de página × 0.9 = 1 449 px en pantalla (caben en 1 480)
ALTO = 18       # px de un renglón normal (13.5 pt)
ALTO_T = 20     # px de un renglón de las tablas largas
PX_ANIO = 100   # px de una columna de año: cabe 195,991,623 en Consolas 10 y en su fuente de reserva
ALTO_VISTA = 655    # px de hoja que caben a lo alto en la primera pantalla (590 ÷ 0.9)

_FILLS = {}


def fill(c):
    if c not in _FILLS:
        _FILLS[c] = PatternFill("solid", fgColor=C[c])
    return _FILLS[c]


lado = lambda c, est="thin": Side(style=est, color=C[c])
# «big»: miles de millones con B, lo demás en millones con M (también los negativos: -5.83B)
FMT = {"pct": '0.0%', "x": '0.00"x"', "dias": '0" d"', "num": '#,##0', "dinero": '#,##0.00',
       "big": '[>=1000000000]#,##0.00,,,"B";[<=-1000000000]-#,##0.00,,,"B";#,##0.00,,"M"',
       "ps": '#,##0.000', "pct2": '0.00%', "var": '0.0%', "n": '0.##', "cant": '#,##0.####', "precio": '#,##0.00##', "tc": '0.0000'}
ESCS = ["Optimista", "Normal", "Pesimista"]
SUP_DEF = {"g10": 0.08, "g5": 0.1, "dr": 0.12, "tm": 15, "mos": 0.2, "dy": 0, "bb": 0, "nm": 0.1}
MESES = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]   # como %b del prototipo, sin depender del idioma del sistema


def fmt_monto(valores):
    """Formato para un renglón de montos: completo (#,##0) si cabe en una columna de año; si no, abreviado (1.34B)."""
    nums = [v for v in valores if isinstance(v, (int, float)) and not isinstance(v, bool)]
    return FMT["big"] if nums and max(len("{:,.0f}".format(v)) for v in nums) > 11 else FMT["num"]


def fnt(color="ink", size=10, bold=False, name=F_TXT, italic=False):
    return Font(name=name, size=size, bold=bold, color=C[color], italic=italic)


def fnum(color="ink", size=10, bold=False):
    return Font(name=F_NUM, size=size, bold=bold, color=C[color])


def ETQ(color="mu"):
    """Etiqueta chica en mayúsculas."""
    return Font(name=F_TIT, size=9, bold=True, color=C[color])


IZQ = Alignment(horizontal="left", vertical="center", indent=1)
IZQ0 = Alignment(horizontal="left", vertical="center")
DER = Alignment(horizontal="right", vertical="center")
DER1 = Alignment(horizontal="right", vertical="center", indent=1)
CEN = Alignment(horizontal="center", vertical="center")
AJU = Alignment(horizontal="left", vertical="center", indent=1, wrap_text=True)
AJU_A = Alignment(horizontal="left", vertical="top", indent=1, wrap_text=True)

# ---- cuánto mide un texto (para decidir cuándo ajustarlo en dos líneas o recortarlo): por carácter, el más ancho entre
#      Calibri, Arial y Segoe UI, en milésimas de em. Es a propósito conservador: si falta Calibri, de todos modos cabe.
_CAR = ' !"#$%&\'()*+,-./0123456789:;<=>?@ABCDEFGHIJKLMNOPQRSTUVWXYZ[\\]^_`abcdefghijklmnopqrstuvwxyz{|}~¡¿°·«»±×÷ÁÉÍÓÚÑÜáéíóúñü€–—…‹›−≤Δ●'
_ANC = dict(zip(_CAR, (278, 326, 401, 591, 556, 889, 800, 230, 333, 333, 498, 684, 278, 400, 278, 390, 556, 556, 556, 556, 556, 556, 556, 556, 556, 556, 278, 278, 684,
                       684, 684, 556, 1015, 667, 667, 722, 722, 667, 611, 778, 722, 278, 500, 667, 556, 898, 748, 778, 667, 778, 722, 667, 611, 722, 667, 944, 667, 667,
                       611, 307, 386, 307, 684, 556, 333, 556, 588, 500, 589, 556, 313, 589, 566, 242, 242, 500, 242, 861, 566, 586, 588, 589, 349, 500, 339, 566, 500,
                       723, 500, 500, 500, 334, 460, 334, 684, 333, 611, 400, 333, 556, 556, 684, 684, 684, 667, 667, 278, 778, 722, 748, 722, 556, 556, 278, 586, 566,
                       566, 566, 556, 556, 1000, 1000, 339, 339, 684, 685, 668, 604)))


def ancho_txt(s, pt=11, negrita=False):
    """Ancho en píxeles de un texto (al 100 %), con holgura."""
    return sum(_ANC.get(ch, 1000 if ord(ch) > 0x2000 else 600) for ch in str(s)) / 1000.0 * pt * 96 / 72 * (1.08 if negrita else 1.03)


def lineas_txt(s, px, pt=11, negrita=False):
    """En cuántas líneas queda un texto ajustado a `px` píxeles (corte por palabras, como Excel)."""
    n = 0
    for parrafo in str(s).split("\n"):
        act, n = "", n + 1
        for palabra in parrafo.split(" "):
            prueba = (act + " " + palabra) if act else palabra
            if ancho_txt(prueba, pt, negrita) <= px or not act:
                act = prueba
            else:
                n, act = n + 1, palabra
    return n


def recortar(s, px, pt=11, negrita=False):
    """El texto, o su principio con «…», para que quepa en `px` píxeles."""
    s = str(s)
    if ancho_txt(s, pt, negrita) <= px:
        return s
    while s and ancho_txt(s + "…", pt, negrita) > px:
        s = s[:-1]
    return s.rstrip() + "…"


# ---------------------------------------------------------------- Excel en Python (para las sombras)
class Err(str):
    """Un error de Excel (#DIV/0!, #N/A…) como valor."""


DIV0, NA, VALUE, NUM, REF = Err("#DIV/0!"), Err("#N/A"), Err("#VALUE!"), Err("#NUM!"), Err("#REF!")
_ES_NUMERO = re.compile(r"^\s*[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?\s*$")


def es_err(x):
    return isinstance(x, Err)


def es_num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def numero(x):
    """El dato como número limpio (finito) o None."""
    return x if es_num(x) and math.isfinite(x) else None


def _a_num(x):
    """Como Excel convierte un operando: celda vacía = 0, texto no numérico = #VALUE!."""
    if es_err(x):
        return x
    if x is None:
        return 0
    if isinstance(x, bool):
        return int(x)
    if es_num(x):
        return x
    return float(x) if _ES_NUMERO.match(str(x)) else VALUE


def pot(a, b):
    if a == 0 and b == 0:
        raise ValueError("0^0")
    return a ** b


def ar(fn, *args):
    """Aritmética de Excel: convierte operandos, propaga el primer error y traduce división entre cero y desbordes."""
    xs = []
    for a in args:
        a = _a_num(a)
        if es_err(a):
            return a
        xs.append(a)
    try:
        r = fn(*xs)
    except ZeroDivisionError:
        return DIV0
    except (OverflowError, ValueError):
        return NUM
    if isinstance(r, complex) or r != r or r in (math.inf, -math.inf):
        return NUM
    return r


def iferror(v, alt):
    return alt if es_err(v) else v


def _cmp(a, b):
    """Comparación de Excel: número < texto < lógico; el texto no distingue mayúsculas; vacío = 0 o ""."""
    if es_err(a):
        return a
    if es_err(b):
        return b
    vacio = lambda otro: "" if isinstance(otro, str) else False if isinstance(otro, bool) else 0
    if a is None:
        a = vacio(b)
    if b is None:
        b = vacio(a)
    rango = lambda x: 2 if isinstance(x, bool) else 1 if isinstance(x, str) else 0
    if rango(a) != rango(b):
        return -1 if rango(a) < rango(b) else 1
    if isinstance(a, str):
        a, b = a.casefold(), b.casefold()
    return (a > b) - (a < b)


def _rel(prueba):
    def f(a, b):
        c = _cmp(a, b)
        return c if es_err(c) else prueba(c)
    return f


eq, lt, gt, le, ge = _rel(lambda c: c == 0), _rel(lambda c: c < 0), _rel(lambda c: c > 0), _rel(lambda c: c <= 0), _rel(lambda c: c >= 0)


def si(cond, a, b):
    """IF: una condición con error da ese error."""
    return cond if es_err(cond) else (a if cond else b)


def n_(x):
    """N(): número tal cual, texto y vacío = 0."""
    return x if es_err(x) else int(x) if isinstance(x, bool) else x if es_num(x) else 0


def suma(vals):
    t = 0
    for v in vals:
        if es_err(v):
            return v
        if es_num(v):
            t += v
    return t


def _extremo(fn, vals):
    nums = []
    for v in vals:
        if es_err(v):
            return v
        if es_num(v):
            nums.append(v)
    return fn(nums) if nums else 0


def coincidir(x, vals):
    """MATCH(x, rango, 0): posición (desde 1) o #N/A."""
    if es_err(x):
        return x
    for i, v in enumerate(vals, start=1):
        if es_err(v):
            continue
        if es_num(x) and es_num(v) and x == v:
            return i
        if isinstance(x, str) and isinstance(v, str) and x.casefold() == v.casefold():
            return i
    return NA


def indice(vals, i):
    """INDEX(rango de una fila o columna, i)."""
    i = _a_num(i)
    if es_err(i):
        return i
    i = int(i)
    if i < 1:
        return VALUE
    return vals[i - 1] if i <= len(vals) else REF


def cat(*partes):
    """El operador & de Excel."""
    out = []
    for p in partes:
        if es_err(p):
            return p
        if p is None:
            p = ""
        elif isinstance(p, bool):
            p = "TRUE" if p else "FALSE"
        elif es_num(p):
            p = str(int(p)) if float(p).is_integer() and abs(p) < 1e15 else format(p, ".15g")
        out.append(str(p))
    return "".join(out)


def _secciones(fmt):
    secs, act, i, comillas = [], "", 0, False
    while i < len(fmt):
        ch = fmt[i]
        if ch == '"':
            comillas = not comillas
        elif ch == "\\" and not comillas and i + 1 < len(fmt):
            act += ch + fmt[i + 1]
            i += 2
            continue
        if ch == ";" and not comillas:
            secs.append(act)
            act = ""
        else:
            act += ch
        i += 1
    secs.append(act)
    return secs


def texto(v, fmt):
    """TEXT(v, fmt) para los formatos del libro: 0 # , . % con literales entre comillas y secciones «positivo;negativo»."""
    if es_err(v):
        return v
    if es_err(fmt):
        return fmt
    if isinstance(v, str):
        return v
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    v = 0 if v is None else v
    secs = _secciones(str(fmt))
    if v < 0 and len(secs) > 1:
        sec, x, menos = secs[1], -v, False
    elif v == 0 and len(secs) > 2:
        sec, x, menos = secs[2], 0, False
    else:
        sec, x, menos = secs[0], abs(v), v < 0
    toks, i = [], 0     # ("lit", texto) o ("num", símbolo)
    while i < len(sec):
        ch = sec[i]
        if ch == '"':
            j = sec.find('"', i + 1)
            j = len(sec) if j < 0 else j
            toks.append(("lit", sec[i + 1:j]))
            i = j + 1
            continue
        if ch == "\\" and i + 1 < len(sec):
            toks.append(("lit", sec[i + 1]))
            i += 2
            continue
        toks.append(("num", ch) if ch in "0#?.," else ("lit", ch))
        i += 1
    simbolos = "".join(t[1] for t in toks if t[0] == "num")
    if not simbolos:
        return "".join(t[1] for t in toks)
    pct = sum(1 for t in toks if t == ("lit", "%"))
    cuerpo = simbolos.rstrip(",")
    escala = len(simbolos) - len(cuerpo)        # comas al final: cada una divide entre mil
    miles = "," in cuerpo
    entera, _, decimal = cuerpo.replace(",", "").partition(".")
    d = Decimal(format(x, ".15g")) * (Decimal(100) ** pct) / (Decimal(1000) ** escala)
    q = d.quantize(Decimal(1).scaleb(-len(decimal)), rounding=ROUND_HALF_UP)
    s_ent, _, s_dec = format(q, "f").partition(".")
    s_ent = s_ent.lstrip("0").rjust(entera.count("0"), "0")
    if miles:
        grupos = []
        while len(s_ent) > 3:
            grupos.insert(0, s_ent[-3:])
            s_ent = s_ent[:-3]
        s_ent = ",".join([s_ent] + grupos)
    fijos = len(decimal.rstrip("#?"))
    while len(s_dec) > fijos and s_dec.endswith("0"):
        s_dec = s_dec[:-1]
    num = s_ent + ("." + s_dec if s_dec else "")
    out, puesto = [], False
    for tipo, t in toks:
        if tipo == "lit":
            out.append(t)
        elif not puesto:
            out.append(num)
            puesto = True
    return ("-" if menos else "") + "".join(out)


def _normal(v):
    """Lo que queda en la celda: una referencia a una celda vacía vale 0; -0 es 0."""
    if v is None:
        return 0
    if isinstance(v, (Err, str, bool)):
        return v
    if isinstance(v, complex) or v != v or v in (math.inf, -math.inf):
        return NUM
    return 0.0 if v == 0 and isinstance(v, float) else v


def _txt(s):
    """Texto seguro para una celda (sin caracteres que el formato de Excel no acepta)."""
    return ILLEGAL_CHARACTERS_RE.sub("", str(s if s is not None else ""))


_REF = re.compile(r"^(?:'((?:[^']|'')+)'!|([^'!]+)!)?\$?([A-Z]{1,3})\$?(\d+)(?::\$?([A-Z]{1,3})\$?(\d+))?$")


# ---------------------------------------------------------------- el libro y sus piezas
class _Libro:
    """Un libro de openpyxl más lo que vale cada celda: `vals` (todo lo escrito) y `sombras` (solo fórmulas)."""

    def __init__(self):
        self.wb = Workbook()
        self.wb.remove(self.wb.active)
        self.vals = {}
        self.sombras = {}
        self.nombres = {}
        self.activa_al_abrir = 0
        self.donde = {}         # dónde quedó cada cosa del diseño (lo usan las pruebas)

    # ---- escribir
    def poner(self, ws, r, c, v=None, font=None, bg=None, fmt=None, al=None, borde=None):
        cel = ws.cell(row=r, column=c)
        nueva = not cel.has_style
        if v is not None:
            if isinstance(v, str):
                v = _txt(v)
            cel.value = v
            if isinstance(v, str) and cel.data_type == "f":
                cel.data_type = "s"     # un texto que empieza con «=» es texto, nunca una fórmula
            if isinstance(v, (int, float, str)):
                self.vals[(ws.title, cel.coordinate)] = v
        if font:
            cel.font = font
        elif nueva:
            cel.font = fnt()
        if bg:
            cel.fill = fill(bg)
        elif cel.fill.fill_type is None:
            cel.fill = fill("bg")       # toda celda que existe lleva fondo: la columna solo pinta las que no existen
        if fmt:
            cel.number_format = fmt
        if al:
            cel.alignment = al
        if borde:
            cel.border = borde
        return cel

    def f(self, ws, r, c, formula, valor, font=None, bg=None, fmt=None, al=None, borde=None):
        """Una fórmula y su sombra: `valor` es lo que la fórmula da, calculado en Python."""
        cel = self.poner(ws, r, c, None, font, bg, fmt, al, borde)
        cel.value = formula
        v = _normal(valor)
        self.vals[(ws.title, cel.coordinate)] = v
        self.sombras[(ws.title, cel.coordinate)] = v
        return cel

    def unir(self, ws, r, c1, c2, r2=None):
        """Combina un rango (después de darle estilo al ancla: los bordes del ancla pasan a la orilla del rango)."""
        if c2 > c1 or (r2 or r) > r:
            ws.merge_cells(start_row=r, start_column=c1, end_row=r2 or r, end_column=c2)

    def entrada(self, ws, r, c, v, fmt=None, al=CEN, c2=None, size=11):
        """Celda editable, como los campos de la app: amarillo sobre negro."""
        cel = self.poner(ws, r, c, v, Font(name=F_NUM, size=size, bold=True, color=C["edit"]), "editBg", fmt, al,
                         Border(left=lado("editBd"), right=lado("editBd"), top=lado("editBd"), bottom=lado("editBd")))
        if c2:
            self.unir(ws, r, c, c2)
        return cel

    def nombre(self, n, ref):
        self.wb.defined_names.add(DefinedName(n, attr_text=ref))
        self.nombres[n] = ref

    # ---- leer (para las sombras)
    def _partes(self, ref, ws):
        m = _REF.match(ref)
        if not m:
            raise ValueError("referencia no entendida: %r" % ref)
        h = (m.group(1) or "").replace("''", "'") or m.group(2) or (ws.title if ws is not None else None)
        return h, m.group(3), int(m.group(4)), m.group(5), int(m.group(6)) if m.group(6) else None

    def g(self, ref, ws=None):
        """Valor de una celda («Cableado!C9», «'Ver cálculo'!$C$8» o «C9» con la hoja aparte). Vacía = None."""
        h, c1, r1, _, _ = self._partes(ref, ws)
        return self.vals.get((h, "%s%d" % (c1, r1)))

    def rng(self, ref, ws=None):
        """Valores de un rango, renglón por renglón."""
        h, c1, r1, c2, r2 = self._partes(ref, ws)
        c2, r2 = c2 or c1, r2 or r1
        return [self.vals.get((h, "%s%d" % (COL(c), r))) for r in range(r1, r2 + 1)
                for c in range(column_index_from_string(c1), column_index_from_string(c2) + 1)]

    def nom(self, n):
        return self.g(self.nombres[n])

    # ---- piezas del diseño
    def hoja(self, nombre, anchos, tab="line", alto=ALTO):
        """Una hoja sobre la página común: columna A de margen, las columnas pedidas (en píxeles, múltiplos de 10; si suman
        menos que la página se completa), una columna de cierre y, de ahí en adelante, todo con el fondo de la app."""
        ws = self.wb.create_sheet(nombre)
        v = ws.sheet_view
        v.showGridLines = False
        v.showRowColHeaders = False
        v.zoomScale = ZOOM
        v.zoomScaleNormal = ZOOM
        v.topLeftCell = "A1"
        ws.sheet_properties.tabColor = C[tab]
        ws.sheet_format.defaultRowHeight = alto * 0.75
        ws.sheet_format.customHeight = True
        anchos = list(anchos)
        while sum(anchos) < PX_PAG:                  # lo que falte de la página, en columnas del tamaño de un año
            anchos.append(min(PX_ANIO, PX_PAG - sum(anchos)))
        px = [MARGEN] + anchos + [MARGEN]
        for i, p in enumerate(px, start=1):
            dim = ws.column_dimensions[COL(i)]
            dim.width = p / 7.0                      # con Calibri 11 (la fuente Normal del libro) son exactamente p píxeles
            dim.fill = fill("bg")
        resto = ColumnDimension(ws, index=COL(len(px) + 1), min=len(px) + 1, max=16384, width=64 / 7.0)
        resto.fill = fill("bg")
        ws.column_dimensions[COL(len(px) + 1)] = resto
        ws._mw = {"px": px, "ult": len(px) - 1, "alto": alto, "paneles": []}     # ult = última columna de contenido
        self.poner(ws, 1, 1)
        ws.page_setup.orientation = "landscape"
        ws.page_setup.fitToWidth = 1
        ws.page_setup.fitToHeight = 0
        ws.sheet_properties.pageSetUpPr.fitToPage = True
        ws.print_options.horizontalCentered = True
        for k in ("left", "right", "top", "bottom"):
            setattr(ws.page_margins, k, 0.3)
        return ws

    def alto(self, ws, r, px):
        ws.row_dimensions[r].height = px * 0.75

    def px(self, ws, c1, c2=None):
        """Píxeles de las columnas c1..c2."""
        return sum(ws._mw["px"][c - 1] for c in range(c1, (c2 or c1) + 1))

    def enlace(self, cel, hoja, celda="A1"):
        """Salto a otra hoja del mismo libro."""
        cel.hyperlink = Hyperlink(ref=cel.coordinate, location="'%s'!%s" % (hoja.replace("'", "''"), celda))
        return cel

    def panel(self, ws, r1, c1, r2, c2, titulo, sub="", nota="", c_nota=None, alto_t=22):
        """Un panel de la app: fondo de panel, barra de título con la marca latón a la izquierda y un filete alrededor
        (se dibuja al cerrar la hoja). `sub` va a la derecha de la barra; `nota`, a la izquierda desde `c_nota`.
        Con alto_t=None la barra no cambia el alto del renglón (paneles apilados sobre renglones parejos)."""
        for r in range(r1, r2 + 1):
            for c in range(c1, c2 + 1):
                ws.cell(row=r, column=c).fill = fill("panel")
        for c in range(c1, c2 + 1):
            ws.cell(row=r1, column=c).fill = fill("head")
        self.poner(ws, r1, c1, _txt(titulo).upper(), Font(name=F_TIT, size=11 if alto_t else 10, bold=True, color=C["acc"]), al=IZQ,
                   borde=Border(left=lado("acc", "thick")))
        if sub:
            self.poner(ws, r1, c2, sub, fnt("mu", 9), al=DER1)
        if nota:
            self.poner(ws, r1, c_nota or c1 + 1, nota, fnt("ink2", 10), al=IZQ0)
        if alto_t:
            self.alto(ws, r1, alto_t)
        ws._mw["paneles"].append((r1, c1, r2, c2))

    def marco(self, ws, r1, c1, r2, c2):
        """Filete fino alrededor de un rango, sin pisar los bordes que ya tengan sus celdas (la marca latón, los campos)."""
        ln = lado("line")

        def orilla(r, c, **lados):
            cel = ws.cell(row=r, column=c)
            b = cel.border
            nuevo = {k: getattr(b, k) for k in ("left", "right", "top", "bottom")}
            for k, v in lados.items():
                if nuevo[k] is None or nuevo[k].style is None:
                    nuevo[k] = v
            cel.border = Border(**nuevo)

        for c in range(c1, c2 + 1):
            orilla(r1, c, top=ln)
            orilla(r2, c, bottom=ln)
        for r in range(r1, r2 + 1):
            orilla(r, c1, left=ln)
            orilla(r, c2, right=ln)

    def banda(self, ws, migas, bloques, enlaces=(), nota=""):
        """La cabecera de toda hoja. Renglón 1: la marca, dónde estás y los saltos (a la derecha). Renglón 2: de quién es el
        libro (ticker, empresa, años, unidades) y, a la derecha, cuándo se exportó. Renglón 3: aire.
        Los textos largos van en una sola celda que invade las vacías de junto: no dependen de las columnas de la hoja."""
        ult = ws._mw["ult"]
        self.alto(ws, 1, 24)
        self.alto(ws, 2, 20)
        self.alto(ws, 3, 6)
        for c in range(1, ult + 2):
            ws.cell(row=1, column=c).fill = fill("editBg")
            ws.cell(row=2, column=c).fill = fill("panel")
            ws.cell(row=2, column=c).border = Border(bottom=lado("line"))
            ws.cell(row=3, column=c).fill = fill("bg")
        marca = CellRichText(TextBlock(InlineFont(rFont=F_TIT, sz=12, b=True, color=C["acc"]), "■  "),
                             TextBlock(InlineFont(rFont=F_TIT, sz=12, b=True, color=C["ink"]), "MEISTERWERK"),
                             TextBlock(InlineFont(rFont=F_TIT, sz=9, b=True, color=C["mu"]), "      %s" % _txt(migas)))
        self.poner(ws, 1, 2, marca, al=IZQ0)
        if bloques:
            self.poner(ws, 2, 2, CellRichText(*bloques), al=IZQ0)
        c = ult
        for texto_, destino in enlaces:              # de derecha a izquierda, cada uno en las columnas que necesite
            pide, c1 = ancho_txt(texto_, 9, True) + 26, c
            while c1 > 3 and self.px(ws, c1, c) < pide:
                c1 -= 1
            cel = self.poner(ws, 1, c1, texto_, ETQ("acc"), "editBg", al=DER1)
            self.unir(ws, 1, c1, c)
            self.enlace(cel, destino)
            c = c1 - 1
        if nota:
            self.poner(ws, 2, ult, nota, fnt("mu", 9), "panel", al=DER1)

    def encabezados(self, ws, r, c0, titulos, izquierda=1, alto=ALTO_T):
        for j, t in enumerate(titulos):
            self.poner(ws, r, c0 + j, t, ETQ(), "panel2", al=IZQ if j < izquierda else DER1, borde=Border(bottom=lado("line")))
        self.alto(ws, r, alto)

    def grafica(self, ws, ch, r1, c1, r2, c2, m=3):
        """Ancla una gráfica a dos celdas: ocupa justo de (r1, c1) a (r2, c2), con `m` píxeles de aire."""
        e = 9525
        ch.anchor = TwoCellAnchor(editAs="twoCell", _from=AnchorMarker(col=c1 - 1, row=r1 - 1, colOff=m * e, rowOff=m * e),
                                  to=AnchorMarker(col=c2 - 1, row=r2 - 1, colOff=(self.px(ws, c2) - m) * e,
                                                  rowOff=(int(round((ws.row_dimensions[r2].height or ws._mw["alto"] * 0.75) * 96 / 72)) - m) * e))
        ws.add_chart(ch)

    def cerrar(self, ws, r_ult, inmovilizar=None, activa=None, titulos=None, vista=None):
        """Lo último de cada hoja: el filete de los paneles, paneles inmovilizados, celda activa (arriba, para que abra
        en la primera pantalla), área de impresión (una página de ancho) y `vista` = último renglón de la vista principal,
        que se guarda como el nombre «PrimeraPantalla» de la hoja."""
        for p in ws._mw["paneles"]:
            self.marco(ws, *p)
        if vista:
            ws.defined_names.add(DefinedName("PrimeraPantalla", attr_text="'%s'!$A$1:$%s$%d" % (ws.title.replace("'", "''"), COL(ws._mw["ult"] + 1), vista)))
        if inmovilizar:
            ws.freeze_panes = inmovilizar
        if activa:
            sel = ws.sheet_view.selection[-1]
            sel.activeCell, sel.sqref = activa, activa
        ws.print_area = "A1:%s%d" % (COL(ws._mw["ult"] + 1), max(r_ult, 4))
        if titulos:
            ws.print_title_rows = titulos

    def cabe_hasta(self, ws, r_max):
        """El último renglón (hasta r_max) que todavía cabe en la primera pantalla: para las tablas largas."""
        y, r = 0, 0
        while r < r_max:
            h = ws.row_dimensions[r + 1].height if (r + 1) in ws.row_dimensions and ws.row_dimensions[r + 1].height else ws._mw["alto"] * 0.75
            if y + int(round(h * 96 / 72)) > ALTO_VISTA:
                break
            y, r = y + int(round(h * 96 / 72)), r + 1
        return max(r, 5)

    def bytes(self, con_valores=True):
        self.wb.active = self.activa_al_abrir
        self.wb.calculation.fullCalcOnLoad = True   # fuera de la vista protegida Excel recalcula todo al abrir
        buf = io.BytesIO()
        self.wb.save(buf)
        return _con_valores(buf.getvalue(), self.sombras) if con_valores else buf.getvalue()


def _bloque(fuente, tam, color, texto_, negrita=True):
    return TextBlock(InlineFont(rFont=fuente, sz=tam, b=negrita, color=C[color]), _txt(texto_))


def estilo_chart(ch):
    """Una gráfica con el fondo y las letras de la app (el tamaño lo da su ancla)."""
    ch.visible_cells_only = False  # la serie de la métrica elegida vive en un renglón oculto
    ch.roundedCorners = False
    ch.graphical_properties = GraphicalProperties(solidFill=C["panel"])
    ch.graphical_properties.line.noFill = True
    ch.plot_area.graphicalProperties = GraphicalProperties(solidFill=C["panel"])
    ch.plot_area.graphicalProperties.line.noFill = True
    txt = lambda col, sz=1000: RichText(p=[Paragraph(pPr=ParagraphProperties(defRPr=CharacterProperties(sz=sz, solidFill=C[col], latin=FuenteDibujo(typeface=F_TXT))),
                                                    endParaRPr=CharacterProperties())])
    for ax in (ch.x_axis, ch.y_axis):
        ax.delete = False
        ax.txPr = txt("mu")
        ax.graphicalProperties = GraphicalProperties(ln=LineProperties(solidFill=C["line"]))
    ch.y_axis.majorGridlines.spPr = GraphicalProperties(ln=LineProperties(solidFill=C["line2"]))
    if ch.legend is not None:
        ch.legend.position = "t"
        ch.legend.txPr = txt("ink2", 1000)
    return ch


def linea(serie, color, ancho=22000, guiones=False):
    serie.graphicalProperties.line.solidFill = C[color]
    serie.graphicalProperties.line.width = ancho
    if guiones:
        serie.graphicalProperties.line.dashStyle = "dash"
    serie.marker.symbol = "none"
    serie.smooth = False


def _rojo_verde(ws, celda):
    """Negativo en rojo, positivo en verde (solo si es número)."""
    ws.conditional_formatting.add(celda, FormulaRule(formula=['AND(ISNUMBER(%s),%s<0)' % (celda, celda)], font=Font(color=C["bad"])))
    ws.conditional_formatting.add(celda, FormulaRule(formula=['AND(ISNUMBER(%s),%s>=0)' % (celda, celda)], font=Font(color=C["good"])))


# ---------------------------------------------------------------- valores guardados dentro del .xlsx
_CELDA_F = re.compile(r'<c r="([A-Z]+\d+)"([^>]*)><f>(.*?)</f>(?:<v\s*/>|<v>.*?</v>)?</c>', re.S)
_ERRORES = ("#N/A", "#DIV/0!", "#VALUE!", "#REF!", "#NAME?", "#NUM!", "#NULL!")


def _con_valores(xlsx, sombras):
    """Reescribe el XML de cada hoja para que cada fórmula lleve su valor (<v>) con el tipo correcto."""
    zin = zipfile.ZipFile(io.BytesIO(xlsx))
    archivos = [(i, zin.read(i.filename)) for i in zin.infolist()]
    porNombre = {i.filename: b for i, b in archivos}
    rels = porNombre["xl/_rels/workbook.xml.rels"].decode("utf-8")
    destino = {}
    for m in re.finditer(r"<Relationship\b[^>]*>", rels):
        rid, tg = re.search(r'\bId="([^"]+)"', m.group(0)), re.search(r'\bTarget="([^"]+)"', m.group(0))
        if rid and tg:
            t = tg.group(1).lstrip("/")
            destino[rid.group(1)] = t if t.startswith("xl/") else "xl/" + t
    hojas = {}
    for m in re.finditer(r"<sheet\b[^>]*>", porNombre["xl/workbook.xml"].decode("utf-8")):
        nom, rid = re.search(r'\bname="([^"]*)"', m.group(0)), re.search(r'\br:id="([^"]+)"', m.group(0))
        if nom and rid and rid.group(1) in destino:
            hojas[destino[rid.group(1)]] = html.unescape(nom.group(1))

    def con_valor(hoja):
        def poner(m):
            ref, attrs, f = m.group(1), re.sub(r'\s+t="[^"]*"', "", m.group(2)), m.group(3)
            if (hoja, ref) not in sombras:
                return m.group(0)
            v = sombras[(hoja, ref)]
            if isinstance(v, Err):
                return '<c r="%s"%s t="e"><f>%s</f><v>%s</v></c>' % (ref, attrs, f, escape(v if v in _ERRORES else "#N/A"))
            if isinstance(v, bool):
                return '<c r="%s"%s t="b"><f>%s</f><v>%d</v></c>' % (ref, attrs, f, int(v))
            if es_num(v):
                return '<c r="%s"%s><f>%s</f><v>%r</v></c>' % (ref, attrs, f, float(v))
            return '<c r="%s"%s t="str"><f>%s</f><v>%s</v></c>' % (ref, attrs, f, escape(_txt(v)))
        return poner

    salida = io.BytesIO()
    with zipfile.ZipFile(salida, "w", zipfile.ZIP_DEFLATED) as z:
        for info, datos in archivos:
            if info.filename in hojas:
                datos = _CELDA_F.sub(con_valor(hojas[info.filename]), datos.decode("utf-8")).encode("utf-8")
            z.writestr(info.filename, datos)
    return salida.getvalue()


# ================================================================ el libro de un análisis
# Cuentas estándar: (clave, nombre en la app, qué es). Agrupadas por el estado del que salen.
CUENTAS = [("ca", "Current assets", "Activo circulante"), ("cash", "Cash & equivalents", "Efectivo y equivalentes"), ("ar", "Accounts receivable", "Cuentas por cobrar"),
           ("cl", "Current liabilities", "Pasivo circulante"), ("tl", "Total liabilities", "Pasivo total"), ("ta", "Total assets", "Activo total"),
           ("inv", "Inventory", "Inventarios"), ("eq", "Shareholders equity", "Capital contable"), ("ap", "Accounts payable", "Proveedores y acreedores"),
           ("nca", "Non current assets", "Activo no circulante total"), ("ncl", "Non current liabilities", "Pasivo no circulante"),
           ("intang", "Intangible assets", "Intangibles"), ("tangEq", "Tangible equity", "Capital tangible"), ("tangA", "Tangible assets", "Activos tangibles"),
           ("rev", "Revenue", "Ingresos"), ("cogs", "Cost of goods sold", "Costo de ventas"), ("opex", "Operating expense", "Gastos de operación"),
           ("int", "Interest expense", "Gasto por intereses"), ("tax", "Taxes", "Impuestos"), ("da", "Depreciation & amortization", "Depreciación y amortización"),
           ("ni", "Net income", "Utilidad neta"), ("opInc", "Operating income", "Utilidad de operación"), ("shares", "Shares outstanding", "Acciones en circulación"),
           ("cfo", "Cash from operations", "Flujo de operación"), ("div", "Dividends paid", "Dividendos pagados"), ("capex", "Capital expenditures", "Inversión en activo fijo (CAPEX)"),
           ("prepaid", "Prepaid expenses", "Pagos anticipados")]
GRUPOS = [("Del balance", "Balance", ["cash", "ar", "inv", "prepaid", "ca", "intang", "nca", "ta", "ap", "cl", "ncl", "tl", "eq", "tangEq", "tangA"]),
          ("De resultados", "Resultados", ["rev", "cogs", "opex", "opInc", "int", "tax", "ni", "shares"]),
          ("Del flujo", "Flujo", ["da", "cfo", "capex", "div"])]
# Cuentas calculadas: (clave, nombre, qué es, fórmula en palabras)
DER_ = [("fcf", "Free cash flow", "Flujo libre de efectivo", "= Flujo de operación + CAPEX"),
        ("gp", "Gross profit", "Utilidad bruta", "= Ingresos − Costo de ventas"),
        ("opIncM", "Op. income (GP − Opex)", "Utilidad de operación calculada", "= Utilidad bruta − Gastos de operación"),
        ("capexPos", "Capex (positivo)", "CAPEX con signo positivo", "= − CAPEX"),
        ("divPos", "Dividends (positivo)", "Dividendos con signo positivo", "= − Dividendos pagados"),
        ("ncAssets", "Non current assets (TA−CA)", "Activo no circulante calculado", "= Activo total − Activo circulante"),
        ("avgFA", "Avg. fixed assets", "Activo no circulante promedio", "= promedio de este año y el anterior"),
        ("avgTA", "Avg. total assets", "Activo total promedio", "= promedio de este año y el anterior"),
        ("avgInv", "Avg. inventory", "Inventario promedio", "= promedio de este año y el anterior"),
        ("avgAR", "Avg. receivables", "Cuentas por cobrar promedio", "= promedio de este año y el anterior"),
        ("avgAP", "Avg. payables", "Proveedores promedio", "= promedio de este año y el anterior"),
        ("rps", "Revenue per share", "Ingresos por acción", "= Ingresos × escala ÷ Acciones"),
        ("eps", "EPS", "Utilidad por acción", "= Utilidad neta × escala ÷ Acciones"),
        ("fcfps", "FCF per share", "Flujo libre por acción", "= Flujo libre × escala ÷ Acciones"),
        ("fcfps2", "(CFO + Capex) per share", "Flujo op. + CAPEX, por acción", "= (Flujo op. + CAPEX) × escala ÷ Acciones"),
        ("bvps", "Book value per share", "Valor en libros por acción", "= Capital contable × escala ÷ Acciones")]
POR_ACCION = ("rps", "eps", "fcfps", "fcfps2", "bvps")
AREAS = [("Profitability", "PROFITABILITY"), ("Liquidity", "LIQUIDITY"), ("Margins", "MARGINS"), ("Dividends", "DIVIDENDS"), ("Growth", "GROWTH"),
         ("FCF & Capex", "FCF & CAPEX"), ("Market", "MARKET"), ("Efficiency", "EFFICIENCY"), ("Debt", "DEBT")]
MESES_ES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"]
# Dónde está cada cosa del Dashboard: módulo u → columna 2 + u. Izquierda 0–18 · centro 20–36 · derecha 38–52.
FILA_VAR, FILA_SEL, FILA_ESC, FILA_FIN, FILA_CAL, FILA_ULT = 9, 17, 23, 30, 25, 35
# Las 9 hojas de área tienen la misma forma: 11 renglones de métricas (las de Market), gráfica, lectura y datos por año.
A_MET, A_SEL, A_LEC, A_VISTA, A_HUECOS = 9, 21, 23, 36, 11


def _mercado(e, precio):
    """Lo que el motor de la app sabe de Market (cierres por año, tipo de cambio, acciones en la base de hoy); None si no está."""
    if _VAL is None:
        return None, None
    try:
        return _VAL.mercado(e, precio), _VAL.contexto(e)
    except Exception:
        return None, None


def _libro_analisis(e):
    e = e if isinstance(e, dict) else {}
    L = _Libro()
    wb, poner, F, entrada, panel, hoja = L.wb, L.poner, L.f, L.entrada, L.panel, L.hoja
    anios = [str(a) for a in (e.get("anios") or [])] or ["—"]     # sin años: una columna vacía, para que el libro exista
    n = len(anios)
    esc = numero(e.get("escala")) or 1
    mon = _txt(e.get("moneda") or "")
    tic = _txt(e.get("ticker") or "")
    nom = _txt(e.get("nombre") or tic)
    dic = lambda x: x if isinstance(x, dict) else {}
    sel = {k: v for k, v in dic(e.get("sel")).items() if v is not None}
    # lo que eliges: mismas salidas que la app cuando el dato guardado no es válido
    sel_esc = sel.get("escenario") if sel.get("escenario") in ESCS else ("Optimista" if "escenario" in sel else "Normal")
    sel_ini = sel.get("inicial") if sel.get("inicial") in ("Revenue", "Net Income", "Free Cash Flow") else ("Revenue" if "inicial" in sel else "Free Cash Flow")
    sel_met = sel.get("metodo") if sel.get("metodo") in ("Dividend", "Cash Flow", "Value") else ("Dividend" if "metodo" in sel else "Cash Flow")
    sel_per = 10 if sel.get("periodo") in (10, "10") else 5
    sel_tip = "Cashflows" if sel.get("tipo") == "Cashflows" else "Shares"
    sup = dic(e.get("supuestos"))
    compat = bool(e.get("compatExcel"))     # análisis importado del Excel original: mismas cuentas que ese Excel
    precio = numero(dic(e.get("ultimoPrecio")).get("p")) or numero(dic(e.get("resumen")).get("precio"))
    unidad = {1: "", 1000: "miles de", 1000000: "millones de", 1000000000: "miles de millones de"}.get(esc, "× %s" % esc)
    cifras = "cifras en %s" % " ".join(x for x in (unidad, mon or "la moneda del reporte") if x)
    estados = {k: [l for l in (dic(e.get("estados")).get(k) or []) if isinstance(l, dict)] for k in ("is", "bs", "cf")}
    mapeo = dic(e.get("mapeo"))
    hoy = datetime.date.today().strftime("%d-%m-%Y")
    fuente = next((str(h.get("nota", "")) for h in reversed([h for h in (e.get("historial") or []) if isinstance(h, dict)]) if str(h.get("nota", "")).startswith("Datos")), "")

    def cabecera(ws, activa):
        saltos = [(t, h) for t, h in (("GUÍA", "Guía"), ("‹ DASHBOARD", "Dashboard")) if h != activa]
        L.banda(ws, "ANÁLISIS CUANTITATIVO  /  " + activa.upper(),
                [_bloque(F_NUM, 11, "acc", tic + "   "), _bloque(F_TXT, 11, "ink", nom + "     "),
                 _bloque(F_TXT, 10, "mu", "%s–%s  ·  %s" % (anios[0], anios[-1], cifras), False)],
                saltos, "Exportado de Meisterwerk · %s" % hoy)

    # ============================================================ Estados (como la app: el año más nuevo primero)
    dondeLinea, infoLinea, rangoLinea = {}, {}, {}
    for nombre_h, k, titulo in (("Resultados", "is", "Income Statement"), ("Balance", "bs", "Balance Sheet"), ("Flujo", "cf", "Cash Flow")):
        lineas = estados[k]
        px_lab = min(690, max(450, PX_PAG - PX_ANIO * n - 140))
        ws = hoja(nombre_h, [px_lab] + [PX_ANIO] * n + [70, 70], "edit", ALTO_T)
        cabecera(ws, ws.title)
        c_fin = 4 + n
        r0 = 6
        r_fin = r0 - 1 + max(len(lineas), 1)
        panel(ws, 4, 2, r_fin, c_fin, titulo, c_nota=3,
              nota="%s%s  ·  los números amarillos son tus datos: corrige aquí cualquiera y todo el libro se recalcula" % (cifras[0].upper(), cifras[1:]))
        for c in range(c_fin + 1, ws._mw["ult"] + 1):
            ws.cell(row=4, column=c).fill = fill("head")
        cols = list(reversed(anios))
        L.encabezados(ws, 5, 2, ["CONCEPTO"] + cols + ["Δ %s" % anios[-1], "CAGR 5A"])
        if not lineas:
            poner(ws, r0, 2, "Este análisis aún no tiene este estado financiero. En la app: «Actualizar datos», o Editar → Pegar de Excel.", fnt("mu", 10), al=IZQ)
        for i, l in enumerate(lineas):
            r = r0 + i
            tot = l.get("tipo") == "total"
            titulo_l = l.get("tipo") == "titulo"
            fondo = "head" if tot else ("panel2" if i % 2 else "panel")
            etiqueta = _txt(l.get("label") or "")
            nl = lineas_txt(etiqueta, px_lab - 22, 10, tot or titulo_l)
            poner(ws, r, 2, etiqueta, Font(name=F_TXT, size=10, bold=tot or titulo_l, color=C["ink" if (tot or titulo_l) else "ink2"]), fondo, al=AJU if nl > 1 else IZQ,
                  borde=Border(left=lado("acc", "thick")) if tot else None)
            if nl > 1:
                L.alto(ws, r, 17 * nl + 6)
            vs = [numero(dic(l.get("v")).get(a)) for a in cols]
            chicos = [v for v in vs if v is not None]     # renglón de valores chicos con decimales (utilidad por acción…): se ven
            fm_l = FMT["dinero"] if chicos and max(abs(v) for v in chicos) < 1000 and any(v != int(v) for v in chicos) else fmt_monto(chicos)
            for j, a in enumerate(cols):
                poner(ws, r, 3 + j, vs[j], fnum("edit", 10, tot), fondo, fm_l, DER1)
                if l.get("id") is not None:
                    dondeLinea[(l["id"], a)] = "'%s'!%s%d" % (ws.title, COL(3 + j), r)
            if l.get("id") is not None:
                infoLinea[l["id"]] = (ws.title, r, etiqueta)
                rangoLinea[l["id"]] = "'%s'!$C$%d:$%s$%d" % (ws.title, r, COL(2 + n), r)
            f_num = fnum("ink")
            if n < 2:   # con un solo año no hay contra qué comparar
                poner(ws, r, 3 + n, None, f_num, fondo, FMT["pct"], DER1)
                poner(ws, r, 4 + n, None, f_num, fondo, FMT["pct"], DER1)
                continue
            ult, ant = "%s%d" % (COL(3), r), "%s%d" % (COL(4), r)
            F(ws, r, 3 + n, '=IFERROR((%s-%s)/ABS(%s),"")' % (ult, ant, ant),
              iferror(ar(lambda u, a_: (u - a_) / abs(a_), L.g(ult, ws), L.g(ant, ws)), ""), f_num, fondo, '0%', DER1)
            k5 = min(5, n - 1)
            c5 = "%s%d" % (COL(3 + k5), r)
            F(ws, r, 4 + n, '=IFERROR((%s/%s)^(1/%d)-1,"")' % (ult, c5, k5),
              iferror(ar(lambda u, c_: pot(u / c_, 1 / k5) - 1, L.g(ult, ws), L.g(c5, ws)), ""), f_num, fondo, '0%', DER1)
            for cc in (3 + n, 4 + n):
                _rojo_verde(ws, "%s%d" % (COL(cc), r))
        L.cerrar(ws, r_fin, "C6", "C6", "1:5", vista=L.cabe_hasta(ws, r_fin))

    # ============================================================ Cableado (cuentas estándar, años de viejo a nuevo)
    # estado · cuenta (2 columnas) · de dónde sale (2 columnas) · una columna por año. Las columnas angostas son las flechas del diagrama.
    wsD = hoja("Cableado", [110, 160, 30, 260, 30] + [PX_ANIO] * n, "mu", ALTO_T)
    cabecera(wsD, "Cableado")
    ultD = wsD._mw["ult"]
    C_EST, C_CTA, C_ORI, C_AN = 2, 3, 5, 7          # columnas donde empieza cada parte
    YC = {a: COL(C_AN + j) for j, a in enumerate(anios)}     # año → letra de columna
    R = {}
    NOMBRE_CUENTA = {k: en for k, en, _ in CUENTAS}
    NOMBRE_CUENTA.update({k: en for k, en, _, _ in DER_})
    QUE_ES = {k: es for k, _, es in CUENTAS}
    panel(wsD, 4, 2, 10, ultD, "Cableado", c_nota=C_ORI,
          nota="Qué línea de tus estados financieros alimenta cada cuenta del modelo, y cómo se encadena todo hasta la valuación.")
    poner(wsD, 5, 2, "CÓMO LEERLO Y CÓMO CAMBIARLO", ETQ("acc"), al=IZQ)
    for i, t in enumerate([
            "1 ·  Cada renglón de la tabla es una cuenta estándar: las mismas 27 para cualquier empresa. Con ellas se calculan las métricas de las 9 áreas y la valuación.",
            "2 ·  «Se toma de» dice qué línea de tus estados la alimenta y con qué signo. Haz clic en esa celda para saltar a la línea.",
            "3 ·  ¿Un número está mal? Corrígelo en su estado (Resultados, Balance o Flujo): aquí y en todo el libro se actualiza solo.",
            "4 ·  ¿Una cuenta apunta a la línea equivocada? Cambia la fórmula de sus años (por ejemplo =N(Balance!C12)) para que apunte a la línea correcta."]):
        poner(wsD, 6 + i, 2, t, fnt("ink2", 10), al=IZQ)
    poner(wsD, 10, 2, CellRichText(_bloque(F_TXT, 10, "good", "✓ completa"), _bloque(F_TXT, 10, "ink2", ": hay dato en todos los años     ", False),
                                    _bloque(F_TXT, 10, "warn", "⚠ faltan años / vacía"), _bloque(F_TXT, 10, "ink2", ": revisa la línea en su estado     ", False),
                                    _bloque(F_TXT, 10, "bad", "✕ sin cablear"), _bloque(F_TXT, 10, "ink2", ": no apunta a ninguna línea     ", False),
                                    _bloque(F_TXT, 10, "mu", "ƒ calculada"), _bloque(F_TXT, 10, "ink2", ": sale de otras cuentas", False)), al=IZQ)
    L.alto(wsD, 11, 6)
    # --- el encadenamiento, dibujado con celdas
    panel(wsD, 12, 2, 16, ultD, "De dónde sale cada número", "de izquierda a derecha: cada paso usa al anterior")
    cajas = [(2, 3, "1 · TUS ESTADOS", "Resultados · Balance · Flujo", "lo único que se captura", "Resultados"),
             (5, 5, "2 · CUENTAS ESTÁNDAR", "27 cuentas, iguales para toda empresa", "esta hoja: qué línea alimenta a cuál", None),
             (7, 8, "3 · CALCULADAS", "FCF, utilidad bruta,", "promedios y por acción", None),
             (10, 11, "4 · MÉTRICAS", "las 9 áreas: ROE, márgenes,", "liquidez, deuda, mercado…", "Profitability"),
             (13, 16, "5 · VALUACIÓN", "Dashboard y «Ver cálculo»: valor intrínseco,", "precio de compra y veredicto", "Dashboard")]
    flechas = [4, 6, 9, 12]
    if ultD >= 16:      # siempre hay 10 columnas del tamaño de un año (la página se completa); con más de 10 años también
        for c1, c2, t1, t2, t3, destino in cajas:
            cel = poner(wsD, 13, c1, t1 + ("  ›" if destino else ""), Font(name=F_TIT, size=10, bold=True, color=C["bg"]), "acc", al=IZQ)
            L.unir(wsD, 13, c1, c2)
            if destino:
                L.enlace(cel, destino)
            for r_, t in ((14, t2), (15, t3)):
                poner(wsD, r_, c1, t, fnt("ink" if r_ == 14 else "mu", 10), "editBg", al=IZQ)
                L.unir(wsD, r_, c1, c2)
        for c1 in flechas:
            poner(wsD, 14, c1, "→", Font(name=F_TXT, size=11, bold=True, color=C["acc"]), al=CEN)
    L.alto(wsD, 17, 6)
    # --- la tabla
    r = 18
    panel(wsD, r, 2, r, ultD, "Cuentas estándar", "años de viejo a nuevo · %s" % cifras)
    f_c = fnum("ink")
    c_tab = C_AN + n - 1         # última columna de la tabla

    def renglon_grupo(r, titulo_g, sub=""):
        for c in range(2, c_tab + 1):
            wsD.cell(row=r, column=c).fill = fill("panel2")
            wsD.cell(row=r, column=c).border = Border(bottom=lado("line"))
        poner(wsD, r, C_EST, "ESTADO", ETQ(), "panel2", al=IZQ)
        poner(wsD, r, C_CTA, titulo_g.upper(), ETQ("acc"), "panel2", al=IZQ)
        poner(wsD, r, C_ORI, sub, ETQ(), "panel2", al=IZQ)
        for j, a in enumerate(anios):
            poner(wsD, r, C_AN + j, a, ETQ(), "panel2", al=DER1)

    def renglon_cuenta(r, i, estado_, nombre_, que_es, lineas_origen, destino=None):
        """Un renglón de la tabla: estado · cuenta (nombre y qué es) · de dónde sale (una línea por sumando)."""
        fondo = "panel2" if i % 2 else "panel"
        for c in range(2, c_tab + 1):
            wsD.cell(row=r, column=c).fill = fill(fondo)
        if estado_ is not None:
            poner(wsD, r, C_EST, estado_[0], fnt(estado_[1], 10, True), fondo, al=IZQ)
        poner(wsD, r, C_CTA, CellRichText(_bloque(F_TXT, 10, "ink", recortar(nombre_, 168, 10), False), _bloque(F_TXT, 9, "mu", "\n" + recortar(que_es, 170, 9), False)), bg=fondo, al=AJU)
        L.unir(wsD, r, C_CTA, C_ORI - 1)
        bloques = []
        for j, (t, color) in enumerate(lineas_origen):
            bloques.append(_bloque(F_TXT, 10 if color == "ink" else 9, color, ("\n" if j else "") + recortar(t, 266, 10), False))
        cel = poner(wsD, r, C_ORI, CellRichText(*bloques), bg=fondo, al=AJU)
        L.unir(wsD, r, C_ORI, C_AN - 1)
        if destino:
            L.enlace(cel, destino[0], destino[1])
        L.alto(wsD, r, max(2, len(lineas_origen)) * 16 + 6)

    i_fila = 0
    for titulo_g, hoja_g, claves in GRUPOS:
        r += 1
        renglon_grupo(r, titulo_g, "SE TOMA DE  ·  línea de «%s»" % hoja_g)
        for k in claves:
            r += 1
            R[k] = r
            partes = [p for p in (mapeo.get(k) or []) if isinstance(p, dict) and p.get("l") in infoLinea]
            origen = []
            for j, p in enumerate(partes):
                menos = (numero(p.get("s")) or 1) < 0
                origen.append((("= " if j == 0 else "") + ("− " if menos else ("+ " if j else "")) + (infoLinea[p["l"]][2] or p["l"]), "ink"))
            if partes:
                hojas_o = []
                for p in partes:
                    if infoLinea[p["l"]][0] not in hojas_o:
                        hojas_o.append(infoLinea[p["l"]][0])
                origen.append(("«%s»%s  ›  clic para ir" % ("» y «".join(hojas_o), "  ·  %d líneas" % len(partes) if len(partes) > 1 else ""), "mu"))
                cuentas_ = ",".join("COUNT(%s)" % rangoLinea[p["l"]] for p in partes)
                cuenta_f = "MAX(%s)" % cuentas_ if len(partes) > 1 else cuentas_
                cuantos = max(sum(1 for v in L.rng(rangoLinea[p["l"]]) if es_num(v)) for p in partes)
                renglon_cuenta(r, i_fila, None, NOMBRE_CUENTA[k], QUE_ES[k], origen, (infoLinea[partes[0]["l"]][0], "B%d" % infoLinea[partes[0]["l"]][1]))
                F(wsD, r, C_EST, '=IF(%s=%d,"✓ completa",IF(%s=0,"⚠ vacía","⚠ faltan años"))' % (cuenta_f, n, cuenta_f),
                  "✓ completa" if cuantos == n else ("⚠ vacía" if cuantos == 0 else "⚠ faltan años"), fnt("good", 10, True), al=IZQ)
                celda_e = "%s%d" % (COL(C_EST), r)
                wsD.conditional_formatting.add(celda_e, FormulaRule(formula=['LEFT(%s,1)="⚠"' % celda_e], font=Font(color=C["warn"], bold=True)))
            else:
                renglon_cuenta(r, i_fila, ("✕ sin cablear", "bad"), NOMBRE_CUENTA[k], QUE_ES[k], [("sin cablear", "bad"), ("no apunta a ninguna línea de tus estados", "mu")])
            i_fila += 1
    r += 1
    renglon_grupo(r, "Calculadas", "SE CALCULA ASÍ  ·  con las de arriba")
    for k, en, es, como in DER_:
        r += 1
        R[k] = r
        renglon_cuenta(r, i_fila, ("ƒ calculada", "mu"), en, es, [(como, "ink"), ("el CAPEX va en negativo: por eso se suma" if k == "fcf" else "se calcula sola: no se captura", "mu")])
        i_fila += 1
    r += 1
    renglon_grupo(r, "Revisión y escala", "QUÉ REVISA")
    R_CUADRE, R_OK, R_ESC = r + 1, r + 2, r + 3
    renglon_cuenta(R_CUADRE, 0, None, "Cuadre del balance", "debe dar cero", [("= Activo total − Pasivo total − Capital", "ink"), ("se tolera hasta 0.5 % del activo", "mu")])
    renglon_cuenta(R_OK, 1, None, "¿Cuadra?", "✓ sí  ·  ⚠ revisa ese año", [("✓ si la diferencia es mínima", "ink"), ("⚠ falta una línea o hay un signo mal", "mu")])
    renglon_cuenta(R_ESC, 0, None, "Escala", "unidades por cada 1 del estado", [("= %s  (%s)" % (format(esc, ",.0f") if float(esc).is_integer() else esc, unidad.replace(" de", "") or "unidades"), "ink"),
                                                                                  ("pasa las cifras a unidades (por acción)", "mu")])
    ESC = "Cableado!$%s$%d" % (YC[anios[0]], R_ESC)
    poner(wsD, R_ESC, C_AN, esc, fnum("ink"), fmt=FMT["num"], al=DER1)
    r = R_ESC
    # hallazgos del cableado, como los marca la app al revisar
    etq_de = lambda k: " + ".join((infoLinea[p["l"]][2] or p["l"]) for p in (mapeo.get(k) or []) if isinstance(p, dict) and p.get("l") in infoLinea)
    hallazgos = []
    if re.search(r"largo plazo|long[- ]term|non[- ]current|no circulante", etq_de("cl"), re.I):
        hallazgos.append("Pasivo circulante apunta a «%s»: parece pasivo de LARGO plazo. Afecta current ratio, acid test, quick y cash ratio." % etq_de("cl"))
    if mapeo.get("cl") and mapeo.get("cl") == mapeo.get("ncl"):
        hallazgos.append("Pasivo circulante y no circulante usan la misma línea.")
    if not (mapeo.get("intang") or []):
        hallazgos.append("Intangibles sin cablear: ROTE y capital tangible quedan iguales al capital.")
    for h_ in hallazgos:
        r += 1
        for c in range(2, c_tab + 1):
            wsD.cell(row=r, column=c).fill = fill("panel")
        poner(wsD, r, 2, recortar("⚠  " + h_, 590 + PX_ANIO * n - 30, 10), fnt("warn", 10), "panel", al=IZQ)
    r_finD = r
    wsD._mw["paneles"].append((18, 2, r_finD, c_tab))
    d = lambda k, a: "Cableado!%s%d" % (YC[a], R[k])
    for j, a in enumerate(anios):
        col = YC[a]
        prev = anios[j - 1] if j else None
        for k, _, _ in CUENTAS:
            partes = [p for p in (mapeo.get(k) or []) if isinstance(p, dict) and (p.get("l"), a) in dondeLinea]
            if not partes:
                poner(wsD, R[k], C_AN + j, None, f_c, fmt=FMT["num"], al=DER1)
                continue
            f, v = "", None
            for p in partes:
                menos = (numero(p.get("s")) or 1) < 0
                x = n_(L.g(dondeLinea[(p["l"], a)]))
                f += ("-" if menos else "+") + "N(%s)" % dondeLinea[(p["l"], a)]
                v = (-x if menos else x) if v is None else (v - x if menos else v + x)
            F(wsD, R[k], C_AN + j, "=" + f.lstrip("+"), v, f_c, fmt=FMT["num"], al=DER1)
        X = lambda k: "%s%d" % (col, R[k])
        P = lambda k: "%s%d" % (YC[prev], R[k]) if prev else X(k)
        x = lambda k: L.g(X(k), wsD)
        avg = lambda k: ("IF(AND(ISNUMBER(%s),ISNUMBER(%s)),(%s+%s)/2,%s)" % (X(k), P(k), X(k), P(k), X(k))) if prev else X(k)
        avgV = lambda k: ((x(k) + L.g(P(k), wsD)) / 2 if es_num(x(k)) and es_num(L.g(P(k), wsD)) else x(k)) if prev else x(k)
        por_accion = lambda v: iferror(ar(lambda v_, e_, s_: v_ * e_ / s_, v, L.g(ESC), x("shares")), "")
        # cada cuenta derivada: (fórmula, cómo se calcula su valor); en orden, porque unas usan a las anteriores
        der = [
            ("fcf", '=IF(OR(NOT(ISNUMBER({cap})),NOT(ISNUMBER({cfo})),{cap}=0),"",IF({cap}<0,{cfo}+{cap},{cfo}-{cap}))'.format(cap=X("capex"), cfo=X("cfo")),
             lambda: "" if (not es_num(x("capex")) or not es_num(x("cfo")) or x("capex") == 0) else (x("cfo") + x("capex") if x("capex") < 0 else x("cfo") - x("capex"))),
            ("gp", '=IF(AND(ISNUMBER({r}),ISNUMBER({c})),{r}-{c},"")'.format(r=X("rev"), c=X("cogs")),
             lambda: x("rev") - x("cogs") if es_num(x("rev")) and es_num(x("cogs")) else ""),
            ("opIncM", '=IFERROR({g}-{o},"")'.format(g=X("gp"), o=X("opex")), lambda: iferror(ar(lambda g_, o_: g_ - o_, x("gp"), x("opex")), "")),
            ("capexPos", '=IF(ISNUMBER({c}),-{c},"")'.format(c=X("capex")), lambda: -x("capex") if es_num(x("capex")) else ""),
            ("divPos", '=IF(ISNUMBER({c}),-{c},"")'.format(c=X("div")), lambda: -x("div") if es_num(x("div")) else ""),
            ("ncAssets", '=IFERROR({t}-{c},"")'.format(t=X("ta"), c=X("ca")), lambda: iferror(ar(lambda t_, c_: t_ - c_, x("ta"), x("ca")), "")),
            ("avgFA", "=" + avg("nca"), lambda: avgV("nca")), ("avgTA", "=" + avg("ta"), lambda: avgV("ta")), ("avgInv", "=" + avg("inv"), lambda: avgV("inv")),
            ("avgAR", "=" + avg("ar"), lambda: avgV("ar")), ("avgAP", "=" + avg("ap"), lambda: avgV("ap")),
            ("rps", '=IFERROR({v}*{e}/{s},"")'.format(v=X("rev"), e=ESC, s=X("shares")), lambda: por_accion(x("rev"))),
            ("eps", '=IFERROR({v}*{e}/{s},"")'.format(v=X("ni"), e=ESC, s=X("shares")), lambda: por_accion(x("ni"))),
            ("fcfps", '=IFERROR({v}*{e}/{s},"")'.format(v=X("fcf"), e=ESC, s=X("shares")), lambda: por_accion(x("fcf"))),
            ("fcfps2", '=IFERROR(({c}+{x})*{e}/{s},"")'.format(c=X("cfo"), x=X("capex"), e=ESC, s=X("shares")),
             lambda: iferror(ar(lambda c_, x_, e_, s_: (c_ + x_) * e_ / s_, x("cfo"), x("capex"), L.g(ESC), x("shares")), "")),
            ("bvps", '=IFERROR({v}*{e}/{s},"")'.format(v=X("eq"), e=ESC, s=X("shares")), lambda: por_accion(x("eq"))),
        ]
        for k, f, valor in der:
            F(wsD, R[k], C_AN + j, f, valor(), f_c, fmt=FMT["ps"] if k in POR_ACCION else FMT["num"], al=DER1)
        # revisión: activo = pasivo + capital
        dif = ar(lambda t_, l_, q_: t_ - l_ - q_, x("ta"), x("tl"), x("eq"))
        F(wsD, R_CUADRE, C_AN + j, "=%s-%s-%s" % (X("ta"), X("tl"), X("eq")), dif, f_c, fmt=FMT["num"], al=DER1)
        cuad = "%s%d" % (col, R_CUADRE)
        F(wsD, R_OK, C_AN + j, '=IF(ABS(%s)<=ABS(%s)*0.005,"✓","⚠")' % (cuad, X("ta")),
          si(le(ar(abs, L.g(cuad, wsD)), ar(lambda t_: abs(t_) * 0.005, x("ta"))), "✓", "⚠"), fnt("good", 11, True), al=DER1)
        ok_c = "%s%d" % (col, R_OK)
        wsD.conditional_formatting.add(ok_c, FormulaRule(formula=['%s="⚠"' % ok_c], font=Font(color=C["warn"], bold=True)))
    # un renglón de montos que no cabe completo (acciones en unidades) se abrevia: 1.34B
    for k, _, _ in CUENTAS:
        if fmt_monto([L.g("%s%d" % (YC[a], R[k]), wsD) for a in anios]) == FMT["big"]:
            for a in anios:
                wsD["%s%d" % (YC[a], R[k])].number_format = FMT["big"]
    for k, _, _, _ in DER_:
        if k not in POR_ACCION and fmt_monto([L.g("%s%d" % (YC[a], R[k]), wsD) for a in anios]) == FMT["big"]:
            for a in anios:
                wsD["%s%d" % (YC[a], R[k])].number_format = FMT["big"]
    L.cerrar(wsD, r_finD, "A4", "B19", vista=16)
    ULT = anios[-1]

    # ============================================================ Dashboard (una sola pantalla, como el de la app)
    # Sobre la rejilla: módulo u → columna 2 + u. Izquierda 0–18 · centro 20–36 · derecha 38–52.
    # Renglones: 4 títulos · 5–7 precio/valor/ticker · 8–27 gráfica, supuestos y radar · 28–35 financials y calificaciones.
    wsH = hoja("Dashboard", [U] * PAG, "acc")
    cabecera(wsH, "Dashboard")
    K = lambda u: COL(2 + u)
    H = lambda ref: L.g(ref, wsH)

    def caja(r, u0, u1, v=None, font=None, bg=None, fmt=None, al=None, borde=None):
        cel = poner(wsH, r, 2 + u0, v, font, bg, fmt, al, borde)
        L.unir(wsH, r, 2 + u0, 2 + u1)
        return cel

    def cajaF(r, u0, u1, formula, valor, font=None, bg=None, fmt=None, al=None):
        cel = F(wsH, r, 2 + u0, formula, valor, font, bg, fmt, al)
        L.unir(wsH, r, 2 + u0, 2 + u1)
        return cel

    def cajaE(r, u0, u1, v, fmt=None, al=CEN, size=11):
        return entrada(wsH, r, 2 + u0, v, fmt, al, c2=2 + u1, size=size)

    def barra(r, u0, u1, titulo_b):
        """Barra de título de un panel apilado (mismo alto que los renglones)."""
        panel(wsH, r, 2 + u0, r, 2 + u1, titulo_b, alto_t=None)

    L.alto(wsH, 6, 28)
    T10 = Font(name=F_TIT, size=10, bold=True, color=C["ink2"])
    # --- panel del centro: VALUACIÓN (aquí viven los controles; el resto del libro los usa)
    panel(wsH, 4, 22, 20, 38, "Valuación", "lo amarillo se puede cambiar")
    caja(5, 20, 23, "TICKER", ETQ(), al=IZQ)
    caja(5, 25, 36, "EXPECTATIVAS", ETQ(), al=IZQ)
    caja(6, 20, 23, tic, fnum("acc", 12, True), "editBg", al=CEN)
    cajaE(6, 25, 30, sel_esc, size=12)
    caja(6, 31, 36, "▾ elige el escenario", fnt("mu", 9), al=IZQ)
    L.nombre("Escenario", "Dashboard!$%s$6" % K(25))
    L.nombre("Ticker", "Dashboard!$%s$6" % K(20))
    VARS = [("g10", "NEXT 10 YEARS", "pct"), ("g5", "NEXT 5 YEARS", "pct"), ("dr", "DISCOUNT RATE", "pct"), ("tm", "TERMINAL MULTIPLE", "n"),
            ("mos", "MARGIN OF SAFETY", "pct"), ("dy", "DIVIDEND YIELD", "pct"), ("bb", "BUYBACK", "pct"), ("nm", "NET MARGIN", "pct")]
    rV = FILA_VAR
    U_ESC = [26, 29, 32]
    caja(rV - 1, 20, 25, "VARIABLE", ETQ(), "panel2", al=IZQ)
    for j, esn in enumerate(ESCS):
        caja(rV - 1, U_ESC[j], U_ESC[j] + 2, esn.upper(), ETQ(), "panel2", al=CEN)
    caja(rV - 1, 35, 36, "SE USA", ETQ(), "panel2", al=CEN)
    SUP = {}
    for i, (k, lab, fm) in enumerate(VARS):
        r = rV + i
        caja(r, 20, 25, lab, T10, al=IZQ)
        for j, esn in enumerate(ESCS):
            v = numero(dic(sup.get(esn)).get(k))
            cajaE(r, U_ESC[j], U_ESC[j] + 2, SUP_DEF[k] if v is None else v, '0.0%' if fm == "pct" else '0.##', size=10)
            SUP[(k, esn)] = "Dashboard!$%s$%d" % (K(U_ESC[j]), r)
    rS = FILA_SEL
    CTL = [("INITIAL CASH", "InitialCash", sel_ini, '"Revenue,Net Income,Free Cash Flow"', "qué flujo se usa"),
           ("METHOD", "Metodo", sel_met, '"Dividend,Cash Flow,Value"', "cómo se suma"),
           ("PERIOD (AÑOS)", "Periodo", sel_per, '"5,10"', "5 o 10 años"),
           ("TYPE", "Tipo", sel_tip, '"Shares,Cashflows"', "por acción o total")]
    dvs = [("%s6" % K(25), '"Optimista,Normal,Pesimista"')]
    for i, (lab, nm_, v, lista, pista) in enumerate(CTL):
        r = rS + i
        caja(r, 20, 25, lab, T10, al=IZQ)
        cajaE(r, 26, 31, v, size=10)
        caja(r, 32, 36, "▾ " + pista, fnt("mu", 9), al=IZQ)
        L.nombre(nm_, "Dashboard!$%s$%d" % (K(26), r))
        dvs.append(("%s%d" % (K(26), r), lista))
    for celda, lista in dvs:
        dv = DataValidation(type="list", formula1=lista, allow_blank=False, showDropDown=False)
        wsH.add_data_validation(dv)
        dv.add(celda)
    # «se usa»: como el «no aplica» de la app
    usa = lambda nombre_, v: si(eq(L.nom(nombre_), v), "sí", "no aplica")
    uso = {"nm": ('=IF(InitialCash="Revenue","sí","no aplica")', lambda: usa("InitialCash", "Revenue")),
           "dy": ('=IF(Metodo="Dividend","sí","no aplica")', lambda: usa("Metodo", "Dividend")),
           "bb": ('=IF(Tipo="Shares","sí","no aplica")', lambda: usa("Tipo", "Shares")),
           "g10": ('=IF(Periodo=10,"sí","no aplica")', lambda: usa("Periodo", 10))}
    for i, (k, _, _) in enumerate(VARS):
        r = rV + i
        if k in uso:
            cajaF(r, 35, 36, uso[k][0], uso[k][1](), fnt("mu", 9), al=CEN)
        else:
            caja(r, 35, 36, "sí", fnt("mu", 9), al=CEN)
        for j in range(3):      # lo que no aplica se apaga; el escenario elegido se pinta de dorado
            celda = "%s%d" % (K(U_ESC[j]), r)
            wsH.conditional_formatting.add(celda, FormulaRule(formula=['$%s$%d="no aplica"' % (K(35), r)], font=Font(color=C["mu"])))
            wsH.conditional_formatting.add(celda, FormulaRule(formula=['$%s$%d=UPPER(Escenario)' % (K(U_ESC[j]), rV - 1)], fill=fill("sel")))
    for j in range(3):
        celda = "%s%d" % (K(U_ESC[j]), rV - 1)
        wsH.conditional_formatting.add(celda, FormulaRule(formula=['%s=UPPER(Escenario)' % celda], fill=fill("acc"), font=Font(color=C["bg"], bold=True)))
    # tabla de valor intrínseco por escenario (se llena con Ver cálculo)
    rE = FILA_ESC
    panel(wsH, rE - 2, 22, rE + 4, 38, "Valor intrínseco por escenario", alto_t=None)
    U_TAB = [(20, 22), (23, 26), (27, 30), (31, 33), (34, 36)]
    for j, t in enumerate(["ESCENARIO", "5 AÑOS", "10 AÑOS", "VS PRECIO", "COMPRA ≤"]):
        caja(rE - 1, U_TAB[j][0], U_TAB[j][1], t, ETQ(), "panel2", al=IZQ if j == 0 else DER1)
    cE, c5, c10, cVS, cCO = (K(u0) for u0, _ in U_TAB)

    # ============================================================ Ver cálculo (DCF año por año, por escenario)
    PXV = 120       # aquí la columna de año es más ancha: las proyecciones crecen (1,488,311,387)
    wsV = hoja("Ver cálculo", [220] + [PXV] * 10 + [10, 160], "acc", ALTO_T)
    cabecera(wsV, "Ver cálculo")
    panel(wsV, 4, 2, 4, 14, "Ver cálculo", c_nota=3,
          nota="El DCF año por año de cada escenario, igual que la app. Aquí no se captura nada: los supuestos y lo que eliges se cambian en el Dashboard.")
    L.alto(wsV, 5, 3)
    L.alto(wsV, 6, 3)
    L.alto(wsV, 13, 6)
    V = lambda ref: L.g(ref, wsV)
    panel(wsV, 7, 2, 12, 12, "Base", "último año: %s" % ULT, alto_t=ALTO_T)
    base = [("Revenue (%s)" % ULT, d("rev", ULT), FMT["num"]), ("Net income (%s)" % ULT, d("ni", ULT), FMT["num"]),
            ("Free cash flow (%s)" % ULT, d("fcf", ULT), FMT["num"]), ("Shares (%s)" % ULT, d("shares", ULT), FMT["big"])]
    BASE = {}
    for i, (lab, ref, fm) in enumerate(base):
        poner(wsV, 8 + i, 2, lab, fnt("ink2"), al=IZQ)
        F(wsV, 8 + i, 3, "=N(%s)" % ref, n_(L.g(ref)), fnum("ink"), fmt=fm, al=DER1)
        BASE[i] = "'Ver cálculo'!$C$%d" % (8 + i)
    if compat:  # el Excel original no multiplica por la escala al pasar a «por acción»
        poner(wsV, 12, 2, "Escala (modo Excel original: 1)", fnt("ink2"), al=IZQ)
        poner(wsV, 12, 3, 1, fnum("ink"), fmt='#,##0', al=DER1)
    else:
        poner(wsV, 12, 2, "Escala", fnt("ink2"), al=IZQ)
        F(wsV, 12, 3, "=" + ESC, L.g(ESC), fnum("ink"), fmt='#,##0', al=DER1)
    # lo elegido en el Dashboard, a la vista
    poner(wsV, 7, 5, "LO QUE ELEGISTE EN EL DASHBOARD", ETQ(), "head", al=IZQ)
    for i, (lab, nm_) in enumerate([("Escenario", "Escenario"), ("Initial cash", "InitialCash"), ("Method", "Metodo"), ("Period (años)", "Periodo"), ("Type", "Tipo")]):
        poner(wsV, 8 + i, 5, lab, fnt("ink2"), al=IZQ)
        F(wsV, 8 + i, 6, "=" + nm_, L.nom(nm_), fnum("acc", 10, True), al=IZQ)
    Lrev, Lni, Lfcf, Lsh, Lesc = BASE[0], BASE[1], BASE[2], BASE[3], "'Ver cálculo'!$C$12"
    IV = {}
    FILAS = ["Crecimiento", "Shares", "Revenue", "Net income", "Free cash flow", "Net income (ventas × margen)", "EPS", "EPS (por margen)", "FCF per share",
             "Flujo usado (Initial cash)", "Valor presente", "Dividendo descontado"]
    FUERTES = ("Flujo usado (Initial cash)", "Valor presente")
    pasos = ["1 ·  Base: lo último reportado (ventas, utilidad, flujo libre y acciones).",
             "2 ·  Cada año crece a la tasa del escenario: «Next 5 years» los años 1 a 5 y «Next 10 years» los años 6 a 10. Las acciones bajan con «Buyback» los primeros 5 años.",
             "3 ·  El flujo usado depende de «Initial cash» (ventas × margen, utilidad o flujo libre) y de «Type» (por acción o total).",
             "4 ·  Cada flujo se trae a valor presente con la «Discount rate».",
             "5 ·  Valor terminal = flujo del último año × «Terminal multiple», también descontado.",
             "6 ·  Valor intrínseco = valores presentes + valor terminal, según el «Method». Precio de compra = valor × (1 − «Margin of safety»)."]
    altos_p = [max(2, -(-(lineas_txt(t, 160 - 24, 9) * 15 + 22) // ALTO_T)) for t in pasos]      # renglones que ocupa cada paso
    panel(wsV, 7, 14, 8 + sum(altos_p), 14, "Cómo se calcula", alto_t=ALTO_T)
    rp = 8
    for t, alto_p in zip(pasos, altos_p):
        if rp <= 13 < rp + alto_p:          # el renglón 13 es el aire entre paneles (6 px): el paso que lo cruza toma uno más
            alto_p += 1
        poner(wsV, rp, 14, t, fnt("ink2", 9), al=AJU_A)
        L.unir(wsV, rp, 14, 14, rp + alto_p - 1)
        rp += alto_p
    r = 14
    for esn in ESCS:
        p = lambda k: SUP[(k, esn)]
        pV = lambda k: L.g(SUP[(k, esn)])
        panel(wsV, r, 2, r + 19, 12, "Escenario %s" % esn, "", alto_t=ALTO_T)
        F(wsV, r, 12, '=IF(Escenario="%s","● EN USO","")' % esn, si(eq(L.nom("Escenario"), esn), "● EN USO", ""), ETQ("acc"), al=DER1)
        wsV.conditional_formatting.add("B%d:L%d" % (r, r), FormulaRule(formula=['Escenario="%s"' % esn], fill=fill("sel")))
        poner(wsV, r + 1, 2, "AÑO", ETQ(), "panel2", al=IZQ, borde=Border(bottom=lado("line")))
        for t in range(1, 11):
            poner(wsV, r + 1, 2 + t, t, ETQ(), "panel2", al=DER1, borde=Border(bottom=lado("line")))
        RR = {nm_: r + 2 + i for i, nm_ in enumerate(FILAS)}
        for nm_, rr in RR.items():
            poner(wsV, rr, 2, nm_, fnt("ink" if nm_ in FUERTES else "ink2", 10, nm_ in FUERTES), al=IZQ)
        for t in range(1, 11):
            cl, pc = COL(2 + t), COL(1 + t)
            q = lambda nm_: "%s%d" % (cl, RR[nm_])
            qp = lambda nm_, base_: ("%s%d" % (pc, RR[nm_])) if t > 1 else base_
            ps = lambda v: 'IF(Tipo="Cashflows",%s,IFERROR(%s*%s/%s,0))' % (v, v, Lesc, q("Shares"))
            psV = lambda ref: si(eq(L.nom("Tipo"), "Cashflows"), V(ref), iferror(ar(lambda v_, e_, s_: v_ * e_ / s_, V(ref), V(Lesc), V(q("Shares"))), 0))
            crece = lambda nm_, base_: ar(lambda a_, g_: a_ * (1 + g_), V(qp(nm_, base_)), V(q("Crecimiento")))
            celdas = [   # (renglón, fórmula, cómo se calcula su valor) en orden: cada una usa a las de arriba
                ("Crecimiento", "=IF(%d<=5,%s,%s)" % (t, p("g5"), p("g10")), lambda: pV("g5") if t <= 5 else pV("g10")),
                ("Shares", "=IF(%d<=5,%s*(1-%s),%s)" % (t, qp("Shares", Lsh), p("bb"), qp("Shares", Lsh)),
                 lambda: ar(lambda s_, b_: s_ * (1 - b_), V(qp("Shares", Lsh)), pV("bb")) if t <= 5 else V(qp("Shares", Lsh))),
                ("Revenue", "=%s*(1+%s)" % (qp("Revenue", Lrev), q("Crecimiento")), lambda: crece("Revenue", Lrev)),
                ("Net income", "=%s*(1+%s)" % (qp("Net income", Lni), q("Crecimiento")), lambda: crece("Net income", Lni)),
                ("Free cash flow", "=%s*(1+%s)" % (qp("Free cash flow", Lfcf), q("Crecimiento")), lambda: crece("Free cash flow", Lfcf)),
                ("Net income (ventas × margen)", "=%s*%s" % (q("Revenue"), p("nm")), lambda: ar(lambda a_, b_: a_ * b_, V(q("Revenue")), pV("nm"))),
                ("EPS", "=" + ps(q("Net income")), lambda: psV(q("Net income"))),
                ("EPS (por margen)", "=" + ps(q("Net income (ventas × margen)")), lambda: psV(q("Net income (ventas × margen)"))),
                ("FCF per share", "=" + ps(q("Free cash flow")), lambda: psV(q("Free cash flow"))),
                ("Flujo usado (Initial cash)", '=IF(InitialCash="Net Income",%s,IF(InitialCash="Free Cash Flow",%s,%s))' % (q("EPS"), q("FCF per share"), q("EPS (por margen)")),
                 lambda: si(eq(L.nom("InitialCash"), "Net Income"), V(q("EPS")), si(eq(L.nom("InitialCash"), "Free Cash Flow"), V(q("FCF per share")), V(q("EPS (por margen)"))))),
                ("Valor presente", "=%s/(1+%s)^%d" % (q("Flujo usado (Initial cash)"), p("dr"), t),
                 lambda: ar(lambda f_, dr_: f_ / pot(1 + dr_, t), V(q("Flujo usado (Initial cash)")), pV("dr"))),
                ("Dividendo descontado", "=%s*%s" % (q("Valor presente"), p("dy")), lambda: ar(lambda a_, b_: a_ * b_, V(q("Valor presente")), pV("dy"))),
            ]
            for nm_, f, valor in celdas:
                fm = FMT["pct"] if nm_ == "Crecimiento" else FMT["big"] if nm_ == "Shares" else (FMT["num"] if nm_ in ("Revenue", "Net income", "Free cash flow", "Net income (ventas × margen)") else FMT["dinero"])
                F(wsV, RR[nm_], 2 + t, f, valor(), fnum("ink" if nm_ in FUERTES else "ink2", 10, nm_ in FUERTES), fmt=fm, al=DER1)
        rr = r + 2 + len(FILAS) + 1
        cf5, cf10 = "%s%d" % (COL(7), RR["Flujo usado (Initial cash)"]), "%s%d" % (COL(12), RR["Flujo usado (Initial cash)"])
        rpv = lambda a, b: "%s%d:%s%d" % (COL(2 + a), RR["Valor presente"], COL(2 + b), RR["Valor presente"])
        rdv = lambda a, b: "%s%d:%s%d" % (COL(2 + a), RR["Dividendo descontado"], COL(2 + b), RR["Dividendo descontado"])
        S = lambda rango: suma(L.rng(rango, wsV))
        f_gris = fnum("ink2")
        poner(wsV, rr, 2, "Valor terminal (5)", fnt("ink2"), al=IZQ)
        F(wsV, rr, 3, "=%s*%s" % (cf5, p("tm")), ar(lambda a_, b_: a_ * b_, V(cf5), pV("tm")), f_gris, fmt=FMT["dinero"], al=DER1)
        poner(wsV, rr, 6, "Valor terminal (10)", fnt("ink2"), al=DER1)
        F(wsV, rr, 7, "=%s*%s" % (cf10, p("tm")), ar(lambda a_, b_: a_ * b_, V(cf10), pV("tm")), f_gris, fmt=FMT["dinero"], al=DER1)
        tv5, tv10 = "C%d" % rr, "G%d" % rr
        pv5, pv10 = "(%s/(1+%s)^5)" % (tv5, p("dr")), "(%s/(1+%s)^10)" % (tv10, p("dr"))
        pv5V = ar(lambda tv_, dr_: tv_ / pot(1 + dr_, 5), V(tv5), pV("dr"))
        pv10V = ar(lambda tv_, dr_: tv_ / pot(1 + dr_, 10), V(tv10), pV("dr"))
        mas2, mas3 = (lambda a_, b_: a_ + b_), (lambda a_, b_, c_: a_ + b_ + c_)
        # valor a 10 años: la app suma también los flujos 1–5; el Excel original (modo compatible) no
        diez = lambda rango610, rango15: (("=SUM(%s)+%s" % (rango610, pv10), ar(mas2, S(rango610), pv10V)) if compat else
                                          ("=SUM(%s)+%s+SUM(%s)" % (rango610, pv10, rango15), ar(mas3, S(rango610), pv10V, S(rango15))))
        met = [("Cash Flow", ("=SUM(%s)+%s" % (rpv(1, 5), pv5), ar(mas2, S(rpv(1, 5)), pv5V)), diez(rpv(6, 10), rpv(1, 5))),
               ("Dividend", ("=SUM(%s)+%s" % (rdv(1, 5), pv5), ar(mas2, S(rdv(1, 5)), pv5V)), diez(rdv(6, 10), rdv(1, 5))),
               ("Value", ("=" + pv5, pv5V), ("=" + pv10, pv10V))]
        for c in range(2, 10):
            wsV.cell(row=rr + 1, column=c).fill = fill("panel2")
            wsV.cell(row=rr + 1, column=c).border = Border(bottom=lado("line"))
        poner(wsV, rr + 1, 2, "MÉTODO", ETQ(), "panel2", al=IZQ)
        for j, t_ in enumerate(["VALOR 5 AÑOS", "VALOR 10 AÑOS", "COMPRA ≤ 5", "COMPRA ≤ 10"]):
            poner(wsV, rr + 1, 3 + j * 2, t_, ETQ(), "panel2", al=DER1)
        seguro = lambda ref: ar(lambda v_, m_: v_ * (1 - m_), V(ref), pV("mos"))
        for i, (mk, (f5, v5), (f10, v10)) in enumerate(met):
            ri = rr + 2 + i
            poner(wsV, ri, 2, mk, fnt("ink", 10, True), al=IZQ)
            F(wsV, ri, 3, f5, v5, fnum("ink", 10, True), fmt=FMT["dinero"], al=DER1)
            F(wsV, ri, 5, f10, v10, fnum("ink", 10, True), fmt=FMT["dinero"], al=DER1)
            F(wsV, ri, 7, "=C%d*(1-%s)" % (ri, p("mos")), seguro("C%d" % ri), fnum("good"), fmt=FMT["dinero"], al=DER1)
            F(wsV, ri, 9, "=E%d*(1-%s)" % (ri, p("mos")), seguro("E%d" % ri), fnum("good"), fmt=FMT["dinero"], al=DER1)
            wsV.conditional_formatting.add("B%d:I%d" % (ri, ri), FormulaRule(formula=['$B%d=Metodo' % ri], fill=fill("sel")))
        fila = lambda c_, rr=rr: "INDEX('Ver cálculo'!$%s$%d:$%s$%d,MATCH(Metodo,'Ver cálculo'!$B$%d:$B$%d,0))" % (c_, rr + 2, c_, rr + 4, rr + 2, rr + 4)
        filaV = lambda c_, rr=rr: indice(L.rng("%s%d:%s%d" % (c_, rr + 2, c_, rr + 4), wsV), coincidir(L.nom("Metodo"), L.rng("B%d:B%d" % (rr + 2, rr + 4), wsV)))
        IV[esn] = {k: (fila(c_), filaV(c_)) for k, c_ in (("iv5", "C"), ("iv10", "E"), ("sm5", "G"), ("sm10", "I"))}
        L.alto(wsV, r + 20, 6)
        r = rr + 6
    r_finV = r - 2
    # tabla por escenario en el Dashboard
    for i, esn in enumerate(ESCS):
        rr = rE + i
        caja(rr, U_TAB[0][0], U_TAB[0][1], esn, fnt("ink", 10, True), al=IZQ)
        cajaF(rr, U_TAB[1][0], U_TAB[1][1], "=" + IV[esn]["iv5"][0], IV[esn]["iv5"][1], fnum("ink"), fmt='"$"#,##0.00', al=DER1)
        cajaF(rr, U_TAB[2][0], U_TAB[2][1], "=" + IV[esn]["iv10"][0], IV[esn]["iv10"][1], fnum("ink"), fmt='"$"#,##0.00', al=DER1)
        diez = eq(L.nom("Periodo"), 10)
        cajaF(rr, U_TAB[3][0], U_TAB[3][1], '=IFERROR(IF(Periodo=10,%s%d,%s%d)/Precio-1,"")' % (c10, rr, c5, rr),
              iferror(ar(lambda x_, p_: x_ / p_ - 1, si(diez, H("%s%d" % (c10, rr)), H("%s%d" % (c5, rr))), precio), ""), fnum("ink"), fmt='0%', al=DER1)
        cajaF(rr, U_TAB[4][0], U_TAB[4][1], "=IF(Periodo=10,%s,%s)" % (IV[esn]["sm10"][0], IV[esn]["sm5"][0]), si(diez, IV[esn]["sm10"][1], IV[esn]["sm5"][1]),
              fnum("good"), fmt='"$"#,##0.00', al=DER1)
        for cc in (cE, c5, c10, cVS, cCO):      # el escenario elegido, con fondo; su valor (5 o 10 años), en dorado
            wsH.conditional_formatting.add("%s%d" % (cc, rr), FormulaRule(formula=['$%s$%d=Escenario' % (cE, rr)], fill=fill("sel")))
        wsH.conditional_formatting.add("%s%d" % (c5, rr), FormulaRule(formula=['AND($%s$%d=Escenario,Periodo=5)' % (cE, rr)], fill=fill("acc"), font=Font(color=C["bg"], bold=True)))
        wsH.conditional_formatting.add("%s%d" % (c10, rr), FormulaRule(formula=['AND($%s$%d=Escenario,Periodo=10)' % (cE, rr)], fill=fill("acc"), font=Font(color=C["bg"], bold=True)))
        _rojo_verde(wsH, "%s%d" % (cVS, rr))
    rgE = lambda c_: "Dashboard!$%s$%d:$%s$%d" % (c_, rE, c_, rE + 2)
    cualF = "MATCH(Escenario,%s,0)" % rgE(cE)
    selIV = "IF(Periodo=10,INDEX(%s,%s),INDEX(%s,%s))" % (rgE(c10), cualF, rgE(c5), cualF)
    selSM = "INDEX(%s,%s)" % (rgE(cCO), cualF)
    cual = coincidir(L.nom("Escenario"), L.rng(rgE(cE)))
    selIVv = si(eq(L.nom("Periodo"), 10), indice(L.rng(rgE(c10)), cual), indice(L.rng(rgE(c5)), cual))
    selSMv = indice(L.rng(rgE(cCO)), cual)
    lk = caja(rE + 4, 20, 36, "Cómo se calcula, año por año: hoja «Ver cálculo»  ›", fnt("acc", 10, True), al=IZQ)
    L.enlace(lk, "Ver cálculo")

    # --- panel izquierdo: STOCK PERFORMANCE (arriba) y FINANCIALS · CRECIMIENTO (abajo)
    panel(wsH, 4, 2, 27, 20, "Stock performance", "%s · %s" % (tic, mon))
    for lab, u0 in (("CURRENT PRICE · %s" % mon, 0), ("INTRINSIC VALUE · %s" % mon, 7), ("SAFETY MARGIN · %s" % mon, 13)):
        caja(5, u0, u0 + 5, lab, ETQ(), al=IZQ)
    cajaE(6, 0, 5, precio, '"$"#,##0.00', IZQ, 16)
    L.nombre("Precio", "Dashboard!$%s$6" % K(0))
    cIV, cSM = K(7), K(13)
    cajaF(6, 7, 12, "=" + selIV, selIVv, fnum("acc", 16, True), fmt='"$"#,##0.00', al=IZQ)
    cajaF(6, 13, 18, "=" + selSM, selSMv, fnum("good", 16, True), fmt='"$"#,##0.00', al=IZQ)
    caja(7, 0, 5, "precio al exportar · cámbialo", fnt("mu", 9), al=IZQ)
    contra = lambda ref: iferror(cat(texto(ar(lambda v_, p_: v_ / p_ - 1, H(ref), L.nom("Precio")), "+0.0%;-0.0%"), " vs precio"), "")
    cajaF(7, 7, 12, '=IFERROR(TEXT(%s6/Precio-1,"+0.0%%;-0.0%%")&" vs precio","")' % cIV, contra("%s6" % cIV), fnum("ink2", 9), al=IZQ)
    cajaF(7, 13, 18, '=IFERROR(TEXT(%s6/Precio-1,"+0.0%%;-0.0%%")&" vs precio","")' % cSM, contra("%s6" % cSM), fnum("ink2", 9), al=IZQ)
    for cc in (cIV, cSM):
        wsH.conditional_formatting.add("%s7" % cc, FormulaRule(formula=['$%s$6<Precio' % cc], font=Font(color=C["bad"])))
        wsH.conditional_formatting.add("%s7" % cc, FormulaRule(formula=['$%s$6>=Precio' % cc], font=Font(color=C["good"])))
    L.nombre("Compra", "Dashboard!$%s$6" % cSM)
    L.nombre("ValorIntrinsecoSel", "Dashboard!$%s$6" % cIV)
    L.nombre("CompraSel", "Dashboard!$%s$6" % cSM)
    # veredicto como el screener
    caja(8, 0, 2, "VEREDICTO", ETQ(), al=IZQ)
    ver = ('=IF(NOT(ISNUMBER({iv})),"SIN VALUAR",IF({iv}<=0,"REVISAR",IF(Precio<={sm},"● COMPRA",IF(Precio<{iv}*0.9,"SUBVALUADA",IF(Precio<={iv}*1.1,"PRECIO JUSTO","SOBREVALUADA")))))'
           ).format(iv="%s6" % cIV, sm="%s6" % cSM)
    d6, f6, pr = H("%s6" % cIV), H("%s6" % cSM), L.nom("Precio")
    verV = ("SIN VALUAR" if not es_num(d6) else "REVISAR" if d6 <= 0 else
            si(le(pr, f6), "● COMPRA", si(lt(pr, ar(lambda v_: v_ * 0.9, d6)), "SUBVALUADA", si(le(pr, ar(lambda v_: v_ * 1.1, d6)), "PRECIO JUSTO", "SOBREVALUADA"))))
    cajaF(8, 3, 8, ver, verV, fnum("ink", 10, True), "editBg", al=CEN)
    cVer = "%s8" % K(3)
    L.nombre("Veredicto", "Dashboard!$%s$8" % K(3))
    for txt_, bgc, fc in (("● COMPRA", "good", "bg"), ("SUBVALUADA", "editBg", "good"), ("PRECIO JUSTO", "editBg", "acc"), ("SOBREVALUADA", "editBg", "bad"), ("REVISAR", "editBg", "warn")):
        wsH.conditional_formatting.add(cVer, FormulaRule(formula=['$%s$8="%s"' % (K(3), txt_)], fill=fill(bgc), font=Font(color=C[fc], bold=True)))
    caja(8, 10, 18, "compra = valor × (1 − margen de seguridad)", fnt("mu", 9), al=IZQ)
    # el resultado, también en «Ver cálculo»
    poner(wsV, 7, 9, "EL RESULTADO", ETQ(), "head", al=IZQ)
    for i, (lab, nm_, fm, col_) in enumerate([("Precio", "Precio", '"$"#,##0.00', "edit"), ("Valor intrínseco", "ValorIntrinsecoSel", '"$"#,##0.00', "acc"),
                                              ("Precio de compra", "CompraSel", '"$"#,##0.00', "good"), ("Veredicto", "Veredicto", None, "ink")]):
        poner(wsV, 8 + i, 9, lab, fnt("ink2"), al=IZQ)
        F(wsV, 8 + i, 11, "=" + nm_, L.nom(nm_), fnum(col_, 10, True), fmt=fm, al=DER1)
    L.cerrar(wsV, r_finV, "C4", "C8", vista=33)
    # precios del último año (hoja oculta) + gráfica
    wsP = wb.create_sheet("_precios")
    wsP.sheet_state = "hidden"
    prec = []
    for x in e.get("precios") or []:
        try:
            f_ = datetime.datetime.strptime(str(x["f"])[:10], "%Y-%m-%d")
        except (KeyError, TypeError, ValueError):
            continue
        if numero(x.get("c")) is not None:
            prec.append((f_, x["c"]))
    prec = sorted(prec, key=lambda x: x[0])[-252:]
    series_p = [(3, "ValorIntrinsecoSel"), (4, "CompraSel")] + ([(5, "Precio")] if precio is not None else [])     # las líneas de la app
    for j, t in enumerate(["Fecha", "Cierre", "Intrinsic value", "Margin of safety", "Precio actual"][:2 + len(series_p)]):
        wsP.cell(row=1, column=1 + j).value = t
        L.vals[("_precios", "%s1" % COL(1 + j))] = t
    for i, (f_, c_) in enumerate(prec):
        wsP.cell(row=2 + i, column=1).value = "%s %s" % (MESES[f_.month - 1], f_.strftime("%y"))
        wsP.cell(row=2 + i, column=2).value = c_
        for j, nm_ in series_p:
            cel = wsP.cell(row=2 + i, column=j)
            cel.value = "=" + nm_
            L.vals[("_precios", cel.coordinate)] = L.sombras[("_precios", cel.coordinate)] = _normal(L.nom(nm_))
    if len(prec) > 2:
        ch = LineChart()
        ch.title = None
        datos = Reference(wsP, min_col=2, max_col=2 + len(series_p), min_row=1, max_row=len(prec) + 1)
        ch.add_data(datos, titles_from_data=True)
        ch.set_categories(Reference(wsP, min_col=1, min_row=2, max_row=len(prec) + 1))
        linea(ch.series[0], "ink", 19000)
        linea(ch.series[1], "acc", 15000, True)
        linea(ch.series[2], "good", 15000, True)
        if len(ch.series) > 3:
            linea(ch.series[3], "ink", 12000, True)
        estilo_chart(ch)
        ch.x_axis.tickLblSkip = max(1, len(prec) // 6)
        ch.x_axis.tickMarkSkip = max(1, len(prec) // 6)
        ch.y_axis.number_format = '#,##0'
        L.grafica(wsH, ch, 9, 2, 27, 20)
    else:
        caja(17, 0, 18, "Sin historial de precios: en la app, «Actualizar datos» lo trae.", fnt("mu", 10), al=CEN)
    # FINANCIALS: crecimiento (izquierda) y ratios (centro), con el mismo periodo elegible
    rFi = FILA_FIN
    panel(wsH, rFi - 2, 2, FILA_ULT, 20, "Financials · crecimiento", alto_t=None)
    caja(rFi - 2, 9, 15, "PERIODO (AÑOS)  ▾", ETQ(), "head", al=DER1)
    cajaE(rFi - 2, 16, 18, 3, size=10)
    L.nombre("PerFin", "Dashboard!$%s$%d" % (K(16), rFi - 2))
    dv = DataValidation(type="list", formula1='"3,5,6,10"', allow_blank=False)
    wsH.add_data_validation(dv)
    dv.add("%s%d" % (K(16), rFi - 2))
    panel(wsH, rFi - 2, 22, FILA_ULT, 38, "Financials · ratios", "mismo periodo", alto_t=None)
    U_CRE = [(0, 6), (7, 10), (11, 14), (15, 18)]
    U_RAT = [(20, 25), (26, 28), (29, 32), (33, 36)]
    for U_X, tit in ((U_CRE, "CUENTA"), (U_RAT, "RAZÓN")):
        for j, t in enumerate([tit.upper(), "CAGR", "RECIENTE", "PASADO"]):
            caja(rFi - 1, U_X[j][0], U_X[j][1], t, ETQ(), "panel2", al=IZQ if j == 0 else DER1)
    cCA = K(U_CRE[1][0])
    # «pasado» = el dato de hace PerFin años; si no hay tantos años, queda vacío (INDEX con 0 daría otro año)
    pasado = lambda rango: 'IF(PerFin<%d,INDEX(%s,%d-PerFin),"")' % (n, rango, n)
    pasadoV = lambda rango: si(lt(L.nom("PerFin"), n), indice(L.rng(rango), ar(lambda p_: n - p_, L.nom("PerFin"))), "")
    cagrV = lambda a_, b_: iferror(ar(lambda x_, y_, p_: pot(x_ / y_, 1 / p_) - 1, a_, b_, L.nom("PerFin")), "")
    rng = lambda k: "Cableado!$%s$%d:$%s$%d" % (YC[anios[0]], R[k], YC[ULT], R[k])
    rec = lambda k: "INDEX(%s,%d)" % (rng(k), n)
    recV = lambda k: indice(L.rng(rng(k)), n)
    for i, (lab, k, big) in enumerate([("Revenue", "rev", True), ("RPS", "rps", False), ("Net Income", "ni", True), ("EPS", "eps", False),
                                        ("Free Cash Flow", "fcf", True), ("FCFPS", "fcfps", False)]):
        rr = rFi + i
        fondo = "panel2" if i % 2 else "panel"
        caja(rr, U_CRE[0][0], U_CRE[0][1], lab, fnt("ink2", 10), fondo, al=IZQ)
        cajaF(rr, U_CRE[1][0], U_CRE[1][1], '=IFERROR((%s/%s)^(1/PerFin)-1,"")' % (rec(k), pasado(rng(k))), cagrV(recV(k), pasadoV(rng(k))), fnum("ink"), fondo, FMT["pct"], DER1)
        mult = "*%s" % ESC if big else ""
        por = (lambda v_: iferror(ar(lambda a_, e_: a_ * e_, v_, L.g(ESC)), "")) if big else (lambda v_: iferror(v_, ""))
        cajaF(rr, U_CRE[2][0], U_CRE[2][1], '=IFERROR(%s%s,"")' % (rec(k), mult), por(recV(k)), fnum("ink", 10, True), fondo, FMT["big"] if big else FMT["ps"], DER1)
        cajaF(rr, U_CRE[3][0], U_CRE[3][1], '=IFERROR(%s%s,"")' % (pasado(rng(k)), mult), por(pasadoV(rng(k))), fnum("ink2"), fondo, FMT["big"] if big else FMT["ps"], DER1)
        _rojo_verde(wsH, "%s%d" % (cCA, rr))
    ratios_d = [("ROE", "Profitability", 0), ("ROA", "Profitability", 1), ("Current ratio", "Liquidity", 0), ("Cash ratio", "Liquidity", 3),
                ("Debt to equity", "Debt", 0), ("Interest coverage", "Debt", 1)]

    # --- panel derecho: COMPANY'S RESULTS (radar y calificaciones)
    pesos = dic(e.get("pesos"))
    pH = 0.55 if numero(pesos.get("hist")) is None else pesos["hist"]
    pI = 0.45 if numero(pesos.get("ind")) is None else pesos["ind"]
    panel(wsH, 4, 40, FILA_ULT, 54, "Company's results", "%.0f%% histórico + %.0f%% industria" % (pH * 100, pI * 100))
    rA = FILA_CAL
    cRES, cHIS, cIND = K(44), K(47), K(50)
    for u0, u1, t, al_ in ((38, 43, "ÁREA  ·  clic para abrirla", IZQ), (44, 46, "RESULT.", DER1), (47, 49, "HIST.", CEN), (50, 52, "INDUSTRIA", CEN)):
        caja(rA - 1, u0, u1, t, ETQ(), "panel2", al=al_)
    claves = {"Profitability": "Profitability", "Liquidity": "Liquidity", "Margins": "Margenes", "Dividends": "Dividends", "Growth": "Growth",
              "FCF & Capex": "FCF & CAPEX", "Market": "Market", "Efficiency": "Efficiency", "Debt": "Debt"}
    cal = dic(e.get("calif"))
    for i, (a, _) in enumerate(AREAS):
        rr = rA + i
        fondo = "panel2" if i % 2 else "panel"
        k = dic(cal.get(claves[a]))
        L.enlace(caja(rr, 38, 42, a, fnt("ink", 10), fondo, al=IZQ), a)
        L.enlace(caja(rr, 43, 43, "›", fnt("acc", 10, True), fondo, al=CEN), a)
        cajaE(rr, 47, 49, numero(k.get("hist")), '0.0', size=10)
        cajaE(rr, 50, 52, numero(k.get("ind")), '0.0', size=10)
        q_, r_ = H("%s%d" % (cHIS, rr)), H("%s%d" % (cIND, rr))
        cajaF(rr, 44, 46, '=IF(AND(ISNUMBER({h}{r}),ISNUMBER({i}{r})),{h}{r}*{ph!r}+{i}{r}*{pi!r},"–")'.format(h=cHIS, i=cIND, r=rr, ph=pH, pi=pI),
              q_ * pH + r_ * pI if es_num(q_) and es_num(r_) else "–", fnum("ink", 10, True), fondo, '0.0', DER1)
        celda = "%s%d" % (cRES, rr)
        for cond, colr in (("{c}>=8", "good"), ("AND({c}>=5,{c}<8)", "warn"), ("{c}<5", "bad")):
            wsH.conditional_formatting.add(celda, FormulaRule(formula=['AND(ISNUMBER(%s),%s)' % (celda, cond.format(c=celda))], font=Font(color=C[colr], bold=True)))
    caja(rA + 9, 38, 52, "Califica del 1 al 10 en lo amarillo: el radar se dibuja solo.", fnt("mu", 9), al=IZQ)
    rad = RadarChart()
    rad.type = "marker"
    for cc in (cHIS, cIND):
        col_i = column_index_from_string(cc)
        rad.add_data(Reference(wsH, min_col=col_i, max_col=col_i, min_row=rA, max_row=rA + 8), titles_from_data=False)
    rad.series[0].tx = SeriesLabel(v="Histórico")
    rad.series[1].tx = SeriesLabel(v="Industria")
    rad.set_categories(Reference(wsH, min_col=40, min_row=rA, max_row=rA + 8))
    linea(rad.series[0], "acc", 19000)
    linea(rad.series[1], "warn", 19000)
    estilo_chart(rad)
    rad.y_axis.scaling.min, rad.y_axis.scaling.max = 0, 10
    rad.y_axis.delete = True
    L.grafica(wsH, rad, 5, 40, rA - 2, 54)

    # ============================================================ las 9 áreas de análisis
    # cada métrica: fórmula por año (expr) y su valor (val), que recibe g(cuenta) = el dato de ese año en Cableado
    def m(nombre, fmt, formula_txt, par, filas):
        return {"n": nombre, "fmt": fmt, "f": formula_txt, "expr": par[0], "val": par[1], "filas": filas}

    cuenta = lambda k: ((lambda a: d(k, a)), (lambda g: g(k)))
    entre = lambda num_, den: ((lambda a: 'IFERROR(%s/%s,"")' % (d(num_, a), d(den, a))),
                               (lambda g: iferror(ar(lambda x_, y_: x_ / y_, g(num_), g(den)), "")))
    mm = lambda nombre, fmt, formula_txt: {"n": nombre, "fmt": fmt, "f": formula_txt}       # las de Market se arman en su hoja
    AREA_DEF = {
        "Profitability": ("Retorno que genera la utilidad sobre activos y capital.", [
            m("ROE", "pct", "Net income ÷ Equity", entre("ni", "eq"), ["ni", "eq"]),
            m("ROA", "pct", "Net income ÷ Assets", entre("ni", "ta"), ["ni", "ta"]),
            m("ROTE", "pct", "Net income ÷ Tangible equity", entre("ni", "tangEq"), ["ni", "tangEq"]),
            m("ROI", "pct", "Net income ÷ Intangibles (como en el Excel)", entre("ni", "intang"), ["ni", "intang"])]),
        "Liquidity": ("Capacidad de pagar lo de corto plazo con lo de corto plazo.", [
            m("Current ratio", "x", "Current assets ÷ Current liabilities", entre("ca", "cl"), ["ca", "cl"]),
            m("Acid test", "x", "(CA − Inventory − Prepaid) ÷ CL",
              (lambda a: 'IFERROR((%s-N(%s)-N(%s))/%s,"")' % (d("ca", a), d("inv", a), d("prepaid", a), d("cl", a)),
               lambda g: iferror(ar(lambda c_, i_, p_, l_: (c_ - i_ - p_) / l_, g("ca"), n_(g("inv")), n_(g("prepaid")), g("cl")), "")), ["ca", "inv", "prepaid", "cl"]),
            m("Quick ratio", "x", "(CA − Inventory) ÷ CL",
              (lambda a: 'IFERROR((%s-%s)/%s,"")' % (d("ca", a), d("inv", a), d("cl", a)),
               lambda g: iferror(ar(lambda c_, i_, l_: (c_ - i_) / l_, g("ca"), g("inv"), g("cl")), "")), ["ca", "inv", "cl"]),
            m("Cash ratio", "x", "Cash ÷ Current liabilities", entre("cash", "cl"), ["cash", "cl"]),
            m("Working capital", "x", "Current assets vs Current liabilities", entre("ca", "cl"), ["ca", "cl"])]),
        "Margins": ("Cuánto de cada peso vendido queda como utilidad en cada escalón.", [
            m("Gross margin", "pct", "(Revenue − COGS) ÷ Revenue", entre("gp", "rev"), ["rev", "cogs", "gp"]),
            m("Operating margin", "pct", "(Gross profit − Opex) ÷ Revenue", entre("opIncM", "rev"), ["gp", "opex", "opIncM"]),
            m("Net margin", "pct", "Net income ÷ Revenue", entre("ni", "rev"), ["rev", "ni"]),
            m("FCF margin", "pct", "Free cash flow ÷ Revenue", entre("fcf", "rev"), ["cfo", "capexPos", "fcf"])]),
        "Dividends": ("Cuánto de la utilidad regresa al accionista.", [
            m("Payout ratio", "pct", "Dividends paid ÷ Net income", entre("divPos", "ni"), ["divPos", "ni"])]),
        "Growth": ("Crecimiento de ventas, utilidad, balance y valores por acción.", [
            m("Revenue", "num", "Crecimiento anual y CAGR", cuenta("rev"), ["rev"]),
            m("Net income", "num", "Crecimiento anual y CAGR", cuenta("ni"), ["ni"]),
            m("Equity", "num", "Capital contable", cuenta("eq"), ["eq", "tl"]),
            m("EPS", "ps", "Net income × escala ÷ Shares", cuenta("eps"), ["ni", "shares"]),
            m("FCF per share", "ps", "(CFO + Capex) × escala ÷ Shares", cuenta("fcfps2"), ["cfo", "capex", "shares"])]),
        "FCF & Capex": ("Cuánto del flujo de operación se va a inversión y cuánto queda libre.", [
            m("Capex ÷ CFO", "pct", "Capex ÷ Cash from operations", entre("capexPos", "cfo"), ["capexPos", "cfo"]),
            m("FCF ÷ Revenue", "pct", "Free cash flow ÷ Revenue", entre("fcf", "rev"), ["fcf", "rev"]),
            m("FCF ÷ CFO", "pct", "Free cash flow ÷ CFO", entre("fcf", "cfo"), ["fcf", "cfo"]),
            m("FCF per share", "ps", "Free cash flow × escala ÷ Shares", cuenta("fcfps"), ["fcf", "shares"]),
            m("FCF ÷ Net income", "pct", "Free cash flow ÷ Net income", entre("fcf", "ni"), ["fcf", "ni"])]),
        "Market": ("Precio contra utilidades, flujo, valor en libros y ventas. EV usa el pasivo total: los estados no separan la deuda financiera.", [
            mm("Market cap", "num", "Precio × acciones, en la escala de los estados"),
            mm("P / E", "x", "Market cap ÷ Net income"), mm("P / Sales", "x", "Market cap ÷ Revenue"),
            mm("P / Book", "x", "Market cap ÷ Total equity"), mm("P / FCF", "x", "Market cap ÷ Free cash flow"),
            mm("EV / EBITDA", "x", "(Market cap + Total liabilities − Cash) ÷ (Op. income + D&A)"),
            mm("EV / Sales", "x", "(Market cap + Total liabilities − Cash) ÷ Revenue"),
            mm("Earnings yield", "pct2", "Net income ÷ Market cap"), mm("FCF yield", "pct2", "Free cash flow ÷ Market cap"),
            mm("Dividend yield", "pct2", "Dividends paid ÷ Market cap"), mm("Payout ratio", "pct", "Dividends paid ÷ Net income")]),
        "Efficiency": ("Qué tan bien convierte activos e inventario en ventas y en efectivo.", [
            m("Fixed asset turnover", "x", "Revenue ÷ Avg. fixed assets", entre("rev", "avgFA"), ["rev", "avgFA"]),
            m("Total asset turnover", "x", "Revenue ÷ Avg. total assets", entre("rev", "avgTA"), ["rev", "avgTA"]),
            m("Inventory days", "dias", "Avg. inventory × 365 ÷ COGS",
              (lambda a: 'IFERROR(%s*365/%s,"")' % (d("avgInv", a), d("cogs", a)),
               lambda g: iferror(ar(lambda i_, c_: i_ * 365 / c_, g("avgInv"), g("cogs")), "")), ["avgInv", "cogs"]),
            m("Receivable days", "dias", "Avg. receivables ÷ Revenue × 365",
              (lambda a: 'IFERROR(%s/%s*365,"")' % (d("avgAR", a), d("rev", a)),
               lambda g: iferror(ar(lambda r_, v_: r_ / v_ * 365, g("avgAR"), g("rev")), "")), ["avgAR", "rev"]),
            m("Payable days", "dias", "Avg. payables ÷ COGS × 365",
              (lambda a: 'IFERROR(%s/%s*365,"")' % (d("avgAP", a), d("cogs", a)),
               lambda g: iferror(ar(lambda p_, c_: p_ / c_ * 365, g("avgAP"), g("cogs")), "")), ["avgAP", "cogs"]),
            m("Cash conversion cycle", "dias", "Inv. days + Rec. days − Pay. days",
              (lambda a: 'IFERROR(%s*365/%s+%s/%s*365-%s/%s*365,"")' % (d("avgInv", a), d("cogs", a), d("avgAR", a), d("rev", a), d("avgAP", a), d("cogs", a)),
               lambda g: iferror(ar(lambda i_, c_, r_, v_, p_, c2_: i_ * 365 / c_ + r_ / v_ * 365 - p_ / c2_ * 365,
                                    g("avgInv"), g("cogs"), g("avgAR"), g("rev"), g("avgAP"), g("cogs")), "")), ["avgInv", "avgAR", "avgAP"])]),
        "Debt": ("Cuánta deuda carga y si la operación alcanza para los intereses.", [
            m("Debt to equity", "x", "Total liabilities ÷ Total equity", entre("tl", "eq"), ["tl", "eq"]),
            m("Interest coverage", "x", "Operating income ÷ −Interest expense",
              (lambda a: 'IFERROR(%s/-%s,"")' % (d("opInc", a), d("int", a)),
               lambda g: iferror(ar(lambda o_, i_: o_ / -i_, g("opInc"), g("int")), "")), ["opInc", "int"]),
            m("Non current ratio", "x", "(Total assets − Current assets) ÷ NCL", entre("ncAssets", "ncl"), ["ncAssets", "ncl"])]),
    }
    # --- lo que Market toma del motor de la app: el cierre de cada año fiscal, el tipo de cambio y la base de acciones
    MK, ctxM = _mercado(e, precio)
    con_anios = bool(MK) and len(MK.get("anios") or []) == n
    mk_precio = [(MK["precio"][j] if con_anios else None) for j in range(n)]
    mk_tasa = [(MK["tasa"][j] if con_anios else 1) for j in range(n)] + [MK["tasa"][-1] if MK else 1]
    mk_misma = (MK["moneda"] == MK["monedaEstados"]) if MK else True
    mk_ratio = (ctxM or {}).get("ratio") or 1
    mk_mon = (MK or {}).get("moneda") or mon
    mk_mes = MESES_ES[((MK or {}).get("mes") or 12) - 1]
    sh_ult = L.g(d("shares", ULT))
    # un split posterior al último año fiscal: el precio de hoy se lleva a la base de las acciones reportadas (precio × factor)
    mk_factor = MK["acciones"][-1] / sh_ult if (con_anios and es_num(MK["acciones"][-1]) and es_num(sh_ult) and sh_ult > 0) else 1
    trimestres = sorted([t for t in (e.get("trimestral") or []) if isinstance(t, dict) and t.get("periodo")], key=lambda t: str(t["periodo"]))
    FILA_METRICA = {}
    # Las 9 hojas tienen la misma forma. Columnas: B métrica · C último · D Δ | E aire | F concepto · G… un año cada una y una
    # columna más (el promedio de los años; en Market, «Hoy»). Renglones: 7–21 métricas y gráfica · 23 en adelante lectura y datos.
    for a, cod in AREAS:
        desc, mets = AREA_DEF[a]
        es_m = a == "Market"
        ws = hoja(a, [160, 100, 20, 10, 200] + [PX_ANIO] * (n + 1), "accDeep")
        cabecera(ws, a)
        ult, cX = ws._mw["ult"], 7 + n                      # cX = la columna de más
        colX = COL(cX)
        panel(ws, 4, 2, 5, ult, cod, nota=desc, c_nota=6)
        if es_m:
            aviso = [] if any(es_num(p_) for p_ in mk_precio) else [_bloque(F_TXT, 9, "warn", "   ·   Sin precio histórico guardado: ábrelo en Meisterwerk y vuelve a exportar, o escribe tú los cierres.", False)]
            if MK and not mk_misma and not any(es_num(t_) for t_ in mk_tasa):
                aviso.append(_bloque(F_TXT, 9, "warn", "   ·   Falta el tipo de cambio %s/%s: escríbelo en su fila amarilla." % (MK["moneda"], MK["monedaEstados"]), False))
            poner(ws, 5, 2, CellRichText(_bloque(F_TXT, 9, "mu", "Cada año fiscal usa su cierre de %s (fila amarilla «Precio de cierre», se puede corregir); «Hoy» usa el precio del Dashboard con el último año." % mk_mes, False), *aviso), al=IZQ)
        else:
            poner(ws, 5, 2, "%s%s  ·  años de viejo a nuevo  ·  la última columna es el promedio de los años" % (cifras[0].upper(), cifras[1:]), fnt("mu", 9), al=IZQ)
        L.alto(ws, 6, 6)
        L.alto(ws, A_SEL + 1, 6)
        W = lambda ref, ws=ws: L.g(ref, ws)
        rD = FILA_CAL + [x[0] for x in AREAS].index(a)       # calificación: vive en el Dashboard (una sola fuente)
        # --- arriba: MÉTRICAS (con el selector) y GRÁFICA
        panel(ws, 7, 2, A_SEL, 4, "Métricas", alto_t=ALTO + 2)
        L.encabezados(ws, 8, 2, ["MÉTRICA", "HOY" if es_m else "ÚLTIMO", "Δ"], alto=ALTO)
        ws.cell(row=8, column=4).alignment = CEN
        panel(ws, 7, 6, A_SEL, ult, "Gráfica", "la métrica elegida, año por año", alto_t=ALTO + 2)
        # --- abajo: LECTURA y DATOS (todas las métricas y sus componentes por año)
        rT = A_LEC
        if es_m:
            comps = [("precio", "Precio de cierre · %s" % mk_mon), ("shares", "Shares"), ("ev", "Enterprise value"), ("ebitda", "EBITDA"), ("ni", "Net income"), ("rev", "Revenue"),
                     ("eq", "Total equity"), ("fcf", "Free cash flow"), ("tl", "Total liabilities"), ("cash", "Cash & equivalents"), ("opInc", "Operating income"),
                     ("da", "Depreciation & amortization"), ("divPos", "Dividends paid")]
            if not mk_misma:
                comps.insert(1, ("tasa", "Tipo de cambio (%s por 1 %s)" % (MK["monedaEstados"], MK["moneda"])))
            vistos = [k for k, _ in comps]
        else:
            vistos = []
            for mt in mets:
                for k in mt["filas"]:
                    if k not in vistos:
                        vistos.append(k)
            comps = [(k, NOMBRE_CUENTA.get(k, k)) for k in vistos]
        r_fin = max(rT + 2 + len(mets) + len(vistos), A_VISTA)
        panel(ws, rT, 2, r_fin, 4, "Lectura", alto_t=ALTO + 2)
        panel(ws, rT, 6, r_fin, ult, "Datos", "todas las métricas del área, por año", alto_t=ALTO + 2)
        L.encabezados(ws, rT + 1, 6, ["CONCEPTO"] + anios + ["HOY" if es_m else "PROMEDIO"], alto=ALTO)
        if es_m:
            ws.cell(row=rT + 1, column=cX).value = "Hoy"
            L.vals[(ws.title, "%s%d" % (colX, rT + 1))] = "Hoy"
        filasM = {mt["n"]: rT + 2 + i for i, mt in enumerate(mets)}
        rr = rT + 2 + len(mets)
        poner(ws, rr, 6, "PRECIO Y COMPONENTES" if es_m else "COMPONENTES", ETQ(), al=IZQ)
        RC = {k: rr + 1 + i for i, (k, _) in enumerate(comps)}
        f_m, f_c2 = fnum("ink", 10, True), fnum("ink2")
        for i, mt in enumerate(mets):
            poner(ws, filasM[mt["n"]], 6, mt["n"], fnt("ink", 10, True), "panel2" if i % 2 else "panel", al=IZQ)
            FILA_METRICA[(a, mt["n"])] = (ws.title, filasM[mt["n"]])
        for k, etq in comps:
            poner(ws, RC[k], 6, etq, fnt("ink2", 10), al=IZQ)
        if not es_m:
            for i, mt in enumerate(mets):
                rr_ = filasM[mt["n"]]
                fondo = "panel2" if i % 2 else "panel"
                for j, an in enumerate(anios):
                    F(ws, rr_, 7 + j, "=" + mt["expr"](an), mt["val"](lambda k, an=an: L.g(d(k, an))), f_m, fondo, FMT[mt["fmt"]], DER1)
                rango = "G%d:%s%d" % (rr_, COL(6 + n), rr_)
                nums = [v for v in L.rng(rango, ws) if es_num(v)]
                F(ws, rr_, cX, '=IFERROR(AVERAGE(%s),"")' % rango, sum(nums) / len(nums) if nums else "", fnum("acc", 10, True), fondo, FMT[mt["fmt"]], DER1)
            for k, _ in comps:
                vs = [L.g(d(k, an)) for an in anios]
                fm_c = FMT["ps"] if k in POR_ACCION else FMT["big"] if k == "shares" else fmt_monto(vs)
                for j, an in enumerate(anios):
                    F(ws, RC[k], 7 + j, "=IF(ISNUMBER(%s),%s,\"\")" % (d(k, an), d(k, an)), vs[j] if es_num(vs[j]) else "", f_c2, fmt=fm_c, al=DER1)
        else:
            # Market: cada columna (año y «Hoy») se calcula con sus propios renglones de componentes
            cocF = lambda x_, y_: '=IF(AND(ISNUMBER({a}),ISNUMBER({b})),IF({b}>0,{a}/{b},""),"")'.format(a=x_, b=y_)
            cocV = lambda x_, y_: x_ / y_ if es_num(x_) and es_num(y_) and y_ > 0 else ""
            de_cab = [k for k, _ in comps if k not in ("precio", "tasa", "ev", "ebitda")]
            fm_k = {k: FMT["big"] if k == "shares" else fmt_monto([L.g(d(k, an)) for an in anios]) for k in de_cab}
            for j in range(n + 1):
                an = anios[min(j, n - 1)]
                cj = COL(7 + j)
                Z = lambda k, cj=cj: "%s%d" % (cj, RC[k])
                zv = lambda k, cj=cj: W("%s%d" % (cj, RC[k]))
                MV = lambda nombre_, cj=cj: "%s%d" % (cj, filasM[nombre_])
                mv = lambda nombre_, cj=cj: W("%s%d" % (cj, filasM[nombre_]))
                if j < n:       # el cierre del año: dato editable
                    entrada_ = poner(ws, RC["precio"], 7 + j, mk_precio[j] if es_num(mk_precio[j]) else None, fnum("edit", 10, True), "editBg", FMT["dinero"], DER1)
                    entrada_.border = Border(bottom=lado("editBd"), top=lado("editBd"))
                else:           # «Hoy»: el precio del Dashboard
                    F(ws, RC["precio"], 7 + j, '=IF(AND(ISNUMBER(Precio),Precio>0),Precio%s,"")' % ("" if mk_factor == 1 else "*%r" % mk_factor),
                      precio * mk_factor if es_num(precio) and precio > 0 else "", fnum("acc", 10, True), fmt=FMT["dinero"], al=DER1)
                if not mk_misma:
                    poner(ws, RC["tasa"], 7 + j, mk_tasa[j] if es_num(mk_tasa[j]) else None, fnum("edit", 10, True), "editBg", FMT["tc"], DER1)
                for k in de_cab:
                    ref = d(k, an)
                    v = L.g(ref)
                    F(ws, RC[k], 7 + j, '=IF(ISNUMBER(%s),%s,"")' % (ref, ref), v if es_num(v) else "", f_c2, fmt=fm_k[k], al=DER1)
                p_, s_ = zv("precio"), zv("shares")
                t_ = 1 if mk_misma else zv("tasa")
                if mk_misma:
                    f_cap = '=IF(AND(ISNUMBER({p}),ISNUMBER({s})),IF({s}>0,{p}*{s}/({r!r}*{e}),""),"")'.format(p=Z("precio"), s=Z("shares"), r=mk_ratio, e=ESC)
                else:
                    f_cap = '=IF(AND(ISNUMBER({p}),ISNUMBER({t}),ISNUMBER({s})),IF({s}>0,{p}*{t}*{s}/({r!r}*{e}),""),"")'.format(p=Z("precio"), t=Z("tasa"), s=Z("shares"), r=mk_ratio, e=ESC)
                v_cap = p_ * t_ * s_ / (mk_ratio * L.g(ESC)) if es_num(p_) and es_num(t_) and es_num(s_) and s_ > 0 else ""
                celdas_m = [("Market cap", f_cap, lambda: v_cap)]
                for i, (nombre_, f_, v_) in enumerate(celdas_m):
                    F(ws, filasM[nombre_], 7 + j, f_, v_(), f_m, "panel", fmt_monto([v_cap]), DER1)
                cap, tl_, cash_, op_, da_ = mv("Market cap"), zv("tl"), zv("cash"), zv("opInc"), zv("da")
                F(ws, RC["ev"], 7 + j, '=IF(AND(ISNUMBER({c}),ISNUMBER({t}),ISNUMBER({k})),{c}+{t}-{k},"")'.format(c=MV("Market cap"), t=Z("tl"), k=Z("cash")),
                  cap + tl_ - cash_ if es_num(cap) and es_num(tl_) and es_num(cash_) else "", f_c2, fmt=FMT["num"], al=DER1)
                F(ws, RC["ebitda"], 7 + j, '=IF(AND(ISNUMBER({o}),ISNUMBER({a})),{o}+ABS({a}),"")'.format(o=Z("opInc"), a=Z("da")),
                  op_ + abs(da_) if es_num(op_) and es_num(da_) else "", f_c2, fmt=FMT["num"], al=DER1)
                pares = [("P / E", MV("Market cap"), Z("ni"), cap, zv("ni")), ("P / Sales", MV("Market cap"), Z("rev"), cap, zv("rev")),
                         ("P / Book", MV("Market cap"), Z("eq"), cap, zv("eq")), ("P / FCF", MV("Market cap"), Z("fcf"), cap, zv("fcf")),
                         ("EV / EBITDA", Z("ev"), Z("ebitda"), zv("ev"), zv("ebitda")), ("EV / Sales", Z("ev"), Z("rev"), zv("ev"), zv("rev")),
                         ("Earnings yield", Z("ni"), MV("Market cap"), zv("ni"), cap), ("FCF yield", Z("fcf"), MV("Market cap"), zv("fcf"), cap),
                         ("Dividend yield", Z("divPos"), MV("Market cap"), zv("divPos"), cap), ("Payout ratio", Z("divPos"), Z("ni"), zv("divPos"), zv("ni"))]
                for i, (nombre_, fa, fb, va, vb) in enumerate(pares, start=1):
                    fmt_ = FMT[[mt["fmt"] for mt in mets if mt["n"] == nombre_][0]]
                    F(ws, filasM[nombre_], 7 + j, cocF(fa, fb), cocV(va, vb), fnum("acc" if j == n else "ink", 10, True), "panel2" if i % 2 else "panel", fmt_, DER1)
            # Market cap: un solo formato para todo el renglón (completo si cabe)
            fm_cap = fmt_monto(L.rng("G%d:%s%d" % (filasM["Market cap"], colX, filasM["Market cap"]), ws))
            for j in range(n + 1):
                ws.cell(row=filasM["Market cap"], column=7 + j).number_format = fm_cap
                ws.cell(row=RC["ev"], column=7 + j).number_format = fm_cap
            ws.cell(row=filasM["Market cap"], column=cX).font = fnum("acc", 10, True)
            poner(ws, RC["precio"], 6, None, fnt("edit", 10, True))
        # --- la lista de métricas: su último dato (en Market, «Hoy») y si subió o bajó
        ultC, antC = (colX, COL(6 + n)) if es_m else (COL(6 + n), COL(5 + n))
        for i, mt in enumerate(mets):
            r_ = A_MET + i
            fondo = "panel2" if i % 2 else "panel"
            fm_ = filasM[mt["n"]]
            poner(ws, r_, 2, mt["n"], fnt("ink", 10), fondo, al=IZQ)
            F(ws, r_, 3, "=%s%d" % (ultC, fm_), W("%s%d" % (ultC, fm_)), f_m, fondo, ws["%s%d" % (ultC, fm_)].number_format, DER1)
            if es_m or n >= 2:
                u_, a_ = W("%s%d" % (ultC, fm_)), W("%s%d" % (antC, fm_))
                F(ws, r_, 4, '=IF(AND(ISNUMBER({u}),ISNUMBER({a})),IF({u}>{a},"▲",IF({u}<{a},"▼","=")),"")'.format(u="%s%d" % (ultC, fm_), a="%s%d" % (antC, fm_)),
                  ("▲" if u_ > a_ else "▼" if u_ < a_ else "=") if es_num(u_) and es_num(a_) else "", fnum("ink2"), fondo, al=CEN)
            else:
                poner(ws, r_, 4, None, fnum("ink2"), fondo, al=CEN)
            ws.conditional_formatting.add("D%d" % r_, FormulaRule(formula=['D%d="▲"' % r_], font=Font(color=C["good"])))
            ws.conditional_formatting.add("D%d" % r_, FormulaRule(formula=['D%d="▼"' % r_], font=Font(color=C["bad"])))
        # selector de métrica
        rS = A_SEL
        poner(ws, rS - 1, 2, "VER MÉTRICA  ·  elige de la lista ▾", ETQ(), al=IZQ)
        entrada(ws, rS, 2, mets[0]["n"], al=IZQ, c2=4, size=10)
        L.alto(ws, rS, 22)
        dv = DataValidation(type="list", formula1='"%s"' % ",".join(mt["n"] for mt in mets), allow_blank=False)
        ws.add_data_validation(dv)
        dv.add("B%d" % rS)
        selC = "$B$%d" % rS
        elegida = W(selC)
        nombres_m = [mt["n"] for mt in mets]
        cualM = coincidir(elegida, nombres_m)
        ws.conditional_formatting.add("B%d:D%d" % (A_MET, A_MET - 1 + len(mets)), FormulaRule(formula=['$B%d=%s' % (A_MET, selC)], fill=fill("sel"), font=Font(color=C["selTx"], bold=True)))
        # --- por trimestre (solo Market, si el análisis trae datos trimestrales): precio y utilidad de cada trimestre
        r_q = r_fin
        if es_m and trimestres:
            L.alto(ws, r_fin + 1, 6)
            rq0 = r_fin + 2
            r_q = rq0 + 1 + len(trimestres)
            panel(ws, rq0, 6, r_q, ult, "Por trimestre", "precio y utilidad por acción de cada trimestre (amarillo: se puede corregir)", alto_t=ALTO + 2)
            L.encabezados(ws, rq0 + 1, 6, ["TRIMESTRE", "PRECIO", "EPS", "EPS 12 M", "PER", "FCF/ACC.", "P / FCF", "LIBROS/ACC.", "P / BOOK", "VENTAS/ACC", "P / SALES"], alto=ALTO)
            divF = lambda x_, y_: '=IF(AND(ISNUMBER({a}),ISNUMBER({b})),IF({b}<>0,{a}/{b},""),"")'.format(a=x_, b=y_)
            divV = lambda x_, y_: x_ / y_ if es_num(x_) and es_num(y_) and y_ != 0 else ""
            for i, t in enumerate(trimestres):
                rq = rq0 + 2 + i
                fondo = "panel2" if i % 2 else "panel"
                for c in range(6, 17):
                    ws.cell(row=rq, column=c).fill = fill(fondo)
                poner(ws, rq, 6, _txt(t.get("periodo")), fnt("ink2", 10), fondo, al=IZQ)
                poner(ws, rq, 7, numero(t.get("precio")), fnum("edit"), fondo, FMT["dinero"], DER1)
                poner(ws, rq, 8, numero(t.get("eps")), fnum("edit"), fondo, FMT["dinero"], DER1)
                if i >= 3:      # utilidad de los últimos 4 trimestres, si están los 4
                    rango = "H%d:H%d" % (rq - 3, rq)
                    cuatro = L.rng(rango, ws)
                    F(ws, rq, 9, '=IF(COUNT(%s)=4,SUM(%s),"")' % (rango, rango), sum(cuatro) if all(es_num(x_) for x_ in cuatro) else "", f_c2, fondo, FMT["dinero"], DER1)
                else:
                    poner(ws, rq, 9, None, f_c2, fondo, FMT["dinero"], DER1)
                F(ws, rq, 10, divF("G%d" % rq, "I%d" % rq), divV(W("G%d" % rq), W("I%d" % rq)), f_m, fondo, FMT["x"], DER1)
                anio_t = str(t.get("periodo"))[:4]
                for c0, k in ((11, "fcfps"), (13, "bvps"), (15, "rps")):     # valores por acción del año del trimestre
                    if anio_t in YC:
                        v = L.g(d(k, anio_t))
                        F(ws, rq, c0, '=IF(ISNUMBER(%s),%s,"")' % (d(k, anio_t), d(k, anio_t)), v if es_num(v) else "", f_c2, fondo, FMT["ps"], DER1)
                    else:
                        poner(ws, rq, c0, None, f_c2, fondo, FMT["ps"], DER1)
                    F(ws, rq, c0 + 1, divF("G%d" % rq, "%s%d" % (COL(c0), rq)), divV(W("G%d" % rq), W("%s%d" % (COL(c0), rq))), f_m, fondo, FMT["x"], DER1)
        # fila oculta con la métrica elegida (para la gráfica y la lectura)
        rH = r_q + 2
        F(ws, rH, 6, "=%s" % selC, elegida, fnt("mu", 8))
        rango_m = "$F$%d:$F$%d" % (rT + 2, rT + 1 + len(mets))
        n_ser = n + 1 if es_m else n
        for j in range(n_ser):
            colj = COL(7 + j)
            columna = L.rng("%s%d:%s%d" % (colj, rT + 2, colj, rT + 1 + len(mets)), ws)
            F(ws, rH, 7 + j, '=IFERROR(1*INDEX(%s$%d:%s$%d,MATCH(%s,%s,0)),NA())' % (colj, rT + 2, colj, rT + 1 + len(mets), selC, rango_m),
              iferror(ar(lambda v_: 1 * v_, indice(columna, coincidir(elegida, L.rng(rango_m, ws)))), NA), fnum("bg", 8))
        ws.row_dimensions[rH].hidden = True
        # y otra, con los años sin dato en blanco (no #N/D): de aquí leen el máximo, el mínimo y los CAGR
        for j in range(n):
            colj = COL(7 + j)
            F(ws, rH + 1, 7 + j, '=IFERROR(1*%s%d,"")' % (colj, rH), iferror(ar(lambda v_: 1 * v_, W("%s%d" % (colj, rH))), ""), fnum("bg", 8))
        ws.row_dimensions[rH + 1].hidden = True
        fmt_sel = 'INDEX({%s},MATCH(%s,{%s},0))' % (",".join('"%s"' % FMT[mt["fmt"]].replace('"', '""') for mt in mets), selC, ",".join('"%s"' % mt["n"] for mt in mets))
        fmt_selV = indice([FMT[mt["fmt"]] for mt in mets], cualM)
        Hr = "$G$%d:$%s$%d" % (rH + 1, COL(6 + n), rH + 1)
        Hv = L.rng(Hr, ws)
        hay = any(es_num(v_) for v_ in Hv)
        en = lambda i_: ("(1*INDEX(%s,%d))" % (Hr, i_), ar(lambda v_: 1 * v_, indice(Hv, i_))) if i_ >= 1 else ("NA()", NA)   # sin ese año: no hay dato
        cagr = lambda atras: ("(%s/%s)^(1/%d)-1" % (en(n)[0], en(n - atras)[0], atras), ar(lambda a_, b_: pot(a_ / b_, 1 / atras) - 1, en(n)[1], en(n - atras)[1]))
        rL = A_LEC
        primero = ("Hoy", ("$%s$%d" % (colX, rH), W("%s%d" % (colX, rH)))) if es_m else ("Último (%s)" % ULT, en(n))
        segundo = ("Último año (%s)" % ULT, en(n)) if es_m else ("Anterior", en(n - 1))
        lect = [primero, segundo, ("Máximo", ("IF(COUNT(%s)=0,NA(),MAX(%s))" % (Hr, Hr), _extremo(max, Hv) if hay else NA)),
                ("Mínimo", ("IF(COUNT(%s)=0,NA(),MIN(%s))" % (Hr, Hr), _extremo(min, Hv) if hay else NA)),
                ("CAGR 3 años", cagr(3)), ("CAGR 5 años", cagr(5))]
        anios_rng = "$G$%d:$%s$%d" % (rT + 1, COL(6 + n), rT + 1)
        for i, (lab, (f, v)) in enumerate(lect):
            r_ = rL + 1 + i
            es_cagr = lab.startswith("CAGR")
            if lab in ("Máximo", "Mínimo"):
                fn = "MAX" if lab == "Máximo" else "MIN"
                F(ws, r_, 2, '=IFERROR("%s ("&INDEX(%s,MATCH(%s(%s),%s,0))&")","%s")' % (lab, anios_rng, fn, Hr, Hr, lab),
                  iferror(cat(lab + " (", indice(L.rng(anios_rng, ws), coincidir(v, Hv)), ")"), lab), fnt("ink2", 10), al=IZQ)
            else:
                poner(ws, r_, 2, lab, fnt("ink2", 10), al=IZQ)
            if es_cagr:
                F(ws, r_, 3, '=IFERROR(%s,"—")' % f, iferror(v, "—"), f_m, fmt=FMT["pct"], al=DER1)
                _rojo_verde(ws, "C%d" % r_)
            else:
                F(ws, r_, 3, '=IFERROR(TEXT(%s,%s),"—")' % (f, fmt_sel), iferror(texto(v, fmt_selV), "—"), f_m, al=DER1)
            ws.merge_cells(start_row=r_, start_column=3, end_row=r_, end_column=4)
        poner(ws, rL + 7, 2, "SE CALCULA", ETQ(), al=IZQ)
        F(ws, rL + 8, 2, '=INDEX({%s},MATCH(%s,{%s},0))' % (",".join('"%s"' % mt["f"].replace('"', "'") for mt in mets), selC, ",".join('"%s"' % mt["n"] for mt in mets)),
          indice([mt["f"].replace('"', "'") for mt in mets], cualM), fnt("ink", 9), al=AJU_A)
        L.unir(ws, rL + 8, 2, 4, rL + 9)
        # calificación: se ve aquí, se cambia en el Dashboard
        lk = poner(ws, rL + 10, 2, "CALIFICACIÓN  ·  cámbiala en el Dashboard  ›", ETQ("acc"), al=IZQ)
        L.enlace(lk, "Dashboard", "%s%d" % (cHIS, rD))
        for i, (lab, col_) in enumerate((("Histórica", cHIS), ("Industria", cIND), ("Resultado", cRES))):
            poner(ws, rL + 11 + i, 2, lab, fnt("ink2", 10), al=IZQ)
            ref_c = "Dashboard!%s%d" % (col_, rD)
            F(ws, rL + 11 + i, 3, '=IF(ISNUMBER(%s),%s,"–")' % (ref_c, ref_c), L.g(ref_c) if es_num(L.g(ref_c)) else "–", f_m, fmt='0.0', al=DER1)
            ws.merge_cells(start_row=rL + 11 + i, start_column=3, end_row=rL + 11 + i, end_column=4)
        # gráfica: llena su panel
        F(ws, 7, 7, '=UPPER(%s)' % selC, str(elegida).upper(), Font(name=F_TIT, size=11, bold=True, color=C["ink"]), "head", al=IZQ0)
        ch = LineChart()
        ch.add_data(Reference(ws, min_col=7, max_col=6 + n_ser, min_row=rH), from_rows=True, titles_from_data=False)
        ch.set_categories(Reference(ws, min_col=7, max_col=6 + n_ser, min_row=rT + 1))
        linea(ch.series[0], "acc", 22000)
        ch.series[0].marker.symbol = "circle"
        ch.series[0].marker.size = 5
        ch.series[0].marker.graphicalProperties = GraphicalProperties(solidFill=C["acc"])
        ch.series[0].marker.graphicalProperties.line.solidFill = C["acc"]
        ch.legend = None
        estilo_chart(ch)
        ch.y_axis.number_format = {"pct": "0%", "x": '0.0"x"', "dias": "0", "num": '[>=1E3]#,##0;0', "ps": "0.00"}[mets[0]["fmt"]] if len({mt["fmt"] for mt in mets}) == 1 else "General"
        L.grafica(ws, ch, 8, 6, A_SEL, ult)
        L.cerrar(ws, r_q, "A4", "B%d" % rS, vista=A_VISTA)
        L.donde[a] = {"metricas": filasM, "componentes": RC, "col_extra": colX, "trimestres": (r_fin + 4) if (es_m and trimestres) else None}

    # RATIOS del Dashboard (ahora que existen las hojas de análisis)
    for i, (lab, area, idx) in enumerate(ratios_d):
        rr = rFi + i
        fondo = "panel2" if i % 2 else "panel"
        hoja_, fila_ = FILA_METRICA[(area, AREA_DEF[area][1][idx]["n"])]
        rng_ = "'%s'!$G$%d:$%s$%d" % (hoja_, fila_, COL(6 + n), fila_)
        fm = FMT[AREA_DEF[area][1][idx]["fmt"]]
        caja(rr, U_RAT[0][0], U_RAT[0][1], lab, fnt("ink2", 10), fondo, al=IZQ)
        cajaF(rr, U_RAT[1][0], U_RAT[1][1], '=IFERROR((INDEX(%s,%d)/%s)^(1/PerFin)-1,"")' % (rng_, n, pasado(rng_)), cagrV(indice(L.rng(rng_), n), pasadoV(rng_)), fnum("ink"), fondo, '0%', DER1)
        cajaF(rr, U_RAT[2][0], U_RAT[2][1], '=IFERROR(INDEX(%s,%d),"")' % (rng_, n), iferror(indice(L.rng(rng_), n), ""), fnum("ink", 10, True), fondo, fm, DER1)
        cajaF(rr, U_RAT[3][0], U_RAT[3][1], '=IFERROR(%s,"")' % pasado(rng_), iferror(pasadoV(rng_), ""), fnum("ink2"), fondo, fm, DER1)
        _rojo_verde(wsH, "%s%d" % (K(U_RAT[1][0]), rr))
    L.cerrar(wsH, FILA_ULT, "A4", "%s6" % K(0), vista=FILA_ULT)
    L.donde["Dashboard"] = {"precio": "%s6" % K(0), "iv": "%s6" % cIV, "sm": "%s6" % cSM, "veredicto": cVer, "ticker": "%s6" % K(20), "iv_vs": "%s7" % cIV, "sm_vs": "%s7" % cSM,
                            "esc_fila": rE, "esc_nombre": cE, "esc_5": c5, "esc_10": c10, "esc_compra": cCO, "cre_fila": rFi, "cre_cagr": cCA,
                            "cal_fila": rA, "cal_res": cRES, "cal_hist": cHIS, "cal_ind": cIND}

    # ============================================================ Guía (qué es el libro, cómo usarlo y el mapa de hojas)
    wsG = hoja("Guía", [U] * PAG, "ink2")
    cabecera(wsG, "Guía")
    G = lambda r, u0, u1, v=None, font=None, bg=None, al=None, r2=None: (poner(wsG, r, 2 + u0, v, font, bg, None, al), L.unir(wsG, r, 2 + u0, 2 + u1, r2))[0]
    panel(wsG, 4, 2, 31, 27, "Guía", nota="Qué es este libro y cómo usarlo", c_nota=6)
    G(5, 0, 25, "QUÉ ES", ETQ("acc"), al=IZQ)
    G(6, 0, 25, "El análisis cuantitativo de %s%s, hecho en Meisterwerk: sus estados financieros de %s a %s, las razones financieras de 9 áreas y una "
                "valuación por flujos descontados (DCF). Funciona solo, sin el programa: todo son fórmulas de Excel. Si cambias un dato o un supuesto, el libro entero se recalcula."
      % (nom or "esta empresa", " (%s)" % tic if tic and tic != nom else "", anios[0], anios[-1]), fnt("ink2", 10), al=AJU_A, r2=8)
    G(9, 0, 25, "CÓMO USARLO EN 5 PASOS", ETQ("acc"), al=IZQ)
    pasos_g = [("Habilita la edición.", "Si Excel abre el libro en «Vista protegida», pulsa «Habilitar edición»: así recalcula y funcionan las listas."),
               ("Pon el precio y elige el escenario.", "En el Dashboard: escribe el precio de hoy y elige Optimista, Normal o Pesimista en «Expectativas»."),
               ("Ajusta los supuestos.", "Las celdas amarillas: crecimiento, tasa de descuento, múltiplo terminal, margen de seguridad… y el método."),
               ("Lee el resultado.", "Valor intrínseco, precio de compra y veredicto, arriba a la izquierda. El detalle está en «Ver cálculo»."),
               ("Revisa las 9 áreas y califícalas.", "Cada área tiene su hoja con gráfica. Califícalas del 1 al 10 en el Dashboard. ¿Un dato mal? Corrígelo en su estado."[:0] + "Cada área tiene su hoja con gráfica. Califícalas del 1 al 10 en el Dashboard.")]
    for i, (t1, t2) in enumerate(pasos_g):
        r = 10 + 2 * i
        G(r, 0, 1, i + 1, Font(name=F_NUM, size=14, bold=True, color=C["bg"]), "acc", CEN, r2=r + 1)
        G(r, 2, 25, t1, fnt("ink", 10, True), "panel2" if i % 2 else "panel", IZQ)
        G(r + 1, 2, 25, t2, fnt("ink2", 10), "panel2" if i % 2 else "panel", IZQ)
    G(20, 0, 25, "QUÉ SIGNIFICAN LOS COLORES", ETQ("acc"), al=IZQ)
    entrada(wsG, 21, 2, "12.5", al=CEN, c2=4, size=10)
    G(21, 3, 25, "Amarillo: lo puedes cambiar. En caja negra es un control (escribe o elige); en los estados, tus datos.", fnt("ink2", 10), al=IZQ)
    G(22, 0, 2, "12.5", fnum("ink", 10, True), al=CEN)
    G(22, 3, 25, "Blanco: se calcula solo con fórmulas. No escribas encima.", fnt("ink2", 10), al=IZQ)
    G(23, 0, 2, "elegido", Font(name=F_TIT, size=10, bold=True, color=C["bg"]), "acc", CEN)
    G(23, 3, 25, "Dorado: lo que está elegido (escenario, método, métrica) o resulta de tu elección.", fnt("ink2", 10), al=IZQ)
    G(24, 0, 2, CellRichText(_bloque(F_NUM, 10, "good", "+8% "), _bloque(F_NUM, 10, "bad", "-3%")), al=CEN)
    G(24, 3, 25, "Verde y rojo: a favor o en contra (contra el precio, o contra el año anterior).", fnt("ink2", 10), al=IZQ)
    G(26, 0, 25, "SI NO CABE EN TU PANTALLA  ·  IMPRIMIR", ETQ("acc"), al=IZQ)
    G(27, 0, 25, "Cada hoja abre al 90 % para caber completa en una portátil. ¿No cabe o se ve chico en tu pantalla? Ctrl + rueda del ratón", fnt("ink2", 10), al=IZQ)
    G(28, 0, 25, "(o el zoom, abajo a la derecha de Excel) hasta que quepa a lo ancho. Ocultar la cinta (Ctrl + F1) da más alto.", fnt("ink2", 10), al=IZQ)
    G(29, 0, 25, "Para imprimir o guardar como PDF: cada hoja ya va horizontal y ajustada a una página de ancho.", fnt("ink2", 10), al=IZQ)
    G(30, 0, 25, recortar("Fuente de los datos: %s" % (fuente or "capturados o importados en Meisterwerk"), 26 * U - 30, 9), fnt("mu", 9), al=IZQ)
    # mapa de hojas
    panel(wsG, 4, 29, 31, 54, "Mapa de hojas", "clic en el nombre para ir")
    for u0, u1, t in ((27, 30, "HOJA"), (31, 46, "QUÉ TIENE"), (47, 52, "QUÉ PUEDES CAMBIAR")):
        G(5, u0, u1, t, ETQ(), "panel2", IZQ)
    mapa = [("Dashboard", "Precio contra valor, supuestos, financials y calificaciones", "Todo lo amarillo"),
            ("Ver cálculo", "El DCF año por año de los tres escenarios", "Nada: se calcula solo"),
            ("Resultados", "Estado de resultados (Income Statement), por año", "Cualquier número amarillo"),
            ("Balance", "Balance general (Balance Sheet), por año", "Cualquier número amarillo"),
            ("Flujo", "Flujo de efectivo (Cash Flow), por año", "Cualquier número amarillo")]
    for a, _ in AREAS:
        mapa.append((a, "P/E, P/S, P/B, EV/EBITDA y rendimientos, por año fiscal y hoy" if a == "Market" else AREA_DEF[a][0],
                     "Métrica y cierres por año" if a == "Market" else "La métrica que se grafica"))
    mapa.append(("Cableado", "Qué línea de los estados alimenta cada cuenta del modelo", "Nada: es de consulta"))
    for i, (h_, que, cambia) in enumerate(mapa):
        r = 6 + i
        fondo = "panel2" if i % 2 else "panel"
        L.enlace(G(r, 27, 30, h_ + "  ›", fnt("acc", 10, True), fondo, IZQ), h_)
        G(r, 31, 46, que, fnt("ink2", 10), fondo, IZQ)
        G(r, 47, 52, cambia, fnt("edit" if "amarillo" in cambia or "cierres" in cambia else "mu", 10), fondo, IZQ)
    G(22, 27, 52, "CÓMO LEER EL DASHBOARD", ETQ("acc"), al=IZQ)
    for i, t in enumerate(["● COMPRA: el precio ya está en o bajo tu precio de compra = valor intrínseco × (1 − margen de seguridad).",
                           "SUBVALUADA · PRECIO JUSTO · SOBREVALUADA: el precio contra el valor intrínseco, con ±10 % de tolerancia.",
                           "Cada escenario tiene sus propios supuestos; el elegido se pinta de dorado. «no aplica» = no entra con lo elegido.",
                           "Calificación de un área = %.0f %% histórico (contra su propia historia) + %.0f %% industria (contra sus competidores)." % (pH * 100, pI * 100)]):
        G(23 + i, 27, 52, t, fnt("ink2", 10), al=IZQ)
    boton = G(28, 27, 35, "ABRIR EL DASHBOARD  ›", Font(name=F_TIT, size=11, bold=True, color=C["bg"]), "acc", CEN, r2=29)
    L.enlace(boton, "Dashboard")
    G(28, 37, 52, "Meisterwerk · tus análisis, en tu computadora.", fnt("mu", 10), al=IZQ)
    G(29, 37, 52, "Exportado el %s. Este libro funciona sin el programa." % hoy, fnt("mu", 10), al=IZQ)
    L.cerrar(wsG, 31, "A4", "B5", vista=31)

    # orden de hojas: Guía, Dashboard, Ver cálculo, estados, áreas, Cableado, _precios
    orden = ["Guía", "Dashboard", "Ver cálculo", "Resultados", "Balance", "Flujo"] + [a for a, _ in AREAS] + ["Cableado", "_precios"]
    wb._sheets = [wb[s] for s in orden]
    L.activa_al_abrir = 1       # abre en el Dashboard; la Guía queda a un clic, a su izquierda
    return L


def exportar_analisis(e):
    """Los bytes del .xlsx de un análisis (no escribe nada en disco)."""
    return _libro_analisis(e).bytes()


# ================================================================ el libro de la cartera
def _moneda_local(cartera):
    """La moneda local según la residencia del perfil, como la decide cartera.py (si está y se puede preguntar)."""
    try:
        import cartera as _cartera
        return str(_cartera.moneda_local(cartera) or "")
    except Exception:
        return ""


def _libro_cartera(cartera, posiciones, impuestos, anio):
    cartera = cartera if isinstance(cartera, dict) else {}
    dic = lambda x: x if isinstance(x, dict) else {}
    filas_de = lambda x: [f for f in (x or []) if isinstance(f, dict)] if isinstance(x, (list, tuple)) else []
    perfil = dic(cartera.get("perfil"))
    cuentas = {c.get("id"): c for c in filas_de(cartera.get("cuentas"))}
    ops = sorted(filas_de(cartera.get("operaciones")), key=lambda o: str(o.get("fecha") or ""), reverse=True)   # lo más nuevo primero
    posiciones = filas_de(posiciones)
    imp = dic(impuestos)
    local = _txt(imp.get("moneda") or perfil.get("moneda") or perfil.get("moneda_local") or _moneda_local(cartera) or "").upper()
    quien = _txt(perfil.get("nombre") or "")
    L = _Libro()
    poner, F, panel, hoja = L.poner, L.f, L.panel, L.hoja
    f_num = fnum("ink")
    f_tot = fnum("ink", 10, True)
    HOJAS = ["Operaciones", "Posiciones", "Ganancias", "Dividendos", "Impuestos"]
    hoy = datetime.date.today().strftime("%d-%m-%Y")
    R0 = 6      # primer renglón de datos de toda tabla (4 = título de la hoja, 5 = encabezados)

    def nueva(nombre, anchos, titulo, nota, tab="edit"):
        ws = hoja(nombre, anchos, tab, ALTO_T)
        L.banda(ws, "CARTERA  /  " + nombre.upper(),
                [_bloque(F_NUM, 11, "acc", "CARTERA   "), _bloque(F_TXT, 11, "ink", (quien + "     ") if quien else ""),
                 _bloque(F_TXT, 10, "mu", "Ejercicio %s%s" % (anio, "  ·  cifras en " + local if local else ""), False)],
                (), "Exportado de Meisterwerk · %s" % hoy)
        ws._mw["titulo"], ws._mw["nota"] = titulo, nota
        return ws

    def cuenta_de(o):
        c = cuentas.get(o.get("cuenta"))
        return _txt((c or {}).get("nombre") or o.get("cuenta") or "")

    def cambio(o):
        """Unidades de moneda local por 1 de la moneda de la operación; sin dato y en la misma moneda (o sin saberla) = 1."""
        tc = numero(o.get("tc"))
        if tc is not None:
            return tc
        mon = str(o.get("moneda") or "").upper()
        return 1 if (not local or not mon or mon == local) else None

    def bruto(o):
        """Importe de la operación antes de comisión: cantidad × precio (un dividendo sin cantidad = su importe)."""
        cant, pre = numero(o.get("cantidad")), numero(o.get("precio"))
        if pre is None:
            return None
        return pre if cant is None else cant * pre

    def total(o):
        """Lo que salió o entró: compra = importe + comisión; venta y dividendo = importe − comisión (y − retenciones)."""
        b = bruto(o)
        if b is None:
            return None
        com = numero(o.get("comision")) or 0
        if o.get("tipo") == "compra":
            return b + com
        if o.get("tipo") == "dividendo":
            return b - com - (numero(o.get("retencion_ext")) or 0) - (numero(o.get("retencion_local")) or 0)
        return b - com

    por = lambda v, tc: None if v is None or tc is None else v * tc

    def tabla(ws, titulos, filas, formatos, sub="", izquierda=1, sumar=(), filtro=False, vacio="Sin registros.", centradas=(), largas=()):
        """La tabla de la hoja: barra de título (renglón 4), encabezados (5) y un renglón por registro desde el 6.
        `sumar` = columnas (índice) con total =SUM(...) al final; `centradas` y `largas` = columnas de texto centrado o
        que se ajusta en varias líneas. Devuelve el renglón siguiente al último usado."""
        nf = max(len(filas), 1)
        c0, c1 = 2, 2 + len(titulos) - 1
        panel(ws, 4, c0, R0 - 1 + nf + (1 if sumar else 0), c1, ws._mw["titulo"], sub, nota=ws._mw["nota"], c_nota=c0 + 2)
        for c in range(c1 + 1, ws._mw["ult"] + 1):
            ws.cell(row=4, column=c).fill = fill("head")
        L.encabezados(ws, R0 - 1, c0, titulos, izquierda)
        for j in range(len(titulos)):
            if j in centradas or j in largas:
                ws.cell(row=R0 - 1, column=c0 + j).alignment = CEN if j in centradas else IZQ
        for i, fila in enumerate(filas):
            fondo = "panel2" if i % 2 else "panel"
            lineas = 1
            for j, v in enumerate(fila):
                es_txt = j < izquierda or isinstance(v, str)
                al = (CEN if j in centradas else IZQ) if es_txt else DER1
                tam = 10
                if j in largas and isinstance(v, str):
                    nl = lineas_txt(v, L.px(ws, c0 + j) - 22, tam)
                    lineas, al = max(lineas, nl), (AJU if nl > 1 else IZQ)
                poner(ws, R0 + i, c0 + j, v, fnt("ink" if j == 0 else "ink2", tam) if es_txt else f_num, fondo, None if es_txt else formatos[j], al)
            if lineas > 1:
                L.alto(ws, R0 + i, 16 * lineas + 6)
        if not filas:
            poner(ws, R0, c0, vacio, fnt("mu", 10), al=IZQ)
        r_ult = R0 - 1 + nf
        if filtro:
            ws.auto_filter.ref = "%s%d:%s%d" % (COL(c0), R0 - 1, COL(c1), r_ult)
        if sumar:
            rt = r_ult + 1
            for c in range(c0, c1 + 1):
                ws.cell(row=rt, column=c).fill = fill("head")
            poner(ws, rt, c0, "TOTAL", Font(name=F_TIT, size=10, bold=True, color=C["ink"]), "head", al=IZQ, borde=Border(left=lado("acc", "thick")))
            for j in sumar:
                rango = "%s%d:%s%d" % (COL(c0 + j), R0, COL(c0 + j), r_ult)
                F(ws, rt, c0 + j, "=SUM(%s)" % rango, suma(L.rng(rango, ws)), f_tot, "head", formatos[j], DER1)
            return rt + 2
        return r_ult + 2

    # ---- Operaciones
    filas = [[_txt(o.get("fecha") or ""), _txt(o.get("tipo") or ""), cuenta_de(o), _txt(o.get("ticker") or ""), numero(o.get("cantidad")), numero(o.get("precio")),
              numero(o.get("comision")), _txt(o.get("moneda") or ""), numero(o.get("tc")), total(o), por(total(o), cambio(o)), _txt(o.get("nota") or "")] for o in ops]
    ws = nueva("Operaciones", [100, 80, 160, 110, 110, 110, 110, 80, 120, 130, 130, 350], "Operaciones",
               "Una fila por operación, la más nueva primero. Total = cantidad × precio, más comisión en compras y menos comisión (y retenciones) en ventas y dividendos.", "acc")
    r = tabla(ws, ["FECHA", "TIPO", "CUENTA", "TICKER", "CANTIDAD", "PRECIO", "COMISIÓN", "MONEDA", "TIPO DE CAMBIO", "TOTAL", "TOTAL %s" % (local or "LOCAL"), "NOTA"],
              filas, [None, None, None, None, FMT["cant"], FMT["precio"], FMT["dinero"], None, FMT["tc"], FMT["dinero"], FMT["dinero"], None],
              "%d operaciones" % len(filas), izquierda=4, filtro=True, vacio="Todavía no hay operaciones.", centradas=(7,), largas=(11,))
    for i, o in enumerate(ops):     # el tipo, con el color de la app
        ws.cell(row=R0 + i, column=3).font = fnt({"compra": "good", "venta": "bad", "dividendo": "acc"}.get(o.get("tipo"), "ink2"), 10, True)
    L.cerrar(ws, r - 2, "C%d" % R0, "C%d" % R0, "1:5", vista=L.cabe_hasta(ws, r - 2))

    # ---- Posiciones
    filas = [[cuenta_de(p), _txt(p.get("ticker") or ""), numero(p.get("acciones")), numero(p.get("costo_promedio")), _txt(p.get("moneda") or ""),
              numero(p.get("costo_local"))] for p in posiciones]
    ws = nueva("Posiciones", [370, 210, 210, 270, 210, 320], "Posiciones", "Lo que tienes hoy en cada cuenta, a costo promedio.")
    r = tabla(ws, ["CUENTA", "TICKER", "ACCIONES", "COSTO PROMEDIO", "MONEDA", "COSTO %s" % (local or "LOCAL")], filas,
              [None, None, FMT["cant"], FMT["precio"], None, FMT["dinero"]], "%d posiciones" % len(filas), izquierda=2, sumar=(5,), vacio="Sin posiciones abiertas.", centradas=(4,))
    L.cerrar(ws, r - 2, "C%d" % R0, "C%d" % R0, "1:5", vista=L.cabe_hasta(ws, r - 2))

    # ---- Ganancias (una fila por venta, del cálculo de impuestos)
    def dato(fila, *claves):
        for k in claves:
            if numero(fila.get(k)) is not None:
                return fila[k]
        return None

    regimenes = filas_de(imp.get("regimenes"))
    filas = []
    for reg in regimenes:
        for x in filas_de(reg.get("detalle")):
            costo, venta, gan = dato(x, "costo", "costo_local", "costo_total"), dato(x, "producto", "venta", "venta_local", "ingreso", "importe"), dato(x, "ganancia", "utilidad", "resultado")
            if x.get("tipo") not in (None, "venta") or (gan is None and (costo is None or venta is None)):
                continue    # no es una venta (p. ej. el detalle de un dividendo)
            filas.append([_txt(x.get("fecha") or ""), _txt(x.get("ticker") or ""), dato(x, "cantidad", "acciones"), costo, venta,
                          venta - costo if gan is None else gan, _txt(reg.get("titulo") or reg.get("clave") or "")])
    filas.sort(key=lambda f: f[0])
    ws = nueva("Ganancias", [130, 160, 160, 210, 210, 210, 510], "Ganancias %s" % anio, "Una fila por venta, como la tomó el cálculo de impuestos%s." % (" (en %s)" % local if local else ""))
    r = tabla(ws, ["FECHA", "TICKER", "CANTIDAD", "COSTO", "VENTA", "GANANCIA", "RÉGIMEN"], filas,
              [None, None, FMT["cant"], FMT["dinero"], FMT["dinero"], FMT["dinero"], None], "%d ventas" % len(filas), izquierda=2, sumar=(3, 4, 5), largas=(6,),
              vacio="Sin ventas en el cálculo de impuestos de %s." % anio if impuestos is not None else "Sin cálculo de impuestos para %s." % anio)
    for i in range(max(len(filas), 1) + 1):
        _rojo_verde(ws, "G%d" % (R0 + i))
    L.cerrar(ws, r - 2, "C%d" % R0, "C%d" % R0, "1:5", vista=L.cabe_hasta(ws, r - 2))

    # ---- Dividendos
    filas = []
    for o in ops:
        if o.get("tipo") != "dividendo":
            continue
        b, tc = bruto(o), cambio(o)
        filas.append([_txt(o.get("fecha") or ""), cuenta_de(o), _txt(o.get("ticker") or ""), _txt(o.get("moneda") or ""), b, numero(o.get("retencion_ext")) or 0,
                      numero(o.get("retencion_local")) or 0, total(o), numero(o.get("tc")), por(b, tc), por(total(o), tc)])
    ws = nueva("Dividendos", [110, 210, 130, 100, 130, 190, 160, 130, 130, 140, 160], "Dividendos", "Bruto, lo que te retuvieron (fuera y en tu país) y lo que llegó. Neto = bruto − retenciones − comisión.")
    r = tabla(ws, ["FECHA", "CUENTA", "TICKER", "MONEDA", "BRUTO", "RETENCIÓN EXTRANJERA", "RETENCIÓN LOCAL", "NETO", "TIPO DE CAMBIO",
                   "BRUTO %s" % (local or "LOCAL"), "NETO %s" % (local or "LOCAL")], filas,
              [None, None, None, None, FMT["dinero"], FMT["dinero"], FMT["dinero"], FMT["dinero"], FMT["tc"], FMT["dinero"], FMT["dinero"]],
              "%d pagos" % len(filas), izquierda=3, sumar=(9, 10), vacio="Sin dividendos registrados.", centradas=(3,))
    L.cerrar(ws, r - 2, "C%d" % R0, "C%d" % R0, "1:5", vista=L.cabe_hasta(ws, r - 2))

    # ---- Impuestos
    filas = [[_txt(reg.get("titulo") or reg.get("clave") or ""), numero(reg.get("base")), numero(reg.get("impuesto")), numero(reg.get("retenido")),
              numero(reg.get("por_pagar")), _txt(reg.get("explicacion") or "")] for reg in regimenes]
    resid = _txt(imp.get("residencia") or "")
    ws = nueva("Impuestos", [320, 160, 160, 160, 160, 630], "Impuestos %s" % anio,
               "  ·  ".join(x for x in ("Residencia fiscal: %s" % resid if resid else "", "Cifras en %s" % local if local else "") if x))
    r = tabla(ws, ["RÉGIMEN", "BASE", "IMPUESTO", "RETENIDO", "POR PAGAR", "CÓMO SE CALCULA"], filas,
              [None, FMT["dinero"], FMT["dinero"], FMT["dinero"], FMT["dinero"], None], "%d regímenes" % len(filas), sumar=(1, 2, 3, 4), largas=(0, 5),
              vacio="Sin cálculo de impuestos para %s." % anio)
    avisos = [_txt(a) for a in (imp.get("avisos") or []) if isinstance(a, str)]
    for reg in regimenes:
        avisos += ["%s: %s" % (_txt(reg.get("titulo") or reg.get("clave") or ""), _txt(a)) for a in (reg.get("avisos") or []) if isinstance(a, str)]
    ancho_p = L.px(ws, 2, 7)
    if avisos:
        L.alto(ws, r - 1, 6)
        panel(ws, r, 2, r + len(avisos), 7, "Avisos", "", alto_t=ALTO_T)
        for i, a in enumerate(avisos):
            nl = lineas_txt("•  " + a, ancho_p - 26, 10)
            poner(ws, r + 1 + i, 2, "•  " + a, fnt("warn", 10), al=AJU if nl > 1 else IZQ)
            L.unir(ws, r + 1 + i, 2, 7)
            if nl > 1:
                L.alto(ws, r + 1 + i, 16 * nl + 6)
        r += len(avisos) + 2
    nota_f = _txt(imp.get("nota") or "Estimado con las operaciones registradas; no es asesoría fiscal.")
    nl = lineas_txt(nota_f, ancho_p - 26, 10)
    poner(ws, r, 2, nota_f, fnt("mu", 10, italic=True), al=AJU if nl > 1 else IZQ)
    L.unir(ws, r, 2, 7)
    if nl > 1:
        L.alto(ws, r, 17 * nl + 6)
    L.cerrar(ws, r, "A%d" % R0, "B%d" % R0, "1:5", vista=L.cabe_hasta(ws, r))       # aquí solo se inmovilizan los renglones: los avisos van a lo ancho
    return L


def exportar_cartera(cartera, posiciones, impuestos, anio):
    """Los bytes del .xlsx de la cartera: Operaciones, Posiciones, Ganancias, Dividendos e Impuestos."""
    return _libro_cartera(cartera, posiciones, impuestos, anio).bytes()


# ================================================================ varios análisis en un .zip
def exportar_varios(analisis):
    """Un .zip con un libro por análisis: «Meisterwerk_<TICKER>.xlsx» (si se repite el ticker: _2, _3…)."""
    salida, usados = io.BytesIO(), set()
    with zipfile.ZipFile(salida, "w", zipfile.ZIP_DEFLATED) as z:
        for e in analisis or []:
            tic = re.sub(r"[^A-Za-z0-9._-]+", "_", str((e if isinstance(e, dict) else {}).get("ticker") or "").strip().upper()).strip("._") or "SIN_TICKER"
            nombre, i = "Meisterwerk_%s.xlsx" % tic, 1
            while nombre.lower() in usados:
                i += 1
                nombre = "Meisterwerk_%s_%d.xlsx" % (tic, i)
            usados.add(nombre.lower())
            z.writestr(nombre, exportar_analisis(e))
    return salida.getvalue()


# ================================================================ el libro «análisis de mercado» (comparativo v1)
# El comparativo de una carpeta (una industria). La app calcula todo con su motor (valores y puntajes) y manda las tablas
# ya hechas; aquí solo se pintan con el diseño de los otros libros, SIN fórmulas: todo texto es un dato (uno que empieza
# con = + - @ sigue siendo texto, y Excel lo deja como texto aunque lo edites). Contrato: src/CONTRATO_comparativo_v1.md.
#
#   validar_mercado(datos)  -> los datos revisados (o DatosInvalidos con un mensaje claro: qué y dónde)
#   exportar_mercado(datos) -> bytes de un .xlsx: Portada (título, subtítulo, qué es cada hoja) + una hoja por tabla
M_HOJAS, M_FILAS, M_COLS, M_PIE = 20, 200, 40, 20
M_TIPOS = ("texto", "pct", "x", "num", "dias", "puntaje")
M_PORTADA = "Portada"
M_LARGO = {"titulo": 80, "subtitulo": 200, "nota": 500, "columna": 80, "texto": 300, "resaltar": 100}
M_MAX_NUM = 1e20
_M_HOJA_MALA = re.compile(r"[\[\]:*?/\\]")
_M_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_M_FORMATO = {"pct": FMT["pct"], "x": FMT["x"], "dias": FMT["dias"], "puntaje": "0.0"}


class DatosInvalidos(ValueError):
    """El JSON del libro de mercado no sirve. El mensaje es para la persona (dice qué está mal y dónde)."""


def _m_may(s):
    return s[:1].upper() + s[1:]


def _m_muestra(v):
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, str):
        return "«%s»" % (v[:30] + "…" if len(v) > 30 else v)
    if isinstance(v, (int, float)):
        return repr(v)
    return {list: "una lista", dict: "un objeto"}.get(type(v), "un valor que no sirve")


def _m_numero(v):
    """Un número que Excel puede guardar (no sí/no, no infinito, no absurdo)."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return False
    if isinstance(v, float) and not math.isfinite(v):
        return False
    return abs(v) <= M_MAX_NUM


def _m_linea(v, largo, que, obligatorio=False, numero=False):
    """Texto de una línea ya revisado ('' si no viene y no es obligatorio). numero=True: un entero (un año) también sirve."""
    if numero and isinstance(v, int) and not isinstance(v, bool):
        v = str(v)
    if v is None or (isinstance(v, str) and not v.strip()):
        if obligatorio:
            raise DatosInvalidos("Falta %s." % que)
        return ""
    if not isinstance(v, str):
        raise DatosInvalidos("%s debe ser texto (llegó %s)." % (_m_may(que), _m_muestra(v)))
    t = " ".join(_M_CONTROL.sub(" ", v).split())
    if len(t) > largo:
        raise DatosInvalidos("%s es muy largo: %d caracteres (máximo %d)." % (_m_may(que), len(t), largo))
    return t


def _m_hoja(v, n):
    """El nombre de una hoja como lo acepta Excel."""
    if not isinstance(v, str) or not v.strip():
        raise DatosInvalidos("La hoja %d no tiene nombre (`nombre`)." % n)
    nombre = v.strip()
    if _M_CONTROL.search(nombre):
        raise DatosInvalidos("El nombre de la hoja %d no puede llevar saltos de línea ni caracteres de control." % n)
    if len(nombre) > 31:
        raise DatosInvalidos("El nombre de la hoja «%s» es muy largo: %d caracteres (Excel acepta hasta 31)." % (nombre[:40], len(nombre)))
    if _M_HOJA_MALA.search(nombre):
        raise DatosInvalidos("El nombre de la hoja «%s» no puede llevar [ ] : * ? / \\ (Excel no los acepta)." % nombre)
    if nombre[0] == "'" or nombre[-1] == "'":
        raise DatosInvalidos("El nombre de la hoja «%s» no puede empezar ni terminar con apóstrofo." % nombre)
    if nombre.lower() == "history":
        raise DatosInvalidos("«%s» es un nombre reservado de Excel: usa otro para la hoja." % nombre)
    return nombre


def _m_valor(v, col, donde):
    if v is None:
        return None
    if col["tipo"] == "texto":
        if isinstance(v, str):
            if len(v) > M_LARGO["texto"]:
                raise DatosInvalidos("En %s: el texto es muy largo (%d caracteres; máximo %d)." % (donde, len(v), M_LARGO["texto"]))
            return v
        if _m_numero(v):
            return v
        raise DatosInvalidos("En %s: debe ser texto, número o null (llegó %s)." % (donde, _m_muestra(v)))
    if not _m_numero(v):
        raise DatosInvalidos("En %s: debe ser un número o null (llegó %s)." % (donde, _m_muestra(v)))
    if col["tipo"] == "puntaje" and not 0 <= v <= 10:
        raise DatosInvalidos("En %s: el puntaje va de 0 a 10 (llegó %r)." % (donde, v))
    return v


def _m_filas(lista, columnas, hoja, que, tope, obligatorio):
    if lista is None and not obligatorio:
        return []
    if not isinstance(lista, list):
        raise DatosInvalidos("`%s` de la hoja «%s» debe ser una lista de filas (llegó %s)." % (que, hoja, _m_muestra(lista)))
    if len(lista) > tope:
        raise DatosInvalidos("La hoja «%s» trae demasiadas filas en `%s`: %d (máximo %d)." % (hoja, que, len(lista), tope))
    out = []
    for i, f in enumerate(lista, 1):
        if not isinstance(f, list) or len(f) != len(columnas):
            raise DatosInvalidos("La fila %d de `%s` en la hoja «%s» debe ser una lista de %d valores, uno por columna (%s)."
                                 % (i, que, hoja, len(columnas), "trae %d" % len(f) if isinstance(f, list) else "llegó %s" % _m_muestra(f)))
        out.append([_m_valor(v, c, "la hoja «%s», fila %d de `%s`, columna «%s»" % (hoja, i, que, c["t"])) for v, c in zip(f, columnas)])
    return out


def validar_mercado(obj):
    """Los datos del libro de mercado ya revisados: {titulo, subtitulo, hojas: [{nombre, nota, columnas: [{t, tipo}], filas,
    pie, resaltar}]}. Lanza DatosInvalidos si algo no sirve (tipos, tamaños, nombres de hoja). No escribe nada."""
    if not isinstance(obj, dict):
        raise DatosInvalidos('Falta el contenido del Excel: un JSON {"titulo": …, "subtitulo": …, "hojas": [ … ]}.')
    titulo = _m_linea(obj.get("titulo"), M_LARGO["titulo"], "el título del libro (`titulo`)", True)
    subtitulo = _m_linea(obj.get("subtitulo"), M_LARGO["subtitulo"], "el subtítulo (`subtitulo`)")
    hojas = obj.get("hojas")
    if not isinstance(hojas, list) or not hojas:
        raise DatosInvalidos("`hojas` debe ser una lista con al menos una hoja.")
    if len(hojas) > M_HOJAS:
        raise DatosInvalidos("Son demasiadas hojas: %d (máximo %d)." % (len(hojas), M_HOJAS))
    out, usados = [], {M_PORTADA.lower()}
    for n, h in enumerate(hojas, 1):
        if not isinstance(h, dict):
            raise DatosInvalidos("La hoja %d no es un objeto {nombre, columnas, filas}." % n)
        nombre = _m_hoja(h.get("nombre"), n)
        if nombre.lower() in usados:
            raise DatosInvalidos(("«%s» es el nombre de la portada (la primera hoja): usa otro." if nombre.lower() == M_PORTADA.lower()
                                  else "Hay dos hojas que se llaman «%s»: cada hoja necesita su propio nombre.") % nombre)
        usados.add(nombre.lower())
        nota = _m_linea(h.get("nota"), M_LARGO["nota"], "la nota de la hoja «%s»" % nombre)
        cols = h.get("columnas")
        if not isinstance(cols, list) or not cols:
            raise DatosInvalidos("La hoja «%s» necesita `columnas`: una lista con al menos una columna." % nombre)
        if len(cols) > M_COLS:
            raise DatosInvalidos("La hoja «%s» trae demasiadas columnas: %d (máximo %d)." % (nombre, len(cols), M_COLS))
        columnas = []
        for j, c in enumerate(cols, 1):
            if not isinstance(c, dict):
                raise DatosInvalidos('La columna %d de la hoja «%s» no es un objeto {"t": título, "tipo": …}.' % (j, nombre))
            t = _m_linea(c.get("t"), M_LARGO["columna"], "el título (`t`) de la columna %d de la hoja «%s»" % (j, nombre), True, numero=True)
            tipo = "texto" if c.get("tipo") is None else c.get("tipo")
            if not isinstance(tipo, str) or tipo not in M_TIPOS:
                raise DatosInvalidos("La columna «%s» de la hoja «%s» tiene un tipo que no conozco (%s): usa texto, pct, x, num, dias o puntaje."
                                     % (t, nombre, _m_muestra(tipo)))
            columnas.append({"t": t, "tipo": tipo})
        filas = _m_filas(h.get("filas"), columnas, nombre, "filas", M_FILAS, True)
        pie = _m_filas(h.get("pie"), columnas, nombre, "pie", M_PIE, False)
        res = h.get("resaltar")
        if res is None:
            res = []
        if not isinstance(res, list) or len(res) > M_FILAS:
            raise DatosInvalidos("`resaltar` de la hoja «%s» debe ser una lista (máximo %d) con lo que dice la primera columna de las filas que se resaltan." % (nombre, M_FILAS))
        marcas = []
        for x in res:
            if not (isinstance(x, str) and len(x) <= M_LARGO["resaltar"]) and not _m_numero(x):
                raise DatosInvalidos("`resaltar` de la hoja «%s» trae algo que no sirve (%s): van textos de hasta %d caracteres." % (nombre, _m_muestra(x), M_LARGO["resaltar"]))
            k = str(x).strip().upper()
            if k not in marcas:
                marcas.append(k)
        out.append({"nombre": nombre, "nota": nota, "columnas": columnas, "filas": filas, "pie": pie, "resaltar": marcas})
    return {"titulo": titulo, "subtitulo": subtitulo, "hojas": out}


def _m_texto(cel):
    """Un texto de la app es un dato: nunca fórmula ni error de Excel (#N/A escrito es texto); si empieza con = + - @,
    Excel lo marca como texto («prefijo de comilla») y así sigue siendo texto aunque se edite la celda."""
    if isinstance(cel.value, str):
        cel.data_type = "s"
        if cel.value and cel.value[0] in "=+-@":
            cel.quotePrefix = True
    return cel


def _m_color(v):
    """El color de un puntaje, como en la app: verde 8 o más, ámbar de 5 a menos de 8, rojo menos de 5."""
    return "good" if v >= 8 else ("warn" if v >= 5 else "bad")


def _m_ancho(col, valores, fmt, primera, lineas=2):
    """Píxeles de una columna (múltiplo de 10): lo que pida su título en hasta `lineas` líneas o su dato más ancho."""
    tit = col["t"].upper()
    cab = max([ancho_txt(w, 9, True) for w in tit.split()] + [ancho_txt(tit, 9, True) / lineas]) + 26
    if col["tipo"] == "texto":
        dato = max([ancho_txt(_txt(v) if isinstance(v, str) else repr(v), 10, primera) for v in valores if v is not None] + [0]) + 30
        lo, hi = (110, 300) if primera else (100, 360)
    else:
        nums = [v for v in valores if v is not None]
        if fmt == FMT["big"]:
            largo = 11
        else:
            largo = max([len(texto(v, fmt)) for v in (max(nums), min(nums))] if nums else [4])
        dato = largo * 8.2 + 30                     # Consolas 10 (y Courier New, la de reserva, que es más ancha)
        lo, hi = 90, 200
    return int(math.ceil(max(lo, min(hi, max(cab, dato))) / 10.0)) * 10


def _libro_mercado(d):
    L = _Libro()
    poner, panel = L.poner, L.panel
    hoy = datetime.date.today().strftime("%d-%m-%Y")
    titulo, sub, hojas = d["titulo"], d["subtitulo"], d["hojas"]
    R0 = 6      # primer renglón de datos (4 = título de la hoja, 5 = encabezados)

    def en_pagina(ws):
        """La última columna que cabe en el ancho de la página (en una tabla más ancha, lo de arriba se queda a la vista)."""
        c, x = 1, 0
        for i, p in enumerate(ws._mw["px"], 1):
            x += p
            if x <= MARGEN + PX_PAG:
                c = i
        return min(c, ws._mw["ult"])

    def banda(ws, migas, enlaces):
        ult, cp = ws._mw["ult"], en_pagina(ws)
        ws._mw["ult"] = cp                      # la cabecera, con sus saltos y la fecha, dentro de la página…
        try:
            banda_(ws, migas, enlaces)
        finally:
            ws._mw["ult"] = ult
        for c in range(cp + 2, ult + 2):        # …y su fondo, a todo lo ancho de la tabla
            ws.cell(row=1, column=c).fill = fill("editBg")
            ws.cell(row=2, column=c).fill = fill("panel")
            ws.cell(row=2, column=c).border = Border(bottom=lado("line"))
            ws.cell(row=3, column=c).fill = fill("bg")

    def banda_(ws, migas, enlaces):
        nota = "Exportado de Meisterwerk · %s" % hoy
        libre = L.px(ws, 2, ws._mw["ult"]) - ancho_txt(nota, 9) - 150     # lo que cabe en el renglón 2 sin tocar la fecha
        t = recortar(titulo, max(120, libre - (min(ancho_txt(sub, 10), libre / 2) if sub else 0)), 11)
        bloques = [_bloque(F_NUM, 11, "acc", "MERCADO   "), _bloque(F_TXT, 11, "ink", t + "     ")]
        if sub:
            s = recortar(sub, libre - ancho_txt(t + "     ", 11), 10)
            if s and s != "…":
                bloques.append(_bloque(F_TXT, 10, "mu", s, False))
        L.banda(ws, migas, bloques, enlaces, nota)

    def fila(ws, r, valores, columnas, fmts, fondo, pie=False, resaltada=False):
        lineas = 1
        for j, (c, v) in enumerate(zip(columnas, valores)):
            col, num = 2 + j, c["tipo"] != "texto"
            borde = Border(left=lado("acc", "thick")) if pie and j == 0 else None
            if v is None:
                _m_texto(poner(ws, r, col, "–", fnt("mu", 10), fondo, al=DER1 if num else IZQ, borde=borde))
            elif isinstance(v, str):                 # solo en columnas de texto
                s = _txt(v)
                negrita = j == 0 or pie
                nl = lineas_txt(s, L.px(ws, col) - 22, 10, negrita)
                lineas = max(lineas, nl)
                color = ("acc" if resaltada else "ink") if j == 0 else ("ink" if pie else "ink2")
                _m_texto(poner(ws, r, col, s, fnt(color, 10, negrita), fondo, al=AJU if nl > 1 else IZQ, borde=borde))
            elif not num:                            # un número en una columna de texto: se queda como número
                poner(ws, r, col, v, fnum("acc" if resaltada and j == 0 else "ink2", 10, pie or j == 0), fondo, al=IZQ, borde=borde)
            else:
                f = fnum(_m_color(v), 10, True) if c["tipo"] == "puntaje" else fnum("ink", 10, pie)
                poner(ws, r, col, v, f, fondo, fmts[j], DER1, borde)
        if lineas > 1:
            L.alto(ws, r, 16 * lineas + 6)

    # ---- Portada: qué es el libro, cómo se lee y qué trae cada hoja
    wsP = L.hoja(M_PORTADA, [U] * PAG, "acc")
    banda(wsP, "ANÁLISIS DE MERCADO  /  PORTADA", ())
    G = lambda r, u0, u1, v=None, font=None, bg=None, al=None: _m_texto((poner(wsP, r, 2 + u0, v, font, bg, None, al), L.unir(wsP, r, 2 + u0, 2 + u1))[0])
    R_H = 14
    r_fin = R_H + len(hojas)
    panel(wsP, 4, 2, r_fin, 54, "Análisis de mercado", nota="Qué trae este libro y cómo leerlo", c_nota=10)
    G(5, 0, 52, recortar(titulo, 52 * U - 20, 20, True), Font(name=F_TIT, size=20, bold=True, color=C["ink"]), al=IZQ)
    L.alto(wsP, 5, 40)
    if sub:
        G(6, 0, 52, recortar(sub, 52 * U - 20, 11), fnt("ink2", 11), al=IZQ)
        L.alto(wsP, 6, 22)
    L.alto(wsP, 7, 8)
    G(8, 0, 52, "QUÉ ES", ETQ("acc"), al=IZQ)
    que_es = ("El comparativo «%s» hecho en Meisterwerk: una hoja por tabla, con los valores y puntajes que calculó la app para cada empresa "
              "del grupo. Son datos, no fórmulas: puedes filtrarlos, ordenarlos o copiarlos y nada se mueve." % titulo)
    nl = lineas_txt(que_es, 53 * U - 30, 10)
    G(9, 0, 52, que_es, fnt("ink2", 10), al=AJU if nl > 1 else IZQ)
    if nl > 1:
        L.alto(wsP, 9, 16 * nl + 6)
    G(10, 0, 3, CellRichText(_bloque(F_NUM, 10, "good", "9.0 "), _bloque(F_NUM, 10, "warn", "6.5 "), _bloque(F_NUM, 10, "bad", "3.0")), al=CEN)
    G(10, 4, 52, "Puntaje de 1 a 10 contra el grupo: verde 8 o más, ámbar de 5 a menos de 8, rojo menos de 5.", fnt("ink2", 10), al=IZQ)
    G(11, 0, 3, "–", fnum("mu", 10, True), al=CEN)
    G(11, 4, 52, "Sin dato. Las filas en dorado son las empresas que tenías a la vista en la app.", fnt("ink2", 10), al=IZQ)
    L.alto(wsP, 12, 8)
    for u0, u1, t, al_ in ((0, 9, "HOJA  ·  clic para ir", IZQ), (10, 46, "QUÉ TIENE", IZQ), (47, 52, "FILAS", DER1)):
        G(13, u0, u1, t, ETQ(), "panel2", al=al_)
    for i, h in enumerate(hojas):
        r, fondo = R_H + i, ("panel2" if i % 2 else "panel")
        L.enlace(G(r, 0, 9, recortar(h["nombre"] + "  ›", 10 * U - 24, 10, True), fnt("acc", 10, True), fondo, IZQ), h["nombre"])
        que = h["nota"] or ("Columnas: " + ", ".join(c["t"] for c in h["columnas"][1:]) if len(h["columnas"]) > 1 else h["columnas"][0]["t"])
        G(r, 10, 46, recortar(que, 37 * U - 24, 10), fnt("ink2", 10), fondo, IZQ)
        G(r, 47, 52, len(h["filas"]), fnum("ink", 10), fondo, DER1)
    L.cerrar(wsP, r_fin, "A4", "B5", vista=r_fin)

    # ---- una hoja por tabla
    for h in hojas:
        cols, filas, pie = h["columnas"], h["filas"], h["pie"]
        por_col = [[f[j] for f in filas + pie] for j in range(len(cols))]
        fmts = [fmt_monto(vs) if c["tipo"] == "num" else _M_FORMATO.get(c["tipo"]) for c, vs in zip(cols, por_col)]
        anchos = [_m_ancho(c, vs, f, j == 0) for j, (c, vs, f) in enumerate(zip(cols, por_col, fmts))]
        if sum(anchos) > PX_PAG:                     # no cabe en la página: títulos en tres líneas para que quepa más
            anchos = [_m_ancho(c, vs, f, j == 0, 3) for j, (c, vs, f) in enumerate(zip(cols, por_col, fmts))]
        ws = L.hoja(h["nombre"], anchos, "line", ALTO_T)
        banda(ws, "ANÁLISIS DE MERCADO  /  " + h["nombre"].upper(), [("‹ PORTADA", M_PORTADA)])
        c1, ult = 1 + len(cols), ws._mw["ult"]
        r_ult = R0 - 1 + max(len(filas), 1) + len(pie)
        panel(ws, 4, 2, r_ult, c1, h["nombre"])
        for c in range(c1 + 1, ult + 1):
            ws.cell(row=4, column=c).fill = fill("head")
        if h["nota"]:                                # la nota, en la barra del título, después del nombre
            pide, cn = ancho_txt(h["nombre"].upper(), 11, True) + 34, 3
            while cn < ult and L.px(ws, 2, cn - 1) < pide:
                cn += 1
            fin = en_pagina(ws) if en_pagina(ws) > cn else ult
            _m_texto(poner(ws, 4, cn, recortar(h["nota"], L.px(ws, cn, fin) - 20, 10), fnt("ink2", 10), al=IZQ0))
        lineas = 1
        for j, c in enumerate(cols):
            t = c["t"].upper()
            nl = lineas_txt(t, L.px(ws, 2 + j) - 22, 9, True)
            lineas = max(lineas, nl)
            al = Alignment(horizontal="left" if c["tipo"] == "texto" else "right", vertical="center", indent=1, wrap_text=nl > 1)
            _m_texto(poner(ws, 5, 2 + j, t, ETQ(), "panel2", al=al, borde=Border(bottom=lado("line"))))
        L.alto(ws, 5, max(ALTO_T, 13 * lineas + 8))
        for i, f in enumerate(filas):
            marcada = f[0] is not None and str(f[0]).strip().upper() in h["resaltar"]
            fila(ws, R0 + i, f, cols, fmts, "sel" if marcada else ("panel2" if i % 2 else "panel"), resaltada=marcada)
        if not filas:
            poner(ws, R0, 2, "Sin datos.", fnt("mu", 10), al=IZQ)
        for k, f in enumerate(pie):
            fila(ws, R0 + max(len(filas), 1) + k, f, cols, fmts, "head", pie=True)
        if filas:
            ws.auto_filter.ref = "B5:%s%d" % (COL(c1), R0 + len(filas) - 1)
        L.cerrar(ws, r_ult, "C%d" % R0, "C%d" % R0, "1:5", vista=L.cabe_hasta(ws, r_ult))
    L.activa_al_abrir = 0       # abre en la portada; cada hoja tiene su salto de regreso
    return L


def exportar_mercado(datos):
    """Los bytes del .xlsx «análisis de mercado» (no escribe nada en disco). Revisa los datos antes (DatosInvalidos)."""
    return _libro_mercado(validar_mercado(datos)).bytes(con_valores=False)
