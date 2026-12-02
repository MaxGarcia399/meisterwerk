# -*- coding: utf-8 -*-
"""Pruebas del soporte de Mac (1.5): certificados de Python, Codex sin tomllib (Python 3.9), Meisterwerk.app con su
icono, el PATH en .zprofile, desinstalar y el instalador de una línea (docs/install.sh) de punta a punta.

Todo corre con una casa y carpetas temporales: nunca toca tu .zprofile, tus Aplicaciones, tus IA ni tu biblioteca, y no
abre ventanas (el navegador se reemplaza con BROWSER=true). Lo que solo existe en Mac se salta en otros sistemas.

    python -I test_mac.py
"""

import json
import os
import plistlib
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from unittest import mock

RAIZ = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
AQUI = os.path.join(RAIZ, "app")
MW = os.path.join(AQUI, "mw.py")
INSTALL_SH = os.path.join(RAIZ, "docs", "install.sh")
sys.dont_write_bytecode = True
sys.path.insert(0, AQUI)
import instalador  # noqa: E402
import mw  # noqa: E402
import terminal as T  # noqa: E402

EN_MAC = sys.platform == "darwin"
POSIX = os.name != "nt"


def puerto_libre():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


class Base(unittest.TestCase):
    def setUp(self):
        self.tmps = []
        self.casa = self.tmp()
        self.env = mock.patch.dict(os.environ, {"MEISTERWERK_CASA": self.casa, "MEISTERWERK_SIN_CLI": "1"})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        for t in self.tmps:
            shutil.rmtree(t, ignore_errors=True)

    def tmp(self):
        t = tempfile.mkdtemp(prefix="mw-mac-")
        self.tmps.append(t)
        return t


@unittest.skipUnless(POSIX, "Windows usa el almacén de certificados del sistema")
class PruebaCertificados(unittest.TestCase):
    """El Python de python.org en Mac llega sin certificados: sin ellos fallaban SEC, Yahoo y actualizar."""

    def correr(self, codigo, **env):
        e = dict(os.environ, **env)
        e.pop("MEISTERWERK_DATOS", None)
        return subprocess.run([sys.executable, "-I", "-c", "import sys; sys.path.insert(0, %r); %s" % (AQUI, codigo)],
                              capture_output=True, text=True, env=e, timeout=60)

    def test_sin_certificados_usa_los_del_sistema(self):
        # SSL_CERT_FILE/DIR vacíos = un Python que no tiene dónde buscarlos (lo que pasa en el de python.org)
        sin = {"SSL_CERT_FILE": "", "SSL_CERT_DIR": ""}
        antes = self.correr("import ssl; print(ssl.create_default_context().cert_store_stats()['x509_ca'])", **sin)
        if antes.stdout.strip() != "0":  # el Python 3.9 de Apple (LibreSSL) los encuentra igual: ahí no hay nada que arreglar
            r = self.correr("import ssl, mw; print(mw.CERTIFICADOS, ssl.create_default_context().cert_store_stats()['x509_ca'])", **sin)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertGreater(int(r.stdout.split()[-1]), 50)
            return
        r = self.correr("import os, ssl, mw; print(mw.CERTIFICADOS); print(os.environ['SSL_CERT_FILE']);"
                        "print(ssl.create_default_context().cert_store_stats()['x509_ca'])", **sin)
        self.assertEqual(r.returncode, 0, r.stderr)
        puesto, entorno, cas = r.stdout.split()
        self.assertEqual(puesto, entorno)
        self.assertTrue(os.path.isfile(puesto))
        self.assertGreater(int(cas), 50)

    def test_con_certificados_no_toca_nada(self):
        r = self.correr("import os, mw; print(mw.CERTIFICADOS, os.environ.get('SSL_CERT_FILE', '-'))",
                        SSL_CERT_FILE=os.path.join(tempfile.gettempdir(), "mis-certificados.pem"))
        self.assertEqual(r.stdout.split()[0], "None", r.stderr)


class PruebaCodexSinTomllib(Base):
    """Python 3.9 (el de las herramientas de Apple) no trae tomllib: el conector de Codex se leía como «sin biblioteca»."""

    def test_lee_lo_que_escribe_conectar(self):
        datos = os.path.join(self.tmp(), "Mis análisis", "o'neil")
        c = instalador.ClienteCodex()
        c.conectar(datos)
        with open(c.ruta(), encoding="utf-8") as f:
            texto = f.read()
        m = c._BLOQUE.search(texto)
        self.assertEqual(c._args_sin_tomllib(m.group(0)), instalador.servidor_mcp(datos)[1])
        with mock.patch.dict(sys.modules, {"tomllib": None}):  # como en 3.9
            self.assertEqual(c.args_actuales(), instalador.servidor_mcp(datos)[1])
            self.assertEqual({b["id"]: b["datos"] for b in instalador.bibliotecas_de_ias()}.get("codex"), os.path.abspath(datos))

    def test_rutas_de_windows(self):
        bloque = "[mcp_servers.meisterwerk]\ncommand = 'C:\\Py\\python.exe'\nargs = ['C:\\Users\\x\\mw.py', '--datos', \"D:\\\\a\\\"b\", 'mcp']\n"
        self.assertEqual(instalador.ClienteCodex._args_sin_tomllib(bloque), ["C:\\Users\\x\\mw.py", "--datos", 'D:\\a"b', "mcp"])


@unittest.skipUnless(POSIX, "el PATH de Windows lo pone install.ps1 en el registro")
class PruebaPath(Base):
    def test_agrega_una_vez_y_desinstalar_lo_deja_como_estaba(self):
        zp = os.path.join(self.casa, ".zprofile")
        original = "export EDITOR=vim\n# mío\n"
        with open(zp, "w", encoding="utf-8") as f:
            f.write(original)
        b = os.path.join(self.casa, "Library", "Application Support", "Meisterwerk", "bin")
        with mock.patch.dict(os.environ, {"SHELL": "/bin/zsh", "PATH": "/usr/bin:/bin"}):
            self.assertIn(zp, instalador.agregar_al_path(b))
            with open(zp, encoding="utf-8") as f:
                una = f.read()
            self.assertTrue(una.startswith(original))
            self.assertIn('export PATH="$HOME/Library/Application Support/Meisterwerk/bin:$PATH"', una)
            self.assertEqual(instalador.agregar_al_path(b), [])  # idempotente
            with open(zp, encoding="utf-8") as f:
                self.assertEqual(f.read(), una)
            # el bloque de verdad funciona en un shell (con el espacio de «Application Support»)
            r = subprocess.run(["/bin/sh", "-c", '. "$1"; echo "$PATH"', "sh", zp], capture_output=True, text=True,
                               env={"HOME": self.casa, "PATH": "/usr/bin:/bin"})
            self.assertTrue(r.stdout.startswith(b + ":"), r.stdout)
            self.assertTrue(instalador._quitar_del_path(b))
            with open(zp, encoding="utf-8") as f:
                self.assertEqual(f.read(), original)
            self.assertFalse(instalador._quitar_del_path(b))

    def test_si_ya_esta_en_el_path_no_toca_nada(self):
        b = self.tmp()
        with mock.patch.dict(os.environ, {"SHELL": "/bin/zsh", "PATH": "/usr/bin:%s:/bin" % b}):
            self.assertEqual(instalador.agregar_al_path(b), [])
        self.assertFalse(os.path.exists(os.path.join(self.casa, ".zprofile")))

    def test_sin_path_por_variable(self):
        with mock.patch.dict(os.environ, {"MEISTERWERK_SIN_PATH": "1", "PATH": "/usr/bin"}):
            self.assertEqual(instalador.agregar_al_path(self.tmp()), [])


@unittest.skipUnless(EN_MAC, "Meisterwerk.app solo existe en Mac")
class PruebaAppMac(Base):
    def test_app_completa_y_abre_el_programa(self):
        app = os.path.join(self.casa, "Applications", "Meisterwerk.app")
        self.assertEqual(mw.crear_app_mac(app, "/Applications/Safari.app"), app)
        with open(os.path.join(app, "Contents", "Info.plist"), "rb") as f:
            p = plistlib.load(f)
        self.assertEqual((p["CFBundleExecutable"], p["CFBundleIdentifier"], p["CFBundleShortVersionString"], p["LSUIElement"]),
                         ("Meisterwerk", instalador.ID_APP_MAC, mw.VERSION_APP, True))
        self.assertTrue(instalador.es_app_mac(app))
        # icono .icns: cabecera, largo total y un PNG por cada tamaño
        with open(os.path.join(app, "Contents", "Resources", p["CFBundleIconFile"] + ".icns"), "rb") as f:
            icns = f.read()
        self.assertEqual(icns[:4], b"icns")
        self.assertEqual(struct.unpack(">I", icns[4:8])[0], len(icns))
        i, tipos = 8, []
        while i < len(icns):
            t, n = icns[i:i + 4], struct.unpack(">I", icns[i + 4:i + 8])[0]
            self.assertEqual(icns[i + 8:i + 16], b"\x89PNG\r\n\x1a\n")
            tipos.append(t)
            i += n
        self.assertEqual(tipos, [b"icp4", b"icp5", b"icp6", b"ic07", b"ic08", b"ic09"])
        exe = os.path.join(app, "Contents", "MacOS", "Meisterwerk")
        self.assertTrue(os.access(exe, os.X_OK))
        self.assertEqual(subprocess.run(["/bin/sh", "-n", exe]).returncode, 0)
        with open(exe, encoding="utf-8") as f:
            self.assertIn("--navegador /Applications/Safari.app", f.read())
        # lo que hace el doble clic: arranca el programa (aquí en un puerto propio, sin abrir el navegador)
        datos, puerto = self.tmp(), puerto_libre()
        env = dict(os.environ, MEISTERWERK_DATOS=datos, MEISTERWERK_NO_TOCAR_IA="1", BROWSER="true")
        proc = subprocess.Popen([exe, "--puerto", str(puerto), "--no-abrir"], env=env)
        try:
            estado = None
            for _ in range(100):
                try:
                    with urllib.request.urlopen("http://127.0.0.1:%d/api/estado" % puerto, timeout=1) as r:
                        estado = json.loads(r.read().decode("utf-8"))
                    break
                except OSError:
                    time.sleep(0.1)
            self.assertEqual((estado or {}).get("servidor"), "mw.py")
        finally:
            proc.terminate()
            proc.wait(10)

    def test_no_pisa_otra_app_con_el_mismo_nombre(self):
        app = os.path.join(self.casa, "Applications", "Meisterwerk.app")
        os.makedirs(os.path.join(app, "Contents"))
        with open(os.path.join(app, "Contents", "Info.plist"), "wb") as f:
            plistlib.dump({"CFBundleIdentifier": "com.otra.app"}, f)
        with self.assertRaises(mw.MWError):
            mw.crear_app_mac(app)
        self.assertFalse(instalador.es_app_mac(app))

    def test_desinstalar_quita_app_y_path(self):
        cfg = os.path.join(self.tmp(), "instalado.json")
        with mock.patch.dict(os.environ, {"SHELL": "/bin/zsh", "PATH": "/usr/bin"}), mock.patch.object(instalador, "CONFIG", cfg):
            mw.crear_app_mac(instalador.app_mac())
            instalador.agregar_al_path(instalador.carpeta_bin())
            hecho = instalador.desinstalar(programa=self.tmp(), accesos=[])
        textos = " · ".join(t for _, t in hecho)
        self.assertTrue(all(ok for ok, _ in hecho), textos)
        self.assertFalse(os.path.exists(instalador.app_mac()))
        self.assertIn("App quitada", textos)
        self.assertIn("Comando quitado del PATH", textos)
        with open(os.path.join(self.casa, ".zprofile"), encoding="utf-8") as f:
            self.assertNotIn("meisterwerk", f.read())

    def test_icono_por_comando(self):
        carpeta = self.tmp()
        r = subprocess.run([sys.executable, MW, "--json", "icono", "--carpeta", carpeta], capture_output=True, text=True,
                           env=dict(os.environ, MEISTERWERK_NO_TOCAR_IA="1"), timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout)["accesos"], [os.path.join(carpeta, "Meisterwerk.app")])


class PruebaNavegadoresMac(unittest.TestCase):
    @unittest.skipUnless(EN_MAC, "solo Mac")
    def test_lista_y_abre_apps(self):
        if not os.path.isdir("/Applications/Safari.app"):
            self.skipTest("sin Safari")
        lista = dict(T.navegadores())
        self.assertEqual(lista.get("Safari"), "/Applications/Safari.app")
        self.assertEqual(T.nombre_navegador("/Applications/Safari.app"), "Safari")
        self.assertEqual(T.nombre_navegador("/Applications/Otro Navegador.app/"), "Otro Navegador")
        self.assertTrue(mw.es_navegador("/Applications/Safari.app"))
        with mock.patch("subprocess.Popen") as p, mock.patch("webbrowser.open") as w:
            mw.abrir_navegador("http://127.0.0.1:1/", "/Applications/Safari.app")
        self.assertEqual(p.call_args[0][0], ["open", "-a", "/Applications/Safari.app", "http://127.0.0.1:1/"])
        w.assert_not_called()

    def test_navegador_que_no_existe_usa_el_del_sistema(self):
        with mock.patch("subprocess.Popen") as p, mock.patch("webbrowser.open") as w:
            mw.abrir_navegador("http://127.0.0.1:1/", "/no/existe/Navegador.app")
        p.assert_not_called()
        w.assert_called_once()


@unittest.skipUnless(POSIX and shutil.which("bash") and shutil.which("unzip"), "install.sh es para Mac y Linux")
class PruebaInstallSh(unittest.TestCase):
    """`curl … | bash` de punta a punta, con el zip que arma empaquetar.py y una casa temporal."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="mw-installsh-")
        r = subprocess.run([sys.executable, "-I", os.path.join(RAIZ, "empaquetar.py")], capture_output=True, text=True, timeout=120)
        assert r.returncode == 0, r.stderr
        cls.zip = os.path.join(cls.tmp, "meisterwerk.zip")
        shutil.copy(os.path.join(RAIZ, "dist", "meisterwerk.zip"), cls.zip)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def instalar(self, casa, destino, extra=None):
        env = {"HOME": casa, "PATH": os.path.dirname(sys.executable) + ":/usr/bin:/bin:/usr/sbin:/sbin", "SHELL": "/bin/zsh",
               "MEISTERWERK_ZIP": self.zip, "MEISTERWERK_DESTINO": destino, "MEISTERWERK_NO_PREGUNTAR": "1",
               "MEISTERWERK_SIN_CLI": "1", "MEISTERWERK_NO_TOCAR_IA": "1", "BROWSER": "true", "TMPDIR": self.tmp}
        env.update(extra or {})
        with open(INSTALL_SH, "rb") as f:  # como «curl … | bash»: el script llega por la entrada
            return subprocess.run(["bash"], input=f.read(), capture_output=True, env=env, timeout=300)

    def test_instala_de_punta_a_punta(self):
        casa = tempfile.mkdtemp(dir=self.tmp)
        destino = os.path.join(casa, "Library", "Application Support", "Meisterwerk")
        r = self.instalar(casa, destino)
        salida = r.stdout.decode("utf-8", "replace") + r.stderr.decode("utf-8", "replace")
        self.assertEqual(r.returncode, 0, salida)
        self.assertIn("Listo", salida)
        self.assertTrue(os.path.isfile(os.path.join(destino, "app", "mw.py")))
        with open(os.path.join(destino, "app", "instalado.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["version"], mw.VERSION_APP)
        with open(os.path.join(casa, ".zprofile"), encoding="utf-8") as f:
            self.assertIn("Application Support/Meisterwerk/bin", f.read())
        if EN_MAC:
            self.assertTrue(instalador_es_app(os.path.join(casa, "Applications", "Meisterwerk.app")))
        # el comando funciona y ve la biblioteca nueva (con el ejemplo)
        l = subprocess.run([os.path.join(destino, "bin", "meisterwerk"), "--json", "listar"], capture_output=True, text=True,
                           env={"HOME": casa, "PATH": "/usr/bin:/bin", "MEISTERWERK_NO_TOCAR_IA": "1"}, timeout=60)
        self.assertEqual(l.returncode, 0, l.stderr)
        d = json.loads(l.stdout)
        self.assertEqual(os.path.realpath(d["datos"]), os.path.realpath(os.path.join(casa, "Documents", "Meisterwerk")))
        self.assertTrue(d["analisis"])
        # reinstalar (= actualizar a mano) no duplica el PATH ni toca tus análisis
        r2 = self.instalar(casa, destino)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        with open(os.path.join(casa, ".zprofile"), encoding="utf-8") as f:
            self.assertEqual(f.read().count(">>> meisterwerk >>>"), 1)

    def test_zip_roto_falla_claro(self):
        casa = tempfile.mkdtemp(dir=self.tmp)
        malo = os.path.join(self.tmp, "malo.zip")
        with open(malo, "wb") as f:
            f.write(b"no soy un zip")
        r = self.instalar(casa, os.path.join(casa, "dest"), {"MEISTERWERK_ZIP": malo})
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("No pude abrir el paquete", r.stdout.decode("utf-8", "replace"))
        self.assertFalse(os.path.exists(os.path.join(casa, "dest", "app")))


def instalador_es_app(app):
    return instalador.es_app_mac(app)


if __name__ == "__main__":
    unittest.main(verbosity=1)
