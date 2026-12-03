# -*- coding: utf-8 -*-
"""Meisterwerk · el mapa del Screener (Inicio v2).

Tres cosas viven aquí:
  1. `Vivo`: la memoria de precios, tipos de cambio e historia que comparten el mapa, la cartera y el patrimonio.
     Nunca hace esperar a quien pregunta: contesta con lo último que sabe y pide lo que falta en segundo plano.
  2. El perfil de cada empresa (industria, sector, país y tamaño), que se guarda en su análisis (`perfilEmpresa`)
     para no pedirlo cada vez; lo que la persona corrige a mano no se vuelve a tocar.
  3. `Mapa.filas()`: una fila por análisis, con precio, tu valuación, rendimiento por periodo y métricas.

Solo biblioteca estándar. Nunca inventa datos de mercado: lo que no se sabe va en None.
"""
import bisect
import collections
import datetime
import json
import math
import os
import random
import sys
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor

import cartera as CAR
import valuacion as VAL

PERIODOS = ("1D", "1S", "1M", "3M", "6M", "YTD", "1A", "3A", "5A", "10A")
YAHOO_BUSCAR = "https://query2.finance.yahoo.com/v1/finance/search?q=%s&quotesCount=%d&newsCount=0"
DIAS_PERFIL = 30            # el perfil se vuelve a pedir, como mucho, una vez al mes
CASI = 15.0                 # «casi»: al precio le falta 15 % o menos para llegar a tu compra
# Pulso (precios lo más en vivo posible): mientras alguien mira y alguna bolsa está abierta, una consulta por cada 20
# símbolos trae el precio de todos. La cotización completa de cada ticker (moneda, estado, nombre) baja a metadatos.
PULSO = 5                   # s entre pulsos (lo más seguido)
MIRANDO = 60                # s que dura «alguien mirando» después de la última petición del mapa o la terminal
META_PULSO = 120            # s mínimos entre cotizaciones completas de un ticker que el pulso ya mantiene al día
TECHO = 30                  # consultas a Yahoo por minuto, sumando todo; si se llega, el pulso se alarga
RESERVA_META = 6            # de esas 30, las que el pulso deja libres para cotizaciones completas
LOTE_PULSO = 20             # símbolos por consulta del pulso (lo más que acepta Yahoo)
REINTENTO_RED = 60          # s para volver a probar el pulso si falló por la red (mientras, uno por uno)
REINTENTO_RARO = 900        # … y si respondió algo raro (4xx o un formato que no se entiende)
SIMULA = 0.003              # simulador (MW_PRECIOS_SIMULADOS=1, solo pruebas): ±0.3 % sobre la última cotización real
PESADAS = ("precios", "preciosMes", "cambioMes", "seriesCotizacionAnteriores", "notas", "historial", "trimestral", "trimestres")

# Sectores de Yahoo Finance (los 11 que usa) en español.
SECTORES = {"Technology": "Tecnología", "Financial Services": "Servicios financieros", "Healthcare": "Salud",
            "Consumer Cyclical": "Consumo discrecional", "Consumer Defensive": "Consumo básico", "Industrials": "Industria",
            "Energy": "Energía", "Basic Materials": "Materiales", "Communication Services": "Comunicaciones",
            "Utilities": "Servicios públicos", "Real Estate": "Bienes raíces"}
# Industrias de Yahoo Finance en español. La que no esté aquí se muestra con su nombre original (en inglés).
INDUSTRIAS = {
    "Semiconductors": "Semiconductores", "Semiconductor Equipment & Materials": "Equipo y materiales para semiconductores",
    "Software - Application": "Software de aplicaciones", "Software - Infrastructure": "Software de infraestructura",
    "Consumer Electronics": "Electrónica de consumo", "Computer Hardware": "Equipo de cómputo",
    "Communication Equipment": "Equipo de comunicaciones", "Electronic Components": "Componentes electrónicos",
    "Information Technology Services": "Servicios de tecnología", "Scientific & Technical Instruments": "Instrumentos científicos y técnicos",
    "Electronics & Computer Distribution": "Distribución de electrónica y cómputo", "Solar": "Energía solar",
    "Internet Content & Information": "Contenido e información en internet", "Internet Retail": "Comercio en línea",
    "Telecom Services": "Telecomunicaciones", "Entertainment": "Entretenimiento", "Electronic Gaming & Multimedia": "Videojuegos y multimedia",
    "Advertising Agencies": "Agencias de publicidad", "Broadcasting": "Radio y televisión", "Publishing": "Editoriales",
    "Banks - Diversified": "Bancos diversificados", "Banks - Regional": "Bancos regionales", "Asset Management": "Gestión de activos",
    "Capital Markets": "Mercados de capitales", "Credit Services": "Servicios de crédito", "Insurance - Diversified": "Seguros diversificados",
    "Insurance - Life": "Seguros de vida", "Insurance - Property & Casualty": "Seguros de daños", "Insurance - Reinsurance": "Reaseguro",
    "Insurance - Specialty": "Seguros especializados", "Insurance Brokers": "Corredores de seguros",
    "Financial Data & Stock Exchanges": "Datos financieros y bolsas", "Financial Conglomerates": "Conglomerados financieros",
    "Mortgage Finance": "Financiamiento hipotecario", "Shell Companies": "Empresas sin operación",
    "Drug Manufacturers - General": "Farmacéuticas grandes", "Drug Manufacturers - Specialty & Generic": "Farmacéuticas de especialidad y genéricos",
    "Biotechnology": "Biotecnología", "Medical Devices": "Dispositivos médicos", "Medical Instruments & Supplies": "Instrumentos y suministros médicos",
    "Medical Care Facilities": "Hospitales y clínicas", "Healthcare Plans": "Planes de salud", "Diagnostics & Research": "Diagnóstico e investigación",
    "Medical Distribution": "Distribución médica", "Health Information Services": "Servicios de información de salud",
    "Pharmaceutical Retailers": "Farmacias",
    "Auto Manufacturers": "Fabricantes de autos", "Auto Parts": "Autopartes", "Auto & Truck Dealerships": "Agencias de autos",
    "Restaurants": "Restaurantes", "Specialty Retail": "Tiendas especializadas", "Apparel Retail": "Tiendas de ropa",
    "Apparel Manufacturing": "Fabricación de ropa", "Footwear & Accessories": "Calzado y accesorios", "Home Improvement Retail": "Tiendas de mejoras para el hogar",
    "Department Stores": "Tiendas departamentales", "Luxury Goods": "Artículos de lujo", "Leisure": "Ocio", "Lodging": "Hoteles",
    "Resorts & Casinos": "Resorts y casinos", "Travel Services": "Servicios de viaje", "Gambling": "Apuestas",
    "Residential Construction": "Construcción de vivienda", "Furnishings, Fixtures & Appliances": "Muebles y electrodomésticos",
    "Packaging & Containers": "Empaques y envases", "Personal Services": "Servicios personales", "Recreational Vehicles": "Vehículos recreativos",
    "Textile Manufacturing": "Textiles",
    "Discount Stores": "Tiendas de descuento", "Grocery Stores": "Supermercados", "Food Distribution": "Distribución de alimentos",
    "Packaged Foods": "Alimentos empacados", "Beverages - Non-Alcoholic": "Bebidas sin alcohol", "Beverages - Brewers": "Cerveceras",
    "Beverages - Wineries & Distilleries": "Vinos y licores", "Confectioners": "Dulces y chocolates", "Farm Products": "Productos agrícolas",
    "Household & Personal Products": "Productos para el hogar y cuidado personal", "Tobacco": "Tabaco", "Education & Training Services": "Educación",
    "Aerospace & Defense": "Aeroespacial y defensa", "Airlines": "Aerolíneas", "Airports & Air Services": "Aeropuertos y servicios aéreos",
    "Building Products & Equipment": "Productos y equipo para construcción", "Business Equipment & Supplies": "Equipo y suministros de oficina",
    "Conglomerates": "Conglomerados", "Consulting Services": "Consultoría", "Electrical Equipment & Parts": "Equipo eléctrico",
    "Engineering & Construction": "Ingeniería y construcción", "Farm & Heavy Construction Machinery": "Maquinaria agrícola y pesada",
    "Industrial Distribution": "Distribución industrial", "Infrastructure Operations": "Operación de infraestructura",
    "Integrated Freight & Logistics": "Carga y logística", "Marine Shipping": "Transporte marítimo", "Metal Fabrication": "Fabricación de metales",
    "Pollution & Treatment Controls": "Control de contaminación", "Railroads": "Ferrocarriles", "Rental & Leasing Services": "Renta y arrendamiento",
    "Security & Protection Services": "Seguridad y protección", "Specialty Business Services": "Servicios especializados a empresas",
    "Specialty Industrial Machinery": "Maquinaria industrial", "Staffing & Employment Services": "Servicios de personal",
    "Tools & Accessories": "Herramientas", "Trucking": "Autotransporte", "Waste Management": "Manejo de residuos",
    "Oil & Gas Integrated": "Petróleo y gas integrado", "Oil & Gas E&P": "Exploración y producción de petróleo y gas",
    "Oil & Gas Midstream": "Transporte y almacenamiento de petróleo y gas", "Oil & Gas Refining & Marketing": "Refinación y venta de combustibles",
    "Oil & Gas Equipment & Services": "Equipo y servicios petroleros", "Oil & Gas Drilling": "Perforación petrolera",
    "Thermal Coal": "Carbón térmico", "Uranium": "Uranio",
    "Aluminum": "Aluminio", "Building Materials": "Materiales de construcción", "Chemicals": "Químicos", "Specialty Chemicals": "Químicos de especialidad",
    "Agricultural Inputs": "Insumos agrícolas", "Coking Coal": "Carbón metalúrgico", "Copper": "Cobre", "Gold": "Oro", "Silver": "Plata",
    "Other Industrial Metals & Mining": "Otros metales y minería", "Other Precious Metals & Mining": "Otros metales preciosos",
    "Lumber & Wood Production": "Madera", "Paper & Paper Products": "Papel", "Steel": "Acero",
    "Utilities - Regulated Electric": "Eléctricas reguladas", "Utilities - Regulated Gas": "Gas regulado", "Utilities - Regulated Water": "Agua regulada",
    "Utilities - Diversified": "Servicios públicos diversificados", "Utilities - Renewable": "Energía renovable",
    "Utilities - Independent Power Producers": "Productores independientes de energía",
    "REIT - Diversified": "Fibras y REIT diversificados", "REIT - Industrial": "REIT industriales", "REIT - Retail": "REIT comerciales",
    "REIT - Office": "REIT de oficinas", "REIT - Residential": "REIT residenciales", "REIT - Healthcare Facilities": "REIT de salud",
    "REIT - Hotel & Motel": "REIT hoteleros", "REIT - Mortgage": "REIT hipotecarios", "REIT - Specialty": "REIT especializados",
    "Real Estate Services": "Servicios inmobiliarios", "Real Estate - Development": "Desarrollo inmobiliario",
    "Real Estate - Diversified": "Inmobiliarias diversificadas"}
# Sufijo de la bolsa (como en Yahoo) → país de esa bolsa.
PAIS_BOLSA = {"MX": "México", "T": "Japón", "L": "Reino Unido", "DE": "Alemania", "F": "Alemania", "MU": "Alemania", "SG": "Alemania",
              "HM": "Alemania", "DU": "Alemania", "BE": "Alemania", "PA": "Francia", "AS": "Países Bajos", "MC": "España", "MI": "Italia",
              "BR": "Bélgica", "LS": "Portugal", "HE": "Finlandia", "IR": "Irlanda", "VI": "Austria", "ST": "Suecia", "OL": "Noruega",
              "CO": "Dinamarca", "SW": "Suiza", "TO": "Canadá", "V": "Canadá", "NE": "Canadá", "HK": "Hong Kong", "SS": "China", "SZ": "China",
              "SA": "Brasil", "KS": "Corea del Sur", "KQ": "Corea del Sur", "TW": "Taiwán", "TWO": "Taiwán", "AX": "Australia",
              "NZ": "Nueva Zelanda", "NS": "India", "BO": "India", "SN": "Chile", "BA": "Argentina", "SI": "Singapur", "JO": "Sudáfrica",
              "IS": "Turquía", "TA": "Israel", "JK": "Indonesia", "KL": "Malasia", "BK": "Tailandia", "WA": "Polonia", "SR": "Arabia Saudita"}
# Moneda de los estados → país, solo cuando esa moneda es de UN país (el euro no dice cuál).
PAIS_MONEDA = {"USD": "Estados Unidos", "MXN": "México", "JPY": "Japón", "GBP": "Reino Unido", "CHF": "Suiza", "CAD": "Canadá", "HKD": "Hong Kong",
               "CNY": "China", "BRL": "Brasil", "KRW": "Corea del Sur", "TWD": "Taiwán", "AUD": "Australia", "NZD": "Nueva Zelanda", "INR": "India",
               "SEK": "Suecia", "NOK": "Noruega", "DKK": "Dinamarca", "SGD": "Singapur", "ZAR": "Sudáfrica", "ARS": "Argentina", "CLP": "Chile",
               "ILS": "Israel", "PLN": "Polonia", "TRY": "Turquía", "IDR": "Indonesia", "MYR": "Malasia", "THB": "Tailandia", "SAR": "Arabia Saudita"}
PAIS_CODIGO = {"MX": "México", "US": "Estados Unidos", "ES": "España", "TW": "Taiwán", "JP": "Japón", "GB": "Reino Unido", "DE": "Alemania",
               "FR": "Francia", "CA": "Canadá", "BR": "Brasil", "AR": "Argentina", "CL": "Chile", "KR": "Corea del Sur", "CN": "China",
               "NL": "Países Bajos", "CH": "Suiza", "IT": "Italia", "IL": "Israel", "IN": "India", "AU": "Australia"}

ok = VAL.ok


def _hoy():
    return datetime.date.today()


def _mw():
    """El módulo mw ya cargado (para su regla de caché de precios); None en pruebas que no lo usan."""
    return sys.modules.get("mw")


# ====================================================================== memoria en vivo
class Vivo:
    """Precios, tipos de cambio e historia de precios, en memoria. Preguntar nunca espera a internet:
    `cot()` y `cierre()` contestan con lo que hay, y `pedir*()` deja el encargo para el hilo de fondo."""

    def __init__(self, precios, hilos=3):
        self.precios = precios
        self.hilos = hilos
        self._lock = threading.RLock()
        self._ult = {}        # ticker → (cuándo, respuesta de la fuente: cotización o {error})
        self._bueno = {}      # ticker → (cuándo, última cotización buena)
        self._pistas = {}     # ticker → {nombre, moneda}
        self._cola = []       # tickers por cotizar
        self._hist = {}       # ticker → {"d": ([fechas], [cierres]), "m": (…), "td", "tm", "fd", "fm"}
        self._tareas = {}     # clave → función (historia, perfiles); se corren de pocas en pocas
        self._hilo = None
        self._ultimas = []
        # --- pulso (vivo v1)
        self.reloj = None               # pruebas: una función que da la hora en segundos (None = time.time)
        self.auto_pulso = True          # pruebas: False para mover el pulso a mano con vuelta_pulso()
        self.simulado = os.environ.get("MW_PRECIOS_SIMULADOS", "").strip() == "1"   # solo pruebas; apagado por defecto
        self._seguidos = ((), ())       # (principales, acompañantes) que alguien está mirando
        self._mirando = 0.0             # cuándo pidió algo por última vez el mapa o la terminal
        self._hilo_pulso = None
        self._parar = threading.Event()
        self._ult_pulso = -1e18
        self._intervalo = float(PULSO)  # cada cuánto toca el pulso ahora (se alarga si hace falta para no pasar del techo)
        self._k = 0                     # consultas por pulso (una por cada 20 símbolos)
        self._spark = {"ok": None, "t": 0.0, "espera": 0.0, "aviso": ""}
        self._pulsado = {}              # ticker → cuándo lo puso al día el pulso
        self._cambio = {}               # ticker → cuándo cambió su precio, previo u hora (epoch ms)
        self._sim = {}                  # ticker → (epoch ms, cotización inventada por el simulador)
        self._uso = collections.deque()       # cuándo salió cada consulta de este Vivo a Yahoo (último minuto)
        self._uso_meta = collections.deque()  # … las de cotizaciones completas que solo refrescan
        self._ver = 0                   # sube con cada precio nuevo (la terminal espera a que suba)
        self._azar = random.Random()

    def _ahora(self):
        return (self.reloj or time.time)()

    # ---------- cotizaciones
    def _ttl(self, q, t=None, ahora=None):
        if not isinstance(q, dict) or "error" in q:
            return 600 if isinstance(q, dict) and not q.get("red") else 90
        m = _mw()
        try:
            ttl = m.ttl_precio(q, ahora) if m is not None else 60
        except Exception:  # noqa: BLE001
            ttl = 60
        # el pulso mantiene al día el precio: la cotización completa solo trae metadatos (moneda, estado, nombre)
        if t is not None and ahora is not None and q.get("estado_mercado") == "abierto" and \
                ahora - self._pulsado.get(t, -1e18) < max(30.0, 3 * self._intervalo):
            return max(ttl, META_PULSO)
        return ttl

    def cot(self, ticker):
        """La última cotización buena de un ticker ({precio, moneda, previo…}) o None. Si el último intento falló
        y se conserva una anterior, viene con `viejo: True`."""
        t = str(ticker or "").strip().upper()
        with self._lock:
            b, u = self._bueno.get(t), self._ult.get(t)
            if not b:
                return None
            q = dict(b[1])
            if u and "error" in u[1]:
                q["viejo"] = True
                q["fresco"] = False
            return q

    def error(self, ticker):
        with self._lock:
            u = self._ult.get(str(ticker or "").strip().upper())
            return u[1].get("error") if u and "error" in u[1] else None

    def pedir(self, tickers, pistas=None):
        """Encarga las cotizaciones que falten o ya estén viejas. No espera."""
        ahora = self._ahora()
        with self._lock:
            for t in tickers:
                t = str(t or "").strip().upper()
                if not t:
                    continue
                p = (pistas or {}).get(t)
                if isinstance(p, dict) and (p.get("nombre") or p.get("moneda")):
                    self._pistas[t] = {"nombre": p.get("nombre") or None, "moneda": p.get("moneda") or None}
                u = self._ult.get(t)
                if (u is None or ahora - u[0] >= self._ttl(u[1], t, ahora)) and t not in self._cola:
                    self._cola.append(t)
        self._arrancar()

    def poner(self, ticker, q):
        """Guarda una cotización ya obtenida (la usa el propio hilo y las pruebas)."""
        t = str(ticker).upper()
        ahora = self._ahora()
        with self._lock:
            self._ult[t] = (ahora, q if isinstance(q, dict) else {"error": "sin respuesta"})
            if isinstance(q, dict) and "error" not in q and ok(q.get("precio")) and q["precio"] > 0:
                viejo = self._bueno.get(t)
                self._bueno[t] = (ahora, q)
                self._marcar(t, viejo[1] if viejo else None, q, ahora)

    def _marcar(self, t, viejo, nuevo, ahora):
        """Anota cuándo cambió lo que se ve de un ticker (para /api/mapa/precios?desde=…). Con el candado tomado."""
        clave = lambda q: (q.get("precio"), q.get("previo"), q.get("hora"), q.get("moneda")) if isinstance(q, dict) else None
        if clave(viejo) != clave(nuevo):
            self._cambio[t] = int(ahora * 1000)
            self._ver += 1

    def version(self):
        """Un número que sube cada vez que llega un precio distinto (sirve para esperar sin preguntar a cada rato)."""
        with self._lock:
            return self._ver

    def _lote(self, tickers):
        p = self.precios
        pistas = {t: self._pistas[t] for t in tickers if t in self._pistas}
        res = {}
        if p is None:
            res = {t: {"error": "sin fuente de precios"} for t in tickers}
        elif hasattr(p, "precios_varios"):
            try:
                res = p.precios_varios(tickers, pistas).get("precios") or {}
            except Exception as e:  # noqa: BLE001 — la fuente no puede tumbar el hilo
                res = {t: {"error": str(getattr(e, "mensaje", e)), "red": True} for t in tickers}
        else:
            for t in tickers:   # fuente sencilla (pruebas): de una en una
                try:
                    pi = pistas.get(t)
                    res[t] = p.precio(t, nombre=pi.get("nombre"), moneda=pi.get("moneda")) if pi else p.precio(t)
                except Exception as e:  # noqa: BLE001
                    res[t] = {"error": str(getattr(e, "mensaje", e))}
        for t in tickers:
            self.poner(t, res.get(t) or {"error": "sin respuesta"})
        with self._lock:
            self._ultimas = [res.get(t) for t in tickers]
        self._arrancar_pulso()          # llegó una bolsa abierta y alguien mira: arranca el pulso

    # ---------- pulso: todos los tickers seguidos con pocas consultas (vivo v1)
    def mirar(self, principales, acompanantes=()):
        """Alguien (el mapa del navegador, la terminal) está mirando estos tickers. Mientras siga mirando (vuelve a pedir
        antes de MIRANDO s) y la bolsa de alguno de los `principales` esté abierta, el pulso trae a todos juntos cada
        PULSO s. Los `acompanantes` (tipos de cambio, índices) van en el mismo pulso, pero no lo encienden: el dólar
        cotiza casi siempre y con él el pulso no pararía nunca."""
        norm = lambda l: tuple(dict.fromkeys(str(x or "").strip().upper() for x in l if str(x or "").strip()))
        with self._lock:
            self._seguidos = (norm(principales), norm(acompanantes))
            self._mirando = self._ahora()
            self._parar.clear()
        self._arrancar_pulso()

    def parar(self):
        """Apaga el pulso ya (al cerrar, o en pruebas). Vuelve a encenderse con mirar()."""
        with self._lock:
            self._mirando = 0.0
        self._parar.set()

    def _debe_pulsar(self, ahora):
        """¿Toca pulso? Alguien mira y alguna bolsa de los principales está abierta (o el simulador). Con candado."""
        princ = self._seguidos[0]
        if not princ or ahora - self._mirando > MIRANDO:
            return False
        if self.simulado:
            return any(t in self._bueno for t in princ)
        if not hasattr(self.precios, "pulso"):
            return False
        return any((self._bueno.get(t) or (0, {}))[1].get("estado_mercado") == "abierto" for t in princ)

    def _spark_sano(self, ahora):
        s = self._spark
        return s["ok"] is not False or ahora >= s["t"] + s["espera"]

    def _pulso_en_marcha(self, ahora):
        return self._debe_pulsar(ahora) and (self.simulado or self._spark_sano(ahora))

    def estado_pulso(self):
        """{modo, cada, aviso}. modo: «lotes» (el pulso de Yahoo trae todo junto), «uno_por_uno» (el pulso falló:
        se sigue como antes, una consulta por ticker; `aviso` dice por qué), «simulado» o «apagado» (nadie mira o
        todas las bolsas están cerradas)."""
        ahora = self._ahora()
        with self._lock:
            if not self._debe_pulsar(ahora):
                modo = "apagado"
            elif self.simulado:
                modo = "simulado"
            else:
                modo = "lotes" if self._spark_sano(ahora) else "uno_por_uno"
            return {"modo": modo, "cada": round(self._intervalo, 1) if modo in ("lotes", "simulado") else None,
                    "aviso": self._spark["aviso"] if modo == "uno_por_uno" else ""}

    def _arrancar_pulso(self):
        if not self.auto_pulso:
            return
        with self._lock:
            if self._hilo_pulso is not None and self._hilo_pulso.is_alive():
                return
            if not self._debe_pulsar(self._ahora()):
                return
            self._hilo_pulso = threading.Thread(target=self._pulsar, name="mw-pulso", daemon=True)
            self._hilo_pulso.start()

    def _pulsar(self):
        yo = threading.current_thread()
        while True:
            try:
                espera = self.vuelta_pulso()
            except Exception:  # noqa: BLE001 — el pulso nunca tumba nada: se reintenta más tarde
                espera = float(REINTENTO_RED)
            if espera is None or self._parar.wait(max(0.2, espera)):
                with self._lock:
                    if self._hilo_pulso is yo:
                        self._hilo_pulso = None
                return

    # cupo: no más de TECHO consultas a Yahoo por minuto, sumando todo
    def _contar(self, n, ahora, meta=False):
        with self._lock:
            for _ in range(max(0, int(n))):
                self._uso.append(ahora)
                if meta:
                    self._uso_meta.append(ahora)

    def _usados(self, ahora):
        """Consultas a Yahoo del último minuto: las de este Vivo o, si la fuente las cuenta, todas (historia, la app…)."""
        with self._lock:
            for d in (self._uso, self._uso_meta):
                while d and d[0] <= ahora - 60:
                    d.popleft()
            propias = len(self._uso)
        f = getattr(self.precios, "uso_yahoo", None)
        try:
            fuente = int(f()) if callable(f) else 0
        except Exception:  # noqa: BLE001
            fuente = 0
        return max(propias, fuente)

    def _libre_en(self, ahora, sobran):
        """En cuántos segundos se libera el cupo para `sobran` consultas más."""
        with self._lock:
            if 0 < sobran <= len(self._uso):
                return max(0.5, min(60.0, self._uso[sobran - 1] + 60 - ahora + 0.05))
        return 2.0

    def _cupo_refrescos(self, ahora):
        """Cuántas cotizaciones completas que solo refrescan (el ticker ya tiene precio) caben ahora. Con el pulso en
        marcha usan solo lo que el pulso deja (≥ RESERVA_META por minuto): así entre los dos no pasan de TECHO."""
        libre = TECHO - self._usados(ahora)
        with self._lock:
            if self._k and not self.simulado and self._pulso_en_marcha(ahora):
                libre = min(libre, int(TECHO - 60.0 * self._k / self._intervalo + 1e-6) - len(self._uso_meta))
        return max(0, libre)

    def _con_cupo(self, lote):
        """Lo nuevo sale siempre (la primera cotización de cada ticker: sin ella no hay nada que mostrar); lo que solo
        se refresca respeta el techo: lo que no cabe se queda con su cotización y se vuelve a pedir en la siguiente vuelta."""
        ahora = self._ahora()
        with self._lock:
            nuevos = [t for t in lote if t not in self._bueno]
            refr = sorted((t for t in lote if t in self._bueno), key=lambda t: (self._ult.get(t) or (0.0,))[0])
        if refr:
            refr = refr[:self._cupo_refrescos(ahora)]
            self._contar(len(refr), ahora, meta=True)
        self._contar(len(nuevos), ahora)
        return nuevos + refr

    def vuelta_pulso(self):
        """Un paso del pulso: encarga las cotizaciones completas que toquen y, si ya es hora y hay cupo, trae el precio
        de todos los seguidos con una consulta por cada 20. Devuelve en cuántos segundos dar el siguiente paso, o None
        si ya nadie mira o todas las bolsas están cerradas (entonces el pulso se apaga hasta el siguiente mirar())."""
        ahora = self._ahora()
        with self._lock:
            if not self._debe_pulsar(ahora):
                if self._hilo_pulso is threading.current_thread():
                    self._hilo_pulso = None
                return None
            princ, acomp = self._seguidos
            todos = list(dict.fromkeys(princ + acomp))
        self.pedir(todos)       # metadatos cada META_PULSO s; si el pulso falla, el camino de siempre (uno por uno)
        if self.simulado:
            self._simular(princ, ahora)
            self._intervalo = float(PULSO)
            return float(PULSO)
        with self._lock:
            bases = {t: self._bueno[t][1] for t in todos if t in self._bueno and ok(self._bueno[t][1].get("divisor"))}
            k = -(-len({str(b.get("ticker") or t).upper() for t, b in bases.items()}) // LOTE_PULSO)
            self._k = k
            # el pulso usa a lo más TECHO − RESERVA_META consultas por minuto: con muchos símbolos, se alarga
            self._intervalo = max(float(PULSO), 60.0 * k / (TECHO - RESERVA_META)) if k else float(PULSO)
            intervalo, sp = self._intervalo, dict(self._spark)
        if not k:
            return intervalo                        # las bases todavía no llegan (vienen por el camino de siempre)
        if sp["ok"] is False and ahora < sp["t"] + sp["espera"]:
            return max(1.0, min(float(REINTENTO_RED), sp["t"] + sp["espera"] - ahora))
        falta = self._ult_pulso + intervalo - ahora
        if falta > 0.05:
            return falta
        usados = self._usados(ahora)
        if usados + k > TECHO:                      # se llegó al techo: el pulso espera a que haya cupo
            return self._libre_en(ahora, usados + k - TECHO)
        self._ult_pulso = ahora
        self._contar(k, ahora)
        try:
            res = self.precios.pulso(list(bases), bases)
        except Exception as e:  # noqa: BLE001 — sin pulso se sigue uno por uno, y se dice
            red = type(e).__name__ == "ErrorRed"
            espera = float(REINTENTO_RED if red else REINTENTO_RARO)
            try:
                espera = max(espera, float(self.precios._en_pausa()))
            except Exception:  # noqa: BLE001
                pass
            with self._lock:
                self._spark = {"ok": False, "t": ahora, "espera": espera,
                               "aviso": "El pulso de precios no respondió (%s): sigo con una consulta por empresa." % str(getattr(e, "mensaje", e)).rstrip(".")}
            return max(1.0, min(float(REINTENTO_RED), espera))
        with self._lock:
            for t, q in (res or {}).items():
                t = str(t).upper()
                if isinstance(q, dict) and "error" not in q and ok(q.get("precio")) and q["precio"] > 0:
                    self._poner_pulso(t, q, ahora)
            self._spark = {"ok": True, "t": ahora, "espera": 0.0, "aviso": ""}
        return intervalo

    def _poner_pulso(self, t, q, ahora):
        """Guarda lo que trajo el pulso. Si cambió la sesión (abrió o cerró), la cotización completa se pide ya para
        traer lo demás (pre/post, la siguiente apertura). Con el candado tomado."""
        viejo = self._bueno.get(t)
        u = self._ult.get(t)
        cuando = u[0] if u else 0.0
        # solo entre dos pulsos: si la cotización completa y el pulso no coinciden, manda la siguiente completa (no se insiste)
        de_pulso = self._pulsado.get(t, -1e18) >= cuando
        if de_pulso and (viejo[1] if viejo else {}).get("estado_mercado") != q.get("estado_mercado"):
            cuando = -1e18
        self._ult[t] = (cuando, q)
        self._bueno[t] = (ahora, q)
        self._pulsado[t] = ahora
        self._marcar(t, viejo[1] if viejo else None, q, ahora)

    def _simular(self, principales, ahora):
        """Simulador (solo pruebas): ±SIMULA sobre la última cotización REAL, con la hora de ahora. Vive aparte: no lo
        ven las valuaciones, la cartera ni los impuestos, solo /api/mapa/precios (con simulado: true)."""
        ms = int(ahora * 1000)
        with self._lock:
            for t in principales:
                b = self._bueno.get(t)
                if not b:
                    continue
                real = b[1]
                f = 1 + self._azar.uniform(-SIMULA, SIMULA)
                tz = None
                try:
                    tz = datetime.datetime.fromisoformat(str(real.get("hora"))).tzinfo
                except (ValueError, TypeError):
                    pass
                self._sim[t] = (ms, dict(real, precio=round(real["precio"] * f, 6), simulado=True, hora_ts=int(ahora),
                                         hora=datetime.datetime.fromtimestamp(ahora, tz=tz or datetime.timezone.utc).isoformat(timespec="minutes")))
            self._ver += 1

    def cot_viva(self, ticker):
        """(cotización, cuándo cambió en epoch ms) para la ruta ligera; con el simulador, la inventada."""
        t = str(ticker or "").strip().upper()
        with self._lock:
            if self.simulado and t in self._sim:
                ms, q = self._sim[t]
                return dict(q), max(ms, self._cambio.get(t, 0))
            cambio = self._cambio.get(t)
        return self.cot(t), cambio

    def fx(self, de, a):
        """Unidades de `a` por 1 de `de`, con el último tipo de cambio de mercado conocido; None si no se sabe."""
        de, a = str(de or "").upper(), str(a or "").upper()
        if not de or not a:
            return None
        if de == a:
            return 1.0
        sim, inv = VAL.par_fx(de, a)
        q = self.cot(sim)
        if not q or not ok(q.get("precio")) or q["precio"] <= 0:
            return None
        return 1.0 / q["precio"] if inv else q["precio"]

    def pedir_fx(self, pares):
        self.pedir([VAL.par_fx(str(de).upper(), str(a).upper())[0] for de, a in pares if de and a and str(de).upper() != str(a).upper()])

    # ---------- historia de precios
    @staticmethod
    def _serie(puntos):
        d = {}
        for p in puntos or []:
            if isinstance(p, dict) and isinstance(p.get("f"), str) and ok(p.get("c")) and p["c"] > 0:
                d[p["f"][:10]] = float(p["c"])
        fs = sorted(d)
        return fs, [d[f] for f in fs]

    def sembrar(self, ticker, diarios=None, mensuales=None):
        """Historia que ya estaba guardada en el análisis: sirve desde el primer momento (y se refresca después)."""
        t = str(ticker or "").upper()
        with self._lock:
            h = self._hist.setdefault(t, {})
            if diarios and "d" not in h:
                h["d"], h["td"] = self._serie(diarios), 0.0
            if mensuales and "m" not in h:
                h["m"], h["tm"] = self._serie(mensuales), 0.0

    def pedir_historia(self, tickers):
        ahora = time.time()
        with self._lock:
            for t in tickers:
                t = str(t or "").strip().upper()
                if not t or ("h", t) in self._tareas:
                    continue
                h = self._hist.get(t) or {}
                falta_d = ahora - h.get("td", 0) > 6 * 3600 and ahora - h.get("fd", 0) > 900
                falta_m = ahora - h.get("tm", 0) > 24 * 3600 and ahora - h.get("fm", 0) > 900
                if falta_d or falta_m:
                    self._tareas[("h", t)] = (lambda t=t, d=falta_d, m=falta_m: self._bajar_historia(t, d, m))
        self._arrancar()

    def _bajar_historia(self, t, diaria, mensual):
        p = self.precios
        h = self._hist.setdefault(t, {})
        for hace, clave, fn in ((diaria, "d", lambda: p.historico(t, "2y")), (mensual, "m", lambda: p.historico_mensual(t).get("precios"))):
            if not hace:
                continue
            try:
                serie = self._serie(fn())
                with self._lock:
                    h[clave], h["t" + clave] = serie, time.time()
            except Exception as e:  # noqa: BLE001 — sin historia ese dato queda vacío; se reintenta más tarde
                with self._lock:
                    # si la fuente no conoce el ticker no se insiste en 6 h; si fue la red, en 15 min
                    h["f" + clave] = time.time() + (6 * 3600 - 900 if type(e).__name__ == "NoEncontrado" else 0)

    def serie(self, ticker, clave="d"):
        """([fechas], [cierres]) de la historia diaria («d», 2 años) o mensual («m», toda), o None."""
        with self._lock:
            return (self._hist.get(str(ticker or "").upper()) or {}).get(clave)

    def cierre(self, ticker, fecha, holgura=7):
        """El cierre de `fecha` o del día hábil anterior más cercano: (cierre, fecha usada) o None.
        Usa la historia diaria si la cubre; si no, el cierre del fin de mes más cercano (historia mensual)."""
        f = fecha.isoformat() if isinstance(fecha, datetime.date) else str(fecha)[:10]
        d = self.serie(ticker, "d")
        if d and d[0] and d[0][0] <= f:
            i = bisect.bisect_right(d[0], f) - 1
            usada = d[0][i]
            if (datetime.date.fromisoformat(f) - datetime.date.fromisoformat(usada)).days <= holgura:
                return d[1][i], usada
        m = self.serie(ticker, "m")
        if m and m[0]:
            dia = datetime.date.fromisoformat(f)
            ultimo = (dia.replace(day=28) + datetime.timedelta(days=4)).replace(day=1) - datetime.timedelta(days=1)
            if dia.day >= 16 or dia == ultimo:
                clave = "%04d-%02d-01" % (dia.year, dia.month)
            else:
                ant = dia.replace(day=1) - datetime.timedelta(days=1)
                clave = "%04d-%02d-01" % (ant.year, ant.month)
            i = bisect.bisect_left(m[0], clave)
            if i < len(m[0]) and m[0][i] == clave:
                return m[1][i], clave[:7]
        return None

    def cierre_fx(self, de, a, fecha):
        """Tipo de cambio de mercado de una fecha pasada (unidades de `a` por 1 de `de`), o None."""
        de, a = str(de or "").upper(), str(a or "").upper()
        if de == a:
            return 1.0
        sim, inv = VAL.par_fx(de, a)
        c = self.cierre(sim, fecha)
        if not c:
            return None
        return 1.0 / c[0] if inv else c[0]

    # ---------- hilo de fondo
    def encargar(self, clave, fn):
        with self._lock:
            if clave not in self._tareas:
                self._tareas[clave] = fn
        self._arrancar()

    def pendientes(self):
        with self._lock:
            return len(self._cola) + len(self._tareas) + (1 if self._hilo is not None and self._hilo.is_alive() and not self._cola and not self._tareas else 0)

    def _arrancar(self):
        with self._lock:
            if self._hilo is not None and self._hilo.is_alive():
                return
            if not self._cola and not self._tareas:
                return
            self._hilo = threading.Thread(target=self._trabajo, name="mw-vivo", daemon=True)
            self._hilo.start()

    def _trabajo(self):
        while True:
            with self._lock:
                lote, self._cola = self._cola[:40], self._cola[40:]
                tareas = []
                if not lote:
                    for k in list(self._tareas)[: self.hilos * 2]:
                        tareas.append((k, self._tareas[k]))
                if not lote and not tareas:
                    self._hilo = None
                    return
            try:
                if lote:
                    lote = self._con_cupo(lote)       # el techo de consultas por minuto (vivo v1)
                    if lote:
                        self._lote(lote)
                else:
                    def una(par):
                        try:
                            par[1]()
                        except Exception:  # noqa: BLE001 — una tarea fallida no detiene a las demás
                            pass
                    with ThreadPoolExecutor(max_workers=self.hilos) as ex:
                        list(ex.map(una, tareas))
            finally:
                with self._lock:
                    for k, _ in tareas:
                        self._tareas.pop(k, None)

    def esperar(self, segundos=10.0):
        """Espera (como mucho `segundos`) a que el hilo de fondo termine lo encargado. True si ya no queda nada."""
        fin = time.time() + max(0.0, float(segundos or 0))
        while True:
            with self._lock:
                h = self._hilo
                vacio = not self._cola and not self._tareas
            if h is None or not h.is_alive():
                if vacio:
                    return True
                self._arrancar()
            if time.time() >= fin:
                return False
            time.sleep(0.02)

    def siguiente(self):
        """En cuántos segundos conviene volver a preguntar: lo que dure el pulso (5 s) si alguien mira y hay una bolsa
        abierta; si no, lo que diga la fuente (60 s en pre o post, hasta 5 min con todo cerrado). Mientras falten
        precios que todavía no llegan nunca, 2 s (lo que solo se refresca no cuenta: el pulso ya lo mantiene)."""
        ahora = self._ahora()
        with self._lock:
            if self._pulso_en_marcha(ahora) and not any(t not in self._bueno for t in self._cola):
                return max(1, int(math.ceil(self._intervalo - 1e-9)))
        if self.pendientes():
            return 2
        p = self.precios
        with self._lock:
            # si alguien mira, cuentan sus bolsas (el dólar cotiza casi siempre: no debe marcar el ritmo de la noche)
            princ = self._seguidos[0] if ahora - self._mirando <= MIRANDO else ()
            ult = [self._ult[t][1] for t in princ if t in self._ult] or [u[1] for u in self._ult.values()]
        if hasattr(p, "siguiente") and ult:
            try:
                return int(p.siguiente(ult))
            except Exception:  # noqa: BLE001
                pass
        return 60


# ====================================================================== rendimiento por periodo
def _restar_meses(d, n):
    total = d.year * 12 + (d.month - 1) - n
    a, m = divmod(total, 12)
    m += 1
    ultimo = (datetime.date(a + (m == 12), (m % 12) + 1, 1) - datetime.timedelta(days=1)).day
    return datetime.date(a, m, min(d.day, ultimo))


def fecha_periodo(periodo, hoy=None):
    """La fecha contra la que se compara el precio de hoy en cada periodo (None para 1D: es el cierre anterior)."""
    hoy = hoy or _hoy()
    if periodo == "1S":
        return hoy - datetime.timedelta(days=7)
    if periodo == "YTD":
        return datetime.date(hoy.year - 1, 12, 31)
    meses = {"1M": 1, "3M": 3, "6M": 6, "1A": 12, "3A": 36, "5A": 60, "10A": 120}.get(periodo)
    return _restar_meses(hoy, meses) if meses else None


def rendimientos(vivo, ticker, precio, previo=None, periodos=PERIODOS, hoy=None):
    """{periodo: % de cambio del precio} con la historia en memoria. Lo que no se puede calcular va en None.
    1D usa el cierre anterior que da la cotización; hasta 1 año, cierres diarios; de 3 años en adelante, el
    cierre del fin de mes más cercano (puede diferir unos días). No incluye dividendos."""
    hoy = hoy or _hoy()
    out = {}
    for p in periodos:
        ref = None
        if ok(precio) and precio > 0:
            if p == "1D":
                if ok(previo) and previo > 0:
                    ref = previo
                else:
                    d = vivo.serie(ticker, "d")
                    if d and d[0]:
                        i = bisect.bisect_left(d[0], hoy.isoformat()) - 1
                        if i >= 0 and (hoy - datetime.date.fromisoformat(d[0][i])).days <= 5:
                            ref = d[1][i]
            else:
                f = fecha_periodo(p, hoy)
                c = vivo.cierre(ticker, f) if f else None
                ref = c[0] if c else None
        out[p] = round((precio / ref - 1) * 100, 2) if ref else None
    return out


def maximo_52(vivo, ticker, precio, hoy=None):
    """Qué tan lejos está el precio de su cierre más alto de las últimas 52 semanas, en % (0 = está en el máximo)."""
    d = vivo.serie(ticker, "d")
    if not d or not d[0] or not ok(precio) or precio <= 0:
        return None
    hoy = hoy or _hoy()
    desde = (hoy - datetime.timedelta(days=365)).isoformat()
    i = bisect.bisect_left(d[0], desde)
    if i >= len(d[0]) or d[0][i] > (hoy - datetime.timedelta(days=330)).isoformat():
        return None        # la historia no cubre el año completo
    return round((precio / max(max(d[1][i:]), precio) - 1) * 100, 2)


# ====================================================================== perfil de la empresa
def pais_de(ticker, moneda_estados, codigo=None):
    """(país, cómo se supo). Es una deducción, no un dato de la fuente: la persona puede corregirlo."""
    if codigo and PAIS_CODIGO.get(str(codigo).upper()):
        return PAIS_CODIGO[str(codigo).upper()], "lo que registraste en tu cartera"
    suf = VAL.sufijo(ticker)
    if suf:
        p = PAIS_BOLSA.get(suf)
        return (p, "la bolsa donde cotiza") if p else (None, "")
    m = str(moneda_estados or "").upper()
    if m in PAIS_MONEDA:
        return PAIS_MONEDA[m], ("cotiza en EE. UU. y reporta en dólares" if m == "USD" else "la moneda de sus estados (cotiza en EE. UU.)")
    return None, ""


def perfil_de_fuente(precios, ticker):
    """Industria y sector según el buscador de Yahoo Finance (sin llave). {industria, sector, industria_en, sector_en}
    o None si la fuente no lo trae. Lanza la excepción de red de la fuente si no hubo conexión."""
    if precios is None or not hasattr(precios, "_get"):
        return None
    t = str(ticker or "").strip().upper()
    raw = precios._get(YAHOO_BUSCAR % (urllib.parse.quote(t, safe=""), 6))
    try:
        lista = json.loads(raw.decode("utf-8")).get("quotes") or []
    except (ValueError, AttributeError):
        return None
    for x in lista:
        if isinstance(x, dict) and str(x.get("symbol") or "").upper() == t:
            ind, sec = x.get("industry") or x.get("industryDisp"), x.get("sector") or x.get("sectorDisp")
            if not ind and not sec:
                return None
            return {"industria": INDUSTRIAS.get(ind, ind) if ind else None, "sector": SECTORES.get(sec, sec) if sec else None,
                    "industria_en": ind or None, "sector_en": sec or None}
    return None


CAMPOS_PERFIL = ("industria", "sector", "pais", "cap_usd")


def manuales(pe):
    m = (pe or {}).get("manual")
    if m is True:
        return set(CAMPOS_PERFIL)
    return {x for x in m if x in CAMPOS_PERFIL} if isinstance(m, list) else set()


def fusionar_perfil(viejo, nuevo, fuente, hoy=None):
    """Perfil que se guarda: lo corregido a mano se respeta SIEMPRE, y un dato que ya se tenía no se borra con un vacío."""
    viejo = viejo if isinstance(viejo, dict) else {}
    man = manuales(viejo)
    out = {k: viejo.get(k) for k in CAMPOS_PERFIL}
    for k in CAMPOS_PERFIL:
        if k not in man and (nuevo or {}).get(k) is not None:
            out[k] = nuevo[k]
    out.update({"fuente": fuente, "fecha": (hoy or _hoy()).isoformat(), "manual": sorted(man)})
    for k in ("industria_en", "sector_en"):
        if (nuevo or {}).get(k):
            out[k] = nuevo[k]
        elif viejo.get(k):
            out[k] = viejo[k]
    return out


def corregir_perfil(bib, ident, cambios):
    """La persona corrige el perfil de una empresa. Un campo en None vuelve al modo automático."""
    if not isinstance(cambios, dict) or not any(k in cambios for k in CAMPOS_PERFIL):
        raise CAR.ErrorCartera("Dime qué corregir: industria, sector, pais o cap_usd.")
    ent, a = bib.leer(ident, solo_id=True)
    pe = dict(a.get("perfilEmpresa") if isinstance(a.get("perfilEmpresa"), dict) else {})
    man = manuales(pe)
    for k in CAMPOS_PERFIL:
        if k not in cambios:
            continue
        v = cambios[k]
        if v is None or v == "":
            man.discard(k)
            continue
        if k == "cap_usd":
            if not ok(v) or v <= 0:
                raise CAR.ErrorCartera("La capitalización debe ser un número mayor que cero (en dólares).")
            pe[k] = float(v)
        else:
            pe[k] = str(v).strip()[:80]
        man.add(k)
    pe["manual"] = sorted(man)
    pe.setdefault("fuente", "a mano")
    pe.setdefault("fecha", _hoy().isoformat())
    a["perfilEmpresa"] = pe
    bib.guardar(a, id_url=ent["id"], tocar=False, sello=str(ent.get("mtime") or ""))
    return pe


# ====================================================================== el mapa
class Mapa:
    """Una fila por análisis. Guarda en memoria lo que no cambia mientras el archivo del análisis no cambie."""

    def __init__(self, bib, cart, vivo):
        self.bib, self.cart, self.vivo = bib, cart, vivo
        self._lock = threading.RLock()
        self._an = {}            # id → (mtime, datos fijos)
        self._perfil_falla = {}  # id → cuándo falló (para no insistir)
        self._idx = None         # [(id, ticker, símbolo con que cotiza)] de la última vuelta (para /api/mapa/precios)
        self._acomp = ()         # tipos de cambio que usó esa vuelta (van en el pulso)

    # ---------- lo que sale del archivo del análisis (se calcula una vez por versión del archivo)
    def _fijos(self, ent):
        with self._lock:
            c = self._an.get(ent["id"])
            if c and c[0] == ent.get("mtime"):
                return c[1]
        with open(ent["ruta"], encoding="utf-8-sig") as f:      # directo del archivo: bib.leer() vuelve a recorrer toda la biblioteca
            e = json.load(f)
        ctx = VAL.contexto(e)
        cot_t = ctx.get("ticker") or ""
        # historia guardada en el análisis: sirve de arranque si es del mismo símbolo y moneda
        if cot_t and VAL._mismo(e.get("preciosMeta"), ctx):
            self.vivo.sembrar(cot_t, diarios=e.get("precios"))
        if cot_t and VAL._mismo(e.get("preciosMesMeta"), ctx):
            self.vivo.sembrar(cot_t, mensuales=e.get("preciosMes"))
        slim = {k: v for k, v in e.items() if k not in PESADAS}
        anios, c = VAL.base(slim)
        n = len(anios)
        ult = lambda k: c[k][-1] if n else None
        ant = lambda k: c[k][-2] if n > 1 else None
        pct = lambda x: round(x * 100, 1) if ok(x) else None
        fcf, fcf0 = ult("fcf"), ant("fcf")
        dv = ult("div")
        # calificación: promedio de las áreas calificadas (histórico × su peso + industria × su peso), como en la app
        pesos = e.get("pesos") if isinstance(e.get("pesos"), dict) else {}
        ph, pi = pesos.get("hist", 0.55), pesos.get("ind", 0.45)
        notas = [k["hist"] * ph + k["ind"] * pi for k in (e.get("calif") or {}).values()
                 if isinstance(k, dict) and ok(k.get("hist")) and ok(k.get("ind"))] if ok(ph) and ok(pi) else []
        try:
            acc = VAL.mercado(slim, 1.0)["acciones"][-1] if n else None     # acciones en la base de hoy (con splits)
        except Exception:  # noqa: BLE001
            acc = ult("shares")
        tesis = e.get("tesis")
        res = e.get("resumen") if isinstance(e.get("resumen"), dict) else {}
        guardado = res.get("precio") if ok(res.get("precio")) and res["precio"] > 0 and (res.get("tickerCotizacion") or cot_t) == cot_t else None
        d = {"e": slim, "cotiza": cot_t, "moneda_estados": ctx.get("monedaEstados") or "", "moneda": ctx.get("moneda") or e.get("moneda") or "",
             "tuya": CAR.valuada_por_ti(e), "val": {}, "precio_guardado": guardado, "esc": e.get("escala") or 1,
             "ult": {k: ult(k) for k in ("ni", "rev", "eq", "fcf")}, "acc": acc,
             "m": {"roe": pct(VAL.div(ult("ni"), ult("eq"))), "crec": pct(VAL.cagr(c["rev"], 1)) if n > 1 else None,
                   "margen": pct(VAL.div(ult("ni"), ult("rev"))),
                   "deuda": round(VAL.div(ult("tl"), ult("eq")), 2) if ok(VAL.div(ult("tl"), ult("eq"))) else None,
                   "fcf_pos": (fcf > 0) if ok(fcf) else None, "fcf_crece": (fcf > fcf0) if ok(fcf) and ok(fcf0) else None,
                   "dividendo": bool(dv) if ok(dv) else None, "calif": round(sum(notas) / len(notas), 1) if notas else None},
             "anio": anios[-1] if n else None,
             "tesis": (str(tesis.get("estado") or "borrador") if isinstance(tesis, dict) else "sin"),
             "perfil": e.get("perfilEmpresa") if isinstance(e.get("perfilEmpresa"), dict) else None}
        with self._lock:
            self._an[ent["id"]] = (ent.get("mtime"), d)
        return d

    def _valuar(self, d, fxq, q):
        """(valor, compra, aviso) en la moneda en que cotiza. No depende del precio: se guarda por tipo de cambio."""
        k = (fxq, (q or {}).get("moneda"), (q or {}).get("ticker"))
        if k not in d["val"]:
            try:
                V, _, aviso = VAL.valorar(d["e"], fxq, q or None)
            except Exception:  # noqa: BLE001
                V, aviso = None, "No pude calcular la valuación."
            if len(d["val"]) > 8:
                d["val"].clear()
            d["val"][k] = ((V or {}).get("iv"), (V or {}).get("sm"), aviso or "", bool(V))
        return d["val"][k]

    # ---------- perfil (segundo plano, una vez al mes)
    def _toca_perfil(self, ent, d, hoy):
        pe = d["perfil"] or {}
        if time.time() - self._perfil_falla.get(ent["id"], 0) < 900:
            return False
        try:
            edad = (hoy - datetime.date.fromisoformat(str(pe.get("fecha"))[:10])).days
        except ValueError:
            edad = None
        return edad is None or edad >= DIAS_PERFIL

    def _actualizar_perfil(self, ident, cap_usd):
        """Pide industria y sector a la fuente y guarda el perfil en el análisis (sin pisar lo corregido a mano)."""
        try:
            ent, a = self.bib.leer(ident, solo_id=True)
            ctx = VAL.contexto(a)
            t = ctx.get("ticker") or a.get("ticker") or ""
            sim = str((self.vivo.cot(t) or {}).get("ticker_usado") or t)      # el símbolo con el que la fuente la conoce
            try:
                nuevo = perfil_de_fuente(self.vivo.precios, sim) or {}
                fuente = "Yahoo Finance (industria y sector)" if nuevo else "sin datos de industria en Yahoo Finance"
            except Exception as e:  # noqa: BLE001
                if type(e).__name__ != "_SinDatos":
                    self._perfil_falla[ident] = time.time()   # sin red: se reintenta en 15 min y no se guarda nada
                    return
                nuevo, fuente = {}, "sin datos de industria en Yahoo Finance"
            cod = None
            try:
                cod = ((self.cart.leer().get("valores") or {}).get(str(a.get("ticker") or "").upper()) or {}).get("pais")
            except Exception:  # noqa: BLE001
                pass
            pais, como = pais_de(sim, ctx.get("monedaEstados"), cod)
            if pais:
                nuevo["pais"] = pais
                fuente += " · país por %s" % como
            if ok(cap_usd) and cap_usd > 0:
                nuevo["cap_usd"] = round(cap_usd)
                fuente += " · tamaño = acciones × precio, en dólares"
            pe = fusionar_perfil(a.get("perfilEmpresa"), nuevo, fuente)
            a["perfilEmpresa"] = pe
            self.bib.guardar(a, id_url=ent["id"], tocar=False, sello=str(ent.get("mtime") or ""))
        except Exception:  # noqa: BLE001 — si el análisis cambió mientras tanto (o no se pudo), se intenta en la siguiente
            self._perfil_falla[ident] = time.time()

    def sectores(self):
        """{ticker: sector} con el perfil guardado de cada análisis (para repartir el patrimonio por sector)."""
        out = {}
        for ent in self.bib.escanear()[1]:
            try:
                d = self._fijos(ent)
            except Exception:  # noqa: BLE001
                continue
            s = (d["perfil"] or {}).get("sector")
            if s:
                for t in (d["cotiza"], str(ent.get("ticker") or "").upper()):
                    if t:
                        out.setdefault(t, s)
        return out

    # ---------- filas
    def filas(self, periodos=None, hoy=None, perfiles=True):
        hoy = hoy or _hoy()
        per = [p for p in PERIODOS if p in {str(x).strip().upper() for x in (periodos or PERIODOS)}] or list(PERIODOS)
        c = self.cart.leer()
        local = CAR.moneda_local(c)
        margen = c["ajustes"]["margen_venta"]
        tengo, donde = {}, {}
        for p in CAR.resumen(c)["posiciones"]:
            tengo[p["ticker"]] = tengo.get(p["ticker"], 0.0) + p["acciones"]
            donde.setdefault(p["ticker"], []).append(p["cuenta"])
        ents = sorted(self.bib.escanear()[1], key=lambda e: (e["carpeta"].lower(), (e.get("ticker") or e.get("nombre") or "").lower(), e["id"]))
        v = self.vivo
        base, pedir, pistas, fxs, hist = [], [], {}, set(), []
        for ent in ents:
            try:
                d = self._fijos(ent)
            except Exception:  # noqa: BLE001 — un análisis dañado no tumba el mapa
                continue
            base.append((ent, d))
            if d["cotiza"]:
                pedir.append(d["cotiza"])
                pistas[d["cotiza"]] = {"nombre": ent.get("nombre") or "", "moneda": d["moneda_estados"]}
        v.pedir(pedir, pistas)
        filas = []
        for ent, d in base:
            q = v.cot(d["cotiza"]) if d["cotiza"] else None
            try:
                ctx = VAL.contexto(d["e"], q)
            except Exception:  # noqa: BLE001
                ctx = {}
            tfx = ctx.get("tickerFX") or ""
            if tfx:
                fxs.add(tfx)
            fxq = (v.cot(tfx) or {}).get("precio") if tfx else None
            iv, sm, aviso, con_datos = self._valuar(d, fxq, q)
            # la historia se pide con el símbolo que de verdad cotiza (KOFUBL → KOFUBL.MX), cuando ya se conoce
            sim = str((q or {}).get("ticker_usado") or d["cotiza"]).upper()
            if sim and q:
                hist.append(sim)
            if not (v.serie(sim, "d") or v.serie(sim, "m")):
                sim = d["cotiza"]
            tuya = bool(d["tuya"])
            if not tuya:
                iv = sm = None
            p = q["precio"] if q and ok(q.get("precio")) and q["precio"] > 0 else None
            guardado = False
            if p is None and d["precio_guardado"]:
                p, guardado = d["precio_guardado"], True
            moneda = (q or {}).get("moneda") or ctx.get("moneda") or d["moneda"]
            manual = (c["objetivos"].get(ent["id"]) or {}).get("venta")
            venta = (manual if ok(manual) else (iv * (1 + margen) if ok(iv) and iv > 0 else None)) if tuya else None
            t = tengo.get(d["cotiza"], 0.0) or tengo.get(ent.get("ticker") or "", 0.0)
            ctas = donde.get(d["cotiza"]) or donde.get(ent.get("ticker") or "") or []
            if not tuya or not ok(iv):
                est = "sin_valuar"
            elif iv <= 0:
                est = "revisar"
            elif p is None:
                est = "sin_precio"
            elif ok(sm) and sm > 0 and p <= sm:
                est = "compra"
            elif t > 0 and ok(venta) and venta > 0 and p >= venta:
                est = "venta"
            elif ok(sm) and sm > 0 and (p / sm - 1) * 100 <= CASI:
                est = "casi"
            else:
                est = "todavia_no"
            dist = round((p / sm - 1) * 100, 1) if tuya and p and ok(sm) and sm > 0 else None
            pot = round((iv / p - 1) * 100, 1) if tuya and p and ok(iv) and iv > 0 else None
            # tamaño y razones de mercado: mismas definiciones que la pestaña Mercado de la app («Hoy»)
            cap = cap_usd = pe_ = pfcf = None
            if p and ok(d["acc"]) and ctx:
                try:
                    _, tasa, _ = VAL.conversion(dict(d["e"], sel=dict(d["e"].get("sel") or {}, tipo="Shares")), ctx, fxq)
                except Exception:  # noqa: BLE001
                    tasa = None
                if ok(tasa):
                    cap = p * tasa / ctx["ratio"] * d["acc"] / d["esc"]           # en moneda y escala de los estados
                    pos = lambda x: x if ok(x) and x > 0 else None
                    pe_, pfcf = VAL.div(cap, pos(d["ult"]["ni"])), VAL.div(cap, pos(d["ult"]["fcf"]))
                    a_usd = v.fx(ctx.get("monedaEstados") or d["moneda_estados"], "USD")
                    if ok(a_usd):
                        cap_usd = cap * d["esc"] * a_usd
            fxs.add(VAL.par_fx(d["moneda_estados"], "USD")[0] if d["moneda_estados"] and d["moneda_estados"] != "USD" else "")
            pe = d["perfil"] or {}
            man = manuales(pe)
            if "cap_usd" in man or cap_usd is None:
                cap_usd = pe.get("cap_usd") if ok(pe.get("cap_usd")) else cap_usd
            a_local = v.fx(moneda, local) if t > 0 else None
            if t > 0 and moneda and moneda != local:
                fxs.add(VAL.par_fx(moneda, local)[0])
            m = dict(d["m"])
            m.update({"pe": round(pe_, 1) if ok(pe_) else None, "pfcf": round(pfcf, 1) if ok(pfcf) else None,
                      "max52": maximo_52(v, sim, p, hoy) if not guardado else None})
            filas.append({"id": ent["id"], "ticker": ent.get("ticker") or "", "cotiza": d["cotiza"], "nombre": ent.get("nombre") or "",
                          "carpeta": ent.get("carpeta") or "", "industria": pe.get("industria"), "sector": pe.get("sector"), "pais": pe.get("pais"),
                          "moneda": moneda, "cap_usd": cap_usd, "precio": p, "precio_guardado": guardado,
                          "mercado": (q or {}).get("estado_mercado"), "fresco": bool((q or {}).get("fresco")) and not guardado,
                          "hora": (q or {}).get("hora") or "", "tuya": tuya, "valor": iv, "compra": sm, "venta": venta, "venta_manual": bool(tuya and ok(manual)),
                          "dist": dist, "potencial": pot, "estado": est, "tengo": t,
                          "posicion_local": round(t * p * a_local, 2) if t > 0 and p and ok(a_local) else None, "cuentas": ctas,
                          "perf": rendimientos(v, sim, None if guardado else p, (q or {}).get("previo"), per, hoy),
                          "m": m, "tesis": d["tesis"], "aviso": aviso if tuya else "", "con_datos": con_datos, "anio": d["anio"],
                          "perfil_manual": sorted(man), "actualizado": ent.get("actualizado")})
            if perfiles and d["cotiza"] and self._toca_perfil(ent, d, hoy) and (p is not None or v.error(d["cotiza"])):
                v.encargar(("perfil", ent["id"]), (lambda i=ent["id"], cu=cap_usd: self._actualizar_perfil(i, cu)))
        v.pedir([x for x in fxs if x])
        v.pedir_historia(hist)
        acomp = tuple(sorted(x for x in fxs if x))
        with self._lock:
            self._idx = [(ent["id"], ent.get("ticker") or "", d["cotiza"]) for ent, d in base if d["cotiza"]]
            self._acomp = acomp
        v.mirar(pedir, acomp)           # alguien mira el mapa: con una bolsa abierta, el pulso lo mantiene al día
        # el mapa completo sigue a su ritmo de siempre (≥ 15 s); lo de cada pocos segundos va por /api/mapa/precios
        sig = 2 if v.pendientes() else max(15, v.siguiente())
        return {"hora": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"), "siguiente": sig,
                "pendientes": v.pendientes(), "periodos": per, "filas": filas, "moneda_local": local, "margen_venta": margen, "casi_pct": CASI}

    # ---------- lo ligero: solo precios (GET /api/mapa/precios)
    def cotizadas(self):
        """([(id, ticker, símbolo con que cotiza)], tipos de cambio) de la última vuelta del mapa. Si todavía no hubo
        vuelta, se arma una vez con lo fijo de cada análisis (sin valuar nada)."""
        with self._lock:
            if self._idx is not None:
                return list(self._idx), tuple(self._acomp)
        idx = []
        for ent in self.bib.escanear()[1]:
            try:
                d = self._fijos(ent)
            except Exception:  # noqa: BLE001
                continue
            if d["cotiza"]:
                idx.append((ent["id"], ent.get("ticker") or "", d["cotiza"]))
        with self._lock:
            if self._idx is None:
                self._idx = idx
            return list(self._idx), tuple(self._acomp)

    def precios_vivos(self, desde=None):
        """Lo mínimo para mover el mapa entre una vuelta y otra: {hora (epoch ms), siguiente, mercado, precios: {id:
        {ticker, precio, perf1D, hora, retraso_min}}, simulado, pulso}. Con `desde` (la `hora` de la respuesta anterior)
        solo lo que cambió desde entonces. Cuesta milisegundos: no valúa, no lee archivos ni calcula históricos (eso
        sigue en filas()). `perf1D` es contra el cierre anterior, como en el mapa; `retraso_min`, cuántos minutos tiene
        el precio con la bolsa abierta si pasan de 10 (bolsas con datos diferidos), si no 0."""
        v = self.vivo
        ahora = v._ahora()
        hora = int(ahora * 1000)    # se toma ANTES de leer: lo que cambie mientras tanto también sale en la siguiente
        idx, acomp = self.cotizadas()
        simbolos = list(dict.fromkeys(c for _, _, c in idx))
        v.mirar(simbolos, acomp)
        v.pedir(simbolos + list(acomp))
        precios, estados = {}, []
        for ident, ticker, cot in idx:
            q, cuando = v.cot_viva(cot)
            if not q or not ok(q.get("precio")) or q["precio"] <= 0:
                continue
            estados.append(q.get("estado_mercado"))
            if desde is not None and (cuando is None or cuando < desde):
                continue
            sim = str(q.get("ticker_usado") or cot).upper()
            p = q["precio"]
            precios[ident] = {"ticker": ticker or cot, "precio": p,
                              "perf1D": rendimientos(v, sim, p, q.get("previo"), ("1D",))["1D"],
                              "hora": q.get("hora") or "", "retraso_min": retraso_min(q, ahora)}
        return {"hora": hora, "siguiente": v.siguiente(), "mercado": mercado_junto(estados), "precios": precios,
                "simulado": bool(v.simulado), "pulso": v.estado_pulso()}


def retraso_min(q, ahora=None):
    """Con la bolsa abierta, los minutos que tiene el precio si pasan de 10 (bolsas con datos diferidos, p. ej. la BMV
    en Yahoo); si no, 0. Sirve para decir la verdad en la pantalla («precio de hace 20 min»)."""
    if not isinstance(q, dict) or q.get("estado_mercado") != "abierto":
        return 0
    ts = q.get("hora_ts")
    if not ok(ts):
        try:
            ts = datetime.datetime.fromisoformat(str(q.get("hora"))).timestamp()
        except (ValueError, TypeError, OverflowError):
            return 0
    m = ((time.time() if ahora is None else ahora) - ts) / 60.0
    return int(round(m)) if m > 10 else 0


def mercado_junto(estados):
    """«abierto», «pre», «post» o «cerrado» si todas las bolsas están igual; «mixto» si no; None si no se sabe."""
    vistos = {e for e in estados if e}
    if not vistos:
        return None
    return vistos.pop() if len(vistos) == 1 else "mixto"
