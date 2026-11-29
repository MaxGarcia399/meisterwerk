"""Meisterwerk · cartera: tus cuentas, compras, ventas y dividendos, el screener de compra y venta, y el tipo de cambio.

Todo vive en UN archivo dentro de tu biblioteca (`cartera.mwc.json`), con sus versiones anteriores en `.versiones/_cartera/`.
Solo biblioteca estándar. Los impuestos se calculan en `impuestos.py`; el Excel, en `excel_export.py`.
"""
import datetime
import json
import os
import re
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

import valuacion as VAL

ARCHIVO = "cartera.mwc.json"
VERSIONES = 20
MONEDA_LOCAL = {"MX": "MXN", "US": "USD", "ES": "EUR"}
TIPOS_CUENTA = {"casa_bolsa_mx": "Casa de bolsa mexicana", "broker_extranjero": "Broker extranjero", "broker_us": "Broker de EE. UU.",
                "broker_es": "Broker de España", "ira_us": "IRA (EE. UU.)", "banco": "Banco", "otro": "Otra cuenta (cetes, fondo…)"}
TIPOS_OP = ("compra", "venta", "dividendo", "deposito", "retiro")
TIPOS_EFECTIVO = ("deposito", "retiro")           # solo mueven efectivo: no llevan ticker ni cuentan para impuestos
SCHEMA = 2
ARCHIVO_PROPUESTAS = "cartera.propuestas.json"
CAMPOS_COMISION = ("por_accion", "minimo", "pct", "maximo_pct", "fija", "iva")
ESTADOS_DOC = ("por_hacer", "vigente", "por_llegar", "guardado")
TIPOS_DOC = ("w8ben", "constancia_mx", "1042s", "pago_dia_17", "declaracion_anual", "otro")
RE_COLOR = re.compile(r"^#[0-9A-Fa-f]{6}$")
RE_URL = re.compile(r"^https?://\S{4,400}$")
UA = "Mozilla/5.0 (Meisterwerk)"
RE_FECHA = re.compile(r"^\d{4}-\d{2}-\d{2}$")
RE_MONEDA = re.compile(r"^[A-Z]{3}$")


class ErrorCartera(Exception):
    """Un dato de la cartera no es válido. El mensaje se le muestra a la persona."""

    def __init__(self, mensaje, status=400):
        Exception.__init__(self, mensaje)
        self.mensaje = mensaje
        self.status = status


def ok(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and x == x and x not in (float("inf"), float("-inf"))


def _num(x, defecto=None, minimo=None, nombre="número"):
    if x is None or x == "":
        return defecto
    try:
        v = float(str(x).replace(",", "")) if not ok(x) else float(x)
    except ValueError:
        raise ErrorCartera("«%s» no es un número válido en %s." % (x, nombre))
    if not ok(v):
        raise ErrorCartera("Falta un número válido en %s." % nombre)
    if minimo is not None and v < minimo:
        raise ErrorCartera("%s no puede ser menor que %s." % (nombre.capitalize(), minimo))
    return v


def _txt(x, largo=120):
    return str(x or "").strip()[:largo]


def _fecha(x, nombre="la fecha"):
    s = _txt(x, 10)
    if not RE_FECHA.match(s):
        raise ErrorCartera("Escribe %s como AAAA-MM-DD." % nombre)
    try:
        datetime.date.fromisoformat(s)
    except ValueError:
        raise ErrorCartera("%s no existe en el calendario: %s." % (nombre.capitalize(), s))
    return s


def _id(prefijo):
    return "%s-%s" % (prefijo, format(int(time.time() * 1000), "x") + os.urandom(2).hex())


def vacia():
    return {"schema": SCHEMA, "perfil": {"residencia": "MX", "us_estado_civil": "soltero", "us_ingreso_gravable": None, "us_tasa_ordinaria": None,
                                   "mx_otros_ingresos": None, "w8ben_firma": None},
            "ajustes": {"margen_venta": 0.15}, "cuentas": [], "operaciones": [], "valores": {}, "objetivos": {}, "documentos": [], "planes": []}


def abreviar(nombre):
    """Abreviatura corta de una cuenta: «Interactive Brokers» → «IB», «GBM» → «GBM»."""
    pal = [w for w in re.split(r"[^0-9A-Za-zÁÉÍÓÚÜÑáéíóúüñ]+", str(nombre or "")) if w]
    if not pal:
        return ""
    if len(pal) == 1:
        return pal[0][:5].upper()
    return "".join(w[0] for w in pal[:4]).upper()


def _comision(x, nombre, cuenta):
    """Una regla de comisión limpia. pct, maximo_pct e iva son fracciones (0.0025 = 0.25 %)."""
    x = x if isinstance(x, dict) else {}
    d = {}
    for k in CAMPOS_COMISION:
        v = _num(x.get(k), None, 0, "%s (%s) de «%s»" % (nombre, k, cuenta))
        if k in ("pct", "maximo_pct", "iva") and v is not None and v > 1:
            raise ErrorCartera("En «%s», %s (%s) va como fracción: 0.01 es 1 %%, 0.16 es 16 %%. Recibí %s." % (cuenta, nombre, k, _corto(v)))
        d[k] = (v or None) if k == "maximo_pct" else (v or 0.0)
    return d


def _cuenta_extra(q, nombre, tipo):
    """Los datos de una cuenta que llegaron con la versión 2 (comisiones, efectivo, fuentes…), ya revisados."""
    color = _txt(q.get("color"), 9)
    if color and not RE_COLOR.match(color):
        raise ErrorCartera("El color de «%s» debe ir como #RRGGBB (por ejemplo #B3282D)." % nombre)
    tc = _txt(q.get("tc"), 10).lower() or "dof"
    if tc not in ("dof", "propio"):
        raise ErrorCartera("El tipo de cambio de «%s» debe ser «dof» o «propio»." % nombre)
    ret = _num(q.get("ret_dividendos"), None, 0, "la retención de dividendos de «%s»" % nombre)
    if ret is not None and ret > 1:
        raise ErrorCartera("La retención de dividendos de «%s» va como fracción: 0.10 es 10 %%." % nombre)
    ef = q.get("efectivo")
    efectivo = None
    if isinstance(ef, dict) and ef.get("saldo") not in (None, ""):
        try:
            saldo = float(str(ef.get("saldo")).replace(",", ""))
        except ValueError:
            raise ErrorCartera("El saldo en efectivo de «%s» no es un número." % nombre)
        if not ok(saldo):
            raise ErrorCartera("El saldo en efectivo de «%s» no es un número." % nombre)
        efectivo = {"saldo": saldo, "fecha": _fecha(ef.get("fecha") or datetime.date.today().isoformat(), "la fecha del saldo de «%s»" % nombre)}
    fuentes = []
    for f in q.get("fuentes") if isinstance(q.get("fuentes"), list) else []:
        if not isinstance(f, dict) or not _txt(f.get("campo"), 60):
            continue
        url = _txt(f.get("url"), 400)
        if url and not RE_URL.match(url):
            raise ErrorCartera("La fuente de «%s» en «%s» debe ser una dirección web (https://…)." % (_txt(f.get("campo"), 60), nombre))
        fuentes.append({"campo": _txt(f.get("campo"), 60), "url": url, "fecha": _txt(f.get("fecha"), 10), "por": _txt(f.get("por"), 40)})
    cv = q.get("comision_venta")
    const = q.get("constancia")
    return {"abrev": (_txt(q.get("abrev"), 8) or abreviar(nombre))[:8], "color": color or None, "plan": _txt(q.get("plan"), 60),
            "comision": _comision(q.get("comision"), "la comisión", nombre),
            "comision_venta": _comision(cv, "la comisión de venta", nombre) if isinstance(cv, dict) else None,
            "cargos_venta": _txt(q.get("cargos_venta"), 120), "tc": tc, "ret_dividendos": ret,
            "constancia": const if isinstance(const, bool) else tipo == "casa_bolsa_mx",
            "efectivo": efectivo, "fuentes": fuentes[:60]}


def vencimiento_w8ben(firmado):
    """El W-8BEN vale hasta el último día del tercer año calendario siguiente a la firma (instrucciones del IRS,
    «Expiration of Form W-8BEN»): firmado el 30-sep-2015 → 31-dic-2018."""
    try:
        return "%04d-12-31" % (datetime.date.fromisoformat(str(firmado)[:10]).year + 3)
    except (TypeError, ValueError):
        return None


def _documentos(lista, cuentas):
    out, vistos = [], set()
    for d in lista if isinstance(lista, list) else []:
        if not isinstance(d, dict):
            continue
        tipo = _txt(d.get("tipo"), 30).lower() or "otro"
        if tipo not in TIPOS_DOC:
            raise ErrorCartera("No conozco el tipo de documento «%s». Los que hay: %s." % (tipo, ", ".join(TIPOS_DOC)))
        cta = _txt(d.get("cuenta"), 40) or None
        if cta and cta not in cuentas:
            raise ErrorCartera("Un documento apunta a una cuenta que no existe.")
        est = _txt(d.get("estado"), 20) or "por_hacer"
        if est not in ESTADOS_DOC:
            raise ErrorCartera("El estado de un documento debe ser: por_hacer, vigente, por_llegar o guardado.")
        anio = _num(d.get("anio"), None, 1990, "el año del documento")
        fechas = {k: (_fecha(d[k], "la fecha «%s» del documento" % k) if d.get(k) else None) for k in ("firmado", "subido", "vence")}
        if tipo == "w8ben" and fechas["firmado"] and not fechas["vence"]:
            fechas["vence"] = vencimiento_w8ben(fechas["firmado"])
        i = _txt(d.get("id"), 40) or _id("d")
        if i in vistos:
            i = _id("d")
        vistos.add(i)
        out.append({"id": i, "tipo": tipo, "cuenta": cta, "anio": int(anio) if anio is not None else None, "firmado": fechas["firmado"],
                    "subido": fechas["subido"], "vence": fechas["vence"], "estado": est, "nota": _txt(d.get("nota"), 300),
                    "archivo": _txt(d.get("archivo"), 300) or None, "titulo": _txt(d.get("titulo"), 80)})
    return out


def _planes(lista, cuentas):
    out, vistos = [], set()
    for p in lista if isinstance(lista, list) else []:
        if not isinstance(p, dict):
            continue
        ventas = []
        for v in p.get("ventas") if isinstance(p.get("ventas"), list) else []:
            if not isinstance(v, dict):
                continue
            tk = _txt(v.get("ticker"), 20).upper()
            if not tk:
                raise ErrorCartera("A una venta de tu plan le falta el ticker.")
            if v.get("cuenta") not in cuentas:
                raise ErrorCartera("Una venta de tu plan (%s) apunta a una cuenta que no existe." % tk)
            cant = _num(v.get("cantidad"), None, 0, "la cantidad del plan")
            if not cant:
                raise ErrorCartera("La cantidad de %s en tu plan debe ser mayor que cero." % tk)
            ventas.append({"ticker": tk, "cuenta": v["cuenta"], "cantidad": cant, "precio": _num(v.get("precio"), None, 0, "el precio del plan"),
                           "fecha": _fecha(v.get("fecha"), "la fecha del plan")})
        i = _txt(p.get("id"), 40) or _id("p")
        if i in vistos:
            i = _id("p")
        vistos.add(i)
        out.append({"id": i, "nombre": _txt(p.get("nombre"), 80) or "Plan", "ventas": ventas,
                    "creado": _txt(p.get("creado"), 10) or datetime.date.today().isoformat(), "nota": _txt(p.get("nota"), 300)})
    return out


def normalizar(c):
    """Revisa y ordena una cartera. Lanza ErrorCartera con un mensaje claro si algo no cuadra."""
    if not isinstance(c, dict):
        raise ErrorCartera("La cartera debe ser un objeto JSON.")
    base = vacia()
    p = dict(base["perfil"], **(c.get("perfil") if isinstance(c.get("perfil"), dict) else {}))
    if p.get("residencia") not in MONEDA_LOCAL:
        raise ErrorCartera("La residencia debe ser MX, US o ES.")
    if p.get("us_estado_civil") not in ("soltero", "casados", "separado", "jefe"):
        p["us_estado_civil"] = "soltero"
    for k in ("us_ingreso_gravable", "us_tasa_ordinaria", "mx_otros_ingresos"):
        p[k] = _num(p.get(k), None, 0, k)
    p["w8ben_firma"] = _fecha(p["w8ben_firma"], "la fecha de tu W-8BEN") if p.get("w8ben_firma") else None
    perfil = {k: p[k] for k in base["perfil"]}

    aj = c.get("ajustes") if isinstance(c.get("ajustes"), dict) else {}
    margen = _num(aj.get("margen_venta"), 0.15, 0, "el margen de venta")
    ajustes = {"margen_venta": min(margen, 5.0)}

    cuentas, vistos = [], set()
    for q in c.get("cuentas") or []:
        if not isinstance(q, dict):
            continue
        nombre = _txt(q.get("nombre"), 60)
        if not nombre:
            raise ErrorCartera("Cada cuenta necesita un nombre.")
        tipo = q.get("tipo")
        if tipo not in TIPOS_CUENTA:
            raise ErrorCartera("El tipo de la cuenta «%s» no es válido." % nombre)
        mon = _txt(q.get("moneda"), 12).upper()
        if not RE_MONEDA.match(mon):
            raise ErrorCartera("La moneda de la cuenta «%s» debe tener 3 letras (USD, MXN, EUR…)." % nombre)
        i = _txt(q.get("id"), 40) or _id("c")
        if i in vistos:
            raise ErrorCartera("Hay dos cuentas con el mismo identificador.")
        vistos.add(i)
        cuentas.append(dict({"id": i, "nombre": nombre, "pais": _txt(q.get("pais"), 2).upper() or "MX", "tipo": tipo, "moneda": mon},
                            **_cuenta_extra(q, nombre, tipo)))
    moneda_de = {q["id"]: q["moneda"] for q in cuentas}

    ops, vistos_op = [], set()
    for o in c.get("operaciones") or []:
        if not isinstance(o, dict):
            continue
        tipo = o.get("tipo")
        if tipo not in TIPOS_OP:
            raise ErrorCartera("El tipo de operación debe ser compra, venta o dividendo (o depósito y retiro de efectivo).")
        cash = tipo in TIPOS_EFECTIVO
        tk = "" if cash else _txt(o.get("ticker"), 20).upper()
        que = ("un depósito" if tipo == "deposito" else "un retiro") if cash else tk
        if not cash and not tk:
            raise ErrorCartera("Falta el ticker de una operación.")
        if o.get("cuenta") not in vistos:
            raise ErrorCartera("La operación de %s apunta a una cuenta que no existe." % que)
        cant = _num(o.get("cantidad"), None, 0, "el monto" if cash else "la cantidad")
        precio = 1.0 if cash else _num(o.get("precio"), None, 0, "el precio")
        if not cant:
            raise ErrorCartera(("El monto de %s debe ser mayor que cero." if cash else "La cantidad de %s debe ser mayor que cero.") % que)
        if precio is None:
            raise ErrorCartera("Falta el precio de %s." % tk)
        mon = _txt(o.get("moneda"), 12).upper() or (moneda_de[o["cuenta"]] if cash else "")
        if not RE_MONEDA.match(mon):
            raise ErrorCartera("La moneda de la operación de %s debe tener 3 letras." % tk)
        tc = _num(o.get("tc"), None, 0, "el tipo de cambio")
        if tc == 0:
            tc = None
        i = _txt(o.get("id"), 40) or _id("o")
        if i in vistos_op:
            i = _id("o")
        vistos_op.add(i)
        d = {"id": i, "fecha": _fecha(o.get("fecha")), "tipo": tipo, "cuenta": o["cuenta"], "ticker": tk, "cantidad": cant, "precio": precio,
             "comision": _num(o.get("comision"), 0.0, 0, "la comisión"), "moneda": mon, "tc": tc, "tc_fuente": _txt(o.get("tc_fuente"), 80),
             "retencion_ext": _num(o.get("retencion_ext"), 0.0, 0, "la retención extranjera"),
             "retencion_local": _num(o.get("retencion_local"), 0.0, 0, "la retención local"), "nota": _txt(o.get("nota"), 200)}
        if _txt(o.get("analisis"), 120):
            d["analisis"] = _txt(o.get("analisis"), 120)
        if isinstance(o.get("lotes"), list):
            d["lotes"] = [_txt(x, 40) for x in o["lotes"] if _txt(x, 40)]
        ops.append(d)
    ops.sort(key=lambda o: (o["fecha"], {"deposito": -1, "compra": 0, "dividendo": 1, "venta": 2, "retiro": 3}[o["tipo"]], o["id"]))

    valores = {}
    for tk, v in (c.get("valores") if isinstance(c.get("valores"), dict) else {}).items():
        if not isinstance(v, dict):
            continue
        t = _txt(tk, 20).upper()
        if t:
            valores[t] = {"sic": v.get("sic") if isinstance(v.get("sic"), bool) else None, "emisora": _txt(v.get("emisora"), 80) or t,
                          "serie": _txt(v.get("serie"), 12) or None, "pais": _txt(v.get("pais"), 2).upper() or None,
                          "mercado_ue": v.get("mercado_ue") if isinstance(v.get("mercado_ue"), bool) else None,
                          "revisado": _txt(v.get("revisado"), 10) or None}
    objetivos = {}
    for i, v in (c.get("objetivos") if isinstance(c.get("objetivos"), dict) else {}).items():
        if isinstance(v, dict) and ok(_num(v.get("venta"), None, 0, "el precio de venta")):
            objetivos[_txt(i, 120)] = {"venta": float(v["venta"])}
    return {"schema": SCHEMA, "perfil": perfil, "ajustes": ajustes, "cuentas": cuentas, "operaciones": ops, "valores": valores, "objetivos": objetivos,
            "documentos": _documentos(c.get("documentos"), vistos), "planes": _planes(c.get("planes"), vistos)}


# ---------------------------------------------------------------- archivo
class Cartera:
    def __init__(self, raiz):
        self.raiz = os.path.abspath(raiz)
        self.ruta = os.path.join(self.raiz, ARCHIVO)
        self._lock = threading.RLock()

    def sello(self):
        try:
            return str(os.stat(self.ruta).st_mtime_ns)
        except OSError:
            return ""

    def leer(self):
        with self._lock:
            try:
                with open(self.ruta, encoding="utf-8-sig") as f:
                    return normalizar(json.load(f))
            except FileNotFoundError:
                return vacia()
            except (ValueError, ErrorCartera) as e:
                raise ErrorCartera("No pude leer tu cartera (%s): %s. Tus versiones anteriores están en .versiones/_cartera." % (ARCHIVO, e), 500)

    def guardar(self, c, sello=None):
        c = normalizar(c)
        with self._lock:
            actual = self.sello()
            if sello is not None and actual and str(sello) != actual:
                raise ErrorCartera("Tu cartera cambió en otra ventana. Vuelve a cargarla antes de guardar.", 409)
            os.makedirs(self.raiz, exist_ok=True)
            if os.path.isfile(self.ruta):
                self._version()
            datos = json.dumps(c, ensure_ascii=False, indent=1).encode("utf-8")
            fd, tmp = tempfile.mkstemp(prefix=".mw-", suffix=".tmp", dir=self.raiz)
            try:
                with os.fdopen(fd, "wb") as f:
                    f.write(datos)
                    f.flush()
                    os.fsync(f.fileno())
                for i in range(20):
                    try:
                        os.replace(tmp, self.ruta)
                        break
                    except PermissionError:
                        if i == 19:
                            raise
                        time.sleep(0.05)
            except BaseException:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
                raise
            return c

    def _version(self):
        d = os.path.join(self.raiz, ".versiones", "_cartera")
        os.makedirs(d, exist_ok=True)
        try:
            with open(self.ruta, "rb") as f:
                previo = f.read()
            nombre = time.strftime("%Y%m%d-%H%M%S") + "-%03d.json" % (int(time.time() * 1000) % 1000)
            with open(os.path.join(d, nombre), "wb") as f:
                f.write(previo)
            viejos = sorted(x for x in os.listdir(d) if x.endswith(".json"))
            for x in viejos[:-VERSIONES]:
                os.unlink(os.path.join(d, x))
        except OSError:
            pass  # no poder versionar no impide guardar


# ---------------------------------------------------------------- posiciones (costo promedio simple, para verlas)
def moneda_local(c):
    return MONEDA_LOCAL.get((c.get("perfil") or {}).get("residencia"), "MXN")


def resumen(c, hasta=None):
    """Posiciones por cuenta y ticker (costo promedio en la moneda de la operación y en tu moneda), la ganancia de cada
    venta y los avisos. Es la vista «de cartera»; la ganancia FISCAL (con inflación, FIFO, etc.) la calcula impuestos.py."""
    local = moneda_local(c)
    pos, ventas, divs, avisos = {}, [], [], []
    for o in c.get("operaciones") or []:
        if hasta and o["fecha"] > hasta:
            continue
        if o["tipo"] in TIPOS_EFECTIVO:
            continue
        tc = o["tc"] if ok(o.get("tc")) else (1.0 if o["moneda"] == local else None)
        k = (o["cuenta"], o["ticker"])
        p = pos.setdefault(k, {"cuenta": o["cuenta"], "ticker": o["ticker"], "acciones": 0.0, "costo": 0.0, "costo_local": 0.0, "moneda": o["moneda"],
                               "sin_tc": False, "analisis": o.get("analisis")})
        if o.get("analisis"):
            p["analisis"] = o["analisis"]
        if o["tipo"] == "compra":
            total = o["cantidad"] * o["precio"] + o["comision"]
            p["acciones"] += o["cantidad"]
            p["costo"] += total
            if tc is None:
                p["sin_tc"] = True
            else:
                p["costo_local"] += total * tc
        elif o["tipo"] == "venta":
            cant = o["cantidad"]
            if cant > p["acciones"] + 1e-9:
                avisos.append("El %s vendes %s %s y a esa fecha tenías %s en esa cuenta. Revisa si falta una compra anterior."
                              % (o["fecha"], _corto(cant), o["ticker"], _corto(p["acciones"])))
            usada = min(cant, p["acciones"])
            prom = p["costo"] / p["acciones"] if p["acciones"] else 0.0
            prom_l = p["costo_local"] / p["acciones"] if p["acciones"] else 0.0
            neto = cant * o["precio"] - o["comision"]
            g = neto - prom * usada
            g_l = None if tc is None or p["sin_tc"] else neto * tc - prom_l * usada
            ventas.append({"id": o["id"], "fecha": o["fecha"], "cuenta": o["cuenta"], "ticker": o["ticker"], "cantidad": cant, "precio": o["precio"],
                           "moneda": o["moneda"], "costo": prom * usada, "venta": neto, "ganancia": g, "ganancia_local": g_l})
            p["acciones"] -= usada
            p["costo"] -= prom * usada
            p["costo_local"] -= prom_l * usada
            if p["acciones"] < 1e-9:
                p["acciones"], p["costo"], p["costo_local"], p["sin_tc"] = 0.0, 0.0, 0.0, False
        else:
            bruto = o["cantidad"] * o["precio"]
            neto = bruto - o["retencion_ext"] - o["retencion_local"] - o["comision"]
            divs.append({"id": o["id"], "fecha": o["fecha"], "cuenta": o["cuenta"], "ticker": o["ticker"], "moneda": o["moneda"], "bruto": bruto,
                         "retencion_ext": o["retencion_ext"], "retencion_local": o["retencion_local"], "neto": neto,
                         "neto_local": None if tc is None else neto * tc})
    posiciones = []
    for p in pos.values():
        if p["acciones"] <= 1e-9:
            continue
        posiciones.append({"cuenta": p["cuenta"], "ticker": p["ticker"], "acciones": p["acciones"], "costo_promedio": p["costo"] / p["acciones"],
                           "moneda": p["moneda"], "costo": p["costo"], "costo_local": None if p["sin_tc"] else p["costo_local"],
                           "analisis": p.get("analisis")})
    posiciones.sort(key=lambda x: (x["ticker"], x["cuenta"]))
    return {"moneda": local, "posiciones": posiciones, "ventas": ventas, "dividendos": divs, "avisos": avisos}


def _corto(x):
    return ("%.4f" % x).rstrip("0").rstrip(".")


def tenencia(c):
    """Acciones que tienes hoy por ticker (todas las cuentas)."""
    t = {}
    for p in resumen(c)["posiciones"]:
        t[p["ticker"]] = t.get(p["ticker"], 0.0) + p["acciones"]
    return t


# ---------------------------------------------------------------- screener de compra y venta
def valuada_por_ti(e):
    """¿Pusiste tú los supuestos? Mientras sigan los de fábrica, el screener no opina (igual que en la terminal)."""
    v = e.get("valuacion")
    if isinstance(v, dict) and isinstance(v.get("tuya"), bool):
        return v["tuya"]
    sup = e.get("supuestos") or {}
    for esc in VAL.ESCENARIOS:
        s = sup.get(esc)
        for k, val in (s if isinstance(s, dict) else {}).items():
            d = VAL.SUP_DEF.get(k)
            if d is not None and ok(val) and abs(val - d) > 1e-9:
                return True
    return False


def banda(raiz):
    try:
        with open(os.path.join(raiz, ".screener.json"), encoding="utf-8") as f:
            b = json.load(f).get("banda")
        return b if b in (0.05, 0.10, 0.15, 0.20) else 0.10
    except (OSError, ValueError, AttributeError):
        return 0.10


def estado(p, iv, sm, venta, tengo, b=0.10):
    """compra · venta (solo si tienes acciones) · sub · justa · sobre · sinv · rev · espera."""
    if not ok(iv):
        return "sinv"
    if iv <= 0:
        return "rev"
    if not ok(p) or p <= 0:
        return "espera"
    if ok(sm) and sm > 0 and p <= sm:
        return "compra"
    if tengo and ok(venta) and venta > 0 and p >= venta:
        return "venta"
    r = p / iv
    if r < 1 - b:
        return "sub"
    if r <= 1 + b:
        return "justa"
    return "sobre"


def screener(bib, cart, precios, con_precios=True):
    """Una fila por empresa de tu biblioteca: precio, tu valor, tu compra, tu venta, lo que tienes y el estado."""
    c = cart.leer()
    tengo = tenencia(c)
    margen = c["ajustes"]["margen_venta"]
    b = banda(bib.raiz)
    filas = []
    for a in bib.listar()["analisis"]:
        try:
            _, e = bib.leer(a["id"], solo_id=True)
        except Exception:  # noqa: BLE001 — un análisis dañado no tumba el screener
            continue
        ctx = VAL.contexto(e)
        filas.append({"id": a["id"], "ticker": a.get("ticker") or "", "nombre": a.get("nombre") or "", "carpeta": a.get("carpeta") or "",
                      "cotiza": ctx.get("ticker") or "", "moneda": ctx.get("moneda") or e.get("moneda") or "",
                      "moneda_estados": ctx.get("monedaEstados") or "", "tuya": valuada_por_ti(e),
                      "_e": e, "_ctx": ctx, "actualizado": a.get("actualizado")})
    cot = {}
    if con_precios:
        def uno(par):
            t, nombre, moneda = par
            try:  # con el nombre y la moneda, el servidor encuentra el símbolo correcto (KOFUBL → KOFUBL.MX)
                return t, (precios.precio(t, nombre=nombre, moneda=moneda) if nombre or moneda else precios.precio(t))
            except Exception:  # noqa: BLE001 — sin precio se queda «sin precio»
                return t, None
        pedir = {f["cotiza"]: (f["cotiza"], f["nombre"], f["_ctx"].get("monedaEstados") or "") for f in filas if f["cotiza"]}
        if pedir:
            with ThreadPoolExecutor(max_workers=8) as ex:
                cot = dict(ex.map(uno, [pedir[k] for k in sorted(pedir)]))
        # tipo de cambio cuando la acción cotiza en otra moneda que sus estados (ADR, CEMEXCPO.MX…)
        fxs = set()
        for f in filas:
            try:
                f["_ctx"] = VAL.contexto(f["_e"], cot.get(f["cotiza"]))
            except Exception:  # noqa: BLE001
                pass
            if f["_ctx"].get("tickerFX"):
                fxs.add(f["_ctx"]["tickerFX"])
        if fxs:
            with ThreadPoolExecutor(max_workers=8) as ex:
                cot.update(dict(ex.map(uno, [(t, "", "") for t in sorted(fxs)])))
    for f in filas:
        e, ctx = f.pop("_e"), f.pop("_ctx")
        q = cot.get(f["cotiza"]) or {}
        fx = (cot.get(ctx.get("tickerFX")) or {}).get("precio") if ctx.get("tickerFX") else None
        try:
            V, _, aviso = VAL.valorar(e, fx, q or None)
        except Exception:  # noqa: BLE001
            V, aviso = None, "No pude calcular la valuación."
        V = V or {}
        iv, sm = (V.get("iv"), V.get("sm")) if f["tuya"] else (None, None)
        p = q.get("precio") if ok(q.get("precio")) and q.get("precio") > 0 else None
        viejo = False
        if p is None:  # sin cotización en vivo: el último precio que guardó la app al abrir el análisis
            r = e.get("resumen") if isinstance(e.get("resumen"), dict) else {}
            if ok(r.get("precio")) and r["precio"] > 0 and (r.get("tickerCotizacion") or f["cotiza"]) == f["cotiza"]:
                p, viejo = r["precio"], True
        manual = (c["objetivos"].get(f["id"]) or {}).get("venta")
        venta = manual if ok(manual) else (iv * (1 + margen) if ok(iv) and iv > 0 else None)
        t = tengo.get(f["cotiza"], 0.0) or tengo.get(f["ticker"], 0.0)
        est = estado(p, iv, sm, venta, t > 0, b)
        f.update({"precio": p, "precio_guardado": viejo, "mercado": q.get("estado_mercado"), "fresco": bool(q.get("fresco")), "hora": q.get("hora") or "", "moneda": q.get("moneda") or f["moneda"], "iv": iv, "compra": sm, "venta": venta,
                  "venta_manual": ok(manual), "tengo": t, "estado": est, "aviso": aviso or "", "con_datos": bool(V),
                  "cerca_compra": bool(est not in ("compra", "sinv", "rev", "espera") and ok(sm) and sm > 0 and p <= sm * 1.10),
                  "cerca_venta": bool(est not in ("venta", "sinv", "rev", "espera") and t > 0 and ok(venta) and p >= venta * 0.90)})
    return {"filas": filas, "banda": b, "margen_venta": margen, "moneda_local": moneda_local(c)}


# ---------------------------------------------------------------- tipo de cambio del día
_TC = {}
_TC_LOCK = threading.Lock()


def _get_json(url, timeout=12):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def _dof(fecha):
    """Tipo de cambio peso–dólar publicado en el Diario Oficial: el más reciente publicado ANTES de la fecha
    (CFF art. 20: el publicado el día anterior a la operación; en fin de semana, el último publicado)."""
    f = datetime.date.fromisoformat(fecha)
    a, b = f - datetime.timedelta(days=10), f - datetime.timedelta(days=1)
    d = _get_json("https://sidof.segob.gob.mx/dof/sidof/indicadores/158/%s/%s" % (a.strftime("%d-%m-%Y"), b.strftime("%d-%m-%Y")))
    mejor = None
    for x in d.get("ListaIndicadores") or []:
        try:
            dia = datetime.datetime.strptime(x["fecha"], "%d-%m-%Y").date()
            v = float(x["valor"])
        except (KeyError, ValueError, TypeError):
            continue
        if v > 0 and (mejor is None or dia > mejor[0]):
            mejor = (dia, v)
    if not mejor:
        return None
    return {"tc": mejor[1], "fuente": "DOF del %s (Banxico)" % mejor[0].isoformat(), "fecha": mejor[0].isoformat()}


def _yahoo_fx(fecha, de, a):
    f = datetime.date.fromisoformat(fecha)
    p1 = int(datetime.datetime(f.year, f.month, f.day, tzinfo=datetime.timezone.utc).timestamp()) - 8 * 86400
    p2 = p1 + 9 * 86400 + 86399
    par = urllib.parse.quote("%s%s=X" % (de, a))
    d = _get_json("https://query1.finance.yahoo.com/v8/finance/chart/%s?period1=%d&period2=%d&interval=1d" % (par, p1, p2))
    r = ((d.get("chart") or {}).get("result") or [None])[0] or {}
    ts = r.get("timestamp") or []
    cierres = (((r.get("indicators") or {}).get("quote") or [{}])[0]).get("close") or []
    mejor = None
    for t, v in zip(ts, cierres):
        dia = datetime.datetime.fromtimestamp(t, datetime.timezone.utc).date()
        if ok(v) and v > 0 and dia <= f and (mejor is None or dia > mejor[0]):
            mejor = (dia, float(v))
    if not mejor:
        return None
    return {"tc": round(mejor[1], 6), "fuente": "Cierre de mercado del %s (Yahoo)" % mejor[0].isoformat(), "fecha": mejor[0].isoformat()}


def tipo_cambio(fecha, de, a):
    """Unidades de `a` por 1 de `de` para esa fecha. Nunca inventa: si no hay dato, tc = None y lo escribes tú."""
    fecha = _fecha(fecha)
    de, a = _txt(de, 12).upper(), _txt(a, 12).upper()
    if not RE_MONEDA.match(de) or not RE_MONEDA.match(a):
        raise ErrorCartera("Las monedas deben tener 3 letras (USD, MXN, EUR…).")
    if de == a:
        return {"tc": 1.0, "fuente": "misma moneda", "fecha": fecha, "de": de, "a": a}
    if fecha > datetime.date.today().isoformat():
        raise ErrorCartera("Esa fecha todavía no llega.")
    k = (fecha, de, a)
    with _TC_LOCK:
        if k in _TC:
            return dict(_TC[k])
    r, error = None, ""
    for fn in ((lambda: _dof(fecha)) if (de, a) == ("USD", "MXN") else None, lambda: _yahoo_fx(fecha, de, a)):
        if fn is None:
            continue
        try:
            r = fn()
        except Exception as e:  # noqa: BLE001 — sin internet se captura a mano
            error = str(e)
            r = None
        if r:
            break
    if not r:
        return {"tc": None, "fuente": "", "fecha": fecha, "de": de, "a": a,
                "aviso": "No pude bajar el tipo de cambio de ese día%s. Escríbelo tú (el de tu estado de cuenta)." % (" (%s)" % error[:80] if error else "")}
    r.update({"de": de, "a": a})
    with _TC_LOCK:
        _TC[k] = dict(r)
    return r


# ================================================================ versión 2: efectivo, comisiones, cuentas y propuestas
def _cuenta_de(c, clave):
    """La cuenta por id, nombre o abreviatura (sin distinguir mayúsculas)."""
    k = _txt(clave, 80).lower()
    if not k:
        raise ErrorCartera("Falta decir de qué cuenta.")
    for campo in ("id", "nombre", "abrev"):
        m = [q for q in c.get("cuentas") or [] if str(q.get(campo) or "").lower() == k]
        if len(m) == 1:
            return m[0]
    raise ErrorCartera("No encontré la cuenta «%s». Las que hay: %s." % (clave, ", ".join(q["nombre"] for q in c.get("cuentas") or []) or "ninguna"), 404)


def movimiento_efectivo(o, cuenta, local):
    """Cuánto mueve una operación el efectivo de su cuenta, en la moneda de la cuenta (None = no se puede saber)."""
    if o["tipo"] == "compra":
        m = -(o["cantidad"] * o["precio"] + o["comision"])
    elif o["tipo"] == "venta":
        m = o["cantidad"] * o["precio"] - o["comision"]
    elif o["tipo"] == "dividendo":
        m = o["cantidad"] * o["precio"] - o["retencion_ext"] - o["retencion_local"] - o["comision"]
    elif o["tipo"] == "deposito":
        m = o["cantidad"] - o["comision"]
    else:
        m = -(o["cantidad"] + o["comision"])
    if o["moneda"] == cuenta["moneda"]:
        return m
    if cuenta["moneda"] == local and ok(o.get("tc")):
        return m * o["tc"]
    return None


def efectivo(c, hasta=None):
    """Efectivo de cada cuenta: {id: {saldo, moneda, declarado, fecha, movimientos: [{id, fecha, tipo, ticker, monto}], avisos}}.
    Con saldo declarado: ese saldo + los movimientos POSTERIORES a su fecha. Sin saldo declarado: la suma de todos.
    `hasta` (AAAA-MM-DD) da la foto a esa fecha: si es anterior al saldo declarado, se le quitan los movimientos de en medio."""
    local = moneda_local(c)
    out = {}
    for q in c.get("cuentas") or []:
        dec = q.get("efectivo") if isinstance(q.get("efectivo"), dict) else None
        saldo = dec["saldo"] if dec else 0.0
        movs, avisos = [], []
        for o in c.get("operaciones") or []:
            if o["cuenta"] != q["id"]:
                continue
            m = movimiento_efectivo(o, q, local)
            if m is None:
                avisos.append("El movimiento del %s (%s %s) está en %s y la cuenta en %s: no lo sumé al efectivo."
                              % (o["fecha"], o["tipo"], o["ticker"] or "", o["moneda"], q["moneda"]))
                continue
            movs.append({"id": o["id"], "fecha": o["fecha"], "tipo": o["tipo"], "ticker": o["ticker"], "monto": m,
                         "cuenta_en_saldo": bool(dec is None or o["fecha"] > dec["fecha"])})
            if dec:
                if hasta is None or hasta >= dec["fecha"]:
                    if o["fecha"] > dec["fecha"] and (hasta is None or o["fecha"] <= hasta):
                        saldo += m
                elif hasta < o["fecha"] <= dec["fecha"]:
                    saldo -= m          # foto anterior al saldo declarado: se deshace lo que pasó en medio
            elif hasta is None or o["fecha"] <= hasta:
                saldo += m
        if dec is None and saldo < -0.005:
            avisos.append("El efectivo de «%s» sale negativo (%s %s): faltan depósitos o tu saldo real. Actualiza tu saldo."
                          % (q["nombre"], _dinero(saldo), q["moneda"]))
        out[q["id"]] = {"saldo": round(saldo, 6) + 0.0, "moneda": q["moneda"], "declarado": dec["saldo"] if dec else None,
                        "fecha": dec["fecha"] if dec else None, "movimientos": movs[::-1], "avisos": avisos}
    return out


def _dinero(x):
    return "{:,.2f}".format(x)


def comision_sugerida(c, cuenta, tipo, cantidad, precio):
    """La comisión que propone la app para una orden, con la regla de la cuenta:
    max(mínimo, por acción × cantidad + % × monto + fija), con tope de maximo_pct × monto si existe, más IVA.
    {comision, moneda, detalle, …}. Lo que la persona guarde en la operación es lo que manda."""
    q = _cuenta_de(c, cuenta)
    tipo = _txt(tipo, 12).lower() or "compra"
    if tipo not in ("compra", "venta"):
        raise ErrorCartera("La comisión se calcula para una compra o una venta.")
    cant = _num(cantidad, None, 0, "la cantidad")
    p = _num(precio, None, 0, "el precio")
    if not cant or p is None:
        raise ErrorCartera("Para calcular la comisión faltan la cantidad y el precio.")
    r = (q.get("comision_venta") if tipo == "venta" else None) or q.get("comision") or {}
    g = lambda k: r.get(k) or 0.0
    monto = cant * p
    base = g("por_accion") * cant + g("pct") * monto + g("fija")
    com, como = base, "calculada"
    if g("minimo") and base < g("minimo"):
        com, como = g("minimo"), "mínimo"
    if g("maximo_pct") and com > g("maximo_pct") * monto:
        com, como = g("maximo_pct") * monto, "tope de %s %% del monto" % _corto(g("maximo_pct") * 100)
    iva = com * g("iva")
    total = round(com + iva, 2) + 0.0
    if not any(g(k) for k in CAMPOS_COMISION):
        detalle = "sin comisión configurada"
    else:
        detalle = "%s (%s)" % (_dinero(round(com, 2)), como)
        if iva:
            detalle += " + %s de IVA" % _dinero(round(iva, 2))
    return {"comision": total, "moneda": q["moneda"], "detalle": detalle, "sin_iva": round(com, 2) + 0.0, "iva": round(iva, 2) + 0.0,
            "regla": "venta" if tipo == "venta" and q.get("comision_venta") else "compra",
            "cargos_venta": (q.get("cargos_venta") or "") if tipo == "venta" else ""}


def resumen_cuentas(c, precio_de=None, fx=None, res=None):
    """Cada cuenta con lo invertido (a precio de hoy), su efectivo y el total, en tu moneda; y el patrimonio.
    precio_de(ticker, moneda) → {precio, moneda, previo?} o None;  fx(de, a) → unidades de `a` por 1 de `de`, o None.
    Sin precio o sin tipo de cambio NO se inventa: ese importe queda en None y un aviso dice de cuál."""
    local = moneda_local(c)
    res = res or resumen(c)
    cash = efectivo(c)
    precio_de = precio_de or (lambda t, m: None)
    fx = fx or (lambda de, a: 1.0 if de == a else None)
    filas, tot_inv, tot_ef, completo = [], 0.0, 0.0, True
    for q in c.get("cuentas") or []:
        inv, gan, falta, sin_costo, avisos = 0.0, 0.0, [], False, list(cash[q["id"]]["avisos"])
        for p in res["posiciones"]:
            if p["cuenta"] != q["id"]:
                continue
            cot = precio_de(p["ticker"], p["moneda"]) or {}
            t = fx(cot.get("moneda") or p["moneda"], local) if ok(cot.get("precio")) else None
            if not ok(cot.get("precio")) or not ok(t):
                falta.append(p["ticker"])
                continue
            v = p["acciones"] * cot["precio"] * t
            inv += v
            if p["costo_local"] is None:
                sin_costo = True
            else:
                gan += v - p["costo_local"]
        ef = cash[q["id"]]["saldo"]
        t = fx(q["moneda"], local)
        ef_l = ef * t if ok(t) else None
        if ef_l is None and abs(ef) > 0.005:
            avisos.append("No tengo el tipo de cambio %s→%s de hoy: el efectivo de «%s» no entra en el total." % (q["moneda"], local, q["nombre"]))
        if falta:
            avisos.append("Sin precio de hoy de %s: lo invertido en «%s» está incompleto." % (", ".join(sorted(set(falta))), q["nombre"]))
        if sin_costo:
            avisos.append("A alguna compra de «%s» le falta el tipo de cambio: la ganancia está incompleta." % q["nombre"])
        # un efectivo negativo sin saldo declarado es un dato que falta (depósitos), no una deuda: no se resta del total
        cuenta_ef = max(ef_l, 0.0) if (ef_l is not None and cash[q["id"]]["declarado"] is None) else (ef_l or 0.0)
        inv_ok = not falta
        fila = {"id": q["id"], "invertido_local": inv if inv_ok else None, "efectivo": ef, "efectivo_local": ef_l,
                "total_local": (inv + cuenta_ef) if inv_ok and (ef_l is not None or abs(ef) <= 0.005) else None,
                "ganancia_local": gan if inv_ok and not sin_costo else None, "peso": None, "avisos": avisos, "moneda": q["moneda"]}
        completo = completo and fila["total_local"] is not None
        tot_inv += inv
        tot_ef += cuenta_ef
        filas.append(fila)
    total = tot_inv + tot_ef
    for f in filas:
        f["peso"] = (f["total_local"] / total) if completo and total > 0 and f["total_local"] is not None else None
    return {"cuentas": filas, "efectivo": cash,
            "patrimonio": {"invertido_local": tot_inv if completo else None, "efectivo_local": tot_ef if completo else None,
                           "total_local": total if completo else None, "completo": completo, "moneda": local}}


# ---------------------------------------------------------------- propuestas de configuración (las deja tu IA; tú aceptas)
CAMPOS_PROPUESTA = ("nombre", "abrev", "color", "pais", "tipo", "moneda", "plan", "cargos_venta", "tc", "ret_dividendos", "constancia") \
    + tuple("comision." + k for k in CAMPOS_COMISION) + tuple("comision_venta." + k for k in CAMPOS_COMISION)
DOMINIOS_NO_OFICIALES = ("reddit.", "facebook.", "twitter.", "//x.com", "youtube.", "tiktok.", "wikipedia.", "quora.", "medium.com", "investopedia.",
                         "forbes.", "nerdwallet.", "bankrate.", "stockbrokers.com", "brokerchooser.")


class Propuestas:
    """Lo que tu IA propone para configurar una cuenta. Vive en un archivo aparte, junto a la cartera, y NUNCA se aplica
    solo: la app lo muestra y tú aceptas (todo o campo por campo) o lo rechazas."""

    def __init__(self, raiz):
        self.raiz = os.path.abspath(raiz)
        self.ruta = os.path.join(self.raiz, ARCHIVO_PROPUESTAS)
        self._lock = threading.RLock()

    def leer(self):
        try:
            with open(self.ruta, encoding="utf-8-sig") as f:
                d = json.load(f)
            return [p for p in d.get("propuestas") or [] if isinstance(p, dict) and p.get("id")]
        except (OSError, ValueError, AttributeError):
            return []

    def _escribir(self, lista):
        os.makedirs(self.raiz, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".mw-", suffix=".tmp", dir=self.raiz)
        with os.fdopen(fd, "wb") as f:
            f.write(json.dumps({"propuestas": lista[-40:]}, ensure_ascii=False, indent=1).encode("utf-8"))
        for i in range(20):
            try:
                os.replace(tmp, self.ruta)
                return
            except PermissionError:
                if i == 19:
                    raise
                time.sleep(0.05)

    def pendientes(self):
        return [p for p in self.leer() if p.get("estado") == "pendiente"]

    def proponer(self, c, cuenta, campos, fuentes, por="IA", nota=""):
        """Guarda una propuesta PENDIENTE. Cada campo necesita su fuente (la página oficial donde lo dice)."""
        q = _cuenta_de(c, cuenta)
        if not isinstance(campos, dict) or not campos:
            raise ErrorCartera("Faltan los campos que propones (por ejemplo {\"comision.por_accion\": 0.005}).")
        plano = {}
        for k, v in campos.items():
            if isinstance(v, dict) and k in ("comision", "comision_venta"):
                for kk, vv in v.items():
                    plano["%s.%s" % (k, kk)] = vv
            else:
                plano[str(k)] = v
        malos = [k for k in plano if k not in CAMPOS_PROPUESTA]
        if malos:
            raise ErrorCartera("No conozco estos campos: %s. Los que se pueden proponer: %s." % (", ".join(malos), ", ".join(CAMPOS_PROPUESTA)))
        fu = {}
        for f in fuentes if isinstance(fuentes, list) else []:
            if isinstance(f, dict) and _txt(f.get("campo"), 60):
                url = _txt(f.get("url"), 400)
                if not RE_URL.match(url):
                    raise ErrorCartera("La fuente de «%s» debe ser una dirección web completa (https://…)." % f.get("campo"))
                if any(d in url.lower() for d in DOMINIOS_NO_OFICIALES):
                    raise ErrorCartera("La fuente de «%s» no es una página oficial (%s). Usa la página del propio broker o del regulador." % (f.get("campo"), url))
                fu[_txt(f.get("campo"), 60)] = url
        sin = [k for k in plano if k not in fu and k.split(".")[0] not in fu]
        if sin:
            raise ErrorCartera("Cada campo necesita su fuente oficial. Faltan las de: %s. Si no encontraste un dato, no lo propongas: dilo en `nota`." % ", ".join(sin))
        # se prueba que la cuenta siga siendo válida con esos valores (sin guardar nada)
        aplicar_campos(json.loads(json.dumps(c)), q["id"], plano, fu, por)
        hoy = datetime.date.today().isoformat()
        p = {"id": _id("pr"), "cuenta": q["id"], "cuenta_nombre": q["nombre"], "estado": "pendiente", "fecha": hoy, "por": _txt(por, 40) or "IA",
             "nota": _txt(nota, 400),
             "campos": [{"campo": k, "valor": plano[k], "actual": _valor_campo(q, k), "url": fu.get(k) or fu.get(k.split(".")[0]) or ""} for k in plano]}
        with self._lock:
            lista = [x for x in self.leer() if not (x.get("estado") == "pendiente" and x.get("cuenta") == q["id"])]  # la nueva reemplaza a la pendiente anterior
            lista.append(p)
            self._escribir(lista)
        return p

    def resolver(self, cart, ident, accion, campos=None, sello=None):
        """Aceptar (todo o solo `campos`) o rechazar. Al aceptar, la cartera se guarda con sus fuentes; devuelve la cartera."""
        if accion not in ("aceptar", "rechazar"):
            raise ErrorCartera("La acción debe ser «aceptar» o «rechazar».")
        with self._lock:
            lista = self.leer()
            p = next((x for x in lista if x.get("id") == ident and x.get("estado") == "pendiente"), None)
            if p is None:
                raise ErrorCartera("Esa propuesta ya no está pendiente.", 404)
            c = cart.leer()
            if accion == "aceptar":
                elegidos = [x for x in p["campos"] if not campos or x["campo"] in campos]
                if not elegidos:
                    raise ErrorCartera("Ninguno de esos campos está en la propuesta.")
                aplicar_campos(c, p["cuenta"], {x["campo"]: x["valor"] for x in elegidos}, {x["campo"]: x["url"] for x in elegidos}, p.get("por") or "IA")
                c = cart.guardar(c, sello=sello)
                resto = [x for x in p["campos"] if x not in elegidos]
                if resto:
                    p["campos"] = resto        # «uno por uno»: lo que falta sigue pendiente
                else:
                    p["estado"] = "aceptada"
            else:
                p["estado"] = "rechazada"
            p["resuelta"] = datetime.date.today().isoformat()
            self._escribir(lista)
            return c


def _valor_campo(q, campo):
    a, _, b = campo.partition(".")
    if b:
        return (q.get(a) or {}).get(b) if isinstance(q.get(a), dict) else None
    return q.get(a)


def aplicar_campos(c, cuenta_id, campos, fuentes, por="IA"):
    """Pone en la cuenta los campos propuestos y anota la fuente de cada uno. Valida con las reglas de siempre.
    Cambia `c` en su sitio y devuelve la cartera ya revisada."""
    q = next((x for x in c.get("cuentas") or [] if x.get("id") == cuenta_id), None)
    if q is None:
        raise ErrorCartera("La cuenta de la propuesta ya no existe.", 404)
    hoy = datetime.date.today().isoformat()
    for k, v in campos.items():
        a, _, b = k.partition(".")
        if b:
            if not isinstance(q.get(a), dict):
                q[a] = dict(q.get("comision") or {}) if a == "comision_venta" else {}
            q[a][b] = v
        else:
            q[a] = v
        q["fuentes"] = [f for f in q.get("fuentes") or [] if f.get("campo") != k] + [{"campo": k, "url": fuentes.get(k) or "", "fecha": hoy, "por": por}]
    return normalizar(c)
