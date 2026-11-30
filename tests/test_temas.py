# -*- coding: utf-8 -*-
"""Pruebas de los temas de color (v1): la ruta /api/tema del servidor, el archivo .config.json de la biblioteca y la
paleta de la terminal (24 bits y 256 colores).

Todo corre SIN red, sobre una biblioteca temporal y en un puerto al azar. No abre ninguna ventana: la terminal se
prueba llamando a sus funciones y dibujando a texto.

    python -I test_temas.py
"""

import io
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request

AQUI = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app"))
EJEMPLO = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "ejemplos", "DNUT.mwk.json"))
sys.dont_write_bytecode = True
sys.path.insert(0, AQUI)
import mw  # noqa: E402
import terminal as T  # noqa: E402

OCHO = {"naranja": "#DD4F12", "ambar": "#FFA028", "fosforo": "#3DDC84", "hielo": "#35C3F3", "violeta": "#A98BFF",
        "magenta": "#F2559E", "rojo": "#F0483E", "blanco": "#E6E3DA"}
# lo que significa algo (ganancia, pérdida, estado, aviso): un tema NO lo puede mover
FIJAS = ("bg", "barra", "barra2", "linea", "tx", "tx2", "mu", "ver", "roj", "azu", "zsub", "zsob", "fcom", "apag", "avi", "jus")
ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="mwtemas-")
        self.cfg = os.path.join(self.dir, ".config.json")
        self.bib = mw.Biblioteca(self.dir)

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def en_disco(self):
        with io.open(self.cfg, encoding="utf-8") as f:
            return json.load(f)

    def escribir_cfg(self, obj):
        with io.open(self.cfg, "w", encoding="utf-8") as f:
            if isinstance(obj, str):
                f.write(obj)
            else:
                json.dump(obj, f, ensure_ascii=False)


class PruebaFunciones(Base):
    """tema_validar, tema_leer y tema_guardar, sin servidor."""

    def test_los_ocho_de_fabrica(self):
        self.assertEqual({k: c for k, _, c in mw.TEMAS}, OCHO)
        self.assertEqual(mw.TEMA_DEFECTO, "naranja")
        self.assertEqual([n for _, n, _ in mw.TEMAS], ["Naranja", "Ámbar", "Fósforo", "Hielo", "Violeta", "Magenta", "Rojo", "Blanco"])

    def test_sin_archivo_es_naranja(self):
        self.assertEqual(mw.tema_leer(self.dir), {"id": "naranja", "acento": "#DD4F12", "guardado": False})
        self.assertFalse(os.path.exists(self.cfg), "leer no debe crear el archivo")

    def test_guardar_y_leer_cada_uno(self):
        for i, c in OCHO.items():
            self.assertEqual(mw.tema_guardar(self.dir, {"id": i}), {"id": i, "acento": c, "guardado": True})
            self.assertEqual(self.en_disco()["tema"], {"id": i, "acento": c})
            self.assertEqual(mw.tema_leer(self.dir), {"id": i, "acento": c, "guardado": True})

    def test_un_tema_fijo_lleva_siempre_su_color(self):
        self.assertEqual(mw.tema_validar({"id": "hielo", "acento": "#000000"}), {"id": "hielo", "acento": "#35C3F3"})
        self.assertEqual(mw.tema_validar({"id": "hielo", "acento": "no es un color"}), {"id": "hielo", "acento": "#35C3F3"})

    def test_tema_enchufado_trae_su_color(self):
        self.assertEqual(mw.tema_validar({"id": "hora-del-dia", "acento": "#12ab9f"}), {"id": "hora-del-dia", "acento": "#12AB9F"})
        self.assertEqual(mw.tema_validar({"id": "hora", "acento": "#12ab9f", "terminal": "#ffcc00"}), {"id": "hora", "acento": "#12AB9F", "terminal": "#FFCC00"})
        self.assertEqual(mw.tema_validar({"id": "rojo", "terminal": ""}), {"id": "rojo", "acento": "#F0483E"})
        self.assertEqual(mw.tema_validar({"id": "rojo", "terminal": None, "otra": 1}), {"id": "rojo", "acento": "#F0483E"})

    def test_entradas_malas(self):
        malas = [None, "naranja", 7, [], ["naranja"], {}, {"id": None}, {"id": 5}, {"id": ""}, {"id": "Naranja"}, {"id": "con espacio"}, {"id": "../x"},
                 {"id": "x" * 33}, {"id": "-raro"}, {"id": "nuevo"}, {"id": "nuevo", "acento": "rojo"}, {"id": "nuevo", "acento": "#12345"},
                 {"id": "nuevo", "acento": "#12345G"}, {"id": "nuevo", "acento": 123456}, {"id": "nuevo", "acento": "#123456\n"},
                 {"id": "rojo", "terminal": "azul"}, {"id": "rojo", "terminal": 5}, {"id": "rojo", "terminal": "#FFF"}]
        for m in malas:
            with self.assertRaises(mw.MWError, msg=repr(m)) as c:
                mw.tema_validar(m)
            self.assertEqual(c.exception.status, 400)
            with self.assertRaises(mw.MWError, msg=repr(m)):
                mw.tema_guardar(self.dir, m)
        self.assertFalse(os.path.exists(self.cfg), "una entrada mala no debe escribir nada")

    def test_conserva_las_demas_claves(self):
        self.escribir_cfg({"sec_contacto": "alguien@ejemplo.com", "otra": {"a": [1, 2, 3], "ñ": "acentuación"}, "tema": {"id": "rojo", "acento": "#F0483E"}})
        mw.tema_guardar(self.dir, {"id": "violeta"})
        self.assertEqual(self.en_disco(), {"sec_contacto": "alguien@ejemplo.com", "otra": {"a": [1, 2, 3], "ñ": "acentuación"}, "tema": {"id": "violeta", "acento": "#A98BFF"}})
        self.assertEqual([n for n in os.listdir(self.dir) if n.endswith(".tmp")], [], "no deben quedar archivos temporales")

    def test_convive_con_el_contacto_de_la_tesis(self):
        import tesis
        mw.tema_guardar(self.dir, {"id": "magenta"})
        tesis.guardar_contacto(self.bib, "alguien@ejemplo.com")
        self.assertEqual(self.en_disco(), {"tema": {"id": "magenta", "acento": "#F2559E"}, "sec_contacto": "alguien@ejemplo.com"})
        mw.tema_guardar(self.dir, {"id": "hielo"})
        self.assertEqual(tesis.contacto(self.bib), "alguien@ejemplo.com")
        self.assertEqual(mw.tema_leer(self.dir)["id"], "hielo")

    def test_lo_guardado_que_no_sirve_cae_en_naranja(self):
        for raro in ("esto no es json", "[1, 2]", {"tema": "rojo"}, {"tema": {"id": "inventado"}}, {"tema": {"id": "inventado", "acento": "zzz"}},
                     {"tema": {"id": "MAL ID", "acento": "#FFFFFF"}}, {"tema": None}, {"tema": 5}):
            self.escribir_cfg(raro)
            self.assertEqual(mw.tema_leer(self.dir), {"id": "naranja", "acento": "#DD4F12", "guardado": False}, repr(raro))
        self.escribir_cfg("esto no es json")
        mw.tema_guardar(self.dir, {"id": "ambar"})  # un archivo dañado se rehace
        self.assertEqual(self.en_disco(), {"tema": {"id": "ambar", "acento": "#FFA028"}})

    def test_muchos_a_la_vez_no_rompen_el_archivo(self):
        self.escribir_cfg({"sec_contacto": "alguien@ejemplo.com"})
        ids, errores = list(OCHO), []

        def uno(k):
            try:
                for j in range(12):
                    mw.tema_guardar(self.dir, {"id": ids[(k + j) % 8]})
            except Exception as e:  # noqa: BLE001
                errores.append(e)
        hilos = [threading.Thread(target=uno, args=(k,)) for k in range(6)]
        [h.start() for h in hilos]
        [h.join() for h in hilos]
        self.assertEqual(errores, [])
        d = self.en_disco()
        self.assertEqual(d["sec_contacto"], "alguien@ejemplo.com")
        self.assertEqual(d["tema"]["acento"], OCHO[d["tema"]["id"]])


class PruebaHTTP(Base):
    """GET/PUT /api/tema contra el servidor de verdad, en un puerto al azar."""

    def setUp(self):
        super().setUp()
        self.srv = mw.crear_servidor(self.bib, puerto=0)
        self.puerto = self.srv.server_address[1]
        self.assertNotEqual(self.puerto, 8765)
        self.hilo = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.hilo.start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.hilo.join(5)
        super().tearDown()

    def pedir(self, metodo, ruta, cuerpo=None, crudo=None):
        datos = crudo if crudo is not None else (json.dumps(cuerpo).encode("utf-8") if cuerpo is not None else None)
        req = urllib.request.Request("http://127.0.0.1:%d%s" % (self.puerto, ruta), data=datos, method=metodo, headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read().decode("utf-8"))

    def test_de_fabrica(self):
        self.assertEqual(self.pedir("GET", "/api/tema"), (200, {"ok": True, "id": "naranja", "acento": "#DD4F12", "guardado": False}))
        self.assertFalse(os.path.exists(self.cfg))

    def test_poner_los_ocho(self):
        for i, c in OCHO.items():
            self.assertEqual(self.pedir("PUT", "/api/tema", {"id": i, "acento": c}), (200, {"ok": True, "id": i, "acento": c, "guardado": True}))
            self.assertEqual(self.pedir("GET", "/api/tema"), (200, {"ok": True, "id": i, "acento": c, "guardado": True}))
            self.assertEqual(self.en_disco(), {"tema": {"id": i, "acento": c}})

    def test_conserva_el_resto_del_archivo(self):
        self.escribir_cfg({"sec_contacto": "alguien@ejemplo.com", "feeds": {"AAA": "https://ejemplo.com/rss"}})
        self.assertEqual(self.pedir("PUT", "/api/tema", {"id": "fosforo"})[0], 200)
        self.assertEqual(self.en_disco(), {"sec_contacto": "alguien@ejemplo.com", "feeds": {"AAA": "https://ejemplo.com/rss"}, "tema": {"id": "fosforo", "acento": "#3DDC84"}})

    def test_tema_enchufado_con_color_para_la_terminal(self):
        st, j = self.pedir("PUT", "/api/tema", {"id": "hora", "acento": "#102030", "terminal": "#88aaff"})
        self.assertEqual((st, j), (200, {"ok": True, "id": "hora", "acento": "#102030", "terminal": "#88AAFF", "guardado": True}))
        self.assertEqual(self.en_disco()["tema"], {"id": "hora", "acento": "#102030", "terminal": "#88AAFF"})

    def test_entradas_malas_dan_400_y_no_escriben(self):
        self.pedir("PUT", "/api/tema", {"id": "rojo"})
        antes = open(self.cfg, "rb").read()
        for m in ({"id": "NO"}, {"id": "nuevo"}, {"id": "nuevo", "acento": "verde"}, {"acento": "#FFFFFF"}, ["rojo"], "rojo", 3, {"id": "rojo", "terminal": "x"}):
            st, j = self.pedir("PUT", "/api/tema", m)
            self.assertEqual(st, 400, repr(m))
            self.assertFalse(j["ok"])
            self.assertTrue(j["error"])
        for crudo in (b"", b"{id: rojo}", b"\xff\xfe\x00"):
            st, j = self.pedir("PUT", "/api/tema", crudo=crudo)
            self.assertEqual(st, 400, repr(crudo))
        self.assertEqual(open(self.cfg, "rb").read(), antes)
        self.assertEqual(self.pedir("GET", "/api/tema")[1]["id"], "rojo")

    def test_otros_metodos_no(self):
        for m in ("POST", "DELETE", "PATCH"):
            st, j = self.pedir(m, "/api/tema", {"id": "rojo"})
            self.assertEqual(st, 405, m)
        self.assertEqual(self.pedir("GET", "/api/tema/otra")[0], 404)
        self.assertFalse(os.path.exists(self.cfg))

    def test_una_pagina_de_internet_no_puede_leerlo(self):
        req = urllib.request.Request("http://127.0.0.1:%d/api/tema" % self.puerto, headers={"Origin": "https://ejemplo.com"})
        with self.assertRaises(urllib.error.HTTPError) as e:  # seguridad v1: ahora además se rechaza (403)
            urllib.request.urlopen(req, timeout=10)
        with e.exception as r:
            self.assertEqual(r.code, 403)
            self.assertIsNone(r.headers.get("Access-Control-Allow-Origin"))


class PruebaTerminal(Base):
    """La paleta de la terminal sigue al tema; lo que significa algo no se mueve."""

    def setUp(self):
        super().setUp()
        self._p, self._true, self._tema = dict(T.P), T.TRUE, dict(T.TEMA)
        self._esc, self._tam, self._ias = T.escribir, T.shutil.get_terminal_size, mw.ias_conectadas
        self.salida = []
        T.escribir = lambda s: self.salida.append(s)
        T.shutil.get_terminal_size = lambda d=None: os.terminal_size((121, 36))
        mw.ias_conectadas = lambda: []
        T.TEMA.update({"raiz": None, "acento": None, "firma": None, "visto": 0.0})

    def tearDown(self):
        T.P.clear()
        T.P.update(self._p)
        T.TRUE = self._true
        T.TEMA.clear()
        T.TEMA.update(self._tema)
        T._COL.clear()
        T.escribir, T.shutil.get_terminal_size, mw.ias_conectadas = self._esc, self._tam, self._ias
        super().tearDown()

    def test_claves_que_mueve_el_tema(self):
        self.assertEqual(T.CLAVES_TEMA, ("lat", "latO", "amb", "sel", "ama"))
        # Naranja: los cuatro valores exactos que aprobó el dueño
        self.assertEqual(T.paleta_tema("#DD4F12"), {"lat": "#DD4F12", "latO": "#8A2E08", "amb": "#F0703A", "sel": "#2A1206", "ama": "#EB9976"})
        self.assertEqual({k: self._p[k] for k in T.CLAVES_TEMA}, T.PALETA_FABRICA, "recién cargada, la terminal ya es Naranja")
        for i, c in OCHO.items():
            p = T.paleta_tema(c)
            self.assertEqual(sorted(p), ["ama", "amb", "lat", "latO", "sel"])
            self.assertEqual(p["lat"], c, "los ocho de fábrica se leen bien: no se tocan (%s)" % i)
            for v in p.values():
                self.assertRegex(v, r"^#[0-9A-F]{6}$")
            self.assertGreater(T._luz(p["amb"]), T._luz(p["lat"]) - 1e-9, "«amb» es el acento claro")
            self.assertLess(T._luz(p["latO"]), T._luz(p["lat"]), "«latO» es el acento oscuro")
            self.assertLess(T._luz(p["sel"]), 0.05, "el fondo de la fila elegida sigue siendo oscuro")
            self.assertGreaterEqual(T._contraste(p["lat"], T.P["bg"]), 4.5, "la marca y el acento se leen sobre el fondo")
            self.assertGreaterEqual(T._contraste(p["amb"], p["sel"]), 4.5, "la fila elegida se lee")

    def test_lo_que_significa_algo_no_se_mueve(self):
        antes = {k: T.P[k] for k in FIJAS}
        self.assertEqual((T.P["avi"], T.P["jus"]), ("#F0A830", "#C9A45C"), "aviso y precio justo: los de siempre")
        self.assertEqual(sorted(set(T.P) - set(FIJAS)), sorted(T.CLAVES_TEMA))
        for c in list(OCHO.values()) + ["#000000", "#FFFFFF", "#0000FF"]:
            T.aplicar_tema(c)
            self.assertEqual({k: T.P[k] for k in FIJAS}, antes, c)
        # los veredictos siguen con sus colores: verde compra, latón precio justo, rojo sobrevaluada, ámbar revisar
        self.assertEqual({k: v[1] for k, v in T.EST.items()}, {"compra": "ver", "sub": "ver", "justa": "jus", "sobre": "roj", "rev": "avi", "sinv": "mu", "espera": "mu"})
        self.assertEqual(T.FONDO_EST, {"compra": "ver", "sub": "zsub", "justa": "jus", "sobre": "zsob", "rev": "avi"})
        T.aplicar_tema("#35C3F3")
        self.assertIn(T.fg("ver"), T.color_pct(0.05))
        self.assertIn(T.fg("roj"), T.color_pct(-0.05))
        self.assertIn(T.fg("avi"), T.chip("rev"))
        self.assertNotIn(T.fg("lat"), T.chip("rev"))
        self.assertIn(T.fg("jus"), T.chip("justa"))
        self.assertNotIn(T.fg("lat"), T.chip("justa"))
        self.assertEqual(T._zona(10, 21, None), "jus")

    def test_24_bits(self):
        T.TRUE = True
        T.aplicar_tema("#35C3F3")
        self.assertEqual(T.fg("lat"), "\x1b[38;2;53;195;243m")
        self.assertEqual(T.bg("lat"), "\x1b[48;2;53;195;243m")
        T.aplicar_tema("#F2559E")  # los códigos ya calculados no se quedan pegados
        self.assertEqual(T.fg("lat"), "\x1b[38;2;242;85;158m")
        self.assertEqual(T.bg("lat"), "\x1b[48;2;242;85;158m")
        self.assertEqual(T.fg("ver"), "\x1b[38;2;63;195;128m")

    def test_256_colores(self):
        T.TRUE = False
        vistos = {}
        for i, c in OCHO.items():
            T.aplicar_tema(c)
            m = re.fullmatch(r"\x1b\[38;5;(\d+)m", T.fg("lat"))
            self.assertTrue(m, (i, T.fg("lat")))
            n = int(m.group(1))
            self.assertTrue(16 <= n <= 231, n)
            self.assertEqual(n, T._a256(*T._rgb(c)))
            self.assertEqual(T.bg("lat"), "\x1b[48;5;%dm" % n)
            self.assertRegex(T.fg("amb"), r"^\x1b\[38;5;\d+m$")
            self.assertRegex(T.bg("sel"), r"^\x1b\[48;5;\d+m$")
            vistos[i] = n
        self.assertEqual(len(set(vistos.values())), 8, "en 256 colores los ocho temas siguen siendo distintos: %r" % vistos)
        self.assertEqual(T.fg("ver"), "\x1b[38;5;%dm" % T._a256(*T._rgb(T.P["ver"])))

    def test_acento_muy_oscuro_se_aclara(self):
        for oscuro in ("#000000", "#101010", "#200040", "#0000AA", "#3A0000"):
            a = T.acento_legible(oscuro)
            self.assertGreaterEqual(T._contraste(a, T.P["bg"]), 4.5, (oscuro, a))
            self.assertNotEqual(a, oscuro)
            self.assertEqual(T.paleta_tema(oscuro)["lat"], a)
        for raro in (None, "", "rojo", "#12", 5, "#GGGGGG"):
            self.assertEqual(T.acento_legible(raro), "#DD4F12", repr(raro))

    def test_lee_el_tema_de_la_biblioteca(self):
        self.assertEqual(T.leer_tema(self.dir), "#DD4F12")  # sin archivo: Naranja
        for i, c in OCHO.items():
            mw.tema_guardar(self.dir, {"id": i})
            self.assertEqual(T.leer_tema(self.dir), c)
        mw.tema_guardar(self.dir, {"id": "nocturno", "acento": "#101020", "terminal": "#8899FF"})
        self.assertEqual(T.leer_tema(self.dir), "#8899FF", "si el tema trae color para la terminal, gana ese")
        for raro in ("no es json", {"tema": {"id": "inventado"}}, {"tema": {"id": "x", "acento": "nada"}}, {"tema": 3}):
            self.escribir_cfg(raro)
            self.assertEqual(T.leer_tema(self.dir), "#DD4F12", repr(raro))
        self.assertEqual(T.leer_tema(os.path.join(self.dir, "no-existe")), "#DD4F12")
        viejo = mw.tema_leer
        try:
            del mw.tema_leer  # un mw.py anterior, sin temas
            self.assertEqual(T.leer_tema(self.dir), "#DD4F12")
        finally:
            mw.tema_leer = viejo

    def test_refresca_solo_cuando_cambia(self):
        lecturas = []
        viejo = mw.tema_leer
        mw.tema_leer = lambda r: (lecturas.append(r), viejo(r))[1]
        try:
            self.assertTrue(T.refrescar_tema(self.dir, cada=0), "primera vez: pone el de la biblioteca (Naranja)")
            self.assertEqual((T.P["lat"], len(lecturas)), ("#DD4F12", 1))
            for _ in range(50):
                self.assertFalse(T.refrescar_tema(self.dir, cada=0))
            self.assertEqual(len(lecturas), 1, "sin archivo no hay nada que releer")
            mw.tema_guardar(self.dir, {"id": "hielo"})
            self.assertFalse(T.refrescar_tema(self.dir, cada=3600), "dentro del intervalo ni siquiera mira el archivo")
            self.assertEqual(T.P["lat"], "#DD4F12")
            self.assertTrue(T.refrescar_tema(self.dir, cada=0))
            self.assertEqual((T.P["lat"], len(lecturas)), ("#35C3F3", 2))
            self.assertFalse(T.refrescar_tema(self.dir, cada=0))
            # otra clave del archivo cambia (la Tesis guarda su contacto): se relee, pero el color no cambió
            import tesis
            tesis.guardar_contacto(self.bib, "alguien@ejemplo.com")
            self.assertFalse(T.refrescar_tema(self.dir, cada=0))
            self.assertEqual(T.P["lat"], "#35C3F3")
            os.remove(self.cfg)
            self.assertTrue(T.refrescar_tema(self.dir, cada=0), "sin archivo vuelve a Naranja")
            self.assertEqual(T.P["lat"], "#DD4F12")
            self.assertTrue(T.refrescar_tema(None, forzar=True) is False and T.P["lat"] == "#DD4F12")
        finally:
            mw.tema_leer = viejo

    def _pantalla(self, vista):
        shutil.copy(EJEMPLO, os.path.join(self.dir, "DNUT.mwk.json"))
        d = T.Datos(mw.Biblioteca(self.dir), hilos=False)
        pan = T.Pantalla(d)
        pan.vista = vista
        return pan

    def test_la_pantalla_cambia_de_color_estando_abierta(self):
        """Lo que hace el bucle de la terminal: dibujar cada segundo. El tema cambia en disco y el siguiente dibujo ya lo trae."""
        T.TRUE = True
        for vista in ("menu", "monitor", "config"):
            pan = self._pantalla(vista)
            mw.tema_guardar(self.dir, {"id": "naranja"})
            T.TEMA["visto"] = 0.0
            self.salida.clear()
            pan.dibujar()
            uno = "".join(self.salida)
            self.assertIn("2;221;79;18m", uno, vista)
            texto1 = ANSI.sub("", uno)
            mw.tema_guardar(self.dir, {"id": "fosforo"})
            T.TEMA["visto"] = 0.0  # como si ya hubiera pasado el segundo
            self.salida.clear()
            pan.dibujar()
            dos = "".join(self.salida)
            self.assertIn("2;61;220;132m", dos, vista)
            self.assertNotIn("2;221;79;18m", dos, "no debe quedar nada del color anterior (%s)" % vista)
            if vista != "menu":  # el Inicio lleva reloj: el texto puede cambiar de un segundo a otro
                self.assertEqual(ANSI.sub("", dos), texto1, "solo cambia el color, no el texto")
            self.assertIn("MEISTERWERK", ANSI.sub("", dos))
            self.assertIn(T.bg("lat") + T.fg("bg") + T.B + " MEISTERWERK ", dos, "la marca va en el acento")

    def test_la_pantalla_en_256_colores(self):
        T.TRUE = False
        pan = self._pantalla("menu")
        mw.tema_guardar(self.dir, {"id": "violeta"})
        T.TEMA["visto"] = 0.0
        pan.dibujar()
        s = "".join(self.salida)
        self.assertNotIn("38;2;", s)
        self.assertNotIn("48;2;", s)
        self.assertIn("48;5;%dm" % T._a256(*T._rgb("#A98BFF")), s)

    def test_no_sale_a_la_red(self):
        import socket
        real = socket.socket.connect

        def nada(*a, **k):
            raise AssertionError("refrescar el tema no debe abrir conexiones")
        socket.socket.connect = nada
        try:
            mw.tema_guardar(self.dir, {"id": "rojo"})
            t0 = time.perf_counter()
            for _ in range(2000):
                T.refrescar_tema(self.dir, cada=0)
            self.assertLess(time.perf_counter() - t0, 2.0, "2000 revisiones deben ser casi gratis")
            self.assertEqual(T.P["lat"], "#F0483E")
        finally:
            socket.socket.connect = real


if __name__ == "__main__":
    unittest.main(verbosity=1)
