# -*- coding: utf-8 -*-
"""Meisterwerk · documentos (Inicio v2): los papeles de tus cuentas, cuándo vencen y cómo se hacen.

Los documentos viven en tu cartera (`cartera.mwc.json` › `documentos`). Aquí se les calcula cuántos días faltan
para que venzan, en qué columna del tablero van y se proponen los que te faltan (`sugerido: true`: no se guardan
hasta que tú los aceptas). Las guías (qué es, cuándo, dónde, casilla por casilla y su fuente oficial) están en
`guias_documentos.json`. Meisterwerk no firma ni envía nada, y no guarda números de identificación.
"""
import datetime
import json
import os

import cartera as CAR

_AQUI = os.path.dirname(os.path.abspath(__file__))
RUTA_GUIAS = os.path.join(_AQUI, "guias_documentos.json")
AVISO_DIAS = 60            # se avisa 60 días antes de que venza
EXTRANJEROS = ("broker_extranjero", "broker_us", "ira_us")
_cache = None


def guias():
    """Todas las guías: {_nota, verificado, guias: {tipo: {...}}}."""
    global _cache
    if _cache is None:
        with open(RUTA_GUIAS, encoding="utf-8") as f:
            _cache = json.load(f)
    return _cache


def guia(tipo):
    """La guía de un formato. Acepta el tipo (w8ben) o su nombre («W-8BEN», «1042-S»)."""
    k = str(tipo or "").strip().lower()
    g = guias()["guias"]
    alias = {"w-8ben": "w8ben", "w8-ben": "w8ben", "w-8 ben": "w8ben", "1042-s": "1042s", "constancia": "constancia_mx",
             "constancia fiscal": "constancia_mx", "dia 17": "pago_dia_17", "día 17": "pago_dia_17", "pago del dia 17": "pago_dia_17",
             "pago del día 17": "pago_dia_17", "anual": "declaracion_anual", "declaración anual": "declaracion_anual", "declaracion anual": "declaracion_anual"}
    k = alias.get(k, k)
    if k not in g:
        raise CAR.ErrorCartera("No tengo guía de «%s». Las que hay: %s." % (tipo, ", ".join(sorted(g))), 404)
    return dict(g[k], tipo=k, verificado=guias().get("verificado"), nota=guias().get("_nota"))


def _dias(fecha, hoy):
    try:
        return (datetime.date.fromisoformat(str(fecha)[:10]) - hoy).days
    except (TypeError, ValueError):
        return None


def columna(d, hoy):
    """En qué columna del tablero va: te_toca · vigentes · por_llegar · guardados."""
    dias = _dias(d.get("vence"), hoy)
    if d.get("estado") == "guardado":
        return "guardados"
    if d.get("estado") == "por_hacer" or (dias is not None and dias <= AVISO_DIAS and d.get("estado") == "vigente"):
        return "te_toca"
    if d.get("estado") == "por_llegar":
        return "por_llegar"
    return "vigentes"


def _titulo(d, cuentas):
    g = guias()["guias"].get(d.get("tipo")) or {}
    t = d.get("titulo") or g.get("titulo") or "Documento"
    if d.get("anio") and str(d["anio"]) not in t:
        t += " %s" % d["anio"]
    return t


def sugeridos(c, hoy=None, pagos=None, fecha_anual=None):
    """Documentos que te faltan según tus cuentas. Son propuestas (`sugerido: true`): no están guardadas.
    pagos = pagos pendientes del día 17 [{fecha, monto, cuenta, texto}] (de impuestos.detalle_cuentas);
    fecha_anual = función(año) → fecha límite de la declaración de ese año."""
    hoy = hoy or datetime.date.today()
    docs = c.get("documentos") or []
    tiene = {(d["tipo"], d.get("cuenta"), d.get("anio")) for d in docs}
    res = (c.get("perfil") or {}).get("residencia")
    firma = (c.get("perfil") or {}).get("w8ben_firma")
    out = []

    def agrega(tipo, cuenta, anio, estado, motivo, **mas):
        if (tipo, cuenta, anio) in tiene:
            return
        tiene.add((tipo, cuenta, anio))
        out.append(dict({"id": "sug-%s-%s-%s" % (tipo, cuenta or "x", anio or "x"), "tipo": tipo, "cuenta": cuenta, "anio": anio, "firmado": None,
                         "subido": None, "vence": None, "estado": estado, "nota": "", "archivo": None, "titulo": "", "sugerido": True, "motivo": motivo}, **mas))

    con_div = {(o["cuenta"], o["fecha"][:4]) for o in c.get("operaciones") or [] if o["tipo"] == "dividendo"}
    con_ops = {(o["cuenta"], o["fecha"][:4]) for o in c.get("operaciones") or [] if o["tipo"] in ("venta", "dividendo")}
    for q in c.get("cuentas") or []:
        if q["tipo"] in EXTRANJEROS and res != "US":
            if not any(d["tipo"] == "w8ben" and d.get("cuenta") == q["id"] for d in docs):
                if firma:
                    agrega("w8ben", q["id"], None, "vigente", "Tomé la fecha de firma de tu perfil fiscal: confirma que es el W-8BEN de %s." % q["nombre"],
                           firmado=firma, vence=CAR.vencimiento_w8ben(firma))
                else:
                    agrega("w8ben", q["id"], None, "por_hacer", "%s es un broker extranjero y no tengo registrado tu W-8BEN: sin él EE. UU. retiene 30 %% de tus dividendos." % q["nombre"])
            for a in (hoy.year - 1, hoy.year):
                if (q["id"], str(a)) in con_div:
                    llega = datetime.date(a + 1, 3, 15)
                    if hoy <= llega + datetime.timedelta(days=120):
                        agrega("1042s", q["id"], a, "por_llegar" if hoy < llega else "por_hacer",
                               "Cobraste dividendos en %s durante %d: tu broker te da el 1042-S a más tardar el 15 de marzo de %d." % (q["nombre"], a, a + 1),
                               esperado=llega.isoformat())
        if q["tipo"] == "casa_bolsa_mx" and q.get("constancia", True) and res == "MX":
            for a in (hoy.year - 1, hoy.year):
                if (q["id"], str(a)) in con_ops:
                    llega = datetime.date(a + 1, 2, 15)
                    if hoy <= llega + datetime.timedelta(days=120):
                        agrega("constancia_mx", q["id"], a, "por_llegar" if hoy < llega else "por_hacer",
                               "Tuviste ventas o dividendos en %s durante %d: su constancia fiscal normalmente sale en febrero de %d." % (q["nombre"], a, a + 1),
                               esperado=llega.isoformat(), fecha_aproximada=True)
    pagados = {(d.get("cuenta"), d.get("vence")) for d in docs if d["tipo"] == "pago_dia_17"}
    for p in pagos or []:      # un pago por dividendo: se distinguen por cuenta y fecha límite
        f = str(p.get("fecha") or "")
        if (p.get("cuenta"), f) in pagados:
            continue
        pagados.add((p.get("cuenta"), f))
        out.append({"id": "sug-pago_dia_17-%s-%s" % (p.get("cuenta") or "x", f), "tipo": "pago_dia_17", "cuenta": p.get("cuenta"),
                    "anio": int(f[:4]) if f[:4].isdigit() else None, "firmado": None, "subido": None, "vence": f or None, "estado": "por_hacer",
                    "nota": "", "archivo": None, "titulo": "", "sugerido": True, "motivo": p.get("texto") or "", "monto": p.get("monto")})
    if fecha_anual is not None and (c.get("operaciones") or []):
        for a in (hoy.year - 1, hoy.year):
            limite = fecha_anual(a)
            if limite and hoy <= limite and any(o["fecha"][:4] == str(a) for o in c["operaciones"]):
                agrega("declaracion_anual", None, a, "por_llegar" if a == hoy.year else "por_hacer",
                       "Tuviste operaciones en %d: van en tu declaración anual." % a, vence=limite.isoformat())
    return out


def listar(c, hoy=None, pagos=None, fecha_anual=None):
    """{documentos: [... + dias_para_vencer, columna, titulo_completo, cuenta_nombre, vencido, sugerido], guias: {...}}."""
    hoy = hoy or datetime.date.today()
    nombre = {q["id"]: q["nombre"] for q in c.get("cuentas") or []}
    out = []
    for d in list(c.get("documentos") or []) + sugeridos(c, hoy, pagos, fecha_anual):
        d = dict(d)
        d.setdefault("sugerido", False)
        d["dias_para_vencer"] = _dias(d.get("vence"), hoy)
        d["vencido"] = bool(d["dias_para_vencer"] is not None and d["dias_para_vencer"] < 0 and d.get("estado") != "guardado")
        d["columna"] = "te_toca" if d["vencido"] else columna(d, hoy)
        d["titulo_completo"] = _titulo(d, nombre)
        d["cuenta_nombre"] = nombre.get(d.get("cuenta")) or ("SAT" if d.get("tipo") in ("pago_dia_17", "declaracion_anual") else "")
        d["tiene_guia"] = d.get("tipo") in guias()["guias"]
        out.append(d)
    orden = {"te_toca": 0, "vigentes": 1, "por_llegar": 2, "guardados": 3}
    out.sort(key=lambda d: (orden[d["columna"]], d["dias_para_vencer"] if d["dias_para_vencer"] is not None else 10 ** 6, d["titulo_completo"]))
    return {"documentos": out, "guias": guias()["guias"], "verificado": guias().get("verificado"), "nota": guias().get("_nota"),
            "aviso_dias": AVISO_DIAS, "tipos": list(CAR.TIPOS_DOC), "estados": list(CAR.ESTADOS_DOC)}
