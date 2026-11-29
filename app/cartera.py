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
                "broker_es": "Broker de España", "ira_us": "IRA (EE. UU.)"}
TIPOS_OP = ("compra", "venta", "dividendo")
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
    return {"schema": 1, "perfil": {"residencia": "MX", "us_estado_civil": "soltero", "us_ingreso_gravable": None, "us_tasa_ordinaria": None,
                                   "mx_otros_ingresos": None, "w8ben_firma": None},
            "ajustes": {"margen_venta": 0.15}, "cuentas": [], "operaciones": [], "valores": {}, "objetivos": {}}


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
        cuentas.append({"id": i, "nombre": nombre, "pais": _txt(q.get("pais"), 2).upper() or "MX", "tipo": tipo, "moneda": mon})

    ops, vistos_op = [], set()
    for o in c.get("operaciones") or []:
        if not isinstance(o, dict):
            continue
        tipo = o.get("tipo")
        if tipo not in TIPOS_OP:
            raise ErrorCartera("El tipo de operación debe ser compra, venta o dividendo.")
        tk = _txt(o.get("ticker"), 20).upper()
        if not tk:
            raise ErrorCartera("Falta el ticker de una operación.")
        if o.get("cuenta") not in vistos:
            raise ErrorCartera("La operación de %s apunta a una cuenta que no existe." % tk)
        cant = _num(o.get("cantidad"), None, 0, "la cantidad")
        precio = _num(o.get("precio"), None, 0, "el precio")
        if not cant:
            raise ErrorCartera("La cantidad de %s debe ser mayor que cero." % tk)
        if precio is None:
            raise ErrorCartera("Falta el precio de %s." % tk)
        mon = _txt(o.get("moneda"), 12).upper()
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
    ops.sort(key=lambda o: (o["fecha"], {"compra": 0, "dividendo": 1, "venta": 2}[o["tipo"]], o["id"]))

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
    return {"schema": 1, "perfil": perfil, "ajustes": ajustes, "cuentas": cuentas, "operaciones": ops, "valores": valores, "objetivos": objetivos}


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
