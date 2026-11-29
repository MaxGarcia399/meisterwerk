# -*- coding: utf-8 -*-
"""Red de mentira para probar la sección Tesis sin internet.

    from red_falsa import RedFalsa, preparar_biblioteca
    info = preparar_biblioteca(carpeta_temporal)      # crea la biblioteca con «Ejemplo Corp» (EJEM) y conecta la red falsa
    servidor = mw.crear_servidor(mw.Biblioteca(info["biblioteca"]), puerto=0)

Todo lo que responde es inventado (archivos de esta carpeta; `mapa.json` dice qué archivo va con cada dirección).
`red.pedidos` guarda cada dirección que se pidió y con qué User-Agent.
"""
import datetime
import json
import os
import sys

AQUI = os.path.dirname(os.path.abspath(__file__))
APP = os.environ.get("MW_APP_DIR") or os.path.join(AQUI, "..", "..", "app")
if os.path.abspath(APP) not in [os.path.abspath(p) for p in sys.path]:
    sys.path.insert(0, os.path.abspath(APP))

HOY = datetime.datetime(2026, 11, 29, 12, 0)   # el «hoy» de los datos inventados
ID_EJEM = "ejem-corp"


def _tesis():
    import tesis
    return tesis


class RedFalsa(object):
    """Tiene el mismo `get` que tesis.Red, pero responde con archivos de una carpeta."""

    def __init__(self, carpeta=AQUI):
        self.carpeta = carpeta
        with open(os.path.join(carpeta, "mapa.json"), encoding="utf-8") as f:
            m = json.load(f)
        self.exactas = dict(m.get("exactas") or {})
        self.prefijos = [tuple(x) for x in m.get("prefijos") or []]
        self.extra = {}        # dirección → bytes (para que una prueba agregue respuestas)
        self.pedidos = []      # [{"url":…, "ua":…}]
        self.caida = False     # True = como si no hubiera internet

    def urls(self):
        return [p["url"] for p in self.pedidos]

    def get(self, url, ua=None, max_bytes=None, extra=()):
        T = _tesis()
        T.validar_url(url, extra)
        self.pedidos.append({"url": url, "ua": ua})
        if self.caida:
            raise T.ErrorTesis("Sin conexión (red de mentira).", 502)
        if url in self.extra:
            datos = self.extra[url]
        else:
            nombre = self.exactas.get(url)
            if nombre is None:
                nombre = next((n for p, n in self.prefijos if url.startswith(p)), None)
            if nombre is None:
                raise T.ErrorTesis("La red de mentira no tiene ese archivo (HTTP 404): %s" % url, 404)
            with open(os.path.join(self.carpeta, nombre), "rb") as f:
                datos = f.read()
        tope = max_bytes or T.MAX_ARCHIVO
        if len(datos) > tope:
            raise T.ErrorTesis("El archivo pesa más de %d MB y no se baja (tope de seguridad)." % (tope // (1024 * 1024)), 413)
        return datos


def analisis_ejem():
    """Un análisis de «Ejemplo Corp» con 10 años de estados inventados (la estructura del ejemplo que trae la app)."""
    with open(os.path.join(AQUI, "..", "..", "ejemplos", "DNUT.mwk.json"), encoding="utf-8-sig") as f:
        a = json.load(f)
    a.update({"id": ID_EJEM, "ticker": "EJEM", "nombre": "Ejemplo Corp", "carpeta": "", "moneda": "USD",
              "nota": "Empresa inventada para pruebas.",
              "fuenteDatos": {"tipo": "sec", "clase": "oficial", "id": "CIK 999999", "fecha": "2026-11-26", "cik": 999999}})
    a.pop("tesis", None)
    return a


def preparar_biblioteca(destino, conectar=True):
    """Crea en `destino` una biblioteca con el análisis EJEM (y el ejemplo DNUT). Con `conectar`, deja puesta la red de
    mentira (`tesis.RED`) y el reloj fijo en 29-nov-2026 (`tesis.RELOJ`), que es el «hoy» de los datos inventados.
    Devuelve {"biblioteca", "id", "ticker", "red"}."""
    os.makedirs(os.path.join(destino, "Ejemplos"), exist_ok=True)
    with open(os.path.join(AQUI, "..", "..", "ejemplos", "DNUT.mwk.json"), "rb") as f:
        dnut = f.read()
    with open(os.path.join(destino, "Ejemplos", "DNUT.mwk.json"), "wb") as f:
        f.write(dnut)
    with open(os.path.join(destino, "EJEM.mwk.json"), "w", encoding="utf-8") as f:
        json.dump(analisis_ejem(), f, ensure_ascii=False, indent=1)
    red = RedFalsa()
    if conectar:
        T = _tesis()
        T.RED = red
        T.RELOJ = lambda: HOY
    return {"biblioteca": destino, "id": ID_EJEM, "ticker": "EJEM", "red": red}
