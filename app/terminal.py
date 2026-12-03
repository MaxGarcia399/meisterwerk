# -*- coding: utf-8 -*-
"""Meisterwerk · terminal (lo que abre `meisterwerk`).

Tu screener personal. Muestra todas tus empresas con su precio en vivo y el valor intrínseco, calculado igual que en la
app. Cada una lleva un veredicto claro (en compra, subvaluada, precio justo, sobrevaluada o sin valuar) y un riel que
enseña dónde está el precio frente a tu valor.

Te avisa cuando una empresa entra en zona de compra, y al abrirla, lo que cambió desde tu última visita. Cada empresa
tiene su página con gráfica, escenarios y fundamentales. Funciona con ratón y con teclado. Solo usa la librería
estándar, con los colores de la paleta Latón.

Abre en un menú (abrir la app en el navegador, screener, agregar, IA, compartir, configuración). El veredicto solo
aparece en las empresas que valuaste tú: mientras sigan los supuestos de fábrica, el screener no opina.
"""

import datetime
import itertools
import json
import math
import os
import re
import shutil
import subprocess
import sys
import threading
import time

import mapa as MAPA
import mw
import valuacion as VAL

ok = VAL.ok

# ================================================================== colores
P = {"bg": "#0A0B0D", "barra": "#16191E", "barra2": "#1F242B", "linea": "#2C323B", "tx": "#E9ECEF", "tx2": "#AEB4BC",
     "mu": "#7D848E", "amb": "#F0A830", "lat": "#C9A45C", "latO": "#8F7136", "ama": "#F2CF6B", "ver": "#3FC380",
     "roj": "#F25F5C", "azu": "#5B9BE0", "sel": "#2A2410", "zsub": "#2A8A5C", "zsob": "#C0463F", "fcom": "#0E2618",
     "apag": "#3A414B", "avi": "#F0A830", "jus": "#C9A45C"}
_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


def _color_verdadero():
    if os.environ.get("COLORTERM", "").lower() in ("truecolor", "24bit") or os.name == "nt" or os.environ.get("WT_SESSION"):
        return True
    return os.environ.get("TERM_PROGRAM") in ("iTerm.app", "vscode", "WezTerm", "ghostty")


TRUE = _color_verdadero()
_COL = {}


def _rgb(h):
    h = h.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def _a256(r, g, b):
    q = lambda v: 0 if v < 48 else 1 if v < 115 else (v - 35) // 40
    return 16 + 36 * q(r) + 6 * q(g) + q(b)


def _sgr(n, capa):
    k = (n, capa, TRUE)
    if k not in _COL:
        r, g, b = _rgb(P[n])
        _COL[k] = "\x1b[%d;2;%d;%d;%dm" % (capa, r, g, b) if TRUE else "\x1b[%d;5;%dm" % (capa, _a256(r, g, b))
    return _COL[k]


def fg(n):
    return _sgr(n, 38)


def bg(n):
    return _sgr(n, 48)


# ---------- tema v1: el acento lo eliges en la app (Perfil › Ajustes › Apariencia) y aquí se lee de la biblioteca
ACENTO_FABRICA = "#DD4F12"  # Naranja: el mismo de fábrica que la app
CLAVES_TEMA = ("lat", "latO", "amb", "sel", "ama")  # lo único de la paleta que cambia con el tema
# Naranja, tal como lo aprobó el dueño (no sale de la fórmula: son sus cuatro valores exactos)
PALETA_FABRICA = {"lat": "#DD4F12", "latO": "#8A2E08", "amb": "#F0703A", "sel": "#2A1206", "ama": "#EB9976"}
TEMA = {"raiz": None, "acento": None, "firma": None, "visto": 0.0}


def _hex(c):
    return "#%02X%02X%02X" % tuple(max(0, min(255, int(round(v)))) for v in c)


def _mezcla(a, b, k):
    """Color entre a y b: k = 0 da a, k = 1 da b."""
    x, y = _rgb(a), _rgb(b)
    return _hex([x[i] + (y[i] - x[i]) * k for i in range(3)])


def _luz(h):
    c = [v / 255.0 for v in _rgb(h)]
    c = [v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4 for v in c]
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]


def _contraste(a, b):
    x, y = sorted((_luz(a), _luz(b)), reverse=True)
    return (x + 0.05) / (y + 0.05)


def acento_legible(h, minimo=4.5):
    """El mismo color si se lee sobre el fondo de la terminal; si es muy oscuro, aclarado hasta que se lea."""
    try:
        h = _hex(_rgb(h))
    except (ValueError, TypeError, IndexError, AttributeError):
        return ACENTO_FABRICA
    k = 0.0
    while _contraste(_mezcla(h, "#FFFFFF", k), P["bg"]) < minimo and k < 1:
        k += 0.05
    return _mezcla(h, "#FFFFFF", min(1.0, k))


def paleta_tema(acento):
    """Las claves de la paleta que dependen del tema, para ese acento."""
    a = acento_legible(acento)
    if a == ACENTO_FABRICA:
        return dict(PALETA_FABRICA)
    return {"lat": a, "latO": _mezcla("#000000", a, 0.60), "amb": _mezcla(a, "#FFFFFF", 0.18), "sel": _mezcla(P["bg"], a, 0.13), "ama": _mezcla(a, "#FFFFFF", 0.42)}


def aplicar_tema(acento):
    P.update(paleta_tema(acento))
    _COL.clear()  # los códigos de color ya calculados (24 bits o 256) eran del tema anterior
    TEMA["acento"] = acento


def leer_tema(raiz):
    """El color que toca según la biblioteca. Nunca falla: sin dato, el de fábrica."""
    try:
        t = mw.tema_leer(raiz)
        return t.get("terminal") or t.get("acento") or ACENTO_FABRICA
    except Exception:  # noqa: BLE001 — un mw.py sin temas, o un archivo raro: se queda el de fábrica
        return ACENTO_FABRICA


def refrescar_tema(raiz, cada=1.0, forzar=False):
    """Pone el tema de la biblioteca si cambió. Barato: como mucho un os.stat por segundo; sin red.

    Devuelve True si cambió el color (quien dibuja repinta todo de todos modos)."""
    ahora = time.monotonic()
    mismo = TEMA["raiz"] == raiz and TEMA["acento"] is not None
    if mismo and not forzar and ahora - TEMA["visto"] < cada:
        return False
    TEMA["visto"] = ahora
    firma, reciente = None, False
    if raiz:
        try:
            st = os.stat(mw.tema_ruta(raiz))  # --- perfiles v1: el color es de la instalación, no del perfil
            firma = (st.st_mtime_ns, st.st_size, st.st_ino)
            # el reloj del disco avanza a saltos (unos 15 ms en Windows): dos guardados seguidos pueden traer la misma
            # fecha y tamaño. Un archivo recién escrito se relee aunque «se vea igual»; es diminuto.
            reciente = abs(time.time() - st.st_mtime) < 2.0
        except OSError:
            firma = None
    if mismo and not forzar and firma == TEMA["firma"] and not reciente:
        return False
    TEMA["raiz"], TEMA["firma"] = raiz, firma
    acento = leer_tema(raiz) if raiz else ACENTO_FABRICA
    if acento == TEMA["acento"]:
        return False
    aplicar_tema(acento)
    return True


P.update(PALETA_FABRICA)  # de fábrica (Naranja) hasta leer la biblioteca


RESET, B = "\x1b[0m", "\x1b[1m"


def R(fondo="bg"):
    return RESET + bg(fondo)


def vis(s):
    return len(_ANSI.sub("", s))


def corta(s, n, fondo="bg"):
    """Corta o rellena a n columnas visibles (respeta colores)."""
    if n <= 0:
        return ""
    if vis(s) <= n:
        return s + " " * (n - vis(s))
    out, k = [], 0
    for parte in re.split(r"(\x1b\[[0-9;?]*[A-Za-z])", s):
        if parte and _ANSI.fullmatch(parte):
            out.append(parte)
            continue
        cabe = parte[: max(0, n - 1 - k)]
        out.append(cabe)
        k += len(cabe)
        if k >= n - 1:
            break
    return "".join(out) + "…" + R(fondo)


def recorta(s, n):
    """Texto plano a n columnas con un espacio al final (… si no cabe)."""
    s = str(s or "")
    if n <= 0:
        return ""
    if len(s) <= n - 1:
        return s.ljust(n)
    return (s[: max(0, n - 2)] + "…").ljust(n)


def envolver(txt, ancho):
    out, l = [], ""
    for p in str(txt).split():
        if l and len(l) + 1 + len(p) > ancho:
            out.append(l)
            l = p
        else:
            l = (l + " " + p) if l else p
    if l:
        out.append(l)
    return out or [""]


# ================================================================== formatos
def num(v, dec=2):
    if not ok(v):
        return "—"
    return "{:,.{d}f}".format(v, d=dec)


def compacto(v):
    if not ok(v):
        return "—"
    a = abs(v)
    for lim, suf in ((1e12, "T"), (1e9, "B"), (1e6, "M"), (1e3, "K")):
        if a >= lim:
            return "%s%s" % (num(v / lim, 1), suf)
    return num(v, 0)


def pct(v, signo=True, dec=1):
    if not ok(v):
        return "—"
    return ("%+.*f%%" if signo else "%.*f%%") % (dec, v * 100)


def color_pct(v, txt=None, fondo="bg"):
    t = txt if txt is not None else pct(v)
    if not ok(v):
        return fg("mu") + t + R(fondo)
    return (fg("ver") if v >= 0 else fg("roj")) + t + R(fondo)


CHISPA = "▁▂▃▄▅▆▇█"


def chispa(serie, n=10):
    if n <= 0:
        return ""
    xs = [x if ok(x) else None for x in serie][-n:]
    vals = [x for x in xs if x is not None]
    if len(vals) < 2:
        return fg("mu") + "·" * len(xs) + R()
    lo, hi = min(vals), max(vals)
    out = ""
    for x in xs:
        out += " " if x is None else CHISPA[0 if hi == lo else int((x - lo) / (hi - lo) * 7 + 0.5)]
    sube = vals[-1] >= vals[0]
    return (fg("ver") if sube else fg("roj")) + out + R()


def hora_corta(t):
    """«hoy 14:32», «ayer 09:10» o «26 nov 14:32»."""
    try:
        d = datetime.datetime.strptime(str(t)[:16], "%Y-%m-%dT%H:%M")
    except ValueError:
        return str(t or "")
    hoy = datetime.date.today()
    if d.date() == hoy:
        return "hoy " + d.strftime("%H:%M")
    if d.date() == hoy - datetime.timedelta(days=1):
        return "ayer " + d.strftime("%H:%M")
    meses = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]
    return "%d %s %s" % (d.day, meses[d.month - 1], d.strftime("%H:%M"))


# ================================================================== veredicto
BANDA = 0.10  # ±10 % alrededor de tu valor intrínseco = precio justo
V4 = ("compra", "sub", "justa", "sobre")
# clave: (etiqueta, color, nombre en plural para los filtros)
EST = {
    "compra": ("● COMPRA", "ver", "En compra"),
    "sub": ("SUBVALUADA", "ver", "Subvaluadas"),
    "justa": ("PRECIO JUSTO", "jus", "Precio justo"),
    "sobre": ("SOBREVALUADA", "roj", "Sobrevaluadas"),
    "rev": ("REVISAR", "avi", "Revisar"),
    "sinv": ("SIN VALUAR", "mu", "Sin valuar"),
    "espera": ("SIN PRECIO", "mu", "Sin precio"),
}
ORDEN_EST = {k: i for i, k in enumerate(EST)}
FONDO_EST = {"compra": "ver", "sub": "zsub", "justa": "jus", "sobre": "zsob", "rev": "avi"}
BANDAS = (0.05, 0.10, 0.15, 0.20)


def poner_banda(v):
    """Rango de precio justo (±5, 10, 15 o 20 %); lo eliges en Configuración."""
    global BANDA
    BANDA = v if v in BANDAS else 0.10
    return BANDA


def valuada_por_ti(e):
    """¿Pusiste tú los supuestos? Mientras los 3 escenarios sigan con los de fábrica, el screener no opina.
    Un análisis puede decirlo explícito con {"valuacion": {"tuya": true|false}}."""
    v = e.get("valuacion")
    if isinstance(v, dict) and isinstance(v.get("tuya"), bool):
        return v["tuya"]
    sup = e.get("supuestos") or {}
    for esc in VAL.ESCENARIOS:
        for k, val in ((sup.get(esc) or {}) if isinstance(sup.get(esc), dict) else {}).items():
            d = VAL.SUP_DEF.get(k)
            if d is not None and ok(val) and abs(val - d) > 1e-9:
                return True
    return False


def veredicto(p, iv, sm):
    """compra · sub · justa · sobre (con precio y valor), sinv (sin valor), rev (valor negativo), espera (sin precio)."""
    if not ok(iv):
        return "sinv"
    if iv <= 0:
        return "rev"
    if not ok(p) or p <= 0:
        return "espera"
    if ok(sm) and sm > 0 and p <= sm:
        return "compra"
    r = p / iv
    if r < 1 - BANDA:
        return "sub"
    if r <= 1 + BANDA:
        return "justa"
    return "sobre"


def fila(x, q):
    """Todo lo que el screener necesita de una empresa con su cotización."""
    q = q or {}
    p, prev = q.get("p"), q.get("prev")
    if not ok(p) or p <= 0:
        p = None
    tuya = x.get("tuya", True)
    V = (x.get("V") or {}) if tuya else {}  # sin tus supuestos no hay valor que comparar
    iv, sm = V.get("iv"), V.get("sm")
    dia = (p - prev) / prev if ok(p) and ok(prev) and prev else None
    pot = (iv - p) / p if ok(iv) and ok(p) and iv > 0 else None
    falta = (sm - p) / p if ok(sm) and ok(p) and sm > 0 else None
    return {"p": p, "prev": prev, "dia": dia, "iv": iv, "sm": sm, "pot": pot, "falta": falta,
            "est": veredicto(p, iv, sm), "moneda": q.get("moneda") or x["ctx"].get("moneda") or "",
            "moneda_q": q.get("moneda"), "hora": q.get("hora") or "", "error": bool(q.get("error")),
            "tuya": tuya, "datos": bool(x.get("V"))}


def frase(f):
    """El veredicto en una frase."""
    p, iv, sm, est = f["p"], f["iv"], f["sm"], f["est"]
    if est == "compra":
        return "Cotiza a %s, debajo de tu compra (%s). Potencial a tu valor (%s): %s." % (
            num(p), num(sm), num(iv), pct(f["pot"], dec=0))
    if est in ("sub", "justa", "sobre"):
        r = p / iv - 1
        if r < -0.005:
            donde = "%s abajo de" % pct(-r, signo=False, dec=0)
        elif r > 0.005:
            donde = "%s arriba de" % pct(r, signo=False, dec=0)
        else:
            donde = "justo en"
        return "Cotiza %s tu valor (%s). Compras a %s o menos: le falta caer %s." % (
            donde, num(iv), num(sm), pct(-(f["falta"] or 0), signo=False, dec=0))
    if est == "rev":
        return "Tu valor intrínseco salió negativo (%s): revisa tus supuestos en el navegador." % num(iv)
    if est == "sinv":
        if not f.get("datos"):
            return "Le faltan sus estados financieros (Actualizar datos) y tus supuestos."
        return "Todavía no la valúas. Pon tus supuestos en el navegador y aquí te diré si está barata o cara."
    return "Tu valor es %s y compras a %s o menos. Buscando el precio…" % (num(iv), num(sm))


def chip(est, fondo="bg", ancho=12):
    et, col, _ = EST[est]
    if est == "compra":
        return bg("ver") + fg("bg") + B + (" " + et).ljust(ancho)[:ancho] + R(fondo)
    return fg(col) + B + et.ljust(ancho)[:ancho] + R(fondo)


# ---------- riel de valuación: dónde está el precio frente a tu valor (escala logarítmica de ½× a 2×)
R_LO, R_HI = 0.5, 2.0


def _xr(r, ancho):
    t = (math.log(r) - math.log(R_LO)) / (math.log(R_HI) - math.log(R_LO))
    return max(0, min(ancho - 1, int(round(t * (ancho - 1)))))


def _zona(i, ancho, xs):
    if xs is not None and i <= xs:
        return "ver"
    if i < _xr(1 - BANDA, ancho):
        return "zsub"
    if i <= _xr(1 + BANDA, ancho):
        return "jus"
    return "zsob"


def riel(p, iv, sm, ancho, fondo="bg"):
    if ancho <= 0:
        return ""
    if not ok(iv) or iv <= 0:
        return fg("apag") + "┄" * ancho + R(fondo)
    xs = _xr(sm / iv, ancho) if ok(sm) and sm > 0 else None
    pos, marca = None, ""
    if ok(p) and p > 0:
        r = p / iv
        pos = _xr(r, ancho) if R_LO <= r <= R_HI else (0 if r < R_LO else ancho - 1)
        marca = "◀" if r < R_LO else "▶" if r > R_HI else "◆"
    out = ""
    for i in range(ancho):
        if i == pos:
            out += fg("tx") + B + marca + R(fondo)
        else:
            out += fg(_zona(i, ancho, xs)) + "━"
    return out + R(fondo)


def riel_grande(f, ancho):
    """[riel, marcas]: el riel ancho y abajo «▲ compra», «▲ valor» y «◆ precio» en su lugar."""
    p, iv, sm = f["p"], f["iv"], f["sm"]
    if not ok(iv) or iv <= 0 or ancho < 20:
        return []
    marcas = []  # (x, signo, texto, color, prefiere la etiqueta a la derecha de su marca, peso)
    if ok(p):
        r = p / iv
        x = _xr(r, ancho) if R_LO <= r <= R_HI else (0 if r < R_LO else ancho - 1)
        marcas.append((x, "◆", num(p), "tx", not (ok(sm) and p <= sm), 10))
    if ok(sm) and sm > 0:
        marcas.append((_xr(sm / iv, ancho), "▲", "compra " + num(sm), "ver", False, 11))
    marcas.append((_xr(1, ancho), "▲", "valor " + num(iv), "lat", True, 12))

    def opciones(m):
        x, signo, t, col, derecha, _ = m
        a, b = (x, signo + " " + t), (x - len(t) - 1, t + " " + signo)
        return [a, b] if derecha else [b, a]

    mejor, puntos_mejor = None, None
    for combo in itertools.product(*[opciones(m) + [None] for m in marcas]):
        usados, puntos, bien = [], 0, True
        for k, op in enumerate(combo):
            if op is None:
                continue
            ini, txt = op
            fin = ini + len(txt)
            if ini < 0 or fin > ancho or any(ini - 1 < f and i < fin + 1 for i, f in usados):
                bien = False
                break
            usados.append((ini, fin))
            puntos += marcas[k][5] * 10 - (0 if op == opciones(marcas[k])[0] else 1)  # si no caben todas: valor > compra > precio
        if bien and (puntos_mejor is None or puntos > puntos_mejor):
            mejor, puntos_mejor = combo, puntos
    ocup = [None] * ancho
    for m, op in zip(marcas, mejor or []):
        if op:
            for k, ch in enumerate(op[1]):
                ocup[op[0] + k] = (ch, m[3])
    lin = ""
    for c in ocup:
        lin += (fg(c[1]) + c[0]) if c else " "
    return [riel(p, iv, sm, ancho), lin + R()]


# ================================================================== gráfica
def grafica(puntos, ancho, alto, iv=None, sm=None):
    """Precio de 1 año en braille con tu valor y tu precio de compra como líneas sólidas; debajo de la línea de compra,
    la zona de compra sombreada en verde. Devuelve filas o None si no hay histórico."""
    xs = [p for p in puntos if ok(p)]
    largos = [len("compra " + num(sm)) if ok(sm) else 0, len("valor " + num(iv)) if ok(iv) else 0,
              len(num(max(xs))) if xs else 0, len(num(min(xs))) if xs else 0]
    eti = max(12, min(22, max(largos) + 4))
    an = ancho - eti
    if len(xs) < 2 or an < 8 or alto < 2:
        return None
    extra = [v for v in (iv, sm) if ok(v) and v > 0]
    lo_r, hi_r = min(xs + extra), max(xs + extra)
    lo, hi = lo_r, hi_r
    if hi == lo:
        hi = lo + 1
    m = (hi - lo) * 0.04
    lo, hi = lo - m, hi + m
    Wp, Hp = an * 2, alto * 4
    pix = [[False] * Wp for _ in range(Hp)]
    paso = (len(xs) - 1) / (Wp - 1)
    ys = []
    for x in range(Wp):
        v = xs[min(len(xs) - 1, int(round(x * paso)))]
        ys.append(int(round((hi - v) / (hi - lo) * (Hp - 1))))
    for x in range(Wp):
        y0, y1 = ys[x], (ys[x - 1] if x else ys[x])
        for y in range(min(y0, y1), max(y0, y1) + 1):
            pix[y][x] = True
    fila_de = lambda v: max(0, min(alto - 1, int(round((hi - v) / (hi - lo) * (Hp - 1))) // 4))
    lineas = {}
    if ok(sm) and sm > 0:
        lineas.setdefault(fila_de(sm), []).append(("ver", "compra " + num(sm)))
    if ok(iv) and iv > 0:
        lineas.setdefault(fila_de(iv), []).append(("lat", "valor " + num(iv)))
    zc = fila_de(sm) if ok(sm) and sm > 0 else None
    fp = fila_de(xs[-1])
    marca = [[0x01, 0x08], [0x02, 0x10], [0x04, 0x20], [0x40, 0x80]]
    out = []
    for r in range(alto):
        fondo = "fcom" if zc is not None and r > zc else "bg"
        lc = lineas.get(r)
        s = bg(fondo)
        for cx in range(an):
            cod = 0
            for dy in range(4):
                for dx in range(2):
                    if pix[r * 4 + dy][cx * 2 + dx]:
                        cod |= marca[dy][dx]
            if cod:
                s += fg("tx") + chr(0x2800 + cod)
            elif lc:
                s += fg(lc[0][0]) + B + "─" + RESET + bg(fondo)
            else:
                s += " "
        s += R()
        if lc:
            c, t = lc[0]  # si tu valor y tu precio de compra caen en la misma fila, manda la compra
            et = " " + fg(c) + B + "─ " + t + R()
        elif r == fp:
            et = " " + fg("tx") + B + "◆ " + num(xs[-1]) + R()
        elif r == 0:
            et = " " + fg("mu") + num(hi_r) + R()
        elif r == alto - 1:
            et = " " + fg("mu") + num(lo_r) + R()
        else:
            et = ""
        out.append(s + corta(et, eti))
    return out


# ================================================================== terminal, teclado y ratón
if os.name == "nt":
    import ctypes
    from ctypes import wintypes

    class _COORD(ctypes.Structure):
        _fields_ = [("X", ctypes.c_short), ("Y", ctypes.c_short)]

    class _RECT(ctypes.Structure):
        _fields_ = [("Left", ctypes.c_short), ("Top", ctypes.c_short), ("Right", ctypes.c_short), ("Bottom", ctypes.c_short)]

    class _CSBI(ctypes.Structure):
        _fields_ = [("dwSize", _COORD), ("dwCursorPosition", _COORD), ("wAttributes", wintypes.WORD),
                    ("srWindow", _RECT), ("dwMaximumWindowSize", _COORD)]

    class _TECLA(ctypes.Structure):
        _fields_ = [("bajada", wintypes.BOOL), ("repite", wintypes.WORD), ("vk", wintypes.WORD), ("scan", wintypes.WORD),
                    ("ch", wintypes.WCHAR), ("control", wintypes.DWORD)]

    class _RATON(ctypes.Structure):
        _fields_ = [("pos", _COORD), ("botones", wintypes.DWORD), ("control", wintypes.DWORD), ("banderas", wintypes.DWORD)]

    class _EVENTO(ctypes.Union):
        _fields_ = [("tecla", _TECLA), ("raton", _RATON)]

    class _REGISTRO(ctypes.Structure):
        _fields_ = [("tipo", wintypes.WORD), ("ev", _EVENTO)]

_K32 = None


def _k32():
    global _K32
    if _K32 is None:
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.GetStdHandle.restype, k.GetStdHandle.argtypes = wintypes.HANDLE, [wintypes.DWORD]
        k.GetConsoleMode.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        k.SetConsoleMode.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        k.WaitForSingleObject.restype, k.WaitForSingleObject.argtypes = wintypes.DWORD, [wintypes.HANDLE, wintypes.DWORD]
        k.GetNumberOfConsoleInputEvents.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        k.ReadConsoleInputW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_REGISTRO), wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
        k.GetConsoleScreenBufferInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(_CSBI)]
        _K32 = k
    return _K32


def _activar_ansi():
    if os.name != "nt":
        return
    try:
        k = _k32()
        h = k.GetStdHandle(-11)
        m = wintypes.DWORD()
        if k.GetConsoleMode(h, ctypes.byref(m)):
            k.SetConsoleMode(h, m.value | 0x0004)
    except Exception:  # noqa: BLE001
        pass


F_WIN = {";": "F1", "<": "F2", "=": "F3", ">": "F4", "?": "F5", "@": "F6", "A": "F7", "B": "F8", "C": "F9", "D": "F10",
         "H": "arriba", "P": "abajo", "K": "izq", "M": "der", "I": "repag", "Q": "avpag", "G": "inicio", "O": "fin"}
F_POSIX = {"OP": "F1", "OQ": "F2", "OR": "F3", "OS": "F4", "[11~": "F1", "[12~": "F2", "[13~": "F3", "[14~": "F4",
           "[15~": "F5", "[17~": "F6", "[18~": "F7", "[19~": "F8", "[20~": "F9", "[21~": "F10", "[A": "arriba",
           "[B": "abajo", "[C": "der", "[D": "izq", "[5~": "repag", "[6~": "avpag", "[H": "inicio", "[F": "fin",
           "OH": "inicio", "OF": "fin", "[1~": "inicio", "[4~": "fin", "[3~": "supr", "[Z": "tab"}
VK = {0x26: "arriba", 0x28: "abajo", 0x25: "izq", 0x27: "der", 0x21: "repag", 0x22: "avpag", 0x24: "inicio", 0x23: "fin",
      0x0D: "enter", 0x1B: "esc", 0x08: "atras", 0x09: "tab", 0x2E: "supr"}
VK.update({0x70 + i: "F%d" % (i + 1) for i in range(12)})
CARACTER = {"\r": "enter", "\n": "enter", "\x7f": "atras", "\x08": "atras", "\x03": "salir", "\t": "tab", "\x1b": "esc"}
_SGR_RATON = re.compile(r"\x1b\[<(\d+);(\d+);(\d+)([Mm])")
_CSI = re.compile(r"\x1b(\[[0-9;]*[A-Za-z~]|O[A-Za-z])")


def parsear_vt(s):
    """Texto de una terminal (macOS/Linux) → (eventos, resto incompleto). Teclas y ratón SGR (clic, rueda)."""
    ev, i = [], 0
    while i < len(s):
        c = s[i]
        if c != "\x1b":
            ev.append(CARACTER.get(c, c))
            i += 1
            continue
        m = _SGR_RATON.match(s, i)
        if m:
            b, x, y = int(m.group(1)), int(m.group(2)) - 1, int(m.group(3)) - 1
            if b & 64:
                ev.append(("rueda", 1 if b & 1 else -1, x, y))
            elif m.group(4) == "M" and not b & 32 and (b & 3) == 0:
                ev.append(("clic", x, y))
            i = m.end()
            continue
        m = _CSI.match(s, i)
        if m:
            seq = m.group(1)
            nombre = F_POSIX.get(seq) or F_POSIX.get(re.sub(r"^\[1;\d+", "[", seq))
            if nombre:
                ev.append(nombre)
            i = m.end()
            continue
        if s.startswith("\x1b[", i) and len(s) - i < 20 and not re.search(r"[A-Za-z~]", s[i + 2:]):
            return ev, s[i:]  # secuencia a medias: esperar el resto
        ev.append("esc")
        i += 1
    return ev, ""


class Teclado:
    """Teclas y ratón. Windows: eventos de la consola (clic, doble clic, rueda). macOS/Linux: ratón SGR."""

    def __init__(self):
        self.cola = []
        self.pend = ""
        self.modo = None  # win · msvcrt · posix
        self.viejo = None
        self.ult_clic = (0, -1, -1)

    def activar(self):
        if os.name == "nt":
            self.modo = "msvcrt"
            try:
                k = _k32()
                h = k.GetStdHandle(-10)
                m = wintypes.DWORD()
                if h and k.GetConsoleMode(h, ctypes.byref(m)):
                    self.h, self.viejo = h, m.value
                    self.hout = k.GetStdHandle(-11)
                    # ENABLE_EXTENDED_FLAGS (quita la selección rápida) | ENABLE_MOUSE_INPUT | ENABLE_WINDOW_INPUT
                    k.SetConsoleMode(h, 0x0080 | 0x0010 | 0x0008)
                    self.modo = "win"
            except Exception:  # noqa: BLE001
                pass
        elif sys.stdin.isatty():
            import termios
            import tty
            self.fd = sys.stdin.fileno()
            self.viejo = termios.tcgetattr(self.fd)
            tty.setcbreak(self.fd)
            escribir("\x1b[?1000h\x1b[?1006h")
            self.modo = "posix"

    def restaurar(self):
        try:
            if self.modo == "win" and self.viejo is not None:
                _k32().SetConsoleMode(self.h, self.viejo)
            elif self.modo == "posix" and self.viejo is not None:
                import termios
                escribir("\x1b[?1000l\x1b[?1006l")
                termios.tcsetattr(self.fd, termios.TCSADRAIN, self.viejo)
        except Exception:  # noqa: BLE001
            pass
        self.modo, self.viejo = None, None

    def hay(self, espera):
        if self.cola:
            return True
        if self.modo == "win":
            self._esperar_win(espera)
        elif self.modo == "posix":
            self._esperar_posix(espera)
        elif self.modo == "msvcrt":
            self._esperar_msvcrt(espera)
        else:
            time.sleep(espera)
        return bool(self.cola)

    def leer(self):
        while not self.cola:
            self.hay(0.5)
        return self.cola.pop(0)

    def _meter(self, ev):
        if ev in ("", None):
            return
        if isinstance(ev, tuple) and ev[0] == "clic" and self.modo == "posix":
            t = time.time()
            if t - self.ult_clic[0] < 0.45 and self.ult_clic[1:] == ev[1:]:
                self.cola += [ev, ("doble",) + ev[1:]]
                self.ult_clic = (0, -1, -1)
                return
            self.ult_clic = (t,) + ev[1:]
        self.cola.append(ev)

    # ----- Windows: eventos de consola
    def _esperar_win(self, espera):
        k = _k32()
        fin = time.time() + espera
        while not self.cola:
            ms = int(max(0, fin - time.time()) * 1000)
            if k.WaitForSingleObject(self.h, ms) != 0:
                return
            self._leer_win()
            if time.time() >= fin:
                return

    def _arriba(self):
        try:
            i = _CSBI()
            if _k32().GetConsoleScreenBufferInfo(self.hout, ctypes.byref(i)):
                return i.srWindow.Top
        except Exception:  # noqa: BLE001
            pass
        return 0

    def _leer_win(self):
        k = _k32()
        n = wintypes.DWORD()
        k.GetNumberOfConsoleInputEvents(self.h, ctypes.byref(n))
        cuantos = max(1, min(128, n.value))
        regs = (_REGISTRO * cuantos)()
        leidos = wintypes.DWORD()
        if not k.ReadConsoleInputW(self.h, regs, cuantos, ctypes.byref(leidos)):
            return
        for i in range(leidos.value):
            self._meter_registro(regs[i])

    def _meter_registro(self, r):
        if r.tipo == 1:  # tecla
            t = r.ev.tecla
            if not t.bajada:
                return
            nombre = VK.get(t.vk)
            if nombre is None:
                c = t.ch
                if not c or c == "\x00":
                    return
                nombre = CARACTER.get(c, c)
            for _ in range(max(1, t.repite)):
                self._meter(nombre)
        elif r.tipo == 2:  # ratón
            m = r.ev.raton
            x, y = m.pos.X, m.pos.Y - self._arriba()
            if m.banderas & 0x4:  # rueda
                giro = ctypes.c_short((m.botones >> 16) & 0xFFFF).value
                self._meter(("rueda", -1 if giro > 0 else 1, x, y))
            elif m.banderas & 0x2 and m.botones & 1:
                self._meter(("doble", x, y))
            elif m.banderas == 0 and m.botones & 1:
                self._meter(("clic", x, y))
        elif r.tipo == 4:  # cambió el tamaño
            self._meter("resize")

    # ----- Windows sin consola propia (respaldo, solo teclado)
    def _esperar_msvcrt(self, espera):
        import msvcrt
        fin = time.time() + espera
        while time.time() < fin and not msvcrt.kbhit():
            time.sleep(0.02)
        while msvcrt.kbhit():
            c = msvcrt.getwch()
            if c in ("\x00", "\xe0"):
                self._meter(F_WIN.get(msvcrt.getwch(), ""))
            else:
                self._meter(CARACTER.get(c, c))

    # ----- macOS y Linux
    def _esperar_posix(self, espera):
        import select
        if not select.select([self.fd], [], [], espera)[0]:
            if self.pend:
                ev, _ = parsear_vt(self.pend + "\x00")  # lo que quedó a medias ya no se completa
                for e in ev:
                    if e != "\x00":
                        self._meter(e)
                self.pend = ""
            return
        datos = os.read(self.fd, 4096)
        for _ in range(3):
            if select.select([self.fd], [], [], 0.015)[0]:
                datos += os.read(self.fd, 4096)
            else:
                break
        ev, self.pend = parsear_vt(self.pend + datos.decode("utf-8", "ignore"))
        for e in ev:
            self._meter(e)


def escribir(s):
    sys.stdout.write(s)
    sys.stdout.flush()


def tamano():
    """Tamaño real de la ventana (ancho útil = columnas − 1: nunca se escribe la última columna)."""
    c, f = shutil.get_terminal_size((120, 36))
    return max(20, c - 1), max(6, f)


def centrado(s, W):
    return " " * max(0, (W - vis(s)) // 2) + s


def _mismo(a, b):
    return os.path.normcase(os.path.normpath(a)) == os.path.normcase(os.path.normpath(b))


def navegadores():
    """[(nombre, ruta)] de los navegadores que hay; el primero es el del sistema (ruta vacía)."""
    out = [("Predeterminado del sistema", "")]
    if os.name == "nt":
        bases = [os.environ.get(k) for k in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA")]
        for n, rel in (("Chrome", r"Google\Chrome\Application\chrome.exe"), ("Edge", r"Microsoft\Edge\Application\msedge.exe"),
                       ("Firefox", r"Mozilla Firefox\firefox.exe"), ("Brave", r"BraveSoftware\Brave-Browser\Application\brave.exe"),
                       ("Opera GX", r"Programs\Opera GX\opera.exe"), ("Opera", r"Programs\Opera\opera.exe")):
            for b in bases:
                if b and os.path.isfile(os.path.join(b, rel)):
                    out.append((n, os.path.join(b, rel)))
                    break
    elif sys.platform == "darwin":  # en Mac un navegador es una app (carpeta .app); se abre con «open -a»
        bases = ["/Applications", os.path.join(os.path.expanduser("~"), "Applications")]
        for n, app in (("Safari", "Safari.app"), ("Chrome", "Google Chrome.app"), ("Firefox", "Firefox.app"),
                       ("Brave", "Brave Browser.app"), ("Edge", "Microsoft Edge.app"), ("Arc", "Arc.app"),
                       ("Opera GX", "Opera GX.app"), ("Opera", "Opera.app")):
            for b in bases:
                if os.path.isdir(os.path.join(b, app)):
                    out.append((n, os.path.join(b, app)))
                    break
    return out


def nombre_navegador(ruta):
    if not ruta:
        return "Predeterminado del sistema"
    for n, r in navegadores():
        if r and _mismo(r, ruta):
            return n
    return os.path.splitext(os.path.basename(ruta.rstrip("/")))[0]


def navegador_actual(d):
    """El que elegiste en Configuración; si no, el de la instalación o MEISTERWERK_NAVEGADOR; si no, el del sistema."""
    if "navegador" in d.prefs:
        return d.prefs.get("navegador") or ""
    try:
        c = mw._hermano("instalador").leer_config().get("navegador")
    except Exception:  # noqa: BLE001
        c = None
    return c or os.environ.get("MEISTERWERK_NAVEGADOR") or ""


def abrir_carpeta(ruta):
    try:
        os.makedirs(ruta, exist_ok=True)
        if os.name == "nt":
            os.startfile(ruta)  # noqa: S606
        elif sys.platform == "darwin":
            subprocess.Popen(["open", ruta])
        else:
            subprocess.Popen(["xdg-open", ruta])
        return fg("ver") + "✓" + R() + fg("tx2") + " Abrí la carpeta: " + ruta + R()
    except Exception as e:  # noqa: BLE001
        return fg("roj") + "No pude abrir la carpeta: %s" % e + R()


# ================================================================== datos vivos
ARCHIVO_ESTADO = ".screener.json"


def cotizacion_terminal(q):
    """Una cotización de la memoria en vivo (mapa.Vivo) en la forma del screener: {p, prev, moneda, hora «HH:MM» local}.
    La moneda ya viene en unidades (GBp → GBP) y el previo es el cierre anterior."""
    hora = ""
    try:
        if ok(q.get("hora_ts")):
            hora = datetime.datetime.fromtimestamp(q["hora_ts"]).strftime("%H:%M")
        elif q.get("hora"):
            hora = datetime.datetime.fromisoformat(str(q["hora"])).astimezone().strftime("%H:%M")
    except (ValueError, TypeError, OSError, OverflowError):
        hora = ""
    out = {"p": q.get("precio"), "prev": q.get("previo"), "moneda": q.get("moneda") or "", "hora": hora}
    if q.get("ticker_usado"):
        out["usado"] = q["ticker_usado"]
    return out


def texto_ritmo(seg):
    """«cada 5 s», «cada 1 min»… según el ritmo real de los precios; antes de la primera vuelta, el de siempre."""
    if not ok(seg) or seg <= 0:
        return "cada 5 s con la bolsa abierta (1 min antes y después, 5 min cerrada)"
    return "cada %d s" % seg if seg < 60 else "cada %d min" % max(1, int(round(seg / 60.0)))


def importa(viejo, nuevo):
    """¿Este cambio de estado merece una alerta?"""
    if not viejo or viejo == nuevo or nuevo == "espera":
        return False
    return nuevo == "compra" or viejo == "compra" or (viejo in V4 and nuevo in V4)


class Datos:
    """Biblioteca + valuación de cada empresa + precios y alertas en segundo plano (todo con candado)."""

    def __init__(self, bib, hilos=True):
        self.bib = bib
        self.lock = threading.RLock()
        self.empresas = []  # [{id, ticker, nombre, carpeta, e, V, ctx, aviso}]
        self.precio = {}    # ticker → {p, prev, moneda, hora}
        self.mercados = {}  # índice → {p, prev}
        self.fx = {}        # tickerFX → tasa
        self.hist = {}      # ticker → [cierres]
        self.red = {"SEC": None, "YAHOO": None}
        self.ias = []
        self.sucio = True
        self.campana = False
        self.huella = None
        self.vuelta = ""    # hora de la última vuelta de precios
        self.aviso_pend = ""  # un aviso para la pantalla (p. ej., «arreglé el conector de Codex»)
        self.ias_bib = []
        self.ruta_estado = os.path.join(bib.raiz, ARCHIVO_ESTADO)
        g = self._leer_estado()
        self.prefs = g.get("prefs") if isinstance(g.get("prefs"), dict) else {}
        poner_banda(self.prefs.get("banda"))
        self.ult = g.get("estados") if isinstance(g.get("estados"), dict) else {}
        self.alertas = [a for a in (g.get("alertas") or []) if isinstance(a, dict)] if isinstance(g.get("alertas"), list) else []
        self._vistos = set()
        self.vivo = MAPA.Vivo(mw.PRECIOS)  # la misma memoria en vivo que el mapa del navegador (pulso por lotes)
        self.ritmo = None                  # cada cuántos segundos se revisan los precios ahora (lo dice la pantalla)
        self._despertar = threading.Event()
        self.cargar()
        if hilos:
            for f in (self._bucle_precios, self._revisar_red, self._vigilar):
                threading.Thread(target=f, daemon=True).start()

    # ----- estado guardado (veredictos de tu última visita, alertas y preferencias)
    def _leer_estado(self):
        try:
            with open(self.ruta_estado, encoding="utf-8") as f:
                g = json.load(f)
            return g if isinstance(g, dict) else {}
        except (OSError, ValueError):
            return {}

    def guardar(self):
        with self.lock:
            dat = {"version": 1, "prefs": dict(self.prefs), "estados": dict(self.ult), "alertas": list(self.alertas[-200:])}
        try:
            os.makedirs(self.bib.raiz, exist_ok=True)
            tmp = self.ruta_estado + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(dat, f, ensure_ascii=False, indent=1)
            os.replace(tmp, self.ruta_estado)
        except OSError:
            pass

    def guardar_prefs(self, **kw):
        with self.lock:
            self.prefs.update(kw)
        self.guardar()

    def marcar_vistas(self):
        with self.lock:
            nuevas = [a for a in self.alertas if not a.get("visto")]
            for a in nuevas:
                a["visto"] = True
        if nuevas:
            self.guardar()

    def sin_ver(self):
        with self.lock:
            return sum(1 for a in self.alertas if not a.get("visto"))

    # ----- biblioteca
    def _huella(self):
        try:
            return tuple(sorted((ruta, os.stat(ruta).st_mtime_ns) for _, ruta in self.bib._archivos()))
        except Exception:  # noqa: BLE001
            return None

    def cargar(self):
        try:
            lista = self.bib.listar()["analisis"]
        except Exception:  # noqa: BLE001
            lista = []
        huella = self._huella()
        out = []
        for a in lista:
            try:
                _, e = self.bib.leer(a["id"], solo_id=True)
            except Exception:  # noqa: BLE001
                continue
            try:
                V, ctx, aviso = self._valorar(e)
            except Exception:  # noqa: BLE001
                V, ctx, aviso = None, VAL.contexto(e), "No pude calcular la valuación."
            out.append({"id": a["id"], "ticker": a.get("ticker") or "", "nombre": a.get("nombre") or "", "carpeta": a.get("carpeta") or "",
                        "e": e, "V": V, "ctx": ctx, "aviso": aviso, "tuya": valuada_por_ti(e)})
        out.sort(key=lambda x: (x["carpeta"].lower(), x["ticker"]))
        with self.lock:
            self.empresas = out
            self.huella = huella
            cambio = self._evaluar_todo()
            self.sucio = True
        if cambio:
            self.guardar()
        try:
            self.ias = mw.ias_conectadas()
        except Exception:  # noqa: BLE001
            self.ias = []
        self.leer_ias()
        if getattr(self, "_despertar", None) is not None:
            self._despertar.set()          # empresas nuevas: que el bucle de precios las pida ya

    def leer_ias(self):
        """Qué IA están conectadas y qué biblioteca usa cada una (para Configuración)."""
        try:
            self.ias_bib = mw._hermano("instalador").bibliotecas_de_ias()
        except Exception:  # noqa: BLE001
            self.ias_bib = []

    # ----- veredictos y alertas
    def _evaluar(self, x):
        f = fila(x, self.precio.get(x["ctx"]["ticker"]))
        est, i = f["est"], x["id"]
        if est == "espera":
            return False
        viejo = self.ult.get(i)
        primera = i not in self._vistos
        self._vistos.add(i)
        if importa(viejo, est):
            self._alerta(x, viejo, est, f, ausente=primera)
        if viejo != est:
            self.ult[i] = est
            return True
        return False

    def _evaluar_todo(self, ticker=None):
        cambio = False
        for x in self.empresas:
            if ticker is None or x["ctx"]["ticker"] == ticker:
                cambio = self._evaluar(x) or cambio
        return cambio

    def _alerta(self, x, de, a, f, ausente=False):
        ahora = datetime.datetime.now()
        for v in reversed(self.alertas[-30:]):
            if v.get("id") == x["id"] and v.get("de") == de and v.get("a") == a:
                try:
                    if (ahora - datetime.datetime.strptime(v["t"], "%Y-%m-%dT%H:%M")).total_seconds() < 3600:
                        return  # el precio va y viene alrededor de un límite: no repetir en la misma hora
                except (KeyError, ValueError):
                    pass
                break
        self.alertas.append({"t": ahora.strftime("%Y-%m-%dT%H:%M"), "id": x["id"], "ticker": x["ticker"], "de": de, "a": a,
                             "p": f["p"], "iv": f["iv"], "sm": f["sm"], "moneda": f["moneda"], "ausente": ausente, "visto": False})
        self.alertas = self.alertas[-200:]
        if a == "compra":
            self.campana = True
        self.sucio = True

    def reaprender(self):
        """Toma los veredictos de ahora como punto de partida, sin alertas (al cambiar el rango de precio justo)."""
        with self.lock:
            for x in self.empresas:
                f = fila(x, self.precio.get(x["ctx"]["ticker"]))
                if f["est"] != "espera":
                    self.ult[x["id"]] = f["est"]
            self.sucio = True
        self.guardar()

    # ----- precios
    def _valorar(self, e, cot=None):  # precios v17
        """Valúa en la moneda en que de verdad cotiza: la de la cotización que ya llegó manda sobre la supuesta."""
        if cot is None:
            ctx = VAL.contexto(e)
            q = self.precio.get(ctx["ticker"]) or {}
            cot = {"ticker": ctx["ticker"], "moneda": q["moneda"]} if q.get("moneda") else None
        ctx = VAL.contexto(e, cot)
        return VAL.valorar(e, self.fx.get(ctx.get("tickerFX") or ""), cot)

    def _ajustar_moneda(self, t, q):
        """La acción cotiza en otra moneda que la supuesta: se recalcula con esa. Devuelve el par de monedas a pedir."""
        fx = None
        if not q.get("moneda"):
            return fx
        cot = {"ticker": t, "moneda": q["moneda"]}
        with self.lock:
            for x in self.empresas:
                if x["ctx"]["ticker"] == t and x["ctx"]["moneda"] != q["moneda"]:
                    try:
                        x["cot"] = cot
                        x["V"], x["ctx"], x["aviso"] = self._valorar(x["e"], cot)
                        fx = x["ctx"].get("tickerFX") or fx
                    except Exception:  # noqa: BLE001
                        pass
        return fx

    def poner_precio(self, t, q):
        """Guarda una cotización y revisa si cambió algún veredicto (también la usan las pruebas)."""
        with self.lock:
            self.precio[t] = q
            cambio = self._evaluar_todo(t)
            self.sucio = True
        if cambio:
            self.guardar()

    def _vuelta_precios(self, espera=15.0):
        """Una vuelta de precios con la memoria en vivo (la misma del mapa del navegador): encarga lo que falte, aplica
        lo que ya llegó y devuelve en cuántos segundos volver: 5 s con la bolsa abierta (el pulso trae todo junto),
        60 s antes y después de la sesión y hasta 5 min con todo cerrado."""
        v = self.vivo
        with self.lock:
            pedidos = list(dict.fromkeys((x["ctx"]["ticker"], x["ctx"].get("tickerFX"), x["nombre"], x["ctx"].get("monedaEstados"))
                                         for x in self.empresas if x["ctx"]["ticker"]))
            ya_fx = set(self.fx)
        tickers = list(dict.fromkeys(t for t, _, _, _ in pedidos))
        pistas = {str(t).upper(): {"nombre": n or None, "moneda": m or None} for t, _, n, m in pedidos}
        extra = [s for _, s in INDICES] + sorted({fx for _, fx, _, _ in pedidos if fx} | ya_fx)
        v.mirar(tickers, extra)               # la franja de mercados y los tipos de cambio van en el mismo pulso
        v.pedir(tickers + extra, pistas)      # el ticker que no cotiza tal cual se busca solo (KOFUBL → KOFUBL.MX)
        v.esperar(espera)
        for _, sym in INDICES:
            q = v.cot(sym)
            if q:
                with self.lock:
                    self.mercados[sym] = cotizacion_terminal(q)
                    self.sucio = True
        nuevas = []
        for t, _, _, _ in pedidos:
            q = v.cot(t)
            if not q:
                if v.error(t):
                    with self.lock:
                        self.precio.setdefault(t, {"p": None, "prev": None, "moneda": "", "hora": "", "error": True})
                continue
            nueva = cotizacion_terminal(q)
            with self.lock:
                vieja = self.precio.get(t)
            if vieja and not vieja.get("error") and all(vieja.get(k) == nueva.get(k) for k in ("p", "prev", "moneda", "hora")):
                continue
            self._ajustar_moneda(t, nueva)    # cotiza en otra moneda que la supuesta: se valúa con esa
            nuevas.append((t, nueva))
        # tipos de cambio que hacen falta para valuar (una vez por sesión, como siempre)
        with self.lock:
            faltan = {x["ctx"].get("tickerFX") for x in self.empresas if x["ctx"].get("tickerFX")} - set(self.fx)
        nuevo_fx = False
        for fx in sorted(faltan):
            f = v.cot(fx)
            if f and ok(f.get("precio")) and f["precio"] > 0:
                with self.lock:
                    self.fx[fx] = f["precio"]
                    self._revalorar(fx)
                nuevo_fx = True
            else:
                v.pedir([fx])
        with self.lock:
            sin_fx = {x["ctx"]["ticker"] for x in self.empresas
                      if x["ctx"].get("tickerFX") and x["ctx"]["tickerFX"] not in self.fx and not v.error(x["ctx"]["tickerFX"])}
        for t, nueva in nuevas:
            if t not in sin_fx:               # sin su tipo de cambio todavía no se opina (llega en la siguiente vuelta)
                self.poner_precio(t, nueva)
        if nuevo_fx:
            with self.lock:
                cambio = self._evaluar_todo()
            if cambio:
                self.guardar()
        self.vuelta = datetime.datetime.now().strftime("%H:%M:%S")
        self.ritmo = v.siguiente()
        self.sucio = True
        return self.ritmo

    def _bucle_precios(self):
        while True:
            try:
                espera = float(self._vuelta_precios())
            except Exception:  # noqa: BLE001 — el bucle de precios nunca se cae
                espera = 60.0
            espera = max(1.0, min(300.0, espera))
            t0, ver = time.time(), self.vivo.version()
            self._despertar.clear()
            # se duerme lo que diga el ritmo, pero si el pulso trae precios nuevos se aplican ya (sin esperar la vuelta)
            while not self._despertar.wait(0.25):
                ya = time.time() - t0
                if ya >= espera or (ya >= 1.0 and self.vivo.version() != ver):
                    break

    def _revalorar(self, fx):
        for x in self.empresas:
            if x["ctx"].get("tickerFX") == fx:
                x["V"], x["ctx"], x["aviso"] = self._valorar(x["e"], x.get("cot"))
        self.sucio = True

    def _vigilar(self):
        """Si la app, una IA o mw.py cambian un análisis, el screener lo vuelve a leer solo."""
        while True:
            time.sleep(4)
            h = self._huella()
            if h is not None and h != self.huella:
                try:
                    self.cargar()
                except Exception:  # noqa: BLE001
                    pass

    def _revisar_red(self):
        import urllib.request
        for k, url in (("SEC", "https://data.sec.gov/"), ("YAHOO", "https://query1.finance.yahoo.com/")):
            try:
                urllib.request.urlopen(urllib.request.Request(url, method="HEAD", headers={"User-Agent": mw.SEC_UA}), timeout=4).close()
                v = True
            except Exception as e:  # noqa: BLE001
                v = getattr(e, "code", None) is not None
            with self.lock:
                self.red[k] = v
                self.sucio = True

    def historico(self, t):
        with self.lock:
            if t in self.hist:
                return self.hist[t]
            self.hist[t] = None  # pedido en curso

        def bajar():
            try:
                h = [x["c"] for x in mw.PRECIOS.historico(t, "1y")]
            except Exception:  # noqa: BLE001
                h = []
            with self.lock:
                self.hist[t] = h
                self.sucio = True
        threading.Thread(target=bajar, daemon=True).start()
        return None


# ================================================================== dibujo
ORDENES = [("carpeta", "Carpeta"), ("estado", "Estado"), ("potencial", "Potencial"), ("dia", "Día"), ("ticker", "Ticker")]
DIVIDIR = 118  # desde este ancho, screener y empresa lado a lado
MENU = [("app", "Abrir Meisterwerk en el navegador", "la app completa para valuar"),
        ("screener", "Screener", "tus empresas, su veredicto y precio"),
        ("agregar", "Agregar una empresa", "por ticker: SEC, ESEF o Yahoo"),
        ("compartir", "Compartir análisis", "un .mwk para mandar a un amigo"),
        ("ia", "Conectar mi IA", "Claude, Codex, Cursor, Gemini…"),
        ("config", "Configuración", "navegador, alertas, actualizar…"),
        ("salir", "Salir", "tus análisis ya están guardados")]
SECCIONES = [("ANALIZAR", ("app", "screener")), ("TUS EMPRESAS", ("agregar", "compartir")), ("SISTEMA", ("ia", "config", "salir"))]
INDICES = [("S&P 500", "^GSPC"), ("NASDAQ", "^IXIC"), ("DOW", "^DJI"), ("IPC", "^MXX"), ("USD/MXN", "MXN=X"),
           ("EUR/USD", "EURUSD=X"), ("ORO", "GC=F")]


def tecla_chip(t):
    """Una tecla como las amarillas de una terminal."""
    return bg("ama") + fg("bg") + B + " " + t + " " + R()
CORTO = {"todas": "Todas", "compra": "Compra", "sub": "Sub", "justa": "Justo", "sobre": "Sobre", "sinv": "Sin valuar",
         "rev": "Revisar", "espera": "Sin precio"}


def columnas(ancho):
    """Anchos del screener: lo fijo siempre; empresa, valor y precio de compra si caben."""
    c = {"mk": 1, "tic": 9, "emp": 0, "pre": 10, "dia": 7, "iv": 0, "com": 0, "riel": 14, "est": 13, "pot": 7}
    for k in ("riel", "dia", "pot"):  # ventana angosta: primero se va el riel, luego el día y el potencial
        if sum(c.values()) <= ancho:
            break
        c[k] = 0
    libre = ancho - sum(c.values())
    if libre >= 30:
        c["iv"] = 10
        libre -= 10
    if libre >= 34:
        c["com"] = 10
        libre -= 10
    if libre >= 11:  # un nombre de menos de 10 letras no ayuda: mejor sin columna
        c["emp"] = min(22, libre)
        libre -= c["emp"]
    if libre > 0:
        c["riel"] += min(8, libre)
    return c


class Bloque:
    """Filas de un panel y sus zonas clicables (fila, x0, x1, acción), relativas al panel."""

    def __init__(self):
        self.filas, self.zonas = [], []

    def add(self, s, zonas=()):
        for z in zonas:
            self.zonas.append((len(self.filas),) + tuple(z))
        self.filas.append(s)


class Pantalla:
    def __init__(self, datos):
        self.d = datos
        self.sel_id = None
        self.cmd = ""
        self.msg = ""
        self.msg_hasta = 0
        self.vista = "menu"  # menu · config · monitor · empresa (terminal angosta) · ayuda · alertas
        self.antes = "monitor"  # a dónde regresa Esc desde ayuda o alertas
        self.menu_sel, self.cfg_sel = 0, 0
        pr = datos.prefs
        self.orden = pr.get("orden") if pr.get("orden") in dict(ORDENES) else "carpeta"
        self.filtro = pr.get("filtro") if pr.get("filtro") in (["todas"] + list(EST)) else "todas"
        self.desp, self.desp_al = 0, 0
        self.seguir = True
        self.zonas = []
        self.area = None
        self.W, self.H = 120, 36

    # ---------- lista, selección, orden y filtro
    def lista(self):
        with self.d.lock:
            emps = list(self.d.empresas)
            precios = dict(self.d.precio)
        todas = [(x, fila(x, precios.get(x["ctx"]["ticker"]))) for x in emps]
        vis_ = [t for t in todas if self.filtro == "todas" or t[1]["est"] == self.filtro]
        o = self.orden
        sin = lambda v: (0, -v) if ok(v) else (1, 0)
        if o == "estado":
            vis_.sort(key=lambda t: (ORDEN_EST[t[1]["est"]],) + sin(t[1]["pot"]))
        elif o == "potencial":
            vis_.sort(key=lambda t: sin(t[1]["pot"]))
        elif o == "dia":
            vis_.sort(key=lambda t: sin(t[1]["dia"]))
        elif o == "ticker":
            vis_.sort(key=lambda t: t[0]["ticker"])
        return vis_, todas

    def elegida(self):
        vis_, todas = self.lista()
        for x, f in vis_:
            if x["id"] == self.sel_id:
                return x, f
        if vis_:
            self.sel_id = vis_[0][0]["id"]
            return vis_[0]
        return next(((x, f) for x, f in todas if x["id"] == self.sel_id), None)

    def mover(self, delta, envolver_=False):
        vis_, _ = self.lista()
        ids = [x["id"] for x, _ in vis_]
        if not ids:
            return
        i = ids.index(self.sel_id) if self.sel_id in ids else 0
        j = (i + delta) % len(ids) if envolver_ else max(0, min(len(ids) - 1, i + delta))
        self.sel_id = ids[j]
        self.seguir = True

    def conteo(self):
        _, todas = self.lista()
        c = {k: 0 for k in EST}
        for _, f in todas:
            c[f["est"]] += 1
        return c, len(todas)

    def poner_filtro(self, k):
        self.filtro = k if k in (["todas"] + list(EST)) else "todas"
        self.desp, self.seguir = 0, True
        self.d.guardar_prefs(filtro=self.filtro)

    def cambiar_filtro(self):
        c, _ = self.conteo()
        ops = ["todas"] + [k for k in EST if c[k]]
        i = ops.index(self.filtro) if self.filtro in ops else 0
        self.poner_filtro(ops[(i + 1) % len(ops)])
        self.aviso(fg("tx2") + "Filtro: " + fg("ama") + B + ("Todas" if self.filtro == "todas" else EST[self.filtro][2]) + R(), 3)

    def cambiar_orden(self, k=None):
        claves = [o for o, _ in ORDENES]
        if k is None:
            k = claves[(claves.index(self.orden) + 1) % len(claves)] if self.orden in claves else "carpeta"
        self.orden = k if k in claves else "carpeta"
        self.desp, self.seguir = 0, True
        self.d.guardar_prefs(orden=self.orden)
        self.aviso(fg("tx2") + "Orden: " + fg("ama") + B + dict(ORDENES)[self.orden] + R(), 3)

    def abrir_alertas(self):
        if self.vista == "alertas":
            self.vista = self.antes
        else:
            self.antes = self.vista if self.vista in ("monitor", "empresa") else "monitor"
            self.vista = "alertas"
        self.desp_al = 0
        if self.vista == "alertas":
            self.d.marcar_vistas()

    def zona(self, x, y):
        for zy, x0, x1, acc in reversed(self.zonas):
            if zy == y and x0 <= x < x1:
                return acc
        return None

    # ---------- barras de arriba
    def barra_superior(self, W, inicio=False):
        menu = bg("barra2") + fg("ama") + B + " ‹ Inicio " + R()
        marca = bg("lat") + fg("bg") + B + (" MEISTERWERK " if W >= 76 else " MW ") + R()
        cmd = " " + fg("amb") + B + "›" + R() + " " + fg("ama") + B + self.cmd + R() + bg("ama") + " " + R()
        hint = fg("mu") + "  escribe un ticker y Enter" + R() if not self.cmd else ""
        app = bg("ama") + fg("bg") + B + (" ↗ Meisterwerk en el navegador " if W >= 110 else " ↗ Navegador ") + R()
        ahora = datetime.datetime.now()
        dias = ["LUN", "MAR", "MIÉ", "JUE", "VIE", "SÁB", "DOM"]
        meses = ["ENE", "FEB", "MAR", "ABR", "MAY", "JUN", "JUL", "AGO", "SEP", "OCT", "NOV", "DIC"]
        reloj = "%s %02d %s %s" % (dias[ahora.weekday()], ahora.day, meses[ahora.month - 1], ahora.strftime("%H:%M:%S"))

        def luz(n, v):
            c = "ver" if v else "roj" if v is False else "avi"
            return fg(c) + "●" + R() + fg("tx2") + n + R()
        estado = "  ".join([luz("SEC", self.d.red["SEC"]), luz("YAHOO", self.d.red["YAHOO"]),
                            luz("IA", bool(self.d.ias) or None)])
        if inicio:  # en Inicio el botón grande del menú ya abre la app
            partes = [fg("tx2") + reloj + R()] if W >= 70 else []
            partes += [estado] if W >= 96 else []
        else:
            partes = [app] + ([fg("tx2") + reloj + R()] if W >= 128 else [fg("tx2") + ahora.strftime("%H:%M") + R()] if W >= 88 else [])
            partes += [estado] if W >= 150 else []
        derecha = "   ".join(partes) + " "
        izq = (" " if inicio else menu + " ") + marca + cmd
        if vis(izq) + vis(hint) + vis(derecha) < W:
            izq += hint
        x_app = max(vis(izq) + 1, W - vis(derecha))
        zon = [] if inicio else [(0, vis(menu), ("ir_menu",)), (x_app, x_app + vis(app), ("app",))]
        return izq + " " * max(1, W - vis(izq) - vis(derecha)) + derecha, zon

    def barra_chips(self, W, inicio=False):
        c, total = self.conteo()
        segs = [("todas", "Todas", total)] + [(k, EST[k][2], c[k]) for k in ("compra", "sub", "justa", "sobre", "sinv")]
        segs += [(k, EST[k][2], c[k]) for k in ("rev", "espera") if c[k]]
        s, x, zon = " ", 1, []
        corto = W < 104
        for k, et, n in segs:
            et = CORTO[k] if corto else et
            if self.filtro == k:
                seg = bg("lat") + fg("bg") + B + " %s %d " % (et, n) + R()
            elif k == "compra" and n:
                seg = bg("ver") + fg("bg") + B + " ● %s %d " % (et, n) + R()
            else:
                col = EST[k][1] if k in EST else "tx2"
                seg = bg("barra2") + fg(col) + " " + et + " " + fg("tx") + B + str(n) + RESET + bg("barra2") + " " + R()
            w = vis(seg)
            if x + w > W - 16:
                break
            zon.append((x, x + w, ("filtro_ir" if inicio else "filtro", k)))
            s += seg + " "
            x += w + 1
        if inicio:
            return s, zon
        o = (fg("mu") + "ORDEN " + R() if W >= 90 else "") + bg("barra2") + fg("ama") + B + " " + dict(ORDENES)[self.orden] + " ▾ " + R() + " "
        hueco = max(1, W - x - vis(o))
        zon.append((x + hueco, x + hueco + vis(o), ("orden", None)))
        return s + " " * hueco + o, zon

    def barra_alerta(self, W):
        with self.d.lock:
            al = list(self.d.alertas)
        if not al:
            return (" " + fg("mu") + "◇ Sin alertas. Te aviso aquí, con un sonido, cuando una empresa entre en zona de compra." + R(),
                    [(0, W, ("alertas",))])
        a = al[-1]
        n = sum(1 for v in al if not v.get("visto"))
        cuando = fg("mu") + "  " + hora_corta(a.get("t")) + (" · desde tu última visita" if a.get("ausente") else "") + R()
        tic = a.get("ticker") or "?"
        if a.get("a") == "compra":
            s = (" " + bg("ver") + fg("bg") + B + " ● %s ENTRÓ EN ZONA DE COMPRA " % tic + R() + "  " + fg("tx") + "precio " + B +
                 num(a.get("p")) + R() + fg("tx2") + " ≤ compra " + fg("ver") + B + num(a.get("sm")) + R() + fg("tx2") +
                 " · valor " + num(a.get("iv")) + R() + cuando)
        elif a.get("de") == "compra":
            s = (" " + fg("avi") + B + "◆ %s salió de la zona de compra" % tic + R() + fg("tx2") + " · ahora " + R() +
                 chip(a.get("a") if a.get("a") in EST else "espera") + fg("tx2") + "precio " + num(a.get("p")) + R() + cuando)
        else:
            de, en = (a.get("de") if a.get("de") in EST else "espera"), (a.get("a") if a.get("a") in EST else "espera")
            s = (" " + fg("tx") + B + "◆ " + tic + R() + fg("tx2") + "  pasó de " + R() + fg(EST[de][1]) + EST[de][0] + R() +
                 fg("tx2") + " a " + R() + fg(EST[en][1]) + B + EST[en][0] + R() + fg("tx2") + "  · precio " + num(a.get("p")) + R() + cuando)
        mas = fg("mu") + ("   %d sin ver · clic o F4" % n if n else "   clic o F4 para ver todas") + R()
        return s + mas, [(0, W, ("alertas",))]

    def titulo(self, txt, W, der_txt="", volver=False):
        zon = []
        s = ""
        if volver:
            btn = bg("ama") + fg("bg") + B + " ‹ Volver " + R("barra2")
            zon.append((0, vis(btn), ("volver",)))
            s = btn
        s += bg("barra2") + fg("amb") + B + " " + txt.upper() + " " + R("barra2")
        d = bg("barra2") + fg("mu") + der_txt + " " + R("barra2") if der_txt else ""
        return s + bg("barra2") + " " * max(0, W - vis(s) - vis(d)) + d + R(), zon

    # ---------- screener
    def cabecera(self, c, marcar=True):
        cols = [("tic", "TICKER", "ticker", "l"), ("emp", "EMPRESA", "carpeta", "l"), ("pre", "PRECIO", None, "r"),
                ("dia", "DÍA", "dia", "r"), ("iv", "VALOR", "potencial", "r"), ("com", "COMPRA≤", "potencial", "r"),
                ("riel", "VALUACIÓN", "estado", "riel"), ("est", "ESTADO", "estado", "est"), ("pot", "POTENC.", "potencial", "r")]
        s, x, zon = " ", 1, []
        for k, t, o, al in cols:
            w = c[k]
            if not w:
                continue
            act = marcar and o is not None and o == self.orden
            txt = t + ("▾" if act else "")
            if al == "l":
                cel = txt.ljust(w)
            elif al == "riel":
                cel = "  " + txt[: max(0, w - 2)].ljust(w - 2)
            elif al == "est":
                cel = " " + txt.ljust(w - 1)
            else:
                cel = txt.rjust(w)
            s += (fg("ama") + B if act else fg("mu")) + cel + R()
            if o:
                zon.append((x, x + w, ("orden", o)))
            x += w
        return s, zon

    def fila_emp(self, x, f, c, es, fondo):
        s = bg(fondo) + (fg("amb") + B + "▌" if es else " ") + R(fondo)
        s += (fg("amb") if es else fg("ama")) + B + recorta(x["ticker"], c["tic"]) + R(fondo)
        if c["emp"]:
            s += fg("tx2") + recorta(x["nombre"], c["emp"]) + R(fondo)
        p = f["p"]
        s += fg("tx") + (num(p) if ok(p) else ("—" if f["error"] else "…")).rjust(c["pre"]) + R(fondo)
        if c["dia"]:
            s += color_pct(f["dia"], pct(f["dia"]).rjust(c["dia"]), fondo)
        if c["iv"]:
            s += fg("lat") + num(f["iv"]).rjust(c["iv"]) + R(fondo)
        if c["com"]:
            s += fg("ver") + (num(f["sm"]) if ok(f["iv"]) and f["iv"] > 0 else "—").rjust(c["com"]) + R(fondo)
        if c["riel"]:
            s += "  " + riel(p, f["iv"], f["sm"], c["riel"] - 2, fondo)
        s += " " + chip(f["est"], fondo, c["est"] - 1)
        if c["pot"]:
            s += color_pct(f["pot"], pct(f["pot"], dec=0).rjust(c["pot"]), fondo)
        return s

    def monitor(self, W, H, angosta=False):
        b = Bloque()
        vis_, todas = self.lista()
        ver = 8 if angosta else 0  # en terminal angosta, «Ver ›» al final de la fila elegida
        c = columnas(W - ver)
        if vis_ and self.sel_id not in [x["id"] for x, _ in vis_]:
            self.sel_id = vis_[0][0]["id"]
        items = []
        if self.orden == "carpeta":
            grupos = {}
            for x, f in vis_:
                grupos.setdefault(x["carpeta"], []).append(f["est"])
            actual = None
            for x, f in vis_:
                if x["carpeta"] != actual or not items:
                    actual = x["carpeta"]
                    items.append(("grupo", actual, grupos[actual]))
                items.append(("emp", x, f))
        else:
            items = [("emp", x, f) for x, f in vis_]
        alto = max(1, H - 2)
        pos = next((k for k, it in enumerate(items) if it[0] == "emp" and it[1]["id"] == self.sel_id), 0)
        if self.seguir:
            if pos < self.desp:
                self.desp = pos - 1 if pos and items[pos - 1][0] == "grupo" else pos
            elif pos >= self.desp + alto:
                self.desp = pos - alto + 1
            self.seguir = False
        self.desp = max(0, min(self.desp, len(items) - alto))
        der = ("%d empresa%s" % (len(todas), "" if len(todas) == 1 else "s")) if len(vis_) == len(todas) else "%d de %d" % (len(vis_), len(todas))
        if len(items) > alto:
            der += " · ▲▼ %d–%d" % (self.desp + 1, min(len(items), self.desp + alto))
        if self.d.vuelta:
            der += " · precios %s" % self.d.vuelta[:5]
        b.add(*self.titulo("Screener", W, der))
        b.add(*self.cabecera(c))
        if not todas:
            b.add("")
            b.add("  " + fg("tx") + "Todavía no tienes empresas." + R())
            b.add("  " + fg("tx2") + "Escribe un ticker arriba (AAPL, NESN.SW, 7203.T) y Enter, o «Agregar una empresa» en el menú." + R())
            b.add("  " + fg("mu") + "Meisterwerk trae sus estados financieros solo (SEC, ESEF o Yahoo)." + R())
            return b
        if not vis_:
            b.add("")
            b.add("  " + fg("tx2") + "Ninguna empresa está en «%s» ahora." % EST.get(self.filtro, ("", "", self.filtro))[2] + R())
            b.add("  " + bg("barra2") + fg("ama") + B + " Ver todas " + R() + fg("mu") + "  (o Tab para cambiar el filtro)" + R(),
                  [(2, 13, ("filtro", "todas"))])
            return b
        for k, it in enumerate(items[self.desp:self.desp + alto]):
            if it[0] == "grupo":
                _, car, ests = it
                extra = ""
                if ests.count("compra"):
                    extra += "  " + fg("ver") + B + "● %d en compra" % ests.count("compra") + R()
                if ests.count("sub"):
                    extra += "  " + fg("ver") + "%d subvaluadas" % ests.count("sub") + R()
                b.add(" " + fg("lat") + B + "▸ " + (car or "Sin carpeta").upper() + R() + fg("mu") + "  %d" % len(ests) + R() + extra)
                continue
            _, x, f = it
            es = x["id"] == self.sel_id
            fondo = "sel" if es else ("barra" if (self.desp + k) % 2 else "bg")
            fila_s = self.fila_emp(x, f, c, es, fondo)
            if ver and es:
                boton = bg("ama") + fg("bg") + B + " Ver › " + R()
                b.add(corta(fila_s, W - ver, fondo) + bg(fondo) + " " + boton,
                      [(0, W - ver, ("sel", x["id"])), (W - ver + 1, W, ("ver", x["id"]))])
            else:
                b.add(fila_s, [(0, W, ("sel", x["id"]))])
        return b

    # ---------- página de empresa
    def empresa(self, W, H, volver=False):
        b = Bloque()
        sel = self.elegida()
        if not sel:
            b.add(*self.titulo("Empresa", W, volver=volver))
            b.add("")
            b.add("  " + fg("tx2") + "Aquí verás la empresa que elijas: su veredicto, gráfica, escenarios y fundamentales." + R())
            return b
        x, f = sel
        e, ctx = x["e"], x["ctx"]
        S = {}
        tit = self.titulo("%s  ·  %s" % (x["ticker"], x["nombre"]), W, (x["carpeta"] or "").upper(), volver=volver)
        p, dia = f["p"], f["dia"]
        flecha = ((fg("ver") + "▲" if dia >= 0 else fg("roj") + "▼") + R()) if ok(dia) else ""
        lp = (" " + fg("tx") + B + num(p) + R() + " " + fg("mu") + (f["moneda"] or "") + R() + "  " + flecha + " " +
              color_pct(dia, ("%+.2f  (%s)" % (p - f["prev"], pct(dia))) if ok(dia) else "—") + "   " +
              fg("mu") + ("%s · %s" % (f["hora"], ctx["ticker"]) if ok(p) else ("sin precio de Yahoo" if f["error"] else "buscando precio…")) + R())
        S["cab"] = [tit, (lp, ())]
        S["ver"] = self.bloque_veredicto(f, W)
        S["ind"] = [(self.indicadores(e, p, f["iv"], f["sm"], ctx, f["moneda_q"]), ())]
        S["val"] = self.bloque_valuacion(x, f, W)
        S["fun"] = self.bloque_fundamentales(e, W)
        S["cal"] = self.bloque_calif(e, W)
        S["fte"] = [(self.linea_fuente(e, W), ())]
        bot = self.botones_empresa(W, x["ticker"])
        disponible = H - 1
        usados, incl = 0, set()
        for k in ("cab", "ver", "ind", "graf", "fte", "val", "fun", "cal"):
            n = 5 if k == "graf" else len(S[k])  # gráfica: 4 filas como mínimo + la leyenda
            if n and usados + n <= disponible:
                incl.add(k)
                usados += n
        if "graf" in incl:
            S["graf"] = self.bloque_grafica(x, f, W, min(12, 4 + disponible - usados))
        for k in ("cab", "ver", "ind", "graf", "val", "fun", "cal", "fte"):
            if k in incl:
                for s, z in S[k]:
                    b.add(s, z)
        while len(b.filas) < H - 1:
            b.add("")
        b.add(*bot)
        return b

    def bloque_veredicto(self, f, W):
        est = f["est"]
        cb = FONDO_EST.get(est)
        ch = (bg(cb) + fg("bg") if cb else bg("barra2") + fg("tx2")) + B + " " + EST[est][0] + " " + R()
        sangria = vis(ch) + 3
        lineas = envolver(frase(f), max(20, W - sangria - 1))[:2]
        out = [(" " + ch + "  " + fg("tx") + lineas[0] + R(), ())]
        for l in lineas[1:]:
            out.append((" " * sangria + fg("tx") + l + R(), ()))
        for l in riel_grande(f, W - 2):
            out.append((" " + l, ()))
        return out

    def indicadores(self, e, p, iv, sm, ctx, qmon=None):
        """CAP · P/U · P/FCF con el precio en vivo (en la moneda de los estados) + valor y precio de compra."""
        try:
            anios, c = VAL.base(e)
        except Exception:  # noqa: BLE001
            return ""
        esc = e.get("escala") or 1
        u = lambda k: next((c[k][i] for i in range(len(anios) - 1, -1, -1) if ok(c[k][i]) and c[k][i]), None)
        acc, ni, fcf = u("shares"), u("ni"), u("fcf")
        p_est = p
        if ctx.get("adr") or (qmon and qmon.upper() != str(e.get("moneda") or "").upper()):
            p_est = None  # otra moneda: no mezclamos
        cap = p_est * acc if ok(p_est) and ok(acc) else None
        pu = VAL.div(cap, ni * esc) if ok(ni) and ok(cap) else None
        pf = VAL.div(cap, fcf * esc) if ok(fcf) and ok(cap) else None
        par = lambda n, v, col="tx": fg("mu") + n + " " + R() + fg(col) + B + v + R()
        return " " + "   ".join([par("CAP", compacto(cap)), par("P/U", num(pu, 1) + "x" if ok(pu) and pu > 0 else "—"),
                                 par("P/FCF", num(pf, 1) + "x" if ok(pf) and pf > 0 else "—"), par("VALOR", num(iv), "lat")])

    def bloque_grafica(self, x, f, W, alto):
        ctx = x["ctx"]
        h = self.d.historico(ctx["ticker"]) if ctx["ticker"] else []
        out = []
        g = grafica(h, W - 1, alto, f["iv"], f["sm"]) if h else None
        if h is None:
            out += [(" " + fg("mu") + "cargando 1 año de precios…" + R(), ())] + [("", ())] * (alto - 1)
        elif g is None:
            out += [(" " + fg("mu") + "sin histórico de precios" + R(), ())] + [("", ())] * (alto - 1)
        else:
            out += [(" " + l, ()) for l in g]
        ley = " " + fg("mu") + "1 AÑO  " + fg("tx") + "━ precio  " + R()
        if ok(f["iv"]) and f["iv"] > 0:  # sin tu valuación no hay líneas de valor ni de compra
            ley += fg("lat") + "━ tu valor  " + fg("ver") + "━ tu compra  " + bg("fcom") + fg("ver") + " zona de compra " + R()
        out.append((ley, ()))
        return out

    def bloque_valuacion(self, x, f, W):
        V = x["V"]
        if V and not x.get("tuya", True):
            out = [self.titulo("Valuación", W, "supuestos de fábrica")]
            for l in envolver("Todavía no es tu valuación: sigue con los supuestos de fábrica, así que no te digo si está barata o cara. "
                              "Ábrela en el navegador y pon los tuyos (crecimiento, descuento, múltiplo y margen de seguridad).", W - 2):
                out.append((" " + fg("tx2") + l + R(), ()))
            return out
        sel = (V or {}).get("sel") or {}
        out = [self.titulo("Valuación", W, "%s · %s · %s años" % (sel.get("metodo", "—"), {"Free Cash Flow": "FCF", "Net Income": "Utilidad",
                                                                                           "Revenue": "Ventas"}.get(sel.get("inicial"), "—"), sel.get("periodo", "—")))]
        if not V:
            out.append((" " + fg("mu") + "Sin estados financieros todavía · «Actualizar datos» los trae" + R(), ()))
            return out
        p = f["p"]
        out.append((" " + fg("mu") + "%-11s%10s%10s%10s%11s" % ("ESCENARIO", "5 AÑOS", "10 AÑOS", "VS PRECIO", "COMPRA≤") + R(), ()))
        for esc in VAL.ESCENARIOS:
            m = V["escenarios"][esc]["metodos"].get(sel.get("metodo")) or V["escenarios"][esc]["metodos"]["Dividend"]
            actual = m["iv10"] if sel.get("periodo") == 10 else m["iv5"]
            smv = m["sm10"] if sel.get("periodo") == 10 else m["sm5"]
            vs = (actual - p) / p if ok(actual) and ok(p) and actual > 0 else None
            es = esc == sel.get("escenario")
            fondo = "sel" if es else "bg"
            lin = (bg(fondo) + (fg("amb") + "▌" if es else " ") + (fg("amb") + B if es else fg("tx2")) + "%-11s" % esc + R(fondo) +
                   fg("tx") + "%10s%10s" % (num(m["iv5"]), num(m["iv10"])) + R(fondo) + color_pct(vs, "%10s" % pct(vs, dec=0), fondo) +
                   fg("ver") + "%11s" % num(smv) + R(fondo) + (fg("mu") + "  ◂ el que usas" if es and W >= 70 else ""))
            out.append((corta(lin, W, fondo) + R(), ()))
        if x["aviso"]:
            out.append((" " + fg("avi") + "! " + x["aviso"] + R(), ()))
        return out

    def bloque_fundamentales(self, e, W):
        try:
            F = VAL.fundamentales(e)
        except Exception:  # noqa: BLE001
            return []
        if not F or not F["anios"]:
            return []
        lw = 22 if W >= 60 else 16
        nch = max(0, min(10, W - (lw + 30) - 4))
        out = [self.titulo("Fundamentales", W, "%s–%s · %s" % (F["anios"][0], F["anios"][-1], e.get("moneda") or ""))]
        out.append((" " + fg("mu") + "%-*s%11s%9s%10s   %s" % (lw, "", "ÚLTIMO", "1 AÑO", "CAGR 5A", "10 AÑOS" if nch >= 7 else "") + R(), ()))
        for r in F["filas"]:
            out.append((" " + fg("tx2") + recorta(r["nombre"], lw) + R() + fg("tx") + "%11s" % compacto(r["valor"]) + R() +
                        color_pct(r["yoy"], "%9s" % pct(r["yoy"])) + color_pct(r["cagr5"], "%10s" % pct(r["cagr5"])) + "   " +
                        chispa(r["serie"], nch), ()))
        pares = ["%s %s%s%s" % (fg("mu") + n + R(), fg("tx"), (pct(v, signo=False) if t == "%" else (num(v, 2) + "x" if ok(v) else "—")), R())
                 for n, v, t in F["razones"]]
        out.append((" " + "   ".join(pares[:3]), ()))
        out.append((" " + "   ".join(pares[3:]), ()))
        return out

    def bloque_calif(self, e, W):
        cal = e.get("calif") or {}
        pesos = e.get("pesos") or {"hist": 0.55, "ind": 0.45}
        nombres = [("Profitability", "Rentabilidad"), ("Liquidity", "Liquidez"), ("Margenes", "Márgenes"), ("Dividends", "Dividendos"),
                   ("Growth", "Crecimiento"), ("FCF & CAPEX", "FCF y CAPEX"), ("Market", "Mercado"), ("Efficiency", "Eficiencia"), ("Debt", "Deuda")]
        res = []
        for k, n in nombres:
            c = cal.get(k) or {}
            h_, i_ = c.get("hist"), c.get("ind")
            res.append((n, h_ * pesos.get("hist", 0.55) + i_ * pesos.get("ind", 0.45) if ok(h_) and ok(i_) else None))
        if not any(ok(v) for _, v in res):
            return []
        out = [self.titulo("Calificación", W, "55% histórico + 45% industria")]
        celdas = []
        for n, v in res:
            barra = "─" * 10 if not ok(v) else "█" * int(round(v)) + "░" * (10 - int(round(v)))
            col = "mu" if not ok(v) else "ver" if v >= 8 else "avi" if v >= 5 else "roj"
            celdas.append(fg("tx2") + "%-13s" % n + R() + fg(col) + barra + R() + fg("tx") + " %4s" % (num(v, 1) if ok(v) else "–") + R())
        ancho_c = 30
        por_fila = max(1, (W - 1) // (ancho_c + 2))
        for k in range(0, len(celdas), por_fila):
            out.append((" " + "  ".join(corta(c_, ancho_c) for c_ in celdas[k:k + por_fila]), ()))
        return out

    def linea_fuente(self, e, W):
        hist = [h for h in (e.get("historial") or []) if str(h.get("nota", "")).startswith("Datos")]
        try:
            val = mw.validar_analisis(e)
            vtxt = (fg("ver") + "✓ cuadra" if val["ok"] else fg("avi") + "! %d por revisar" % len(val["problemas"])) + R()
        except Exception:  # noqa: BLE001
            vtxt = ""
        fuente = hist[-1]["nota"].replace("Datos: ", "").replace("Datos (IA): ", "IA · ") if hist else "sin fuente anotada"
        return " " + fg("mu") + "FUENTE " + R() + fg("tx2") + fuente[: max(10, W - 22)] + R() + "  " + vtxt

    def botones_empresa(self, W, ticker=""):
        s, x, zon = " ", 1, []
        abrir = "↗ Abrir %s en el navegador" % ticker if ticker and W >= 40 else "↗ Abrir en el navegador"
        for k, t in (("F8", abrir), ("F5", "Actualizar datos"), ("F9", "Texto para IA de chat")):
            if k == "F8":
                seg = bg("ama") + fg("bg") + B + " " + t + " " + R()
            else:
                seg = bg("barra2") + fg("ama") + B + " " + t + " " + R()
            w = vis(seg)
            if x + w > W:
                break
            zon.append((x, x + w, ("tecla", k)))
            s += seg + "  "
            x += w + 2
        return s, zon

    # ---------- alertas y ayuda
    def vista_alertas(self, W, H):
        b = Bloque()
        with self.d.lock:
            al = list(reversed(self.d.alertas))
        b.add(*self.titulo("Alertas", W, "%d en total" % len(al), volver=True))
        for l in envolver("Te aviso cuando una empresa cambia de veredicto porque se movió su precio o tu valuación. "
                          "«Desde tu última visita» es lo que pasó con la terminal cerrada. Clic en una alerta para ir a la empresa.", W - 2):
            b.add(" " + fg("tx2") + l + R())
        b.add(" " + fg("mu") + "%-15s%-10s%-29s%12s%12s%12s" % ("CUÁNDO", "TICKER", "CAMBIO", "PRECIO", "VALOR", "COMPRA≤") + R())
        if not al:
            b.add("")
            b.add("  " + fg("tx2") + "Todavía no hay alertas. Valúa tus empresas en la app (F8) y déjame abierta: te aviso aquí." + R())
            return b
        alto = max(1, H - 3)
        self.desp_al = max(0, min(self.desp_al, len(al) - alto))
        for k, a in enumerate(al[self.desp_al:self.desp_al + alto]):
            de = a.get("de") if a.get("de") in EST else "espera"
            en = a.get("a") if a.get("a") in EST else "espera"
            fondo = "barra" if k % 2 else "bg"
            cambio = fg(EST[de][1]) + "%-12s" % EST[de][0] + R(fondo) + fg("mu") + " → " + R(fondo) + chip(en, fondo, 13)
            lin = (bg(fondo) + " " + fg("tx2") + "%-15s" % hora_corta(a.get("t")) + R(fondo) + fg("ama") + B + recorta(a.get("ticker"), 10) + R(fondo) +
                   cambio + " " + fg("tx") + "%12s" % num(a.get("p")) + R(fondo) + fg("lat") + "%12s" % num(a.get("iv")) + R(fondo) +
                   fg("ver") + "%12s" % num(a.get("sm")) + R(fondo) + (fg("mu") + "  desde tu última visita" if a.get("ausente") else ""))
            b.add(corta(lin, W, fondo) + R(), [(0, W, ("ir", a.get("id")))])
        return b

    def ayuda(self, W, H):
        b = Bloque()
        b.add(*self.titulo("Ayuda", W, volver=True))
        est = [("compra", "el precio está en tu precio de compra o debajo (tu valor menos tu margen de seguridad)"),
               ("sub", "cotiza más de 10% abajo de tu valor"), ("justa", "cotiza a ±10% de tu valor"),
               ("sobre", "cotiza más de 10% arriba de tu valor"), ("sinv", "todavía no la valúas: siguen los supuestos de fábrica"),
               ("rev", "tu valor salió negativo: revisa los supuestos")]
        b.add(" " + fg("amb") + B + "VEREDICTOS" + R() + fg("mu") + "  (tu valor = el valor intrínseco del escenario, método y periodo que elegiste en la app)" + R())
        for k, t in est:
            b.add("   " + chip(k, "bg", 13) + " " + fg("tx2") + t + R())
        b.add("   " + riel(0.9, 1, 0.8, 14) + fg("tx2") + "  el riel: verde = compra, latón = precio justo, rojo = caro; ◆ es el precio (◀ ▶ fuera de escala)" + R())
        b.add("")
        pares = [("Ratón", "clic elige · rueda desplaza · clic en filtros, columnas y botones · «Ver ›» abre la página"),
                 ("↗ Abrir … en el navegador", "en la página de la empresa (o F8): abre ESE análisis en la app"),
                 ("‹ Inicio  ·  Esc", "volver a Inicio (ahí está Configuración)"),
                 ("Escribe un ticker + Enter", "va a esa empresa; si no la tienes, la agrega (SEC, ESEF o Yahoo)"),
                 ("↑ ↓  ·  RePág AvPág", "moverte por tus empresas"),
                 ("Tab  ·  F3", "cambiar el filtro (en compra, subvaluadas…)"), ("F2", "cambiar el orden"),
                 ("F4  ·  ALERTAS", "ver los cambios de veredicto"),
                 ("F5  ·  DATOS", "traer de nuevo los estados de la empresa elegida"), ("F6  ·  AGREGAR NESN.SW", "agregar una empresa"),
                 ("F7  ·  IA", "conectar tus IA (Claude, Codex, Cursor, Copilot, Gemini…)"), ("F8  ·  APP", "abrir la app en el navegador"),
                 ("F9  ·  CHAT", "copiar el texto para una IA de chat (ChatGPT, Gemini…)"),
                 ("REVISAR · ACTUALIZAR", "revisar que todo funcione · buscar versión nueva"),
                 ("COMPARTIR", "mandar análisis a un amigo (.mwk en tu escritorio)"),
                 ("DESINSTALAR", "quitar Meisterwerk (tus análisis se quedan)"), ("F10", "salir")]
        for a, t in pares:
            b.add(" " + fg("ama") + B + "%-26s" % a + R() + fg("tx2") + t + R())
        b.add("")
        b.add(" " + fg("mu") + "Los precios se revisan %s. Tus análisis: %s" % (texto_ritmo(getattr(self.d, "ritmo", None)), self.d.bib.raiz) + R())
        b.add(" " + fg("mu") + "Meisterwerk %s · tus datos nunca salen de tu computadora" % getattr(mw, "VERSION_APP", mw.VERSION) + R())
        return b

    # ---------- Inicio y Configuración (mismos componentes que el screener)
    def _bloque(self, b, W, i, sel, clave, titulo, desc="", valor="", primario=False, dos=True):
        """Una opción como bloque sólido con margen: título (y su valor a la derecha) y, debajo, qué hace."""
        es = i == sel
        ancho = max(10, W - 3)
        fondo = "ama" if primario else ("sel" if es else "barra2")
        c_tit = "bg" if primario else ("amb" if es else "ama")
        c_desc = "bg" if primario else "tx2"
        marca = (fg("amb") + B + "▌" + R()) if es else " "
        uno = bg(fondo) + "  " + fg(c_tit) + B + titulo + R(fondo)
        if valor:
            der = fg("bg" if primario else "tx") + B + valor + R(fondo) + "  "
            hueco = ancho - vis(uno) - vis(der)
            uno = uno + " " * max(2, hueco) + der if hueco >= 2 else uno + "  " + der
        filas = [uno]
        if dos:
            filas.append(bg(fondo) + "  " + fg(c_desc) + desc + R(fondo))
        elif desc and ancho - vis(uno) > 12:
            filas[0] = uno + fg(c_desc) + "   " + desc + R(fondo)
        for k, f in enumerate(filas):
            b.add(" " + (marca if k == 0 or dos else " ") + corta(f, ancho, fondo) + R(), [(0, W, (clave, i))])

    def _menu_bloques(self, b, W, H, opciones, sel, clave):
        """opciones = [(título, desc, valor, primario)]. Dos renglones y aire si cabe; si no, uno por opción."""
        n = len(opciones)
        dos = H >= n * 2
        aire = H >= n * 3
        for i, (t, d, v, prim) in enumerate(opciones):
            self._bloque(b, W, i, sel, clave, t, d, v, prim, dos)
            if aire and i < n - 1:
                b.add("")

    def barra_mercados(self, W):
        with self.d.lock:
            m = dict(self.d.mercados)
        s = bg("barra") + " "
        for nombre, sym in INDICES:
            q = m.get(sym) or {}
            p, prev = q.get("p"), q.get("prev")
            ch = (p - prev) / prev if ok(p) and ok(prev) and prev else None
            dec = 4 if sym.endswith("=X") and ok(p) and p < 5 else 2
            cambio = (color_pct(ch, ("▲ " if ch >= 0 else "▼ ") + pct(abs(ch), signo=False, dec=2), "barra") if ok(ch)
                      else fg("mu") + "—" + R("barra"))
            seg = fg("mu") + nombre + " " + R("barra") + fg("tx") + B + (num(p, dec) if ok(p) else "…") + R("barra") + " " + cambio + "    "
            if vis(s) + vis(seg) > W:
                break
            s += seg
        return s + bg("barra") + " " * max(0, W - vis(s)) + R()

    def banda(self, W, izq, der=""):
        """Encabezado de pantalla en latón lleno."""
        a = bg("amb") + fg("bg") + B + " " + izq + " " + R("amb")
        d_ = bg("amb") + fg("bg") + der + " " + R("amb") if der else ""
        return a + bg("amb") + " " * max(0, W - vis(a) - vis(d_)) + d_ + R()

    def _lista_numerada(self, b, W, H, secciones, items, sel, clave, ancho_tit=34):
        """Lista de función: «1)  TÍTULO   qué hace», por secciones; la elegida en video inverso latón.
        items = {clave_item: (i, título, desc, valor, primario)}."""
        n_items = sum(len(c) for _, c in secciones)
        aire = H >= n_items * 2 + len(secciones) * 2
        compacta = H < n_items + len(secciones) * 2
        abajo = aire and W - (ancho_tit + 8) < 28  # si la descripción no cabe al lado del título, va debajo
        for nombre, claves in secciones:
            if not compacta:
                b.add(" " + fg("mu") + B + nombre + " " + R() + fg("linea") + "─" * max(0, W - len(nombre) - 3) + R())
            for k in claves:
                i, t, desc, valor, prim = items[k]
                es = i == sel
                fondo = "amb" if es else "bg"
                numero = "%d)" % (i + 1)
                if es:
                    s_ = bg("amb") + fg("bg") + B + " " + numero.rjust(3) + "  " + t + R("amb")
                else:
                    s_ = " " + fg("tx") + B + numero.rjust(3) + R() + "  " + fg("ama" if not prim else "amb") + B + t + R()
                if valor:
                    puntos = max(2, ancho_tit + 6 - vis(s_))
                    s_ += (fg("bg") if es else fg("linea")) + " " + "·" * puntos + " " + R(fondo) + (fg("bg") if es else fg("tx")) + B + valor + R(fondo)
                elif desc and W >= 56 and not abajo:
                    s_ += " " * max(2, ancho_tit + 7 - vis(s_)) + (fg("bg") if es else fg("tx2")) + desc + R(fondo)
                b.add(corta(s_, W, fondo) + R(), [(0, W, (clave, i))])
                if desc and (valor or abajo) and aire:
                    b.add("        " + fg("mu") + desc + R(), [(0, W, (clave, i))])
                elif aire:
                    b.add("")
            if not compacta:
                b.add("")

    def panel_inicio(self, W, H, compacto=False):
        b = Bloque()
        items = {k: (i, ("↗ " + t.upper()) if k == "app" else t.upper(), desc, "", k == "app") for i, (k, t, desc) in enumerate(MENU)}
        self._lista_numerada(b, W, len(MENU) if compacto else H, SECCIONES, items, self.menu_sel, "menu",
                             ancho_tit=max(len(t) for _, t, _, _, _ in items.values()) + 1)
        return b

    def panel_cartera(self, W, H):
        b = Bloque()
        _, todas = self.lista()
        c = {k: 0 for k in EST}
        for _, f in todas:
            c[f["est"]] += 1
        tuyas = sum(1 for x, _ in todas if x.get("tuya"))
        n = len(todas)
        b.add(*self.titulo("Tu cartera", W, "%d empresa%s · %d valuada%s por ti" % (n, "" if n == 1 else "s", tuyas, "" if tuyas == 1 else "s")))
        if not n:
            b.add("")
            b.add("  " + fg("tx") + "Todavía no tienes empresas." + R())
            b.add("  " + fg("tx2") + "Elige «Agregar una empresa» o escribe un ticker arriba (AAPL, NESN.SW, 7203.T) y Enter." + R())
            return b
        # resumen en una línea (clic = el screener con ese filtro)
        corto = W < 86
        res, zon, x = " ", [], 1
        for k, largo, cort in (("compra", "EN COMPRA", "COMPRA"), ("sub", "SUBVALUADAS", "SUB"), ("justa", "PRECIO JUSTO", "JUSTO"),
                               ("sobre", "SOBREVALUADAS", "SOBRE"), ("sinv", "SIN VALUAR", "SIN VAL.")):
            seg = fg(EST[k][1] if c[k] else "mu") + B + str(c[k]) + R() + " " + fg("tx2") + (cort if corto else largo) + R()
            zon.append((x, x + vis(seg), ("filtro_ir", k)))
            sep = fg("linea") + "  │  " + R()
            res += seg + sep
            x += vis(seg) + vis(sep)
        b.add(res, zon)
        # reparto: una barra con el peso de cada veredicto
        ancho = max(10, W - 3)
        orden = ["compra", "sub", "justa", "sobre", "rev", "sinv", "espera"]
        color = {"compra": "ver", "sub": "zsub", "justa": "jus", "sobre": "zsob", "rev": "avi", "sinv": "apag", "espera": "apag"}
        crudos = [c[k] * ancho / n for k in orden]
        anchos = [int(x) for x in crudos]
        for k in sorted(range(len(orden)), key=lambda i: -(crudos[i] - anchos[i]))[: ancho - sum(anchos)]:
            anchos[k] += 1
        b.add(" " + "".join(fg(color[k]) + "▀" * w for k, w in zip(orden, anchos)) + R())
        cols = columnas(W)
        # en compra ahora
        en_compra = sorted([t for t in todas if t[1]["est"] == "compra"], key=lambda t: -(t[1]["pot"] or 0))
        cerca = sorted([t for t in todas if t[1]["est"] in ("sub", "justa", "sobre") and ok(t[1]["falta"])], key=lambda t: -t[1]["falta"])
        sin = [x for x, f in todas if f["est"] == "sinv"]
        resto = lambda: H - len(b.filas)
        if resto() >= 3:
            b.add(*self.titulo("En compra ahora", W, "%d" % len(en_compra)))
            if en_compra:
                b.add(self.cabecera(cols, marcar=False)[0])
                for k, (x, f) in enumerate(en_compra[: max(1, min(5, resto() - 6))]):
                    b.add(self.fila_emp(x, f, cols, False, "barra" if k % 2 else "bg"), [(0, W, ("ir", x["id"]))])
            else:
                b.add(" " + fg("mu") + "Ninguna por ahora. Cuando una entre en zona de compra te aviso, con un sonido." + R())
        if resto() >= 3 and cerca:
            b.add(*self.titulo("Lo más cerca de compra", W, "cuánto le falta caer"))
            nom = max(0, min(20, W - 66))
            b.add(" " + fg("mu") + "TICKER".ljust(9) + ("EMPRESA".ljust(nom) if nom >= 8 else "") + "PRECIO".rjust(10) + "  COMPRA ≤".ljust(21) +
                  "FALTA".ljust(11) + "ESTADO" + R())
            for k, (x, f) in enumerate(cerca[: max(1, min(5, resto() - 3))]):
                fondo = "barra" if k % 2 else "bg"
                lin = (bg(fondo) + " " + fg("ama") + B + recorta(x["ticker"], 9) + R(fondo) + (fg("tx2") + recorta(x["nombre"], nom) + R(fondo) if nom >= 8 else "") +
                       fg("tx") + num(f["p"]).rjust(10) + R(fondo) + "  " + fg("ver") + B + num(f["sm"]).ljust(19) + R(fondo) +
                       fg("amb") + B + ("falta %s" % pct(-f["falta"], signo=False, dec=1 if -f["falta"] < 0.1 else 0)).ljust(11) + R(fondo) + chip(f["est"], fondo, 12))
                b.add(corta(lin, W, fondo) + R(), [(0, W, ("ir", x["id"]))])
        with self.d.lock:
            al = list(reversed(self.d.alertas))[:3]
        if resto() >= 3 and al:
            n_al = self.d.sin_ver()
            tit, z = self.titulo("Alertas", W, ("%d sin ver · " % n_al if n_al else "") + "clic para ver todas")
            b.add(tit, [(0, W, ("alertas",))])
            for k, a in enumerate(al[: max(1, resto() - 3)]):
                fondo = "barra" if k % 2 else "bg"
                de = a.get("de") if a.get("de") in EST else "espera"
                en = a.get("a") if a.get("a") in EST else "espera"
                lin = (bg(fondo) + " " + fg("tx2") + "%-12s" % hora_corta(a.get("t")) + R(fondo) + fg("ama") + B + recorta(a.get("ticker"), 9) + R(fondo) +
                       fg(EST[de][1]) + EST[de][0] + R(fondo) + fg("mu") + " → " + R(fondo) + chip(en, fondo, 13))
                b.add(corta(lin, W, fondo) + R(), [(0, W, ("ir", a.get("id")))])
        if resto() >= 2 and sin:
            b.add(*self.titulo("Te falta valuar", W, "%d" % len(sin)))
            for l in envolver("   ".join(x["ticker"] for x in sin), W - 2)[: max(1, resto() - 1)]:
                b.add(" " + fg("tx2") + l + R(), [(0, W, ("filtro_ir", "sinv"))])
            if resto() >= 1:
                b.add(" " + fg("mu") + "Pon tus supuestos en el navegador y el screener te dirá si están baratas o caras." + R())
        return b

    def opciones_config(self):
        return [("nav", "Navegador", nombre_navegador(navegador_actual(self.d)), "con el que se abre la app"),
                ("carpeta", "Tus análisis", self.d.bib.raiz, "clic para abrir la carpeta"),
                ("sonido", "Sonido de alertas", "Sí" if self.d.prefs.get("sonido", True) else "No", "al entrar en compra"),
                ("banda", "Precio justo", "±%d %%" % round(BANDA * 100), "5, 10, 15 o 20 % alrededor de tu valor"),
                ("ia", "Conectar mi IA", "", "Claude, Codex, Cursor, Gemini…"),
                ("revisar", "Revisar", "", "que todo funcione"),
                ("actualizar", "Actualizar", "", "buscar versión nueva (tus análisis no se tocan)"),
                ("desinstalar", "Desinstalar", "", "tus análisis se quedan"),
                ("volver", "‹ Volver a Inicio", "", "")]

    def panel_config(self, W, H):
        b = Bloque()
        ops = self.opciones_config()
        items = {k: (i, t.upper(), nota, v or "›", False) for i, (k, t, v, nota) in enumerate(ops)}
        secc = [("PREFERENCIAS", ("nav", "carpeta", "sonido", "banda")), ("TUS IA", ("ia",)),
                ("MANTENIMIENTO", ("revisar", "actualizar", "desinstalar", "volver"))]
        self._lista_numerada(b, W, H, secc, items, self.cfg_sel, "cfg", ancho_tit=22)
        return b

    def panel_ias(self, W, H):
        b = Bloque()
        b.add(*self.titulo("Tus IA", W, "conector MCP"))
        ias = self.d.ias_bib
        if not ias:
            b.add(" " + fg("tx2") + "Ninguna IA conectada todavía." + R())
        for x in ias:
            bien = bool(x.get("datos")) and _mismo(x["datos"], mw.raiz_instalacion(self.d.bib.raiz))
            b.add(" " + (fg("ver") + B + "✓" if bien else fg("avi") + B + "!") + R() + " " + fg("tx") + B + x["nombre"].ljust(16) + R() +
                  fg("mu") + ("guarda en tu biblioteca" if bien else "guarda en OTRA biblioteca: %s" % (x.get("datos") or "la carpeta del programa")) + R())
        boton = bg("ama") + fg("bg") + B + " Conectar mi IA " + R()
        b.add("")
        b.add(" " + boton, [(1, 1 + vis(boton), ("tecla", "F7"))])
        b.add(" " + fg("mu") + "Luego pídele: «agrega Nestlé a meisterwerk». Guarda donde tú ves." + R())
        b.add("")
        b.add(*self.titulo("Acerca de", W))
        for t in ("Meisterwerk %s" % getattr(mw, "VERSION_APP", mw.VERSION), "Tus análisis: %s" % self.d.bib.raiz,
                  "Perfil: %s (se cambia en el navegador; aquí se ve al volver a abrir)" % (getattr(self.d.bib, "perfil_nombre", None) or "Personal"),
                  "Precios: Yahoo, %s · Estados: SEC, ESEF o Yahoo" % texto_ritmo(getattr(self.d, "ritmo", None)),
                  "Tus datos nunca salen de tu computadora."):
            b.add(" " + fg("tx2") + t + R())
        return b

    # ---------- marco
    def leyenda(self, W):
        return (" " + chip("compra", "bg", 9) + fg("tx2") + " ≤ tu precio de compra   " + fg("ver") + B + "SUBVALUADA" + R() + fg("tx2") +
                " >10% abajo de tu valor   " + fg("jus") + B + "PRECIO JUSTO" + R() + fg("tx2") + " ±10%   " + fg("roj") + B + "SOBREVALUADA" + R() +
                fg("tx2") + " >10% arriba" + R())

    def dibujar(self):
        refrescar_tema(getattr(getattr(self.d, "bib", None), "raiz", None))
        W, H = tamano()
        self.W, self.H = W, H
        self.zonas, self.area = [], None
        if W < 44 or H < 12:
            arriba = [""] * max(0, H // 2 - 1)
            return self._pintar(arriba + [centrado(fg("ama") + B + "Agranda la ventana" + R(), W),
                                          centrado(fg("mu") + "(mínimo 45 × 12)" + R(), W)], W, H)
        inicio = self.vista in ("menu", "config")
        filas = []

        def poner(s, zon=()):
            y = len(filas)
            for z in zon:
                self.zonas.append((y, z[0], z[1], z[2]))
            filas.append(s)
        poner(*self.barra_superior(W, inicio))
        if inicio:
            if H >= 20:
                poner(self.barra_mercados(W))
            poner(self.banda(W, "MEISTERWERK  ·  " + ("INICIO" if self.vista == "menu" else "CONFIGURACIÓN"),
                             "escribe el número y Enter" if W >= 70 else ""))
            poner("")
        else:
            poner(*self.barra_chips(W))
            if H >= 18:
                poner(*self.barra_alerta(W))
        y0 = len(filas)
        n_pie = 2 if H >= 22 and not inicio else 1
        alto = H - y0 - n_pie
        if inicio:
            izq_f = self.panel_inicio if self.vista == "menu" else self.panel_config
            der_f = self.panel_cartera if self.vista == "menu" else self.panel_ias
            if W >= 100:
                wi = max(46, min(70, int(W * 0.44)))
                paneles = [(izq_f(wi, alto), 0, wi), (der_f(W - wi - 1, alto), wi + 1, W - wi - 1)]
            else:  # angosta: uno arriba del otro
                arriba = izq_f(W, alto, compacto=True) if self.vista == "menu" else izq_f(W, alto)
                junto = Bloque()
                for r, s_ in enumerate(arriba.filas):
                    junto.add(s_, [(a, z, acc) for rr, a, z, acc in arriba.zonas if rr == r])
                if alto - len(junto.filas) >= 6:
                    abajo = der_f(W, alto - len(junto.filas))
                    for r, s_ in enumerate(abajo.filas):
                        junto.add(s_, [(a, z, acc) for rr, a, z, acc in abajo.zonas if rr == r])
                paneles = [(junto, 0, W)]
        elif self.vista == "ayuda":
            paneles = [(self.ayuda(W, alto), 0, W)]
        elif self.vista == "alertas":
            paneles = [(self.vista_alertas(W, alto), 0, W)]
        elif W >= DIVIDIR:
            wi = max(64, min(96, int(W * 0.54)))
            paneles = [(self.monitor(wi, alto), 0, wi), (self.empresa(W - wi - 1, alto), wi + 1, W - wi - 1)]
            self.area = (y0, y0 + alto, 0, wi)
        elif self.vista == "empresa":
            paneles = [(self.empresa(W, alto, volver=True), 0, W)]
        else:
            paneles = [(self.monitor(W, alto, angosta=True), 0, W)]
            self.area = (y0, y0 + alto, 0, W)
        cols = []
        for b, x0, w in paneles:
            cols.append([corta(l, w) + R() for l in (b.filas + [""] * alto)[:alto]])
            for r, a, z, acc in b.zonas:
                if r < alto:
                    self.zonas.append((y0 + r, x0 + a, x0 + z, acc))
        for r in range(alto):
            filas.append((bg("linea") + " " + R()).join(c[r] for c in cols))
        msg = self.msg if time.time() < self.msg_hasta else ""
        if inicio:
            pistas = (" " + tecla_chip("1–%d" % (len(MENU) if self.vista == "menu" else len(self.opciones_config()))) + fg("tx2") + " + " + R() +
                      tecla_chip("Enter") + fg("tx2") + " elegir    " + R() + tecla_chip("↑↓") + fg("tx2") + " moverte    " + R() +
                      tecla_chip("F1") + fg("tx2") + " ayuda    " + R() + tecla_chip("Esc") + fg("tx2") +
                      (" salir" if self.vista == "menu" else " volver") + "    " + R() + fg("mu") + "o escribe un ticker y Enter" + R())
        else:
            pistas = (" " + fg("mu") + ("Clic elige · «Ver ›» abre su página" if W < DIVIDIR else "Clic elige") +
                      " · Tab filtra · clic en una columna ordena · ticker + Enter busca · F1 ayuda · Esc Inicio" + R())
        pie = [(" " + msg) if msg else self.leyenda(W), pistas] if n_pie == 2 else [(" " + msg) if msg else pistas]
        filas += pie
        self._pintar(filas, W, H)

    def _pintar(self, filas, W, H):
        out = ["\x1b[?2026h"]
        for r, l in enumerate((list(filas) + [""] * H)[:H]):
            out.append("\x1b[%d;1H" % (r + 1) + bg("bg") + corta(l, W) + R() + "\x1b[K")
        out.append("\x1b[?2026l")
        escribir("".join(out))

    def aviso(self, txt, seg=6):
        self.msg, self.msg_hasta = txt, time.time() + seg


# ================================================================== acciones (pantallas completas)
def pagina(titulo):
    W = tamano()[0]
    escribir("\x1b[H\x1b[2J" + bg("bg"))
    escribir(bg("lat") + fg("bg") + B + " MEISTERWERK " + R() + bg("barra2") + fg("amb") + B + "  " + titulo.upper() + " " * max(0, W - 16 - len(titulo)) + R() + "\n\n")


def linea(ok_, texto):
    escribir("  %s %s%s%s\n" % ((fg("ver") + "✓") if ok_ else (fg("roj") + "✗"), R() + fg("tx"), texto, R()))


def girar(texto, fn):
    res = {}

    def t():
        try:
            res["r"] = fn()
        except Exception as e:  # noqa: BLE001
            res["e"] = e
    h = threading.Thread(target=t, daemon=True)
    h.start()
    marcos, i = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏", 0
    while h.is_alive():
        escribir("\r  %s%s%s %s%s%s   " % (fg("amb"), marcos[i % 10], R(), fg("tx2"), texto, R()))
        i += 1
        time.sleep(0.08)
    escribir("\r\x1b[2K")
    return res.get("r"), res.get("e")


def esperar(tec, txt="Enter, Esc o un clic para volver"):
    escribir("\n  %s%s%s" % (fg("mu"), txt, R()))
    while True:
        k = tec.leer()
        if k in ("enter", "esc", "salir", "q", "Q") or (isinstance(k, tuple) and k[0] == "clic"):
            return


def preguntar(tec, texto, titulo=None):
    if titulo:
        pagina(titulo)
    tec.restaurar()
    escribir("\x1b[?25h  %s%s%s %s› %s" % (fg("tx"), texto, R(), fg("amb"), fg("ama")))
    try:
        r = input().strip()
    except EOFError:
        r = ""
    escribir(R() + "\x1b[?25l")
    tec.activar()
    return r


def _puerto_app():
    """(puerto, ya_abierta) para ESTA versión. Si en el puerto de siempre contesta un Meisterwerk anterior, le pide
    cerrarse; si no se deja, usa el siguiente puerto libre (así nunca se abre la versión vieja por error)."""
    e = mw._estado_de(mw.PUERTO)
    if e is not None and e.get("huella") != mw.HUELLA:
        mw._apagar_viejo(mw.PUERTO)
    for p in range(mw.PUERTO, mw.PUERTO + 11):
        e = mw._estado_de(p)
        if e is None:
            return p, False
        if e.get("huella") == mw.HUELLA:
            return p, True
    return mw.PUERTO, True


def abrir_app(d, id_=None):
    """Abre la app; con id_, directo en ese análisis (#abrir=<id>, app v10)."""
    import urllib.parse
    puerto, abierta = _puerto_app()
    url = "http://127.0.0.1:%d/" % puerto + ("#abrir=" + urllib.parse.quote(id_, safe="") if id_ else "")
    if not abierta:
        py = sys.executable
        pyw = os.path.join(os.path.dirname(py), "pythonw.exe") if os.name == "nt" else py
        args = [pyw if os.path.isfile(pyw) else py, os.path.join(mw.AQUI, "mw.py"), "serve", "--puerto", str(puerto), "--salir-inactivo", "30", "--no-abrir"]
        kw = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "close_fds": True}
        if os.name == "nt":
            kw["creationflags"] = 0x00000008 | 0x00000200
        else:
            kw["start_new_session"] = True
        if os.environ.get("MEISTERWERK_DATOS"):
            args[2:2] = ["--datos", os.environ["MEISTERWERK_DATOS"]]
        subprocess.Popen(args, **kw)
        for _ in range(50):
            if mw._estado_de(puerto):
                break
            time.sleep(0.1)
    mw.abrir_navegador(url, navegador_actual(d) or None)
    return fg("ver") + "✓" + R() + fg("tx2") + " App abierta en tu navegador · se cierra sola 30 min después de cerrarla" + R()


def agregar(d, tec, ticker):
    pagina("Agregar o actualizar · %s" % ticker)
    r, e = girar("Buscando %s: SEC → ESEF → Yahoo…" % ticker, lambda: d.bib.llenar_auto(ticker))
    if e:
        linea(False, getattr(e, "mensaje", str(e)))
        escribir("\n  %sPara este caso: F9 copia el texto para una IA de chat, o pídeselo a tu IA conectada.%s\n" % (fg("mu"), R()))
        esperar(tec)
        return None
    a, an = r["analisis"], r.get("anios") or []
    v = r.get("validacion") or {"ok": True, "problemas": []}
    linea(True, "%s · %s" % (a.get("ticker"), a.get("nombre")))
    linea(True, "%d años (%s) en %s" % (len(an), "%s–%s" % (an[0], an[-1]) if an else "—", r.get("moneda") or ""))
    escribir("    %s%s%s\n" % (fg("mu"), r.get("fuente", ""), R()))
    if r.get("tipo_fuente") == "agregador":
        escribir("  %s!%s %sFuente agregador: revisa las cifras contra el reporte anual.%s\n" % (fg("avi"), R(), fg("tx2"), R()))
    for x in r.get("avisos") or []:
        escribir("  %s!%s %s%s%s\n" % (fg("avi"), R(), fg("tx2"), x, R()))
    linea(v["ok"], "Validación: " + ("todo cuadra" if v["ok"] else "%d por revisar" % len(v["problemas"])))
    escribir("\n  %sSiguiente paso: pon tus supuestos en la app (F8) para que el screener te diga si está barata.%s\n" % (fg("tx2"), R()))
    esperar(tec)
    return a.get("id")


def elegir_varios(tec, titulo, ayuda, items, marcados):
    sel, marc, desp = 0, set(marcados), 0
    while True:
        W, H = tamano()
        pagina(titulo)
        ay = envolver(ayuda, W - 4)
        for l in ay:
            escribir("  %s%s%s\n" % (fg("mu"), l, R()))
        escribir("\n")
        y0 = 2 + len(ay) + 1
        alto = max(3, H - y0 - 3)
        if sel < desp:
            desp = sel
        elif sel >= desp + alto:
            desp = sel - alto + 1
        zonas = []
        vistos = items[desp:desp + alto]
        for k, (iid, txt, nota) in enumerate(vistos):
            i = desp + k
            caja = (fg("amb") + "[■]" if iid in marc else fg("mu") + "[ ]") + R()
            f_ = " %s %s%s  %s%s" % (caja, fg("tx"), txt, fg("mu") + nota, R())
            escribir(("  " + bg("sel") + fg("amb") + "▌" + f_ + R() if i == sel else "   " + f_) + "\n")
            zonas.append((y0 + k, 0, W, ("item", i)))
        b1 = bg("ama") + fg("bg") + B + " Aceptar " + R()
        b2 = bg("barra2") + fg("tx2") + B + " Volver " + R()
        yb = y0 + len(vistos) + 1
        escribir("\n  " + b1 + "  " + b2 + "   " + fg("mu") + "clic o Espacio marca · ↑↓ · Enter acepta · Esc vuelve" + R())
        zonas += [(yb, 2, 2 + vis(b1), ("ok",)), (yb, 4 + vis(b1), 4 + vis(b1) + vis(b2), ("no",))]
        k = tec.leer()
        if isinstance(k, tuple):
            if k[0] == "rueda":
                sel = max(0, min(len(items) - 1, sel + k[1]))
                continue
            if k[0] != "clic":
                continue
            acc = next((z[3] for z in zonas if z[0] == k[2] and z[1] <= k[1] < z[2]), None)
            if acc and acc[0] == "item":
                sel = acc[1]
                marc ^= {items[sel][0]}
            elif acc and acc[0] == "ok":
                return [i for i, _, _ in items if i in marc]
            elif acc and acc[0] == "no":
                return None
        elif k == "arriba":
            sel = (sel - 1) % len(items)
        elif k == "abajo":
            sel = (sel + 1) % len(items)
        elif k == " ":
            marc ^= {items[sel][0]}
        elif k == "enter":
            return [i for i, _, _ in items if i in marc]
        elif k in ("esc", "salir"):
            return None


def conectar(d, tec):
    ins = mw._hermano("instalador")
    det = [x for x in ins.detectar() if x["detectado"]]
    if not det:
        pagina("Conectar mi IA")
        escribir("  %sNo encontré IA con conector (Claude, Codex, Cursor, VS Code, Gemini…).%s\n  %sCon ChatGPT o Gemini en el navegador usa F9: texto para IA de chat.%s\n" % (fg("tx"), R(), fg("mu"), R()))
        esperar(tec)
        return ""
    items = [(x["id"], x["nombre"], "ya conectada" if x["conectado"] else "") for x in det]
    ids = elegir_varios(tec, "Conectar mi IA", "Les doy las herramientas de Meisterwerk (buscar, llenar y validar empresas). Guardo una copia de su configuración antes.",
                        items, {x["id"] for x in det})
    if ids is None:
        return ""
    quitar = [x["id"] for x in det if x["conectado"] and x["id"] not in ids]
    pagina("Conectar mi IA")
    res, e = girar("Conectando…", lambda: ins.conectar(ids, datos=d.bib.raiz) + ins.conectar(quitar, quitar=True))
    for r in res or []:
        linea(r["ok"], r["nombre"] + (" · desconectada" if r["id"] in quitar else "") + ("" if r["ok"] else ": " + r["detalle"]))
    if res and any(r["ok"] for r in res):
        escribir("\n  %sCierra y vuelve a abrir esas IA. Luego pídeles: «agrega Nestlé a Meisterwerk».%s\n" % (fg("tx2"), R()))
    d.ias = mw.ias_conectadas()
    d.leer_ias()
    esperar(tec)
    return ""


def copiar(txt):
    try:
        if os.name == "nt":
            subprocess.run(["clip"], input=("﻿" + txt).encode("utf-16-le"), check=True)
        elif sys.platform == "darwin":
            subprocess.run(["pbcopy"], input=txt.encode("utf-8"), check=True)
        else:
            return False
        return True
    except Exception:  # noqa: BLE001
        return False


def chat(d, emp):
    if not emp:
        return fg("avi") + "Primero elige o agrega una empresa" + R()
    e = emp["e"]
    txt = mw.pedido_chat(emp["ticker"], emp["nombre"], e.get("moneda") or "USD", 1000000 if not (e.get("anios")) else (e.get("escala") or 1))
    if copiar(txt):
        return fg("ver") + "✓" + R() + fg("tx2") + " Texto para IA de chat copiado (%s). Pégalo en ChatGPT; la respuesta va en la app › Actualizar datos › Cargar." % emp["ticker"] + R()
    return fg("roj") + "No pude copiar al portapapeles" + R()


def revisar(d, tec):
    pagina("Revisar que todo funcione")
    res, e = girar("Revisando…", lambda: mw.revisar_instalacion(d.bib))
    for ok_, txt in res or []:
        linea(ok_, txt)
    if e:
        linea(False, str(e))
    esperar(tec)


def actualizar_mw(d, tec):
    ins = mw._hermano("instalador")
    pagina("Buscar actualización")
    r, e = girar("Revisando GitHub…", lambda: ins.actualizar(solo_revisar=True))
    if e:
        linea(False, "No pude revisar: %s" % e)
    elif not r["hay"]:
        linea(True, "Ya tienes la última versión (%s)" % r["actual"])
    else:
        escribir("  %sHay versión nueva: %s%s%s (tienes %s). Tus análisis no se tocan.%s\n  %sEnter instala · Esc vuelve%s" % (
            fg("tx"), fg("ama"), r["nueva"], fg("tx"), r["actual"], R(), fg("mu"), R()))
        if tec.leer() == "enter":
            escribir("\n\n")
            r, e = girar("Bajando e instalando…", lambda: ins.actualizar())
            linea(not e, "Listo: sal (F10) y vuelve a escribir «meisterwerk»" if not e else str(e))
    esperar(tec)


def desinstalar(d, tec):
    ins = mw._hermano("instalador")
    pagina("Desinstalar Meisterwerk")
    escribir("  %sQuito los conectores de tus IA, los accesos directos, el comando y el programa.%s\n" % (fg("tx"), R()))
    escribir("  %sTus análisis NO se borran: se quedan en %s%s\n\n" % (fg("ver"), ins.datos_defecto(), R()))
    escribir("  %sEscribe SI y Enter para desinstalar · Esc vuelve%s\n" % (fg("mu"), R()))
    if preguntar(tec, "¿Desinstalo?").strip().upper() not in ("SI", "SÍ"):
        return None
    pagina("Desinstalar Meisterwerk")
    hecho, e = girar("Quitando…", ins.desinstalar)
    for ok_, txt in hecho or []:
        linea(ok_, txt)
    if e:
        linea(False, str(e))
    esperar(tec, "Listo. Enter para salir")
    return "salir"


def compartir(d, tec):
    with d.lock:
        emps = list(d.empresas)
    if not emps:
        return ""
    items = [(x["id"], "%-10s %s" % (x["ticker"], x["nombre"][:34]), x["carpeta"]) for x in emps]
    ids = elegir_varios(tec, "Compartir análisis", "Marca los que quieras mandar: sale un .mwk en tu escritorio que tu amigo arrastra a su Meisterwerk.", items, set())
    if not ids:
        return ""
    paquete = d.bib.exportar(ids)
    destino = os.path.join(mw._hermano("instalador").escritorio(), "Meisterwerk-%s.mwk" % time.strftime("%Y-%m-%d"))
    with open(destino, "w", encoding="utf-8") as f:
        json.dump(paquete, f, ensure_ascii=False, indent=1)
    return fg("ver") + "✓" + R() + fg("tx2") + " %d análisis en tu escritorio: %s" % (len(ids), os.path.basename(destino)) + R()


# ================================================================== bucle
def correr(bib, arreglar_ia=False):
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        print("Meisterwerk necesita una terminal (una ventana de comandos). Usa `meisterwerk --help` para los comandos.")
        return 1
    _activar_ansi()
    escribir("\x1b]0;Meisterwerk\x07\x1b[?1049h\x1b[?25l" + bg("bg") + "\x1b[2J")
    tec = Teclado()
    tec.activar()
    d = None
    try:
        d = Datos(bib)
        if arreglar_ia:
            threading.Thread(target=arreglar_ias, args=(d,), daemon=True).start()
        return _bucle(d, Pantalla(d), tec)
    except KeyboardInterrupt:
        return 0
    finally:
        tec.restaurar()
        escribir(RESET + "\x1b[?25h\x1b[?1049l")
        if d is not None:
            d.guardar()


def _bucle(d, pan, tec):
    ult_seg, tam = -1, None
    while True:
        t = shutil.get_terminal_size((120, 36))
        if t != tam:  # cambió la ventana: limpiar todo y repintar ya, sin restos del tamaño anterior
            if tam is not None:
                escribir(RESET + bg("bg") + "\x1b[2J")
            tam, d.sucio = t, True
        seg = int(time.time())
        if d.aviso_pend:
            pan.aviso(d.aviso_pend, 12)
            d.aviso_pend = ""
        if d.sucio or seg != ult_seg:
            d.sucio = False
            pan.dibujar()
            ult_seg = seg
            if d.campana:
                d.campana = False
                if d.prefs.get("sonido", True):
                    escribir("\a")
        if not tec.hay(0.1):
            continue
        k = tec.leer()
        r = raton(d, pan, tec, k) if isinstance(k, tuple) else tecla(d, pan, tec, k)
        if r == "salir":
            return 0
        d.sucio = True


def _empresa_elegida(d, pan):
    sel = pan.elegida()
    return sel[0] if sel else None


def tecla(d, pan, tec, k):
    if k in ("F10", "salir"):
        return "salir"
    if k in ("resize", ""):
        return None
    v = pan.vista
    if k == "esc":
        if pan.cmd:
            pan.cmd = ""
        elif v == "menu":
            return "salir"
        elif v == "empresa":
            pan.vista = "monitor"
        elif v in ("ayuda", "alertas"):
            pan.vista = pan.antes
        else:
            pan.vista = "menu"
        return None
    if k in ("arriba", "abajo", "repag", "avpag", "inicio", "fin"):
        paso = {"arriba": -1, "abajo": 1, "repag": -10, "avpag": 10, "inicio": -10 ** 6, "fin": 10 ** 6}[k]
        if v in ("menu", "config"):
            n = len(MENU) if v == "menu" else len(pan.opciones_config())
            act = pan.menu_sel if v == "menu" else pan.cfg_sel
            nuevo = (act + paso) % n if k in ("arriba", "abajo") else max(0, min(n - 1, act + paso))
            if v == "menu":
                pan.menu_sel = nuevo
            else:
                pan.cfg_sel = nuevo
        elif v == "alertas":
            pan.desp_al = max(0, pan.desp_al + paso)
        else:
            pan.mover(paso, envolver_=k in ("arriba", "abajo"))
        return None
    if k == "atras":
        pan.cmd = pan.cmd[:-1]
    elif k == "F1":
        if v == "ayuda":
            pan.vista = pan.antes
        else:
            pan.antes = v if v in ("monitor", "empresa") else "monitor"
            pan.vista = "ayuda"
    elif k == "F2":
        pan.vista = "monitor" if v not in ("monitor", "empresa") else v
        pan.cambiar_orden()
    elif k in ("F3", "tab"):
        pan.vista = "monitor" if v not in ("monitor", "empresa") else v
        pan.cambiar_filtro()
    elif k == "F4":
        pan.abrir_alertas()
    elif k in ("izq", "der"):
        if v in ("monitor", "empresa"):
            pan.aviso(fg("mu") + "Los escenarios se cambian en el navegador (↗); aquí ves los tres a la vez." + R(), 4)
    elif k == "F8":
        emp = _empresa_elegida(d, pan) if v in ("monitor", "empresa") else None
        pan.aviso(abrir_app(d, emp["id"] if emp else None))
    elif k == "F7":
        conectar(d, tec)
    elif k == "F9":
        pan.aviso(chat(d, _empresa_elegida(d, pan)), 10)
    elif k == "F5":
        emp = _empresa_elegida(d, pan)
        if emp:
            agregar(d, tec, emp["ticker"])
            d.cargar()
    elif k == "F6":
        return activar_menu(d, pan, tec, "agregar")
    elif k == "enter":
        c = pan.cmd.strip().upper()
        pan.cmd = ""
        if c and c.isdigit() and v in ("menu", "config"):  # como en una terminal: el número y Enter
            i = int(c) - 1
            ops = MENU if v == "menu" else pan.opciones_config()
            if 0 <= i < len(ops):
                if v == "menu":
                    pan.menu_sel = i
                    return activar_menu(d, pan, tec, MENU[i][0])
                pan.cfg_sel = i
                return activar_config(d, pan, tec, ops[i][0])
            pan.aviso(fg("avi") + "No hay opción %s" % c + R(), 3)
            return None
        if c:
            return ejecutar(d, pan, tec, c)
        if v == "menu":
            return activar_menu(d, pan, tec, MENU[pan.menu_sel][0])
        if v == "config":
            return activar_config(d, pan, tec, pan.opciones_config()[pan.cfg_sel][0])
        if v == "monitor" and pan.W < DIVIDIR:
            pan.vista = "empresa"
        elif v == "monitor":
            pan.aviso(fg("mu") + "Para valuarla: «↗ Abrir en el navegador» (arriba o en su página)." + R(), 4)
    elif isinstance(k, str) and len(k) == 1 and k.isprintable() and (k != " " or pan.cmd):
        pan.cmd = (pan.cmd + k.upper())[:24]
    return None


def activar_menu(d, pan, tec, clave):
    if clave == "app":
        pan.aviso(abrir_app(d))
    elif clave == "screener":
        pan.vista, pan.seguir = "monitor", True
    elif clave == "agregar":
        t = preguntar(tec, "Ticker (como en Yahoo: AAPL, NESN.SW, 7203.T)", "Agregar una empresa").upper()
        if t:
            nuevo = agregar(d, tec, t)
            d.cargar()
            pan.vista = "monitor"
            _ir(d, pan, nuevo)
    elif clave == "ia":
        conectar(d, tec)
    elif clave == "compartir":
        pan.aviso(compartir(d, tec))
    elif clave == "config":
        pan.vista, pan.cfg_sel = "config", 0
    elif clave == "salir":
        return "salir"
    return None


def activar_config(d, pan, tec, clave):
    if clave == "nav":
        lista = navegadores()
        actual = navegador_actual(d)
        i = next((k for k, (_, r) in enumerate(lista) if (r and actual and _mismo(r, actual)) or (not r and not actual)), -1)
        n, r = lista[(i + 1) % len(lista)]
        d.guardar_prefs(navegador=r)
        pan.aviso(fg("tx2") + "La app se abrirá con: " + fg("ama") + B + n + R(), 4)
    elif clave == "carpeta":
        pan.aviso(abrir_carpeta(d.bib.raiz))
    elif clave == "sonido":
        d.guardar_prefs(sonido=not d.prefs.get("sonido", True))
    elif clave == "banda":
        nueva = BANDAS[(BANDAS.index(BANDA) + 1) % len(BANDAS)] if BANDA in BANDAS else 0.10
        poner_banda(nueva)
        d.guardar_prefs(banda=nueva)
        d.reaprender()  # cambiar el rango no es una alerta
        pan.aviso(fg("tx2") + "Precio justo: a ±%d %% de tu valor" % round(nueva * 100) + R(), 4)
    elif clave == "ia":
        conectar(d, tec)
    elif clave == "revisar":
        revisar(d, tec)
    elif clave == "actualizar":
        actualizar_mw(d, tec)
    elif clave == "desinstalar":
        return desinstalar(d, tec)
    elif clave == "volver":
        pan.vista = "menu"
    return None


def arreglar_ias(d):
    """Si alguna IA conectada guarda en otra biblioteca, la reconecta a la tuya (con respaldo) y lo avisa."""
    try:
        res = mw._hermano("instalador").revisar_conectores(d.bib.raiz)
    except Exception:  # noqa: BLE001
        return
    bien = [r["nombre"] for r in res if r["ok"]]
    if bien:
        d.aviso_pend = (fg("ver") + "✓" + R() + fg("tx2") + " Arreglé el conector de %s: ahora guarda en tu biblioteca. Reinicia esa IA." % " y ".join(bien) + R())
    d.leer_ias()
    d.sucio = True


def raton(d, pan, tec, k):
    if k[0] == "rueda":
        _, giro, x, y = k
        if pan.vista == "alertas":
            pan.desp_al = max(0, pan.desp_al + 3 * giro)
        elif pan.vista in ("menu", "config"):
            return tecla(d, pan, tec, "abajo" if giro > 0 else "arriba")
        elif pan.area and pan.area[0] <= y < pan.area[1] and pan.area[2] <= x < pan.area[3]:
            pan.desp = max(0, pan.desp + 3 * giro)
        return None
    tipo, x, y = k
    if tipo != "clic":
        return None  # el doble clic no hace nada extra: un clic de más nunca abre nada
    acc = pan.zona(x, y)
    if not acc:
        return None
    a = acc[0]
    if a == "sel":
        pan.sel_id = acc[1]
    elif a == "ver":
        pan.sel_id, pan.vista = acc[1], "empresa"
    elif a == "menu":
        pan.menu_sel = acc[1]
        return activar_menu(d, pan, tec, MENU[acc[1]][0])
    elif a == "cfg":
        pan.cfg_sel = acc[1]
        return activar_config(d, pan, tec, pan.opciones_config()[acc[1]][0])
    elif a == "tecla":
        return tecla(d, pan, tec, acc[1])
    elif a == "filtro":
        pan.poner_filtro(acc[1])
    elif a == "orden":
        pan.cambiar_orden(acc[1])
    elif a == "alertas":
        pan.abrir_alertas()
    elif a == "volver":
        pan.cmd = ""
        return tecla(d, pan, tec, "esc") if pan.vista != "menu" else None
    elif a == "ir_menu":
        pan.cmd, pan.vista = "", "menu"
    elif a == "app":
        pan.aviso(abrir_app(d))
    elif a == "filtro_ir":
        pan.poner_filtro(acc[1])
        pan.vista = "monitor"
    elif a == "ir":
        _ir(d, pan, acc[1])
    return None


def _ir(d, pan, objetivo):
    with d.lock:
        for x in d.empresas:
            if objetivo and (x["id"] == objetivo or x["ticker"] == objetivo):
                pan.sel_id, pan.seguir = x["id"], True
                f = fila(x, d.precio.get(x["ctx"]["ticker"]))
                if pan.filtro != "todas" and f["est"] != pan.filtro:
                    pan.filtro = "todas"
                pan.vista = "empresa" if pan.W < DIVIDIR else "monitor"
                return True
    return False


def ejecutar(d, pan, tec, c):
    palabras = c.split()
    cmd, arg = palabras[0], " ".join(palabras[1:])
    if cmd in ("AYUDA", "?", "HELP"):
        pan.antes = pan.vista if pan.vista in ("monitor", "empresa") else "monitor"
        pan.vista = "ayuda"
    elif cmd in ("MENU", "MENÚ", "INICIO"):
        pan.vista = "menu"
    elif cmd in ("CONFIG", "CONFIGURACION", "CONFIGURACIÓN", "AJUSTES"):
        pan.vista, pan.cfg_sel = "config", 0
    elif cmd in ("SCREENER", "MONITOR"):
        pan.vista = "monitor"
    elif cmd in ("SALIR", "Q", "EXIT"):
        return "salir"
    elif cmd in ("APP", "ABRIR"):
        pan.aviso(abrir_app(d))
    elif cmd in ("IA", "CONECTAR"):
        conectar(d, tec)
    elif cmd == "ALERTAS":
        pan.vista = "monitor"
        pan.abrir_alertas()
    elif cmd in ("COMPRA", "COMPRAR", "TODAS"):
        pan.vista = "monitor"
        pan.poner_filtro("compra" if cmd != "TODAS" else "todas")
    elif cmd in ("CHAT", "TEXTO"):
        if arg:
            _ir(d, pan, arg)
        pan.aviso(chat(d, _empresa_elegida(d, pan)), 10)
    elif cmd in ("DATOS", "ACT"):
        if arg:
            _ir(d, pan, arg)
        emp = _empresa_elegida(d, pan)
        if emp:
            agregar(d, tec, emp["ticker"])
            d.cargar()
    elif cmd in ("AGREGAR", "+", "NUEVO"):
        t = arg or preguntar(tec, "Ticker (como en Yahoo: AAPL, NESN.SW, 7203.T)", "Agregar una empresa").upper()
        if t:
            nuevo = agregar(d, tec, t)
            d.cargar()
            _ir(d, pan, nuevo)
    elif cmd.startswith("+") and len(cmd) > 1:
        nuevo = agregar(d, tec, cmd[1:])
        d.cargar()
        _ir(d, pan, nuevo)
    elif cmd == "REVISAR":
        revisar(d, tec)
    elif cmd == "ACTUALIZAR":
        actualizar_mw(d, tec)
    elif cmd == "COMPARTIR":
        pan.aviso(compartir(d, tec))
    elif cmd == "DESINSTALAR":
        return desinstalar(d, tec)
    elif _ir(d, pan, c):
        pass
    else:
        pagina("¿Agregar %s?" % c)
        escribir("  %sNo tienes %s en tu biblioteca. Enter lo busca y lo agrega (SEC, ESEF o Yahoo) · Esc vuelve%s" % (fg("tx2"), c, R()))
        k = tec.leer()
        while isinstance(k, tuple) and k[0] != "clic":
            k = tec.leer()
        if k == "enter":
            nuevo = agregar(d, tec, c)
            d.cargar()
            _ir(d, pan, nuevo)
    return None
