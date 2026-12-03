# -*- coding: utf-8 -*-
"""Meisterwerk · perfiles: varias bibliotecas completas en una instalación, y compartirlas con un archivo.

Un perfil = TODO lo suyo: sus empresas (análisis, versiones, documentos de la Tesis), sus cuentas, operaciones,
efectivo, datos fiscales, documentos, planes, avisos de precio y vistas del mapa. Nada se comparte entre perfiles:
al crear uno se elige qué se COPIA de otro (empresas, cuentas, configuración) y de ahí cada quien sigue por su lado.

Dónde vive cada cosa (contrato: src/CONTRATO_perfiles_v1.md):
  <biblioteca>/                               el perfil de siempre («Personal», id `personal`): la biblioteca tal como
                                              estaba. NO se mueve ni se reescribe: un programa anterior la abre igual.
  <biblioteca>/.config.json                   lo que es de la instalación y no de un perfil (color, contacto de la SEC)
  <biblioteca>/.perfiles/perfiles.json        la lista de perfiles, cuál está activo y la papelera (+ .bak)
  <biblioteca>/.perfiles/<id>/                la biblioteca COMPLETA de cada perfil nuevo: sus carpetas de análisis,
                                              cartera.mwc.json, .versiones/, .documentos/, .papelera/, .screener.json
  <biblioteca>/.perfiles/<id>/perfil.json     copia de sus datos (para reconstruir la lista si se daña)
  <biblioteca>/.perfiles/<id>/extras.json     avisos de precio y vistas del mapa de ese perfil (también `personal`)
  <biblioteca>/.perfiles/<id>/.config.json    sus tableros y lo que recuerda del comparativo de cada carpeta (los de
                                              «Personal», en <biblioteca>/.config.json; ver mw.py, comparativo v1)
  <biblioteca>/.perfiles/.deshacer/           lo necesario para deshacer la última importación

Cambiar de perfil = cambiar la biblioteca con la que trabaja el servidor. Cada petición ve el servidor «desde su
perfil» (`Vista`): su biblioteca, su cartera y sus memorias. Así las rutas, el mapa, la Tesis y los hilos de precios
quedan separados por construcción, sin tocar su código. La carpeta .perfiles empieza con punto: la lista de análisis
de «Personal» no la mira.

Mientras no exista perfiles.json hay un solo perfil, «Personal», y nada se escribe: no hay migración que pueda fallar.
Borrar un perfil solo lo marca (papelera): sus archivos no se tocan. Solo biblioteca estándar.
"""
import datetime
import hashlib
import json
import os
import re
import shutil
import sys
import threading
import time

import cartera as CAR

FORMATO = 1                          # versión del archivo .mwperfil.json y de perfiles.json
TIPO_ARCHIVO = "meisterwerk-perfil"
EXT_ARCHIVO = ".mwperfil.json"
DIR = ".perfiles"
INDICE = "perfiles.json"
RAIZ_ID = "personal"                 # el perfil cuya cartera es <biblioteca>/cartera.mwc.json
TIPOS = {"real": "Cuentas reales", "practica": "Práctica"}
MAX_ARCHIVO = 48 * 1024 * 1024       # tope del archivo que se importa
MAX_PERFILES = 40
MAX_ANALISIS = 400
MAX_OPERACIONES = 50000
MAX_CUENTAS = 60
MAX_AVISOS = 500
MAX_VISTAS = 40
MAX_TENENCIAS = 5000
RE_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
RE_ORIGEN = re.compile(r"^[a-f0-9]{16,64}$")
RE_COLOR = re.compile(r"^#[0-9A-Fa-f]{6}$")
RE_TICKER = re.compile(r"^[A-Z0-9^][A-Z0-9.\-=^]{0,19}$")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_LOCKS = {}
_LOCKS_LOCK = threading.Lock()


class ErrorPerfil(CAR.ErrorCartera):
    """Algo del perfil o del archivo no es válido. El mensaje se le muestra a la persona."""

    def __init__(self, mensaje, status=400):
        Exception.__init__(self, mensaje)
        self.mensaje = mensaje
        self.status = status


def _ahora():
    return datetime.datetime.now().strftime("%Y-%m-%dT%H:%M:%S")


def _texto(x, largo):
    return _CONTROL.sub(" ", str(x if x is not None else "")).strip()[:largo]


def iniciales_de(nombre):
    """«Personal» → PE · «Cuenta de práctica» → CP."""
    pal = [w for w in re.split(r"[^0-9A-Za-zÁÉÍÓÚÜÑáéíóúüñ]+", str(nombre or "")) if w]
    largas = [w for w in pal if len(w) > 2] or pal
    if not largas:
        return "··"
    if len(largas) == 1:
        return largas[0][:2].upper()
    return (largas[0][0] + largas[1][0]).upper()


def _escribir(ruta, datos):
    """Escritura atómica: archivo temporal en la misma carpeta, fsync y reemplazo."""
    d = os.path.dirname(os.path.abspath(ruta))
    os.makedirs(d, exist_ok=True)
    tmp = os.path.join(d, ".mw-%s-%s.tmp" % (os.getpid(), os.urandom(4).hex()))
    try:
        with open(tmp, "wb") as f:
            f.write(datos)
            f.flush()
            os.fsync(f.fileno())
        for i in range(20):
            try:
                os.replace(tmp, ruta)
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


def _json(obj):
    return json.dumps(obj, ensure_ascii=False, indent=1, allow_nan=False).encode("utf-8")


def _leer(ruta, defecto=None):
    try:
        with open(ruta, "rb") as f:
            return json.loads(f.read().decode("utf-8-sig"), parse_constant=lambda c: None)
    except (OSError, ValueError):
        return defecto


def _app(Clase):
    """El módulo del programa (mw.py) al que pertenece la Biblioteca `Clase`: ahí viven las reglas de los tableros y
    comparativos (comparativo v1). None si no se sabe: entonces eso no se copia ni viaja, y lo demás sigue igual."""
    for k in getattr(Clase, "__mro__", ()):
        m = sys.modules.get(getattr(k, "__module__", None) or "")
        if m is not None and hasattr(m, "config_comparativo"):
            return m
    return None


def raiz_instalacion(ruta):
    """La biblioteca de la instalación a la que pertenece una carpeta: si es la de un perfil (…/.perfiles/<id>), la de arriba."""
    r = os.path.abspath(str(ruta))
    papa = os.path.dirname(r)
    return os.path.dirname(papa) if os.path.basename(papa) == DIR else r


# Lo que es del programa entero y no de un perfil: se lee y se escribe en el servidor de verdad.
_DEL_SERVIDOR = ("precios", "sec", "fuentes", "html", "verbose", "ultimo_uso", "perfiles", "token")  # --- seguridad v1


class Vista:
    """El servidor visto desde UN perfil. Lo que el código guarda «en el servidor» (la biblioteca, la cartera, las
    memorias del mapa…) queda guardado aparte para cada perfil; lo que es del programa (precios, SEC, apagar) es común."""

    def __init__(self, real, propio):
        object.__setattr__(self, "_real", real)
        object.__setattr__(self, "_propio", propio)

    def __getattr__(self, k):
        propio = object.__getattribute__(self, "_propio")
        if k in propio:
            return propio[k]
        real = object.__getattribute__(self, "_real")
        if k in _DEL_SERVIDOR or hasattr(type(real), k) or k in ("socket", "server_address", "RequestHandlerClass"):
            return getattr(real, k)
        raise AttributeError(k)            # algo de otro perfil nunca se ve desde aquí

    def __setattr__(self, k, v):
        if k in _DEL_SERVIDOR:
            setattr(object.__getattribute__(self, "_real"), k, v)
        else:
            object.__getattribute__(self, "_propio")[k] = v


# ====================================================================== la lista de perfiles
def _meta(m, vistos=None):
    """Los datos de un perfil ya revisados, o None si no sirven."""
    if not isinstance(m, dict):
        return None
    i = m.get("id")
    if not isinstance(i, str) or not RE_ID.match(i) or (vistos is not None and i in vistos):
        return None
    nombre = _texto(m.get("nombre"), 40) or ("Personal" if i == RAIZ_ID else "Perfil")
    color = m.get("color") if isinstance(m.get("color"), str) and RE_COLOR.match(m["color"]) else None
    ini = _texto(m.get("iniciales"), 3).upper() or iniciales_de(nombre)
    origen = m.get("origen") if isinstance(m.get("origen"), str) and RE_ORIGEN.match(m["origen"]) else None
    out = {"id": i, "nombre": nombre, "color": color.upper() if color else None, "iniciales": ini,
           "tipo": m.get("tipo") if m.get("tipo") in TIPOS else "real", "origen": origen,
           "creado": _texto(m.get("creado"), 19) or None, "borrado": _texto(m.get("borrado"), 19) or None}
    if isinstance(m.get("importado"), dict):
        out["importado"] = {"fecha": _texto(m["importado"].get("fecha"), 19), "archivo": _texto(m["importado"].get("archivo"), 19)}
    return out


def _personal():
    return {"id": RAIZ_ID, "nombre": "Personal", "color": None, "iniciales": "PE", "tipo": "real", "origen": None, "creado": None, "borrado": None}


class Perfiles:
    """Los perfiles de UNA biblioteca. Se puede crear cuantas veces haga falta: todo se lee del disco."""

    def __init__(self, raiz):
        self.raiz = os.path.abspath(str(raiz))
        self.dir = os.path.join(self.raiz, DIR)
        self.ruta = os.path.join(self.dir, INDICE)
        with _LOCKS_LOCK:                      # un candado por biblioteca, compartido entre todas las instancias del proceso
            self._lock = _LOCKS.setdefault(os.path.normcase(self.raiz), threading.RLock())
        self._carteras = {}
        self._bibs = {}                        # id → Biblioteca de ese perfil
        self._vistas = {}                      # id → lo que el servidor guarda para ese perfil
        self._cache = None                     # ((mtime, tamaño), índice)
        self.recuperado = False

    # ---------- índice
    def _huella(self):
        try:
            st = os.stat(self.ruta)
            return (st.st_mtime_ns, st.st_size)
        except OSError:
            return None

    def _normal(self, d):
        if not isinstance(d, dict) or not isinstance(d.get("perfiles"), list):
            return None
        vistos, lista = set(), []
        for m in d["perfiles"][:MAX_PERFILES * 4]:
            x = _meta(m, vistos)
            if x:
                vistos.add(x["id"])
                lista.append(x)
        if RAIZ_ID not in vistos:              # el perfil de siempre existe siempre (su cartera es la de la biblioteca)
            lista.insert(0, _personal())
        vivos = [p for p in lista if not p["borrado"]]
        if not vivos:                          # nunca se queda sin perfiles
            lista[0]["borrado"] = None
            vivos = [lista[0]]
        activo = d.get("activo") if d.get("activo") in {p["id"] for p in vivos} else vivos[0]["id"]
        out = {"formato": FORMATO, "activo": activo, "perfiles": lista}
        if isinstance(d.get("deshacer"), dict):
            out["deshacer"] = d["deshacer"]
        return out

    def _de_carpetas(self):
        """Reconstruye la lista con lo que hay en .perfiles/<id>/perfil.json (cuando perfiles.json y su copia no sirven)."""
        lista = [_personal()]
        try:
            nombres = sorted(os.listdir(self.dir))
        except OSError:
            nombres = []
        for n in nombres:
            if not RE_ID.match(n) or n == RAIZ_ID or not os.path.isfile(os.path.join(self.dir, n, CAR.ARCHIVO)):
                continue
            m = _leer(os.path.join(self.dir, n, "perfil.json"))
            if not isinstance(m, dict):            # sin perfil.json: una creación que se cortó antes de entrar a la lista
                continue
            m = dict(m, id=n, borrado=None)
            x = _meta(m)
            if x:
                lista.append(x)
        m = _leer(os.path.join(self.dir, RAIZ_ID, "perfil.json"))
        if isinstance(m, dict):
            x = _meta(dict(m, id=RAIZ_ID, borrado=None))
            if x:
                lista[0] = x
        return {"formato": FORMATO, "activo": RAIZ_ID, "perfiles": lista}

    def indice(self):
        """La lista vigente. Sin archivo: un solo perfil («Personal»). Nunca escribe."""
        with self._lock:
            h = self._huella()
            if self._cache is not None and self._cache[0] == h:
                return json.loads(self._cache[1])
            self.recuperado = False
            if h is None and not os.path.isfile(self.ruta + ".bak"):
                d = {"formato": FORMATO, "activo": RAIZ_ID, "perfiles": [_personal()]}
                if os.path.isdir(self.dir):                      # se perdió la lista pero quedan carpetas de perfiles
                    r = self._de_carpetas()
                    if len(r["perfiles"]) > 1:
                        d, self.recuperado = r, True
            else:
                crudo = _leer(self.ruta)
                if isinstance(crudo, dict) and isinstance(crudo.get("formato"), int) and crudo["formato"] > FORMATO:
                    raise ErrorPerfil("Esta biblioteca tiene perfiles de una versión más nueva de Meisterwerk. Actualiza el programa para usarlos.", 409)
                d = self._normal(crudo)
                if d is None:                                    # lista dañada: la copia anterior + las carpetas que le falten
                    self.recuperado = True
                    carp = self._de_carpetas()
                    d = self._normal(_leer(self.ruta + ".bak")) or carp
                    ya = {p["id"] for p in d["perfiles"]}
                    d["perfiles"] += [p for p in carp["perfiles"] if p["id"] not in ya]
            self._cache = (h, json.dumps(d))
            return json.loads(self._cache[1])

    def _guardar_indice(self, d):
        d = self._normal(d)
        with self._lock:
            os.makedirs(self.dir, exist_ok=True)
            if os.path.isfile(self.ruta) and _leer(self.ruta) is not None:        # la copia solo se pisa con una lista sana
                try:
                    shutil.copyfile(self.ruta, self.ruta + ".bak.tmp")
                    os.replace(self.ruta + ".bak.tmp", self.ruta + ".bak")
                except OSError:
                    pass
            _escribir(self.ruta, _json(d))
            self._cache = None
            for p in d["perfiles"]:                                              # copia de cada perfil junto a sus datos
                try:
                    ruta = os.path.join(self.dir, p["id"], "perfil.json")
                    datos = {k: p[k] for k in ("id", "nombre", "color", "iniciales", "tipo", "origen", "creado")}
                    if _leer(ruta) != datos and (p["id"] != RAIZ_ID or p["origen"] or os.path.isdir(os.path.dirname(ruta))):
                        _escribir(ruta, _json(datos))
                except OSError:
                    pass
        return d

    # ---------- lectura
    def lista(self, con_borrados=False):
        return [p for p in self.indice()["perfiles"] if con_borrados or not p["borrado"]]

    def perfil(self, pid, con_borrados=False):
        for p in self.lista(con_borrados):
            if p["id"] == pid:
                return p
        raise ErrorPerfil("Ese perfil ya no existe.", 404)

    def activo(self):
        d = self.indice()
        return next(p for p in d["perfiles"] if p["id"] == d["activo"])

    def es_practica(self):
        return self.activo()["tipo"] == "practica"

    def carpeta(self, pid):
        if not RE_ID.match(str(pid)):
            raise ErrorPerfil("Ese perfil no existe.", 404)
        return os.path.join(self.dir, pid)

    def raiz_de(self, pid):
        """La carpeta que es la biblioteca de ese perfil."""
        return self.raiz if pid == RAIZ_ID else self.carpeta(pid)

    def cartera(self, pid):
        """El objeto que lee y guarda la cartera de ese perfil (uno por perfil: comparten candado)."""
        with self._lock:
            c = self._carteras.get(pid)
            if c is None:
                c = self._carteras[pid] = CAR.Cartera(self.raiz_de(pid))
            return c

    def cartera_activa(self):
        return self.cartera(self.indice()["activo"])

    def activa(self):
        """(datos del perfil activo, su cartera): tomados en el mismo instante."""
        with self._lock:
            p = self.activo()
            return p, self.cartera(p["id"])

    def biblioteca(self, pid, Clase, base=None):
        """La Biblioteca (la clase de mw.py) de ese perfil. La de «Personal» es la de siempre (`base`, si se da)."""
        with self._lock:
            b = self._bibs.get(pid)
            if b is None or type(b) is not Clase:
                b = base if (pid == RAIZ_ID and base is not None and os.path.normcase(os.path.abspath(base.raiz)) == os.path.normcase(self.raiz)) else Clase(self.raiz_de(pid))
                b.raiz_instalacion = self.raiz
                b.perfil = pid
                self._bibs[pid] = b
            return b

    def vista(self, real, p, Clase):
        """El servidor visto desde el perfil `p` (se arma una vez por perfil y se conserva: sus memorias no se pierden al cambiar)."""
        with self._lock:
            propio = self._vistas.get(p["id"])
            if propio is None or propio.get("_de") is not real:
                propio = self._vistas[p["id"]] = {"_de": real, "biblioteca": self.biblioteca(p["id"], Clase), "cartera": None, "cartera_lock": threading.Lock()}
            return Vista(real, propio)

    # ---------- cambios
    def _nombre_libre(self, nombre, lista, salvo=None):
        usados = {p["nombre"].lower() for p in lista if not p["borrado"] and p["id"] != salvo}
        if nombre.lower() not in usados:
            return nombre
        i = 2
        while ("%s (%d)" % (nombre[:34], i)).lower() in usados:
            i += 1
        return "%s (%d)" % (nombre[:34], i)

    def _validar(self, nombre=None, color=None, tipo=None, iniciales=None):
        out = {}
        if nombre is not None:
            n = _texto(nombre, 200)
            if not n:
                raise ErrorPerfil("Ponle un nombre al perfil.")
            if len(n) > 40:
                raise ErrorPerfil("El nombre del perfil es muy largo (máximo 40 letras).")
            out["nombre"] = n
        if color is not None:
            if color == "":
                out["color"] = None
            elif not isinstance(color, str) or not RE_COLOR.match(color):
                raise ErrorPerfil("El color del perfil se escribe como #RRGGBB.")
            else:
                out["color"] = color.upper()
        if tipo is not None:
            if tipo not in TIPOS:
                raise ErrorPerfil("El tipo de perfil debe ser «cuentas reales» o «práctica».")
            out["tipo"] = tipo
        if iniciales is not None:
            out["iniciales"] = _texto(iniciales, 3).upper()
        return out

    def crear(self, nombre, color=None, tipo="real", cartera=None, origen=None, importado=None, activar=False, traer=None, Clase=None, plantilla=None):
        v = self._validar(nombre=nombre, color=color if color is not None else "", tipo=tipo or "real")
        with self._lock:
            d = self.indice()
            if len([p for p in d["perfiles"] if not p["borrado"]]) >= MAX_PERFILES:
                raise ErrorPerfil("Ya tienes %d perfiles: borra alguno antes de crear otro." % MAX_PERFILES)
            if cartera is None and any(p["nombre"].lower() == v["nombre"].lower() and not p["borrado"] for p in d["perfiles"]):
                raise ErrorPerfil("Ya tienes un perfil que se llama «%s». Usa otro nombre." % v["nombre"], 409)
            v["nombre"] = self._nombre_libre(v["nombre"], d["perfiles"])
            pid = "p-" + os.urandom(5).hex()
            while os.path.exists(self.carpeta(pid)) or any(p["id"] == pid for p in d["perfiles"]):
                pid = "p-" + os.urandom(5).hex()
            plan = None
            if cartera is None:
                plan = plan_traer(self, traer, Clase)       # qué se copia de otro perfil (valida antes de crear nada)
                cartera = plan["cartera"]
            cartera = CAR.normalizar(cartera)
            m = {"id": pid, "nombre": v["nombre"], "color": v.get("color"), "iniciales": iniciales_de(v["nombre"]), "tipo": v["tipo"],
                 "origen": origen if origen and RE_ORIGEN.match(origen) else os.urandom(16).hex(), "creado": _ahora(), "borrado": None}
            if importado:
                m["importado"] = importado
            # 1) sus archivos; 2) la lista. Si se corta en medio queda una carpeta suelta que nadie usa: no se pierde nada.
            # (perfil.json lo escribe _guardar_indice, ya con el perfil en la lista)
            os.makedirs(self.carpeta(pid), exist_ok=True)
            if plan is not None:
                copiar_a_perfil(self, plan, pid, plantilla)
            _escribir(os.path.join(self.carpeta(pid), CAR.ARCHIVO), _json(cartera))
            d["perfiles"].append(m)
            if activar:
                d["activo"] = pid
            self._guardar_indice(d)
            return self.perfil(pid)

    def cambiar(self, pid, nombre=None, color=None, iniciales=None):
        v = self._validar(nombre=nombre, color=color, iniciales=iniciales)
        with self._lock:
            d = self.indice()
            p = next((x for x in d["perfiles"] if x["id"] == pid and not x["borrado"]), None)
            if p is None:
                raise ErrorPerfil("Ese perfil ya no existe.", 404)
            if "nombre" in v and v["nombre"].lower() != p["nombre"].lower():
                if any(x["nombre"].lower() == v["nombre"].lower() and not x["borrado"] and x["id"] != pid for x in d["perfiles"]):
                    raise ErrorPerfil("Ya tienes un perfil que se llama «%s». Usa otro nombre." % v["nombre"], 409)
                if "iniciales" not in v and p["iniciales"] == iniciales_de(p["nombre"]):
                    v["iniciales"] = iniciales_de(v["nombre"])
            if "iniciales" in v and not v["iniciales"]:
                v["iniciales"] = iniciales_de(v.get("nombre") or p["nombre"])
            p.update(v)
            self._guardar_indice(d)
            return self.perfil(pid)

    def activar(self, pid):
        with self._lock:
            d = self.indice()
            if not any(p["id"] == pid and not p["borrado"] for p in d["perfiles"]):
                raise ErrorPerfil("Ese perfil ya no existe.", 404)
            if d["activo"] != pid:
                d["activo"] = pid
                self._guardar_indice(d)
            return self.activo()

    def borrar(self, pid):
        """A la papelera: solo se marca. Sus archivos se quedan donde están y se puede restaurar."""
        with self._lock:
            d = self.indice()
            p = next((x for x in d["perfiles"] if x["id"] == pid and not x["borrado"]), None)
            if p is None:
                raise ErrorPerfil("Ese perfil ya no existe.", 404)
            vivos = [x for x in d["perfiles"] if not x["borrado"] and x["id"] != pid]
            if not vivos:
                raise ErrorPerfil("Es tu único perfil: no se puede borrar. Crea otro primero.", 409)
            p["borrado"] = _ahora()
            if d["activo"] == pid:
                d["activo"] = vivos[0]["id"]
            self._guardar_indice(d)
            return {"borrado": p, "activo": self.activo()}

    def restaurar(self, pid):
        with self._lock:
            d = self.indice()
            p = next((x for x in d["perfiles"] if x["id"] == pid and x["borrado"]), None)
            if p is None:
                raise ErrorPerfil("Ese perfil no está en la papelera.", 404)
            if len([x for x in d["perfiles"] if not x["borrado"]]) >= MAX_PERFILES:
                raise ErrorPerfil("Ya tienes %d perfiles: borra alguno antes de restaurar otro." % MAX_PERFILES)
            p["nombre"] = self._nombre_libre(p["nombre"], d["perfiles"], salvo=pid)
            p["borrado"] = None
            self._guardar_indice(d)
            return self.perfil(pid)

    def origen_de(self, pid):
        """El identificador estable del perfil (va dentro del archivo que se comparte). Se crea la primera vez."""
        with self._lock:
            d = self.indice()
            p = next((x for x in d["perfiles"] if x["id"] == pid), None)
            if p is None:
                raise ErrorPerfil("Ese perfil ya no existe.", 404)
            if not p["origen"]:
                p["origen"] = os.urandom(16).hex()
                self._guardar_indice(d)
            return p["origen"]

    # ---------- avisos de precio y vistas del mapa (por perfil)
    def _ruta_extras(self, pid):
        return os.path.join(self.carpeta(pid), "extras.json")

    def extras(self, pid):
        crudo = _leer(self._ruta_extras(pid))
        e = limpiar_extras(crudo)
        e["existe"] = isinstance(crudo, dict)
        return e

    def guardar_extras(self, pid, obj, conservar=True):
        with self._lock:
            self.perfil(pid, con_borrados=True)
            nuevo = limpiar_extras(obj)
            if conservar:                         # la app solo manda avisos y vistas: lo demás se conserva
                viejo = limpiar_extras(_leer(self._ruta_extras(pid)))
                for k in ("tenencias", "sin_montos"):
                    if not (isinstance(obj, dict) and k in obj):
                        nuevo[k] = viejo[k]
            _escribir(self._ruta_extras(pid), _json(nuevo))
            return dict(nuevo, existe=True)


def limpiar_extras(obj):
    """{avisos, vistas, tenencias, sin_montos} ya revisados. Lo que no sirve se descarta sin fallar."""
    obj = obj if isinstance(obj, dict) else {}
    avisos = {}
    for k, a in list((obj.get("avisos") if isinstance(obj.get("avisos"), dict) else {}).items())[:MAX_AVISOS * 2]:
        if not isinstance(k, str) or not (0 < len(k) <= 200) or not isinstance(a, dict) or _CONTROL.search(k):
            continue
        p = a.get("precio")
        if not CAR.ok(p) or p <= 0 or len(avisos) >= MAX_AVISOS:
            continue
        avisos[k] = {"precio": float(p), "sentido": "sube" if a.get("sentido") == "sube" else "baja", "creado": _texto(a.get("creado"), 10)}
    vistas = []
    for v in (obj.get("vistas") if isinstance(obj.get("vistas"), list) else [])[:MAX_VISTAS * 2]:
        if not isinstance(v, dict) or not isinstance(v.get("v"), dict) or len(vistas) >= MAX_VISTAS:
            continue
        n = _texto(v.get("n"), 60)
        f = v["v"].get("f") if isinstance(v["v"].get("f"), dict) else {}
        try:
            fs = json.dumps(f, allow_nan=False)
        except (TypeError, ValueError):
            continue
        if not n or len(fs) > 4000:
            continue
        vistas.append({"n": n, "v": dict({k: _texto(v["v"].get(k), 30) for k in ("grp", "col", "tam", "per")}, f=json.loads(fs))})
    ten, vistos = [], set()
    for t in (obj.get("tenencias") if isinstance(obj.get("tenencias"), list) else [])[:MAX_TENENCIAS * 2]:
        if not isinstance(t, dict):
            continue
        tk, cta = _texto(t.get("ticker"), 20).upper(), _texto(t.get("cuenta"), 40)
        if not RE_TICKER.match(tk) or (cta, tk) in vistos or len(ten) >= MAX_TENENCIAS:
            continue
        vistos.add((cta, tk))
        ten.append({"cuenta": cta, "ticker": tk})
    return {"avisos": avisos, "vistas": vistas, "tenencias": ten, "sin_montos": bool(obj.get("sin_montos"))}


# ====================================================================== compartir: armar el archivo
def _tickers_de(c):
    return sorted({o["ticker"] for o in c.get("operaciones") or [] if o.get("ticker")})


def tenencias(c):
    """[{cuenta, ticker}] de lo que el perfil tiene hoy (sin cantidades)."""
    return [{"cuenta": p["cuenta"], "ticker": p["ticker"]} for p in CAR.resumen(c)["posiciones"]]


def analisis_del_perfil(bib):
    """Las empresas (análisis) de la biblioteca de ese perfil, en orden."""
    out = list(bib.escanear()[1])
    out.sort(key=lambda e: ((e.get("ticker") or e.get("nombre") or "").lower(), e["id"]))
    return out


# --- «solo los datos descargados»: el análisis SIN el trabajo de la persona. Lista exacta de lo que se quita:
#   supuestos, sel, calif, pesos, acep  → vuelven a los de fábrica (lo que eligió y calificó)
#   notas, tesis, historial             → vacíos (sus apuntes, su tesis y su registro de cambios)
#   valuacion, resumen                  → fuera (la marca «valuada por ti» y el valor que salía de sus supuestos)
#   precioActual, precioManualMeta      → fuera (un precio que escribió a mano)
#   perfilEmpresa.manual                → vacío (lo que corrigió a mano del perfil de industria vuelve a ser automático)
# Todo lo demás se conserva: estados financieros, cuentas (mapeo), años, moneda, escala, precios diarios y mensuales,
# trimestrales, tipo de cambio, instrumento que cotiza y perfil de industria.
TRABAJO_FABRICA = ("supuestos", "sel", "calif", "pesos")
TRABAJO_VACIO = {"notas": dict, "historial": list}
TRABAJO_FUERA = ("acep", "tesis", "valuacion", "resumen", "precioActual", "precioManualMeta")


def solo_datos(a, plantilla=None):
    """Copia del análisis con lo descargado y sin el trabajo de la persona. `plantilla` = un análisis recién creado."""
    out = {k: v for k, v in a.items() if k not in TRABAJO_FABRICA and k not in TRABAJO_VACIO and k not in TRABAJO_FUERA}
    out = json.loads(json.dumps(out))
    plantilla = plantilla if isinstance(plantilla, dict) else {}
    for k in TRABAJO_FABRICA:
        if k in plantilla:
            out[k] = json.loads(json.dumps(plantilla[k]))
    for k, tipo in TRABAJO_VACIO.items():
        out[k] = tipo()
    if "precioActual" in a:
        out["precioActual"] = None
    if isinstance(out.get("perfilEmpresa"), dict):
        out["perfilEmpresa"]["manual"] = []
    return out


# ====================================================================== crear un perfil trayendo cosas de otro
EMPRESAS = {"nada": "Nada: empieza sin empresas", "datos": "Solo los datos descargados (sin tu trabajo)", "completo": "Las empresas con tu análisis completo"}
PERFIL_FISCAL = ("residencia", "us_estado_civil", "us_ingreso_gravable", "us_tasa_ordinaria", "mx_otros_ingresos")


def plan_traer(per, traer, Clase):
    """Qué se copiaría al crear un perfil: {de, empresas, cuentas, config, cartera, entradas, extras, lineas…}. No escribe nada.
    `traer` = {de: id del perfil de origen (por defecto el activo), empresas: nada|datos|completo, cuentas: bool, config: bool}.
    NUNCA se copian operaciones, efectivo, documentos ni planes de venta."""
    traer = traer if isinstance(traer, dict) else {}
    emp = traer.get("empresas") or "nada"
    if emp not in EMPRESAS:
        raise ErrorPerfil("Dime qué hago con las empresas: nada, solo los datos descargados o el análisis completo.")
    de = traer.get("de") or per.indice()["activo"]
    origen = per.perfil(de)
    con_cuentas, con_config = bool(traer.get("cuentas")), bool(traer.get("config"))
    if emp != "nada" and Clase is None:
        raise ErrorPerfil("No puedo copiar empresas sin el programa completo.", 501)
    c0 = per.cartera(de).leer()
    c = CAR.vacia()
    c["perfil"]["residencia"] = c0["perfil"]["residencia"]          # el país fiscal se hereda siempre (se cambia en Ajustes)
    lineas, no = [], []
    entradas = []
    if emp != "nada":
        entradas = analisis_del_perfil(per.biblioteca(de, Clase))
        ids = {e["id"] for e in entradas}
        if emp == "completo":
            c["objetivos"] = {k: v for k, v in c0["objetivos"].items() if k in ids}
            lineas.append("%s con tu análisis completo: supuestos y valuación, calificaciones, apuntes, tesis, documentos e historial de versiones." % _n(len(entradas), "empresa", "empresas"))
        else:
            lineas.append("%s solo con sus datos descargados (estados financieros, precios, trimestrales, perfil de industria). Tus supuestos, calificaciones, apuntes y tesis NO se copian."
                          % _n(len(entradas), "empresa", "empresas"))
    else:
        lineas.append("Ninguna empresa: el perfil empieza vacío.")
    if con_cuentas:
        for q in c0["cuentas"]:
            q = dict(q, efectivo=None)
            c["cuentas"].append(q)
        c["valores"] = dict(c0["valores"])
        lineas.append("%s con su configuración (comisiones, moneda, tipo de cambio, retención), sin operaciones ni efectivo." % _n(len(c0["cuentas"]), "cuenta", "cuentas")
                      if c0["cuentas"] else "Ninguna cuenta: «%s» no tiene cuentas." % origen["nombre"])
    ex0 = per.extras(de)
    ex = {"avisos": {}, "vistas": []}
    if con_config:
        for k in PERFIL_FISCAL:
            c["perfil"][k] = c0["perfil"][k]
        c["ajustes"] = dict(c0["ajustes"])
        ex["vistas"] = ex0["vistas"]
        if emp != "nada":
            ids = {e["id"] for e in entradas}
            ex["avisos"] = {k: v for k, v in ex0["avisos"].items() if k in ids}
        lineas.append("Configuración: país fiscal y tus datos para impuestos, tu margen de venta, %s%s." % (
            _n(len(ex["vistas"]), "vista guardada del mapa", "vistas guardadas del mapa"),
            (" y %s" % _n(len(ex["avisos"]), "aviso de precio", "avisos de precio")) if emp != "nada" else ""))
        if emp == "nada" and ex0["avisos"]:
            no.append("Los avisos de precio no se copian porque no traes las empresas.")
        no.append("El color de la app es el mismo en todos los perfiles: no hay nada que copiar.")
    conf = {"tableros": [], "comparativos": {}}               # --- comparativo v1: sus tableros (y, con las empresas, cómo dejó cada comparativo)
    app = _app(Clase)
    if con_config and app is not None:
        c_or = app.config_comparativo(per.raiz_de(de), per.biblioteca(de, Clase).carpetas())
        conf["tableros"] = c_or["tableros"]
        if emp != "nada":
            conf["comparativos"] = c_or["comparativos"]
        if conf["tableros"]:
            lineas.append("%s del comparativo%s." % (_n(len(conf["tableros"]), "tablero", "tableros"),
                                                    " y cómo dejaste el comparativo de cada carpeta" if conf["comparativos"] else ""))
    no.append("Nunca se copian operaciones, efectivo, documentos entregados ni planes de venta: para eso es «Compartir perfil» e «Importar perfil».")
    return {"de": de, "de_nombre": origen["nombre"], "empresas": emp, "cuentas": con_cuentas, "config": con_config, "cartera": CAR.normalizar(c),
            "entradas": entradas, "extras": ex, "conf_comparativo": conf, "lineas": lineas, "no": no,
            "n": {"empresas": len(entradas), "cuentas": len(c["cuentas"]), "vistas": len(ex["vistas"]), "avisos": len(ex["avisos"])}}


def previa(per, traer, Clase):
    """Lo que se le enseña a la persona antes de crear el perfil."""
    p = plan_traer(per, traer, Clase)
    return {"ok": True, "de": p["de"], "de_nombre": p["de_nombre"], "empresas": p["empresas"], "cuentas": p["cuentas"], "config": p["config"],
            "n": p["n"], "lineas": p["lineas"], "no": p["no"], "opciones": EMPRESAS}


def _copiar_arbol(a, b):
    if os.path.isdir(a) and not os.path.exists(b):
        shutil.copytree(a, b)


def copiar_a_perfil(per, plan, pid, plantilla=None):
    """Copia a la carpeta del perfil nuevo lo que dice el plan. El origen solo se LEE."""
    destino, origen = per.carpeta(pid), per.raiz_de(plan["de"])
    for e in plan["entradas"]:
        rel = os.path.relpath(e["ruta"], origen)
        if rel.startswith("..") or os.path.isabs(rel):
            continue
        d = os.path.join(destino, rel)
        if plan["empresas"] == "completo":
            os.makedirs(os.path.dirname(d), exist_ok=True)
            shutil.copyfile(e["ruta"], d)
        else:
            a = _leer(e["ruta"])
            if isinstance(a, dict):
                _escribir(d, (json.dumps(solo_datos(a, plantilla), ensure_ascii=False, indent=1) + "\n").encode("utf-8"))
    if plan["empresas"] != "nada":                       # las carpetas vacías también son parte de cómo se organiza
        try:
            for n in os.listdir(origen):
                if not n.startswith(".") and os.path.isdir(os.path.join(origen, n)):
                    os.makedirs(os.path.join(destino, n), exist_ok=True)
        except OSError:
            pass
    if plan["empresas"] == "completo":                   # el historial de versiones de cada empresa y los documentos de su Tesis
        try:
            for n in os.listdir(os.path.join(origen, ".versiones")):
                if n != "_cartera":
                    _copiar_arbol(os.path.join(origen, ".versiones", n), os.path.join(destino, ".versiones", n))
        except OSError:
            pass
        _copiar_arbol(os.path.join(origen, ".documentos"), os.path.join(destino, ".documentos"))
    if plan["config"]:
        pr = _leer(os.path.join(origen, ".screener.json"))        # preferencias de la terminal (sonido, rango de precio justo)
        if isinstance(pr, dict) and isinstance(pr.get("prefs"), dict):
            _escribir(os.path.join(destino, ".screener.json"), _json({"version": 1, "prefs": pr["prefs"]}))
    if plan["extras"]["avisos"] or plan["extras"]["vistas"]:
        _escribir(os.path.join(destino, "extras.json"), _json(limpiar_extras(plan["extras"])))
    conf = {k: v for k, v in (plan.get("conf_comparativo") or {}).items() if v}      # --- comparativo v1 (ya revisado por mw.py)
    if conf:
        _escribir(os.path.join(destino, ".config.json"), _json(conf))


def sin_montos(c):
    """La misma cartera sin cantidades, precios, efectivo ni notas: quedan las cuentas, su configuración y los documentos."""
    c = json.loads(json.dumps(c))
    for k in ("us_ingreso_gravable", "us_tasa_ordinaria", "mx_otros_ingresos"):
        c["perfil"][k] = None
    for q in c["cuentas"]:
        q["efectivo"] = None
    c["operaciones"], c["objetivos"], c["planes"] = [], {}, []
    for d in c["documentos"]:
        d["nota"] = ""
    return c


def exportar(per, pid, bib, con_analisis=False, solo_estructura=False, version_programa=""):
    """El contenido del archivo que se comparte (dict). Solo lleva cosas de ESE perfil."""
    p = per.perfil(pid)
    c = per.cartera(pid).leer()
    ex = per.extras(pid)
    for d in c["documentos"]:
        d["archivo"] = None                     # era una ruta de esta computadora
    ten = tenencias(c) or ex["tenencias"]
    ents = analisis_del_perfil(bib) if con_analisis else []
    if solo_estructura or ex["sin_montos"]:
        c = sin_montos(c)
        extras = {"avisos": {}, "vistas": ex["vistas"]}
    else:
        extras = {"avisos": ex["avisos"], "vistas": ex["vistas"]}
    out = {"tipo_archivo": TIPO_ARCHIVO, "formato": FORMATO, "creado": _ahora(), "programa": str(version_programa or ""),
           "perfil": {"origen": per.origen_de(pid), "nombre": p["nombre"], "color": p["color"], "iniciales": p["iniciales"], "tipo": p["tipo"]},
           "contenido": {"montos": not (solo_estructura or ex["sin_montos"]), "analisis": bool(con_analisis)},
           "cartera": c, "tenencias": ten, "extras": extras}
    app = _app(type(bib))
    if app is not None:              # --- comparativo v1: tableros y comparativos viajan como la configuración (solo los de ESTE perfil)
        out["config"] = app.config_comparativo(bib.raiz, bib.carpetas())
    if con_analisis:
        lista = []
        for e in ents[:MAX_ANALISIS]:
            try:
                _, a = bib.leer(e["id"], solo_id=True)
            except Exception:  # noqa: BLE001 — un análisis dañado no impide compartir lo demás
                continue
            a = {k: v for k, v in a.items() if not str(k).startswith("_")}
            lista.append({"id": a["id"], "ticker": str(a.get("ticker") or ""), "nombre": str(a.get("nombre") or ""),
                          "carpeta": e.get("carpeta") or "", "actualizado": a.get("actualizado"), "datos": a})
        out["analisis"] = lista
    return out


def resumen_exportar(per, pid, bib):
    """Qué llevaría el archivo, para decirlo con palabras antes de descargarlo."""
    p = per.perfil(pid)
    c = per.cartera(pid).leer()
    ex = per.extras(pid)
    ents = analisis_del_perfil(bib)
    return {"ok": True, "perfil": p["id"], "nombre": p["nombre"], "tipo": p["tipo"], "cuentas": [q["nombre"] for q in c["cuentas"]],
            "operaciones": len(c["operaciones"]), "tickers": sorted({t["ticker"] for t in (tenencias(c) or ex["tenencias"])}),
            "documentos": len(c["documentos"]), "planes": len(c["planes"]), "avisos": len(ex["avisos"]), "vistas": len(ex["vistas"]),
            "con_efectivo": sum(1 for q in c["cuentas"] if q.get("efectivo")), "sin_montos": ex["sin_montos"],
            "analisis": [{"id": e["id"], "ticker": e.get("ticker") or "", "nombre": e.get("nombre") or ""} for e in ents[:MAX_ANALISIS]]}


# ====================================================================== importar: revisar el archivo (nada se aplica aquí)
def validar_archivo(obj, app=None):
    """El archivo ya revisado: {perfil, montos, cartera, tenencias, extras, analisis, creado, config}. Es un dato de fuera:
    se revisa todo, lo desconocido se ignora y nunca se usa una ruta que venga dentro. `app` = mw.py (las reglas de los
    tableros y comparativos); sin él, «config» queda en None y no se toca."""
    if not isinstance(obj, dict) or obj.get("tipo_archivo") != TIPO_ARCHIVO:
        raise ErrorPerfil("Ese archivo no es un perfil de Meisterwerk (los perfiles terminan en %s)." % EXT_ARCHIVO)
    f = obj.get("formato")
    if isinstance(f, bool) or not isinstance(f, int) or f < 1:
        raise ErrorPerfil("El archivo no dice con qué versión se hizo: no lo puedo abrir.")
    if f > FORMATO:
        raise ErrorPerfil("Este archivo lo hizo una versión más nueva de Meisterwerk (formato %d; este programa entiende hasta el %d). "
                          "Actualiza Meisterwerk y vuelve a intentarlo." % (f, FORMATO), 409)
    pf = obj.get("perfil") if isinstance(obj.get("perfil"), dict) else {}
    nombre = _texto(pf.get("nombre"), 40) or "Perfil importado"
    perfil = {"nombre": nombre, "origen": pf.get("origen") if isinstance(pf.get("origen"), str) and RE_ORIGEN.match(pf["origen"]) else None,
              "color": pf["color"].upper() if isinstance(pf.get("color"), str) and RE_COLOR.match(pf["color"]) else None,
              "tipo": pf.get("tipo") if pf.get("tipo") in TIPOS else "real"}
    cont = obj.get("contenido") if isinstance(obj.get("contenido"), dict) else {}
    cruda = obj.get("cartera")
    if not isinstance(cruda, dict):
        raise ErrorPerfil("El archivo no trae la cartera del perfil.")
    if len(cruda.get("operaciones") or []) > MAX_OPERACIONES or len(cruda.get("cuentas") or []) > MAX_CUENTAS:
        raise ErrorPerfil("El archivo trae demasiadas cuentas u operaciones para ser un perfil (máximo %d cuentas y %d operaciones)." % (MAX_CUENTAS, MAX_OPERACIONES))
    for k, tope in (("documentos", 500), ("planes", 200)):
        if isinstance(cruda.get(k), list) and len(cruda[k]) > tope:
            raise ErrorPerfil("El archivo trae demasiados %s (máximo %d)." % (k, tope))
    try:
        c = CAR.normalizar(cruda)
    except CAR.ErrorCartera as e:
        raise ErrorPerfil("No puedo usar la cartera que trae el archivo: %s" % e.mensaje)
    except Exception:  # noqa: BLE001 — cualquier forma rara del archivo es un archivo que no sirve, no un error del programa
        raise ErrorPerfil("No puedo usar la cartera que trae el archivo: no tiene la forma de una cartera de Meisterwerk.")
    for d in c["documentos"]:
        d["archivo"] = None
    montos = cont.get("montos") is not False
    if not montos:
        c = sin_montos(c)
    ctas = {q["id"] for q in c["cuentas"]}
    ex = limpiar_extras(dict(obj.get("extras") if isinstance(obj.get("extras"), dict) else {}, tenencias=obj.get("tenencias")))
    ex["tenencias"] = [t for t in ex["tenencias"] if t["cuenta"] in ctas]
    if not montos:
        ex["avisos"] = {}
    ex["sin_montos"] = not montos
    lista, vistos = [], set()
    crudos = obj.get("analisis") if isinstance(obj.get("analisis"), list) else []
    if len(crudos) > MAX_ANALISIS:
        raise ErrorPerfil("El archivo trae demasiados análisis (máximo %d)." % MAX_ANALISIS)
    for x in crudos:
        a = x.get("datos") if isinstance(x, dict) else None
        if not isinstance(a, dict):
            continue
        i = a.get("id")
        if not isinstance(i, str) or not i.strip() or len(i) > 200 or _CONTROL.search(i) or i in vistos:
            continue
        if any(k in a and not isinstance(a[k], dict) for k in ("estados", "mapeo", "supuestos")):
            continue
        vistos.add(i)
        a = {k: v for k, v in a.items() if isinstance(k, str) and not k.startswith("_")}
        a["ticker"] = _texto(a.get("ticker"), 20).upper()
        a["nombre"] = _texto(a.get("nombre"), 120)
        a["carpeta"] = _texto(x.get("carpeta") if isinstance(x.get("carpeta"), str) else "", 100)
        a["actualizado"] = _texto(a.get("actualizado"), 19) or None
        lista.append(a)
    conf = app.config_comparativo_limpiar(obj.get("config")) if app is not None else None    # --- comparativo v1 (None = el archivo no lo trae)
    return {"perfil": perfil, "montos": montos, "cartera": c, "extras": ex, "analisis": lista, "creado": _texto(obj.get("creado"), 19), "config": conf}


def _huella_analisis(a):
    """Para saber si dos análisis dicen lo mismo, sin contar lo que cambia solo (precios guardados, fechas, carpeta)."""
    volatil = ("carpeta", "actualizado", "precios", "preciosMes", "preciosMeta", "preciosMesMeta", "cambioMes", "ultimoPrecio", "precioActual",
               "resumen", "seriesCotizacionAnteriores", "cambioCotizacion", "perfilEmpresa", "trimestres")
    return hashlib.sha1(json.dumps({k: v for k, v in a.items() if k not in volatil and not str(k).startswith("_")}, sort_keys=True,
                                   ensure_ascii=False, default=str).encode("utf-8")).hexdigest()


def comparar_analisis(lista, bib):
    """Cada análisis del archivo contra tu biblioteca: nuevo · igual · archivo_mas_nuevo · local_mas_nuevo · distinto · otro_local."""
    ents = bib.escanear()[1]
    por_id = {e["id"]: e for e in ents}
    por_tk = {}
    for e in ents:
        if e.get("ticker"):
            por_tk.setdefault(e["ticker"].upper(), []).append(e)
    out = []
    for a in lista:
        fila = {"id": a["id"], "ticker": a.get("ticker") or "", "nombre": a.get("nombre") or "", "archivo": a.get("actualizado"), "tuyo": None, "local": None}
        e = por_id.get(a["id"])
        if e is None:
            otros = por_tk.get((a.get("ticker") or "").upper()) or []
            if a.get("ticker") and otros:
                fila.update({"estado": "otro_local", "local": otros[0]["id"] if len(otros) == 1 else None, "tuyo": otros[0].get("actualizado")})
            else:
                fila["estado"] = "nuevo"
        else:
            fila["tuyo"], fila["local"] = e.get("actualizado"), e["id"]
            try:
                _, mio = bib.leer(e["id"], solo_id=True)
            except Exception:  # noqa: BLE001
                mio = None
            if mio is not None and _huella_analisis(mio) == _huella_analisis(a):
                fila["estado"] = "igual"
            elif a.get("actualizado") and e.get("actualizado"):
                fila["estado"] = "archivo_mas_nuevo" if str(a["actualizado"]) > str(e["actualizado"]) else "local_mas_nuevo"
            else:
                fila["estado"] = "distinto"
        out.append(fila)
    return out


def _clave_op(o):
    return json.dumps({k: o.get(k) for k in ("fecha", "tipo", "cuenta", "ticker", "cantidad", "precio", "comision", "moneda", "tc", "retencion_ext", "retencion_local", "nota")}, sort_keys=True)


def comparar_cartera(nueva, vieja):
    """Qué cambia en el perfil si se reemplaza `vieja` por `nueva` (la del archivo)."""
    vo, no = {o["id"]: o for o in vieja["operaciones"]}, {o["id"]: o for o in nueva["operaciones"]}
    vc, nc = {q["id"]: q for q in vieja["cuentas"]}, {q["id"]: q for q in nueva["cuentas"]}
    ops = {"nuevas": sum(1 for i in no if i not in vo), "cambiadas": sum(1 for i in no if i in vo and _clave_op(no[i]) != _clave_op(vo[i])),
           "se_quitan": sum(1 for i in vo if i not in no), "iguales": sum(1 for i in no if i in vo and _clave_op(no[i]) == _clave_op(vo[i]))}
    sin_fu = lambda q: {k: v for k, v in q.items() if k != "fuentes"}
    ctas = {"nuevas": [nc[i]["nombre"] for i in nc if i not in vc], "cambiadas": [nc[i]["nombre"] for i in nc if i in vc and sin_fu(nc[i]) != sin_fu(vc[i])],
            "se_quitan": [vc[i]["nombre"] for i in vc if i not in nc]}
    otros = []
    if nueva["perfil"] != vieja["perfil"]:
        otros.append("tus datos fiscales (país e ingresos)")
    if nueva["documentos"] != vieja["documentos"]:
        otros.append("el estado de tus documentos")
    if nueva["planes"] != vieja["planes"]:
        otros.append("tus planes de venta")
    if nueva["objetivos"] != vieja["objetivos"] or nueva["ajustes"] != vieja["ajustes"]:
        otros.append("tus precios de venta")
    return {"operaciones": ops, "cuentas": ctas, "otros": otros,
            "sin_cambios": not (ops["nuevas"] or ops["cambiadas"] or ops["se_quitan"] or ctas["nuevas"] or ctas["cambiadas"] or ctas["se_quitan"] or otros)}


def _n(n, uno, varios):
    return "%d %s" % (n, uno if n == 1 else varios)


def _lista(nombres, tope=4):
    nombres = list(nombres)
    return ", ".join(nombres[:tope]) + (" y %d más" % (len(nombres) - tope) if len(nombres) > tope else "")


def _lineas_analisis(comp):
    cuenta = {k: sum(1 for x in comp if x["estado"] == k) for k in ("nuevo", "igual", "archivo_mas_nuevo", "local_mas_nuevo", "distinto", "otro_local")}
    lin_an = []
    if cuenta["nuevo"]:
        lin_an.append("%s que no tienes: se pueden agregar." % _n(cuenta["nuevo"], "análisis", "análisis"))
    if cuenta["archivo_mas_nuevo"]:
        lin_an.append("%s más reciente que el tuyo: tú decides si lo reemplazas (el tuyo queda guardado en su historial)."
                      % _n(cuenta["archivo_mas_nuevo"], "análisis del archivo es", "análisis del archivo son"))
    if cuenta["local_mas_nuevo"]:
        lin_an.append("%s más reciente que el del archivo: se queda el tuyo." % _n(cuenta["local_mas_nuevo"], "análisis tuyo es", "análisis tuyos son"))
    if cuenta["distinto"]:
        lin_an.append("%s distinto al tuyo y no sé cuál es más reciente: se queda el tuyo si no lo marcas." % _n(cuenta["distinto"], "análisis es", "análisis son"))
    if cuenta["otro_local"]:
        lin_an.append("%s: se queda el tuyo." % _n(cuenta["otro_local"], "empresa ya la tienes analizada por tu cuenta", "empresas ya las tienes analizadas por tu cuenta"))
    if cuenta["igual"]:
        lin_an.append("%s." % _n(cuenta["igual"], "análisis es igual al tuyo", "análisis son iguales a los tuyos"))
    return lin_an


def revisar(per, obj, Clase):
    """Lo que la persona ve ANTES de importar: qué trae el archivo y qué cambiaría. No escribe nada.
    Como perfil nuevo, todos los análisis del archivo entran (el perfil nace con ellos). Para actualizar un perfil, cada
    análisis se compara con el de ESE perfil."""
    a = validar_archivo(obj, _app(Clase))
    c, ex = a["cartera"], a["extras"]
    comp = [{"id": x["id"], "ticker": x.get("ticker") or "", "nombre": x.get("nombre") or "", "archivo": x.get("actualizado"), "tuyo": None, "local": None, "estado": "nuevo"}
            for x in a["analisis"]]
    trae = ["%s y %s" % (_n(len(c["cuentas"]), "cuenta", "cuentas"), _n(len(c["operaciones"]), "operación", "operaciones")) if a["montos"]
            else "%s, sin montos (%s, sin cantidades ni precios)" % (_n(len(c["cuentas"]), "cuenta", "cuentas"), _n(len({t["ticker"] for t in ex["tenencias"]}), "empresa", "empresas"))]
    if len(c["documentos"]):
        trae.append(_n(len(c["documentos"]), "documento", "documentos"))
    if len(ex["avisos"]) or len(ex["vistas"]):
        trae.append("%s y %s" % (_n(len(ex["avisos"]), "aviso de precio", "avisos de precio"), _n(len(ex["vistas"]), "vista del mapa", "vistas del mapa")))
    if a["config"] and a["config"]["tableros"]:
        trae.append("%s del comparativo" % _n(len(a["config"]["tableros"]), "tablero", "tableros"))
    trae.append(_n(len(a["analisis"]), "análisis de empresa", "análisis de empresas") if a["analisis"] else "ningún análisis de empresas")
    candidatos = []
    if a["perfil"]["origen"]:
        for p in per.lista():
            if p["origen"] == a["perfil"]["origen"]:
                try:
                    d = comparar_cartera(c, per.cartera(p["id"]).leer())
                except CAR.ErrorCartera:
                    continue
                lineas = []
                o, q = d["operaciones"], d["cuentas"]
                if d["sin_cambios"]:
                    lineas.append("Tu perfil «%s» ya está igual que el archivo: no cambiaría nada." % p["nombre"])
                else:
                    if o["nuevas"]:
                        lineas.append("Se agregan %s." % _n(o["nuevas"], "operación nueva", "operaciones nuevas"))
                    if o["cambiadas"]:
                        lineas.append("%s." % _n(o["cambiadas"], "operación cambia", "operaciones cambian"))
                    if o["se_quitan"]:
                        lineas.append("Se quitan %s que tú tienes y el archivo no trae." % _n(o["se_quitan"], "operación", "operaciones"))
                    if q["nuevas"]:
                        lineas.append("%s: %s." % ("Cuenta nueva" if len(q["nuevas"]) == 1 else "Cuentas nuevas", _lista(q["nuevas"])))
                    if q["cambiadas"]:
                        lineas.append("Cambia la configuración de %s." % _lista(q["cambiadas"]))
                    if q["se_quitan"]:
                        lineas.append("Se %s: %s." % ("quita la cuenta" if len(q["se_quitan"]) == 1 else "quitan las cuentas", _lista(q["se_quitan"])))
                    if d["otros"]:
                        lineas.append("También cambian %s." % _lista(d["otros"], 5))
                ca = comparar_analisis(a["analisis"], per.biblioteca(p["id"], Clase))
                candidatos.append({"id": p["id"], "nombre": p["nombre"], "cambios": d, "lineas": lineas, "sin_cambios": d["sin_cambios"],
                                   "analisis": ca, "analisis_lineas": _lineas_analisis(ca)})
    puede = bool(candidatos) and a["montos"]
    motivo = ""
    if not a["montos"]:
        motivo = "Este archivo viene sin montos: solo se puede abrir como perfil nuevo."
    elif not candidatos:
        motivo = "No tienes ningún perfil que venga del mismo origen que este archivo: se abre como perfil nuevo."
    lin_an = ["Como perfil nuevo entran %s." % _n(len(comp), "el análisis que trae el archivo", "los %d análisis que trae el archivo" % len(comp))] if comp else []
    return {"ok": True, "formato": FORMATO, "perfil": {k: a["perfil"][k] for k in ("nombre", "color", "tipo")}, "creado": a["creado"], "montos": a["montos"],
            "trae": trae, "archivo": {"cuentas": len(c["cuentas"]), "operaciones": len(c["operaciones"]), "documentos": len(c["documentos"]),
                                      "avisos": len(ex["avisos"]), "vistas": len(ex["vistas"]), "analisis": len(a["analisis"]),
                                      "empresas": sorted({t["ticker"] for t in ex["tenencias"]} | set(_tickers_de(c)))},
            "candidatos": candidatos, "puede_actualizar": puede, "motivo": motivo, "analisis": comp, "analisis_lineas": lin_an,
            "nombre_nuevo": per._nombre_libre(a["perfil"]["nombre"], per.indice()["perfiles"])}


# ====================================================================== importar: aplicar y deshacer
def _dir_deshacer(per):
    return os.path.join(per.dir, ".deshacer")


def _remapear(c, ex, mapa):
    """Cambia en la cartera y los avisos el id de un análisis del archivo por el del análisis que tú ya tienes."""
    if not mapa:
        return
    for o in c["operaciones"]:
        if o.get("analisis") in mapa:
            o["analisis"] = mapa[o["analisis"]]
    c["objetivos"] = {mapa.get(k, k): v for k, v in c["objetivos"].items()}
    ex["avisos"] = {mapa.get(k, k): v for k, v in ex["avisos"].items()}


def importar(per, obj, modo="nuevo", destino=None, analisis=None, Clase=None):
    """Aplica el archivo. modo «nuevo» crea un perfil (con todos los análisis que trae el archivo); «actualizar» reemplaza
    los datos de `destino` (mismo origen). Al actualizar, `analisis` = ids del archivo que la persona aceptó traer (los
    nuevos y, si los marcó, los más recientes): un análisis tuyo más reciente o hecho por tu cuenta NUNCA se pisa.
    Deja lo necesario para deshacer."""
    app = _app(Clase)
    a = validar_archivo(obj, app)
    if modo not in ("nuevo", "actualizar"):
        raise ErrorPerfil("Dime si lo abro como perfil nuevo o si actualizo uno que ya tienes.")
    if a["analisis"] and Clase is None:
        raise ErrorPerfil("No puedo traer análisis sin el programa completo.", 501)
    c, ex = a["cartera"], a["extras"]
    bib = None
    if modo == "actualizar":
        bib = per.biblioteca(per.perfil(destino)["id"] if destino else "", Clase) if destino else None
        if bib is None:
            raise ErrorPerfil("Dime qué perfil actualizo.")
        comp = {x["id"]: x for x in comparar_analisis(a["analisis"], bib)}
        pedidos = {i for i in (analisis if isinstance(analisis, list) else []) if isinstance(i, str)}
        traer = [x for x in a["analisis"] if x["id"] in pedidos and comp[x["id"]]["estado"] in ("nuevo", "archivo_mas_nuevo", "distinto")]
        _remapear(c, ex, {i: f["local"] for i, f in comp.items() if f["estado"] == "otro_local" and f["local"]})
    else:
        comp = {x["id"]: {"id": x["id"], "estado": "nuevo", "local": None} for x in a["analisis"]}
        traer = list(a["analisis"])
    with per._lock:
        antes = per.indice()["activo"]
        dd = _dir_deshacer(per)
        tmp = dd + ".nuevo"
        shutil.rmtree(tmp, ignore_errors=True)
        os.makedirs(os.path.join(tmp, "analisis"), exist_ok=True)
        diario = {"formato": FORMATO, "fecha": _ahora(), "modo": modo, "activo_antes": antes, "perfil": None, "nombre": a["perfil"]["nombre"],
                  "creados": [], "reemplazados": [], "estado": "aplicando"}
        if modo == "actualizar":
            p = per.perfil(destino) if destino else None
            if p is None or not a["perfil"]["origen"] or p["origen"] != a["perfil"]["origen"]:
                raise ErrorPerfil("Ese perfil no viene del mismo origen que el archivo: ábrelo como perfil nuevo.", 409)
            if not a["montos"]:
                raise ErrorPerfil("Este archivo viene sin montos: solo se puede abrir como perfil nuevo.", 409)
            cart = per.cartera(p["id"])
            diario.update({"perfil": p["id"], "nombre": p["nombre"]})
            _escribir(os.path.join(tmp, "cartera.json"), _json(cart.leer()))
            _escribir(os.path.join(tmp, "extras.json"), _json(limpiar_extras(_leer(per._ruta_extras(p["id"])))))
            if a["config"] is not None:                    # --- comparativo v1: sus tableros y comparativos de antes, para deshacer
                previo = app.config_leer(per.raiz_de(p["id"]))
                _escribir(os.path.join(tmp, "config.json"), _json({k: previo[k] for k in ("tableros", "comparativos") if k in previo}))
        # lo que se va a reemplazar en la biblioteca se copia ANTES de tocar nada
        for n, x in enumerate(traer):
            if comp[x["id"]]["estado"] != "nuevo":
                try:
                    _, mio = bib.leer(x["id"], solo_id=True)
                except Exception:  # noqa: BLE001
                    continue
                _escribir(os.path.join(tmp, "analisis", "%d.json" % n), _json(mio))
                diario["reemplazados"].append({"id": x["id"], "copia": "%d.json" % n})
            else:
                diario["creados"].append({"id": x["id"]})
        _escribir(os.path.join(tmp, "diario.json"), _json(diario))
        shutil.rmtree(dd, ignore_errors=True)
        os.replace(tmp, dd)
        # --- a partir de aquí se aplica; si se corta, «deshacer» regresa todo con lo que ya quedó copiado
        if modo == "nuevo":
            p = per.crear(a["perfil"]["nombre"], a["perfil"]["color"] or "", a["perfil"]["tipo"], cartera=c, origen=a["perfil"]["origen"],
                          importado={"fecha": _ahora(), "archivo": a["creado"]}, activar=True)
            diario["perfil"], diario["nombre"] = p["id"], p["nombre"]
            _escribir(os.path.join(dd, "diario.json"), _json(diario))
            per.guardar_extras(p["id"], ex, conservar=False)
            if a["config"] and (a["config"]["tableros"] or a["config"]["comparativos"]):
                app.config_comparativo_poner(per.raiz_de(p["id"]), a["config"])
            bib = per.biblioteca(p["id"], Clase) if traer else None
        else:
            cart.guardar(c)                                        # la cartera anterior queda además en sus versiones
            per.guardar_extras(p["id"], ex, conservar=False)
            if a["config"] is not None:
                app.config_comparativo_poner(per.raiz_de(p["id"]), a["config"])
            d = per.indice()
            for m in d["perfiles"]:
                if m["id"] == p["id"]:
                    m["importado"] = {"fecha": _ahora(), "archivo": a["creado"]}
            per._guardar_indice(d)
        hechos, fallos = [], []
        for x in traer:
            datos = dict(x)
            try:
                if datos.get("carpeta"):
                    datos["carpeta"] = bib._canonica(datos["carpeta"])
            except Exception:  # noqa: BLE001 — una carpeta con nombre no válido: va a la raíz
                datos["carpeta"] = ""
            try:
                r = bib.guardar(datos, tocar=False)
                hechos.append(x["id"])
                for k in diario["creados"] + diario["reemplazados"]:
                    if k["id"] == x["id"]:
                        k["sello"] = r.get("sello")
            except Exception as e:  # noqa: BLE001 — un análisis que no entra no tumba la importación
                fallos.append("%s: %s" % (x.get("ticker") or x["id"], getattr(e, "mensaje", None) or e))
        diario["creados"] = [k for k in diario["creados"] if k["id"] in hechos]
        diario["reemplazados"] = [k for k in diario["reemplazados"] if k["id"] in hechos]
        diario["estado"] = "listo"
        _escribir(os.path.join(dd, "diario.json"), _json(diario))
    conservados = [f for f in comp.values() if f["estado"] in ("local_mas_nuevo", "otro_local") or (f["estado"] in ("archivo_mas_nuevo", "distinto") and f["id"] not in hechos)]
    return {"ok": True, "modo": modo, "perfil": p["id"], "nombre": p["nombre"], "analisis_traidos": len(hechos), "analisis_conservados": len(conservados),
            "avisos": fallos, "mensaje": ("Perfil «%s» creado con lo que trae el archivo." if modo == "nuevo" else "Perfil «%s» actualizado con el archivo.") % p["nombre"]
            + (" Se %s." % ("agregó 1 análisis" if len(hechos) == 1 else "agregaron o actualizaron %d análisis" % len(hechos)) if hechos else "")
            + (" %s tuyos se quedaron como estaban." % _n(len(conservados), "análisis", "análisis") if conservados else "")}


def deshacer_pendiente(per):
    """Lo que se puede deshacer (o None): {fecha, modo, nombre, texto}."""
    d = _leer(os.path.join(_dir_deshacer(per), "diario.json"))
    if not isinstance(d, dict) or d.get("modo") not in ("nuevo", "actualizar"):
        return None
    n = len(d.get("creados") or []) + len(d.get("reemplazados") or [])
    texto = ("Quitar el perfil «%s» que importaste" if d["modo"] == "nuevo" else "Regresar «%s» a como estaba antes de actualizarlo") % _texto(d.get("nombre"), 40)
    return {"fecha": _texto(d.get("fecha"), 19), "modo": d["modo"], "nombre": _texto(d.get("nombre"), 40),
            "texto": texto + (" y regresar %s" % _n(n, "análisis", "análisis") if n else "") + "."}


def deshacer(per, Clase):
    """Deshace la última importación con lo que se copió antes de aplicarla."""
    with per._lock:
        dd = _dir_deshacer(per)
        d = _leer(os.path.join(dd, "diario.json"))
        if not isinstance(d, dict) or d.get("modo") not in ("nuevo", "actualizar"):
            raise ErrorPerfil("No hay ninguna importación que deshacer.", 404)
        notas = []
        pid = d.get("perfil")
        idx = per.indice()
        existe = isinstance(pid, str) and any(p["id"] == pid for p in idx["perfiles"])
        if d["modo"] == "nuevo":
            if existe:
                for p in idx["perfiles"]:
                    if p["id"] == pid and not p["borrado"]:
                        p["borrado"] = _ahora()
                vivos = [p["id"] for p in idx["perfiles"] if not p["borrado"]]
                if idx["activo"] == pid or idx["activo"] not in vivos:
                    idx["activo"] = d.get("activo_antes") if d.get("activo_antes") in vivos else (vivos[0] if vivos else RAIZ_ID)
                per._guardar_indice(idx)
                notas.append("El perfil importado quedó en la papelera de perfiles.")
        elif existe:
            previa = _leer(os.path.join(dd, "cartera.json"))
            if isinstance(previa, dict):
                per.cartera(pid).guardar(previa)
                per.guardar_extras(pid, _leer(os.path.join(dd, "extras.json")) or {}, conservar=False)
                conf, app = _leer(os.path.join(dd, "config.json")), _app(Clase)
                if isinstance(conf, dict) and app is not None:     # --- comparativo v1: lo que no tenía antes, se quita
                    app.config_comparativo_poner(per.raiz_de(pid), {k: conf.get(k) for k in ("tableros", "comparativos")})
                notas.append("Tu perfil volvió a como estaba antes de actualizarlo.")
        bib = per.biblioteca(pid, Clase) if (existe and d["modo"] == "actualizar" and Clase is not None) else None
        sellos = bib.sellos() if bib is not None else {}
        for k in (d.get("reemplazados") or []) if bib is not None else []:
            prev = _leer(os.path.join(dd, "analisis", os.path.basename(str(k.get("copia") or ""))))
            if not isinstance(prev, dict) or not isinstance(prev.get("id"), str):
                continue
            if k.get("sello") and sellos.get(prev["id"]) not in (None, str(k["sello"])):
                notas.append("%s lo cambiaste después de importar: lo dejé como está." % (prev.get("ticker") or prev["id"]))
                continue
            try:
                bib.guardar(prev, tocar=False)
            except Exception as e:  # noqa: BLE001
                notas.append("No pude regresar %s: %s" % (prev.get("ticker") or prev["id"], getattr(e, "mensaje", None) or e))
        for k in (d.get("creados") or []) if bib is not None else []:
            i = k.get("id")
            if not isinstance(i, str) or i not in sellos:
                continue
            if k.get("sello") and sellos[i] != str(k["sello"]):
                notas.append("Un análisis que llegó con el archivo lo cambiaste después: lo dejé en tu archivero.")
                continue
            try:
                bib.borrar(i, solo_id=True)
            except Exception:  # noqa: BLE001
                pass
        hecho = dd + ".hecho"
        shutil.rmtree(hecho, ignore_errors=True)
        try:
            os.replace(dd, hecho)
        except OSError:
            shutil.rmtree(dd, ignore_errors=True)
        return {"ok": True, "modo": d["modo"], "perfil": pid, "notas": notas, "mensaje": "Importación deshecha. " + " ".join(notas)}


# ====================================================================== servidor
def de_servidor(srv):
    """Los perfiles de la instalación de ESTE servidor (se crean una vez). `srv` puede ser el servidor o una Vista."""
    real = object.__getattribute__(srv, "_real") if isinstance(srv, Vista) else srv
    raiz = raiz_instalacion(real.__dict__["biblioteca"].raiz)
    per = real.__dict__.get("perfiles")
    if per is None or per.raiz != raiz:
        per = real.perfiles = Perfiles(raiz)
    return per


def vista_de_peticion(h):
    """Al empezar cada petición: deja en `h.server` el servidor visto desde el perfil activo y en `h.mw_perfil` sus datos.
    Con un solo perfil («Personal») `h.server` es el servidor de siempre: nada cambia."""
    real = getattr(h, "_mw_real", None)
    if real is None:
        real = h._mw_real = h.server
    per = de_servidor(real)
    p = per.activo()
    h.mw_perfil = p
    base = real.__dict__["biblioteca"]
    if p["id"] == RAIZ_ID and os.path.normcase(os.path.abspath(base.raiz)) == os.path.normcase(per.raiz):
        h.server = real
        if getattr(base, "raiz_instalacion", None) is None:
            base.raiz_instalacion, base.perfil = per.raiz, RAIZ_ID
    else:
        h.server = per.vista(real, p, type(base))
    return p


LIBRES = ("perfiles", "estado", "apagar", "tema")      # rutas que no son de un perfil


def rechaza(h, r):
    """La app dice en cada petición de qué perfil cree que es (encabezado X-MW-Perfil). Si ya no es el activo (se cambió
    en otra ventana), se contesta 409 y no se toca nada: así nada de un perfil se guarda en otro. True = ya se contestó."""
    pedido = h.headers.get("X-MW-Perfil")
    p = getattr(h, "mw_perfil", None)
    if not pedido or p is None or pedido == p["id"] or (r and r[0] in LIBRES):
        return False
    h._json(409, {"ok": False, "perfil_cambio": True, "activo": p["id"],
                  "error": "El perfil activo cambió en otra ventana (ahora es «%s»). Vuelve a cargar la página." % p["nombre"]})
    return True


def biblioteca_activa(bib):
    """Para los comandos, la terminal y el conector de tu IA: la Biblioteca del perfil activo de esa instalación."""
    per = Perfiles(raiz_instalacion(bib.raiz))
    try:
        p = per.activo()
    except ErrorPerfil:
        return bib
    if os.path.normcase(os.path.abspath(bib.raiz)) == os.path.normcase(per.raiz_de(p["id"])):     # ya es la del perfil activo
        bib.raiz_instalacion, bib.perfil, bib.perfil_nombre = per.raiz, p["id"], p["nombre"]
        return bib
    b = type(bib)(per.raiz_de(p["id"]))
    b.raiz_instalacion, b.perfil, b.perfil_nombre = per.raiz, p["id"], p["nombre"]
    return b


def atiende(r):
    return bool(r) and r[0] == "perfiles"


def tarjetas(per, vivo_de=None, PAT=None, Clase=None):
    """Una tarjeta por perfil con su total (con lo que ya se sabe de precios; lo que falta se encarga sin esperar).
    vivo_de(perfil) → la memoria de precios de ese perfil (o None)."""
    d = per.indice()
    out = []
    for p in d["perfiles"]:
        if p["borrado"]:
            continue
        t = {"id": p["id"], "nombre": p["nombre"], "color": p["color"], "iniciales": p["iniciales"], "tipo": p["tipo"], "activo": p["id"] == d["activo"],
             "cuentas": 0, "posiciones": 0, "operaciones": 0, "empresas": None, "residencia": None, "moneda": None, "total_local": None, "completo": False, "error": "",
             "sin_montos": False, "importado": p.get("importado")}
        try:
            c = per.cartera(p["id"]).leer()
            res = CAR.resumen(c)
            t.update({"cuentas": len(c["cuentas"]), "posiciones": len(res["posiciones"]), "operaciones": len(c["operaciones"]),
                      "residencia": c["perfil"]["residencia"], "moneda": CAR.moneda_local(c)})
            if Clase is not None:
                t["empresas"] = len(per.biblioteca(p["id"], Clase).escanear()[1])
            vivo = vivo_de(p) if vivo_de is not None else None
            if vivo is not None and PAT is not None:
                PAT.preparar(c, vivo)
                pat = PAT.cuentas(c, vivo, res)["patrimonio"]
                t.update({"total_local": pat["total_local"], "completo": bool(pat["completo"])})
            elif not c["cuentas"]:
                t.update({"total_local": 0.0, "completo": True})
            t["sin_montos"] = per.extras(p["id"])["sin_montos"]
        except CAR.ErrorCartera as e:
            t["error"] = e.mensaje
        out.append(t)
    return out


def estado(per, vivo_de=None, PAT=None, Clase=None):
    d = per.indice()
    act = per.activo()
    vivo = vivo_de(act) if vivo_de is not None else None
    return {"ok": True, "formato": FORMATO, "activo": d["activo"], "practica": act["tipo"] == "practica", "tipos": TIPOS,
            "perfiles": tarjetas(per, vivo_de, PAT, Clase),
            "papelera": [{k: p[k] for k in ("id", "nombre", "color", "iniciales", "tipo", "borrado")} for p in d["perfiles"] if p["borrado"]],
            "deshacer": deshacer_pendiente(per), "extras": per.extras(d["activo"]), "recuperado": bool(per.recuperado),
            "siguiente": vivo.siguiente() if vivo is not None else 60, "pendientes": vivo.pendientes() if vivo is not None else 0}


def rutas(h, metodo, r, qv, solo, mw):
    """Las rutas /api/perfiles… (ver src/CONTRATO_perfiles_v1.md). `h` = el manejador HTTP de mw.py."""
    real = getattr(h, "_mw_real", None) or h.server
    per = de_servidor(real)
    Clase = type(real.__dict__["biblioteca"])
    RV2 = mw._modulo("rutas_v2")
    PAT = getattr(RV2, "PAT", None)

    class _Pet:                                      # lo mínimo de una petición, para pedirle a rutas_v2 la memoria de un perfil
        def __init__(self, server):
            self.server = server

    def vivo_de(p):
        if RV2 is None:
            return None
        try:
            base = real.__dict__["biblioteca"]
            srv = real if (p["id"] == RAIZ_ID and os.path.normcase(os.path.abspath(base.raiz)) == os.path.normcase(per.raiz)) else per.vista(real, p, Clase)
            return RV2._estado(_Pet(srv))[1]["vivo"]
        except Exception:  # noqa: BLE001 — sin el Inicio v2 las tarjetas salen sin total
            return None

    def todo(extra=None):
        return h._json(200, dict(estado(per, vivo_de, PAT, Clase), **(extra or {})))

    def cuerpo(tope=1024 * 1024):
        try:
            n = int(h.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        if n > tope:
            raise mw.MWError("Ese archivo es demasiado grande para ser un perfil (máximo %d MB)." % (tope // (1024 * 1024)) if tope >= MAX_ARCHIVO
                             else "Esa petición es demasiado grande.", 413)
        c = h._cuerpo()
        if not isinstance(c, dict):
            raise mw.MWError("Falta el contenido (JSON).")
        return c

    try:
        if r == ["perfiles"]:
            if metodo == "GET":
                return todo()
            solo("GET", "POST")
            c = cuerpo()
            p = per.crear(c.get("nombre"), c.get("color"), c.get("tipo") or "real", activar=bool(c.get("activar")), traer=c.get("traer"),
                          Clase=Clase, plantilla=mw.analisis_nuevo("", "x", "", "USD", 1))
            return todo({"creado": p["id"]})
        if r == ["perfiles", "previa"]:
            solo("POST")
            return h._json(200, previa(per, cuerpo().get("traer"), Clase))
        if r == ["perfiles", "importar", "revisar"]:
            solo("POST")
            return h._json(200, revisar(per, cuerpo(MAX_ARCHIVO), Clase))
        if r == ["perfiles", "importar"]:
            solo("POST")
            c = cuerpo(MAX_ARCHIVO)
            res = importar(per, c.get("archivo"), c.get("modo") or "nuevo", c.get("destino"), c.get("analisis"), Clase)
            return todo({"importado": res})
        if r == ["perfiles", "importar", "deshacer"]:
            solo("POST")
            return todo({"deshecho": deshacer(per, Clase)})
        if len(r) == 2:
            solo("PATCH", "PUT", "DELETE")
            if metodo == "DELETE":
                return todo({"borrado": per.borrar(r[1])["borrado"]["id"]})
            c = cuerpo()
            per.cambiar(r[1], c.get("nombre"), c.get("color"), c.get("iniciales"))
            return todo()
        if len(r) == 3 and r[2] == "activar":
            solo("POST")
            per.activar(r[1])
            return todo()
        if len(r) == 3 and r[2] == "restaurar":
            solo("POST")
            per.restaurar(r[1])
            return todo({"restaurado": r[1]})
        if len(r) == 3 and r[2] == "extras":
            solo("GET", "PUT")
            per.perfil(r[1], con_borrados=True)
            if metodo == "PUT":
                return h._json(200, dict(per.guardar_extras(r[1], cuerpo()), ok=True))
            return h._json(200, dict(per.extras(r[1]), ok=True))
        if len(r) == 3 and r[2] == "exportar":
            solo("GET")
            si = lambda k: (qv(k) or "0") in ("1", "true", "si", "sí")
            if si("resumen"):
                return h._json(200, resumen_exportar(per, r[1], per.biblioteca(per.perfil(r[1])["id"], Clase)))
            d = exportar(per, r[1], per.biblioteca(per.perfil(r[1])["id"], Clase), con_analisis=si("analisis"), solo_estructura=si("sin_montos"), version_programa=getattr(mw, "VERSION_APP", ""))
            nombre = mw._nombre_archivo(d["perfil"]["nombre"]) + EXT_ARCHIVO
            return h._enviar(200, json.dumps(mw.limpiar(d), ensure_ascii=False, indent=1).encode("utf-8"), "application/json; charset=utf-8",
                             {"Content-Disposition": 'attachment; filename="%s"' % nombre})
    except ErrorPerfil as e:
        raise mw.MWError(e.mensaje, e.status)
    except CAR.ErrorCartera as e:
        raise mw.MWError(e.mensaje, e.status)
    raise mw.NoEncontrado("No existe /api/%s." % "/".join(r))
