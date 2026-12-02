# -*- coding: utf-8 -*-
"""Meisterwerk · el motor de valuación de la app (engine.js + mercado_v9.js) en Python, para la terminal.

Da lo mismo que la app: valor intrínseco por escenario (5 y 10 años) y margen de seguridad, más las series por año
para las pantallas. Replica también las rarezas de JavaScript que importan (null × número = 0).
La prueba de paridad corre el motor de la app en Node con los mismos análisis y compara.
"""

import math
import time

ESCENARIOS = ["Optimista", "Normal", "Pesimista"]
CUENTAS = ["ca", "cash", "ar", "cl", "tl", "ta", "inv", "eq", "ap", "nca", "ncl", "intang", "tangEq", "tangA", "rev", "cogs", "opex",
           "int", "tax", "da", "ni", "opInc", "shares", "cfo", "div", "capex", "prepaid"]
SUP_DEF = {"g10": 0.08, "g5": 0.1, "dr": 0.12, "tm": 15, "mos": 0.2, "dy": 0, "bb": 0, "nm": 0.1}
SEL_DEF = {"escenario": "Normal", "inicial": "Free Cash Flow", "metodo": "Cash Flow", "periodo": 5, "tipo": "Shares"}
EMISORES = {"TSM": {"ticker": "TSM", "moneda": "USD", "monedaEstados": "TWD", "accionesPorUnidad": 5, "tickerFX": "TWD=X"}}


def ok(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def div(a, b):
    return a / b if ok(a) and ok(b) and b != 0 else None


def js(x):
    """null de JavaScript en una operación aritmética vale 0."""
    return 0 if x is None else x


def _norm(s):
    return str(s or "").strip().upper()


# ------------------------------------------------------------------ base de datos (engine.js · baseDeDatos)
def base(e):
    lin = {}
    for k in ("is", "bs", "cf"):
        for l in (e.get("estados") or {}).get(k) or []:
            if isinstance(l, dict) and l.get("id") is not None:
                lin[l["id"]] = l
    anios = [str(a) for a in (e.get("anios") or [])]
    mapeo = e.get("mapeo") or {}

    def valor(clave, anio):
        partes = mapeo.get(clave) or []
        if not partes:
            return None
        s, alguno = 0, False
        for p in partes:
            l = lin.get(p.get("l"))
            v = (l.get("v") or {}).get(anio) if l else None
            if ok(v):
                s += (p.get("s") or 1) * v
                alguno = True
        return s if alguno else 0

    c = {k: [valor(k, a) for a in anios] for k in CUENTAS}
    # v34: market: una cuenta cableada que la empresa no reporta en ningún año queda vacía, no en cero
    if not e.get("compatExcel"):
        for k in ("opInc", "opex", "da"):
            partes = mapeo.get(k) or []
            if partes and not any(ok(((lin.get(p.get("l")) or {}).get("v") or {}).get(a)) for a in anios for p in partes):
                c[k] = [None] * len(anios)
    fcf = []
    for i in range(len(anios)):
        cap, cfo = c["capex"][i], c["cfo"][i]
        fcf.append(None if (not ok(cap) or not ok(cfo) or cap == 0) else (cfo + cap if cap < 0 else cfo - cap))
    c["fcf"] = fcf
    c["gp"] = [a - b if ok(a) and ok(b) else None for a, b in zip(c["rev"], c["cogs"])]
    return anios, c


# ------------------------------------------------------------------ valuación (engine.js · valuacion)
def _normalizar(e):
    sup = {k: dict(SUP_DEF, **((e.get("supuestos") or {}).get(k) or {})) for k in ESCENARIOS}
    sel = dict(SEL_DEF, **(e.get("sel") or {}))
    return sup, sel


def valuacion(e, anios=None, c=None):
    if anios is None:
        anios, c = base(e)
    sup, sel = _normalizar(e)
    compat = bool(e.get("compatExcel"))
    escV = 1 if compat else (e.get("escala") or 1)
    ult = lambda k: c[k][-1] if c[k] else None
    L = {k: ult(k) for k in ("rev", "ni", "fcf", "shares")}
    if not anios:
        return None
    out = {}
    for esc in ESCENARIOS:
        p = sup[esc]

        def crece(b):
            r, v = [], js(b)
            for t in range(1, 11):
                v = v * (1 + (p["g5"] if t <= 5 else p["g10"]))
                r.append(v)
            return r

        shares, s = [], js(L["shares"])
        for t in range(1, 11):
            if t <= 5:
                s = s - s * p["bb"]
            shares.append(s)
        ni, rev, fcf = crece(L["ni"]), crece(L["rev"]), crece(L["fcf"])
        ni2 = [r * p["nm"] for r in rev]
        ps = (lambda arr: list(arr)) if sel.get("tipo") == "Cashflows" else (lambda arr: [div(v * escV, shares[i]) for i, v in enumerate(arr)])
        eps, eps2, fcfps = ps(ni), ps(ni2), ps(fcf)
        cf = eps if sel.get("inicial") == "Net Income" else fcfps if sel.get("inicial") == "Free Cash Flow" else eps2
        pv = [div(v, (1 + p["dr"]) ** (i + 1)) for i, v in enumerate(cf)]
        tv5, tv10 = js(cf[4]) * p["tm"], js(cf[9]) * p["tm"]
        pvTv5, pvTv10 = tv5 / (1 + p["dr"]) ** 5, tv10 / (1 + p["dr"]) ** 10
        dv = [js(v) * p["dy"] for v in pv]
        s15 = lambda a: sum(x for x in a[:5] if ok(x))
        s610 = lambda a: sum(x for x in a[5:10] if ok(x))
        extra = 0 if compat else 1
        met = {"Cash Flow": {"iv5": s15(pv) + pvTv5, "iv10": s610(pv) + pvTv10 + extra * s15(pv), "tv5": tv5, "tv10": tv10},
               "Dividend": {"iv5": s15(dv) + pvTv5, "iv10": s610(dv) + pvTv10 + extra * s15(dv), "tv5": tv5, "tv10": tv10},
               "Value": {"iv5": pvTv5, "iv10": pvTv10, "tv5": tv5, "tv10": tv10}}
        for m in met.values():
            m["sm5"], m["sm10"] = m["iv5"] * (1 - p["mos"]), m["iv10"] * (1 - p["mos"])
        out[esc] = {"p": p, "metodos": met, "cf": cf, "pv": pv, "shares": shares, "pvTv5": pvTv5, "pvTv10": pvTv10}
    el = out.get(sel.get("escenario")) or out["Optimista"]
    m = el["metodos"].get(sel.get("metodo")) or el["metodos"]["Dividend"]
    diez = sel.get("periodo") == 10
    return {"escenarios": out, "iv": m["iv10"] if diez else m["iv5"], "sm": m["sm10"] if diez else m["sm5"], "sel": sel}


# ------------------------------------------------------------------ cotización, ADR y otra moneda (mercado_v9.js)
# Sufijo de Yahoo → moneda en que normalmente cotiza esa bolsa. Es solo el punto de partida: la moneda que
# confirma la cotización en vivo (o la que tú eliges en «Precio de la acción») siempre gana.
SUFIJO_MONEDA = {"MX": "MXN", "T": "JPY", "L": "GBP", "DE": "EUR", "F": "EUR", "MU": "EUR", "SG": "EUR", "HM": "EUR", "DU": "EUR",
                 "BE": "EUR", "PA": "EUR", "AS": "EUR", "MC": "EUR", "MI": "EUR", "BR": "EUR", "LS": "EUR", "HE": "EUR", "IR": "EUR",
                 "VI": "EUR", "ST": "SEK", "OL": "NOK", "CO": "DKK", "SW": "CHF", "TO": "CAD", "V": "CAD", "NE": "CAD", "HK": "HKD",
                 "SS": "CNY", "SZ": "CNY", "SA": "BRL", "KS": "KRW", "KQ": "KRW", "TW": "TWD", "TWO": "TWD", "AX": "AUD", "NZ": "NZD",
                 "NS": "INR", "BO": "INR", "SN": "CLP", "BA": "ARS", "SI": "SGD", "JO": "ZAR", "IS": "TRY", "TA": "ILS", "JK": "IDR",
                 "KL": "MYR", "BK": "THB", "WA": "PLN", "SR": "SAR"}
# Cuánto vale cada moneda en dólares, MUY aproximado: solo sirve para pedir el tipo de cambio en la dirección
# que da un número grande (Yahoo redondea a 4 decimales y «KRWUSD» saldría 0.0007).
PESO_MONEDA = {"KWD": 3.2, "BHD": 2.6, "OMR": 2.6, "JOD": 1.4, "GBP": 1.3, "CHF": 1.2, "EUR": 1.1, "USD": 1, "SGD": 0.75, "CAD": 0.72,
               "AUD": 0.65, "NZD": 0.6, "ILS": 0.28, "PLN": 0.26, "SAR": 0.266, "AED": 0.272, "QAR": 0.274, "MYR": 0.23, "BRL": 0.18,
               "DKK": 0.145, "CNY": 0.14, "HKD": 0.128, "SEK": 0.095, "NOK": 0.092, "ZAR": 0.055, "MXN": 0.052, "TWD": 0.031,
               "THB": 0.029, "TRY": 0.025, "INR": 0.0118, "JPY": 0.0065, "ARS": 0.0009, "CLP": 0.00105, "KRW": 0.0007, "IDR": 0.00006}


def es_moneda(m):
    return isinstance(m, str) and len(m) == 3 and m.isalpha() and m.isupper() and m.isascii()


def sufijo(ticker):
    t = _norm(ticker)
    if "." not in t:
        return ""
    cuerpo, _, suf = t.rpartition(".")
    return suf if cuerpo and 1 <= len(suf) <= 3 and suf.isalpha() else ""


def par_fx(cot, est):
    """Símbolo de Yahoo para convertir entre la moneda en que cotiza (cot) y la de los estados (est).
    Devuelve (símbolo, inversa). Normal: el símbolo da «est por 1 cot». Inversa: da «cot por 1 est»."""
    a, b = PESO_MONEDA.get(cot, 0.01), PESO_MONEDA.get(est, 0.01)
    fuerte, debil, inversa = (cot, est, False) if a >= b else (est, cot, True)
    return (debil + "=X" if fuerte == "USD" else fuerte + debil + "=X"), inversa


def contexto(e, cot=None):
    """Qué símbolo se cotiza, en qué moneda y cómo se convierte el valor. Manda, en este orden: el ADR declarado
    (instrumentoCotizado), lo guardado en fuenteDatos.cotizacion (elegido a mano o resuelto solo), y el sufijo de
    la bolsa. `cot` = una cotización recién recibida ({ticker o pedido, moneda}): su moneda corrige la supuesta."""
    original, monedaE = _norm(e.get("ticker")), _norm(e.get("moneda"))
    conf = e.get("instrumentoCotizado") or EMISORES.get(original)
    adr = bool(conf and _norm(conf.get("ticker")) == original and _norm(conf.get("monedaEstados")) == monedaE
               and ok(conf.get("accionesPorUnidad")) and conf["accionesPorUnidad"] > 0)
    if adr:
        return {"ticker": original, "moneda": _norm(conf["moneda"]), "monedaEstados": monedaE, "ratio": conf["accionesPorUnidad"],
                "tickerFX": _norm(conf.get("tickerFX")), "adr": True, "cruzada": False, "fxInversa": False, "convierte": True,
                "via": "adr", "precioManual": False}
    ref = (e.get("fuenteDatos") or {}).get("cotizacion") if isinstance(e.get("fuenteDatos"), dict) else None
    ligada = isinstance(ref, dict) and bool(_norm(ref.get("ticker"))) and original in (_norm(ref.get("ticker")), _norm(ref.get("tickerAnterior")))
    # Modo «Replicar el Excel 1.0» (el ejemplo): compara precio y valor tal cual, como el Excel. Solo convierte si
    # tú eliges el símbolo a mano; ni el sufijo, ni lo que encuentre el programa, ni la cotización recibida lo cambian.
    compat = bool(e.get("compatExcel"))
    if compat and ligada and ref.get("modo") != "manual":
        ligada = False
    ticker, mon, ratio, via = original, "", 1, "directo"
    if ligada:
        ticker, mon = _norm(ref["ticker"]), _norm(ref.get("moneda"))
        r = ref.get("accionesPorUnidad")
        ratio = r if ok(r) and r > 0 else 1
        via = {"manual": "elegido", "auto": "auto"}.get(ref.get("modo"), "guardado")
    if compat and not ligada:
        mon = monedaE
    if not es_moneda(mon):
        mon = SUFIJO_MONEDA.get(sufijo(ticker), "")
        if via == "directo" and mon and mon != monedaE:
            via = "sufijo"
    if (not compat or ligada) and isinstance(cot, dict) and ticker and ticker in (_norm(cot.get("ticker")), _norm(cot.get("pedido"))) and es_moneda(_norm(cot.get("moneda"))):
        mon = _norm(cot.get("moneda"))
    if not es_moneda(mon) or not es_moneda(monedaE):
        mon = monedaE
    cruzada = mon != monedaE
    tfx, inversa = par_fx(mon, monedaE) if cruzada else ("", False)
    return {"ticker": ticker, "moneda": mon, "monedaEstados": monedaE, "ratio": ratio, "tickerFX": tfx, "adr": False,
            "cruzada": cruzada, "fxInversa": inversa, "convierte": cruzada or ratio != 1, "via": via,
            "precioManual": bool(ligada and ref.get("precioManual") is True)}


def _edad_fx(fx):
    try:
        return time.time() - time.mktime(time.strptime(str(fx.get("hora", ""))[:16], "%Y-%m-%dT%H:%M"))
    except ValueError:
        return None


def conversion(e, ctx, tasa_fx=None):
    """(factor, tasa, aviso). El valor por acción en moneda de los estados × factor = valor por título en la moneda en
    que cotiza. tasa = moneda de estados por 1 de cotización. `tasa_fx` = el precio de ctx["tickerFX"] tal cual lo
    da la fuente (si el par es inverso, aquí se voltea)."""
    if not ctx.get("convierte"):
        return 1, 1, ""
    if (dict(SEL_DEF, **(e.get("sel") or {}))).get("tipo") == "Cashflows":
        return None, None, "Selecciona Shares para comparar una valuación por %s." % ("ADR" if ctx.get("adr") else "título en otra moneda")
    if ctx["moneda"] == ctx["monedaEstados"]:
        return ctx["ratio"], 1, ""
    t = None
    if ok(tasa_fx) and tasa_fx > 0:
        t = 1 / tasa_fx if ctx.get("fxInversa") else tasa_fx
    else:
        fx = e.get("cambioCotizacion") if isinstance(e.get("cambioCotizacion"), dict) else {}
        manual = fx.get("manual") is True
        edad = _edad_fx(fx)
        if (ok(fx.get("tasa")) and fx["tasa"] > 0 and _norm(fx.get("base")) == ctx["moneda"] and _norm(fx.get("cotizada")) == ctx["monedaEstados"]
                and (manual or (_norm(fx.get("ticker")) == ctx["tickerFX"] and edad is not None and -86400 <= edad <= 7 * 86400))):
            t = fx["tasa"]
    if not ok(t) or t <= 0:
        return None, None, "Falta el tipo de cambio para convertir a %s." % ctx["moneda"]
    return ctx["ratio"] / t, t, ""


def valorar(e, tasa_fx=None, cot=None):
    """Valuación en la moneda en que cotiza (convierte si es un ADR o si la bolsa cotiza en otra moneda).
    tasa_fx = el precio de ctx["tickerFX"]; cot = cotización recién recibida (ver contexto)."""
    V = valuacion(e)
    ctx = contexto(e, cot)
    if V is None:
        return None, ctx, ""
    if not ctx["convierte"]:
        return V, ctx, ""
    f, _, aviso = conversion(e, ctx, tasa_fx)
    # sin tipo de cambio todo queda vacío (como en la app): nunca un número local bajo otra moneda
    mult = lambda v: v * f if ok(v) and f is not None else None
    esc = {}
    for k, x in V["escenarios"].items():
        esc[k] = dict(x, metodos={mm: {kk: mult(vv) for kk, vv in val.items()} for mm, val in x["metodos"].items()})
    return dict(V, escenarios=esc, iv=mult(V["iv"]), sm=mult(V["sm"])), ctx, aviso


# ------------------------------------------------------------------ razones de mercado por año (mercado_v9.js · anual)
MERCADO_SERIES = ("precio", "tasa", "cap", "pe", "ps", "pb", "pfcf", "ev", "ebitda", "evEbitda", "evSales", "ey", "fcfy", "dy", "payout")


def _mismo(meta, ctx):
    return isinstance(meta, dict) and _norm(meta.get("ticker")) == ctx["ticker"] and _norm(meta.get("moneda") or meta.get("m")) == ctx["moneda"]


def mes_cierre(e):
    cf = e.get("cierreFiscal")
    m = cf.get("mes") if isinstance(cf, dict) else None
    return int(m) if ok(m) and 1 <= m <= 12 and int(m) == m else 12


def mercado(e, precio=None, tasa_fx=None, cot=None):
    """Market cap, P/E, P/S, P/B, P/FCF, EV/EBITDA, EV/Sales y rendimientos, por año fiscal y «Hoy».

    Cada año usa el cierre del mes en que acaba el año fiscal (e["preciosMes"], cierres mensuales de la misma
    acción y moneda). Los cierres de Yahoo ya vienen ajustados por splits: si las acciones de un año están como se
    reportaron antes del split, se llevan a la base de hoy para que precio × acciones sea el valor real de ese año.
    «Hoy» = `precio` (en la moneda en que cotiza) con el último año fiscal. Montos en la escala de los estados."""
    anios, c = base(e)
    n = len(anios)
    esc = e.get("escala") or 1
    ctx = contexto(e, cot)
    mes = mes_cierre(e)
    meta = e.get("preciosMesMeta") if isinstance(e.get("preciosMesMeta"), dict) else {}
    pm, diario = {}, {}
    if _mismo(meta, ctx):
        for p in e.get("preciosMes") or []:
            if isinstance(p, dict) and ok(p.get("c")) and isinstance(p.get("f"), str):
                pm[p["f"][:7]] = p["c"]
    if _mismo(e.get("preciosMeta"), ctx):
        for p in sorted((x for x in e.get("precios") or [] if isinstance(x, dict) and ok(x.get("c")) and isinstance(x.get("f"), str)), key=lambda x: x["f"]):
            diario[p["f"][:7]] = p["c"]  # el último cierre de cada mes
    splits = [(s["f"], s["r"]) for s in (meta.get("splits") or []) if isinstance(s, dict) and isinstance(s.get("f"), str) and ok(s.get("r")) and s["r"] > 0] if _mismo(meta, ctx) else []
    fxm = {}
    mfx = e.get("cambioMesMeta") if isinstance(e.get("cambioMesMeta"), dict) else {}
    if ctx["cruzada"] or (ctx["adr"] and ctx["moneda"] != ctx["monedaEstados"]):
        if _norm(mfx.get("ticker")) == ctx["tickerFX"]:
            for p in e.get("cambioMes") or []:
                if isinstance(p, dict) and ok(p.get("c")) and p["c"] > 0 and isinstance(p.get("f"), str):
                    fxm[p["f"][:7]] = p["c"]
    misma = ctx["moneda"] == ctx["monedaEstados"]
    clave = ["%s-%02d" % (a, mes) for a in anios]
    F = []
    for k in clave:
        f = 1.0
        for fecha, r in splits:
            if fecha[:7] > k:
                f *= r
        F.append(f)
    # acciones en la base de hoy (de la más reciente hacia atrás, la opción que da la serie más continua)
    acc, sig = [None] * n, None
    for i in range(n - 1, -1, -1):
        s = c["shares"][i]
        if not ok(s) or s <= 0:
            continue
        if F[i] == 1:
            acc[i] = s
        elif sig is None:
            acc[i] = s * F[i]
        else:
            acc[i] = s * F[i] if abs(math.log(s * F[i] / sig)) < abs(math.log(s / sig)) else s
        sig = acc[i]
    padj, tasa = [], []
    for i, k in enumerate(clave):
        p = pm.get(k)
        padj.append(p if ok(p) else diario.get(k))
        if misma:
            tasa.append(1)
        else:
            x = fxm.get(k)
            tasa.append((1 / x if ctx["fxInversa"] else x) if ok(x) and x > 0 else None)
    # «Hoy»: el precio de ahora con el último año fiscal
    f_hoy, t_hoy, _ = conversion(dict(e, sel=dict(e.get("sel") or {}, tipo="Shares")), ctx, tasa_fx)
    padj.append(precio if ok(precio) and precio > 0 else None)
    tasa.append(t_hoy if ok(t_hoy) else None)
    pos = lambda v: v if ok(v) and v > 0 else None
    out = {k: [] for k in MERCADO_SERIES}
    aprox = []
    for j in range(n + 1):
        i = min(j, n - 1)
        g = (lambda k: c[k][i]) if n else (lambda k: None)
        a = acc[i] if n else None
        s = c["shares"][i] if n else None
        p, t = padj[j], tasa[j]
        p_est = p * t / ctx["ratio"] if ok(p) and ok(t) else None            # precio por acción en moneda de los estados
        cap = p_est * a / esc if ok(p_est) and ok(a) else None
        ni, rev, eq, fcf, tl, cash, op, da, dv = g("ni"), g("rev"), g("eq"), g("fcf"), g("tl"), g("cash"), g("opInc"), g("da"), g("div")
        if not ok(op):  # sin utilidad de operación: utilidad neta + impuestos + intereses
            tx, it = g("tax"), g("int")
            op = ni + tx + (abs(it) if ok(it) else 0) if ok(ni) and ok(tx) else None
            if j < n and ok(op) and ok(da):
                aprox.append(anios[i])
        ev = cap + tl - cash if ok(cap) and ok(tl) and ok(cash) else None
        ebitda = op + abs(da) if ok(op) and ok(da) else None
        pago = (-dv if dv else 0) if ok(dv) else None
        out["precio"].append(p * a / s if ok(p) and ok(a) and ok(s) and s > 0 else None)   # como cotizaba ese año
        out["tasa"].append(t)
        out["cap"].append(cap)
        out["pe"].append(div(cap, pos(ni)))
        out["ps"].append(div(cap, pos(rev)))
        out["pb"].append(div(cap, pos(eq)))
        out["pfcf"].append(div(cap, pos(fcf)))
        out["ev"].append(ev)
        out["ebitda"].append(ebitda)
        out["evEbitda"].append(div(ev, pos(ebitda)))
        out["evSales"].append(div(ev, pos(rev)))
        out["ey"].append(div(ni, pos(cap)))
        out["fcfy"].append(div(fcf, pos(cap)))
        out["dy"].append(div(pago, pos(cap)))
        out["payout"].append(div(pago, pos(ni)))
    falta = []
    if not ctx["ticker"]:
        falta.append("Falta el ticker.")
    elif not pm and not diario:
        falta.append("Falta el histórico de precios de %s: se descarga solo con el programa abierto." % ctx["ticker"])
    if not misma and not fxm:
        falta.append("Falta el histórico del tipo de cambio %s/%s para los años pasados." % (ctx["moneda"], ctx["monedaEstados"]))
    if not ok(padj[n]):
        falta.append("Sin precio de hoy.")
    if aprox:
        falta.append("EBITDA de %s aproximado: utilidad neta + impuestos + intereses + D&A (la empresa no reporta utilidad de operación)." % ", ".join(aprox))
    return dict(out, lab=anios + ["Hoy"], anios=anios, mes=mes, acciones=acc + [acc[n - 1] if n else None],
                ajuste=[bool(ok(acc[i]) and acc[i] != c["shares"][i]) for i in range(n)] + [False],
                moneda=ctx["moneda"], monedaEstados=ctx["monedaEstados"], ticker=ctx["ticker"], falta=falta)


# ------------------------------------------------------------------ fundamentales para las pantallas
def cagr(serie, atras):
    s = [x for x in serie]
    if len(s) - 1 - atras < 0:
        return None
    a, b = s[-1], s[-1 - atras]
    r = div(a, b)
    if r is None or r <= 0:
        return None
    return r ** (1 / atras) - 1


def fundamentales(e):
    anios, c = base(e)
    esc = e.get("escala") or 1

    def ultimo(k):
        for i in range(len(anios) - 1, -1, -1):
            if ok(c[k][i]) and c[k][i] != 0:
                return i
        return None

    filas = []
    for k, nombre, monto in (("rev", "Ingresos", True), ("gp", "Utilidad bruta", True), ("opInc", "Utilidad de operación", True),
                             ("ni", "Utilidad neta", True), ("fcf", "Free cash flow", True), ("shares", "Acciones", False)):
        i = ultimo(k)
        serie = c[k]
        filas.append({"k": k, "nombre": nombre, "valor": (serie[i] * (esc if monto else 1)) if i is not None else None,
                      "anio": anios[i] if i is not None else None, "yoy": cagr(serie[: i + 1], 1) if i is not None else None,
                      "cagr5": cagr(serie[: i + 1], min(5, i)) if i else None, "serie": serie})
    i = len(anios) - 1
    g = lambda k: c[k][i] if i >= 0 else None
    razones = [("Margen bruto", div(g("gp"), g("rev")), "%"), ("Margen neto", div(g("ni"), g("rev")), "%"),
               ("ROE", div(g("ni"), g("eq")), "%"), ("Deuda / capital", div(g("tl"), g("eq")), "x"),
               ("Liquidez corriente", div(g("ca"), g("cl")), "x"), ("FCF / utilidad", div(g("fcf"), g("ni")), "%")]
    return {"anios": anios, "filas": filas, "razones": razones}
