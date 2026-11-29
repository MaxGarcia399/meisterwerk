# -*- coding: utf-8 -*-
"""Motor de estimación de impuestos de inversiones (acciones y dividendos).

Solo usa la biblioteca estándar (Python 3.9+). Es una herramienta para ESTIMAR:
todo resultado lleva la nota de que no es asesoría fiscal.

Reglas: deliverables/meisterwerk/investigacion/Impuestos_inversiones_v1.md.
Donde esa investigación dice «sin confirmar» o «interpretación», aquí se aplica la
lectura que ahí se describe y el resultado trae un aviso que lo dice.

Uso:
    import impuestos
    r = impuestos.calcular(cartera, 2026)        # impuestos del año
    p = impuestos.posiciones(cartera)            # lo que se tiene hoy

`cartera` es un dict con: perfil, cuentas, valores y operaciones (ver README o las
pruebas en tests/test_impuestos.py).

Motores según perfil["residencia"]:
    MX  art. 129 (10 %, costo promedio con INPC), régimen general (no SIC) y dividendos.
    US  lotes FIFO o específicos, corto/largo plazo, wash sale, tope de pérdidas.
    ES  FIFO global, regla de recompra (2 meses / 1 año), base del ahorro.
"""

import calendar
import datetime
import json
import os
from decimal import Decimal, ROUND_DOWN

NOTA = ("Estimado con fines informativos. No es asesoría fiscal: revisa los números "
        "con tu contador antes de declarar o pagar.")

MONEDAS = {"MX": "MXN", "US": "USD", "ES": "EUR"}
TIPOS_OPERACION = ("compra", "venta", "dividendo")
TIPOS_EFECTIVO = ("deposito", "retiro")  # movimientos de efectivo de la cartera: el motor los ignora
EPS = 1e-9  # tolerancia para cantidades de acciones (hay acciones fraccionadas)

_AQUI = os.path.dirname(os.path.abspath(__file__))
RUTA_TABLAS = os.path.join(_AQUI, "tablas_fiscales.json")
_tablas_cache = None


# ───────────────────────── utilidades ─────────────────────────

def cargar_tablas(ruta=None):
    """Lee tablas_fiscales.json (el que está junto a este archivo si no se da ruta)."""
    global _tablas_cache
    if ruta is None:
        if _tablas_cache is None:
            with open(RUTA_TABLAS, encoding="utf-8") as f:
                _tablas_cache = json.load(f)
        return _tablas_cache
    with open(ruta, encoding="utf-8") as f:
        return json.load(f)


def _tablas_efectivas(tablas):
    """Tablas por defecto + los bloques que mande quien llama (los suyos ganan)."""
    try:
        base = dict(cargar_tablas())
    except (OSError, ValueError):
        base = {}
    if tablas:
        base.update(tablas)
    return base


def _fecha(v):
    """Convierte 'AAAA-MM-DD' a fecha. Devuelve None si no se puede leer."""
    if isinstance(v, datetime.datetime):
        return v.date()
    if isinstance(v, datetime.date):
        return v
    try:
        return datetime.date.fromisoformat(str(v)[:10])
    except (TypeError, ValueError):
        return None


def _num(v, defecto=0.0):
    """Número o el valor por defecto si viene vacío o ilegible."""
    if v is None or isinstance(v, bool):
        return defecto
    try:
        return float(v)
    except (TypeError, ValueError):
        return defecto


def _r2(x):
    """Redondea a centavos (None se queda None; evita el -0.0)."""
    if x is None:
        return None
    return round(x, 2) + 0.0


def _r6(x):
    return None if x is None else round(x, 6) + 0.0


def _mes(f):
    return "%04d-%02d" % (f.year, f.month)


def _sumar_meses(f, n):
    """Misma fecha n meses después (o antes). Si el día no existe, el último del mes."""
    total = f.year * 12 + (f.month - 1) + n
    anio, mes = divmod(total, 12)
    mes += 1
    dia = min(f.day, calendar.monthrange(anio, mes)[1])
    return datetime.date(anio, mes, dia)


def _mes_anterior(f):
    return _mes(_sumar_meses(f.replace(day=1), -1))


def _anios_completos(a, b):
    """Años completos entre dos fechas."""
    n = b.year - a.year
    if (b.month, b.day) < (a.month, a.day):
        n -= 1
    return max(n, 0)


def _avisar(lista, texto):
    """Agrega un aviso sin repetirlo."""
    if texto not in lista:
        lista.append(texto)


def _fmt(x):
    return "{:,.2f}".format(x)


def vencimiento_w8ben(firma):
    """El W-8BEN vence el último día del 3.er año calendario siguiente a su firma."""
    f = _fecha(firma)
    if f is None:
        return None
    return datetime.date(f.year + 3, 12, 31)


def _regimen(clave, titulo, explicacion):
    return {"clave": clave, "titulo": titulo, "explicacion": explicacion, "operaciones": 0,
            "base": 0.0, "impuesto": 0.0, "retenido": 0.0, "por_pagar": 0.0,
            "detalle": [], "avisos": []}


def _cerrar_regimen(r):
    """Redondea y calcula lo que falta por pagar (None si no se pudo calcular el impuesto)."""
    r["base"] = _r2(r["base"])
    r["retenido"] = _r2(r["retenido"])
    r["impuesto"] = _r2(r["impuesto"])
    r["por_pagar"] = None if r["impuesto"] is None else _r2(r["impuesto"] - r["retenido"])
    r["operaciones"] = len(r["detalle"])
    return r


def _tabla_del_anio(bloque, anio, avisos, nombre):
    """Busca la tabla del año; si no está, usa la del año más cercano y avisa."""
    bloque = bloque or {}
    if str(anio) in bloque:
        return bloque[str(anio)]
    anios = sorted(int(k) for k in bloque if str(k).isdigit())
    if not anios:
        _avisar(avisos, "Falta la tabla «%s»: no se pudo calcular esa parte." % nombre)
        return None
    cerca = min(anios, key=lambda a: (abs(a - anio), -a))
    _avisar(avisos, "No tengo la tabla «%s» de %d; usé la de %d. Revisa con la tabla oficial del año."
            % (nombre, anio, cerca))
    return bloque[str(cerca)]


class _Contexto(object):
    """Cartera ya revisada: operaciones ordenadas por fecha, cuentas, valores y avisos."""

    def __init__(self, cartera, residencia, tablas):
        cartera = cartera if isinstance(cartera, dict) else {}
        self.residencia = residencia
        self.local = MONEDAS.get(residencia, "")
        self.tablas = tablas
        self.avisos = []
        self.perfil = cartera.get("perfil") or {}
        self.valores = cartera.get("valores") or {}
        self.cuentas = {}
        for c in cartera.get("cuentas") or []:
            if isinstance(c, dict) and c.get("id") is not None:
                self.cuentas[c["id"]] = c
        self.ops = []
        for i, o in enumerate(cartera.get("operaciones") or []):
            op = self._revisar(o, i)
            if op is not None:
                self.ops.append(op)
        # Orden: por fecha y, el mismo día, en el orden en que se capturaron.
        self.ops.sort(key=lambda x: (x["fecha"], x["orden"]))

    def _revisar(self, o, i):
        if not isinstance(o, dict):
            _avisar(self.avisos, "La operación #%d no se pudo leer y se ignoró." % (i + 1))
            return None
        ident = o.get("id") if o.get("id") is not None else "#%d" % (i + 1)
        f = _fecha(o.get("fecha"))
        tipo = o.get("tipo")
        if tipo in TIPOS_EFECTIVO:
            return None  # mover efectivo no causa impuesto: ni se calcula ni se avisa
        cant = _num(o.get("cantidad"))
        if f is None or tipo not in TIPOS_OPERACION or cant <= 0 or not o.get("ticker"):
            _avisar(self.avisos, "La operación %s tiene datos incompletos (fecha, tipo, ticker o "
                                 "cantidad) y se ignoró." % ident)
            return None
        moneda = o.get("moneda") or self.local
        tc = o.get("tc")
        if tc is None or _num(tc) <= 0:
            if moneda != self.local:
                _avisar(self.avisos, "La operación %s está en %s y no trae tipo de cambio; se usó 1. "
                                     "Captura el tipo de cambio de ese día." % (ident, moneda))
            tc = 1.0
        if o.get("cuenta") not in self.cuentas:
            _avisar(self.avisos, "La operación %s usa la cuenta «%s», que no está en la lista de "
                                 "cuentas; se trató como broker extranjero." % (ident, o.get("cuenta")))
        return {"id": ident, "fecha": f, "tipo": tipo, "cuenta": o.get("cuenta"),
                "ticker": o["ticker"], "cantidad": cant, "precio": _num(o.get("precio")),
                "comision": _num(o.get("comision")), "moneda": moneda, "tc": float(tc),
                "ret_ext": _num(o.get("retencion_ext")),
                "ret_local": None if o.get("retencion_local") is None else _num(o.get("retencion_local")),
                "lotes": list(o.get("lotes") or []), "fecha_ex": _fecha(o.get("fecha_ex")),
                "nota": o.get("nota"), "orden": i}

    def cuenta(self, op):
        c = self.cuentas.get(op["cuenta"])
        if c is None:
            c = {"id": op["cuenta"], "nombre": str(op["cuenta"]), "pais": None,
                 "tipo": "broker_extranjero", "moneda": op["moneda"]}
        return c

    def valor(self, ticker):
        v = self.valores.get(ticker)
        return v if isinstance(v, dict) else {}


def _partir_lote(lotes, lote, m):
    """Separa m acciones de un lote en un lote nuevo (queda junto al original)."""
    if m >= lote["cant"] - EPS:
        return lote
    nuevo = dict(lote)
    nuevo["cant"] = m
    lote["cant"] -= m
    for i, x in enumerate(lotes):
        if x is lote:
            lotes.insert(i + 1, nuevo)
            break
    return nuevo


# ───────────────────────── posiciones ─────────────────────────

def posiciones(cartera, hasta=None):
    """Lo que se tiene por cuenta y ticker, con sus lotes abiertos (PEPS/FIFO por cuenta).

    hasta: 'AAAA-MM-DD' para ver la foto a una fecha (incluye ese día). None = todo.
    El costo incluye la comisión de compra. No actualiza por inflación.
    """
    residencia = ((cartera or {}).get("perfil") or {}).get("residencia")
    ctx = _Contexto(cartera, residencia, {})
    corte = _fecha(hasta) if hasta is not None else None
    lotes = {}  # (cuenta, ticker) -> lotes abiertos
    for o in ctx.ops:
        if corte is not None and o["fecha"] > corte:
            break
        k = (o["cuenta"], o["ticker"])
        if o["tipo"] == "compra":
            lotes.setdefault(k, []).append({
                "id": o["id"], "fecha": o["fecha"], "cant": o["cantidad"], "moneda": o["moneda"],
                "costo_u": (o["cantidad"] * o["precio"] + o["comision"]) / o["cantidad"],
                "tc": o["tc"]})
        elif o["tipo"] == "venta":
            falta = o["cantidad"]
            abiertos = lotes.get(k, [])
            orden = [l for ident in o["lotes"] for l in abiertos if l["id"] == ident]
            orden += [l for l in abiertos if not any(l is x for x in orden)]
            for l in orden:
                q = min(l["cant"], falta)
                l["cant"] -= q
                falta -= q
                if falta <= EPS:
                    break
            if falta > EPS:
                _avisar(ctx.avisos, "La venta %s vende más acciones de %s de las que hay en la "
                                    "cuenta; revisa las compras." % (o["id"], o["ticker"]))
            lotes[k] = [l for l in abiertos if l["cant"] > EPS]
    salida = []
    for (cta, ticker), ls in lotes.items():
        ls = [l for l in ls if l["cant"] > EPS]
        if not ls:
            continue
        cant = sum(l["cant"] for l in ls)
        costo = sum(l["cant"] * l["costo_u"] for l in ls)
        local = sum(l["cant"] * l["costo_u"] * l["tc"] for l in ls)
        c = ctx.cuentas.get(cta) or {}
        salida.append({
            "cuenta": cta, "cuenta_nombre": c.get("nombre"), "ticker": ticker,
            "cantidad": _r6(cant), "moneda": ls[0]["moneda"],
            "costo_promedio": _r6(costo / cant), "costo_total": _r2(costo),
            "costo_local": _r2(local),
            "lotes": [{"id": l["id"], "fecha": l["fecha"].isoformat(), "cantidad": _r6(l["cant"]),
                       "costo_unitario": _r6(l["costo_u"]), "tc": l["tc"],
                       "costo_local": _r2(l["cant"] * l["costo_u"] * l["tc"])} for l in ls]})
    salida.sort(key=lambda p: (str(p["cuenta"]), str(p["ticker"])))
    return {"moneda_local": ctx.local or None, "hasta": corte.isoformat() if corte else None,
            "posiciones": salida, "avisos": ctx.avisos,
            "nota": "Lotes en orden de compra (primeras entradas, primeras salidas) por cuenta. " + NOTA}


# ───────────────────────── México ─────────────────────────

class _Inpc(object):
    """INPC mensual. Si falta un mes NO se inventa: el factor queda en 1 y se avisa."""

    def __init__(self, tablas):
        self.serie = ((tablas.get("inpc") or {}).get("serie")) or {}
        self.faltantes = []

    def factor(self, mes_final, mes_inicial):
        """INPC(mes_final) / INPC(mes_inicial), hasta el diezmilésimo; menor que 1 → 1.

        Devuelve (factor, meses que faltaron). Si falta algún mes el factor es 1.
        Se trunca a 4 decimales (CFF 17-A: «hasta el diezmilésimo»).
        """
        a, b = self.serie.get(mes_final), self.serie.get(mes_inicial)
        faltan = []
        for mes, v in ((mes_final, a), (mes_inicial, b)):
            if not _num(v) > 0:
                if mes not in faltan:
                    faltan.append(mes)
                if mes not in self.faltantes:
                    self.faltantes.append(mes)
        if faltan:
            return 1.0, faltan
        f = (Decimal(str(a)) / Decimal(str(b))).quantize(Decimal("0.0001"), rounding=ROUND_DOWN)
        return max(float(f), 1.0), faltan


def _isr_tarifa(base, tarifa):
    """ISR anual con la tarifa del art. 152: cuota fija + % sobre el excedente del límite inferior."""
    if base is None or base <= 0 or not tarifa:
        return 0.0
    fila = tarifa[0]
    for t in tarifa:
        if base >= t["limite_inferior"]:
            fila = t
    return fila["cuota_fija"] + (base - fila["limite_inferior"]) * fila["porcentaje"] / 100.0


def _arrastrar(netos, anio, plazo):
    """Aplica pérdidas de años anteriores (las más viejas primero) dentro del plazo.

    netos: {año: ganancia o pérdida neta}. Devuelve (base del año, pérdidas aplicadas
    en el año, pérdidas que quedan pendientes {año: monto}).
    """
    pend, base, aplicado = {}, 0.0, 0.0
    for y in sorted(set(netos) | {anio}):
        if y > anio:
            break
        n = netos.get(y, 0.0)
        pend = {k: v for k, v in pend.items() if y - k <= plazo and v > 0.005}
        usado = 0.0
        if n < 0:
            pend[y] = pend.get(y, 0.0) - n
        else:
            for k in sorted(pend):
                u = min(pend[k], n - usado)
                pend[k] -= u
                usado += u
        if y == anio:
            base, aplicado = max(n - usado, 0.0) if n > 0 else n, usado
    pend = {str(k): _r2(v) for k, v in sorted(pend.items()) if v > 0.005 and (anio + 1) - k <= plazo}
    return base, aplicado, pend


def _calcular_mx(ctx, anio):
    T = ctx.tablas
    tasas = T.get("mx_tasas") or {}
    t129 = tasas.get("art129", 0.10)
    t_div = tasas.get("dividendo_adicional", 0.10)
    t_prov = tasas.get("pago_provisional_art126", 0.20)
    piram = tasas.get("piramidacion_dividendo", 1.4286)
    cred_corp = tasas.get("credito_isr_corporativo", 0.30)
    plazo129 = tasas.get("anios_perdidas_art129", 10)
    plazo_gen = tasas.get("anios_perdidas_general", 3)
    tope = tasas.get("tope_tarifa", 0.35)
    otros = ctx.perfil.get("mx_otros_ingresos")
    otros = None if otros is None else _num(otros)
    inpc = _Inpc(T)
    avisos = ctx.avisos

    casa = _regimen(
        "mx_129_casa_bolsa", "Acciones con casa de bolsa mexicana (art. 129, 10 %)",
        "Ganancia neta del año por ventas en bolsa con casa de bolsa mexicana. Paga 10 % "
        "definitivo en la declaración anual. El costo es el promedio por emisora y serie, "
        "actualizado con inflación (INPC).")
    sic = _regimen(
        "mx_129_broker_ext_sic", "Broker extranjero · acciones listadas en el SIC (art. 129, 10 %)",
        "Acciones extranjeras listadas en el SIC (o de emisoras mexicanas en bolsa de país con "
        "tratado) vendidas con un broker de fuera. También pagan 10 %, pero aquí tú haces el "
        "cálculo: costo promedio en pesos con el tipo de cambio de cada operación y con INPC.")
    gen = _regimen(
        "mx_general_no_sic", "Broker extranjero · acciones NO listadas en el SIC (régimen general)",
        "Acciones extranjeras que no están en el SIC: no pagan 10 % fijo. La ganancia se divide "
        "entre los años que tuviste la acción (máx. 20); esa parte se suma a tus demás ingresos "
        "con la tarifa del art. 152 y el resto paga la tasa promedio.")
    d_mx = _regimen(
        "mx_dividendos_nacionales", "Dividendos de empresas mexicanas",
        "La empresa retiene 10 % y ese pago es definitivo. Además el dividendo se suma en la "
        "declaración anual.")
    d_ext = _regimen(
        "mx_dividendos_extranjeros_10", "Dividendos del extranjero · 10 % adicional",
        "Pago definitivo de 10 %. Con casa de bolsa mexicana lo retiene ella; con broker "
        "extranjero lo pagas tú a más tardar el día 17 del mes siguiente al cobro.")
    d_anual = _regimen(
        "mx_dividendos_extranjeros_anual", "Dividendos del extranjero · declaración anual",
        "El dividendo bruto se suma a tus demás ingresos (tarifa del art. 152) y se resta el "
        "impuesto retenido afuera, hasta la tasa del tratado.")
    reg129 = {"casa": casa, "sic": sic}

    _avisar(casa["avisos"], "La constancia anual de tu casa de bolsa es la que vale. Este cálculo "
                            "solo la replica para que la compares; si no coinciden, usa la constancia.")
    _avisar(sic["avisos"], "Con broker extranjero nadie te da constancia mexicana: tú calculas y "
                           "guardas los estados de cuenta para el SAT.")

    estado = {}      # (cuenta, emisora, serie) -> costo promedio art. 129
    lotes_gen = {}   # (emisora, serie) -> compras (art. 22)
    netos129 = {}    # año -> {"casa": x, "sic": y}
    netos_gen = {}   # año -> neto
    ventas_gen = []  # ventas del año en régimen general
    hay_comision = False
    hay_us = False   # hay operaciones con un broker de fuera de México

    def clasificar(o):
        """Devuelve 'casa', 'sic' o 'general' según la cuenta y si el valor está en el SIC."""
        c, v = ctx.cuenta(o), ctx.valor(o["ticker"])
        if c.get("tipo") == "casa_bolsa_mx":
            return "casa"
        if c.get("tipo") == "ira_us":
            _avisar(avisos, "La cuenta «%s» es una IRA de EE. UU.; su trato en México no está "
                            "modelado y se calculó como broker extranjero." % c.get("nombre", c.get("id")))
        if v.get("pais") == "MX":
            _avisar(sic["avisos"], "%s es de una emisora mexicana comprada en bolsa extranjera: paga "
                                   "10 % solo si esa bolsa es de un país con tratado (art. 129 fr. III)."
                    % o["ticker"])
            return "sic"
        if v.get("sic") is False:
            return "general"
        if v.get("sic") is None:
            _avisar(sic["avisos"], "No sé si %s está listada en el SIC. La traté como SIC (10 %%). "
                                   "Confírmalo en la lista de la BMV o BIVA: si no está, pasa al "
                                   "régimen general y el impuesto puede ser más alto." % o["ticker"])
        return "sic"

    def falta_inpc(reg, faltan):
        for m in faltan:
            txt = ("Falta el INPC de %s en las tablas: esa parte no se actualizó por inflación "
                   "(factor 1). Carga el dato oficial para un cálculo completo." % m)
            _avisar(reg["avisos"], txt)
            _avisar(avisos, txt)

    for o in ctx.ops:
        if o["fecha"].year > anio:
            break
        v = ctx.valor(o["ticker"])
        emisora = v.get("emisora") or o["ticker"]
        serie = v.get("serie")
        c = ctx.cuenta(o)
        tc = o["tc"]
        if o["comision"] > 0:
            hay_comision = True

        if c.get("tipo") != "casa_bolsa_mx":
            hay_us = True

        if o["tipo"] == "dividendo":
            if o["fecha"].year != anio:
                continue
            bruto = o["cantidad"] * o["precio"] * tc
            ret_ext = o["ret_ext"] * tc
            pais = v.get("pais")
            if pais is None:
                if c.get("tipo") == "casa_bolsa_mx" and v.get("sic") is not True:
                    pais = "MX"
                    _avisar(d_mx["avisos"], "No está registrado el país de %s; se tomó como empresa "
                                            "mexicana." % o["ticker"])
                else:
                    _avisar(d_ext["avisos"], "No está registrado el país de %s; se tomó como "
                                             "extranjera, sin tasa de tratado." % o["ticker"])
            fila = {"op_id": o["id"], "tipo": "dividendo", "fecha": o["fecha"].isoformat(),
                    "cuenta": o["cuenta"], "ticker": o["ticker"], "cantidad": _r6(o["cantidad"]),
                    "precio": o["precio"], "moneda": o["moneda"], "tc": tc, "factor_inpc": None,
                    "bruto": _r2(bruto), "retencion_extranjera": _r2(ret_ext), "pais": pais}
            if pais == "MX":
                imp = bruto * t_div
                if o["ret_local"] is None:
                    ret = imp
                    _avisar(d_mx["avisos"], "No registraste la retención de algún dividendo mexicano; "
                                            "supuse que la empresa retuvo el 10 % como marca la ley.")
                else:
                    ret = o["ret_local"] * tc
                fila.update({"base": _r2(bruto), "impuesto": _r2(imp), "retenido": _r2(ret),
                             "acumulable_opcional": _r2(bruto * piram),
                             "credito_isr_corporativo": _r2(bruto * piram * cred_corp)})
                d_mx["base"] += bruto
                d_mx["impuesto"] += imp
                d_mx["retenido"] += ret
                d_mx["detalle"].append(fila)
                continue
            # Dividendo extranjero: 10 % adicional sobre el neto de la retención de afuera.
            base10 = bruto - ret_ext
            imp = base10 * t_div
            if c.get("tipo") == "casa_bolsa_mx":
                if o["ret_local"] is None:
                    ret = imp
                    _avisar(d_ext["avisos"], "No registraste la retención mexicana de algún dividendo "
                                             "del SIC; supuse que tu casa de bolsa retuvo el 10 %.")
                else:
                    ret = o["ret_local"] * tc
                limite = None
            else:
                ret = (o["ret_local"] or 0.0) * tc
                sig = _sumar_meses(o["fecha"].replace(day=1), 1)
                limite = sig.replace(day=17).isoformat()
            tratado = ((T.get("tratados_dividendos") or {}).get("MX") or {}).get(pais)
            if tratado is None:
                acreditable = ret_ext
                if ret_ext > 0:
                    _avisar(d_anual["avisos"], "No tengo la tasa de tratado para dividendos de «%s»; "
                                               "tomé toda la retención extranjera como acreditable. "
                                               "Revísalo." % pais)
            else:
                acreditable = min(ret_ext, tratado * bruto)
                if ret_ext > tratado * bruto + 0.005:
                    txt = ("Al dividendo %s de %s le retuvieron %.1f %% afuera y el tratado marca "
                           "%.0f %%. El exceso (%s %s) no se puede acreditar en México; se reclama "
                           "en el país de origen. Revisa tu W-8BEN."
                           % (o["id"], o["ticker"], 100 * ret_ext / bruto if bruto else 0,
                              100 * tratado, _fmt(ret_ext - tratado * bruto), ctx.local))
                    _avisar(d_anual["avisos"], txt)
                    _avisar(avisos, txt)
            fila.update({"base": _r2(base10), "impuesto": _r2(imp), "retenido": _r2(ret),
                         "por_pagar": _r2(imp - ret), "fecha_limite": limite,
                         "tasa_tratado": tratado, "acreditable": _r2(acreditable),
                         "no_acreditable": _r2(ret_ext - acreditable)})
            d_ext["base"] += base10
            d_ext["impuesto"] += imp
            d_ext["retenido"] += ret
            d_ext["detalle"].append(fila)
            d_anual["base"] += bruto
            d_anual["retenido"] += acreditable
            d_anual["detalle"].append(dict(fila, base=_r2(bruto), impuesto=None, retenido=_r2(acreditable),
                                           por_pagar=None, fecha_limite=None))
            if pais == "US":
                vence = vencimiento_w8ben(ctx.perfil.get("w8ben_firma"))
                if vence is not None and o["fecha"] > vence:
                    _avisar(avisos, "El dividendo %s de %s se cobró el %s, con el W-8BEN ya vencido "
                                    "(venció el %s): es probable que retengan 30 %% en vez de 10 %%."
                            % (o["id"], o["ticker"], o["fecha"].isoformat(), vence.isoformat()))
            continue

        reg = clasificar(o)

        if reg in ("casa", "sic"):
            R = reg129[reg]
            k = (o["cuenta"], emisora, serie)
            st = estado.get(k)
            if o["moneda"] != ctx.local and reg == "sic":
                _avisar(sic["avisos"], "Interpretación: cada compra y cada venta se pasó a pesos con el "
                                       "tipo de cambio de su fecha (CFF art. 20) y luego el costo en "
                                       "pesos se actualizó con INPC. No hay un criterio oficial "
                                       "específico para el art. 129 (sin confirmar).")
            if o["tipo"] == "compra":
                total = (o["cantidad"] * o["precio"] + o["comision"]) * tc
                mes_ref = _mes_anterior(o["fecha"])
                if st is None or st["acciones"] <= EPS:
                    # 1.ª compra: el costo promedio es el costo unitario (RMF 3.15.12 fr. I).
                    estado[k] = {"acciones": o["cantidad"], "costo": total / o["cantidad"],
                                 "mes_ref": mes_ref}
                else:
                    # Compra nueva: primero se actualiza el promedio previo y luego se recalcula (fr. II).
                    f, faltan = inpc.factor(mes_ref, st["mes_ref"])
                    falta_inpc(R, faltan)
                    st["costo"] = ((st["acciones"] * st["costo"] * f + total)
                                   / (st["acciones"] + o["cantidad"]))
                    st["acciones"] += o["cantidad"]
                    st["mes_ref"] = mes_ref
                continue
            # Venta (fr. III): el último promedio se actualiza al mes anterior a la venta.
            cant = o["cantidad"]
            tenia = st["acciones"] if st else 0.0
            if cant > tenia + EPS:
                txt = ("La venta %s vende %s acciones de %s y solo hay %s compradas en esa cuenta; "
                       "se calculó con las que hay. Revisa si faltan compras."
                       % (o["id"], _r6(cant), o["ticker"], _r6(tenia)))
                _avisar(R["avisos"], txt)
                cant = tenia
            if cant <= EPS:
                continue
            mes_venta = _mes_anterior(o["fecha"])
            f, faltan = inpc.factor(mes_venta, st["mes_ref"])
            falta_inpc(R, faltan)
            ok = not faltan
            costo_act = st["costo"] * f
            producto = (cant * o["precio"] - o["comision"] * cant / o["cantidad"]) * tc
            costo = cant * costo_act
            g = producto - costo
            # El promedio de las acciones que quedan no cambia: se vuelve a actualizar
            # en la siguiente compra o venta desde el mismo mes de referencia.
            st["acciones"] -= cant
            netos129.setdefault(o["fecha"].year, {"casa": 0.0, "sic": 0.0})[reg] += g
            if o["fecha"].year == anio:
                R["detalle"].append({
                    "op_id": o["id"], "tipo": "venta", "fecha": o["fecha"].isoformat(),
                    "cuenta": o["cuenta"], "ticker": o["ticker"], "emisora": emisora, "serie": serie,
                    "cantidad": _r6(cant), "precio": o["precio"], "moneda": o["moneda"], "tc": tc,
                    "producto": _r2(producto), "costo": _r2(costo), "ganancia": _r2(g),
                    "factor_inpc": f, "inpc_completo": ok,
                    "lote": {"metodo": "costo promedio actualizado (RMF 3.15.12)",
                             "costo_promedio": _r6(st["costo"]),
                             "costo_promedio_actualizado": _r6(costo_act),
                             "inpc_mes_final": mes_venta, "inpc_mes_inicial": st["mes_ref"],
                             "acciones_antes": _r6(tenia), "acciones_despues": _r6(st["acciones"])}})
            continue

        # Régimen general (acción extranjera no listada en el SIC, con broker extranjero).
        k = (emisora, serie)
        if o["tipo"] == "compra":
            lotes_gen.setdefault(k, []).append({
                "id": o["id"], "fecha": o["fecha"], "cant": o["cantidad"],
                "costo_u": (o["cantidad"] * o["precio"] + o["comision"]) * tc / o["cantidad"]})
            continue
        ls = [l for l in lotes_gen.get(k, []) if l["cant"] > EPS]
        tenia = sum(l["cant"] for l in ls)
        cant = o["cantidad"]
        if cant > tenia + EPS:
            _avisar(gen["avisos"], "La venta %s vende %s acciones de %s y solo hay %s compradas; se "
                                   "calculó con las que hay." % (o["id"], _r6(cant), o["ticker"], _r6(tenia)))
            cant = tenia
        if cant <= EPS:
            continue
        # Art. 22: costo promedio de TODAS las acciones de la emisora, cada compra
        # actualizada del mes en que se compró al mes en que se vende.
        mes_v = _mes(o["fecha"])
        suma, ok_todo, factores = 0.0, True, []
        for l in ls:
            f, faltan = inpc.factor(mes_v, _mes(l["fecha"]))
            falta_inpc(gen, faltan)
            ok_todo = ok_todo and not faltan
            suma += l["cant"] * l["costo_u"] * f
            factores.append({"id": l["id"], "fecha_compra": l["fecha"].isoformat(),
                             "cantidad": _r6(l["cant"]), "costo_unitario": _r6(l["costo_u"]),
                             "factor_inpc": f})
        prom = suma / tenia
        producto = (cant * o["precio"] - o["comision"] * cant / o["cantidad"]) * tc
        costo = cant * prom
        g = producto - costo
        anios = max(1, min(20, _anios_completos(min(l["fecha"] for l in ls), o["fecha"])))
        for l in ls:  # las acciones vendidas salen de todas las compras en proporción
            l["cant"] *= (1 - cant / tenia)
        netos_gen[o["fecha"].year] = netos_gen.get(o["fecha"].year, 0.0) + g
        if o["fecha"].year == anio:
            prov = cant * o["precio"] * tc * t_prov
            limite = (o["fecha"] + datetime.timedelta(days=15)).isoformat()
            ventas_gen.append((g, anios))
            gen["detalle"].append({
                "op_id": o["id"], "tipo": "venta", "fecha": o["fecha"].isoformat(),
                "cuenta": o["cuenta"], "ticker": o["ticker"], "emisora": emisora, "serie": serie,
                "cantidad": _r6(cant), "precio": o["precio"], "moneda": o["moneda"], "tc": tc,
                "producto": _r2(producto), "costo": _r2(costo), "ganancia": _r2(g),
                "factor_inpc": factores[0]["factor_inpc"] if len(factores) == 1 else None,
                "inpc_completo": ok_todo, "anios_tenencia": anios,
                "pago_provisional_estimado": _r2(prov), "pago_provisional_limite": limite,
                "lote": {"metodo": "costo promedio por acción (art. 22)",
                         "costo_promedio_actualizado": _r6(prom), "compras": factores}})
            _avisar(gen["avisos"], "Venta %s: posible pago provisional de 20 %% del monto total "
                                   "(%s %s) dentro de 15 días, a más tardar el %s (art. 126). Sin "
                                   "confirmar si aplica en la práctica a ventas en bolsas extranjeras."
                    % (o["id"], _fmt(prov), ctx.local, limite))

    # ── Art. 129: neto del año, pérdidas de años anteriores y 10 % ──
    totales = {y: n["casa"] + n["sic"] for y, n in netos129.items()}
    base129, aplicado129, pend129 = _arrastrar(totales, anio, plazo129)
    del_anio = netos129.get(anio, {"casa": 0.0, "sic": 0.0})
    positivos = sum(max(del_anio[k], 0.0) for k in reg129)
    imp129 = max(base129, 0.0) * t129
    for k, R in reg129.items():
        R["base"] = del_anio[k]
        R["impuesto"] = imp129 * max(del_anio[k], 0.0) / positivos if positivos > 0 else 0.0
        if del_anio[k] < 0:
            _avisar(R["avisos"], "El año cerró con pérdida aquí. Solo se puede restar de ganancias "
                                 "del art. 129, en este año o en los 10 siguientes.")
        if aplicado129 > 0.005 and del_anio[k] > 0:
            _avisar(R["avisos"], "Se restaron %s %s de pérdidas de años anteriores (art. 129). Aquí no "
                                 "se actualizaron por inflación; la ley sí lo permite, así que el "
                                 "impuesto real puede ser un poco menor."
                    % (_fmt(aplicado129), ctx.local))
    if del_anio["casa"] * del_anio["sic"] < 0:
        _avisar(avisos, "Las ganancias y pérdidas del art. 129 de casa de bolsa y de broker extranjero "
                        "se juntaron en un solo neto del año para calcular el 10 %.")

    # ── Régimen general ──
    gen["base"] = netos_gen.get(anio, 0.0)
    base_gen, aplicado_gen, pend_gen = _arrastrar(netos_gen, anio, plazo_gen)
    if ventas_gen:
        _avisar(gen["avisos"], "Interpretación: una acción extranjera que no está en el SIC va al "
                               "régimen general y no paga el 10 % fijo. Valídalo con tu contador.")
        _avisar(gen["avisos"], "Simplificaciones: los años de tenencia se cuentan desde la compra más "
                               "antigua; las ganancias y pérdidas del año se netean entre sí; las "
                               "pérdidas se arrastran 3 años solo contra ganancias de este régimen (el "
                               "mecanismo completo del art. 122 no está modelado); no se consideran "
                               "deducciones personales.")
        _avisar(avisos, "Tienes ventas de acciones que no están en el SIC: pagan con la tarifa (hasta "
                        "35 %), no el 10 %, y puede haber un pago provisional a 15 días de cada venta.")
    if base_gen > 0:
        ganancias = sum(g for g, _a in ventas_gen if g > 0)
        prop = base_gen / ganancias if ganancias > 0 else 0.0
        acum = sum(g / a for g, a in ventas_gen if g > 0) * prop
        no_acum = base_gen - acum
        tarifa = _tabla_del_anio(T.get("mx_tarifa_152"), anio, gen["avisos"], "tarifa del art. 152")

        def impuesto_general(otros_ing):
            con, sin = _isr_tarifa(otros_ing + acum, tarifa), _isr_tarifa(otros_ing, tarifa)
            tasa = con / (otros_ing + acum) if otros_ing + acum > 0 else 0.0
            return (con - sin) + no_acum * tasa

        gen["parte_acumulable"] = _r2(acum)
        gen["parte_no_acumulable"] = _r2(no_acum)
        if tarifa is None:
            gen["impuesto"] = None
        elif otros is None:
            gen["impuesto"] = None
            gen["impuesto_rango"] = [_r2(impuesto_general(0.0)), _r2(base_gen * tope)]
            _avisar(gen["avisos"], "No diste tus demás ingresos del año (mx_otros_ingresos), así que no "
                                   "calculé el impuesto. Rango estimado: de %s a %s %s."
                    % (_fmt(gen["impuesto_rango"][0]), _fmt(gen["impuesto_rango"][1]), ctx.local))
        else:
            gen["impuesto"] = impuesto_general(otros)
    elif gen["base"] < 0:
        _avisar(gen["avisos"], "El año cerró con pérdida en este régimen; se puede usar en los 3 años "
                               "siguientes con las reglas del art. 122.")

    # ── Dividendos ──
    if d_mx["detalle"]:
        _avisar(d_mx["avisos"], "En la anual el dividendo mexicano se suma a tus ingresos. Opción: sumar "
                                "el dividendo × 1.4286 (%s %s) y restar como crédito el 30 %% de esa "
                                "cantidad (%s %s). Necesitas la constancia y el CFDI."
                % (_fmt(d_mx["base"] * piram), ctx.local, _fmt(d_mx["base"] * piram * cred_corp), ctx.local))
        _avisar(d_mx["avisos"], "Se supone que el dividendo viene de utilidades de 2014 en adelante.")
    if d_ext["detalle"]:
        _avisar(d_ext["avisos"], "El 10 % se calculó sobre el dividendo ya sin la retención extranjera "
                                 "(práctica común). Si la base es el neto o el bruto está sin confirmar.")
        _avisar(d_ext["avisos"], "Si el impuesto retenido afuera se puede restar de este 10 % está sin "
                                 "confirmar; aquí no se restó.")
        if any(f.get("fecha_limite") for f in d_ext["detalle"]):
            _avisar(d_ext["avisos"], "Con broker extranjero nadie retiene este 10 %: lo pagas tú a más "
                                     "tardar el día 17 del mes siguiente a cada cobro.")
        _avisar(d_anual["avisos"], "El impuesto extranjero se pasó a pesos con el tipo de cambio de cada "
                                   "operación; la ley pide el promedio mensual del DOF. La diferencia "
                                   "suele ser pequeña.")
        tarifa = _tabla_del_anio(T.get("mx_tarifa_152"), anio, d_anual["avisos"], "tarifa del art. 152")
        bruto_total, credito = d_anual["base"], d_anual["retenido"]

        def impuesto_anual(otros_ing):
            return _isr_tarifa(otros_ing + bruto_total, tarifa) - _isr_tarifa(otros_ing, tarifa)

        if tarifa is None:
            d_anual["impuesto"] = None
        elif otros is None:
            d_anual["impuesto"] = None
            d_anual["impuesto_rango"] = [_r2(impuesto_anual(0.0)), _r2(bruto_total * tope)]
            _avisar(d_anual["avisos"], "No diste tus demás ingresos del año, así que no calculé el "
                                       "impuesto de la anual. Antes de restar lo retenido afuera iría "
                                       "de %s a %s %s."
                    % (_fmt(d_anual["impuesto_rango"][0]), _fmt(d_anual["impuesto_rango"][1]), ctx.local))
        else:
            d_anual["impuesto"] = impuesto_anual(otros)
            # El crédito no puede ser mayor que el ISR mexicano de esos dividendos (art. 5).
            d_anual["retenido"] = min(credito, d_anual["impuesto"])
            if credito > d_anual["impuesto"] + 0.005:
                _avisar(d_anual["avisos"], "La retención extranjera acreditable es mayor que el ISR "
                                           "mexicano de estos dividendos; lo que sobra se puede usar "
                                           "en los 10 años siguientes.")

    # ── W-8BEN ──
    w8 = None
    if hay_us:
        firma = _fecha(ctx.perfil.get("w8ben_firma"))
        vence = vencimiento_w8ben(firma)
        if firma is None:
            w8 = {"firma": None, "vence": None, "estado": "sin registrar"}
            _avisar(avisos, "No está registrada la fecha de firma de tu W-8BEN. Sin un W-8BEN vigente "
                            "EE. UU. retiene 30 % de los dividendos en vez del 10 % del tratado.")
        else:
            if vence < datetime.date(anio, 1, 1):
                est = "vencido"
                _avisar(avisos, "Tu W-8BEN venció el %s. Renuévalo: sin él retienen 30 %% de los "
                                "dividendos de EE. UU." % vence.isoformat())
            elif vence.year == anio:
                est = "vence este año"
                _avisar(avisos, "Tu W-8BEN vence el %s. Renuévalo antes de esa fecha para conservar "
                                "la retención de 10 %%." % vence.isoformat())
            else:
                est = "vigente"
            w8 = {"firma": firma.isoformat(), "vence": vence.isoformat(), "estado": est}

    if hay_comision:
        _avisar(avisos, "Las comisiones se sumaron al costo y se restaron del precio de venta tal como "
                        "las capturaste. Si el IVA de la comisión entra o no está sin confirmar.")
    pendientes = {}
    if pend129:
        pendientes["mx_art129"] = pend129
    if pend_gen:
        pendientes["mx_regimen_general"] = pend_gen
    extra = {"w8ben": w8, "perdidas_aplicadas": {"mx_art129": _r2(aplicado129),
                                                 "mx_regimen_general": _r2(aplicado_gen)}}
    return [casa, sic, gen, d_mx, d_ext, d_anual], pendientes, extra


# ───────────────────────── Estados Unidos ─────────────────────────

def _us_tramos(monto, ordinario, topes):
    """Reparte una ganancia de largo plazo en los tramos de 0, 15 y 20 %.

    La ganancia va «encima» del ingreso ordinario. topes = [tope de 0 %, tope de 15 %].
    """
    ini = max(ordinario, 0.0)
    fin = ini + monto
    en0 = max(0.0, min(fin, topes[0]) - ini)
    en15 = max(0.0, min(fin, topes[1]) - max(ini, topes[0]))
    en20 = max(0.0, monto - en0 - en15)
    return {"0": en0, "15": en15, "20": en20}


def _calcular_us(ctx, anio):
    T = ctx.tablas
    avisos = ctx.avisos
    estado_civil = ctx.perfil.get("us_estado_civil")
    if estado_civil not in ("soltero", "casados", "separado", "jefe"):
        _avisar(avisos, "No está registrado el estado civil para EE. UU.; se usó «soltero».")
        estado_civil = "soltero"
    ingreso = ctx.perfil.get("us_ingreso_gravable")
    ingreso = None if ingreso is None else _num(ingreso)
    tasa_ord = ctx.perfil.get("us_tasa_ordinaria")
    tasa_ord = None if tasa_ord is None else _num(tasa_ord)
    limite = ((T.get("us_perdidas") or {}).get("limite") or {}).get(estado_civil, 3000)
    tasas_lp = (T.get("us_largo_plazo") or {}).get("tasas") or [0.0, 0.15, 0.20]

    corto = _regimen(
        "us_corto_plazo", "Ganancias de corto plazo (1 año o menos)",
        "Acciones que tuviste 1 año o menos. Pagan tu tasa ordinaria, igual que un sueldo.")
    largo = _regimen(
        "us_largo_plazo", "Ganancias de largo plazo (más de 1 año)",
        "Acciones que tuviste más de 1 año. Pagan 0, 15 o 20 % según tu ingreso gravable.")
    divs = _regimen(
        "us_dividendos", "Dividendos",
        "Los dividendos calificados pagan 0, 15 o 20 % como el largo plazo; los demás pagan tu "
        "tasa ordinaria. Para ser calificado hay que tener la acción más de 60 días alrededor "
        "de la fecha ex-dividendo.")

    lotes = []        # todos los lotes, en orden de compra (todas las cuentas)
    tramos = []       # historia de tenencia, para la prueba del dividendo calificado
    pendientes = []   # ventas con pérdida que esperan una recompra en los 30 días siguientes
    filas = {}        # año -> filas de venta gravables
    dividendos = []
    treinta = datetime.timedelta(days=30)

    def es_ira(op):
        return ctx.cuenta(op).get("tipo") == "ira_us"

    def aplicar_wash(lote, m, perdida_u, dias, fila):
        """Marca m acciones del lote como reemplazo de una venta con pérdida (wash sale)."""
        pieza = _partir_lote(lotes, lote, m)
        pieza["reemplazo"] = True
        monto = m * perdida_u
        fila["wash_no_deducible"] += monto
        if pieza["ira"]:
            destino = "IRA: la pérdida se pierde"
            txt = ("Wash sale con IRA: la venta %s de %s tuvo pérdida y se recompró en una IRA "
                   "dentro de 30 días. %s USD de pérdida no se deducen y no se recuperan."
                   % (fila["op_id"], fila["ticker"], _fmt(monto)))
            fila["_avisos"].append((txt, True))
        else:
            # La pérdida se suma al costo del lote nuevo y su tenencia arrastra la del vendido.
            pieza["costo_u"] += perdida_u
            pieza["ajuste_u"] += perdida_u
            pieza["tenencia"] = pieza["tenencia"] - datetime.timedelta(days=dias)
            destino = "sumada al costo del lote %s" % pieza["id"]
            fila["_avisos"].append((
                "Wash sale: la venta %s de %s tuvo pérdida y hubo recompra dentro de 30 días "
                "(lote %s, cuenta %s). %s USD no se deducen ahora: se suman al costo de ese lote."
                % (fila["op_id"], fila["ticker"], pieza["id"], pieza["cuenta"], _fmt(monto)), False))
        fila["wash"].append({"lote_reemplazo": pieza["id"], "cuenta": pieza["cuenta"],
                             "fecha_recompra": pieza["fecha"].isoformat(), "cantidad": _r6(m),
                             "monto": _r2(monto), "destino": destino})

    for o in ctx.ops:
        ira = es_ira(o)
        if o["moneda"] != "USD":
            _avisar(avisos, "Hay operaciones en otra moneda: se pasaron a dólares con el tipo de cambio "
                            "de cada fecha. Para residentes esa regla está sin confirmar.")
        if o["tipo"] == "dividendo":
            if not ira and o["fecha"].year == anio:
                dividendos.append(o)
            continue
        if o["tipo"] == "compra":
            lote = {"id": o["id"], "cuenta": o["cuenta"], "ticker": o["ticker"], "fecha": o["fecha"],
                    "tenencia": o["fecha"], "cant": o["cantidad"], "ira": ira, "reemplazo": False,
                    "costo_u": (o["cantidad"] * o["precio"] + o["comision"]) * o["tc"] / o["cantidad"],
                    "ajuste_u": 0.0}
            lotes.append(lote)
            # ¿Esta compra reemplaza una venta con pérdida de los últimos 30 días?
            for p in pendientes:
                if lote["cant"] <= EPS or lote["reemplazo"]:
                    break
                if (p["cant"] > EPS and p["ticker"] == o["ticker"]
                        and p["fecha"] <= o["fecha"] <= p["fecha"] + treinta):
                    m = min(p["cant"], lote["cant"])
                    p["cant"] -= m
                    # Si sobra, el lote original (ya reducido) sigue libre para otra venta.
                    aplicar_wash(lote, m, p["perdida_u"], p["dias"], p["fila"])
            continue

        # Venta: lotes indicados («lotes») y luego los más antiguos de esa cuenta (FIFO).
        abiertos = [l for l in lotes if l["cuenta"] == o["cuenta"] and l["ticker"] == o["ticker"]
                    and l["cant"] > EPS]
        orden = [l for ident in o["lotes"] for l in abiertos if l["id"] == ident]
        if o["lotes"] and sum(l["cant"] for l in orden) < o["cantidad"] - EPS:
            _avisar(avisos, "La venta %s indica lotes que no alcanzan; el resto se tomó de los lotes "
                            "más antiguos (FIFO)." % o["id"])
        orden += [l for l in abiertos if not any(l is x for x in orden)]
        falta = o["cantidad"]
        producto_u = (o["cantidad"] * o["precio"] - o["comision"]) * o["tc"] / o["cantidad"]
        piezas = []
        for l in orden:
            if falta <= EPS:
                break
            q = min(l["cant"], falta)
            l["cant"] -= q
            falta -= q
            tramos.append({"cuenta": l["cuenta"], "ticker": l["ticker"], "desde": l["fecha"],
                           "hasta": o["fecha"], "cant": q})
            if not ira:  # dentro de una IRA la venta no paga impuesto
                piezas.append((l, q))
        vendidos = set(l["id"] for l, _q in piezas)
        for l, q in piezas:
            g = q * (producto_u - l["costo_u"])
            # Largo plazo: más de 1 año. La tenencia empieza el día siguiente a la compra,
            # así que vender justo en el aniversario todavía es corto plazo.
            es_largo = o["fecha"] > _sumar_meses(l["tenencia"], 12)
            reg = largo if es_largo else corto
            fila = {"op_id": o["id"], "tipo": "venta", "fecha": o["fecha"].isoformat(),
                    "cuenta": o["cuenta"], "ticker": o["ticker"], "cantidad": _r6(q),
                    "precio": o["precio"], "moneda": o["moneda"], "tc": o["tc"], "factor_inpc": None,
                    "producto": q * producto_u, "costo": q * l["costo_u"], "ganancia": g,
                    "plazo": "largo" if es_largo else "corto", "wash_no_deducible": 0.0, "wash": [],
                    "lote": {"id": l["id"], "fecha_compra": l["fecha"].isoformat(),
                             "inicio_tenencia": l["tenencia"].isoformat(),
                             "costo_unitario": _r6(l["costo_u"]),
                             "ajuste_wash_unitario": _r6(l["ajuste_u"]),
                             "metodo": "lote indicado" if l["id"] in o["lotes"] else "FIFO"},
                    "_reg": reg, "_avisos": []}
            filas.setdefault(o["fecha"].year, []).append(fila)
            if g < -0.005:
                perdida_u = -g / q
                dias = (o["fecha"] - l["tenencia"]).days
                sin_cubrir = q
                # Compras de los 30 días anteriores que siguen en cartera (cualquier cuenta, IRA incluida).
                for r in list(lotes):
                    if sin_cubrir <= EPS:
                        break
                    if (r["ticker"] == o["ticker"] and r["cant"] > EPS and not r["reemplazo"]
                            and r["id"] not in vendidos
                            and o["fecha"] - treinta <= r["fecha"] <= o["fecha"]):
                        m = min(sin_cubrir, r["cant"])
                        sin_cubrir -= m
                        aplicar_wash(r, m, perdida_u, dias, fila)
                if sin_cubrir > EPS:
                    pendientes.append({"ticker": o["ticker"], "fecha": o["fecha"], "cant": sin_cubrir,
                                       "perdida_u": perdida_u, "dias": dias, "fila": fila})
        if falta > EPS:
            _avisar(avisos, "La venta %s vende más acciones de %s de las que hay compradas en esa "
                            "cuenta; lo que sobra se ignoró." % (o["id"], o["ticker"]))

    for l in lotes:
        if l["cant"] > EPS:
            tramos.append({"cuenta": l["cuenta"], "ticker": l["ticker"], "desde": l["fecha"],
                           "hasta": None, "cant": l["cant"]})

    # ── Neto por año, con arrastre de pérdidas (conservan su carácter) ──
    arr_c = arr_l = 0.0
    res = {"c": 0.0, "l": 0.0, "c_anio": 0.0, "l_anio": 0.0, "arr_c": 0.0, "arr_l": 0.0, "deduccion": 0.0}
    for y in sorted(set(filas) | {anio}):
        if y > anio:
            break
        fs = filas.get(y, [])
        c_anio = sum(f["ganancia"] + f["wash_no_deducible"] for f in fs if f["plazo"] == "corto")
        l_anio = sum(f["ganancia"] + f["wash_no_deducible"] for f in fs if f["plazo"] == "largo")
        usado_c, usado_l = arr_c, arr_l
        c, l = c_anio - arr_c, l_anio - arr_l
        # Si un lado pierde y el otro gana, se compensan.
        if c < 0 < l or l < 0 < c:
            if c + l >= 0:
                c, l = (0.0, c + l) if c < 0 else (c + l, 0.0)
            else:
                c, l = (c + l, 0.0) if c < 0 else (0.0, c + l)
        perdida = -(min(c, 0.0) + min(l, 0.0))
        deduccion = min(limite, perdida)
        de_c = min(deduccion, -min(c, 0.0))
        arr_c = -min(c, 0.0) - de_c
        arr_l = -min(l, 0.0) - (deduccion - de_c)
        if y == anio:
            res = {"c": c, "l": l, "c_anio": c_anio, "l_anio": l_anio, "arr_c": usado_c,
                   "arr_l": usado_l, "deduccion": deduccion}

    for f in filas.get(anio, []):
        reg = f.pop("_reg")
        for txt, tambien_global in f.pop("_avisos"):
            _avisar(reg["avisos"], txt)
            if tambien_global:
                _avisar(avisos, txt)
        f["ganancia_fiscal"] = _r2(f["ganancia"] + f["wash_no_deducible"])
        for k in ("producto", "costo", "ganancia", "wash_no_deducible"):
            f[k] = _r2(f[k])
        reg["detalle"].append(f)
    for fs in filas.values():
        for f in fs:
            f.pop("_reg", None)
            f.pop("_avisos", None)

    # ── Dividendos: prueba de «calificado» (más de 60 días dentro de la ventana de 121) ──
    sesenta = datetime.timedelta(days=60)
    un_dia = datetime.timedelta(days=1)
    div_cal = div_ord = 0.0
    for o in dividendos:
        ex = o["fecha_ex"]
        if ex is None:
            ex = o["fecha"]
            _avisar(divs["avisos"], "Algún dividendo no trae la fecha ex-dividendo (fecha_ex); usé la "
                                    "fecha de pago para la prueba de 60 días. Puede cambiar el resultado.")
        ini, fin = ex - sesenta, ex + sesenta
        total = buenas = 0.0
        for t in tramos:
            if t["cuenta"] != o["cuenta"] or t["ticker"] != o["ticker"] or not t["desde"] < ex:
                continue
            if t["hasta"] is not None and t["hasta"] < ex:
                continue
            # Cuenta el día de la venta, no el de la compra.
            hasta = fin if t["hasta"] is None else min(t["hasta"], fin)
            dias = (hasta - max(t["desde"] + un_dia, ini)).days + 1
            total += t["cant"]
            if dias > 60:
                buenas += t["cant"]
        bruto = o["cantidad"] * o["precio"] * o["tc"]
        if total <= EPS:
            prop = 0.0
            _avisar(divs["avisos"], "No encontré las acciones de %s en la cuenta para el dividendo %s; "
                                    "se tomó como no calificado." % (o["ticker"], o["id"]))
        else:
            prop = buenas / total
        div_cal += bruto * prop
        div_ord += bruto * (1 - prop)
        divs["retenido"] += (o["ret_local"] or 0.0) * o["tc"]
        divs["detalle"].append({
            "op_id": o["id"], "tipo": "dividendo", "fecha": o["fecha"].isoformat(),
            "fecha_ex": ex.isoformat(), "cuenta": o["cuenta"], "ticker": o["ticker"],
            "cantidad": _r6(o["cantidad"]), "precio": o["precio"], "moneda": o["moneda"],
            "tc": o["tc"], "factor_inpc": None, "bruto": _r2(bruto),
            "calificado": _r2(bruto * prop), "ordinario": _r2(bruto * (1 - prop)),
            "retencion_extranjera": _r2(o["ret_ext"] * o["tc"]),
            "retenido": _r2((o["ret_local"] or 0.0) * o["tc"])})
        if o["ret_ext"] > 0:
            _avisar(divs["avisos"], "Hay retención extranjera en dividendos; puede dar un crédito "
                                    "(foreign tax credit) que aquí no se calcula.")
    if divs["detalle"]:
        _avisar(divs["avisos"], "La prueba de calificado supone que las acciones que siguen en cartera "
                                "no se venden dentro de la ventana, y que la empresa que paga cumple "
                                "los requisitos.")

    # ── Impuesto ──
    c, l = res["c"], res["l"]
    corto_grav, largo_grav = max(c, 0.0), max(l, 0.0)
    corto["base"], largo["base"] = c, l
    for reg, del_anio, arr in ((corto, res["c_anio"], res["arr_c"]), (largo, res["l_anio"], res["arr_l"])):
        reg["neto_del_anio"] = _r2(del_anio)
        reg["perdida_arrastrada_aplicada"] = _r2(arr)
    divs["base"] = div_cal + div_ord
    divs["calificados"], divs["ordinarios"] = _r2(div_cal), _r2(div_ord)
    if res["deduccion"] > 0.005:
        txt = ("Cerraste con pérdida neta de capital. Se restan %s USD de tus otros ingresos (tope "
               "anual de %s) y el resto se arrastra a los años siguientes, sin límite de años."
               % (_fmt(res["deduccion"]), _fmt(limite)))
        _avisar(avisos, txt)
    corto["deduccion_contra_otros_ingresos"] = _r2(res["deduccion"])

    ordinario_extra = corto_grav + div_ord
    if tasa_ord is None:
        if corto_grav > 0.005:
            corto["impuesto"] = None
            _avisar(corto["avisos"], "No diste tu tasa ordinaria (us_tasa_ordinaria): se muestra la "
                                     "ganancia de corto plazo pero no su impuesto.")
    else:
        corto["impuesto"] = corto_grav * tasa_ord

    preferente = largo_grav + div_cal
    imp_largo = imp_cal = 0.0
    if preferente > 0.005:
        topes = _tabla_del_anio(T.get("us_largo_plazo"), anio, avisos, "umbrales de largo plazo (EE. UU.)")
        topes = (topes or {}).get(estado_civil) if isinstance(topes, dict) else None
        if ingreso is None or topes is None:
            imp_largo = imp_cal = None
            _avisar(largo["avisos"] if largo_grav > 0.005 else divs["avisos"],
                    "No diste tu ingreso gravable (us_ingreso_gravable): no puedo ubicar la ganancia en "
                    "los tramos de 0, 15 o 20 %%. El impuesto iría de 0 a %s USD."
                    % _fmt(preferente * tasas_lp[2]))
        else:
            en = _us_tramos(preferente, ingreso + ordinario_extra - res["deduccion"], topes)
            total = en["15"] * tasas_lp[1] + en["20"] * tasas_lp[2]
            imp_largo = total * largo_grav / preferente
            imp_cal = total * div_cal / preferente
            largo["tramos"] = {k: _r2(v * largo_grav / preferente) for k, v in en.items()}
    largo["impuesto"] = imp_largo if largo_grav > 0.005 else 0.0
    if div_cal <= 0.005:
        imp_cal = 0.0
    if imp_cal is None or (tasa_ord is None and div_ord > 0.005):
        divs["impuesto"] = None
        if tasa_ord is None and div_ord > 0.005:
            _avisar(divs["avisos"], "No diste tu tasa ordinaria: no se calculó el impuesto de los "
                                    "dividendos no calificados.")
    else:
        divs["impuesto"] = imp_cal + div_ord * (tasa_ord or 0.0)

    # ── NIIT 3.8 % (solo aviso) ──
    niit = T.get("us_niit") or {}
    umbral = (niit.get("umbrales") or {}).get(estado_civil)
    inversion = corto_grav + largo_grav + div_cal + div_ord
    if inversion > 0.005 and umbral is not None:
        if ingreso is None:
            _avisar(avisos, "No pude revisar el NIIT (3.8 %% adicional sobre el ingreso de inversión) "
                            "porque falta tu ingreso. Aplica si tu ingreso ajustado (MAGI) pasa de %s USD."
                    % _fmt(umbral))
        elif ingreso + inversion > umbral:
            aprox = min(inversion, ingreso + inversion - umbral) * niit.get("tasa", 0.038)
            _avisar(avisos, "Es probable que aplique el NIIT de 3.8 %%: cerca de %s USD adicionales "
                            "(Form 8960). Es una aproximación con tu ingreso gravable, no con el MAGI, "
                            "y no está sumado al impuesto." % _fmt(aprox))

    if any(f["wash"] for f in filas.get(anio, [])):
        _avisar(avisos, "Hay wash sales. El 1099-B de tu broker solo las muestra dentro de la misma "
                        "cuenta; aquí se revisaron todas tus cuentas juntas, IRA incluida.")
    pend = {}
    if arr_c > 0.005:
        pend["us_corto_plazo"] = {str(anio): _r2(arr_c)}
    if arr_l > 0.005:
        pend["us_largo_plazo"] = {str(anio): _r2(arr_l)}
    return [corto, largo, divs], pend, {}


# ───────────────────────── España ─────────────────────────

def _escala_ahorro(base, tramos):
    """Cuota de la base del ahorro por tramos: [[hasta, tasa], ...]."""
    cuota, desde = 0.0, 0.0
    for hasta, tasa in tramos or []:
        if base <= desde:
            break
        tope = base if hasta is None else min(base, hasta)
        cuota += (tope - desde) * tasa
        if hasta is None:
            break
        desde = hasta
    return cuota


def _calcular_es(ctx, anio):
    T = ctx.tablas
    avisos = ctx.avisos
    esc = T.get("es_escala_ahorro") or {}
    tramos_esc = esc.get("tramos") or []
    t_ret = esc.get("retencion_dividendos", 0.19)
    tope25 = esc.get("tope_compensacion", 0.25)
    plazo = esc.get("anios_arrastre", 4)

    gan = _regimen(
        "es_ganancias", "Ganancias y pérdidas por venta de acciones (base del ahorro)",
        "Ganancia = lo que recibes al vender menos lo que costó, con comisiones. Se venden "
        "primero las acciones más antiguas (FIFO). Paga la escala del ahorro: de 19 a 30 %.")
    div = _regimen(
        "es_dividendos", "Dividendos (base del ahorro)",
        "Los dividendos van a la misma escala del ahorro. En España se retiene 19 % a cuenta.")

    lotes = {}       # ticker -> lotes de todas las cuentas, en orden de compra
    pendientes = []  # ventas con pérdida que esperan recompra dentro del plazo
    filas = {}       # año -> filas de venta
    divs_anio = {}   # año -> dividendo bruto en euros

    def diferir(lote, m, perdida_u, fila, ls):
        """Liga m acciones recompradas a una pérdida: se podrá usar cuando se vendan."""
        pieza = _partir_lote(ls, lote, m)
        pieza["marcado"] = True
        pieza["diferida_u"] += perdida_u
        pieza["origen"] = int(fila["fecha"][:4])
        fila["perdida_diferida"] += m * perdida_u
        fila["recompras"].append({"lote": pieza["id"], "cuenta": pieza["cuenta"],
                                  "fecha": pieza["fecha"].isoformat(), "cantidad": _r6(m)})

    for o in ctx.ops:
        v = ctx.valor(o["ticker"])
        ls = lotes.setdefault(o["ticker"], [])
        if o["tipo"] == "dividendo":
            bruto = o["cantidad"] * o["precio"] * o["tc"]
            divs_anio[o["fecha"].year] = divs_anio.get(o["fecha"].year, 0.0) + bruto
            if o["fecha"].year != anio:
                continue
            c = ctx.cuenta(o)
            if o["ret_local"] is None and c.get("tipo") == "broker_es":
                ret = bruto * t_ret
                _avisar(div["avisos"], "No registraste la retención española de algún dividendo; supuse "
                                       "19 % sobre el bruto. Si es sobre el bruto o el neto de un "
                                       "dividendo extranjero está sin confirmar.")
            else:
                ret = (o["ret_local"] or 0.0) * o["tc"]
            div["retenido"] += ret
            div["detalle"].append({
                "op_id": o["id"], "tipo": "dividendo", "fecha": o["fecha"].isoformat(),
                "cuenta": o["cuenta"], "ticker": o["ticker"], "cantidad": _r6(o["cantidad"]),
                "precio": o["precio"], "moneda": o["moneda"], "tc": o["tc"], "factor_inpc": None,
                "bruto": _r2(bruto), "retenido": _r2(ret), "pais": v.get("pais"),
                "retencion_extranjera": _r2(o["ret_ext"] * o["tc"])})
            continue
        if o["tipo"] == "compra":
            lote = {"id": o["id"], "cuenta": o["cuenta"], "fecha": o["fecha"], "cant": o["cantidad"],
                    "moneda": o["moneda"], "marcado": False, "diferida_u": 0.0, "origen": None,
                    "costo_u": (o["cantidad"] * o["precio"] + o["comision"]) / o["cantidad"]}
            ls.append(lote)
            for p in pendientes:
                if lote["cant"] <= EPS or lote["marcado"]:
                    break
                if p["cant"] > EPS and p["ticker"] == o["ticker"] and p["fecha"] <= o["fecha"] <= p["fin"]:
                    m = min(p["cant"], lote["cant"])
                    p["cant"] -= m
                    completo = m >= lote["cant"] - EPS
                    diferir(lote, m, p["perdida_u"], p["fila"], ls)
                    if completo:
                        break
            continue

        # Venta: FIFO por valor, juntando todas las cuentas.
        falta = o["cantidad"]
        costo = liberada = 0.0
        usados, origenes = [], {}
        for l in ls:
            if falta <= EPS:
                break
            if l["cant"] <= EPS:
                continue
            q = min(l["cant"], falta)
            l["cant"] -= q
            falta -= q
            costo += q * l["costo_u"]
            if l["diferida_u"] > 0:
                liberada += q * l["diferida_u"]
                origenes[l["origen"]] = origenes.get(l["origen"], 0.0) + q * l["diferida_u"]
            if l["moneda"] != o["moneda"]:
                _avisar(avisos, "La venta %s está en %s y la compra %s en %s; revisa las monedas."
                        % (o["id"], o["moneda"], l["id"], l["moneda"]))
            usados.append({"id": l["id"], "cuenta": l["cuenta"], "fecha_compra": l["fecha"].isoformat(),
                           "cantidad": _r6(q), "costo_unitario": _r6(l["costo_u"])})
        if falta > EPS:
            _avisar(avisos, "La venta %s vende más acciones de %s de las que hay compradas; lo que "
                            "sobra se ignoró." % (o["id"], o["ticker"]))
        vendidas = o["cantidad"] - falta
        if vendidas <= EPS:
            continue
        producto = vendidas * o["precio"] - o["comision"] * vendidas / o["cantidad"]
        # Criterio DGT: la ganancia se calcula en la divisa y se pasa a euros con el
        # tipo de cambio del día de la venta.
        g = (producto - costo) * o["tc"]
        if o["moneda"] != "EUR":
            _avisar(gan["avisos"], "Acciones en otra moneda: la ganancia se calculó en esa moneda y se "
                                   "pasó a euros con el tipo de cambio del día de la venta (consulta DGT "
                                   "V2422-20, tomada de una fuente secundaria; sin confirmar en el texto "
                                   "oficial).")
        fila = {"op_id": o["id"], "tipo": "venta", "fecha": o["fecha"].isoformat(),
                "cuenta": o["cuenta"], "ticker": o["ticker"], "cantidad": _r6(vendidas),
                "precio": o["precio"], "moneda": o["moneda"], "tc": o["tc"], "factor_inpc": None,
                "producto": _r2(producto * o["tc"]), "costo": _r2(costo * o["tc"]),
                "producto_divisa": _r2(producto), "costo_divisa": _r2(costo), "ganancia": g,
                "perdida_diferida": 0.0, "perdida_liberada": liberada, "recompras": [],
                "lote": {"metodo": "FIFO global", "compras": usados}, "_liberada": origenes}
        filas.setdefault(o["fecha"].year, []).append(fila)
        if liberada > 0.005:
            _avisar(gan["avisos"], "La venta %s libera %s EUR de pérdida que estaba en espera por la "
                                   "regla de recompra (venta original de %s)."
                    % (o["id"], _fmt(liberada), ", ".join(str(x) for x in sorted(origenes))))
        if g < -0.005:
            ue = v.get("mercado_ue")
            meses = 12 if ue is False else 2
            if ue is None:
                _avisar(gan["avisos"], "No sé si %s cotiza en un mercado regulado de la UE. Usé el plazo "
                                       "de 2 meses para la regla de recompra; si no cotiza ahí, el plazo "
                                       "es de 1 año (sin confirmar para NYSE/Nasdaq)." % o["ticker"])
            ini, fin = _sumar_meses(o["fecha"], -meses), _sumar_meses(o["fecha"], meses)
            perdida_u = -g / vendidas
            sin_cubrir = vendidas
            ids = set(u["id"] for u in usados)
            for r in list(ls):
                if sin_cubrir <= EPS:
                    break
                if (r["cant"] > EPS and not r["marcado"] and r["id"] not in ids
                        and ini <= r["fecha"] <= o["fecha"]):
                    m = min(sin_cubrir, r["cant"])
                    sin_cubrir -= m
                    diferir(r, m, perdida_u, fila, ls)
            if sin_cubrir > EPS:
                pendientes.append({"ticker": o["ticker"], "fecha": o["fecha"], "fin": fin,
                                   "cant": sin_cubrir, "perdida_u": perdida_u, "fila": fila})

    # ── Compensación por año (art. 49) ──
    pend_g, pend_r = {}, {}
    saldo_g = saldo_r = 0.0
    usado_previas = 0.0
    for y in sorted(set(filas) | set(divs_anio) | {anio}):
        if y > anio:
            break
        G = sum(f["ganancia"] + f["perdida_diferida"] - f["perdida_liberada"] for f in filas.get(y, []))
        R = divs_anio.get(y, 0.0)
        pend_g = {k: x for k, x in pend_g.items() if y - k <= plazo and x > 0.005}
        pend_r = {k: x for k, x in pend_r.items() if y - k <= plazo and x > 0.005}
        saldo_g, saldo_r = G, R
        lim_r, lim_g = tope25 * max(R, 0.0), tope25 * max(G, 0.0)
        # Pérdida del año contra dividendos (y al revés), hasta 25 %.
        if saldo_g < 0 < saldo_r:
            u = min(-saldo_g, lim_r)
            saldo_g, saldo_r, lim_r = saldo_g + u, saldo_r - u, lim_r - u
        elif saldo_r < 0 < saldo_g:
            u = min(-saldo_r, lim_g)
            saldo_r, saldo_g, lim_g = saldo_r + u, saldo_g - u, lim_g - u
        nueva_g, nueva_r = max(-saldo_g, 0.0), max(-saldo_r, 0.0)
        saldo_g, saldo_r = max(saldo_g, 0.0), max(saldo_r, 0.0)
        usado_previas = 0.0
        # Pérdidas de años anteriores: primero contra su misma clase y luego contra la otra (25 %).
        for k in sorted(pend_g):
            u = min(pend_g[k], saldo_g)
            saldo_g -= u
            u2 = min(pend_g[k] - u, lim_r, saldo_r)
            saldo_r, lim_r = saldo_r - u2, lim_r - u2
            pend_g[k] -= u + u2
            usado_previas += u + u2
        for k in sorted(pend_r):
            u = min(pend_r[k], saldo_r)
            saldo_r -= u
            u2 = min(pend_r[k] - u, lim_g, saldo_g)
            saldo_g, lim_g = saldo_g - u2, lim_g - u2
            pend_r[k] -= u + u2
            usado_previas += u + u2
        if nueva_g > 0.005:
            pend_g[y] = pend_g.get(y, 0.0) + nueva_g
        if nueva_r > 0.005:
            pend_r[y] = pend_r.get(y, 0.0) + nueva_r

    fs = filas.get(anio, [])
    for f in fs:
        f["ganancia_computable"] = _r2(f["ganancia"] + f["perdida_diferida"] - f["perdida_liberada"])
        if f["perdida_diferida"] > 0.005:
            _avisar(gan["avisos"], "Regla de recompra: la venta %s de %s tuvo pérdida y compraste el mismo "
                                   "valor dentro del plazo. %s EUR de pérdida quedan en espera hasta que "
                                   "vendas las acciones recompradas."
                    % (f["op_id"], f["ticker"], _fmt(f["perdida_diferida"])))
        for k in ("ganancia", "perdida_diferida", "perdida_liberada"):
            f[k] = _r2(f[k])
        gan["detalle"].append(f)
    neto_g = sum(f["ganancia_computable"] for f in fs)
    bruto_r = divs_anio.get(anio, 0.0)
    gan["base"], div["base"] = neto_g, bruto_r
    gan["base_tras_compensar"], div["base_tras_compensar"] = _r2(saldo_g), _r2(saldo_r)
    base_ahorro = saldo_g + saldo_r
    cuota = _escala_ahorro(base_ahorro, tramos_esc)
    if base_ahorro > 0:
        gan["impuesto"] = cuota * saldo_g / base_ahorro
        div["impuesto"] = cuota * saldo_r / base_ahorro
    if usado_previas > 0.005:
        _avisar(avisos, "Se compensaron %s EUR de pérdidas de años anteriores (plazo de 4 años)."
                % _fmt(usado_previas))
    if neto_g < 0 and bruto_r > 0:
        _avisar(avisos, "La pérdida por ventas se restó de los dividendos solo hasta el 25 % de estos; "
                        "lo demás se arrastra 4 años.")

    # Deducción por doble imposición: lo menor entre lo pagado afuera (hasta la tasa del
    # tratado) y el tipo medio del ahorro por el dividendo extranjero.
    tipo_medio = cuota / base_ahorro if base_ahorro > 0 else 0.0
    deduccion = 0.0
    for d in div["detalle"]:
        ext = d["retencion_extranjera"] or 0.0
        if ext <= 0:
            continue
        tratado = ((T.get("tratados_dividendos") or {}).get("ES") or {}).get(d["pais"])
        tope = ext if tratado is None else min(ext, tratado * d["bruto"])
        if tratado is not None and ext > tratado * d["bruto"] + 0.005:
            _avisar(div["avisos"], "Al dividendo %s le retuvieron afuera más que la tasa del tratado "
                                   "(%.0f %%); el exceso no se dedujo aquí y se reclama en el país de "
                                   "origen." % (d["op_id"], 100 * tratado))
        d["deduccion_doble_imposicion"] = _r2(min(tope, tipo_medio * d["bruto"]))
        deduccion += d["deduccion_doble_imposicion"]
    if deduccion > 0:
        div["deduccion_doble_imposicion"] = _r2(deduccion)
        div["impuesto"] = max(div["impuesto"] - deduccion, 0.0)
        _avisar(div["avisos"], "Se restó la deducción por doble imposición internacional. Que el tope "
                               "sea la tasa del tratado está sin confirmar en el manual del IRPF.")

    if any(o["tipo"] != "dividendo" for o in ctx.ops):
        _avisar(gan["avisos"], "El FIFO se aplicó juntando todas tus cuentas y brokers. Que deba ser "
                               "global y no por cuenta está sin confirmar.")
    if len(tramos_esc) == 0:
        _avisar(avisos, "Falta la escala del ahorro en las tablas: no se calculó el impuesto.")
        gan["impuesto"] = div["impuesto"] = None

    # Modelo 720 (aviso): valores en el extranjero por más de 50,000 €, medido aquí al costo.
    fuera = 0.0
    for p in posiciones({"perfil": ctx.perfil, "cuentas": list(ctx.cuentas.values()),
                         "operaciones": [dict(o, fecha=o["fecha"].isoformat(), retencion_local=None)
                                         for o in ctx.ops]},
                        hasta="%d-12-31" % anio)["posiciones"]:
        if (ctx.cuentas.get(p["cuenta"]) or {}).get("pais") not in ("ES", None):
            fuera += p["costo_local"]
    if fuera > 50000:
        _avisar(avisos, "Tus valores en cuentas del extranjero suman cerca de %s EUR (al costo). Si su "
                        "valor pasa de 50,000 € puede tocar el Modelo 720 (del 1-ene al 31-mar). Umbral "
                        "y plazo sin confirmar en fuente oficial." % _fmt(fuera))

    pend = {}
    pg = {str(k): _r2(x) for k, x in sorted(pend_g.items()) if x > 0.005 and anio + 1 - k <= plazo}
    pr = {str(k): _r2(x) for k, x in sorted(pend_r.items()) if x > 0.005 and anio + 1 - k <= plazo}
    if pg:
        pend["es_perdidas_patrimoniales"] = pg
    if pr:
        pend["es_rendimientos_negativos"] = pr
    # Pérdidas en espera al cierre del año: lo diferido menos lo ya liberado hasta ese año.
    espera = {}
    for y, fs_y in filas.items():
        for f in fs_y:
            liberado = f.pop("_liberada", {})
            if y > anio:
                continue
            if f["perdida_diferida"] > 0:
                espera[y] = espera.get(y, 0.0) + f["perdida_diferida"]
            for origen, monto in liberado.items():
                espera[origen] = espera.get(origen, 0.0) - monto
    espera = {str(k): _r2(x) for k, x in sorted(espera.items()) if x > 0.005}
    if espera:
        pend["es_perdidas_en_espera_por_recompra"] = espera
    return [gan, div], pend, {}


# ───────────────────────── entrada principal ─────────────────────────

_MOTORES = {"MX": _calcular_mx, "US": _calcular_us, "ES": _calcular_es}


def calcular(cartera, anio, tablas=None):
    """Estima los impuestos del año `anio` para la cartera.

    tablas: None usa tablas_fiscales.json; un dict reemplaza los bloques que traiga
    (por ejemplo {"inpc": {"serie": {...}}} en las pruebas).
    Devuelve un dict con: residencia, anio, moneda, regimenes, avisos, pendientes,
    totales y nota. Nunca inventa datos que falten: avisa.
    """
    cartera = cartera if isinstance(cartera, dict) else {}
    residencia = (cartera.get("perfil") or {}).get("residencia")
    anio = int(anio)
    if residencia not in _MOTORES:
        return {"residencia": residencia, "anio": anio, "moneda": None, "regimenes": [],
                "avisos": ["No está registrada una residencia fiscal válida (MX, US o ES); no se "
                           "calculó nada."],
                "pendientes": {}, "totales": {"impuesto": 0.0, "retenido": 0.0, "por_pagar": 0.0,
                                              "completo": False},
                "nota": NOTA}
    ctx = _Contexto(cartera, residencia, _tablas_efectivas(tablas))
    regimenes, pendientes, extra = _MOTORES[residencia](ctx, anio)
    regimenes = [_cerrar_regimen(r) for r in regimenes]
    sin_calcular = [r["titulo"] for r in regimenes if r["impuesto"] is None]
    totales = {"impuesto": _r2(sum(r["impuesto"] or 0.0 for r in regimenes)),
               "retenido": _r2(sum(r["retenido"] or 0.0 for r in regimenes)),
               "por_pagar": _r2(sum(r["por_pagar"] or 0.0 for r in regimenes)),
               "completo": not sin_calcular}
    if sin_calcular:
        _avisar(ctx.avisos, "El total no incluye el impuesto de: %s (faltan datos para calcularlo)."
                % "; ".join(sin_calcular))
    salida = {"residencia": residencia, "anio": anio, "moneda": ctx.local, "regimenes": regimenes,
              "avisos": ctx.avisos, "pendientes": pendientes, "totales": totales, "nota": NOTA}
    salida.update(extra)
    return salida


# ───────────────────────── Inicio v2: por cuenta, fechas y simulador ─────────────────────────
# Todo lo de aquí se arma con el detalle que ya calculó el motor de arriba: no repite ninguna regla fiscal.

_MESES = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]
_PAIS_NOMBRE = {"MX": "México", "US": "EE. UU.", "ES": "España"}
_REGLA_CORTA = {
    "mx_129_casa_bolsa": "10 % · la constancia de tu casa de bolsa es la que vale",
    "mx_129_broker_ext_sic": "10 % · costo con inflación y tipo de cambio de cada día",
    "mx_general_no_sic": "no está en el SIC: paga con tarifa (hasta 35 %)",
    "mx_dividendos_nacionales": "10 % que retiene la empresa",
    "mx_dividendos_extranjeros_10": "10 % adicional de México",
    "mx_dividendos_extranjeros_anual": "se suma en tu declaración anual y se resta lo retenido afuera",
}
# Regímenes que repiten operaciones ya contadas en otro (el mismo dividendo, visto para la anual).
_REGIMEN_REPETIDO = ("mx_dividendos_extranjeros_anual",)
# Mes y día en que se presenta la declaración anual de personas físicas, por país de residencia.
_ANUAL = {"MX": (4, 30, "LISR art. 150: declaración anual en abril del año siguiente"),
          "US": (4, 15, "IRS: la declaración individual se presenta el 15 de abril"),
          "ES": (6, 30, "Agencia Tributaria: la campaña de Renta termina el 30 de junio")}


def _dia(f):
    """'2026-05-21' → '21 may 2026'."""
    d = _fecha(f)
    return "" if d is None else "%d %s %d" % (d.day, _MESES[d.month - 1], d.year)


def fecha_anual(residencia, anio):
    """Fecha límite de la declaración anual del ejercicio `anio` (se presenta el año siguiente)."""
    m, d, _ = _ANUAL.get(residencia, _ANUAL["MX"])
    return datetime.date(int(anio) + 1, m, d)


def resumen_anual(r):
    """Lo que ganaste en el año según el motor: {ventas, dividendos, gano}. Cada operación se cuenta una vez."""
    ventas = divs = 0.0
    for reg in (r or {}).get("regimenes") or []:
        if reg.get("clave") in _REGIMEN_REPETIDO:
            continue
        for f in reg.get("detalle") or []:
            if f.get("tipo") == "venta":
                ventas += _num(f.get("ganancia"))
            elif f.get("tipo") == "dividendo":
                divs += _num(f.get("bruto"))
    return {"ventas": _r2(ventas), "dividendos": _r2(divs), "gano": _r2(ventas + divs)}


def _repartir(reg):
    """Reparte el impuesto y lo retenido de un régimen entre sus renglones (en proporción a lo que gravan).
    Si el renglón ya trae su impuesto (dividendos), se respeta. Devuelve [(renglón, impuesto, retenido)]."""
    filas = reg.get("detalle") or []

    def peso(f):
        if f.get("tipo") == "venta":
            return max(_num(f.get("ganancia")), 0.0)
        return max(_num(f.get("base") if f.get("base") is not None else f.get("bruto")), 0.0)

    W = sum(peso(f) for f in filas)
    propio = sum(_num(f.get("retenido")) for f in filas)
    out = []
    for f in filas:
        w = peso(f) / W if W > 0 else 0.0
        if f.get("impuesto") is not None:
            imp = _num(f["impuesto"])
        elif reg.get("impuesto") is None:
            imp = None
        else:
            imp = reg["impuesto"] * w
        tot_ret = _num(reg.get("retenido"))
        if abs(propio - tot_ret) <= 0.02:
            ret = _num(f.get("retenido"))
        else:  # el motor topó o ajustó lo retenido del régimen: se reparte con el mismo peso
            ret = tot_ret * (_num(f.get("retenido")) / propio if propio > 0 else w)
        out.append((f, imp, ret))
    return out


def _pasos(reg, f, imp, ret, op, residencia, anio, local):
    """El cálculo de un renglón, paso a paso, con los números del propio motor."""
    pasos = []

    def paso(texto, detalle, valor):
        pasos.append({"n": len(pasos) + 1, "texto": texto, "detalle": detalle, "valor": _r2(valor) if valor is not None else None})

    mon, tc = f.get("moneda") or local, _num(f.get("tc"), 1.0)
    cuando = "en tu declaración anual, a más tardar el %s" % _dia(fecha_anual(residencia, anio))
    if f.get("tipo") == "venta":
        cant, precio = _num(f.get("cantidad")), _num(f.get("precio"))
        com = _num((op or {}).get("comision"))
        total_op = _num((op or {}).get("cantidad")) or cant
        com = com * cant / total_op if total_op else com
        d = "%s × %s" % (_fmt_c(cant), _fmt(precio))
        if com:
            d += " − %s de comisión" % _fmt(com)
        d += " = %s %s" % (_fmt(cant * precio - com), mon)
        if mon != local:
            d += " × %s (tipo de cambio del día)" % _fmt_tc(tc)
        paso("Lo que recibiste", d, f.get("producto"))
        lote = f.get("lote") if isinstance(f.get("lote"), dict) else {}
        if lote.get("costo_promedio") is not None:       # art. 129: costo promedio actualizado
            paso("Tu costo promedio", "%s %s por acción × %s acciones (compras con su comisión y el tipo de cambio de cada día)"
                 % (_fmt(lote["costo_promedio"]), local, _fmt_c(cant)), lote["costo_promedio"] * cant)
            fac = f.get("factor_inpc")
            d = "factor de inflación (INPC) %s, de %s a %s" % (_fmt_tc(fac), lote.get("inpc_mes_inicial"), lote.get("inpc_mes_final"))
            if not f.get("inpc_completo", True):
                d += " · falta el INPC de algún mes: se usó factor 1"
            paso("Costo actualizado por inflación", d, f.get("costo"))
        elif lote.get("compras"):                         # régimen general (art. 22)
            paso("Tu costo actualizado", "promedio de %d compra(s), cada una con su inflación: %s %s por acción × %s"
                 % (len(lote["compras"]), _fmt(lote.get("costo_promedio_actualizado") or 0), local, _fmt_c(cant)), f.get("costo"))
        else:
            d = "lo que pagaste por esas acciones, con comisión"
            if lote.get("fecha_compra"):
                d += " (compradas el %s)" % _dia(lote["fecha_compra"])
            paso("Lo que te costaron", d, f.get("costo"))
        paso("Ganancia" if _num(f.get("ganancia")) >= 0 else "Pérdida",
             "%s − %s" % (_fmt(_num(f.get("producto"))), _fmt(_num(f.get("costo")))), f.get("ganancia"))
        if f.get("anios_tenencia"):
            paso("Años que la tuviste", "la ganancia se divide entre estos años para calcular la tasa", f["anios_tenencia"])
        if imp is None:
            paso("Impuesto", "faltan datos para calcularlo (mira los avisos)", None)
        else:
            g = _num(f.get("ganancia"))
            d = _REGLA_CORTA.get(reg.get("clave")) or reg.get("titulo") or ""
            if g > 0:
                d += " · %s %% de esta ganancia, ya con las pérdidas del año restadas" % _fmt_c(round(100 * imp / g, 2))
            elif g < 0:
                d = "una pérdida no paga: se resta de tus otras ganancias del mismo tipo"
            paso("Impuesto", d, imp)
        if f.get("pago_provisional_estimado"):
            paso("Posible pago provisional", "20 %% del monto de la venta, a más tardar el %s (sin confirmar si aplica)"
                 % _dia(f.get("pago_provisional_limite")), f["pago_provisional_estimado"])
        paso("Cuándo se paga", cuando, None)
        return pasos
    # dividendo
    cant, precio = _num(f.get("cantidad")), _num(f.get("precio"))
    d = "%s acciones × %s %s" % (_fmt_c(cant), _fmt_tc(precio), mon)
    if mon != local:
        d += " × %s (tipo de cambio del día)" % _fmt_tc(tc)
    paso("Dividendo que cobraste", d, f.get("bruto"))
    if f.get("retencion_extranjera"):
        d = "impuesto que se quedó el país de la empresa"
        if f.get("tasa_tratado") is not None:
            d += " · el tratado permite hasta %s %%" % _fmt_c(100 * f["tasa_tratado"])
        paso("Retenido en el extranjero", d, f["retencion_extranjera"])
    if f.get("base") is not None and f.get("base") != f.get("bruto"):
        paso("Base del impuesto", "el dividendo menos lo retenido afuera", f["base"])
    paso("Impuesto", _REGLA_CORTA.get(reg.get("clave")) or reg.get("titulo") or "", imp)
    if ret:
        paso("Ya retenido aquí", "lo que ya te descontaron por este impuesto", ret)
    if f.get("fecha_limite"):
        paso("Cuándo se paga", "tú lo pagas a más tardar el %s (día 17 del mes siguiente al cobro)" % _dia(f["fecha_limite"]), None)
    elif reg.get("clave") in _REGIMEN_REPETIDO:
        paso("Cuándo se paga", cuando, None)
    return pasos


def _fmt_c(x):
    """Cantidad sin ceros de más: 8, 0.5, 12.25."""
    return ("%.4f" % _num(x)).rstrip("0").rstrip(".")


def _fmt_tc(x):
    return "%.4f" % _num(x)


def detalle_cuentas(cartera, anio, resultado=None, tablas=None, hoy=None):
    """Para las pestañas de Impuestos: {por_cuenta: [...], fechas: [...], te_toca: [...], resumen: {...}}.

    por_cuenta: quién calcula, con qué regla, lo que ganaste, el impuesto, lo retenido y lo que falta; y cada
    renglón con su cálculo paso a paso. El impuesto de un régimen se reparte entre sus renglones en proporción
    a lo que gravan (el motor calcula por régimen, no por operación): la suma siempre da el total del motor."""
    cartera = cartera if isinstance(cartera, dict) else {}
    anio = int(anio)
    r = resultado or calcular(cartera, anio, tablas)
    res, local = r.get("residencia"), r.get("moneda") or ""
    hoy = _fecha(hoy) or datetime.date.today()
    cuentas = [c for c in cartera.get("cuentas") or [] if isinstance(c, dict) and c.get("id") is not None]
    ops = {o.get("id"): o for o in cartera.get("operaciones") or [] if isinstance(o, dict)}
    valores = cartera.get("valores") or {}
    filas = {}                                    # cuenta → renglones
    for reg in r.get("regimenes") or []:
        for f, imp, ret in _repartir(reg):
            rep = reg.get("clave") in _REGIMEN_REPETIDO
            que = "Venta de %s %s" % (_fmt_c(f.get("cantidad")), f.get("ticker")) if f.get("tipo") == "venta" else "Dividendo de %s" % f.get("ticker")
            if rep:
                que += " · en tu anual"
            gano = 0.0 if rep else _num(f.get("ganancia") if f.get("tipo") == "venta" else f.get("bruto"))
            filas.setdefault(f.get("cuenta"), []).append({
                "op_id": f.get("op_id"), "tipo": f.get("tipo"), "fecha": f.get("fecha"), "ticker": f.get("ticker"),
                "regimen": reg.get("clave"), "texto": "%s · %s" % (que, _dia(f.get("fecha"))),
                "nota": _REGLA_CORTA.get(reg.get("clave")) or reg.get("titulo") or "",
                "gano": _r2(gano), "impuesto": _r2(imp), "retenido": _r2(ret),
                "por_pagar": None if imp is None else _r2(imp - ret), "fecha_limite": f.get("fecha_limite"),
                "producto": f.get("producto"), "costo": f.get("costo"),
                "pasos": _pasos(reg, f, imp, ret, ops.get(f.get("op_id")), res, anio, local)})
    anual = fecha_anual(res, anio) if res in _ANUAL else None
    por_cuenta, fechas = [], []
    ids = [c["id"] for c in cuentas] + [k for k in filas if k not in [c["id"] for c in cuentas]]
    for cid in ids:
        c = next((x for x in cuentas if x["id"] == cid), None) or {"id": cid, "nombre": str(cid), "tipo": "broker_extranjero"}
        rs = sorted(filas.get(cid, []), key=lambda x: (x["fecha"] or "", x["tipo"] != "venta"))
        nombre = c.get("nombre") or str(cid)
        casa = c.get("tipo") == "casa_bolsa_mx"
        constancia = c.get("constancia") if isinstance(c.get("constancia"), bool) else casa
        dudas = sorted({x["ticker"] for x in rs if x["regimen"] == "mx_129_broker_ext_sic"
                        and (valores.get(x["ticker"]) or {}).get("sic") is None and (valores.get(x["ticker"]) or {}).get("pais") != "MX"})
        if res == "MX":
            quien = ("%s calcula · te da constancia" % nombre) if casa else ("Tú calculas · %s" % ("te da constancia" if constancia else "no da constancia"))
            if casa:
                regla = "México · 10 % (art. 129)"
            elif any(x["regimen"] == "mx_general_no_sic" for x in rs):
                regla = "México · tarifa: acción que no está en el SIC"
            elif dudas:
                regla = "México · 10 % · SIC por confirmar"
            else:
                regla = "México · 10 % · acción en el SIC"
        else:
            quien = "Tú declaras · tu broker te da el reporte del año"
            regla = "%s · %s" % (_PAIS_NOMBRE.get(res, res or "?"), "corto y largo plazo" if res == "US" else "base del ahorro" if res == "ES" else "")
        completo = all(x["impuesto"] is not None for x in rs)
        imp = sum(x["impuesto"] or 0.0 for x in rs)
        ret = sum(x["retenido"] or 0.0 for x in rs)
        toca = []
        dia17 = 0.0
        for x in rs:
            if x.get("fecha_limite") and (x["por_pagar"] or 0) > 0.005:
                dia17 += x["por_pagar"]
                toca.append({"tipo": "pago", "fecha": x["fecha_limite"], "monto": x["por_pagar"], "cuenta": cid,
                             "texto": "Pagar %s %s a más tardar el %s (10 %% del dividendo de %s)" % (_fmt(x["por_pagar"]), local, _dia(x["fecha_limite"]), x["ticker"]),
                             "vencido": bool(_fecha(x["fecha_limite"]) < hoy)})
            for p in x["pasos"]:
                if p["texto"] == "Posible pago provisional":
                    toca.append({"tipo": "pago", "fecha": None, "monto": p["valor"], "cuenta": cid,
                                 "texto": "Revisar el pago provisional de la venta de %s: %s" % (x["ticker"], p["detalle"])})
        for t in dudas:
            toca.append({"tipo": "confirmar", "fecha": None, "monto": None, "cuenta": cid,
                         "texto": "Confirmar si %s está en el SIC: si no está, su impuesto se calcula con tarifa y puede subir" % t})
        if res == "MX" and constancia and rs:
            # la ley no fija el día en que la casa de bolsa entrega la constancia; en la práctica sale en febrero
            toca.append({"tipo": "documento", "fecha": "%d-02-15" % (anio + 1), "monto": None, "cuenta": cid, "fecha_aproximada": True,
                         "texto": "Bajar la constancia fiscal %d de %s (normalmente sale en febrero)" % (anio, nombre)})
        resto = imp - ret - dia17
        if anual and resto > 0.005:
            toca.append({"tipo": "anual", "fecha": anual.isoformat(), "monto": _r2(resto), "cuenta": cid,
                         "texto": "%s %s van en tu declaración anual (a más tardar el %s)" % (_fmt(resto), local, _dia(anual))})
        if not toca and rs:
            toca.append({"tipo": "nada", "fecha": None, "monto": None, "cuenta": cid, "texto": "Nada que pagar por esta cuenta."})
        fechas += [t for t in toca if t["fecha"] and t["tipo"] in ("pago", "documento")]
        por_cuenta.append({"cuenta": cid, "nombre": nombre, "abrev": c.get("abrev") or "", "tipo": c.get("tipo"), "quien_calcula": quien, "regla": regla,
                           "gano": _r2(sum(x["gano"] or 0.0 for x in rs)), "impuesto": _r2(imp), "retenido": _r2(ret),
                           "por_pagar": _r2(imp - ret), "completo": completo, "renglones": rs, "te_toca": toca})
    tot = r.get("totales") or {}
    fechas.append({"tipo": "cierre", "fecha": "%d-12-31" % anio, "monto": None, "cuenta": None,
                   "texto": "Cierra el año %d: último día para que una venta (con ganancia o con pérdida) cuente en este año" % anio})
    if anual:
        dia17 = sum(t["monto"] or 0.0 for t in fechas if t["tipo"] == "pago")
        resto = max(_num(tot.get("por_pagar")) - dia17, 0.0)
        fechas.append({"tipo": "anual", "fecha": anual.isoformat(), "monto": _r2(resto), "cuenta": None,
                       "texto": "Declaración anual %d%s" % (anio, (": %s %s estimados" % (_fmt(resto), local)) if resto > 0.005 else ""),
                       "completo": bool(tot.get("completo", True))})
    w8 = r.get("w8ben") or {}
    vistos = set()
    for d in cartera.get("documentos") or []:
        if isinstance(d, dict) and d.get("tipo") == "w8ben" and d.get("vence"):
            vistos.add(d.get("cuenta"))
            fechas.append({"tipo": "documento", "fecha": d["vence"], "monto": None, "cuenta": d.get("cuenta"),
                           "texto": "Vence tu W-8BEN: sin él EE. UU. retiene 30 % de tus dividendos en vez de 10 %"})
    if w8.get("vence") and not vistos:
        fechas.append({"tipo": "documento", "fecha": w8["vence"], "monto": None, "cuenta": None,
                       "texto": "Vence tu W-8BEN: sin él EE. UU. retiene 30 % de tus dividendos en vez de 10 %"})
    fechas.sort(key=lambda t: t["fecha"])
    for t in fechas:
        t["dias"] = (_fecha(t["fecha"]) - hoy).days
    return {"por_cuenta": por_cuenta, "fechas": fechas, "te_toca": [t for c in por_cuenta for t in c["te_toca"] if t["tipo"] != "nada"],
            "resumen": resumen_anual(r)}


def _venta_op(cartera, v, i, etiqueta, local):
    """Convierte una venta simulada en una operación para el motor. Necesita precio; y tipo de cambio si no es tu moneda."""
    if not isinstance(v, dict):
        raise ValueError("Cada venta debe ser un objeto con ticker, cuenta, cantidad, precio y fecha.")
    tk = str(v.get("ticker") or "").strip().upper()
    f = _fecha(v.get("fecha"))
    cant, precio = _num(v.get("cantidad")), v.get("precio")
    if not tk or f is None or cant <= 0:
        raise ValueError("A una venta le falta el ticker, la fecha (AAAA-MM-DD) o la cantidad.")
    if precio is None or _num(precio) <= 0:
        raise ValueError("Falta el precio de venta de %s." % tk)
    moneda = v.get("moneda")
    if not moneda:
        for o in cartera.get("operaciones") or []:
            if isinstance(o, dict) and o.get("ticker") == tk and o.get("cuenta") == v.get("cuenta") and o.get("tipo") == "compra":
                moneda = o.get("moneda")
        moneda = moneda or local
    tc = v.get("tc")
    if moneda == local:
        tc = 1.0
    elif tc is None or _num(tc) <= 0:
        raise ValueError("Falta el tipo de cambio %s→%s para simular la venta de %s." % (moneda, local, tk))
    return {"id": "sim-%s-%d" % (etiqueta, i), "fecha": f.isoformat(), "tipo": "venta", "cuenta": v.get("cuenta"), "ticker": tk,
            "cantidad": cant, "precio": _num(precio), "comision": _num(v.get("comision")), "moneda": moneda, "tc": float(tc),
            "retencion_ext": 0.0, "retencion_local": 0.0}


def _con_ventas(cartera, ops):
    return dict(cartera, operaciones=list(cartera.get("operaciones") or []) + ops)


def _foto(r):
    t = r.get("totales") or {}
    return {"anio": r.get("anio"), "ganancia_anio": resumen_anual(r)["gano"], "impuesto_anio": t.get("impuesto"),
            "retenido": t.get("retenido"), "por_pagar": t.get("por_pagar"), "completo": bool(t.get("completo"))}


def _dif_impuesto(a, b):
    """Impuesto de `b` menos el de `a`, régimen por régimen. Un régimen que no se pudo calcular en ninguno de los
    dos y que no cambió (misma base) no estorba; si cambió y no se puede calcular, el resultado es None."""
    ra = {r.get("clave"): r for r in a.get("regimenes") or []}
    total = 0.0
    for r in b.get("regimenes") or []:
        x = ra.get(r.get("clave")) or {}
        ia, ib = x.get("impuesto"), r.get("impuesto")
        if ia is None and ib is None:
            if abs(_num(x.get("base")) - _num(r.get("base"))) > 0.005:
                return None
            continue
        if ia is None or ib is None:
            return None
        total += ib - ia
    return _r2(total)


def impuesto_marginal(cartera, ventas, anio=None, tablas=None, base=None):
    """Cuánto cambia el impuesto del año si además haces estas ventas (negativo = una pérdida que te ahorra impuesto).
    Devuelve (diferencia o None si falta algún dato, resultado con las ventas). Es un estimado: usa el precio y el
    tipo de cambio que le des, y la inflación publicada hasta hoy."""
    local = MONEDAS.get(((cartera or {}).get("perfil") or {}).get("residencia"), "")
    ops = [_venta_op(cartera, v, i, "m", local) for i, v in enumerate(ventas)]
    anio = int(anio or _fecha(ops[0]["fecha"]).year)
    base = base or calcular(cartera, anio, tablas)
    r = calcular(_con_ventas(cartera, ops), anio, tablas)
    return _dif_impuesto(base, r), r


def simular(cartera, ventas, perdidas=None, hoy=None, tablas=None):
    """Compara tres caminos sin guardar nada: como está hoy, vender en el año de la fecha que diste, y vender esas
    mismas acciones en enero del año siguiente. `perdidas` = ventas con pérdida que se suman en el año de la fecha.

    Cada venta: {ticker, cuenta, cantidad, precio, fecha, moneda?, tc?, comision?}. El precio es obligatorio aquí
    (la ruta de la app pone el de hoy si no lo das). Lanza ValueError con un mensaje claro si falta algo."""
    cartera = cartera if isinstance(cartera, dict) else {}
    res = (cartera.get("perfil") or {}).get("residencia")
    local = MONEDAS.get(res, "")
    hoy = _fecha(hoy) or datetime.date.today()
    if not isinstance(ventas, list) or not ventas:
        raise ValueError("Dime al menos una venta para simular.")
    ops = [_venta_op(cartera, v, i, "v", local) for i, v in enumerate(ventas)]
    anios = {_fecha(o["fecha"]).year for o in ops}
    if len(anios) > 1:
        raise ValueError("Todas las ventas de una simulación deben caer en el mismo año.")
    Y = anios.pop()
    per = []
    for i, v in enumerate(perdidas or []):
        v = dict(v, fecha=v.get("fecha") or ops[0]["fecha"])
        per.append(_venta_op(cartera, v, i, "p", local))
    # que alcancen las acciones
    tengo = {(p["cuenta"], p["ticker"]): p["cantidad"] for p in posiciones(cartera)["posiciones"]}
    pido = {}
    for o in ops + per:
        pido[(o["cuenta"], o["ticker"])] = pido.get((o["cuenta"], o["ticker"]), 0.0) + o["cantidad"]
    for k, n in pido.items():
        if n > tengo.get(k, 0.0) + EPS:
            raise ValueError("Quieres vender %s %s y en esa cuenta tienes %s." % (_fmt_c(n), k[1], _fmt_c(tengo.get(k, 0.0))))

    def paga(anio):
        f = fecha_anual(res, anio) if res in _ANUAL else None
        return "%04d-%02d" % (f.year, f.month) if f else None

    def recibe(lista):
        return _r2(sum((o["cantidad"] * o["precio"] - o["comision"]) * o["tc"] for o in lista))

    base_hoy = calcular(cartera, hoy.year, tablas)
    base_Y = base_hoy if Y == hoy.year else calcular(cartera, Y, tablas)
    r_fecha = calcular(_con_ventas(cartera, ops + per), Y, tablas)
    enero = [dict(o, fecha="%d-01-02" % (Y + 1)) for o in ops]
    c_enero = _con_ventas(cartera, enero + per)
    r_enero_Y = calcular(c_enero, Y, tablas)
    r_enero_sig = calcular(c_enero, Y + 1, tablas)
    base_sig = calcular(_con_ventas(cartera, per), Y + 1, tablas)

    dif = _dif_impuesto

    e_hoy = dict(_foto(base_hoy), nombre="Como está hoy", clave="hoy", efectivo_recibes=None, se_paga=paga(hoy.year), fecha_venta=None)
    e_fecha = dict(_foto(r_fecha), nombre="Vendes el %s" % _dia(ops[0]["fecha"]) + (" + la pérdida" if per else ""), clave="fecha",
                   efectivo_recibes=recibe(ops + per), se_paga=paga(Y), fecha_venta=ops[0]["fecha"], impuesto_extra=dif(base_Y, r_fecha))
    e_enero = dict(_foto(r_enero_Y), nombre="Vendes en enero de %d" % (Y + 1), clave="enero", efectivo_recibes=recibe(enero + per),
                   se_paga=paga(Y), fecha_venta=enero[0]["fecha"], impuesto_extra=dif(base_Y, r_enero_Y),
                   anio_siguiente=Y + 1, impuesto_anio_siguiente=dif(base_sig, r_enero_sig), se_paga_siguiente=paga(Y + 1))
    texto = []
    m = lambda x: "%s %s" % (_fmt(abs(x)), local)
    x = e_fecha["impuesto_extra"]
    if x is None:
        texto.append("No pude calcular todo el impuesto: faltan datos (mira los avisos).")
    else:
        texto.append("Si vendes el %s: tu impuesto de %d %s %s y se paga en %s. Recibes %s."
                     % (_dia(ops[0]["fecha"]), Y, "sube" if x >= 0 else "baja", m(x), _mes_largo(paga(Y)), m(e_fecha["efectivo_recibes"])))
    if per and x is not None:
        solo = dif(base_Y, calcular(_con_ventas(cartera, ops), Y, tablas))
        if solo is not None:
            ahorro = solo - x
            texto.append(("Vender con pérdida te ahorra %s de impuesto en %d." % (m(ahorro), Y)) if ahorro > 0.005
                         else "La venta con pérdida no baja tu impuesto de %d (no hay ganancia del mismo tipo de donde restarla)." % Y)
    y = e_enero["impuesto_anio_siguiente"]
    if y is not None:
        texto.append("Si esperas a enero de %d: el impuesto de esa venta (%s) pasa al año %d y se paga en %s, un año después."
                     % (Y + 1, m(y), Y + 1, _mes_largo(paga(Y + 1))))
    texto.append("Riesgo de esperar: el precio puede moverse de aquí a enero. Este cálculo usa el mismo precio en los dos casos.")
    texto.append("Es un estimado: usa el precio y el tipo de cambio que diste (o los de hoy) y la inflación publicada hasta hoy. " + NOTA)
    avisos = []
    for r in (r_fecha, r_enero_Y, r_enero_sig):
        for a in r.get("avisos") or []:
            _avisar(avisos, a)
    return {"base": _foto(base_hoy), "escenarios": [e_hoy, e_fecha, e_enero], "texto": texto, "avisos": avisos, "moneda": local,
            "ventas": [{k: o[k] for k in ("ticker", "cuenta", "cantidad", "precio", "fecha", "moneda", "tc")} for o in ops + per],
            "nota": NOTA}


def _mes_largo(aaaa_mm):
    if not aaaa_mm:
        return "tu declaración anual"
    nombres = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"]
    return "%s de %s" % (nombres[int(aaaa_mm[5:7]) - 1], aaaa_mm[:4])


if __name__ == "__main__":
    import sys
    if len(sys.argv) < 3:
        print("Uso: python impuestos.py cartera.json AÑO")
        sys.exit(1)
    with open(sys.argv[1], encoding="utf-8") as _f:
        print(json.dumps(calcular(json.load(_f), int(sys.argv[2])), ensure_ascii=False, indent=1))
