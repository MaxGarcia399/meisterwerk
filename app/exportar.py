# -*- coding: utf-8 -*-
"""Descargas de Meisterwerk (exportar v1): un documento HTML a PDF y «todo en una carpeta» en un .zip.

Rutas (mw.py las pasa aquí con `rutas(manejador, metodo, r, qv, solo)`; devuelve True si contestó):

  GET  /api/pdf/capacidad              {ok, pdf: bool, navegador: "Microsoft Edge"|"Google Chrome"|…|null}
  POST /api/pdf                        {html, nombre} → application/pdf (adjunto). Sin navegador: 501
                                       {ok: false, sin_navegador: true, error} (la app usa entonces «Imprimir»).
  GET  /api/exportar/resumen?carpeta=…|id=…   qué traería la descarga (empresas, Mi tesis, tesis de la IA, PDF sí/no)
  POST /api/exportar                   {tipo: "empresa"|"carpeta", id | carpeta, incluir: {analisis, tesis, tesis_ia,
                                       comparativo}, comparativo: <lo mismo que POST /api/comparativo/excel>,
                                       tesis: {<id>: "<HTML de Mi tesis>"}} → application/zip (adjunto):
        <Carpeta>/00 Comparativo <Carpeta>.xlsx
        <Carpeta>/<TICKER>/<TICKER> · Análisis.xlsx
        <Carpeta>/<TICKER>/<TICKER> · Mi tesis.pdf            (sin navegador: .html)
        <Carpeta>/<TICKER>/Tesis IA/<TICKER> · Tesis IA · <modelo> · <fecha>.pdf
        <Carpeta>/LEEME.txt

El PDF lo hace un navegador Chromium que ya esté instalado (Edge, Chrome, Chromium o Brave), en modo sin ventana y
aislado: el HTML va a una carpeta temporal nueva con un perfil nuevo; se le antepone una política de seguridad (CSP)
que no deja correr scripts ni cargar nada de fuera (solo imágenes, estilos y letras incrustados como data:); además se
le quitan las etiquetas <meta http-equiv> (una de «refresh» podría llevarlo a otro archivo) y el navegador arranca
con toda la red apagada (nombres → NOTFOUND y todo, incluso 127.0.0.1, a un proxy que no existe). Tiempo máximo por
documento, se mata el árbol de procesos si se pasa, topes de tamaño a la entrada y a la salida, y se borra lo temporal.

Nota: `--blink-settings=scriptEnabled=false` NO sirve: con él, el modo sin ventana nuevo de Chrome/Edge ya no imprime
(lo comprobé: termina sin error y sin PDF). Por eso los scripts se apagan con la CSP.

Solo biblioteca estándar. Las tesis de la IA salen de `tesis_ia.listar(bib, tk)` y `tesis_ia.documento_html(bib, tk,
corrida)` si ese módulo existe; si no, se omiten sin avisar.
"""
import datetime
import io
import os
import pathlib
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
import zipfile
from concurrent.futures import Future, ThreadPoolExecutor

MB = 1024 * 1024
MAX_HTML = 30 * MB                 # un documento HTML (Mi tesis, una tesis de la IA, POST /api/pdf)
MAX_PDF = 100 * MB                 # lo que puede devolver el navegador por documento
MAX_CUERPO_PDF = 40 * MB           # POST /api/pdf (el JSON escapa comillas y saltos: un poco más que MAX_HTML)
MAX_CUERPO_EXPORTAR = 60 * MB      # POST /api/exportar (no pasa del tope general de mw.py, 64 MB)
MAX_ZIP = 400 * MB                 # todo lo que lleva el .zip, sin comprimir (se cuenta parte por parte)
MAX_EMPRESAS = 200                 # empresas en una descarga
MAX_TESIS_IA = 30                  # tesis de la IA por empresa
TIEMPO_PDF = 60                    # s por documento
TIEMPO_TOTAL_PDF = 300             # s para todos los PDF de una descarga; lo que no alcance va en HTML
HILOS_PDF = 3                      # navegadores a la vez (en toda la app)
VENTANA_PDF = 4                    # documentos que se convierten por adelantado mientras se escribe el .zip
ZIP_EN_MEMORIA = 32 * MB           # el .zip se arma en memoria hasta este tamaño; después, en un archivo temporal
LARGO_CARPETA, LARGO_EMPRESA, LARGO_MODELO, LARGO_NOMBRE = 40, 24, 30, 120

ZIP_MIME = "application/zip"
XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
INCLUIR = ("analisis", "tesis", "tesis_ia", "comparativo")
_TERMINADAS = {"lista", "listo", "terminada", "terminado", "completa", "completada", "hecha", "final", "cerrada"}
MESES = ("ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic")

_CUPO = threading.BoundedSemaphore(HILOS_PDF)


class SinNavegador(Exception):
    """No hay Edge, Chrome, Chromium ni Brave en esta computadora."""


class ErrorPDF(Exception):
    """El navegador no pudo convertir el documento (el mensaje es para la persona)."""

    def __init__(self, mensaje, tiempo_agotado=False):
        Exception.__init__(self, mensaje)
        self.mensaje = mensaje
        self.tiempo_agotado = tiempo_agotado


def _mw():
    """El módulo mw (se pide hasta que hace falta, como en tesis.py)."""
    m = sys.modules.get("mw")
    if m is None:
        import importlib
        m = importlib.import_module("mw")
    return m


# ---------------------------------------------------------------------------
# El navegador
# ---------------------------------------------------------------------------

_WIN = (("Microsoft Edge", ("Microsoft", "Edge", "Application", "msedge.exe")),
        ("Google Chrome", ("Google", "Chrome", "Application", "chrome.exe")),
        ("Chromium", ("Chromium", "Application", "chrome.exe")),
        ("Brave", ("BraveSoftware", "Brave-Browser", "Application", "brave.exe")))
_MAC = (("Google Chrome", "Google Chrome.app/Contents/MacOS/Google Chrome"),
        ("Microsoft Edge", "Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
        ("Chromium", "Chromium.app/Contents/MacOS/Chromium"),
        ("Brave", "Brave Browser.app/Contents/MacOS/Brave Browser"))
_LINUX = (("Google Chrome", ("google-chrome", "google-chrome-stable")),
          ("Chromium", ("chromium", "chromium-browser")),
          ("Microsoft Edge", ("microsoft-edge", "microsoft-edge-stable")),
          ("Brave", ("brave-browser", "brave")))


def _ejecutable(ruta):
    return bool(ruta) and os.path.isfile(ruta) and (os.name == "nt" or os.access(ruta, os.X_OK))


def candidatos():
    """[(nombre, ruta)] donde podría estar un navegador Chromium en este sistema, en orden de preferencia."""
    out = []
    if os.name == "nt":
        bases = []
        for k in ("PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMW6432", "LOCALAPPDATA"):
            v = os.environ.get(k)
            if v and os.path.normcase(v) not in [os.path.normcase(b) for b in bases]:
                bases.append(v)
        for nombre, partes in _WIN:
            out += [(nombre, os.path.join(b, *partes)) for b in bases]
    elif sys.platform == "darwin":
        for nombre, rel in _MAC:
            out += [(nombre, os.path.join(b, rel)) for b in ("/Applications", os.path.expanduser("~/Applications"))]
    else:
        for nombre, comandos in _LINUX:
            out += [(nombre, shutil.which(c)) for c in comandos]
    return [(n, r) for n, r in out if r]


def buscar_navegador():
    """{"nombre", "ruta"} del primer navegador que sirve, o None. MEISTERWERK_NAVEGADOR (ruta) elige uno a mano;
    MEISTERWERK_SIN_PDF=1 apaga la conversión (la app usa entonces «Imprimir»)."""
    if os.environ.get("MEISTERWERK_SIN_PDF"):
        return None
    propio = os.environ.get("MEISTERWERK_NAVEGADOR")
    if propio:
        return {"nombre": "Navegador elegido", "ruta": propio} if _ejecutable(propio) else None
    for nombre, ruta in candidatos():
        if _ejecutable(ruta):
            return {"nombre": nombre, "ruta": ruta}
    return None


def capacidad():
    nav = buscar_navegador()
    return {"ok": True, "pdf": nav is not None, "navegador": nav["nombre"] if nav else None}


# ---------------------------------------------------------------------------
# El HTML que entra al navegador
# ---------------------------------------------------------------------------

CSP = ("default-src 'none'; img-src data:; style-src 'unsafe-inline' data:; font-src data:; media-src 'none'; "
       "script-src 'none'; object-src 'none'; frame-src 'none'; child-src 'none'; worker-src 'none'; connect-src 'none'; "
       "manifest-src 'none'; base-uri 'none'; form-action 'none'")
CABEZA = '<meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="%s">' % CSP
_RE_META = re.compile(r"<meta(?=[\t\n\f\r />])", re.I)
_ESP = "\t\n\f\r "


def _despues_del_doctype(s):
    """Índice justo después del <!DOCTYPE …> del principio (saltando BOM, espacios y comentarios); si no hay, el
    principio (después del BOM). Sin expresiones regulares: un texto raro no la hace tardar."""
    i = 1 if s.startswith("\ufeff") else 0
    inicio, n = i, len(s)
    while i < n:
        while i < n and s[i] in _ESP:
            i += 1
        if s.startswith("<!--", i):
            f = s.find("-->", i + 4)
            if f < 0:
                return inicio
            i = f + 3
            continue
        if s[i:i + 9].lower() == "<!doctype":
            f = s.find(">", i + 9)
            return inicio if f < 0 else f + 1
        return inicio
    return inicio


def _etiqueta(s, i):
    """(fin, nombres de atributos, cerrada) de la etiqueta que empieza en s[i] («<meta»), leída como la lee un
    navegador (HTML5: las comillas abren un valor solo después de «=»). fin = índice después del «>»; si no se cierra,
    len(s) y cerrada=False (el navegador la tira junto con todo lo que sigue)."""
    n, j, nombres = len(s), i + 5, []
    while j < n:
        c = s[j]
        if c in _ESP or c == "/":
            j += 1
            continue
        if c == ">":
            return j + 1, nombres, True
        k = j + 1                       # nombre del atributo (su primer carácter puede ser «=» o una comilla)
        while k < n and s[k] not in _ESP + "/>=":
            k += 1
        nombres.append(s[j:k].lower())
        j = k
        while j < n and s[j] in _ESP:
            j += 1
        if j < n and s[j] == "=":
            j += 1
            while j < n and s[j] in _ESP:
                j += 1
            if j < n and s[j] in "\"'":
                f = s.find(s[j], j + 1)
                j = n if f < 0 else f + 1
            else:
                while j < n and s[j] not in _ESP + ">":
                    j += 1
    return n, nombres, False


def quitar_meta_http_equiv(s):
    """Quita toda etiqueta <meta …http-equiv…> (refresh, otra CSP, charset viejo). Lineal: un «<meta» dentro de otra
    etiqueta no se vuelve a leer. Se repite hasta que no queda ninguna, por si al quitar una se junta otra
    («<<meta http-equiv=x>meta http-equiv=refresh>»)."""
    for _ in range(50):
        partes, pos, salto, cambio = [], 0, 0, False
        for m in _RE_META.finditer(s):
            if m.start() < salto:
                continue
            fin, nombres, cerrada = _etiqueta(s, m.start())
            salto = fin
            if "http-equiv" in nombres:
                partes += [s[pos:m.start()], " "]
                pos, cambio = fin, True
            if not cerrada:
                break
        if not cambio:
            return s
        s = "".join(partes) + s[pos:]
    return _RE_META.sub("&lt;meta", s)


def preparar_html(html):
    """Los bytes (UTF-8) que abre el navegador: sin <meta http-equiv> del documento y con nuestra CSP al principio
    (después del <!DOCTYPE>, para no cambiar el modo de dibujo)."""
    s = quitar_meta_http_equiv(str(html))
    corte = _despues_del_doctype(s)
    s = s[:corte] + CABEZA + s[corte:]
    return s.encode("utf-8", "replace")


# ---------------------------------------------------------------------------
# HTML → PDF
# ---------------------------------------------------------------------------

def _argumentos(nav, perfil, salida, entrada):
    a = [nav["ruta"]] + list(nav.get("prefijo") or ()) + [
        "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check", "--disable-extensions",
        "--disable-component-extensions-with-background-pages", "--disable-background-networking", "--disable-sync",
        "--disable-default-apps", "--disable-component-update", "--disable-domain-reliability", "--disable-breakpad",
        "--metrics-recording-only", "--mute-audio", "--hide-scrollbars", "--user-data-dir=" + perfil,
        # toda la red apagada: los nombres no resuelven y todo (127.0.0.1 incluido: «<-loopback>») va a un proxy muerto
        "--host-resolver-rules=MAP * ~NOTFOUND", "--proxy-server=127.0.0.1:9", "--proxy-bypass-list=<-loopback>",
        "--no-pdf-header-footer", "--print-to-pdf=" + salida]
    if sys.platform == "darwin":
        a.append("--use-mock-keychain")        # que no pida el llavero de macOS
    elif os.name != "nt":
        a.append("--password-store=basic")
    return a + [pathlib.Path(entrada).as_uri()]


def _popen_kw():
    if os.name == "nt":
        return {"creationflags": 0x08000000 | 0x00000200}   # CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP
    return {"start_new_session": True}


def _matar(p):
    """Mata el navegador y todo lo que abrió."""
    if os.name == "nt":
        tk = os.path.join(os.environ.get("SystemRoot") or r"C:\Windows", "System32", "taskkill.exe")
        try:
            subprocess.run([tk if os.path.isfile(tk) else "taskkill", "/F", "/T", "/PID", str(p.pid)], stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20, creationflags=0x08000000)
        except (OSError, subprocess.SubprocessError):
            pass
    else:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except OSError:
            pass
    try:
        p.kill()
    except OSError:
        pass
    try:
        p.wait(timeout=10)
    except subprocess.TimeoutExpired:
        pass


def _borrar(d):
    for i in range(6):
        shutil.rmtree(d, ignore_errors=True)
        if not os.path.exists(d):
            return
        time.sleep(0.2 * (i + 1))   # en Windows un proceso hijo puede soltar el perfil un instante después


def _imprimir(nav, datos, tiempo=None):
    """Los bytes del PDF de `datos` (HTML ya preparado) con el navegador `nav`. Lanza ErrorPDF."""
    tiempo = float(TIEMPO_PDF if tiempo is None else tiempo)
    if not _CUPO.acquire(timeout=max(1.0, tiempo)):
        raise ErrorPDF("Hay demasiados documentos convirtiéndose a PDF al mismo tiempo; intenta de nuevo en un momento.")
    tmp = None
    try:
        tmp = tempfile.mkdtemp(prefix="mw-pdf-")
        entrada, salida, perfil = (os.path.join(tmp, n) for n in ("documento.html", "documento.pdf", "perfil"))
        os.mkdir(perfil)
        with open(entrada, "wb") as f:
            f.write(datos)
        with open(os.path.join(tmp, "navegador.log"), "wb") as log:
            try:
                p = subprocess.Popen(_argumentos(nav, perfil, salida, entrada), stdin=subprocess.DEVNULL, stdout=log,
                                     stderr=log, cwd=tmp, **_popen_kw())
            except OSError as e:
                raise ErrorPDF("No pude abrir %s para hacer el PDF: %s" % (nav.get("nombre") or "el navegador", e))
            try:
                p.wait(timeout=tiempo)
            except subprocess.TimeoutExpired:
                _matar(p)
                raise ErrorPDF("El navegador tardó más de %d s en hacer el PDF; lo detuve." % round(tiempo), tiempo_agotado=True)
        try:
            n = os.path.getsize(salida)
        except OSError:
            n = -1
        if n <= 0:
            _diagnostico(tmp, p.returncode)
            raise ErrorPDF("El navegador terminó sin hacer el PDF.")
        if n > MAX_PDF:
            raise ErrorPDF("El PDF salió demasiado grande (%d MB; máximo %d MB)." % (n // MB, MAX_PDF // MB))
        with open(salida, "rb") as f:
            pdf = f.read(MAX_PDF + 1)
        if not pdf.startswith(b"%PDF-") or len(pdf) > MAX_PDF:
            raise ErrorPDF("Lo que hizo el navegador no es un PDF.")
        return pdf
    finally:
        _CUPO.release()
        if tmp:
            _borrar(tmp)


def _diagnostico(tmp, rc):
    try:
        with open(os.path.join(tmp, "navegador.log"), "rb") as f:
            cola = f.read()[-600:].decode("utf-8", "replace")
    except OSError:
        cola = ""
    sys.stderr.write("[exportar] el navegador terminó (código %s) sin PDF. %s\n" % (rc, cola.strip()))


def _revisar_html(html, que="El documento"):
    if not isinstance(html, str) or not html.strip():
        raise ValueError("Falta `html`: el documento a convertir (texto HTML).")
    if len(html) > MAX_HTML or len(html.encode("utf-8", "replace")) > MAX_HTML:
        raise OverflowError("%s es demasiado grande (máximo %d MB)." % (que, MAX_HTML // MB))


def html_a_pdf(html, tiempo=None, navegador=None):
    """Los bytes del PDF de un documento HTML. Lanza SinNavegador, ErrorPDF, ValueError u OverflowError."""
    _revisar_html(html)
    nav = navegador or buscar_navegador()
    if nav is None:
        raise SinNavegador()
    return _imprimir(nav, preparar_html(html), tiempo)


class _Conversor:
    """Convierte documentos a PDF en paralelo (HILOS_PDF navegadores). Quien escribe el .zip pide los resultados en
    orden y solo deja VENTANA_PDF documentos adelantados: nunca están todos los PDF en memoria a la vez. Tiempo total
    TIEMPO_TOTAL_PDF y, si el navegador falla tres veces sin ningún PDF, ya no se insiste."""

    def __init__(self, nav):
        self.nav = nav
        self.fin = time.monotonic() + TIEMPO_TOTAL_PDF
        self.bien = self.mal = 0
        self.candado = threading.Lock()
        self.alto = threading.Event()
        self.ex = ThreadPoolExecutor(max_workers=HILOS_PDF) if nav is not None else None

    def lanzar(self, html):
        """Un futuro con (pdf o None, motivo); motivo «sin_navegador» si no hay navegador."""
        if self.ex is None:
            f = Future()
            f.set_result((None, "sin_navegador"))
            return f
        return self.ex.submit(self._uno, html)

    def _uno(self, html):
        if self.alto.is_set():
            return None, "se canceló la descarga"
        with self.candado:
            if self.mal >= 3 and not self.bien:
                return None, "El navegador no pudo hacer los PDF."
        resta = self.fin - time.monotonic()
        if resta < 5:
            return None, "Se acabó el tiempo para hacer los PDF (%d s)." % TIEMPO_TOTAL_PDF
        try:
            pdf = _imprimir(self.nav, preparar_html(html), min(TIEMPO_PDF, resta))
        except Exception as e:  # noqa: BLE001 — ese documento va en HTML; la descarga sigue
            with self.candado:
                self.mal += 1
            return None, e.mensaje if isinstance(e, ErrorPDF) else (str(e)[:200] or type(e).__name__)
        with self.candado:
            self.bien += 1
        return pdf, None

    def cerrar(self):
        self.alto.set()
        if self.ex is not None:
            self.ex.shutdown(wait=True, cancel_futures=True)


# ---------------------------------------------------------------------------
# Nombres de archivo
# ---------------------------------------------------------------------------

_MALOS = re.compile(r'[<>:"/\\|?*]')
_RESERVADOS = ({"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"} | {"COM%s" % i for i in "123456789¹²³"}
               | {"LPT%s" % i for i in "123456789¹²³"})


def nombre_seguro(texto, defecto="Sin nombre", largo=60):
    """Un trozo de ruta que sirve en Windows, macOS y Linux: sin / \\ : * ? " < > |, sin caracteres de control ni
    invisibles (p. ej. el que voltea el texto), sin puntos ni espacios al principio o al final (nada de «..»), sin
    nombres reservados de Windows y con tope de largo."""
    s = "".join("_" if unicodedata.category(ch) in ("Cc", "Cf", "Cs", "Co", "Zl", "Zp") else ch for ch in str(texto or ""))
    s = " ".join(_MALOS.sub("_", s).split()).strip(" ._")
    s = s[:largo].rstrip(" .")
    if not s:
        s = defecto
    base = s.split(".", 1)[0].strip().upper()
    if base in _RESERVADOS:
        s = "_" + s
    return s[:largo + 1]


def _libre(base, usados, ext="", largo=LARGO_NOMBRE):
    """«base»+ext (o «base (2)»+ext, «(3)»…) que no esté en `usados` (sin distinguir mayúsculas), con tope de largo;
    lo aparta."""
    base = base[:max(1, largo - len(ext) - 5)].rstrip(" .") or "Archivo"
    cand, i = base + ext, 1
    while cand.lower() in usados:
        i += 1
        cand = "%s (%d)%s" % (base, i, ext)
    usados.add(cand.lower())
    return cand


def _fecha_iso(v):
    """«AAAA-MM-DD» de una fecha ISO o de segundos/milisegundos desde 1970; '' si no se entiende."""
    if isinstance(v, bool) or v is None:
        return ""
    if isinstance(v, (int, float)):
        try:
            return datetime.datetime.fromtimestamp(v / 1000.0 if v > 1e11 else v).strftime("%Y-%m-%d")
        except (OverflowError, OSError, ValueError):
            return ""
    m = re.match(r"\s*(\d{4})-(\d{2})-(\d{2})", str(v))
    return "%s-%s-%s" % m.groups() if m else ""


def _fecha_larga(t):
    return "%d-%s-%d, %02d:%02d" % (t.tm_mday, MESES[t.tm_mon - 1], t.tm_year, t.tm_hour, t.tm_min)


# ---------------------------------------------------------------------------
# Qué entra: análisis, Mi tesis, tesis de la IA
# ---------------------------------------------------------------------------

def tiene_mi_tesis(a):
    v = a.get("tesisDoc") if isinstance(a, dict) else None
    if isinstance(v, str):
        return bool(v.strip())
    if isinstance(v, (dict, list)):
        return len(v) > 0
    return bool(v)


def _modulo_ia():
    m = _mw()._modulo("tesis_ia")
    if m is None or not callable(getattr(m, "listar", None)) or not callable(getattr(m, "documento_html", None)):
        return None
    return m


def _tk(TIA, a):
    """El ticker con que la Tesis guarda sus cosas (tesis.ticker_de); si no se puede, el del análisis."""
    for m in (TIA, _mw()._modulo("tesis")):
        f = getattr(m, "ticker_de", None)
        if callable(f):
            try:
                return f(a)
            except Exception:  # noqa: BLE001 — se intenta con lo siguiente
                pass
    return str(a.get("ticker") or a.get("id") or "")


def corridas_ia(TIA, bib, a):
    """Las tesis de la IA terminadas de un análisis: [{id, modelo, fecha}] (ordenadas); (lista, aviso o None)."""
    if TIA is None:
        return [], None
    try:
        lst = TIA.listar(bib, _tk(TIA, a))
    except Exception as e:  # noqa: BLE001 — una falla de la tesis de la IA no tumba la descarga
        return [], "No pude leer las tesis de la IA: %s" % (str(e)[:200] or type(e).__name__)
    if isinstance(lst, dict):
        lst = lst.get("corridas") or lst.get("tesis") or []
    out = []
    for c in (lst if isinstance(lst, (list, tuple)) else []):
        if not isinstance(c, dict):
            continue
        cid = c.get("id") or c.get("corrida")
        if not isinstance(cid, str) or not cid.strip():
            continue
        estado = str(c.get("estado") or "").strip().lower()
        if (estado and estado not in _TERMINADAS) or c.get("terminada") is False:
            continue
        modelo = c.get("modelo") or c.get("modelos")
        if isinstance(modelo, (list, tuple)):
            modelo = " + ".join(str(x) for x in modelo if x)
        fecha = ""
        for k in ("terminada", "fecha", "actualizada", "creada"):
            fecha = _fecha_iso(c.get(k))
            if fecha:
                break
        out.append({"id": cid, "modelo": str(modelo or "").strip(), "fecha": fecha})
    out.sort(key=lambda x: (x["fecha"], x["modelo"].lower(), x["id"]))
    return out[-MAX_TESIS_IA:], None          # si son muchas, las más recientes


def _html_ia(TIA, bib, a, cid):
    d = TIA.documento_html(bib, _tk(TIA, a), cid)
    if isinstance(d, dict):
        d = d.get("html")
    if isinstance(d, bytes):
        d = d.decode("utf-8", "replace")
    if not isinstance(d, str) or not d.strip():
        raise ValueError("no trae el documento")
    _revisar_html(d, "El documento")
    return d


def _carpeta(bib, nombre):
    """El nombre real de la carpeta («» = sin carpeta). 404 si no existe."""
    mw = _mw()
    if not isinstance(nombre, str):
        raise mw.MWError("`carpeta` debe ser el nombre de la carpeta (texto).")
    n = nombre.strip()
    if not n:
        return ""
    real = bib._carpeta_existente(n)
    if real is None:
        raise mw.NoEncontrado("No existe la carpeta «%s»." % n[:100])
    return real


def _seleccion(bib, tipo, valor):
    """(carpeta, [(entrada, análisis)], avisos) de lo que se va a descargar, en orden fijo."""
    mw = _mw()
    avisos = []
    if tipo == "empresa":
        if not isinstance(valor, str) or not valor.strip():
            raise mw.MWError("Falta `id`: el análisis que se descarga.")
        e, a = bib.leer(valor.strip(), solo_id=True)
        return e["carpeta"], [(e, a)], avisos
    carpeta = _carpeta(bib, valor)
    lista = bib.listar(carpeta=carpeta)
    if len(lista["analisis"]) > MAX_EMPRESAS:
        raise mw.MWError("La carpeta tiene %d empresas: son demasiadas para una sola descarga (máximo %d)."
                         % (len(lista["analisis"]), MAX_EMPRESAS))
    pref = (carpeta + "/").lower()
    for err in lista.get("errores") or []:
        arch = str(err.get("archivo") or "")
        if (carpeta and arch.lower().startswith(pref)) or (not carpeta and "/" not in arch):
            avisos.append("%s: %s" % (arch, err.get("error")))
    out = []
    for p in lista["analisis"]:
        try:
            out.append(bib.leer(p["id"], solo_id=True))
        except mw.MWError as ex:
            avisos.append("%s: %s" % (p.get("archivo") or p["id"], ex.mensaje))
    return carpeta, out, avisos


def _orden(par):
    e, a = par
    return (str(a.get("ticker") or "").upper() or "~", str(a.get("nombre") or "").lower(), str(a.get("id") or ""))


# ---------------------------------------------------------------------------
# GET /api/exportar/resumen
# ---------------------------------------------------------------------------

def resumen(bib, carpeta=None, id_=None):
    if id_ is not None:
        tipo, valor = "empresa", id_
    elif carpeta is not None:
        tipo, valor = "carpeta", carpeta
    else:
        raise _mw().MWError("Falta `carpeta` o `id`: qué se va a descargar.")
    nombre_carpeta, pares, avisos = _seleccion(bib, tipo, valor)
    pares.sort(key=_orden)
    TIA = _modulo_ia()
    empresas, n_mi, n_ia = [], 0, 0
    for e, a in pares:
        corr, aviso = corridas_ia(TIA, bib, a)
        mi = tiene_mi_tesis(a)
        n_mi += mi
        n_ia += len(corr)
        empresas.append({"id": a.get("id"), "ticker": a.get("ticker") or "", "nombre": a.get("nombre") or "",
                         "mi_tesis": mi, "tesis_ia": len(corr),
                         "tesis_ia_lista": [{"id": c["id"], "modelo": c["modelo"], "fecha": c["fecha"]} for c in corr]})
        if aviso:
            avisos.append("%s: %s" % (a.get("ticker") or a.get("id"), aviso))
    cap = capacidad()
    base = (pares[0][1].get("ticker") or pares[0][1].get("nombre")) if tipo == "empresa" else (nombre_carpeta or "Sin carpeta")
    return {"ok": True, "tipo": tipo, "carpeta": nombre_carpeta, "id": id_ if tipo == "empresa" else None,
            "nombre_zip": nombre_zip(base), "empresas": empresas,
            "conteos": {"empresas": len(empresas), "analisis": len(empresas), "mi_tesis": n_mi, "tesis_ia": n_ia},
            "tesis_ia_disponible": TIA is not None, "pdf": cap["pdf"], "navegador": cap["navegador"],
            "excel": _mw()._modulo("excel_export") is not None, "avisos": avisos,
            "maximos": {"empresas": MAX_EMPRESAS, "html_mb": MAX_HTML // MB, "cuerpo_mb": MAX_CUERPO_EXPORTAR // MB}}


def nombre_zip(base, cuando=None):
    t = time.localtime(cuando)
    b = "_".join(nombre_seguro(base, "Meisterwerk", LARGO_CARPETA).split())
    return "Meisterwerk_%s_%04d-%02d-%02d.zip" % (b, t.tm_year, t.tm_mon, t.tm_mday)


# ---------------------------------------------------------------------------
# POST /api/exportar
# ---------------------------------------------------------------------------

def _pedido(cuerpo):
    """El pedido revisado: (tipo, valor, incluir, comparativo, tesis). Errores → MWError (400/413)."""
    mw = _mw()
    if not isinstance(cuerpo, dict):
        raise mw.MWError('Falta el pedido: {"tipo": "empresa"|"carpeta", "id" o "carpeta", "incluir": {…}}.')
    tipo = cuerpo.get("tipo")
    if tipo not in ("empresa", "carpeta"):
        raise mw.MWError("`tipo` debe ser «empresa» o «carpeta».")
    valor = cuerpo.get("id") if tipo == "empresa" else (cuerpo.get("carpeta") if cuerpo.get("carpeta") is not None else "")
    inc = cuerpo.get("incluir")
    if inc is None:
        inc = {}
    if not isinstance(inc, dict):
        raise mw.MWError("`incluir` debe ser un objeto: {\"analisis\": true, \"tesis\": true, \"tesis_ia\": true, \"comparativo\": true}.")
    incluir = {k: bool(inc.get(k, True)) for k in INCLUIR}
    cmp_ = cuerpo.get("comparativo")
    if cmp_ is not None and not isinstance(cmp_, dict):
        raise mw.MWError("`comparativo` debe ser el mismo objeto que manda la app para su Excel ({titulo, hojas}).")
    tesis = cuerpo.get("tesis")
    if tesis is None:
        tesis = {}
    if not isinstance(tesis, dict):
        raise mw.MWError('`tesis` debe ser un objeto: {"<id del análisis>": "<HTML de Mi tesis>"}.')
    for k, v in tesis.items():
        if v is None:
            continue
        if not isinstance(v, str):
            raise mw.MWError("Mi tesis de «%s» debe llegar como HTML (texto)." % str(k)[:60])
        if len(v) > MAX_HTML or len(v.encode("utf-8", "replace")) > MAX_HTML:
            raise mw.MWError("Mi tesis de «%s» es demasiado grande (máximo %d MB)." % (str(k)[:60], MAX_HTML // MB), 413)
    return tipo, valor, incluir, cmp_, tesis


def _demasiado():
    return _mw().MWError("La descarga pasa de %d MB: elige menos empresas o quita algo de «incluir»." % max(1, MAX_ZIP // MB), 413)


class _Zip:
    """El .zip en un archivo temporal (en memoria hasta ZIP_EN_MEMORIA, después en disco). Cada parte entra en cuanto
    está lista y cuenta contra MAX_ZIP (sin comprimir): la que ya no cabe para todo con un 413."""

    def __init__(self, cuando):
        self.f = tempfile.SpooledTemporaryFile(max_size=ZIP_EN_MEMORIA, prefix="mw-zip-")
        self.z = zipfile.ZipFile(self.f, "w", zipfile.ZIP_DEFLATED)
        self.fecha = time.localtime(cuando)[:6]
        self.total = 0
        self.nombres = []

    def poner(self, ruta, datos):
        if not all(p and p.strip(" .") and not _MALOS.search(p) for p in ruta.split("/")):
            raise ValueError("ruta no válida dentro del .zip: %r" % ruta)   # no debería pasar: todo viene de nombre_seguro
        if self.total + len(datos) > MAX_ZIP:
            raise _demasiado()
        self.total += len(datos)
        zi = zipfile.ZipInfo(ruta, self.fecha)
        zi.compress_type = zipfile.ZIP_DEFLATED
        zi.external_attr = 0o644 << 16
        self.z.writestr(zi, datos)
        self.nombres.append(ruta)

    def cerrar(self):
        """(archivo al principio, tamaño). Quien lo recibe lo cierra (y con eso se borra)."""
        self.z.close()
        self.f.seek(0, 2)
        n = self.f.tell()
        self.f.seek(0)
        return self.f, n

    def tirar(self):
        for x in (self.z, self.f):
            try:
                x.close()
            except Exception:  # noqa: BLE001 — se está tirando por un error; que no lo tape otro
                pass


def armar_zip(bib, cuerpo, cuando=None):
    """(archivo con el .zip —al principio—, su tamaño, nombre del archivo). `cuerpo` es el JSON de POST /api/exportar.
    El archivo es temporal: ciérralo al terminar. Nada se arma por adelantado: cada Excel, PDF o HTML se escribe en el
    .zip en cuanto está listo (los PDF, con unos pocos adelantados en paralelo) y cuenta contra MAX_ZIP; si ya no cabe,
    se para ahí con un 413."""
    mw = _mw()
    cuando = time.time() if cuando is None else cuando
    tipo, valor, incluir, cmp_, tesis_html = _pedido(cuerpo)
    XL = mw._modulo("excel_export")
    datos_cmp = None
    if incluir["comparativo"] and cmp_ is not None:
        if XL is None:
            raise mw.MWError("Falta excel_export.py junto a mw.py.", 501)
        try:
            datos_cmp = XL.validar_mercado(cmp_)
        except XL.DatosInvalidos as e:
            raise mw.MWError("El comparativo no sirve: %s" % e)
    carpeta, pares, avisos = _seleccion(bib, tipo, valor)
    pares.sort(key=_orden)
    if incluir["tesis"]:                        # lo que mandó la app ya no cabe: ni se empieza
        ids = {a.get("id") for _, a in pares}
        if sum(len(v) for k, v in tesis_html.items() if k in ids and isinstance(v, str)) > MAX_ZIP:
            raise _demasiado()
    top = nombre_seguro(carpeta, "Sin carpeta", LARGO_CARPETA)
    TIA = _modulo_ia() if incluir["tesis_ia"] else None
    nav = buscar_navegador() if (incluir["tesis"] or incluir["tesis_ia"]) else None

    # 1) el plan, sin armar nada todavía: qué va dónde, en orden fijo
    plan, emp, usados_dir = [], [], {"leeme.txt", ("00 Comparativo %s.xlsx" % top).lower()}
    for e, a in pares:
        d = _libre(nombre_seguro(a.get("ticker") or a.get("nombre") or a.get("id"), "Empresa", LARGO_EMPRESA), usados_dir)
        base, usados = top + "/" + d + "/", set()
        linea = {"dir": d, "nombre": a.get("nombre") or "", "archivos": [], "ia": 0}
        emp.append(linea)
        if incluir["analisis"]:
            if XL is None:
                plan.append({"tipo": "nota", "texto": "%s: falta excel_export.py; no va el análisis en Excel." % d})
            else:
                plan.append({"tipo": "xlsx", "dir": base, "base": d + " · Análisis", "usados": usados, "a": a, "linea": linea})
        if incluir["tesis"]:
            h = tesis_html.get(a.get("id"))
            if isinstance(h, str) and h.strip():
                plan.append({"tipo": "doc", "dir": base, "base": d + " · Mi tesis", "que": "%s · Mi tesis" % d, "usados": usados,
                             "html": (lambda h=h: h), "linea": linea, "cuenta": "Mi tesis"})
            elif tiene_mi_tesis(a):
                plan.append({"tipo": "nota", "texto": "%s: tiene Mi tesis pero la app no la mandó; descárgala desde su pestaña." % d})
        if TIA is not None:
            corr, aviso = corridas_ia(TIA, bib, a)
            if aviso:
                plan.append({"tipo": "nota", "texto": "%s: %s" % (d, aviso)})
            usados_ia = set()
            for c in corr:
                trozos = [d, "Tesis IA", nombre_seguro(c["modelo"], "IA", LARGO_MODELO)] + ([c["fecha"]] if c["fecha"] else [])
                plan.append({"tipo": "doc", "dir": base + "Tesis IA/", "base": " · ".join(trozos), "usados": usados_ia,
                             "que": "%s · tesis de la IA (%s)" % (d, " · ".join(trozos[2:])), "linea": linea, "cuenta": "ia",
                             "html": (lambda a=a, c=c: _html_ia(TIA, bib, a, c["id"])),
                             "falla": "%s: no se pudo armar la tesis de la IA %s" % (d, nombre_seguro(c["id"], "?", 40))})

    # 2) a escribir, en orden: cada parte entra al .zip en cuanto está lista
    docs = [p for p in plan if p["tipo"] == "doc"]
    z, conv, notas, sin_pdf = _Zip(cuando), _Conversor(nav), list(avisos), []
    lanzados = hechos = 0

    def adelantar():
        """Deja convirtiéndose hasta VENTANA_PDF documentos por delante del que sigue (su HTML se pide aquí mismo, en
        este hilo, uno por uno)."""
        nonlocal lanzados
        while lanzados < len(docs) and lanzados < hechos + max(1, VENTANA_PDF):
            p = docs[lanzados]
            lanzados += 1
            try:
                p["listo"] = p["html"]()
            except Exception as ex:  # noqa: BLE001 — una tesis de la IA que no se arma no tumba la descarga
                p["error"] = "%s (%s)." % (p.get("falla") or p["que"], str(ex)[:200] or type(ex).__name__)
                continue
            p["futuro"] = conv.lanzar(p["listo"])

    try:
        if datos_cmp is not None:
            try:
                hoja = XL.exportar_mercado(datos_cmp)
            except Exception as ex:  # noqa: BLE001
                notas.append("Comparativo: no se pudo armar el Excel (%s)." % (str(ex)[:200] or type(ex).__name__))
            else:
                z.poner(top + "/" + _libre("00 Comparativo " + top, set(), ".xlsx"), hoja)
                del hoja
        elif incluir["comparativo"] and tipo == "carpeta":
            notas.append("Comparativo: la app no lo mandó; ábrelo en la pestaña Comparativo y descárgalo desde ahí.")
        for p in plan:
            adelantar()
            if p["tipo"] == "nota":
                notas.append(p["texto"])
                continue
            if p["tipo"] == "xlsx":
                try:
                    datos = XL.exportar_analisis(p["a"])
                except Exception as ex:  # noqa: BLE001
                    notas.append("%s: no se pudo armar el Excel del análisis (%s)." % (p["linea"]["dir"], str(ex)[:200] or type(ex).__name__))
                    continue
                z.poner(p["dir"] + _libre(p["base"], p["usados"], ".xlsx"), datos)
                del datos
                p["linea"]["archivos"].append("análisis cuantitativo (Excel)")
                continue
            hechos += 1                         # un documento: su PDF (o su HTML si no se pudo)
            if "error" in p:
                notas.append(p["error"])
                continue
            pdf, motivo = p.pop("futuro").result()
            html = p.pop("listo")
            if pdf is not None:
                z.poner(p["dir"] + _libre(p["base"], p["usados"], ".pdf"), pdf)
            else:
                z.poner(p["dir"] + _libre(p["base"], p["usados"], ".html"), preparar_html(html))
                if motivo == "sin_navegador":
                    sin_pdf.append(p["que"])
                else:
                    notas.append("%s: PDF no disponible (%s): se incluyó el HTML; ábrelo e imprime a PDF." % (p["que"], motivo))
            del pdf, html
            if p["cuenta"] == "ia":
                p["linea"]["ia"] += 1
            else:
                p["linea"]["archivos"].append(p["cuenta"])
        if sin_pdf:
            notas.append("PDF no disponible (no encontré Microsoft Edge, Google Chrome, Chromium ni Brave en esta computadora): "
                         "se incluyó el HTML de %s; ábrelo en tu navegador e imprime a PDF." % ", ".join(sin_pdf))
        z.poner(top + "/LEEME.txt", _leeme(tipo, carpeta, top, pares, emp, datos_cmp is not None, notas, cuando,
                                           nav if conv.bien else None))
        archivo, tam = z.cerrar()
    except BaseException:
        z.tirar()
        raise
    finally:
        conv.cerrar()
    base = (pares[0][1].get("ticker") or pares[0][1].get("nombre")) if tipo == "empresa" else top
    return archivo, tam, nombre_zip(base, cuando)


def _enviar_archivo(manejador, f, n, tipo, extra):
    """Como _enviar de mw.py, pero el cuerpo sale de un archivo, a trozos (el .zip puede ser grande)."""
    manejador.send_response(200)
    for k, v in (extra or {}).items():
        manejador.send_header(k, v)
    manejador.send_header("Content-Type", tipo)
    manejador.send_header("Content-Length", str(n))
    manejador.send_header("Cache-Control", "no-store")
    manejador._cors()
    manejador.end_headers()
    shutil.copyfileobj(f, manejador.wfile, 1024 * 1024)


def _leeme(tipo, carpeta, top, pares, emp, con_cmp, notas, cuando, nav):
    L = ["Meisterwerk · descarga del %s" % _fecha_larga(time.localtime(cuando)), ""]
    if tipo == "carpeta":
        L.append("Carpeta: %s (%d %s)" % (carpeta or "Sin carpeta", len(pares), "empresa" if len(pares) == 1 else "empresas"))
    else:
        a = pares[0][1]
        L.append("Empresa: %s%s · carpeta %s" % (a.get("nombre") or "", (" (%s)" % a["ticker"]) if a.get("ticker") else "", carpeta or "Sin carpeta"))
    L += ["", "Qué trae esta carpeta:"]
    if con_cmp:
        L.append("  00 Comparativo %s.xlsx  ·  el análisis comparativo de la carpeta (la industria)." % top)
    for x in emp:
        L.append("  %s/  ·  %s" % (x["dir"], x["nombre"]) if x["nombre"] and x["nombre"] != x["dir"] else "  %s/" % x["dir"])
        cosas = x["archivos"] + (["%d tesis de la IA" % x["ia"]] if x.get("ia") else [])
        L.append("      " + (", ".join(cosas) if cosas else "(nada que descargar)"))
    L += ["",
          "  · «Análisis.xlsx» es el análisis cuantitativo: estados financieros, razones y valuación.",
          "  · «Mi tesis» es la tesis que escribiste en la app.",
          "  · «Tesis IA» son documentos que escribió tu IA: una base para tu tesis, no tu tesis."]
    if nav is not None:
        L.append("  · Los PDF los hizo %s, sin conexión a internet." % nav["nombre"])
    if notas:
        L += ["", "Notas:"] + ["  · " + n for n in notas]
    L += ["", "Hecho con Meisterwerk. Los datos son tuyos y salieron de tu computadora."]
    return ("\r\n".join(L) + "\r\n").encode("utf-8")


# ---------------------------------------------------------------------------
# Rutas
# ---------------------------------------------------------------------------

def rutas(manejador, metodo, r, qv, solo):
    """/api/pdf, /api/pdf/capacidad, /api/exportar, /api/exportar/resumen. True = ya se contestó."""
    mw = _mw()
    bib = manejador.server.biblioteca
    if r == ["pdf", "capacidad"]:
        solo("GET")
        manejador._json(200, capacidad())
        return True
    if r == ["pdf"]:
        solo("POST")
        cuerpo = mw._cuerpo_tope(manejador, min(MAX_CUERPO_PDF, mw.MAX_CUERPO), "El documento")
        if not isinstance(cuerpo, dict):
            raise mw.MWError('Falta el documento: {"html": "<…>", "nombre": "Mi tesis.pdf"}.')
        nombre = nombre_seguro(re.sub(r"(?i)\.pdf\s*$", "", str(cuerpo.get("nombre") or "")), "Documento", LARGO_NOMBRE - 4) + ".pdf"
        try:
            pdf = html_a_pdf(cuerpo.get("html"))
        except ValueError as e:
            raise mw.MWError(str(e))
        except OverflowError as e:
            raise mw.MWError(str(e), 413)
        except SinNavegador:
            manejador._json(501, {"ok": False, "sin_navegador": True,
                                  "error": "No encontré Microsoft Edge, Google Chrome, Chromium ni Brave en esta computadora "
                                           "para hacer el PDF: usa «Imprimir» y elige «Guardar como PDF»."})
            return True
        except ErrorPDF as e:
            manejador._json(504 if e.tiempo_agotado else 500, {"ok": False, "sin_navegador": False, "error": e.mensaje})
            return True
        manejador._enviar(200, pdf, "application/pdf", {"Content-Disposition": mw._disposicion(nombre)})
        return True
    if r == ["exportar", "resumen"]:
        solo("GET")
        import urllib.parse
        q = urllib.parse.parse_qs(urllib.parse.urlsplit(manejador.path).query, keep_blank_values=True)  # «carpeta=» = sin carpeta
        manejador._json(200, resumen(bib, carpeta=q.get("carpeta", [None])[0], id_=q.get("id", [None])[0]))
        return True
    if r == ["exportar"]:
        solo("POST")
        cuerpo = mw._cuerpo_tope(manejador, min(MAX_CUERPO_EXPORTAR, mw.MAX_CUERPO), "La descarga")
        archivo, tam, nombre = armar_zip(bib, cuerpo)
        try:
            _enviar_archivo(manejador, archivo, tam, ZIP_MIME, {"Content-Disposition": mw._disposicion(nombre)})
        finally:
            archivo.close()
        return True
    return False
