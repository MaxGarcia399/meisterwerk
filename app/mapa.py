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
import datetime
import json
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

    # ---------- cotizaciones
    def _ttl(self, q):
        if not isinstance(q, dict) or "error" in q:
            return 600 if isinstance(q, dict) and not q.get("red") else 90
        m = _mw()
        try:
            return m.ttl_precio(q) if m is not None else 60
        except Exception:  # noqa: BLE001
            return 60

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
        ahora = time.time()
        with self._lock:
            for t in tickers:
                t = str(t or "").strip().upper()
                if not t:
                    continue
                p = (pistas or {}).get(t)
                if isinstance(p, dict) and (p.get("nombre") or p.get("moneda")):
                    self._pistas[t] = {"nombre": p.get("nombre") or None, "moneda": p.get("moneda") or None}
                u = self._ult.get(t)
                if (u is None or ahora - u[0] >= self._ttl(u[1])) and t not in self._cola:
                    self._cola.append(t)
        self._arrancar()

    def poner(self, ticker, q):
        """Guarda una cotización ya obtenida (la usa el propio hilo y las pruebas)."""
        t = str(ticker).upper()
        with self._lock:
            self._ult[t] = (time.time(), q if isinstance(q, dict) else {"error": "sin respuesta"})
            if isinstance(q, dict) and "error" not in q and ok(q.get("precio")) and q["precio"] > 0:
                self._bueno[t] = (time.time(), q)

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
        """En cuántos segundos conviene volver a preguntar."""
        if self.pendientes():
            return 2
        p = self.precios
        with self._lock:
            ult = [u[1] for u in self._ult.values()]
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
        return {"hora": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"), "siguiente": v.siguiente(),
                "pendientes": v.pendientes(), "periodos": per, "filas": filas, "moneda_local": local, "margen_venta": margen, "casi_pct": CASI}
