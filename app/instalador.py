# -*- coding: utf-8 -*-
"""Meisterwerk · instalación, conexión con IA y actualización (lo usan `mw.py` y el menú).

- Dónde viven tus análisis: Documentos/Meisterwerk (nunca dentro del programa).
- «Conectar mi IA»: registra el conector MCP de Meisterwerk en las IA que encuentre (Claude, Codex, Cursor, VS Code,
  Gemini, LM Studio, Windsurf). Antes de tocar un archivo de configuración guarda una copia junto a él.
- Actualizar: baja el último Release de GitHub y reemplaza solo los archivos del programa.

Para pruebas: MEISTERWERK_CASA y MEISTERWERK_APPDATA cambian la carpeta personal y la de configuración
(así nunca se tocan las de verdad) y MEISTERWERK_SIN_CLI=1 evita llamar a programas como `claude`.
"""

import datetime
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile

REPO = "MaxGarcia399/meisterwerk"
AQUI = os.path.dirname(os.path.abspath(__file__))
CONFIG = os.environ.get("MEISTERWERK_CONFIG") or os.path.join(AQUI, "instalado.json")
NOMBRE_MCP = "meisterwerk"


# ------------------------------------------------------------------ rutas
def casa():
    return os.environ.get("MEISTERWERK_CASA") or os.path.expanduser("~")


def appdata():
    if os.environ.get("MEISTERWERK_APPDATA"):
        return os.environ["MEISTERWERK_APPDATA"]
    if os.name == "nt":
        return os.environ.get("APPDATA") or os.path.join(casa(), "AppData", "Roaming")
    if sys.platform == "darwin":
        return os.path.join(casa(), "Library", "Application Support")
    return os.environ.get("XDG_CONFIG_HOME") or os.path.join(casa(), ".config")


def _carpeta_conocida(a, b, c, d, defecto):
    """Carpeta de Windows (Documentos, Escritorio) aunque esté movida a OneDrive."""
    if os.environ.get("MEISTERWERK_CASA") or os.name != "nt":
        return os.path.join(casa(), defecto)
    try:
        import ctypes
        from ctypes import wintypes

        class GUID(ctypes.Structure):
            _fields_ = [("a", wintypes.DWORD), ("b", wintypes.WORD), ("c", wintypes.WORD), ("d", ctypes.c_ubyte * 8)]

        g = GUID(a, b, c, (ctypes.c_ubyte * 8)(*d))
        p = ctypes.c_wchar_p()
        if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(g), 0, None, ctypes.byref(p)) == 0:
            r = p.value
            ctypes.windll.ole32.CoTaskMemFree(p)
            return r
    except Exception:  # noqa: BLE001
        pass
    return os.path.join(casa(), defecto)


def documentos():
    return _carpeta_conocida(0xFDD39AD0, 0x238F, 0x46AF, (0xAD, 0xB4, 0x6C, 0x85, 0x48, 0x03, 0x69, 0xC7), "Documents")


def escritorio():
    return _carpeta_conocida(0xB4BFCC3A, 0xDB2C, 0x424C, (0xB0, 0x29, 0x7F, 0xE9, 0x9A, 0x87, 0xC6, 0x41), "Desktop")


def leer_config():
    try:
        with open(CONFIG, encoding="utf-8") as f:
            d = json.load(f)
            return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def guardar_config(**cambios):
    d = leer_config()
    d.update(cambios)
    with open(CONFIG, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
    return d


def instalado():
    return os.path.isfile(CONFIG)


def datos_defecto():
    """Instalado → la carpeta guardada (Documentos/Meisterwerk); copia de desarrollo → analisis/ junto al programa."""
    c = leer_config()
    if c.get("datos"):
        return c["datos"]
    if instalado():
        return os.path.join(documentos(), "Meisterwerk")
    return os.path.join(AQUI, "analisis")


# ------------------------------------------------------------------ conectar con IA
def servidor_mcp(datos=None):
    """Cómo arranca la IA el conector. Con --datos: así usa SIEMPRE tu biblioteca, no la carpeta por defecto del programa."""
    return sys.executable, [os.path.join(AQUI, "mw.py")] + (["--datos", os.path.abspath(datos)] if datos else []) + ["mcp"]


def datos_en_args(args):
    """La biblioteca que dicen los argumentos de un conector (None si no la dicen)."""
    args = list(args or [])
    for i, a in enumerate(args[:-1]):
        if a == "--datos":
            return args[i + 1]
    return None


def _respaldar(ruta):
    if os.path.isfile(ruta):
        sello = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        shutil.copy2(ruta, "%s.respaldo-meisterwerk-%s" % (ruta, sello))


def _leer_json(ruta):
    if not os.path.isfile(ruta):
        return {}
    with open(ruta, encoding="utf-8-sig") as f:
        txt = f.read()
    if not txt.strip():
        return {}
    return json.loads(txt)  # si tiene comentarios u otro formato, falla y NO lo tocamos


def _escribir_json(ruta, d):
    os.makedirs(os.path.dirname(ruta), exist_ok=True)
    tmp = ruta + ".tmp-meisterwerk"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=2)
    os.replace(tmp, ruta)


class ClienteJSON:
    """IA que guarda sus conectores en un JSON: {llave: {nombre: {command, args}}}."""

    def __init__(self, id_, nombre, ruta, carpeta, llave="mcpServers", extra=None):
        self.id, self.nombre, self._ruta, self._carpeta, self.llave, self.extra = id_, nombre, ruta, carpeta, llave, extra or {}

    def ruta(self):
        return self._ruta()

    def detectado(self):
        return os.path.isdir(self._carpeta()) or os.path.isfile(self.ruta())

    def conectado(self):
        try:
            return NOMBRE_MCP in (_leer_json(self.ruta()).get(self.llave) or {})
        except (OSError, ValueError):
            return False

    def args_actuales(self):
        try:
            return ((_leer_json(self.ruta()).get(self.llave) or {}).get(NOMBRE_MCP) or {}).get("args")
        except (OSError, ValueError):
            return None

    def conectar(self, datos=None):
        r = self.ruta()
        d = _leer_json(r)
        cmd, args = servidor_mcp(datos)
        d.setdefault(self.llave, {})[NOMBRE_MCP] = dict(self.extra, command=cmd, args=args)
        _respaldar(r)
        _escribir_json(r, d)
        return r

    def desconectar(self):
        r = self.ruta()
        d = _leer_json(r)
        if NOMBRE_MCP in (d.get(self.llave) or {}):
            _respaldar(r)
            del d[self.llave][NOMBRE_MCP]
            _escribir_json(r, d)
        return r


class ClienteCodex:
    id, nombre = "codex", "Codex"

    def ruta(self):
        return os.path.join(casa(), ".codex", "config.toml")

    def detectado(self):
        return os.path.isdir(os.path.dirname(self.ruta())) or (not os.environ.get("MEISTERWERK_SIN_CLI") and bool(shutil.which("codex")))

    def _texto(self):
        try:
            with open(self.ruta(), encoding="utf-8") as f:
                return f.read()
        except OSError:
            return ""

    _BLOQUE = re.compile(r"(?ms)^\[mcp_servers\.%s\][^\n]*\n.*?(?=^\[|\Z)" % NOMBRE_MCP)

    def conectado(self):
        return bool(self._BLOQUE.search(self._texto()))

    def args_actuales(self):
        m = self._BLOQUE.search(self._texto())
        if not m:
            return None
        try:
            import tomllib
        except ImportError:  # Python 3.9 y 3.10 (el de las herramientas de Apple en Mac es 3.9): sin tomllib
            return self._args_sin_tomllib(m.group(0))
        try:
            return (tomllib.loads(m.group(0)).get("mcp_servers") or {}).get(NOMBRE_MCP, {}).get("args")
        except Exception:  # noqa: BLE001
            return None

    @staticmethod
    def _args_sin_tomllib(bloque):
        """Lee `args = [...]` como lo escribe conectar(): cadenas literales '…' o básicas "…" (estas, con escapes JSON)."""
        m = re.search(r"(?ms)^args\s*=\s*\[(.*?)\]\s*$", bloque)
        if not m:
            return None
        out = []
        for lit, bas in re.findall(r"""'([^']*)'|"((?:[^"\\]|\\.)*)\"""", m.group(1)):
            if lit or not bas:
                out.append(lit)
            else:
                try:
                    out.append(json.loads('"%s"' % bas))
                except ValueError:
                    return None
        return out

    def conectar(self, datos=None):
        cmd, args = servidor_mcp(datos)
        lit = lambda s: "'%s'" % s if "'" not in s else json.dumps(s)  # literal TOML: sin escapar \ de Windows
        bloque = "[mcp_servers.%s]\ncommand = %s\nargs = [%s]\n" % (NOMBRE_MCP, lit(cmd), ", ".join(lit(a) for a in args))
        t = self._texto()
        t = self._BLOQUE.sub(lambda m: bloque + "\n", t) if self._BLOQUE.search(t) else (t.rstrip("\n") + "\n\n" if t.strip() else "") + bloque
        r = self.ruta()
        os.makedirs(os.path.dirname(r), exist_ok=True)
        _respaldar(r)
        with open(r, "w", encoding="utf-8", newline="\n") as f:
            f.write(t)
        return r

    def desconectar(self):
        t = self._texto()
        if self._BLOQUE.search(t):
            _respaldar(self.ruta())
            with open(self.ruta(), "w", encoding="utf-8", newline="\n") as f:
                f.write(self._BLOQUE.sub("", t).rstrip("\n") + "\n")
        return self.ruta()


class ClienteClaudeCode:
    """Claude Code: el conector con su propio comando y, además, la skill con el manual."""
    id, nombre = "claude-code", "Claude Code"

    def _exe(self):
        return None if os.environ.get("MEISTERWERK_SIN_CLI") else shutil.which("claude")

    def ruta(self):
        return os.path.join(casa(), ".claude.json")

    def detectado(self):
        return bool(self._exe()) or os.path.isdir(os.path.join(casa(), ".claude"))

    def conectado(self):
        try:
            return NOMBRE_MCP in (_leer_json(self.ruta()).get("mcpServers") or {})
        except (OSError, ValueError):
            return False

    def args_actuales(self):
        try:
            return ((_leer_json(self.ruta()).get("mcpServers") or {}).get(NOMBRE_MCP) or {}).get("args")
        except (OSError, ValueError):
            return None

    def _skill(self):
        src = os.path.join(os.path.dirname(AQUI), "ia", "skill", "SKILL.md")
        if not os.path.isfile(src):
            return None
        dst = os.path.join(casa(), ".claude", "skills", "meisterwerk", "SKILL.md")
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        txt = open(src, encoding="utf-8").read().replace("{{MW}}", os.path.join(AQUI, "mw.py"))
        with open(dst, "w", encoding="utf-8") as f:
            f.write(txt)
        return dst

    def conectar(self, datos=None):
        exe = self._exe()
        cmd, args = servidor_mcp(datos)
        if exe:
            subprocess.run([exe, "mcp", "remove", "--scope", "user", NOMBRE_MCP], capture_output=True, timeout=60)
            r = subprocess.run([exe, "mcp", "add", "--scope", "user", NOMBRE_MCP, "--", cmd] + args, capture_output=True,
                               text=True, timeout=60)
            if r.returncode != 0:
                raise RuntimeError((r.stderr or r.stdout or "claude mcp add falló").strip()[:300])
        else:  # sin el programa: escribir directo su configuración de usuario
            ClienteJSON("x", "x", self.ruta, lambda: casa()).conectar(datos)
        self._skill()
        return self.ruta()

    def desconectar(self):
        exe = self._exe()
        if exe:
            subprocess.run([exe, "mcp", "remove", "--scope", "user", NOMBRE_MCP], capture_output=True, timeout=60)
        else:
            ClienteJSON("x", "x", self.ruta, lambda: casa()).desconectar()
        sk = os.path.join(casa(), ".claude", "skills", "meisterwerk")
        if os.path.isdir(sk):
            shutil.rmtree(sk, ignore_errors=True)
        return self.ruta()


def clientes():
    ad = appdata
    vscode_usuario = lambda: os.path.join(ad(), "Code", "User")
    return [
        ClienteClaudeCode(),
        ClienteJSON("claude-desktop", "Claude Desktop", lambda: os.path.join(ad(), "Claude", "claude_desktop_config.json"),
                    lambda: os.path.join(ad(), "Claude")),
        ClienteCodex(),
        ClienteJSON("cursor", "Cursor", lambda: os.path.join(casa(), ".cursor", "mcp.json"), lambda: os.path.join(casa(), ".cursor")),
        ClienteJSON("vscode", "VS Code (Copilot)", lambda: os.path.join(vscode_usuario(), "mcp.json"), vscode_usuario,
                    llave="servers", extra={"type": "stdio"}),
        ClienteJSON("gemini", "Gemini CLI", lambda: os.path.join(casa(), ".gemini", "settings.json"), lambda: os.path.join(casa(), ".gemini")),
        ClienteJSON("windsurf", "Windsurf", lambda: os.path.join(casa(), ".codeium", "windsurf", "mcp_config.json"),
                    lambda: os.path.join(casa(), ".codeium", "windsurf")),
        ClienteJSON("lmstudio", "LM Studio", lambda: os.path.join(casa(), ".lmstudio", "mcp.json"), lambda: os.path.join(casa(), ".lmstudio")),
    ]


def detectar():
    out = []
    for c in clientes():
        try:
            det, con = c.detectado(), c.conectado()
        except Exception:  # noqa: BLE001
            det, con = False, False
        out.append({"id": c.id, "nombre": c.nombre, "detectado": det, "conectado": con, "ruta": c.ruta()})
    return out


def ias_conectadas():
    return [d["nombre"] for d in detectar() if d["conectado"]]


def bibliotecas_de_ias():
    """[{id, nombre, datos}] de las IA conectadas: qué biblioteca usa cada una (None = la carpeta por defecto del programa)."""
    out = []
    for c in clientes():
        try:
            if c.conectado():
                out.append({"id": c.id, "nombre": c.nombre, "datos": datos_en_args(c.args_actuales())})
        except Exception:  # noqa: BLE001
            pass
    return out


def _raiz_instalacion(datos):  # --- perfiles v1
    """Los conectores apuntan a la biblioteca de la instalación (el programa elige solo el perfil activo), nunca a la carpeta de un perfil."""
    r = os.path.abspath(str(datos))
    papa = os.path.dirname(r)
    return os.path.dirname(papa) if os.path.basename(papa) == ".perfiles" else r


def revisar_conectores(datos):
    """Las IA conectadas que no usan esta biblioteca se reconectan a ella (con respaldo de su configuración).
    Devuelve [{id, nombre, ok, detalle}] de las que se arreglaron."""
    if os.environ.get("MEISTERWERK_NO_TOCAR_IA"):
        return []
    datos = _raiz_instalacion(datos)
    objetivo = os.path.normcase(os.path.abspath(datos))
    malas = [b["id"] for b in bibliotecas_de_ias()
             if not b["datos"] or os.path.normcase(os.path.abspath(b["datos"])) != objetivo]
    return conectar(malas, datos=datos) if malas else []


def conectar(ids, quitar=False, datos=None):
    """Conecta (o desconecta) las IA con esos ids, apuntando a la biblioteca `datos`. Devuelve [{id, nombre, ok, detalle}]."""
    datos = _raiz_instalacion(datos) if datos else datos
    res = []
    for c in clientes():
        if c.id not in ids:
            continue
        try:
            r = c.desconectar() if quitar else c.conectar(datos)
            res.append({"id": c.id, "nombre": c.nombre, "ok": True, "detalle": r})
        except ValueError:
            res.append({"id": c.id, "nombre": c.nombre, "ok": False,
                        "detalle": "Su archivo de configuración no es JSON simple (¿tiene comentarios?); no lo toqué: %s" % c.ruta()})
        except Exception as e:  # noqa: BLE001
            res.append({"id": c.id, "nombre": c.nombre, "ok": False, "detalle": str(e)[:300]})
    return res


# ------------------------------------------------------------------ instalar
def carpeta_bin():
    if os.environ.get("MEISTERWERK_BIN"):
        return os.environ["MEISTERWERK_BIN"]
    return os.path.join(os.path.dirname(AQUI), "bin")


def escribir_comando(destino, navegador=None):
    """`meisterwerk` solo abre el menú; con argumentos es mw.py (meisterwerk sec AAPL)."""
    os.makedirs(destino, exist_ok=True)
    py, mw = sys.executable, os.path.join(AQUI, "mw.py")
    hechos = []
    if os.name == "nt":
        cmd = ('@echo off\r\nREM Meisterwerk: solo abre el menú; con argumentos es mw.py (p. ej. meisterwerk sec AAPL).\r\n'
               'if "%%~1"=="" (\r\n  "%s" "%s" menu\r\n) else (\r\n  "%s" "%s" %%*\r\n)\r\n' % (py, mw, py, mw))
        r = os.path.join(destino, "meisterwerk.cmd")
        with open(r, "w", encoding="utf-8", newline="") as f:
            f.write(cmd)
        hechos.append(r)
    barra = lambda p: p.replace("\\", "/")
    sh = ('#!/bin/sh\n# Meisterwerk: solo abre el menú; con argumentos es mw.py (p. ej. meisterwerk sec AAPL).\n'
          'if [ $# -eq 0 ]; then\n  exec "%s" "%s" menu\nelse\n  exec "%s" "%s" "$@"\nfi\n' % (barra(py), barra(mw), barra(py), barra(mw)))
    r = os.path.join(destino, "meisterwerk")
    with open(r, "w", encoding="utf-8", newline="\n") as f:
        f.write(sh)
    try:
        os.chmod(r, 0o755)
    except OSError:
        pass
    hechos.append(r)
    if navegador:
        guardar_config(navegador=navegador)
    return hechos


def preparar_datos(destino=None, migrar_de=None):
    """Crea la carpeta de análisis; si viene de una instalación vieja, COPIA (no mueve) lo que había."""
    destino = destino or datos_defecto()
    os.makedirs(destino, exist_ok=True)
    copiados = 0
    if migrar_de and os.path.isdir(migrar_de) and os.path.abspath(migrar_de) != os.path.abspath(destino):
        for raiz, dirs, archivos in os.walk(migrar_de):
            dirs[:] = [d for d in dirs if not d.startswith(".")] if raiz == migrar_de else dirs
            for a in archivos:
                if not a.endswith(".mwk.json"):
                    continue
                rel = os.path.relpath(os.path.join(raiz, a), migrar_de)
                dst = os.path.join(destino, rel)
                if os.path.exists(dst):
                    continue
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.copy2(os.path.join(raiz, a), dst)
                copiados += 1
    ej = os.path.join(os.path.dirname(AQUI), "ejemplos")
    if os.path.isdir(ej) and not any(f.endswith(".mwk.json") for _, _, fs in os.walk(destino) for f in fs):
        os.makedirs(os.path.join(destino, "Ejemplos"), exist_ok=True)
        for a in os.listdir(ej):
            if a.endswith(".mwk.json"):
                shutil.copy2(os.path.join(ej, a), os.path.join(destino, "Ejemplos", a))
    guardar_config(datos=destino)
    return destino, copiados


# ------------------------------------------------------------------ revisar y actualizar
def revisar(bib=None, red=True):
    """[(ok, texto)] para «Revisar que todo funcione»."""
    import mw
    out = [(sys.version_info >= (3, 9), "Python %s" % sys.version.split()[0])]
    out.append((os.path.isfile(mw.HTML), "App: %s" % mw.HTML))
    d = bib.raiz if bib else mw.resolver_datos(None)
    ok = os.path.isdir(d) and os.access(d, os.W_OK)
    out.append((ok, "Tus análisis: %s" % d))
    en_path = shutil.which("meisterwerk") is not None
    out.append((en_path, "Comando «meisterwerk» en la terminal" + ("" if en_path else ": no está en el PATH")))
    ias = ias_conectadas()
    out.append((bool(ias), "IA conectadas: " + (", ".join(ias) if ias else "ninguna (opción «Conectar mi IA»)")))
    if red:
        for nombre, url in (("SEC", "https://data.sec.gov/"), ("Yahoo", "https://query1.finance.yahoo.com/"), ("GitHub", "https://api.github.com/")):
            try:
                urllib.request.urlopen(urllib.request.Request(url, method="HEAD", headers={"User-Agent": "Meisterwerk"}), timeout=4).close()
                out.append((True, "Internet: %s" % nombre))
            except Exception as e:  # noqa: BLE001
                out.append((getattr(e, "code", None) is not None, "Internet: %s" % nombre))
    return out


def ultima_version():
    req = urllib.request.Request("https://api.github.com/repos/%s/releases/latest" % REPO,
                                 headers={"User-Agent": "Meisterwerk", "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=10) as r:
        d = json.loads(r.read().decode("utf-8"))
    zipurl = next((a["browser_download_url"] for a in d.get("assets") or [] if a.get("name") == "meisterwerk.zip"), None)
    return str(d.get("tag_name") or "").lstrip("v"), zipurl


def _tupla(v):
    return tuple(int(x) for x in re.findall(r"\d+", v)[:3]) or (0,)


def aplicar_zip(ruta_zip):
    """Reemplaza los archivos del programa con los del zip (carpeta meisterwerk/…); tus análisis no se tocan."""
    base = os.path.dirname(AQUI)
    with tempfile.TemporaryDirectory() as tmp:
        with zipfile.ZipFile(ruta_zip) as z:
            for n in z.namelist():
                if n.startswith("/") or ".." in n.split("/"):
                    raise RuntimeError("El paquete trae una ruta rara: %s" % n)
            z.extractall(tmp)
        raiz = os.path.join(tmp, "meisterwerk")
        if not os.path.isfile(os.path.join(raiz, "app", "mw.py")):
            raise RuntimeError("El paquete no trae app/mw.py")
        for sub in ("app", "ia", "ejemplos"):
            s = os.path.join(raiz, sub)
            if not os.path.isdir(s):
                continue
            for r, _, fs in os.walk(s):
                for f in fs:
                    dst = os.path.join(base, os.path.relpath(os.path.join(r, f), raiz))
                    if os.path.basename(dst) == "instalado.json":
                        continue
                    os.makedirs(os.path.dirname(dst), exist_ok=True)
                    shutil.copy2(os.path.join(r, f), dst)
        for f in ("README.md", "CHANGELOG.md"):
            if os.path.isfile(os.path.join(raiz, f)):
                shutil.copy2(os.path.join(raiz, f), os.path.join(base, f))


def actualizar(solo_revisar=False):
    import mw
    actual = getattr(mw, "VERSION_APP", "0")
    nueva, url = ultima_version()
    if not nueva or _tupla(nueva) <= _tupla(actual):
        return {"hay": False, "actual": actual, "nueva": nueva or actual}
    if solo_revisar or not url:
        return {"hay": True, "actual": actual, "nueva": nueva, "aplicada": False}
    with tempfile.TemporaryDirectory() as tmp:
        z = os.path.join(tmp, "meisterwerk.zip")
        req = urllib.request.Request(url, headers={"User-Agent": "Meisterwerk"})
        with urllib.request.urlopen(req, timeout=60) as r, open(z, "wb") as f:
            shutil.copyfileobj(r, f)
        aplicar_zip(z)
    return {"hay": True, "actual": actual, "nueva": nueva, "aplicada": True}


# ------------------------------------------------------------------ desinstalar
def programas_inicio():
    """Carpeta del menú Inicio (Windows)."""
    return os.path.join(appdata(), "Microsoft", "Windows", "Start Menu", "Programs")


def _mismo(a, b):
    return os.path.normcase(os.path.normpath(a)) == os.path.normcase(os.path.normpath(b))


ID_APP_MAC = "io.github.maxgarcia399.meisterwerk"
MARCA_PATH = ("# >>> meisterwerk >>>  (lo puso el instalador de Meisterwerk; «meisterwerk desinstalar» lo quita)",
              "# <<< meisterwerk <<<")
RC_TODOS = (".zprofile", ".bash_profile", ".profile", ".zshrc", ".bashrc")


def app_mac():
    """Dónde vive Meisterwerk.app en Mac: tus Aplicaciones (~/Applications), sin pedir contraseña."""
    return os.path.join(casa(), "Applications", "Meisterwerk.app")


def es_app_mac(app):
    """True si la carpeta .app la creó Meisterwerk (para no tocar ni borrar otra app con el mismo nombre)."""
    import plistlib
    try:
        with open(os.path.join(app, "Contents", "Info.plist"), "rb") as f:
            return plistlib.load(f).get("CFBundleIdentifier") == ID_APP_MAC
    except Exception:  # noqa: BLE001
        return False


def _rc_del_shell():
    """Los archivos que lee tu terminal al abrir (Mac: zsh por defecto; bash si es tu shell o ya tienes .bash_profile)."""
    shell = os.path.basename(os.environ.get("SHELL", ""))
    if sys.platform == "darwin":
        rc = [".zprofile"]
        if shell == "bash" or os.path.isfile(os.path.join(casa(), ".bash_profile")):
            rc.append(".bash_profile")
    else:
        rc = [".profile"] + ([".zprofile"] if shell == "zsh" else [])
    return [os.path.join(casa(), r) for r in rc]


def _sin_bloque(texto):
    """El texto sin el bloque de Meisterwerk (y si había bloque)."""
    lineas, quedan, dentro, habia = texto.splitlines(True), [], False, False
    for l in lineas:
        if l.startswith(MARCA_PATH[0][:22]):
            dentro = habia = True
            continue
        if dentro:
            if l.startswith(MARCA_PATH[1]):
                dentro = False
            continue
        quedan.append(l)
    return "".join(quedan), habia


def agregar_al_path(carpeta):
    """Mac y Linux: deja la carpeta del comando en el PATH de las terminales nuevas con un bloque marcado en tu
    .zprofile (o .bash_profile/.profile). Si ya está en el PATH no toca nada. Devuelve los archivos que cambió."""
    if os.name == "nt" or os.environ.get("MEISTERWERK_SIN_PATH"):
        return []
    en_path = [p for p in os.environ.get("PATH", "").split(os.pathsep) if p]
    if any(_mismo(p, carpeta) for p in en_path):
        return []
    ruta = os.path.abspath(carpeta)
    casa_ = casa().rstrip("/")
    if ruta.startswith(casa_ + "/"):
        ruta = "$HOME" + ruta[len(casa_):].replace("\\", "\\\\").replace('"', '\\"').replace("`", "\\`").replace("$", "\\$")
    else:
        ruta = ruta.replace("\\", "\\\\").replace('"', '\\"').replace("`", "\\`").replace("$", "\\$")
    bloque = "%s\nexport PATH=\"%s:$PATH\"\n%s\n" % (MARCA_PATH[0], ruta, MARCA_PATH[1])
    cambiados = []
    for rc in _rc_del_shell():
        try:
            with open(rc, encoding="utf-8") as f:
                antes = f.read()
        except FileNotFoundError:
            antes = ""
        limpio = _sin_bloque(antes)[0].rstrip("\n")
        nuevo = (limpio + "\n\n" if limpio.strip() else "") + bloque
        if nuevo != antes:
            with open(rc, "w", encoding="utf-8") as f:
                f.write(nuevo)
            cambiados.append(rc)
    return cambiados


def _quitar_del_path(carpeta):
    """Quita la carpeta del PATH de tu usuario. True si estaba.
    Windows: del registro. Mac y Linux: el bloque marcado de tus archivos de terminal."""
    if os.environ.get("MEISTERWERK_SIN_PATH"):
        return False
    if os.name != "nt":
        quitado = False
        for r in RC_TODOS:
            rc = os.path.join(casa(), r)
            try:
                with open(rc, encoding="utf-8") as f:
                    antes = f.read()
            except (FileNotFoundError, UnicodeDecodeError):
                continue
            limpio, habia = _sin_bloque(antes)
            if habia:
                with open(rc, "w", encoding="utf-8") as f:
                    f.write(limpio.rstrip("\n") + "\n" if limpio.strip() else "")
                quitado = True
        return quitado
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_READ | winreg.KEY_WRITE) as k:
        try:
            valor, tipo = winreg.QueryValueEx(k, "Path")
        except FileNotFoundError:
            return False
        partes = [p for p in str(valor).split(";") if p]
        quedan = [p for p in partes if not _mismo(p, carpeta)]
        if len(quedan) == len(partes):
            return False
        winreg.SetValueEx(k, "Path", 0, tipo, ";".join(quedan))
    try:  # que las terminales nuevas ya no lo vean
        import ctypes
        ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x001A, 0, "Environment", 0x0002, 2000, None)
    except Exception:  # noqa: BLE001
        pass
    return True


def es_instalacion(programa):
    """Solo se borra una carpeta que sea una instalación de Meisterwerk: trae app/mw.py y su instalado.json adentro.
    Una copia de desarrollo (o una prueba con MEISTERWERK_CONFIG en otro lado) nunca se borra."""
    return (os.path.isfile(os.path.join(programa, "app", "mw.py")) and instalado()
            and _mismo(os.path.dirname(os.path.dirname(CONFIG)), programa))


def borrar_al_salir(carpeta, espera=3):
    """Borra la carpeta del programa unos segundos después de cerrar Meisterwerk (Windows no deja borrar lo que está abierto)."""
    if os.name == "nt":
        orden = 'cmd /c "ping -n %d 127.0.0.1 >nul & rmdir /s /q "%s""' % (int(espera) + 1, carpeta)
        subprocess.Popen(orden, cwd=tempfile.gettempdir(), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, creationflags=0x08000000 | 0x00000200, close_fds=True)
    else:
        shutil.rmtree(carpeta, ignore_errors=True)


def desinstalar(programa=None, accesos=None):
    """Quita lo que puso el instalador: conectores de tus IA, accesos directos, el PATH, el comando y el programa.
    Tus análisis se quedan donde están. Devuelve [(ok, texto)]."""
    hecho = []
    conectadas = [d["id"] for d in detectar() if d["conectado"]]
    for r in conectar(conectadas, quitar=True) if conectadas else []:
        hecho.append((r["ok"], ("IA desconectada: %s" % r["nombre"]) if r["ok"] else "No pude desconectar %s: %s" % (r["nombre"], r["detalle"])))
    for d in (accesos if accesos is not None else ([escritorio(), programas_inicio()] if os.name == "nt" else [])):
        p = os.path.join(d, "Meisterwerk.lnk")
        if os.path.isfile(p):
            try:
                os.remove(p)
                hecho.append((True, "Acceso directo quitado: %s" % p))
            except OSError as e:
                hecho.append((False, "No pude quitar %s: %s" % (p, e)))
    if sys.platform == "darwin" and es_app_mac(app_mac()):
        try:
            shutil.rmtree(app_mac())
            hecho.append((True, "App quitada de tus Aplicaciones: %s" % app_mac()))
        except OSError as e:
            hecho.append((False, "No pude quitar %s: %s" % (app_mac(), e)))
    b = carpeta_bin()
    try:
        if _quitar_del_path(b):
            hecho.append((True, "Comando quitado del PATH: %s" % b))
    except OSError as e:
        hecho.append((False, "No pude quitar %s del PATH: %s" % (b, e)))
    datos = datos_defecto()
    programa = programa or os.path.dirname(AQUI)
    if es_instalacion(programa):
        borrar_al_salir(programa)
        hecho.append((True, "El programa se borra al cerrar: %s" % programa))
    else:
        hecho.append((True, "Copia de desarrollo: no borré el programa (%s)" % programa))
    hecho.append((True, "Tus análisis se quedan en %s" % datos))
    return hecho
