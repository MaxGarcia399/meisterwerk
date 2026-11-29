# -*- coding: utf-8 -*-
"""Meisterwerk · patrimonio, rendimiento y plan de ventas (Inicio v2).

Todo sale de tu cartera (`cartera.py`) y de los precios que ya tiene en memoria `mapa.Vivo`: aquí no se pide nada a
internet ni se espera. Lo que no se puede valuar (falta un precio o un tipo de cambio de esa fecha) va en None y un
aviso dice qué falta. Los impuestos los calcula `impuestos.py`; aquí solo se le pregunta.

Qué es exacto y qué es estimado:
  · Posiciones, costo, ventas y dividendos: exactos, de tus operaciones (con el tipo de cambio que capturaste).
  · Valor de hoy: precio de mercado y tipo de cambio de mercado de este momento.
  · Valor en fechas pasadas: cierre de ese día (o del fin de mes más cercano si es de hace más de 2 años) y tipo de
    cambio de mercado de esa fecha (no el del DOF).
  · Lo aportado: tus depósitos menos tus retiros. Si no los registraste, se supone que pusiste lo que faltaba para
    cada compra (y lo dice un aviso).
"""
import datetime

import cartera as CAR

ok = CAR.ok
RANGOS = ("1M", "3M", "6M", "1A", "3A", "5A", "TODO")
REFERENCIA = ("^GSPC", "S&P 500 (solo precio, en dólares, sin dividendos)")
UMBRAL_CONCENTRACION = 25.0


def _hoy():
    return datetime.date.today()


def _simbolo(vivo, ticker):
    """El símbolo con el que la fuente conoce a un ticker (WALMEX → WALMEX.MX), si ya se resolvió."""
    q = vivo.cot(ticker) or {}
    return str(q.get("ticker_usado") or q.get("ticker") or ticker).upper()


def preparar(c, vivo, historia=False, referencia=False):
    """Encarga (sin esperar) los precios, tipos de cambio e historia que hacen falta para valuar la cartera."""
    local = CAR.moneda_local(c)
    pos = CAR.resumen(c)["posiciones"]
    tickers = sorted({p["ticker"] for p in pos})
    vivo.pedir(tickers, {p["ticker"]: {"moneda": p["moneda"]} for p in pos})
    monedas = {p["moneda"] for p in pos} | {q["moneda"] for q in c.get("cuentas") or []}
    monedas |= {(vivo.cot(t) or {}).get("moneda") for t in tickers}
    pares = [(m, local) for m in monedas if m and m != local]
    vivo.pedir_fx(pares)
    if referencia:
        vivo.pedir([REFERENCIA[0]])
    if historia:
        todos = {o["ticker"] for o in c.get("operaciones") or [] if o["ticker"]}
        vivo.pedir(sorted(todos - set(tickers)), {o["ticker"]: {"moneda": o["moneda"]} for o in c.get("operaciones") or [] if o["ticker"]})
        monedas |= {o["moneda"] for o in c.get("operaciones") or []}
        import valuacion as VAL
        fx = [VAL.par_fx(m, local)[0] for m in monedas if m and m != local]
        vivo.pedir_historia([_simbolo(vivo, t) for t in sorted(todos)] + fx + ([REFERENCIA[0]] if referencia else []))


def cuentas(c, vivo, res=None):
    """Resumen por cuenta con precios de hoy (ver cartera.resumen_cuentas)."""
    return CAR.resumen_cuentas(c, lambda t, m: vivo.cot(t), vivo.fx, res)


# ---------------------------------------------------------------- lo aportado
def _local(o, monto, local, vivo):
    """Un importe de una operación en tu moneda: con el tipo de cambio que capturaste; si falta, el de mercado de ese día."""
    if o["moneda"] == local:
        return monto
    if ok(o.get("tc")):
        return monto * o["tc"]
    t = vivo.cierre_fx(o["moneda"], local, o["fecha"])
    return monto * t if ok(t) else None


def aportado(c, vivo, hasta=None):
    """(lo que has puesto hasta esa fecha en tu moneda, o None si falta un tipo de cambio; avisos).
    Depósitos − retiros. En una cuenta donde el efectivo calculado sale negativo (faltan depósitos), lo que falta se
    cuenta como aportado: es dinero que tuviste que poner para comprar. Con saldo declarado, la diferencia entre
    tu saldo y lo que suman tus movimientos también se cuenta como aportado."""
    local = CAR.moneda_local(c)
    total, avisos = 0.0, []
    for q in c.get("cuentas") or []:
        dep = mov = mov_dec = 0.0
        falta, hay_dep = False, False
        dec = q.get("efectivo") if isinstance(q.get("efectivo"), dict) else None
        for o in c.get("operaciones") or []:
            if o["cuenta"] != q["id"]:
                continue
            m = CAR.movimiento_efectivo(o, dict(q, moneda=o["moneda"]), local)     # en la moneda de la operación
            ml = _local(o, m, local, vivo)
            if ml is None:
                falta = True
                continue
            if dec and o["fecha"] <= dec["fecha"]:
                mov_dec += m if o["moneda"] == q["moneda"] else 0.0
            if hasta and o["fecha"] > hasta:
                continue
            if o["tipo"] in CAR.TIPOS_EFECTIVO:
                dep += ml
                hay_dep = True
            mov += ml
        if falta:
            return None, ["Falta el tipo de cambio de alguna operación de «%s»: no pude sumar lo aportado." % q["nombre"]]
        if dec:
            t = vivo.cierre_fx(q["moneda"], local, dec["fecha"]) or vivo.fx(q["moneda"], local)
            imp = dec["saldo"] - mov_dec
            if abs(imp) > 0.005:
                if not ok(t):
                    return None, ["Falta el tipo de cambio %s→%s para sumar lo aportado en «%s»." % (q["moneda"], local, q["nombre"])]
                dep += imp * t
                avisos.append("En «%s» tu saldo declarado no sale de tus movimientos: la diferencia (%s %s) se cuenta como dinero que aportaste."
                              % (q["nombre"], CAR._dinero(imp), q["moneda"]))
        elif mov < -0.005:
            dep += -mov
            if not hay_dep:
                avisos.append("En «%s» no registraste depósitos: lo aportado se toma de lo que gastaste en compras (menos ventas y dividendos)." % q["nombre"])
        total += dep
    return total, avisos


# ---------------------------------------------------------------- valor en una fecha
def valor_en(c, vivo, fecha, hoy=None):
    """Foto de la cartera a una fecha: {valor, invertido, efectivo, sin_vender, falta: [tickers], por: {(cuenta, ticker): {...}}}.
    Para hoy usa la cotización en vivo; para fechas pasadas, el cierre y el tipo de cambio de esa fecha."""
    hoy = hoy or _hoy()
    local = CAR.moneda_local(c)
    f = fecha.isoformat() if isinstance(fecha, datetime.date) else str(fecha)[:10]
    es_hoy = f >= hoy.isoformat()
    res = CAR.resumen(c, hasta=None if es_hoy else f)
    inv, sin, falta, por = 0.0, 0.0, [], {}
    for p in res["posiciones"]:
        q = vivo.cot(p["ticker"]) or {}
        mon = q.get("moneda") or p["moneda"]
        if es_hoy:
            precio, t = q.get("precio"), vivo.fx(mon, local)
        else:
            cz = vivo.cierre(_simbolo(vivo, p["ticker"]), f)
            precio, t = (cz[0] if cz else None), vivo.cierre_fx(mon, local, f)
        if not ok(precio) or not ok(t):
            falta.append(p["ticker"])
            continue
        v = p["acciones"] * precio * t
        g = None if p["costo_local"] is None else v - p["costo_local"]
        inv += v
        sin += g or 0.0
        por[(p["cuenta"], p["ticker"])] = {"valor": v, "sin_vender": g, "acciones": p["acciones"], "moneda": mon}
    ef, falta_fx = 0.0, False
    cash = CAR.efectivo(c, hasta=None if es_hoy else f)
    for q in c.get("cuentas") or []:
        s = cash[q["id"]]["saldo"]
        if abs(s) <= 0.005:
            continue
        t = vivo.fx(q["moneda"], local) if es_hoy else vivo.cierre_fx(q["moneda"], local, f)
        if not ok(t):
            falta_fx = True
            continue
        ef += max(s * t, 0.0) if cash[q["id"]]["declarado"] is None else s * t
    listo = not falta and not falta_fx
    return {"f": f, "valor": inv + ef if listo else None, "invertido": inv if not falta else None, "efectivo": ef if not falta_fx else None,
            "sin_vender": sin if not falta else None, "falta": sorted(set(falta)), "por": por, "res": res}


def _fin_de_mes(d):
    return (d.replace(day=28) + datetime.timedelta(days=4)).replace(day=1) - datetime.timedelta(days=1)


def _fechas(rango, primera, hoy):
    """Las fechas de la gráfica: diarias en 1M, semanales en 3M, fin de mes en lo demás; la última siempre es hoy."""
    r = str(rango or "1A").upper()
    if r not in RANGOS:
        raise CAR.ErrorCartera("El rango debe ser 1M, 3M, 6M, 1A, 3A, 5A o Todo.")
    if r in ("1M", "3M"):
        paso, n = (1, 31) if r == "1M" else (7, 13)
        fs = [hoy - datetime.timedelta(days=paso * i) for i in range(n, 0, -1)]
    else:
        meses = {"6M": 6, "1A": 12, "3A": 36, "5A": 60}.get(r)
        d = _fin_de_mes(hoy.replace(day=1) - datetime.timedelta(days=1))
        fs = []
        while (meses is None or len(fs) < meses) and (primera is None or d >= primera.replace(day=1)) and len(fs) < 480:
            fs.append(d)
            d = _fin_de_mes(d.replace(day=1) - datetime.timedelta(days=1))
        fs.reverse()
    fs = [f for f in fs if primera is None or f >= primera] if r in ("1M", "3M") else fs
    return r, fs + [hoy]


def _dietz(v0, v1, flujos):
    """(ganancia, % de rendimiento) de un periodo, quitando lo que metiste o sacaste (Dietz simple: los flujos a medio periodo)."""
    if not ok(v0) or not ok(v1) or not ok(flujos):
        return None, None
    g = v1 - v0 - flujos
    base = v0 + flujos / 2.0
    return g, (g / base * 100 if base > 0 else None)


def patrimonio(c, vivo, rango="1A", sectores=None, hoy=None):
    """Cómo ha crecido tu patrimonio (invertido + efectivo) contra lo que has aportado, cómo está repartido y la
    empresa que más pesa. `sectores` = {ticker: sector} (del perfil de cada análisis)."""
    hoy = hoy or _hoy()
    local = CAR.moneda_local(c)
    ops = c.get("operaciones") or []
    primera = datetime.date.fromisoformat(min(o["fecha"] for o in ops)) if ops else None
    r, fechas = _fechas(rango, primera, hoy)
    avisos, puntos, faltan = [], [], set()
    for f in fechas if ops or any(isinstance(q.get("efectivo"), dict) for q in c.get("cuentas") or []) else [hoy]:
        v = valor_en(c, vivo, f, hoy)
        ap, av = aportado(c, vivo, v["f"] if f != hoy else None)
        faltan |= set(v["falta"])
        puntos.append({"f": v["f"], "valor": _r(v["valor"]), "aportado": _r(ap), "efectivo": _r(v["efectivo"]), "invertido": _r(v["invertido"])})
        if f == hoy:
            ultimo, ap_hoy = v, ap
            for a in av:
                if a not in avisos:
                    avisos.append(a)
    if faltan:
        avisos.append("Sin precio (de hoy o de alguna fecha pasada) de %s: esos puntos de la gráfica quedan vacíos." % ", ".join(sorted(faltan)))
    completo = all(p["valor"] is not None and p["aportado"] is not None for p in puntos)
    valor = ultimo["valor"]
    gan = valor - ap_hoy if ok(valor) and ok(ap_hoy) else None
    # movimiento de hoy: lo que cambió cada posición contra su cierre anterior
    dia, dia_ok = 0.0, bool(ultimo["por"])
    for (cta, tk), d in ultimo["por"].items():
        q = vivo.cot(tk) or {}
        if ok(q.get("previo")) and q["previo"] > 0 and ok(q.get("precio")):
            dia += d["valor"] * (1 - q["previo"] / q["precio"])
        else:
            dia_ok = False
    dia = dia if dia_ok and ok(valor) else None
    # 12 meses
    hace = hoy - datetime.timedelta(days=365)
    v0 = valor_en(c, vivo, hace, hoy)["valor"] if primera and primera <= hace else (0.0 if primera else None)
    ap0 = aportado(c, vivo, hace.isoformat())[0] if primera and primera <= hace else 0.0
    g12, p12 = _dietz(v0, valor, (ap_hoy - ap0) if ok(ap_hoy) and ok(ap0) else None)
    # reparto
    rc = cuentas(c, vivo, ultimo["res"])
    nombre = {q["id"]: (q.get("abrev") or q["nombre"]) for q in c.get("cuentas") or []}
    por_cuenta, por_moneda, por_sector, por_ticker = {}, {}, {}, {}
    ef_total = 0.0
    for fila in rc["cuentas"]:
        if fila["total_local"]:
            por_cuenta[nombre[fila["id"]]] = fila["total_local"]
        e = (fila["total_local"] or 0.0) - (fila["invertido_local"] or 0.0)
        if e > 0.005:
            ef_total += e
            por_moneda[fila["moneda"]] = por_moneda.get(fila["moneda"], 0.0) + e
    for (cta, tk), d in ultimo["por"].items():
        por_moneda[d["moneda"]] = por_moneda.get(d["moneda"], 0.0) + d["valor"]
        s = (sectores or {}).get(tk) or "Sin clasificar"
        por_sector[s] = por_sector.get(s, 0.0) + d["valor"]
        por_ticker[tk] = por_ticker.get(tk, 0.0) + d["valor"]
    if ef_total > 0.005:
        por_sector["Efectivo"] = ef_total

    def partes(d):
        tot = sum(d.values())
        return [{"k": k, "pct": round(v / tot * 100, 1), "valor": _r(v)} for k, v in sorted(d.items(), key=lambda x: -x[1])] if tot > 0 else []

    inv_hoy = sum(por_ticker.values())
    reparto = {"cuenta": partes(por_cuenta), "tipo": partes({k: v for k, v in (("Acciones", inv_hoy), ("Efectivo", ef_total)) if v > 0.005}),
               "moneda": partes(por_moneda), "sector": partes(por_sector)}
    conc = None
    if por_ticker and ok(valor) and valor > 0:
        tk = max(por_ticker, key=por_ticker.get)
        pct = round(por_ticker[tk] / valor * 100, 1)
        conc = {"ticker": tk, "pct": pct, "alerta": pct >= UMBRAL_CONCENTRACION, "umbral": UMBRAL_CONCENTRACION}
    for fila in rc["cuentas"]:
        for a in fila["avisos"]:
            if a not in avisos:
                avisos.append(a)
    return {"moneda": local, "rango": r, "puntos": puntos,
            "hoy": {"valor": _r(valor), "invertido": _r(ultimo["invertido"]), "efectivo": _r(ultimo["efectivo"]), "aportado": _r(ap_hoy),
                    "ganancia": _r(gan), "pct": round(gan / ap_hoy * 100, 2) if ok(gan) and ok(ap_hoy) and ap_hoy > 0 else None,
                    "dia": _r(dia), "dia_pct": round(dia / (valor - dia) * 100, 2) if ok(dia) and valor - dia > 0 else None,
                    "doce_meses": {"ganancia": _r(g12), "pct": round(p12, 2) if ok(p12) else None}},
            "reparto": reparto, "concentracion": conc, "cuentas": rc["cuentas"], "completo": completo and rc["patrimonio"]["completo"], "avisos": avisos,
            "nota": "El rendimiento de 12 meses quita lo que metiste o sacaste (método Dietz simple). Las fechas pasadas usan el cierre y el tipo de "
                    "cambio de mercado de ese día."}


def _r(x):
    return round(x, 2) + 0.0 if ok(x) else None


# ---------------------------------------------------------------- rendimiento
def rendimiento(c, vivo, anio=None, IMP=None, hoy=None):
    """Lo que ganaste cada mes, separado en: sube el valor de lo que tienes, ventas (ganancia realizada) y dividendos;
    qué empresa lo explica; y los números grandes. total = sube_valor + ventas + dividendos."""
    hoy = hoy or _hoy()
    local = CAR.moneda_local(c)
    if anio:
        anio = int(anio)
        meses = [(anio, m) for m in range(1, 13) if (anio, m) <= (hoy.year, hoy.month)]
    else:
        meses, a, m = [], hoy.year, hoy.month
        for _ in range(12):
            meses.append((a, m))
            a, m = (a, m - 1) if m > 1 else (a - 1, 12)
        meses.reverse()
    res = CAR.resumen(c)
    fotos = {}

    def foto(d):
        k = d.isoformat()
        if k not in fotos:
            fotos[k] = valor_en(c, vivo, d, hoy)
        return fotos[k]

    filas, avisos, faltan = [], [], set()
    for a, m in meses:
        ini = datetime.date(a, m, 1) - datetime.timedelta(days=1)
        fin = min(_fin_de_mes(datetime.date(a, m, 1)), hoy)
        f0, f1 = foto(ini), foto(fin)
        faltan |= set(f0["falta"]) | set(f1["falta"])
        clave = "%04d-%02d" % (a, m)
        ven = [v for v in res["ventas"] if v["fecha"][:7] == clave]
        div = [d for d in res["dividendos"] if d["fecha"][:7] == clave]
        sin_tc = any(v["ganancia_local"] is None for v in ven) or any(d["neto_local"] is None for d in div)
        ventas = sum(v["ganancia_local"] or 0.0 for v in ven)
        dividendos = sum(d["neto_local"] or 0.0 for d in div)
        sube = f1["sin_vender"] - f0["sin_vender"] if ok(f1["sin_vender"]) and ok(f0["sin_vender"]) else None
        filas.append({"m": clave, "sube_valor": _r(sube), "ventas": _r(ventas), "dividendos": _r(dividendos),
                      "total": _r(sube + ventas + dividendos) if ok(sube) and not sin_tc else None})
    # por empresa, en todo el periodo
    emp = {}
    if meses:
        ini = datetime.date(meses[0][0], meses[0][1], 1) - datetime.timedelta(days=1)
        f0, f1 = foto(ini), foto(hoy if (meses[-1][0], meses[-1][1]) == (hoy.year, hoy.month) else _fin_de_mes(datetime.date(meses[-1][0], meses[-1][1], 1)))
        d0, d1 = ini.isoformat(), f1["f"]
        for k in set(f0["por"]) | set(f1["por"]):
            a, b = f0["por"].get(k), f1["por"].get(k)
            if (a and a["sin_vender"] is None) or (b and b["sin_vender"] is None) or k[1] in f0["falta"] or k[1] in f1["falta"]:
                emp[k] = None
                continue
            emp[k] = (b["sin_vender"] if b else 0.0) - (a["sin_vender"] if a else 0.0)
        for t in f0["falta"] + f1["falta"]:
            for p in f0["res"]["posiciones"] + f1["res"]["posiciones"]:
                if p["ticker"] == t:
                    emp[(p["cuenta"], t)] = None
        for v in res["ventas"]:
            if d0 < v["fecha"] <= d1:
                k = (v["cuenta"], v["ticker"])
                emp[k] = None if (k in emp and emp[k] is None) or v["ganancia_local"] is None else emp.get(k, 0.0) + v["ganancia_local"]
        for d in res["dividendos"]:
            if d0 < d["fecha"] <= d1:
                k = (d["cuenta"], d["ticker"])
                emp[k] = None if (k in emp and emp[k] is None) or d["neto_local"] is None else emp.get(k, 0.0) + d["neto_local"]
    empresas = sorted(({"ticker": k[1], "cuenta": k[0], "ganancia_local": _r(v)} for k, v in emp.items()),
                      key=lambda x: (x["ganancia_local"] is None, -(x["ganancia_local"] or 0.0)))
    if faltan:
        avisos.append("Sin historia de precios de %s: los meses que la tocan quedan vacíos." % ", ".join(sorted(faltan)))
    ahora = foto(hoy)
    a_kpi = anio or hoy.year
    realizado_total = sum(v["ganancia_local"] or 0.0 for v in res["ventas"]) + sum(d["neto_local"] or 0.0 for d in res["dividendos"])
    realizado = (sum(v["ganancia_local"] or 0.0 for v in res["ventas"] if v["fecha"][:4] == str(a_kpi))
                 + sum(d["neto_local"] or 0.0 for d in res["dividendos"] if d["fecha"][:4] == str(a_kpi)))
    sin_vender = ahora["sin_vender"]
    imp = None
    if IMP is not None:
        try:
            imp = (IMP.calcular(c, a_kpi).get("totales") or {}).get("impuesto")
        except Exception:  # noqa: BLE001 — sin impuestos, lo demás sale igual
            imp = None
    # 12 meses de tu cartera y de la referencia
    hace = hoy - datetime.timedelta(days=365)
    ops = c.get("operaciones") or []
    primera = datetime.date.fromisoformat(min(o["fecha"] for o in ops)) if ops else None
    p12 = None
    if primera:
        v0 = valor_en(c, vivo, hace, hoy)["valor"] if primera <= hace else 0.0
        ap1, ap0 = aportado(c, vivo)[0], (aportado(c, vivo, hace.isoformat())[0] if primera <= hace else 0.0)
        p12 = _dietz(v0, ahora["valor"], (ap1 - ap0) if ok(ap1) and ok(ap0) else None)[1]
    ref = None
    q, c0 = vivo.cot(REFERENCIA[0]), vivo.cierre(REFERENCIA[0], hace)
    if q and ok(q.get("precio")) and c0:
        ref = {"nombre": REFERENCIA[1], "pct_12m": round((q["precio"] / c0[0] - 1) * 100, 2)}
    return {"moneda": local, "anio": anio, "meses": filas, "empresas": empresas,
            "kpis": {"ganancia_total": _r(sin_vender + realizado_total) if ok(sin_vender) else None, "pct_12m": round(p12, 2) if ok(p12) else None,
                     "realizado": _r(realizado), "realizado_anio": a_kpi, "sin_vender": _r(sin_vender), "impuesto_estimado": imp, "referencia": ref},
            "avisos": avisos,
            "nota": "«Sube el valor» es el cambio en la ganancia sin vender de lo que tienes; «ventas» es la ganancia de lo que vendiste "
                    "(contra tu costo promedio, sin inflación); «dividendos», lo que cobraste ya sin retenciones."}


# ---------------------------------------------------------------- si vendieras hoy
def vender_hoy(c, vivo, IMP, estados=None, hoy=None, tablas=None):
    """Por empresa: cuánto vale, cuánto impuesto causaría venderla HOY completa y cuánto te queda.
    El impuesto es la diferencia entre el impuesto del año con esa venta y sin ella (motor de impuestos.py), con el
    precio y el tipo de cambio de mercado de este momento. `estados` = {ticker: fila del mapa} para saber si ya llegó a tu venta."""
    hoy = hoy or _hoy()
    local = CAR.moneda_local(c)
    res = CAR.resumen(c)
    base = IMP.calcular(c, hoy.year, tablas) if IMP is not None else None
    grupos = {}
    for p in res["posiciones"]:
        grupos.setdefault(p["ticker"], []).append(p)
    filas, todas, vale_total = [], [], 0.0
    completo = True
    for tk in sorted(grupos):
        q = vivo.cot(tk) or {}
        mon = q.get("moneda") or grupos[tk][0]["moneda"]
        t = vivo.fx(mon, local)
        fm = (estados or {}).get(tk) or {}
        fila = {"ticker": tk, "cuentas": [p["cuenta"] for p in grupos[tk]], "acciones": sum(p["acciones"] for p in grupos[tk]),
                "precio": q.get("precio"), "moneda": mon, "vale_local": None, "ganancia_local": None, "impuesto": None, "te_queda": None,
                "plan": "mantener", "motivo": "", "venta": fm.get("venta")}
        if not ok(q.get("precio")) or not ok(t):
            fila["motivo"] = "Sin precio de hoy (o sin tipo de cambio): no puedo decir cuánto vale."
            completo = False
            filas.append(fila)
            continue
        vale = fila["acciones"] * q["precio"] * t
        costos = [p["costo_local"] for p in grupos[tk]]
        gan = None if any(x is None for x in costos) else vale - sum(costos)
        ventas = [{"ticker": tk, "cuenta": p["cuenta"], "cantidad": p["acciones"], "precio": q["precio"], "fecha": hoy.isoformat(),
                   "moneda": mon, "tc": t} for p in grupos[tk]]
        imp = None
        if IMP is not None:
            try:
                imp = IMP.impuesto_marginal(c, ventas, hoy.year, tablas, base)[0]
            except Exception:  # noqa: BLE001
                imp = None
        todas += ventas
        vale_total += vale
        fila.update({"vale_local": _r(vale), "ganancia_local": _r(gan), "impuesto": imp, "te_queda": _r(vale - imp) if imp is not None else None})
        if fm.get("estado") == "venta":
            fila["plan"], fila["motivo"] = "vender", "Ya llegó a tu precio de venta (%s)." % CAR._dinero(fm.get("venta") or 0)
        elif imp is not None and imp < -0.005:
            fila["plan"], fila["motivo"] = "perdida_que_compensa", "Va en pérdida: venderla este año baja tu impuesto en %s %s." % (CAR._dinero(-imp), local)
        elif ok(gan) and gan < 0:
            fila["motivo"] = "Va en pérdida, pero hoy no tienes ganancias del mismo tipo de donde restarla."
        elif ok(fm.get("venta")) and fm["venta"] > 0:
            fila["motivo"] = "Le falta %s %% para tu precio de venta." % CAR._corto(round((fm["venta"] / q["precio"] - 1) * 100, 1))
        elif imp is None:
            fila["motivo"] = "No pude estimar su impuesto: faltan datos (revisa Impuestos)."
        else:
            fila["motivo"] = "Sin precio de venta: aún no la valúas."
        filas.append(fila)
    imp_total = None
    if IMP is not None and todas and completo:
        try:
            imp_total = IMP.impuesto_marginal(c, todas, hoy.year, tablas, base)[0]
        except Exception:  # noqa: BLE001
            imp_total = None
    rc = cuentas(c, vivo, res)
    ef = rc["patrimonio"]["efectivo_local"] if rc["patrimonio"]["completo"] else None
    ideas = ["Vender %s este año te ahorra %s %s de impuesto." % (f["ticker"], CAR._dinero(-f["impuesto"]), local)
             for f in filas if f["plan"] == "perdida_que_compensa"]
    return {"moneda": local, "posiciones": filas,
            "total": {"vale_local": _r(vale_total) if completo else None, "efectivo_local": _r(ef), "impuesto": imp_total,
                      "te_queda": _r(vale_total + (ef or 0.0) - imp_total) if completo and imp_total is not None else None},
            "ideas": ideas, "completo": completo,
            "nota": "Estimado: el impuesto de cada renglón es cuánto sube (o baja) tu impuesto del año si vendes HOY toda esa posición, con el precio "
                    "y el tipo de cambio de mercado de este momento y las reglas de tu residencia fiscal. Vender varias a la vez no siempre suma "
                    "igual: por eso el total se calcula aparte. " + (getattr(IMP, "NOTA", "") if IMP is not None else "")}
