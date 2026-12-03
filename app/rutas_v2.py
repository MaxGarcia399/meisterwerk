# -*- coding: utf-8 -*-
"""Meisterwerk · rutas del Inicio v2 y herramientas nuevas para tu IA.

mw.py solo reparte: si la ruta es de las de aquí, llama a `rutear`. Toda la lógica vive en los módulos:
cartera.py (archivo, efectivo, comisiones, propuestas), mapa.py (precios en memoria, mapa, perfiles),
patrimonio.py (patrimonio, rendimiento, plan de ventas), impuestos.py y documentos.py.

Ninguna ruta espera a internet: contestan con lo último que se sabe y traen `siguiente` (segundos para volver a
preguntar) y `pendientes` (datos que siguen llegando). `?espera=<segundos>` (máx. 20) espera a propósito.

GET /api/mapa/precios?desde=<epoch ms> es la ruta ligera del mapa (cada `siguiente` s, 5 con la bolsa abierta): solo
precio, perf1D, hora y retraso de lo que cambió; el mapa completo (/api/mapa) se pide cada minuto.
"""
import datetime
import json
import os
import time
import urllib.parse

import cartera as CAR
import documentos as DOC
import mapa as MAPA
import patrimonio as PAT

PRIMEROS = ("mapa", "patrimonio", "rendimiento", "plan", "documentos")
YAHOO_DIA = "https://query1.finance.yahoo.com/v8/finance/chart/%s?period1=%d&period2=%d&interval=1d"


def atiende(r):
    """¿Esta ruta (lista de segmentos después de /api) es del Inicio v2?"""
    if not r:
        return False
    return (r[0] in PRIMEROS or r in (["cartera"], ["impuestos"], ["precio", "dia"], ["cartera", "comision"], ["impuestos", "simular"])
            or (len(r) == 3 and r[:2] == ["cartera", "propuestas"]))


def _estado(h):
    """La cartera, la memoria de precios, el mapa y las propuestas de ESTE servidor (se crean una vez)."""
    srv = h.server
    bib = srv.biblioteca
    raiz = os.path.abspath(bib.raiz)
    with srv.cartera_lock:
        if getattr(srv, "cartera", None) is None or srv.cartera.raiz != raiz:
            srv.cartera = CAR.Cartera(bib.raiz)
        v2 = getattr(srv, "v2", None)
        if v2 is None or v2["raiz"] != raiz or v2["precios"] is not srv.precios or v2["bib"] is not bib or v2["cart"] is not srv.cartera:
            vivo = MAPA.Vivo(srv.precios)
            v2 = {"raiz": raiz, "precios": srv.precios, "bib": bib, "cart": srv.cartera, "vivo": vivo,
                  "mapa": MAPA.Mapa(bib, srv.cartera, vivo), "prop": CAR.Propuestas(bib.raiz)}
            srv.v2 = v2
    return srv.cartera, v2


def _impuestos(mw):
    IMP = mw._modulo("impuestos")
    if IMP is None:
        raise mw.MWError("Falta impuestos.py junto a mw.py.", 501)
    return IMP


def precio_dia(precios, mw, ticker, fecha, moneda=None, nombre=None):
    """Cierre, mínimo y máximo de un día pasado (o del día hábil anterior más cercano):
    {ticker, fecha, fecha_usada, cierre, minimo, maximo, moneda, fuente}. Para elegir el día de una compra en la gráfica."""
    t = mw.normalizar_ticker(ticker)
    try:
        dia = datetime.date.fromisoformat(str(fecha or "")[:10])
    except ValueError:
        raise mw.MWError("Escribe la fecha como AAAA-MM-DD.")
    if dia > datetime.date.today():
        raise mw.MWError("Esa fecha todavía no llega.")
    if not hasattr(precios, "_get"):
        raise mw.MWError("Esta fuente de precios no da el precio de un día pasado.", 501)
    c = precios._cacheado(("pd", t, dia.isoformat()), 24 * 3600) if hasattr(precios, "_cacheado") else None
    if c is not None:
        return c

    def bajar(sim):
        p2 = int(datetime.datetime(dia.year, dia.month, dia.day, tzinfo=datetime.timezone.utc).timestamp()) + 2 * 86400
        return precios._get_hist(YAHOO_DIA % (urllib.parse.quote(sim, safe=""), p2 - 14 * 86400, p2), sim)

    sim = t
    try:
        res = bajar(sim)
    except mw.NoEncontrado:
        if not (moneda or nombre):
            raise
        sim = precios.resolver(t, nombre=nombre, moneda=moneda)["ticker"]     # KOFUBL → KOFUBL.MX
        res = bajar(sim)
    meta = res.get("meta") or {}
    mon, div = mw.MONEDA_MENOR.get(meta.get("currency"), (meta.get("currency"), 1))
    off = meta.get("gmtoffset") if mw.es_num(meta.get("gmtoffset")) else 0
    q = (((res.get("indicators") or {}).get("quote")) or [{}])[0] or {}
    mejor = None
    for i, s in enumerate(res.get("timestamp") or []):
        cv = (q.get("close") or [None] * (i + 1))[i] if i < len(q.get("close") or []) else None
        if not mw.es_num(s) or not mw.es_num(cv):
            continue
        f = (datetime.datetime(1970, 1, 1) + datetime.timedelta(seconds=s + off)).date()
        if f <= dia and (mejor is None or f > mejor[0]):
            lo = (q.get("low") or [])[i] if i < len(q.get("low") or []) else None
            hi = (q.get("high") or [])[i] if i < len(q.get("high") or []) else None
            mejor = (f, cv, lo, hi)
    if mejor is None:
        raise mw.NoEncontrado("No hay precio de %s para el %s ni para los días anteriores (¿ya cotizaba?)." % (sim, dia.isoformat()))
    r4 = lambda x: round(x / div, 4) if mw.es_num(x) else None
    out = {"ticker": sim, "pedido": t, "fecha": dia.isoformat(), "fecha_usada": mejor[0].isoformat(), "cierre": r4(mejor[1]),
           "minimo": r4(mejor[2]), "maximo": r4(mejor[3]), "moneda": mon, "fuente": "yahoo",
           "nota": "" if mejor[0] == dia else "Ese día no hubo operaciones: te doy el día hábil anterior."}
    if hasattr(precios, "_guardar"):
        precios._guardar(("pd", t, dia.isoformat()), out)
    return out


def rutear(h, metodo, r, qv, solo, mw):
    """Atiende una ruta del Inicio v2. `h` = el manejador HTTP de mw.py; `mw` = el propio módulo mw."""
    cart, v2 = _estado(h)
    vivo, mapa, prop, bib = v2["vivo"], v2["mapa"], v2["prop"], h.server.biblioteca
    practica = (getattr(h, "mw_perfil", None) or {}).get("tipo") == "practica"  # --- perfiles v1: dinero de juguete, no genera impuestos
    fiscal = lambda c: dict(c, operaciones=[], planes=[]) if practica else c
    try:
        espera = max(0.0, min(20.0, float(qv("espera") or 0)))
    except ValueError:
        espera = 0.0

    def anio(defecto=True):
        if not qv("anio") and not defecto:
            return None
        try:
            a = int(qv("anio") or time.localtime().tm_year)
        except ValueError:
            raise mw.MWError("El año no es válido.")
        if not 1990 <= a <= 2100:
            raise mw.MWError("El año no es válido.")
        return a

    def al_dia(c, historia=False, referencia=False):
        """Encarga lo que falte para valuar la cartera; con `espera`, aguarda a que llegue."""
        if qv("precios", "1") == "0":
            return
        PAT.preparar(c, vivo, historia, referencia)
        if espera:
            vivo.esperar(espera)
            PAT.preparar(c, vivo, historia, referencia)     # segunda vuelta: símbolos y monedas que se acaban de conocer
            vivo.esperar(espera)

    def respuesta_cartera(c):
        al_dia(c)
        res = CAR.resumen(c)
        rc = PAT.cuentas(c, vivo, res)
        return {"ok": True, "cartera": c, "sello": cart.sello(), "tipos_cuenta": CAR.TIPOS_CUENTA, "moneda_local": CAR.moneda_local(c),
                "practica": practica,
                "resumen": dict(res, cuentas=rc["cuentas"], patrimonio=rc["patrimonio"], efectivo=rc["efectivo"]),
                "propuestas": prop.pendientes(), "siguiente": vivo.siguiente(), "pendientes": vivo.pendientes()}

    def con_ritmo(d):
        d.update({"siguiente": vivo.siguiente(), "pendientes": vivo.pendientes(), "practica": practica})
        return d

    try:
        if r == ["cartera"]:
            if metodo == "GET":
                return h._json(200, respuesta_cartera(cart.leer()))
            solo("GET", "PUT")
            cuerpo = h._cuerpo()
            if not isinstance(cuerpo, dict):
                raise mw.MWError("Falta la cartera en el cuerpo (JSON).")
            return h._json(200, respuesta_cartera(cart.guardar(cuerpo.get("cartera", cuerpo), sello=qv("sello"))))
        if r == ["cartera", "comision"]:
            solo("GET")
            return h._json(200, CAR.comision_sugerida(cart.leer(), qv("cuenta"), qv("tipo") or "compra", qv("cantidad"), qv("precio")))
        if len(r) == 3 and r[:2] == ["cartera", "propuestas"]:
            solo("POST")
            cuerpo = h._cuerpo() or {}
            if not isinstance(cuerpo, dict):
                raise mw.MWError("Falta {accion: \"aceptar\" o \"rechazar\"}.")
            campos = cuerpo.get("campos") if isinstance(cuerpo.get("campos"), list) else None
            return h._json(200, respuesta_cartera(prop.resolver(cart, r[2], cuerpo.get("accion"), campos, sello=qv("sello"))))
        if r == ["mapa"]:
            solo("GET")
            per = [p.strip().upper() for p in (qv("periodos") or "").split(",") if p.strip()] or None
            d = mapa.filas(per)
            fin = time.time() + espera
            while espera and d["pendientes"] and time.time() < fin:      # con ?espera: aguarda a que llegue lo encargado
                vivo.esperar(fin - time.time())
                d = mapa.filas(per)
            return h._json(200, d)
        if r == ["mapa", "precios"]:      # --- vivo v1: lo ligero, cada pocos segundos (solo lo que cambió desde `desde`)
            solo("GET")
            desde = qv("desde")
            try:
                desde = int(float(desde)) if desde not in (None, "") else None
            except (ValueError, OverflowError):
                raise mw.MWError("`desde` es la `hora` de la respuesta anterior (milisegundos).")
            return h._json(200, mapa.precios_vivos(desde))
        if len(r) == 3 and r[:2] == ["mapa", "perfil"]:
            solo("PUT", "PATCH")
            return h._json(200, {"ok": True, "perfilEmpresa": MAPA.corregir_perfil(bib, r[2], h._cuerpo() or {})})
        if r == ["patrimonio"]:
            solo("GET")
            c = cart.leer()
            al_dia(c, historia=True)
            return h._json(200, con_ritmo(PAT.patrimonio(c, vivo, qv("rango") or "1A", mapa.sectores())))
        if r == ["rendimiento"]:
            solo("GET")
            c = cart.leer()
            al_dia(c, historia=True, referencia=True)
            return h._json(200, con_ritmo(PAT.rendimiento(c, vivo, anio(False), None if practica else mw._modulo("impuestos"))))
        if r == ["plan", "vender-hoy"]:
            solo("GET")
            c = cart.leer()
            al_dia(c)
            est = {}
            for f in mapa.filas(["1D"], perfiles=False)["filas"]:
                est.setdefault(f["cotiza"], f)
                est.setdefault(f["ticker"], f)
            return h._json(200, con_ritmo(PAT.vender_hoy(c, vivo, None if practica else _impuestos(mw), est)))
        if r == ["impuestos"]:
            solo("GET")
            IMP, c, a = _impuestos(mw), fiscal(cart.leer()), anio()
            res = IMP.calcular(c, a)
            if hasattr(IMP, "detalle_cuentas"):
                res.update(IMP.detalle_cuentas(c, a, res))
            if practica:
                res["practica"] = True
                res["avisos"] = ["Este perfil es de práctica (dinero de juguete): sus operaciones no generan impuestos."] + list(res.get("avisos") or [])
            return h._json(200, res)
        if r == ["impuestos", "simular"]:
            solo("POST")
            IMP, c = _impuestos(mw), cart.leer()
            if practica:
                raise mw.MWError("Este perfil es de práctica: sus operaciones no generan impuestos, así que no hay nada que simular.")
            cuerpo = h._cuerpo() or {}
            if not isinstance(cuerpo, dict) or not isinstance(cuerpo.get("ventas"), list):
                raise mw.MWError("Falta `ventas`: [{ticker, cuenta, cantidad, precio, fecha}].")
            local = CAR.moneda_local(c)
            todas = [v for v in cuerpo["ventas"] + list(cuerpo.get("perdidas") or []) if isinstance(v, dict)]
            tks = sorted({str(v.get("ticker") or "").upper() for v in todas if v.get("ticker")})
            vivo.pedir(tks)
            vivo.esperar(max(espera, 8.0))
            vivo.pedir_fx([((vivo.cot(t) or {}).get("moneda"), local) for t in tks])
            vivo.esperar(max(espera, 8.0))
            estimado = []

            def llena(v):
                v = dict(v)
                q = vivo.cot(v.get("ticker")) or {}
                if v.get("precio") in (None, ""):
                    if not q.get("precio"):
                        raise mw.MWError("No tengo el precio de hoy de %s: escribe el precio de venta." % v.get("ticker"))
                    v["precio"] = q["precio"]
                    estimado.append("precio de hoy de %s (%s)" % (v.get("ticker"), q["precio"]))
                v.setdefault("moneda", q.get("moneda") or None)
                if v.get("tc") in (None, "") and v.get("moneda") and v["moneda"] != local:
                    t = vivo.fx(v["moneda"], local)
                    if t:
                        v["tc"] = round(t, 6)
                        estimado.append("tipo de cambio de mercado de hoy %s→%s (%s)" % (v["moneda"], local, v["tc"]))
                return v

            try:
                out = IMP.simular(c, [llena(v) for v in cuerpo["ventas"] if isinstance(v, dict)],
                                  [llena(v) for v in (cuerpo.get("perdidas") or []) if isinstance(v, dict)], hoy=cuerpo.get("hoy"))
            except ValueError as e:
                raise mw.MWError(str(e))
            out["supuestos"] = sorted(set(estimado))
            out["guardado"] = False
            return h._json(200, out)
        if r == ["documentos"]:
            solo("GET")
            c = cart.leer()
            pagos, fa = {}, None
            IMP = None if practica else mw._modulo("impuestos")
            if IMP is not None and hasattr(IMP, "detalle_cuentas"):
                hoy = datetime.date.today()
                res = (c.get("perfil") or {}).get("residencia")
                fa = lambda a: IMP.fecha_anual(res, a)
                for a in (hoy.year - 1, hoy.year):
                    try:
                        for t in IMP.detalle_cuentas(c, a)["te_toca"]:
                            if t["tipo"] == "pago" and t.get("fecha"):
                                k = (t["cuenta"], t["fecha"])
                                if k in pagos:      # varios dividendos con la misma fecha límite: un solo pago
                                    pagos[k]["monto"] = round(pagos[k]["monto"] + (t["monto"] or 0.0), 2)
                                    pagos[k]["texto"] = "Pagar %s %s a más tardar el %s (10 %% de tus dividendos extranjeros del mes)" % (
                                        CAR._dinero(pagos[k]["monto"]), CAR.moneda_local(c), t["fecha"])
                                else:
                                    pagos[k] = dict(t)
                    except Exception:  # noqa: BLE001 — sin impuestos, los documentos salen igual
                        pass
            return h._json(200, dict(DOC.listar(c, pagos=list(pagos.values()), fecha_anual=fa), practica=practica))
        if len(r) == 3 and r[:2] == ["documentos", "guia"]:
            solo("GET")
            return h._json(200, DOC.guia(r[2]))
        if r == ["precio", "dia"]:
            solo("GET")
            return h._json(200, precio_dia(h.server.precios, mw, qv("ticker"), qv("fecha"), moneda=qv("moneda"), nombre=qv("nombre")))
    except CAR.ErrorCartera as e:
        raise mw.MWError(e.mensaje, e.status)
    raise mw.NoEncontrado("No existe /api/%s." % "/".join(r))


# ====================================================================== herramientas para tu IA (MCP)
REGLAS_IA = ("Reglas: usa SOLO la página oficial del broker (o de su regulador) y da la dirección exacta de donde sale cada campo; "
             "nunca inventes una tarifa: si no la encuentras, no propongas ese campo y dilo en `nota`. Los porcentajes van como fracción "
             "(0.0025 = 0.25 %, 0.16 = 16 %). La propuesta queda PENDIENTE: la persona la revisa y la acepta en la app; tú no la aplicas.")


def herramientas():
    return [
        {"name": "cuentas_listar",
         "description": "Lista las cuentas de inversión de la cartera (id, nombre, tipo, moneda y su configuración de comisiones), "
                        "los campos que se pueden proponer y las propuestas pendientes. No muestra saldos ni posiciones. Úsala antes de "
                        "cuenta_proponer_config para saber el nombre exacto de la cuenta.",
         "inputSchema": {"type": "object", "properties": {}}, "annotations": {"readOnlyHint": True}},
        {"name": "cuenta_proponer_config",
         "description": "Propone la configuración de un broker (comisiones, plan, retención de dividendos, si da constancia…) para que la "
                        "persona la acepte en la app. " + REGLAS_IA + " Ejemplo: {\"cuenta\": \"Interactive Brokers\", \"campos\": "
                        "{\"plan\": \"Fijo\", \"comision.por_accion\": 0.005, \"comision.minimo\": 1.0, \"comision.maximo_pct\": 0.01}, \"fuentes\": "
                        "[{\"campo\": \"comision\", \"url\": \"https://www.interactivebrokers.com/…\"}, {\"campo\": \"plan\", \"url\": \"https://…\"}]}. "
                        "Una fuente con campo «comision» sirve para todos los «comision.*».",
         "inputSchema": {"type": "object", "properties": {
             "cuenta": {"type": "string", "description": "Nombre, abreviatura o id de la cuenta (ver cuentas_listar)."},
             "campos": {"type": "object", "description": "{campo: valor}. Campos válidos: " + ", ".join(CAR.CAMPOS_PROPUESTA) + "."},
             "fuentes": {"type": "array", "description": "De dónde sale cada campo: [{campo, url}] con la página OFICIAL.",
                         "items": {"type": "object", "properties": {"campo": {"type": "string"}, "url": {"type": "string"}}, "required": ["campo", "url"]}},
             "nota": {"type": "string", "description": "Lo que no encontraste o que la persona debe revisar (opcional)."}},
             "required": ["cuenta", "campos", "fuentes"]}},
        {"name": "documento_guia",
         "description": "Guía oficial para ayudar con un formato o trámite de inversión: W-8BEN (casilla por casilla, con la sección de las "
                        "instrucciones del IRS de donde sale), constancia fiscal de la casa de bolsa, 1042-S, pago del día 17 y declaración "
                        "anual. Sin `tipo` lista las que hay. Reglas: contesta con la fuente oficial que trae la guía; nunca firmes ni envíes "
                        "nada por la persona; no guardes números de identificación (RFC, SSN, ITIN, pasaporte) en Meisterwerk; lo marcado "
                        "sin_verificar dilo como no confirmado.",
         "inputSchema": {"type": "object", "properties": {
             "tipo": {"type": "string", "description": "w8ben, constancia_mx, 1042s, pago_dia_17 o declaracion_anual (opcional)."}}},
         "annotations": {"readOnlyHint": True}},
    ]


NOMBRES_MCP = tuple(t["name"] for t in herramientas())


def ejecutar_mcp(nombre, a, bib, mw):
    """Corre una herramienta de las de arriba. Devuelve el resultado (dict)."""
    cart, prop = CAR.Cartera(bib.raiz), CAR.Propuestas(bib.raiz)
    try:
        if nombre == "cuentas_listar":
            c = cart.leer()
            campos = ("id", "nombre", "abrev", "pais", "tipo", "moneda", "plan", "comision", "comision_venta", "cargos_venta", "tc",
                      "ret_dividendos", "constancia", "fuentes")
            return {"cuentas": [{k: q.get(k) for k in campos} for q in c["cuentas"]], "campos_que_se_pueden_proponer": list(CAR.CAMPOS_PROPUESTA),
                    "reglas": REGLAS_IA, "propuestas_pendientes": prop.pendientes(),
                    "nota": "Si la cuenta no existe todavía, pídele a la persona que la agregue en la app (Cartera › Agregar cuenta)."}
        if nombre == "cuenta_proponer_config":
            p = prop.proponer(cart.leer(), a["cuenta"], a["campos"], a["fuentes"], por="IA", nota=a.get("nota") or "")
            return {"ok": True, "propuesta": p, "estado": "pendiente",
                    "mensaje": "Quedó como propuesta PENDIENTE. Dile a la persona que la revise y la acepte en la app: Cartera › la cuenta › Configurar. No se aplicó nada todavía."}
        if nombre == "documento_guia":
            if not a.get("tipo"):
                g = DOC.guias()
                return {"guias": [{"tipo": k, "titulo": v.get("titulo"), "que_es": v.get("que_es"), "sin_verificar": bool(v.get("sin_verificar"))}
                                  for k, v in g["guias"].items()], "nota": g.get("_nota"), "verificado": g.get("verificado")}
            return DOC.guia(a["tipo"])
    except CAR.ErrorCartera as e:
        raise mw.MWError(e.mensaje, e.status)
    raise mw.MWError("Herramienta desconocida: %s" % nombre)
