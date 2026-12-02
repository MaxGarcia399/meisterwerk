# -*- coding: utf-8 -*-
"""Meisterwerk · estados trimestrales (trimestres.py).

Trae los trimestres de cada empresa (T1–T4 de sus años fiscales y los del año en curso, después del último anual)
para ver «cómo va el año» y comparar el mismo trimestre entre años. Solo biblioteca estándar. mw.py lo engancha,
si está junto a él, en cuatro lugares: el llenado automático (`crudo_para_llenado` fuera del candado y
`para_llenado` dentro, en el mismo guardado del anual), la ruta GET /api/trimestres (`ruta`), la herramienta MCP
`trimestres` (`herramienta_mcp`, `ejecutar_mcp`) y el comando `python mw.py trimestres` (`comando`, `texto`).

Fuentes, en este orden:
  1. SEC (empresas que presentan 10-Q): el mismo companyfacts del anual, sin peticiones nuevas.
     · Resultados: hechos de 80 a 100 días (el trimestre suelto).
     · Flujo: el 10-Q solo trae acumulados (3, 6, 9 meses) → trimestre = acumulado − acumulado anterior.
     · T4 nunca viene: año completo (10-K) − 9 meses; sin los 9 meses, año − (T1 + T2 + T3) si están los tres.
     · Balance: el saldo al cierre de cada trimestre; el del T4 es el del cierre del año.
     · Acciones: promedio diluido del trimestre; en el T4, el del año completo (y se dice).
  2. Yahoo (agregador, cualquier bolsa): fundamentals-timeseries «quarterly» (5 a 8 trimestres, ya sueltos).

Cada trimestre se calcula concepto por concepto (tag por tag, gana el hecho presentado más reciente) y después pasa
por el MISMO mw.extraer_sec del anual, como si cada trimestre fuera un «año» (1001, 1002…): así salen las mismas
cuentas estándar, las mismas alternativas de tags, las mismas derivaciones (opex, pasivo con la participación no
controladora, nca, ncl, acciones), los signos y la escala, sin copiar ninguna lista.
"""

import copy
import os
import re
import sys
import threading
import time
import urllib.parse
import weakref
from datetime import date, datetime, timedelta, timezone

FORMAS_Q = ("10-Q", "10-Q/A")
FORMAS_K = ("10-K", "10-K/A", "10-KT", "10-KT/A")
FORMAS_YAHOO = ("YAHOO",)
DIAS_TRIM = (80, 100)          # un trimestre suelto
DIAS_ANIO = (340, 380)         # un año completo (52/53 semanas incluidas)
TOLERANCIA = 10                # días: un trimestre es del año fiscal del primer cierre ≥ su fin − 10 días
DIAS_POR_T = 91.3
MAX_ANIOS = 12                 # los últimos 12 años fiscales + el año en curso
CACHE_SEG = 6 * 3600
MOSTRAR = 8
CUADRE = 0.005                 # la suma de los 4 trimestres contra el anual: ±0.5 %
_BASE = 1001                   # el trimestre i pasa por extraer_sec como el «año» 1001 + i
_NUCLEO = ("rev", "ni", "cfo")  # los conceptos que marcan el calendario de trimestres
CAJA = ("cfo", "capex", "div", "da")  # del estado de flujo: en el 10-Q vienen acumulados
_YAHOO_ANUAL = ("TotalRevenue", "NetIncome", "NetIncomeCommonStockholders", "OperatingCashFlow", "TotalAssets")
AVISO_YAHOO = "Fuente agregador (Yahoo Finance): revisa las cifras contra el reporte trimestral antes de decidir."


def _mw():
    """El módulo mw (el que corre, aunque se haya abierto como script)."""
    m = sys.modules.get("mw")
    if m is None:
        import importlib
        m = importlib.import_module("mw")
    return m


def _sin_red():
    """MW_SIN_RED=1: no se toca la red de verdad (las fuentes de mentira de las pruebas sí se usan)."""
    return (os.environ.get("MW_SIN_RED") or "").strip() not in ("", "0")


# ---------------------------------------------------------------------------
# Hechos por periodo
# ---------------------------------------------------------------------------

def _mejor(d, k, h):
    p = d.get(k)
    if p is None or (h[1], h[2]) >= (p[1], p[2]):
        d[k] = h


def _indice(facts, tax, tag, unidad, formas_q, formas_k):
    """Los hechos de un tag por periodo; para un mismo periodo gana el presentado más reciente (filed, luego accn).
    Cada hecho: (valor, filed, accn, forma, inicio). disc = sueltos de 80–100 días por fin; acum = de los reportes
    trimestrales por fin y por inicio; anual = de 340–380 días de los anuales por fin; inst = saldos por fecha."""
    M = _mw()
    arr = ((((facts.get(tax) or {}).get(tag) or {}).get("units") or {}).get(unidad)) or []
    disc, acum, anual, inst = {}, {}, {}, {}
    for x in arr:
        if not isinstance(x, dict):
            continue
        forma = x.get("form")
        if (forma not in formas_q and forma not in formas_k) or not M.es_num(x.get("val")):
            continue
        fin = M._fecha(x.get("end"))
        if fin is None:
            continue
        h0 = (x["val"], str(x.get("filed") or ""), str(x.get("accn") or ""), forma)
        if x.get("start"):
            ini = M._fecha(x.get("start"))
            if ini is None or ini > fin:
                continue
            dias = (fin - ini).days
            h = h0 + (ini,)
            if DIAS_TRIM[0] <= dias <= DIAS_TRIM[1]:
                _mejor(disc, fin, h)
            if forma in formas_q and dias < 300:
                _mejor(acum.setdefault(fin, {}), ini, h)
            if forma in formas_k and DIAS_ANIO[0] <= dias <= DIAS_ANIO[1]:
                _mejor(anual, fin, h)
        else:
            _mejor(inst, fin, h0 + (None,))
    return {"disc": disc, "acum": acum, "anual": anual, "inst": inst}


def _unidad(k, moneda):
    return "shares" if k in ("shares", "accI") else moneda


def _tags(T, X, moneda):
    """{(tax, tag, unidad): modo} de todas las alternativas. modo: saldo | acciones | caja | resultados."""
    M = _mw()
    out = {}
    for k, (tipo, lista) in list(T.items()) + list(X.items()):
        unidad = _unidad(k, moneda)
        modo = "saldo" if tipo == "i" else "acciones" if k == "shares" else "caja" if k in CAJA else "resultados"
        for alt in M._alternativas(lista):
            for tax, tag in alt:
                out.setdefault((tax, tag, unidad), modo)
    return out


def _nucleo(T):
    M = _mw()
    return {(tax, tag) for k in _NUCLEO for alt in M._alternativas(T[k][1]) for tax, tag in alt}


def tiene_10q(datos):
    """¿El companyfacts trae trimestres (10-Q) de resultados o flujo?"""
    M = _mw()
    facts = (datos or {}).get("facts") or {}
    for tax, tag in _nucleo(M.TAGS_SEC):
        for arr in ((((facts.get(tax) or {}).get(tag) or {}).get("units")) or {}).values():
            if any(isinstance(x, dict) and x.get("form") in FORMAS_Q for x in arr):
                return True
    return False


# ---------------------------------------------------------------------------
# Calendario: años fiscales y trimestres
# ---------------------------------------------------------------------------

def _mas_un_anio(c):
    try:
        return c.replace(year=c.year + 1)
    except ValueError:  # 29 de febrero
        return c + timedelta(days=365)


def _calendario(cierres, inicios, fines):
    """Años fiscales (los últimos 12 con anual + los proyectados) y sus trimestres, ordenados por fin.
    cierres: fechas de cierre con anual; inicios: {cierre: inicio de ese año}; fines: fines de trimestre vistos."""
    M = _mw()
    ult = cierres[-(MAX_ANIOS + 1):]
    anios = []
    for i, c in enumerate(ult):
        if i == 0 and len(ult) > MAX_ANIOS:
            continue  # solo da el inicio del más viejo
        ini = inicios.get(c) or (ult[i - 1] + timedelta(days=1) if i else c - timedelta(days=363))
        anios.append({"anio": M._etiqueta_anio(c), "ini": ini, "cierre": c, "proy": False})
    tope = max(fines) if fines else None
    c = cierres[-1]
    for _ in range(2):  # el año en curso: cierre proyectado = último cierre + 1 año
        if tope is None or tope <= c + timedelta(days=TOLERANCIA):
            break
        nc = _mas_un_anio(c)
        anios.append({"anio": M._etiqueta_anio(nc), "ini": c + timedelta(days=1), "cierre": nc, "proy": True})
        c = nc
    elegidos = {}
    for f in sorted(set(fines)):
        a = next((x for x in anios if x["cierre"] >= f - timedelta(days=TOLERANCIA)), None)
        if a is None or f < a["ini"]:
            continue
        if abs((f - a["cierre"]).days) <= TOLERANCIA:
            n = 4
        else:
            n = int(round(((f - a["ini"]).days + 1) / DIAS_POR_T))
        if not 1 <= n <= 4:
            continue
        ideal = a["cierre"] if n == 4 else a["ini"] + timedelta(days=int(round(n * DIAS_POR_T)) - 1)
        prev = elegidos.get((a["anio"], n))
        if prev is None or abs((f - ideal).days) < abs((prev[1] - ideal).days):
            elegidos[(a["anio"], n)] = (a, f)
    for a in anios:  # el T4 de un año con anual termina en su cierre (si el año tiene algún otro trimestre)
        if not a["proy"] and (a["anio"], 4) not in elegidos and any((a["anio"], n) in elegidos for n in (1, 2, 3)):
            elegidos[(a["anio"], 4)] = (a, a["cierre"])
    trims = [{"anio": a["anio"], "t": n, "fin": f, "ini_anio": a["ini"], "cierre": a["cierre"], "proy": a["proy"]}
             for (_, n), (a, f) in elegidos.items()]
    trims.sort(key=lambda q: q["fin"])
    return anios, trims


def _valores(ix, trims, modo):
    """{i: (valor, filed, accn, como)} de un tag para cada trimestre i.
    modo: saldo (balance) · acciones · resultados (gana el suelto de 80–100 días) · caja (estado de flujo: el 10-Q solo
    trae acumulados, así que gana acumulado − acumulado anterior y el suelto queda de respaldo).
    como: None (tal cual) · "flujo" (acumulado − acumulado anterior) · "t4" (año − 9 meses) ·
    "t4s" (año − T1 − T2 − T3) · "t4acc" (acciones: promedio del año completo)."""
    out = {}
    por = {(q["anio"], q["t"]): i for i, q in enumerate(trims)}

    def acum(q, n):
        j = por.get((q["anio"], n))
        if j is None:
            return None
        best = None
        for ini, h in (ix["acum"].get(trims[j]["fin"]) or {}).items():
            if abs((ini - q["ini_anio"]).days) <= 3 and (best is None or (h[1], h[2]) >= (best[1], best[2])):
                best = h
        return best

    def antes(q, hasta):
        prev = [out.get(por.get((q["anio"], m))) for m in range(1, hasta)]
        return prev if all(prev) else None

    def restando(q, n, todo):
        """Del acumulado (T1–T3) o del año completo (T4) menos el acumulado anterior; con `todo`, también menos la
        suma de los trimestres anteriores si falta el acumulado anterior."""
        base = acum(q, n) if n < 4 else (ix["anual"].get(q["cierre"]) if not q["proy"] else None)
        if base is None:
            return None
        if n == 1:
            return (base[0], base[1], base[2], None)
        cp = acum(q, n - 1)
        if cp is not None:
            return (base[0] - cp[0], max(base[1], cp[1]), max(base[2], cp[2]), "flujo" if n < 4 else "t4")
        prev = antes(q, n) if todo else None
        return (base[0] - sum(p[0] for p in prev), base[1], base[2], "flujo" if n < 4 else "t4s") if prev else None

    for i, q in enumerate(trims):
        fin, n = q["fin"], q["t"]
        if modo == "saldo":
            h = ix["inst"].get(fin)
            v = (h[0], h[1], h[2], None) if h else None
        else:
            h = ix["disc"].get(fin)
            suelto = (h[0], h[1], h[2], None) if h else None
            if modo == "acciones":
                a = ix["anual"].get(q["cierre"]) if n == 4 and not q["proy"] else None
                v = suelto or ((a[0], a[1], a[2], "t4acc") if a else None)
            elif modo == "caja":
                v = restando(q, n, False) or suelto or restando(q, n, True)
            else:
                v = suelto or restando(q, n, True)
        if v is not None:
            out[i] = v
    return out


# ---------------------------------------------------------------------------
# Armado: cada trimestre por el mismo extraer_sec del anual
# ---------------------------------------------------------------------------

def _rangos(etiquetas):
    """["2019", "2020", "2021", "2023"] → "2019–2021, 2023"."""
    ys = sorted({int(y) for y in etiquetas if str(y).isdigit()})
    partes, i = [], 0
    while i < len(ys):
        j = i
        while j + 1 < len(ys) and ys[j + 1] == ys[j] + 1:
            j += 1
        partes.append(str(ys[i]) if i == j else "%d–%d" % (ys[i], ys[j]))
        i = j + 1
    return ", ".join(partes)


def _mes_cierre(cierres):
    """El mes en que suele cerrar el año fiscal (un cierre en los primeros 10 días cuenta como del mes anterior)."""
    cuenta = {}
    for c in cierres:
        m = c.month if c.day > 10 else (c.month - 2) % 12 + 1
        cuenta[m] = cuenta.get(m, 0) + 1
    return max(sorted(cuenta), key=lambda m: cuenta[m]) if cuenta else None


def _una_alternativa_por_anio(T, moneda, trims, vals):
    """Dentro de un año fiscal, cada cuenta de flujo usa UNA alternativa de tags: la primera que cubre más trimestres
    (ingresos: todas las que empatan, y extraer_sec toma la mayor). Así el T4 (año − 9 meses) y los T1–T3 salen del
    mismo concepto. Devuelve los (tax, tag, unidad, i) que no se usan."""
    M = _mw()
    por_anio = {}
    for i, q in enumerate(trims):
        por_anio.setdefault(q["anio"], []).append(i)
    usar, fuera = set(), set()
    for k, (tipo, lista) in T.items():
        if tipo != "d":
            continue
        u = _unidad(k, moneda)
        alts = M._alternativas(lista)
        for ii in por_anio.values():
            cob = [sum(1 for i in ii if any(i in vals.get((tax, tag, u), {}) for tax, tag in alt)) for alt in alts]
            if not cob or not max(cob):
                continue
            buenas = [j for j, c in enumerate(cob) if c == max(cob)]
            buenas = buenas if k == "rev" else buenas[:1]
            for j, alt in enumerate(alts):
                for tax, tag in alt:
                    for i in ii:
                        (usar if j in buenas else fuera).add((tax, tag, u, i))
    return fuera - usar


def _armar(facts, T, X, anual, formas_q, formas_k, escala, inicios_reales=True):
    """El corazón: de los hechos a {periodos, cuentas, derivadas, avisos, faltan, …} (sin fuente ni ticker)."""
    M = _mw()
    moneda = anual["moneda"]
    cierres = sorted(M._fecha(v) for v in (anual.get("cierres") or {}).values())
    if not cierres:
        raise M.NoEncontrado("No hay un año fiscal completo para ubicar los trimestres.")
    tags = _tags(T, X, moneda)
    ixs = {k: _indice(facts, k[0], k[1], k[2], formas_q, formas_k) for k in tags}
    nucleo = _nucleo(T)
    # inicio de cada año fiscal: el del año completo reportado (latest), si no, el día después del cierre anterior
    inicios = {}
    for (tax, tag, u), ix in ixs.items():
        if (tax, tag) in nucleo:
            for fin, h in ix["anual"].items():
                if fin in cierres:
                    inicios.setdefault(fin, h[4])
    arranques = set(inicios.values()) | {c + timedelta(days=1) for c in cierres}
    fines = set()
    for (tax, tag, u), ix in ixs.items():
        if (tax, tag) not in nucleo:
            continue
        fines.update(ix["disc"])
        for fin, por_ini in ix["acum"].items():
            if any(abs((ini - s).days) <= 3 for ini in por_ini for s in arranques):
                fines.add(fin)
    anios, trims = _calendario(cierres, inicios, fines)
    if not trims:
        raise M.NoEncontrado("La fuente no trae trimestres de los últimos años.")
    # cada tag, trimestre por trimestre
    vals = {k: _valores(ixs[k], trims, modo) for k, modo in tags.items()}
    fuera = _una_alternativa_por_anio(T, moneda, trims, vals)
    # después, cada trimestre como un «año» falso por el mismo extraer_sec del anual
    falsos, como = {}, {}
    fecha = [date(_BASE + i, 6, 30) for i in range(len(trims))]
    for (tax, tag, u), modo in tags.items():
        vs = {i: x for i, x in vals[(tax, tag, u)].items() if (tax, tag, u, i) not in fuera}
        if not vs:
            continue
        lista = falsos.setdefault(tax, {}).setdefault(tag, {"units": {}})["units"].setdefault(u, [])
        for i, (v, filed, accn, c) in sorted(vs.items()):
            h = {"val": v, "end": fecha[i].isoformat(), "filed": filed, "accn": accn, "form": "10-K"}
            if modo != "saldo":
                h["start"] = (fecha[i] - timedelta(days=365)).isoformat()
            lista.append(h)
            if c:
                como.setdefault(i, {})[tag] = c
    ext = M.extraer_sec({"facts": falsos}, len(trims), escala, T, X, aviso_moneda=False)
    etq = {str(_BASE + i): i for i in range(len(trims))}
    usados = {str(i) for i in ext["cierres"]}
    idx = sorted(etq[y] for y in usados if y in etq)
    ids = {i: "%sT%d" % (trims[i]["anio"], trims[i]["t"]) for i in idx}
    cuentas = {}
    for k, s in ext["cuentas"].items():
        sv = {ids[etq[y]]: v for y, v in sorted(s.items(), key=lambda yv: etq.get(yv[0], 0)) if y in etq and etq[y] in ids}
        if sv:
            cuentas[k] = sv
    tags_usados = {t for lst in (ext.get("tags") or {}).values() for t in lst}
    periodos, marcas = [], {}
    for i in idx:
        q = trims[i]
        d = []
        cs = {c for tag, c in (como.get(i) or {}).items() if tag in tags_usados}
        if cs & {"t4", "t4s"}:
            d.append("t4")
        if "flujo" in cs:
            d.append("flujo")
        for c in cs:
            marcas.setdefault(c, set()).add(q["anio"])
        periodos.append({"id": ids[i], "anio": q["anio"], "t": q["t"], "fin": q["fin"].isoformat(), "derivado": d, "_i": i})
    # el inicio de cada trimestre: el del año (T1) o el día después del trimestre anterior
    fin_de = {(trims[i]["anio"], trims[i]["t"]): trims[i]["fin"] for i in range(len(trims))}
    for p in periodos:
        q = trims[p["_i"]]
        if q["t"] == 1:
            ini = q["ini_anio"]
        else:
            ant = fin_de.get((q["anio"], q["t"] - 1))
            ini = ant + timedelta(days=1) if ant else None
        if ini is None and inicios_reales:  # el suelto del núcleo lo dice (en Yahoo el inicio no es real)
            for (tax, tag, u), ix in ixs.items():
                h = ix["disc"].get(q["fin"]) if (tax, tag) in nucleo else None
                if h:
                    ini = h[4]
                    break
        p["ini"] = ini.isoformat() if ini else None
    derivadas = []
    if "t4" in marcas:
        derivadas.append("T4 = año completo − 9 meses (%s)" % _rangos(marcas["t4"]))
    if "t4s" in marcas:
        derivadas.append("T4 = año completo − (T1 + T2 + T3) (%s)" % _rangos(marcas["t4s"]))
    if "flujo" in marcas:
        derivadas.append("flujo por trimestre = acumulado − acumulado anterior")
    if "t4acc" in marcas:
        derivadas.append("acciones del T4 = promedio del año completo (%s)" % _rangos(marcas["t4acc"]))
    pos = {i: p for p, i in enumerate(idx)}

    def lista_ids(m):  # «1001, 1002, 1003, 1007» → «2015T1–2015T3, 2016T3»
        ii = sorted({etq[x] for x in re.findall(r"1\d{3}", m.group(0)) if etq.get(x) in pos}, key=pos.get)
        partes, j = [], 0
        while j < len(ii):
            k = j
            while k + 1 < len(ii) and pos[ii[k + 1]] == pos[ii[k]] + 1:
                k += 1
            partes.append(ids[ii[j]] if j == k else "%s–%s" % (ids[ii[j]], ids[ii[k]]))
            j = k + 1
        return ", ".join(partes) or m.group(0)

    for x in ext.get("derivadas") or []:
        derivadas.append(re.sub(r"\b1\d{3}(?:, 1\d{3})*\b", lista_ids, x))
    avisos = list(ext.get("avisos") or [])
    avisos += _cuadre(cuentas, periodos, anual, T)
    ultimo = [a for a in anios if not a["proy"]][-1]
    return {"moneda": moneda, "escala": escala, "cierreFiscal": {"mes": _mes_cierre(cierres)},
            "ultimoAnual": {"anio": ultimo["anio"], "cierre": ultimo["cierre"].isoformat()},
            "periodos": periodos, "cuentas": cuentas, "derivadas": derivadas, "avisos": avisos,
            "faltan": list(ext.get("faltan") or []), "_trims": trims}


def _cuadre(cuentas, periodos, anual, T):
    """Para cada año con los 4 trimestres y anual: la suma de los flujos contra el anual (±0.5 %)."""
    M = _mw()
    por = {}
    for p in periodos:
        por.setdefault(p["anio"], {})[p["t"]] = p["id"]
    avisos = []
    for y in sorted(por):
        ts = por[y]
        if sorted(ts) != [1, 2, 3, 4]:
            continue
        malos = []
        for k, (tipo, _) in T.items():
            if tipo != "d" or k == "shares":
                continue
            a = (anual["cuentas"].get(k) or {}).get(y)
            vs = [(cuentas.get(k) or {}).get(ts[n]) for n in (1, 2, 3, 4)]
            if not M.es_num(a) or any(not M.es_num(v) for v in vs):
                continue
            dif = abs(sum(vs) - a)
            if dif > max(CUADRE * abs(a), 0.001):
                malos.append("%s (%s)" % (M.NOMBRE_CUENTA.get(k, k), k))
        if malos:
            avisos.append("%s: la suma de los 4 trimestres no cuadra con el anual (más de 0.5 %%) en %s. Suele ser una "
                          "reexpresión o un concepto distinto en el reporte anual; no corregí nada, revísalo contra el reporte."
                          % (y, ", ".join(malos)))
    return avisos


def _originales(facts, T, trims, formas_q, formas_k):
    """Para cada fin de trimestre: el reporte que lo presentó primero (forma, fecha)."""
    M = _mw()
    nuc = _nucleo(T)
    fines = {q["fin"] for q in trims}
    primero = {}
    for tax, tag in nuc:
        for arr in ((((facts.get(tax) or {}).get(tag) or {}).get("units")) or {}).values():
            for x in arr:
                if not isinstance(x, dict) or not x.get("start") or x.get("form") not in formas_q + formas_k:
                    continue
                fin = M._fecha(x.get("end"))
                if fin not in fines:
                    continue
                filed = str(x.get("filed") or "")
                p = primero.get(fin)
                if filed and (p is None or filed < p[1]):
                    primero[fin] = (x.get("form"), filed)
    return primero


def _publicar(base, extra):
    """Quita lo interno y ordena las llaves como en el contrato."""
    out = {"ticker": extra.get("ticker") or "", "moneda": base["moneda"], "escala": base["escala"], "fuente": extra["fuente"],
           "clase": extra["clase"], "actualizado": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
           "cierreFiscal": base["cierreFiscal"], "ultimoAnual": base["ultimoAnual"], "periodos": [], "cuentas": base["cuentas"],
           "derivadas": base["derivadas"], "avisos": list(extra.get("avisos") or []) + base["avisos"], "faltan": base["faltan"]}
    for p in base["periodos"]:
        out["periodos"].append({"id": p["id"], "anio": p["anio"], "t": p["t"], "ini": p["ini"], "fin": p["fin"],
                                "forma": p.get("forma"), "presentado": p.get("presentado"), "derivado": p["derivado"]})
    return out


def extraer_sec(datos, escala=1000000, ticker="", cik=None):
    """companyfacts de la SEC → trimestres (forma del contrato). NoEncontrado si no hay 10-Q."""
    M = _mw()
    if not tiene_10q(datos):
        raise M.NoEncontrado("La SEC no tiene trimestres (10-Q) de esta empresa.")
    facts = (datos or {}).get("facts") or {}
    escala = M._escala_valida(escala)
    anual = M.extraer_sec(datos, MAX_ANIOS + 1, escala, aviso_moneda=False)
    base = _armar(facts, M.TAGS_SEC, M._EXTRA_SEC, anual, FORMAS_Q, FORMAS_K, escala)
    orig = _originales(facts, M.TAGS_SEC, base["_trims"], FORMAS_Q, FORMAS_K)
    ultimo_q = ""
    for tax, tag in _nucleo(M.TAGS_SEC):
        for arr in ((((facts.get(tax) or {}).get(tag) or {}).get("units")) or {}).values():
            for x in arr:
                if isinstance(x, dict) and x.get("form") in FORMAS_Q:
                    ultimo_q = max(ultimo_q, str(x.get("filed") or ""))
    for p in base["periodos"]:
        o = orig.get(base["_trims"][p["_i"]]["fin"])
        p["forma"], p["presentado"] = (o[0], o[1]) if o else ("10-K" if p["t"] == 4 else "10-Q", None)
    cik = cik or (datos or {}).get("cik")
    fuente = "SEC XBRL 10-Q/10-K · CIK %s · último 10-Q %s" % (cik if cik is not None else "—", ultimo_q or "—")
    return _publicar(base, {"ticker": ticker, "fuente": fuente, "clase": "oficial"})


def yahoo_a_hechos(d, ticker):
    """La respuesta de Yahoo (quarterly + algunos annual) → companyfacts «yahoo» con los dos tipos de hechos."""
    M = _mw()
    out = {}
    for prefijo in ("annual", "quarterly"):
        for tag, v in M.yahoo_a_hechos(d, ticker, prefijo).items():
            dest = out.setdefault(tag, {"units": {}})["units"]
            for u, arr in v["units"].items():
                dest.setdefault(u, []).extend(arr)
    return out


def extraer_yahoo(d, ticker, escala=1000000, avisos=None):
    """fundamentals-timeseries quarterly de Yahoo → trimestres (forma del contrato, clase agregador)."""
    M = _mw()
    t = M.normalizar_ticker(ticker)
    escala = M._escala_valida(escala)
    hechos = yahoo_a_hechos(d, t)
    if not any(h.get("start") and (M._fecha(h["end"]) - M._fecha(h["start"])).days < 300
               for v in hechos.values() for arr in v["units"].values() for h in arr):
        raise M.NoEncontrado("Yahoo no tiene trimestres de %s." % t)
    # los años fiscales salen de los «annual» (extraer_sec solo toma los flujos de un año completo)
    anual = M.extraer_sec({"facts": {"yahoo": hechos}}, MAX_ANIOS + 1, escala, M.TAGS_YAHOO, M.EXTRA_YAHOO, aviso_moneda=False)
    base = _armar({"yahoo": hechos}, M.TAGS_YAHOO, M.EXTRA_YAHOO, anual, FORMAS_YAHOO, FORMAS_YAHOO, escala, False)
    for p in base["periodos"]:
        p["forma"], p["presentado"] = "Yahoo", None
    ult = base["periodos"][-1]["fin"] if base["periodos"] else "—"
    return _publicar(base, {"ticker": t, "clase": "agregador", "avisos": list(avisos or []) + [AVISO_YAHOO],
                            "fuente": "Yahoo Finance (agregador) · %s · trimestres hasta %s" % (t, ult)})


# ---------------------------------------------------------------------------
# Red: SEC → Yahoo, con caché en memoria
# ---------------------------------------------------------------------------

_CACHE = weakref.WeakKeyDictionary()   # fuentes → {(ticker, cik, escala): (hora, resultado)}
_LOCK = threading.Lock()


def _yahoo_crudo(yahoo, ticker):
    """La respuesta de Yahoo con los trimestres (y los años completos, para ubicarlos) de un ticker."""
    M = _mw()
    t = M.normalizar_ticker(ticker)
    propio = getattr(yahoo, "trimestrales", None)
    if callable(propio):  # una fuente que ya sabe pedirlos (las de las pruebas)
        return propio(t)
    if not isinstance(yahoo, M.Yahoo):
        raise M.NoEncontrado("Esta fuente no da estados trimestrales.")
    if _sin_red():
        raise M.ErrorRed("La red está apagada (MW_SIN_RED): no pido trimestres a Yahoo.")
    tipos = sorted({tag for _, l in list(M.TAGS_YAHOO.values()) + list(M.EXTRA_YAHOO.values()) for _, tag in l})
    pedir = ",".join(["quarterly" + x for x in tipos] + ["annual" + x for x in _YAHOO_ANUAL])
    url = M.YAHOO_TS % (urllib.parse.quote(t), urllib.parse.quote(t), pedir, int(time.time()) + 86400)
    return M._get_json(url, yahoo.UA, yahoo.timeout, "Yahoo")


def _sec_permitida(sec):
    M = _mw()
    if _sin_red() and sec is M.SEC:
        raise M.ErrorRed("La red está apagada (MW_SIN_RED): no pido trimestres a la SEC.")
    return sec


def _cik(v):
    M = _mw()
    if v in (None, ""):
        return None
    try:
        n = int(str(v).strip())
    except (TypeError, ValueError):
        raise M.MWError("`cik` debe ser un número.")
    if not 0 < n < 10 ** 10:
        raise M.MWError("`cik` no es válido.")
    return n


def _tk(t):
    try:
        return _mw().normalizar_ticker(t)
    except Exception:  # noqa: BLE001 — un id de análisis no siempre parece ticker
        return ""


def obtener(ticker=None, cik=None, escala=1000000, fuentes=None, cache=True):
    """Los trimestres de una empresa (forma del contrato): SEC si tiene CIK y presenta 10-Q; si no, Yahoo (agregador).
    ErrorRed si la red falló: si la que no respondió es la SEC no se cae a Yahoo (los oficiales no se cambian por los de
    un agregador por un corte de red). NoEncontrado si ninguna fuente los tiene. Caché de 6 h por fuente."""
    M = _mw()
    fuentes = fuentes or M.Fuentes()
    t = M.normalizar_ticker(ticker) if ticker not in (None, "") else ""
    cik = _cik(cik)
    if not t and cik is None:
        raise M.MWError("Falta `ticker`.")
    escala = M._escala_valida(escala)
    clave = (t, cik, escala)
    if cache:
        with _LOCK:
            c = (_CACHE.get(fuentes) or {}).get(clave)
        if c and time.time() - c[0] < CACHE_SEG:
            return copy.deepcopy(c[1])
    quien, probe, res = t or "CIK %s" % cik, [], None
    if cik is not None or (t and not M.sufijo_bolsa(t)):
        try:
            sec = _sec_permitida(fuentes.sec)
            if cik is None:
                cik = sec.buscar(t)["cik"]
            res = extraer_sec(sec.hechos(cik), escala, t, cik)
        except M.ErrorRed as e:
            raise M.ErrorRed("No pude traer los trimestres de %s: %s Intenta más tarde." % (quien, e.mensaje))
        except M.NoEncontrado:
            probe.append("SEC")
    if res is None and t:
        try:
            res = extraer_yahoo(_yahoo_crudo(fuentes.yahoo, t), t, escala)
        except M.ErrorRed as e:
            raise M.ErrorRed("No pude traer los trimestres de %s: %s" % (quien, e.mensaje))
        except M.NoEncontrado:
            probe.append("Yahoo")
    if res is None:
        raise M.NoEncontrado("No encontré estados trimestrales de %s (busqué en: %s)." % (quien, ", ".join(probe) or "—"))
    if cache:
        with _LOCK:
            _CACHE.setdefault(fuentes, {})[clave] = (time.time(), copy.deepcopy(res))
    return res


def ruta(fuentes, qv):
    """GET /api/trimestres?ticker=..&cik=..&escala=.. (solo lectura; la app guarda el resultado en el análisis)."""
    return obtener(qv("ticker"), qv("cik"), qv("escala") or 1000000, fuentes)


# ---------------------------------------------------------------------------
# Llenado automático: en el mismo guardado del anual, y sin romperlo nunca
# ---------------------------------------------------------------------------

def crudo_para_llenado(obt, ticker, fuentes=None):
    """Lo que hace falta de la red para los trimestres de un llenado (va FUERA del candado de la biblioteca).
    Sin `fuentes` (llenar_sec) solo se usa el companyfacts que ya bajó el anual. Nunca lanza."""
    M = _mw()
    try:
        if obt.get("origen") == "sec" and tiene_10q(obt.get("datos")):
            return {"sec": obt["datos"], "cik": obt.get("cik"), "ticker": _tk(ticker)}
        if fuentes is None:
            return {"nada": "la SEC no los tiene (la empresa no presenta 10-Q)."}
        t = M.normalizar_ticker(ticker)
        return {"yahoo": _yahoo_crudo(fuentes.yahoo, t), "ticker": t}
    except M.NoEncontrado as e:
        return {"nada": e.mensaje}
    except M.MWError as e:
        return {"error": e.mensaje}
    except Exception as e:  # noqa: BLE001 — los trimestres nunca rompen el llenado anual
        return {"error": "%s: %s" % (type(e).__name__, e)}


def para_llenado(crudo, escala, moneda=None, previos=None):
    """(trimestres o None, aviso o None) para guardarlos en el mismo guardado del anual. No toca la red. Nunca lanza.
    Unos trimestres de agregador nunca reemplazan a los oficiales que ya tenía el análisis (`previos`)."""
    M = _mw()
    if not isinstance(crudo, dict):
        return None, None
    try:
        if "sec" in crudo:
            r = extraer_sec(crudo["sec"], escala, crudo.get("ticker") or "", crudo.get("cik"))
        elif "yahoo" in crudo:
            r = extraer_yahoo(crudo["yahoo"], crudo["ticker"], escala)
        elif "nada" in crudo:
            return None, "Sin trimestres: %s" % crudo["nada"]
        else:
            return None, "No pude traer los trimestres (%s); el anual quedó guardado." % (crudo.get("error") or "error desconocido")
    except M.NoEncontrado as e:
        return None, "Sin trimestres: %s" % e.mensaje
    except Exception as e:  # noqa: BLE001
        msg = e.mensaje if isinstance(e, M.MWError) else "%s: %s" % (type(e).__name__, e)
        return None, "No pude armar los trimestres (%s); el anual quedó guardado." % msg
    if r["clase"] == "agregador" and isinstance(previos, dict) and previos.get("clase") == "oficial":
        return None, "No reemplacé los trimestres oficiales (SEC) que ya tenías con los de un agregador."
    if moneda and r["moneda"] != moneda:
        r["avisos"].insert(0, "Los trimestres vienen en %s y el anual en %s." % (r["moneda"], moneda))
    return r, None


def resumen(t):
    """Lo que dice la respuesta del llenado sobre los trimestres guardados."""
    per = (t or {}).get("periodos") or []
    if not per:
        return None
    return {"n": len(per), "desde": per[0]["id"], "hasta": per[-1]["id"], "clase": t.get("clase"), "fuente": t.get("fuente")}


# ---------------------------------------------------------------------------
# Herramienta MCP y comando
# ---------------------------------------------------------------------------

def herramienta_mcp():
    return {"name": "trimestres",
            "description": ("Estados trimestrales de una empresa: T1–T4 de cada año fiscal (y los del año en curso, después del "
                            "último anual) en las mismas cuentas estándar, escala y signos del análisis. Sirve para ver cómo va "
                            "el año y comparar el mismo trimestre entre años. Sin `refrescar` lee lo guardado en el análisis; con "
                            "`refrescar: true` los baja (SEC 10-Q/10-K; si la empresa no presenta 10-Q, Yahoo como agregador) y "
                            "los guarda. Devuelve los últimos 8 trimestres en tabla (`todos: true` para todos). El T4 suele ser "
                            "calculado (año − 9 meses) y el flujo sale de restar acumulados: viene en `derivados`; repórtalo "
                            "junto con `avisos`."),
            "inputSchema": {"type": "object", "properties": {
                "ticker_o_id": {"type": "string", "description": "Ticker (p. ej. \"MU\") o id del análisis. Si no hay análisis, "
                                                                 "con refrescar los trae sin guardarlos."},
                "refrescar": {"type": "boolean", "description": "true para bajarlos de la fuente y guardarlos en el análisis."},
                "todos": {"type": "boolean", "description": "true para todos los trimestres (por defecto, los últimos 8)."}},
                "required": ["ticker_o_id"]},
            "annotations": {"openWorldHint": True}}


def tabla(t, todos=False, n=MOSTRAR):
    """Vista corta: los últimos `n` trimestres (o todos) como columnas, una fila por cuenta."""
    M = _mw()
    per = [p for p in (t.get("periodos") or []) if isinstance(p, dict) and p.get("id")]
    vista = per if todos else per[-n:]
    ids = [p["id"] for p in vista]
    c0 = t.get("cuentas") if isinstance(t.get("cuentas"), dict) else {}
    cuentas = {}
    for k in M.TAGS_SEC:  # resultados, balance y flujo, en ese orden
        s = c0.get(k)
        if isinstance(s, dict) and any(i in s for i in ids):
            cuentas[k] = [s.get(i) for i in ids]
    out = {"ticker": t.get("ticker"), "moneda": t.get("moneda"), "escala": t.get("escala"), "fuente": t.get("fuente"),
           "clase": t.get("clase"), "actualizado": t.get("actualizado"), "trimestres": ids, "fin": [p.get("fin") for p in vista],
           "cuentas": cuentas, "derivados": {p["id"]: p["derivado"] for p in vista if p.get("derivado")},
           "derivadas": t.get("derivadas") or [], "avisos": t.get("avisos") or [], "faltan": t.get("faltan") or [], "total": len(per)}
    if len(vista) < len(per):
        out["nota"] = "Son los últimos %d de %d trimestres; pide todos: true para verlos todos." % (len(vista), len(per))
    return out


def ejecutar(bib, clave, refrescar=False, todos=False, fuentes=None, bajar_si_falta=False):
    """Lee (o, con refrescar, baja y guarda) los trimestres de un análisis y los devuelve en tabla.
    Sin análisis de esa empresa: con refrescar (o bajar_si_falta) los trae sin guardarlos."""
    M = _mw()
    try:
        e, an = bib.leer(clave)
    except M.NoEncontrado:
        e = an = None
    if an is None:
        if not (refrescar or bajar_si_falta):
            raise M.NoEncontrado("No hay un análisis de «%s». Pide los trimestres con refrescar: true (no se guardan) o crea "
                                 "el análisis primero." % clave)
        r = obtener(clave, None, 1000000, fuentes, cache=False)
        return dict(tabla(r, todos), guardado=False, nota_guardado="No hay un análisis de %s: no los guardé." % r["ticker"])
    guardados = an.get("trimestres") if isinstance(an.get("trimestres"), dict) else None
    if refrescar or (guardados is None and bajar_si_falta):
        fd = an.get("fuenteDatos") if isinstance(an.get("fuenteDatos"), dict) else {}
        r = obtener(_tk(an.get("ticker")) or None, fd.get("cik"), an.get("escala") or 1, fuentes, cache=False)
        with bib._lock:  # la red ya pasó: solo este campo, sin tocar lo demás
            e, a1 = bib.leer(e["id"], solo_id=True)
            a1["trimestres"] = r
            bib.guardar(a1, tocar=False)
        return dict(tabla(r, todos), guardado=True, id=e["id"])
    if guardados is None:
        raise M.NoEncontrado("%s todavía no tiene trimestres guardados: pídelos con refrescar: true."
                             % (an.get("ticker") or e["id"]))
    return dict(tabla(guardados, todos), guardado=True, id=e["id"])


def ejecutar_mcp(bib, a, fuentes=None):
    return ejecutar(bib, a["ticker_o_id"], a.get("refrescar") is True, a.get("todos") is True, fuentes)


def comando(bib, args):
    """python mw.py trimestres TICKER [--refrescar] [--todos]: sin nada guardado, los baja (y los guarda si hay análisis)."""
    return ejecutar(bib, args.ticker, bool(args.refrescar), bool(args.todos), None, bajar_si_falta=True)


def texto(r):
    M = _mw()
    ids = r.get("trimestres") or []
    lin = ["%s · %s · %s de %s%s" % (r.get("ticker") or "—", r.get("fuente") or "—", M.nombre_escala(r.get("escala")),
                                      r.get("moneda") or "—", "" if r.get("clase") == "oficial" else " · agregador")]
    filas = [[k] + [M.fmt_num(v) for v in vs] for k, vs in (r.get("cuentas") or {}).items()]
    lin.append(M._tabla(filas, ["CUENTA"] + ids))
    der = r.get("derivados") or {}
    if der:
        lin.append("Calculados: " + ", ".join("%s (%s)" % (i, "+".join(d)) for i, d in der.items()))
    for x in r.get("derivadas") or []:
        lin.append("Cómo: %s" % x)
    for x in r.get("avisos") or []:
        lin.append("Aviso: %s" % x)
    if r.get("faltan"):
        lin.append("Sin dato en la fuente: %s" % ", ".join(r["faltan"]))
    for k in ("nota", "nota_guardado"):
        if r.get(k):
            lin.append(r[k])
    return "\n".join(lin)
