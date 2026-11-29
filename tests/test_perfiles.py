# -*- coding: utf-8 -*-
"""Pruebas de los perfiles (v1): varias bibliotecas completas en una instalación (cada perfil con SUS empresas, cuentas
y documentos), crear un perfil trayendo cosas de otro, cambiar de perfil, compartir un perfil en un archivo e importarlo
(como perfil nuevo o para actualizar uno), deshacer, y archivos hechos con mala intención.

Todo corre SIN red, sobre bibliotecas temporales y en puertos al azar. Los datos son inventados.

    python -I test_perfiles.py
"""
import copy
import datetime
import json
import os
import shutil
import socket
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.join(AQUI, "..", "app"))
sys.path.insert(0, AQUI)
import cartera as CAR  # noqa: E402
import instalador as INS  # noqa: E402
import mw  # noqa: E402
import perfiles as PERF  # noqa: E402
import tesis as TES  # noqa: E402
import test_inicio_v2 as T2  # noqa: E402  (la fuente de precios de mentira y la biblioteca de dos empresas)

B = mw.Biblioteca


def leer_bytes(ruta):
    with open(ruta, "rb") as f:
        return f.read()


def arbol(d, salvo=()):
    """{ruta relativa: bytes} de todo lo que hay bajo `d` (menos las carpetas de primer nivel en `salvo`)."""
    out = {}
    for base, dirs, archivos in os.walk(d):
        if base == d:
            dirs[:] = [x for x in dirs if x not in salvo]
        for n in archivos:
            r = os.path.join(base, n)
            out[os.path.relpath(r, d)] = leer_bytes(r)
    return out


def cartera_de(nombre_cuenta, ticker="AAA", cantidad=10, cid="c1"):
    hoy = datetime.date.today()
    dia = lambda n: (hoy - datetime.timedelta(days=n)).isoformat()
    c = CAR.vacia()
    c["cuentas"] = [{"id": cid, "nombre": nombre_cuenta, "pais": "US", "tipo": "broker_extranjero", "moneda": "USD", "plan": "Fijo",
                     "comision": {"por_accion": 0.005, "minimo": 1.0}, "ret_dividendos": 0.10, "efectivo": {"saldo": 321.5, "fecha": dia(1)}}]
    c["operaciones"] = [{"id": "dep-" + cid, "fecha": dia(60), "tipo": "deposito", "cuenta": cid, "cantidad": 1000, "moneda": "USD", "tc": 19.0},
                        {"id": "com-" + cid, "fecha": dia(50), "tipo": "compra", "cuenta": cid, "ticker": ticker, "cantidad": cantidad, "precio": 40, "moneda": "USD", "tc": 19.0}]
    return c


class Base(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="mwperf-")
        self.addCleanup(shutil.rmtree, self.d, True)
        self.bib, self.ids = T2.biblioteca_mapa(self.d)                       # AAA (valuada por la persona) y BBB, en «Carpeta»
        self.raiz = os.path.join(self.d, CAR.ARCHIVO)
        CAR.Cartera(self.d).guardar(cartera_de("Cuenta Original"))
        self.original = leer_bytes(self.raiz)
        self.per = PERF.Perfiles(self.d)

    def trabajo_en_aaa(self):
        """Le pone a AAA trabajo de la persona de todos los tipos (apuntes, tesis, criterios, precio a mano…)."""
        _, e = self.bib.leer(self.ids["AAA"], solo_id=True)
        e["notas"] = {"dash": "mi apunte privado"}
        e["tesis"] = {"estado": "borrador", "pasos": {"1": "mi tesis privada"}}
        e["historial"] = [{"fecha": "2026-11-01", "nota": "mi versión guardada"}]
        e["acep"] = {"current": 2.5}
        e["sel"] = dict(e.get("sel") or {}, escenario="Optimista")
        e["pesos"] = {"hist": 0.7, "ind": 0.3}
        e["valuacion"] = {"tuya": True}
        e["resumen"] = {"iv": 123.4, "sm": 98.7}
        e["precioActual"] = 55.5
        e["precioManualMeta"] = {"fecha": "2026-11-02"}
        e["precios"] = [{"f": "2026-11-27", "c": 49.0}]
        e["trimestral"] = [{"periodo": "2026 3Q", "eps": 1.5}]
        e["perfilEmpresa"] = {"industria": "Semiconductores", "sector": "Chips corregidos", "pais": "Estados Unidos", "manual": ["sector"], "fecha": "2026-11-20"}
        self.bib.guardar(e, id_url=self.ids["AAA"])
        return self.bib.leer(self.ids["AAA"], solo_id=True)[1]


class ConServidor(Base):
    def setUp(self):
        Base.setUp(self)
        self.fuente = T2.YahooFalso(fichas={"AAA": (50.0, "USD", 49.0), "BBB": (30.0, "USD", 30.0), "CCC": (10.0, "USD", 10.0), "MXN=X": (20.0, "MXN", 20.0)})
        self.srv, self.api = self.servidor(self.bib)
        self.puerto = self.srv.server_address[1]

    def servidor(self, bib):
        srv = mw.crear_servidor(bib, puerto=0, precios=self.fuente)
        puerto = srv.server_address[1]
        self.assertNotEqual(puerto, 8765)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)

        def api(metodo, ruta, cuerpo=None, crudo=False, perfil=None):
            cab = {"Content-Type": "application/json"}
            if perfil:
                cab["X-MW-Perfil"] = perfil
            req = urllib.request.Request("http://127.0.0.1:%d%s" % (puerto, ruta), method=metodo, data=json.dumps(cuerpo).encode("utf-8") if cuerpo is not None else None, headers=cab)
            try:
                with urllib.request.urlopen(req, timeout=30) as r:
                    b = r.read()
                    return r.status, (b if crudo else json.loads(b))
            except urllib.error.HTTPError as e:
                with e:
                    return e.code, json.loads(e.read())
        return srv, api

    def otra_instalacion(self):
        """Otra biblioteca (la de quien recibe el archivo), con su propio servidor: (carpeta, api)."""
        d = tempfile.mkdtemp(prefix="mwperf2-")
        self.addCleanup(shutil.rmtree, d, True)
        return d, self.servidor(B(d))[1]

    def nuevo(self, nombre="Otra", tipo="real", activar=True, color="#1F6FB5", api=None, **traer):
        st, j = (api or self.api)("POST", "/api/perfiles", {"nombre": nombre, "tipo": tipo, "color": color, "activar": activar, "traer": traer or None})
        self.assertEqual(st, 200, j)
        return j["creado"]

    def exportar(self, pid, **op):
        st, b = self.api("GET", "/api/perfiles/%s/exportar?%s" % (pid, "&".join("%s=1" % k for k, v in op.items() if v)), crudo=True)
        self.assertEqual(st, 200)
        return json.loads(b), b.decode("utf-8")

    def tickers(self, api=None, **k):
        return sorted(a["ticker"] for a in (api or self.api)("GET", "/api/biblioteca", **k)[1]["analisis"])


# ---------------------------------------------------------------------------
# A) La biblioteca de siempre se vuelve el perfil «Personal» sin mover nada
# ---------------------------------------------------------------------------
class PruebaMigracion(Base):
    def test_sin_tocar_nada_hay_un_perfil_personal(self):
        antes = arbol(self.d)
        self.assertEqual([(p["id"], p["nombre"], p["tipo"]) for p in self.per.lista()], [("personal", "Personal", "real")])
        p, cart = self.per.activa()
        self.assertEqual((p["id"], cart.ruta, self.per.raiz_de("personal")), ("personal", self.raiz, self.d))
        self.assertEqual(cart.leer()["cuentas"][0]["nombre"], "Cuenta Original")
        self.assertIs(PERF.biblioteca_activa(self.bib), self.bib)             # con un solo perfil, la biblioteca es la de siempre
        PERF.estado(self.per, Clase=B)                                        # listar tampoco escribe
        self.assertFalse(os.path.exists(os.path.join(self.d, ".perfiles")), "leer no debe crear nada")
        self.assertEqual(arbol(self.d), antes)

    def test_un_programa_anterior_sigue_encontrando_todo_donde_estaba(self):
        antes = arbol(self.d)
        p = self.per.crear("Segundo", "#1F6FB5", "real", activar=True, traer={"empresas": "completo", "cuentas": True, "config": True}, Clase=B, plantilla=mw.analisis_nuevo("", "x", "", "USD", 1))
        self.per.cartera(p["id"]).guardar(cartera_de("Cuenta Nueva", "BBB"))
        bp = self.per.biblioteca(p["id"], B)
        _, e = bp.leer(self.ids["AAA"], solo_id=True)
        e["supuestos"]["Normal"]["g5"] = 0.33
        bp.guardar(e, id_url=self.ids["AAA"])
        bp.crear("NUEVA", "Solo del segundo", "Otra carpeta", "USD", 1)
        bp.borrar(self.ids["BBB"], solo_id=True)
        self.per.cambiar("personal", nombre="Mi dinero", color="#0E8F8A")
        self.per.guardar_extras("personal", {"avisos": {self.ids["AAA"]: {"precio": 5}}})
        # todo lo de la biblioteca de siempre está donde estaba, byte por byte (lo nuevo vive aparte, en .perfiles)
        self.assertEqual(arbol(self.d, salvo=(".perfiles",)), antes)
        # …y el programa anterior (Biblioteca y cartera a secas) la lee igual, sin ver nada de los otros perfiles
        vieja = B(self.d)
        self.assertEqual(sorted(e["ticker"] for e in vieja.escanear()[1]), ["AAA", "BBB"])
        self.assertEqual(vieja.carpetas(), ["Carpeta"])
        self.assertEqual(vieja.escanear()[2], [])
        self.assertEqual(vieja.leer(self.ids["AAA"], solo_id=True)[1]["supuestos"]["Normal"]["g5"], 0.07)
        self.assertEqual(CAR.Cartera(self.d).leer()["cuentas"][0]["nombre"], "Cuenta Original")
        # cada perfil guarda sus versiones en su propia carpeta
        self.assertTrue(os.listdir(os.path.join(self.d, ".perfiles", p["id"], ".versiones", "_cartera")))
        self.assertTrue(os.listdir(os.path.join(self.d, ".perfiles", p["id"], ".papelera")))

    def test_si_se_corta_al_crear_no_se_pierde_ni_se_rompe_nada(self):
        antes = arbol(self.d)
        real = PERF._escribir
        for corte in (CAR.ARCHIVO, PERF.INDICE):                              # se corta al escribir la cartera nueva, o la lista
            def falla(ruta, datos, corte=corte):
                if os.path.basename(ruta) == corte:
                    raise OSError("se fue la luz (prueba)")
                return real(ruta, datos)
            PERF._escribir = falla
            try:
                with self.assertRaises(OSError):
                    self.per.crear("A medias %s" % corte[:4], None, "real", activar=True, traer={"empresas": "completo", "cuentas": True}, Clase=B)
            finally:
                PERF._escribir = real
            otra = PERF.Perfiles(self.d)                                      # como si se volviera a abrir el programa
            self.assertEqual([p["id"] for p in otra.lista()], ["personal"])
            self.assertEqual(otra.activa()[0]["id"], "personal")
            self.assertEqual(arbol(self.d, salvo=(".perfiles",)), antes)
            self.assertFalse([n for n in os.listdir(os.path.join(self.d, ".perfiles")) if n.endswith(".tmp")], "no deben quedar temporales")
        p = self.per.crear("Ahora sí", None, "real")                          # y se puede volver a intentar
        self.assertEqual([x["nombre"] for x in PERF.Perfiles(self.d).lista()], ["Personal", "Ahora sí"])
        self.assertEqual(self.per.cartera(p["id"]).leer()["cuentas"], [])

    def test_lista_danada_se_recupera_de_la_copia_o_de_las_carpetas(self):
        a = self.per.crear("Uno", "#1F6FB5", "practica")
        b = self.per.crear("Dos", None, "real", activar=True)
        self.per.cartera(b["id"]).guardar(cartera_de("Cuenta Dos"))
        indice = os.path.join(self.d, ".perfiles", "perfiles.json")
        with open(indice, "w", encoding="utf-8") as f:
            f.write("{esto no es json")
        otra = PERF.Perfiles(self.d)                                          # 1) la copia anterior + las carpetas que le falten
        self.assertEqual({p["nombre"] for p in otra.lista()}, {"Personal", "Uno", "Dos"})
        self.assertTrue(otra.recuperado)
        os.unlink(indice + ".bak")
        otra = PERF.Perfiles(self.d)                                          # 2) sin copia: se arma con las carpetas
        self.assertEqual({(p["id"], p["nombre"], p["tipo"]) for p in otra.lista()}, {("personal", "Personal", "real"), (a["id"], "Uno", "practica"), (b["id"], "Dos", "real")})
        self.assertEqual(otra.cartera(b["id"]).leer()["cuentas"][0]["nombre"], "Cuenta Dos")
        os.unlink(indice)
        self.assertEqual(len(PERF.Perfiles(self.d).lista()), 3)               # 3) sin lista: igual
        self.assertEqual(leer_bytes(self.raiz), self.original)

    def test_lista_de_una_version_mas_nueva_no_se_pisa(self):
        self.per.crear("Uno", None, "real")
        indice = os.path.join(self.d, ".perfiles", "perfiles.json")
        with open(indice, encoding="utf-8") as f:
            d = json.load(f)
        d["formato"] = 99
        with open(indice, "w", encoding="utf-8") as f:
            json.dump(d, f)
        antes = leer_bytes(indice)
        with self.assertRaises(PERF.ErrorPerfil) as e:
            PERF.Perfiles(self.d).lista()
        self.assertIn("más nueva", e.exception.mensaje)
        self.assertEqual(leer_bytes(indice), antes)

    def test_nombres_colores_y_papelera(self):
        with self.assertRaises(PERF.ErrorPerfil):
            self.per.crear("", None, "real")
        with self.assertRaises(PERF.ErrorPerfil):
            self.per.crear("x" * 41, None, "real")
        with self.assertRaises(PERF.ErrorPerfil):
            self.per.crear("Bien", "rojo", "real")
        with self.assertRaises(PERF.ErrorPerfil):
            self.per.crear("Bien", None, "de mentiras")
        with self.assertRaises(PERF.ErrorPerfil):
            self.per.crear("Bien", None, "real", traer={"empresas": "todas"}, Clase=B)
        with self.assertRaises(PERF.ErrorPerfil):
            self.per.crear("Bien", None, "real", traer={"de": "no-existe", "cuentas": True}, Clase=B)
        self.assertEqual([p["id"] for p in self.per.lista()], ["personal"], "un perfil que no se pudo crear no deja rastro en la lista")
        with self.assertRaises(PERF.ErrorPerfil) as e:
            self.per.borrar("personal")                                       # nunca el último
        self.assertIn("único", e.exception.mensaje)
        p = self.per.crear("Cuenta de práctica", "#1f6fb5", "practica", activar=True)
        self.assertEqual((p["iniciales"], p["color"], p["tipo"]), ("CP", "#1F6FB5", "practica"))
        with self.assertRaises(PERF.ErrorPerfil):
            self.per.crear("cuenta de PRÁCTICA", None, "real")                # mismo nombre
        self.per.cartera(p["id"]).guardar(cartera_de("Juguete"))
        antes = arbol(os.path.join(self.d, ".perfiles", p["id"]))
        r = self.per.borrar(p["id"])                                          # borrar el activo: pasa a otro y lo dice
        self.assertEqual((r["activo"]["id"], self.per.activo()["id"]), ("personal", "personal"))
        self.assertEqual(arbol(os.path.join(self.d, ".perfiles", p["id"])), antes, "la papelera no toca los archivos del perfil")
        self.assertEqual([x["id"] for x in self.per.lista()], ["personal"])
        with self.assertRaises(PERF.ErrorPerfil):
            self.per.activar(p["id"])                                         # uno borrado no se puede activar
        self.per.crear("Cuenta de práctica", None, "real")                    # el nombre quedó libre…
        r = self.per.restaurar(p["id"])                                       # …y al restaurar no chocan
        self.assertEqual(r["nombre"], "Cuenta de práctica (2)")
        self.assertEqual(self.per.cartera(p["id"]).leer()["cuentas"][0]["nombre"], "Juguete")
        self.assertEqual(self.per.cambiar(p["id"], nombre="Simulador")["iniciales"], "SI")
        self.assertEqual(self.per.cambiar(p["id"], color="")["color"], None)


# ---------------------------------------------------------------------------
# B) Crear un perfil: qué se trae del otro (empresas, cuentas, configuración)
# ---------------------------------------------------------------------------
class PruebaCrearTrayendo(ConServidor):
    def test_la_lista_exacta_de_lo_que_es_trabajo_de_la_persona(self):
        a = self.trabajo_en_aaa()
        fab = mw.analisis_nuevo("", "x", "", "USD", 1)
        s = PERF.solo_datos(a, fab)
        self.assertEqual((PERF.TRABAJO_FABRICA, sorted(PERF.TRABAJO_VACIO), PERF.TRABAJO_FUERA),
                         (("supuestos", "sel", "calif", "pesos"), ["historial", "notas"], ("acep", "tesis", "valuacion", "resumen", "precioActual", "precioManualMeta")))
        # su trabajo: fuera o de fábrica
        self.assertEqual((s["supuestos"], s["sel"], s["calif"], s["pesos"], s["notas"], s["historial"]), (fab["supuestos"], fab["sel"], fab["calif"], fab["pesos"], {}, []))
        for k in ("acep", "tesis", "valuacion", "resumen", "precioManualMeta"):
            self.assertNotIn(k, s)
        self.assertIsNone(s["precioActual"])
        self.assertEqual(s["perfilEmpresa"], {"industria": "Semiconductores", "sector": "Chips corregidos", "pais": "Estados Unidos", "manual": [], "fecha": "2026-11-20"})
        self.assertFalse(CAR.valuada_por_ti(s), "sin sus supuestos ya no cuenta como valuada por la persona")
        # lo descargado: intacto
        for k in ("id", "ticker", "nombre", "moneda", "escala", "anios", "estados", "mapeo", "precios", "trimestral", "schema"):
            self.assertEqual(s[k], a[k], k)
        self.assertEqual(set(a) - set(s), {"acep", "tesis", "valuacion", "resumen", "precioManualMeta"})
        texto = json.dumps(s, ensure_ascii=False)
        for privado in ("mi apunte privado", "mi tesis privada", "mi versión guardada", "123.4", "55.5"):
            self.assertNotIn(privado, texto)
        self.assertEqual(a["notas"], {"dash": "mi apunte privado"}, "el original no se toca")

    def test_empresas_nada(self):
        st, v = self.api("POST", "/api/perfiles/previa", {"traer": {"empresas": "nada"}})
        self.assertEqual((st, v["de"], v["de_nombre"], v["n"]), (200, "personal", "Personal", {"empresas": 0, "cuentas": 0, "vistas": 0, "avisos": 0}))
        self.assertIn("empieza vacío", v["lineas"][0])
        pid = self.nuevo("Vacío")
        self.assertEqual((self.tickers(), self.api("GET", "/api/biblioteca")[1]["carpetas"]), ([], []))
        c = self.api("GET", "/api/cartera?precios=0")[1]["cartera"]
        self.assertEqual((c["cuentas"], c["operaciones"], c["documentos"], c["perfil"]["residencia"]), ([], [], [], "MX"))
        self.assertEqual(sorted(os.listdir(os.path.join(self.d, ".perfiles", pid))), ["cartera.mwc.json", "perfil.json"])
        self.assertEqual(self.api("GET", "/api/mapa?periodos=1D")[1]["filas"], [])

    def test_empresas_solo_datos_descargados(self):
        a = self.trabajo_en_aaa()
        os.makedirs(os.path.join(self.d, "Carpeta vacía"))
        os.makedirs(os.path.join(self.d, ".documentos", "AAA"))
        with open(os.path.join(self.d, ".documentos", "AAA", "reporte.txt"), "w") as f:
            f.write("documento de la tesis")
        antes = arbol(self.d)
        st, v = self.api("POST", "/api/perfiles/previa", {"traer": {"empresas": "datos"}})
        self.assertEqual(v["n"]["empresas"], 2)
        self.assertIn("2 empresas solo con sus datos descargados", v["lineas"][0])
        self.assertEqual(arbol(self.d), antes, "la vista previa no escribe")
        pid = self.nuevo("Datos", empresas="datos")
        self.assertEqual((self.tickers(), self.api("GET", "/api/biblioteca")[1]["carpetas"]), (["AAA", "BBB"], ["Carpeta", "Carpeta vacía"]))
        st, n = self.api("GET", "/api/analisis/" + self.ids["AAA"])
        self.assertEqual((st, n["estados"], n["mapeo"], n["precios"], n["trimestral"], n["carpeta"]), (200, a["estados"], a["mapeo"], a["precios"], a["trimestral"], "Carpeta"))
        self.assertEqual((n["notas"], n["historial"], n["supuestos"]["Normal"]["g5"], n.get("tesis"), n.get("valuacion"), n.get("resumen")), ({}, [], 0.1, None, None, None))
        f = {x["ticker"]: x for x in self.api("GET", "/api/mapa?periodos=1D")[1]["filas"]}
        self.assertEqual((f["AAA"]["tuya"], f["AAA"]["estado"], f["AAA"]["valor"]), (False, "sin_valuar", None))     # sin su trabajo no hay veredicto
        raiz_p = os.path.join(self.d, ".perfiles", pid)
        self.assertFalse(os.path.exists(os.path.join(raiz_p, ".versiones")), "sin historial de versiones")
        self.assertFalse(os.path.exists(os.path.join(raiz_p, ".documentos")), "sin los documentos de la tesis")
        self.assertNotIn("mi apunte privado", b"".join(arbol(raiz_p).values()).decode("utf-8", "replace"))
        self.assertEqual(arbol(self.d, salvo=(".perfiles",)), antes, "el perfil de origen solo se leyó")

    def test_empresas_con_el_analisis_completo(self):
        a = self.trabajo_en_aaa()
        os.makedirs(os.path.join(self.d, ".documentos", "AAA"))
        with open(os.path.join(self.d, ".documentos", "AAA", "reporte.txt"), "w") as f:
            f.write("documento de la tesis")
        c = CAR.Cartera(self.d).leer()
        c["objetivos"] = {self.ids["AAA"]: {"venta": 77.7}, "ya-no-existe": {"venta": 1}}
        CAR.Cartera(self.d).guardar(c)
        antes = arbol(self.d)
        pid = self.nuevo("Completo", empresas="completo")
        st, n = self.api("GET", "/api/analisis/" + self.ids["AAA"])
        self.assertEqual({k: v for k, v in n.items()}, a)                     # idéntico: supuestos, calificaciones, apuntes, tesis, historial
        raiz_p = os.path.join(self.d, ".perfiles", pid)
        self.assertEqual(leer_bytes(os.path.join(raiz_p, ".documentos", "AAA", "reporte.txt")), b"documento de la tesis")
        self.assertEqual(sorted(os.listdir(os.path.join(raiz_p, ".versiones"))), sorted(x for x in os.listdir(os.path.join(self.d, ".versiones")) if x != "_cartera"))
        self.assertTrue(self.api("GET", "/api/mapa?periodos=1D")[1]["filas"][0]["tuya"])
        c2 = self.api("GET", "/api/cartera?precios=0")[1]["cartera"]
        self.assertEqual((c2["objetivos"], c2["cuentas"], c2["operaciones"]), ({self.ids["AAA"]: {"venta": 77.7}}, [], []))    # su precio de venta sí; cuentas no se pidieron
        self.assertEqual(arbol(self.d, salvo=(".perfiles",)), antes)

    def test_cuentas_sin_operaciones_ni_efectivo(self):
        c = cartera_de("Cuenta Original")
        c["documentos"] = [{"id": "d1", "tipo": "w8ben", "cuenta": "c1", "firmado": "2025-02-11", "estado": "vigente"}]
        c["planes"] = [{"id": "p1", "nombre": "Plan", "ventas": [{"ticker": "AAA", "cuenta": "c1", "cantidad": 1, "precio": 60, "fecha": "2027-01-10"}]}]
        c["perfil"].update({"residencia": "ES", "mx_otros_ingresos": 654321, "w8ben_firma": "2025-02-11"})
        c["ajustes"]["margen_venta"] = 0.25
        CAR.Cartera(self.d).guardar(c)
        st, v = self.api("POST", "/api/perfiles/previa", {"traer": {"cuentas": True}})
        self.assertEqual(v["n"]["cuentas"], 1)
        self.assertIn("sin operaciones ni efectivo", " ".join(v["lineas"]))
        self.assertIn("Nunca se copian operaciones", " ".join(v["no"]))
        self.nuevo("Con cuentas", cuentas=True)
        n = self.api("GET", "/api/cartera?precios=0")[1]
        q = n["cartera"]["cuentas"][0]
        self.assertEqual((q["id"], q["nombre"], q["moneda"], q["tipo"], q["plan"], q["comision"]["por_accion"], q["comision"]["minimo"], q["ret_dividendos"], q["tc"], q["efectivo"]),
                         ("c1", "Cuenta Original", "USD", "broker_extranjero", "Fijo", 0.005, 1.0, 0.10, "dof", None))
        self.assertEqual((n["cartera"]["operaciones"], n["cartera"]["documentos"], n["cartera"]["planes"], n["resumen"]["posiciones"]), ([], [], [], []))
        self.assertEqual(n["resumen"]["efectivo"]["c1"]["saldo"], 0.0)
        # sin «configuración»: solo se hereda el país fiscal
        pf = n["cartera"]["perfil"]
        self.assertEqual((pf["residencia"], pf["mx_otros_ingresos"], pf["w8ben_firma"], n["cartera"]["ajustes"]["margen_venta"]), ("ES", None, None, 0.15))

    def test_configuracion(self):
        c = CAR.Cartera(self.d).leer()
        c["perfil"].update({"mx_otros_ingresos": 654321, "w8ben_firma": "2025-02-11"})
        c["ajustes"]["margen_venta"] = 0.25
        CAR.Cartera(self.d).guardar(c)
        self.api("PUT", "/api/perfiles/personal/extras", {"avisos": {self.ids["AAA"]: {"precio": 41.5, "sentido": "baja"}}, "vistas": [{"n": "Baratas", "v": {"grp": "industria", "f": {}}}]})
        with open(os.path.join(self.d, ".screener.json"), "w", encoding="utf-8") as f:
            json.dump({"version": 1, "prefs": {"sonido": False, "banda": 0.15}, "estados": {"x": 1}, "alertas": [{"a": 1}]}, f)
        self.api("PUT", "/api/tema", {"id": "hielo"})
        # configuración SIN empresas: los avisos de precio no tienen sentido (y se dice)
        st, v = self.api("POST", "/api/perfiles/previa", {"traer": {"config": True}})
        self.assertEqual((v["n"]["vistas"], v["n"]["avisos"]), (1, 0))
        self.assertIn("avisos de precio no se copian", " ".join(v["no"]))
        self.assertIn("color de la app es el mismo", " ".join(v["no"]))
        a = self.nuevo("Config", activar=False, config=True)
        self.assertEqual(self.per.extras(a)["avisos"], {})
        self.assertEqual([x["n"] for x in self.per.extras(a)["vistas"]], ["Baratas"])
        ca = self.per.cartera(a).leer()
        self.assertEqual((ca["perfil"]["mx_otros_ingresos"], ca["perfil"]["w8ben_firma"], ca["ajustes"]["margen_venta"], ca["cuentas"]), (654321.0, None, 0.25, []))
        with open(os.path.join(self.d, ".perfiles", a, ".screener.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f), {"version": 1, "prefs": {"sonido": False, "banda": 0.15}})
        # configuración CON empresas: los avisos de las empresas que se traen sí
        b = self.nuevo("Config y empresas", activar=True, config=True, empresas="datos")
        self.assertEqual(list(self.per.extras(b)["avisos"]), [self.ids["AAA"]])
        # el color y el contacto de la SEC son de la instalación: los mismos en cualquier perfil, guardados en la raíz
        self.assertEqual(self.api("GET", "/api/tema")[1]["id"], "hielo")
        self.api("PUT", "/api/tema", {"id": "rojo"})
        self.assertFalse(os.path.exists(os.path.join(self.d, ".perfiles", b, ".config.json")))
        with open(os.path.join(self.d, ".config.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["tema"]["id"], "rojo")
        bp = self.per.biblioteca(b, B)
        self.assertEqual(TES.ruta_config(bp), os.path.join(self.d, ".config.json"))
        self.assertEqual(TES.ruta_config(self.bib), os.path.join(self.d, ".config.json"))
        self.assertEqual(mw.tema_leer(bp.raiz)["id"], "rojo")

    def test_traer_de_un_perfil_que_no_es_el_activo(self):
        a = self.nuevo("Origen", activar=False, empresas="datos", cuentas=True)
        self.per.biblioteca(a, B).borrar(self.ids["BBB"], solo_id=True)
        st, v = self.api("POST", "/api/perfiles/previa", {"traer": {"de": a, "empresas": "completo", "cuentas": True}})
        self.assertEqual((v["de_nombre"], v["n"]["empresas"], v["n"]["cuentas"]), ("Origen", 1, 1))
        self.nuevo("Destino", de=a, empresas="completo", cuentas=True)
        self.assertEqual(self.tickers(), ["AAA"])
        self.assertEqual(self.api("POST", "/api/perfiles/previa", {"traer": {"de": "nadie"}})[0], 404)


# ---------------------------------------------------------------------------
# C) Cada perfil con lo suyo: empresas, cartera, documentos y memorias, sin mezclarse
# ---------------------------------------------------------------------------
class PruebaAislamiento(ConServidor):
    def test_los_analisis_son_de_cada_perfil(self):
        self.assertEqual((self.api("GET", "/api/estado")[1]["perfiles"], self.api("GET", "/api/estado")[1]["perfil"]), (True, "personal"))
        pid = self.nuevo("Otra", empresas="completo")
        # una empresa nueva, una editada, una borrada y una carpeta nueva: todo SOLO en «Otra»
        st, j = self.api("PUT", "/api/analisis/solo-otra", dict(mw.analisis_nuevo("CCC", "Solo de Otra", "Nueva carpeta", "USD", 1), id="solo-otra"))
        self.assertEqual(st, 200, j)
        st, e = self.api("GET", "/api/analisis/" + self.ids["AAA"])
        e["supuestos"]["Normal"]["g5"] = 0.33
        e["notas"] = {"dash": "apunte hecho en Otra"}
        self.assertEqual(self.api("PUT", "/api/analisis/" + self.ids["AAA"], e)[0], 200)
        self.assertEqual(self.api("DELETE", "/api/analisis/" + self.ids["BBB"])[0], 200)
        self.assertEqual(self.tickers(), ["AAA", "CCC"])
        self.assertEqual(len(self.api("GET", "/api/papelera")[1]["papelera"]), 1)
        self.assertEqual(sorted(f["ticker"] for f in self.api("GET", "/api/mapa?periodos=1D")[1]["filas"]), ["AAA", "CCC"])
        self.assertIn("solo-otra", self.api("GET", "/api/sellos")[1])
        self.assertEqual(self.api("GET", "/api/estado")[1]["perfil"], pid)
        # la Tesis guarda sus documentos en la biblioteca del perfil
        self.assertEqual(os.path.dirname(os.path.dirname(TES._dir_ticker(self.per.biblioteca(pid, B), "AAA"))), os.path.join(self.d, ".perfiles", pid))
        # de regreso en «Personal»: nada de eso existe
        self.api("POST", "/api/perfiles/personal/activar")
        self.assertEqual((self.tickers(), self.api("GET", "/api/biblioteca")[1]["carpetas"]), (["AAA", "BBB"], ["Carpeta"]))
        st, e = self.api("GET", "/api/analisis/" + self.ids["AAA"])
        self.assertEqual((e["supuestos"]["Normal"]["g5"], e["notas"]), (0.07, {}))
        self.assertEqual(self.api("GET", "/api/analisis/solo-otra")[0], 404)
        self.assertEqual(self.api("GET", "/api/papelera")[1]["papelera"], [])
        self.assertEqual(sorted(f["ticker"] for f in self.api("GET", "/api/mapa?periodos=1D")[1]["filas"]), ["AAA", "BBB"])
        self.assertNotIn("solo-otra", self.api("GET", "/api/sellos")[1])
        self.assertEqual(self.api("GET", "/api/excel/analisis/solo-otra", crudo=False)[0], 404)
        # y de vuelta en «Otra» sigue todo lo suyo (sus memorias no se perdieron al cambiar)
        self.api("POST", "/api/perfiles/%s/activar" % pid)
        self.assertEqual(self.tickers(), ["AAA", "CCC"])
        self.assertEqual(self.api("GET", "/api/analisis/" + self.ids["AAA"])[1]["notas"], {"dash": "apunte hecho en Otra"})
        t = {p["nombre"]: p["empresas"] for p in self.api("GET", "/api/perfiles")[1]["perfiles"]}
        self.assertEqual(t, {"Personal": 2, "Otra": 2})

    def test_las_rutas_de_la_cartera_siguen_al_perfil_activo(self):
        st, j = self.api("GET", "/api/perfiles")
        self.assertEqual((st, j["activo"], [p["nombre"] for p in j["perfiles"]], j["papelera"], j["deshacer"]), (200, "personal", ["Personal"], [], None))
        st, a = self.api("GET", "/api/cartera?espera=10")
        self.assertEqual((a["practica"], a["cartera"]["cuentas"][0]["nombre"]), (False, "Cuenta Original"))
        tengo = lambda: {f["ticker"]: f["tengo"] for f in self.api("GET", "/api/mapa?periodos=1D")[1]["filas"]}
        self.assertEqual(tengo(), {"AAA": 10.0, "BBB": 0.0})
        pid = self.nuevo("Otra", empresas="datos")
        st, b = self.api("GET", "/api/cartera")
        self.assertEqual((b["cartera"]["cuentas"], b["resumen"]["posiciones"]), ([], []))
        self.assertEqual(tengo(), {"AAA": 0.0, "BBB": 0.0})                   # el mapa ya no dice «la tengo»
        st, b = self.api("PUT", "/api/cartera?espera=10&sello=" + b["sello"], {"cartera": cartera_de("Cuenta B", "BBB", 7, "cb")})
        self.assertEqual(st, 200, b)
        self.assertEqual(tengo(), {"AAA": 0.0, "BBB": 7.0})
        for ruta in ("/api/patrimonio", "/api/rendimiento", "/api/plan/vender-hoy", "/api/documentos", "/api/impuestos"):
            self.assertEqual(self.api("GET", ruta)[0], 200, ruta)
        self.assertEqual(self.api("GET", "/api/patrimonio?espera=10")[1]["hoy"]["valor"], 10630.0)
        st, j = self.api("GET", "/api/screener?precios=0")                    # la ruta del programa anterior también
        self.assertEqual({f["ticker"]: f["tengo"] for f in j["filas"]}, {"AAA": 0.0, "BBB": 7.0})
        # las tarjetas: cada perfil con su total (10 × 50 × 20 + 321.5 × 20 = 16,430 · 7 × 30 × 20 + 6,430 = 10,630)
        st, j = self.api("GET", "/api/perfiles")
        t = {p["nombre"]: p for p in j["perfiles"]}
        self.assertEqual((t["Personal"]["total_local"], t["Otra"]["total_local"], t["Otra"]["activo"], t["Personal"]["activo"]), (16430.0, 10630.0, True, False))
        self.assertEqual((t["Otra"]["cuentas"], t["Otra"]["posiciones"], t["Otra"]["moneda"]), (1, 1, "MXN"))
        # de regreso: nada de la otra
        st, j = self.api("POST", "/api/perfiles/personal/activar")
        self.assertEqual((st, j["activo"]), (200, "personal"))
        st, a2 = self.api("GET", "/api/cartera?espera=10")
        self.assertEqual((a2["cartera"]["cuentas"][0]["nombre"], a2["sello"]), ("Cuenta Original", a["sello"]))
        self.assertEqual(tengo(), {"AAA": 10.0, "BBB": 0.0})
        self.assertEqual(leer_bytes(self.raiz), self.original)

    def test_lo_que_venia_de_otro_perfil_no_entra(self):
        st, a = self.api("GET", "/api/cartera?precios=0", perfil="personal")
        self.assertEqual(st, 200)
        pid = self.nuevo("Otra")
        antes = arbol(self.d)
        # la ventana que seguía viendo «Personal» intenta guardar su cartera y un análisis: el activo es otro → 409, nada escrito
        st, j = self.api("PUT", "/api/cartera?precios=0&sello=" + a["sello"], {"cartera": a["cartera"]}, perfil="personal")
        self.assertEqual((st, j.get("perfil_cambio"), j.get("activo")), (409, True, pid))
        self.assertIn("Otra", j["error"])
        e = self.bib.leer(self.ids["AAA"], solo_id=True)[1]
        st, j = self.api("PUT", "/api/analisis/" + self.ids["AAA"], e, perfil="personal")
        self.assertEqual((st, j.get("perfil_cambio")), (409, True))
        for metodo, ruta in (("GET", "/api/mapa"), ("GET", "/api/biblioteca"), ("DELETE", "/api/analisis/" + self.ids["AAA"]), ("POST", "/api/carpetas"), ("GET", "/api/tesis/estado")):
            self.assertEqual(self.api(metodo, ruta, {"nombre": "x"} if metodo == "POST" else None, perfil="personal")[0], 409, ruta)
        self.assertEqual(arbol(self.d), antes)
        self.assertEqual(self.tickers(perfil=pid), [])                        # con el perfil correcto sí pasa
        # lo que no es de un perfil se puede pedir siempre (así la app se entera y se pone al día)
        for ruta in ("/api/perfiles", "/api/estado", "/api/tema"):
            self.assertEqual(self.api("GET", ruta, perfil="personal")[0], 200, ruta)
        # el encabezado está permitido para la app abierta como archivo
        req = urllib.request.Request("http://127.0.0.1:%d/api/cartera" % self.puerto, method="OPTIONS")
        with urllib.request.urlopen(req, timeout=10) as r:
            self.assertIn("X-MW-Perfil", r.headers.get("Access-Control-Allow-Headers", ""))

    def test_el_servidor_visto_desde_un_perfil_no_ve_lo_de_otro(self):
        self.api("GET", "/api/mapa?periodos=1D")                              # «Personal» ya tiene su cartera y su mapa en memoria
        self.assertIsNotNone(self.srv.cartera)
        v2_personal = self.srv.v2
        pid = self.nuevo("Otra", empresas="datos")
        self.api("GET", "/api/mapa?periodos=1D")
        p = self.per.perfil(pid)
        vista = self.srv.perfiles.vista(self.srv, p, B)
        self.assertEqual((vista.biblioteca.raiz, vista.cartera.raiz), (os.path.join(self.d, ".perfiles", pid),) * 2)
        self.assertIsNot(vista.v2, v2_personal)
        self.assertIsNot(vista.v2["mapa"], v2_personal["mapa"])
        self.assertIsNot(vista.v2["vivo"], v2_personal["vivo"])
        self.assertIs(vista.v2["bib"], vista.biblioteca)
        self.assertIs(self.srv.v2, v2_personal, "lo de «Personal» sigue en el servidor de siempre")
        self.assertEqual(self.srv.biblioteca.raiz, self.d)
        self.assertIs(vista.precios, self.srv.precios)                        # lo del programa es común
        with self.assertRaises(AttributeError):
            vista.algo_que_otro_modulo_guardo                                 # un dato que no es de este perfil no se ve
        self.srv.memoria_de_un_modulo = "de personal"
        with self.assertRaises(AttributeError):
            vista.memoria_de_un_modulo
        vista.memoria_de_un_modulo = "de otra"
        self.assertEqual((self.srv.memoria_de_un_modulo, vista.memoria_de_un_modulo), ("de personal", "de otra"))
        vista.ultimo_uso = 123.0                                              # «sigo en uso» es del programa
        self.assertEqual(self.srv.ultimo_uso, 123.0)

    def test_avisos_y_vistas_por_perfil(self):
        pid = self.nuevo("Otra", activar=False)
        ex = {"avisos": {self.ids["AAA"]: {"precio": 41.5, "sentido": "baja", "creado": "2026-11-01"}, "malo": {"precio": -1}},
              "vistas": [{"n": "Baratas", "v": {"grp": "industria", "col": "dist", "tam": "cap", "per": "1D", "f": {"estado": ["compra"]}}}, {"n": "", "v": {}}, "x"]}
        st, j = self.api("PUT", "/api/perfiles/personal/extras", ex)
        self.assertEqual((st, list(j["avisos"]), [v["n"] for v in j["vistas"]]), (200, [self.ids["AAA"]], ["Baratas"]))
        self.assertEqual(self.api("GET", "/api/perfiles/%s/extras" % pid)[1]["avisos"], {})
        self.assertEqual(self.api("GET", "/api/perfiles")[1]["extras"]["vistas"][0]["n"], "Baratas")
        self.api("POST", "/api/perfiles/%s/activar" % pid)
        j = self.api("GET", "/api/perfiles")[1]
        self.assertEqual((j["extras"]["avisos"], j["extras"]["vistas"], j["extras"]["existe"]), ({}, [], False))
        self.assertEqual(self.api("GET", "/api/perfiles/no-existe/extras")[0], 404)
        self.assertEqual(self.api("GET", "/api/perfiles/..%2F..%2Fx/extras")[0], 404)

    def test_la_ia_los_comandos_y_la_terminal_siguen_al_perfil_activo(self):
        pid = self.nuevo("Otra")
        self.per.cartera(pid).guardar(cartera_de("Broker de la Otra", "BBB", 3, "cb"))
        self.per.biblioteca(pid, B).crear("CCC", "Solo de Otra", "", "USD", 1)
        mcp = mw.ServidorMCP(B(self.d), precios=self.fuente)                  # el conector apunta a la instalación, como siempre
        llama = lambda n, **a: json.loads(mcp.manejar({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": n, "arguments": a}})["result"]["content"][0]["text"])
        self.assertEqual([x["ticker"] for x in llama("listar_analisis")["analisis"]], ["CCC"])
        self.assertEqual([q["nombre"] for q in llama("cuentas_listar")["cuentas"]], ["Broker de la Otra"])
        r = llama("cuenta_proponer_config", cuenta="Broker de la Otra", campos={"plan": "Fijo"}, fuentes=[{"campo": "plan", "url": "https://www.ejemplo-broker.com/precios"}])
        self.assertEqual(r["estado"], "pendiente")
        self.assertEqual(len(self.api("GET", "/api/cartera?precios=0")[1]["propuestas"]), 1)
        # lo que usan los comandos y la terminal (mw.py los arranca con esto)
        b = PERF.biblioteca_activa(B(self.d))
        self.assertEqual((b.raiz, b.raiz_instalacion, b.perfil, b.perfil_nombre), (os.path.join(self.d, ".perfiles", pid), self.d, pid, "Otra"))
        self.assertEqual([e["ticker"] for e in b.escanear()[1]], ["CCC"])
        self.assertEqual(PERF.biblioteca_activa(B(b.raiz)).raiz, b.raiz)      # aunque le den la carpeta del perfil
        self.assertEqual(mw.raiz_instalacion(b.raiz), self.d)
        self.assertEqual(mw.tema_ruta(b.raiz), os.path.join(self.d, ".config.json"))
        # los conectores de las IA nunca apuntan a la carpeta de un perfil
        self.assertEqual(INS._raiz_instalacion(b.raiz), self.d)
        self.assertEqual(INS._raiz_instalacion(self.d), self.d)
        # se cambia de perfil con el conector abierto: la siguiente llamada ya es del otro
        self.api("POST", "/api/perfiles/personal/activar")
        self.assertEqual(self.api("GET", "/api/cartera?precios=0")[1]["propuestas"], [])         # la propuesta es del otro perfil
        self.assertEqual([x["ticker"] for x in llama("listar_analisis")["analisis"]], ["AAA", "BBB"])
        self.assertEqual([q["nombre"] for q in llama("cuentas_listar")["cuentas"]], ["Cuenta Original"])
        self.assertEqual(PERF.biblioteca_activa(B(self.d)).raiz, self.d)

    def test_peticiones_a_la_vez_mientras_se_cambia_de_perfil(self):
        pid = self.nuevo("Otra")
        self.per.cartera(pid).guardar(cartera_de("Cuenta B", "CCC", 7, "cb"))
        self.per.biblioteca(pid, B).crear("CCC", "Solo de Otra", "", "USD", 1)
        dueno = {"personal": ("Cuenta Original", {"AAA"}, {"AAA", "BBB"}), pid: ("Cuenta B", {"CCC"}, {"CCC"})}
        por_cuenta = {v[0]: v for v in dueno.values()}
        fallas, parar, cuenta = [], threading.Event(), {"ok": 0, "409": 0}

        def lector():
            while not parar.is_set():
                try:
                    st, j = self.api("GET", "/api/cartera?precios=0")
                    nombres = [q["nombre"] for q in j["cartera"]["cuentas"]]
                    if st != 200 or len(nombres) != 1 or nombres[0] not in por_cuenta or {p["ticker"] for p in j["resumen"]["posiciones"]} != por_cuenta[nombres[0]][1]:
                        fallas.append("cartera mezclada: %s" % nombres)
                    st, m = self.api("GET", "/api/mapa?periodos=1D")
                    empresas, tengo = {f["ticker"] for f in m["filas"]}, {f["ticker"] for f in m["filas"] if f["tengo"] > 0}
                    if st != 200 or (empresas, tengo) not in [(v[2], v[1]) for v in dueno.values()]:
                        fallas.append("mapa mezclado: %s %s" % (empresas, tengo))
                    st, b = self.api("GET", "/api/biblioteca")
                    if st != 200 or {a["ticker"] for a in b["analisis"]} not in [v[2] for v in dueno.values()]:
                        fallas.append("biblioteca mezclada")
                    for ruta in ("/api/patrimonio?precios=0", "/api/documentos"):
                        if self.api("GET", ruta)[0] != 200:
                            fallas.append(ruta)
                except Exception as e:  # noqa: BLE001
                    fallas.append("lector: %r" % e)

        def escritor(mio):
            n = 0
            while not parar.is_set():
                try:                                                          # como la app: dice de qué perfil cree que es
                    st, j = self.api("GET", "/api/cartera?precios=0", perfil=mio)
                    if st == 409:
                        cuenta["409"] += 1
                        continue
                    if j["cartera"]["cuentas"][0]["nombre"] != dueno[mio][0]:
                        fallas.append("leí la cartera de otro perfil")
                    c = j["cartera"]
                    c["cuentas"][0]["plan"] = "plan %d" % n
                    n += 1
                    st, r = self.api("PUT", "/api/cartera?precios=0&sello=" + j["sello"], {"cartera": c}, perfil=mio)
                    if st == 200:
                        cuenta["ok"] += 1
                        if r["cartera"]["cuentas"][0]["nombre"] != dueno[mio][0]:
                            fallas.append("se guardó la cartera de %s en otro perfil" % mio)
                    elif st != 409:
                        fallas.append("guardar → %s %s" % (st, r))
                    else:
                        cuenta["409"] += 1
                except Exception as e:  # noqa: BLE001
                    fallas.append("escritor: %r" % e)

        hilos = [threading.Thread(target=lector) for _ in range(3)] + [threading.Thread(target=escritor, args=(k,)) for k in ("personal", pid)]
        for h in hilos:
            h.start()
        for i in range(60):
            st, j = self.api("POST", "/api/perfiles/%s/activar" % (pid if i % 2 else "personal"))
            if st != 200:
                fallas.append("activar → %s" % st)
        parar.set()
        for h in hilos:
            h.join(30)
        self.assertEqual(fallas[:5], [])
        self.assertTrue(cuenta["ok"] and cuenta["409"], cuenta)                # hubo guardados buenos y rechazos: la prueba sí ejerció el cruce
        # cada archivo terminó con SU cuenta y SU empresa, nunca con la del otro
        self.assertEqual([q["nombre"] for q in CAR.Cartera(self.d).leer()["cuentas"]], ["Cuenta Original"])
        self.assertEqual({o["ticker"] for o in CAR.Cartera(self.d).leer()["operaciones"]}, {"", "AAA"})
        self.assertEqual([q["nombre"] for q in self.per.cartera(pid).leer()["cuentas"]], ["Cuenta B"])
        self.assertEqual({o["ticker"] for o in self.per.cartera(pid).leer()["operaciones"]}, {"", "CCC"})
        self.assertEqual(sorted(e["ticker"] for e in B(self.d).escanear()[1]), ["AAA", "BBB"])


# ---------------------------------------------------------------------------
# D) Perfil de práctica: dinero de juguete, fuera de impuestos
# ---------------------------------------------------------------------------
class PruebaPractica(ConServidor):
    def test_no_genera_impuestos(self):
        c = T2.cartera_con_venta()                                            # una venta con ganancia y un dividendo
        self.api("PUT", "/api/cartera?precios=0", {"cartera": c})
        st, real = self.api("GET", "/api/impuestos?anio=2026")
        self.assertEqual(st, 200)
        self.assertNotIn("practica", real)
        self.assertTrue(any(g["operaciones"] for g in real["regimenes"]), "en un perfil real esa venta sí cuenta")
        self.assertTrue(any(q.get("renglones") or q.get("gano") for q in real["por_cuenta"]))
        self.nuevo("Simulador", tipo="practica")
        st, j = self.api("PUT", "/api/cartera?precios=0", {"cartera": c})     # exactamente las mismas operaciones
        self.assertEqual((st, j["practica"]), (200, True))
        st, imp = self.api("GET", "/api/impuestos?anio=2026")
        self.assertEqual((st, imp["practica"]), (200, True))
        self.assertIn("práctica", imp["avisos"][0])
        self.assertEqual({(g["operaciones"], g["impuesto"], g["por_pagar"]) for g in imp["regimenes"]}, {(0, 0.0, 0.0)})
        self.assertFalse(any(q.get("renglones") for q in imp["por_cuenta"]))
        self.assertFalse((imp["totales"] or {}).get("por_pagar"))
        self.assertFalse([t for t in imp.get("te_toca") or [] if t.get("tipo") == "pago"])
        st, s = self.api("POST", "/api/impuestos/simular", {"ventas": [{"ticker": "MU", "cuenta": "c1", "cantidad": 1, "precio": 100, "fecha": "2026-11-20"}]})
        self.assertEqual(st, 400)
        self.assertIn("práctica", s["error"])
        st, d = self.api("GET", "/api/documentos")
        self.assertEqual((st, d["practica"]), (200, True))
        self.assertFalse([x for x in d["documentos"] if str(x.get("tipo", "")).startswith("pago")])
        for ruta in ("/api/rendimiento?precios=0", "/api/plan/vender-hoy?precios=0", "/api/patrimonio?precios=0"):
            st, x = self.api("GET", ruta)
            self.assertEqual((st, x["practica"]), (200, True), ruta)
        self.assertIsNone(self.api("GET", "/api/rendimiento?precios=0")[1]["kpis"]["impuesto_estimado"])
        st, j = self.api("GET", "/api/perfiles")
        self.assertEqual((j["practica"], [p["tipo"] for p in j["perfiles"]]), (True, ["real", "practica"]))
        self.assertEqual(self.api("GET", "/api/excel/cartera?anio=2026", crudo=True)[0], 200)
        # de regreso en el perfil real, sus impuestos siguen ahí
        self.api("POST", "/api/perfiles/personal/activar")
        st, otra = self.api("GET", "/api/impuestos?anio=2026")
        self.assertEqual((otra.get("practica"), otra["totales"]), (None, real["totales"]))


# ---------------------------------------------------------------------------
# E) Compartir: un solo archivo, con lo que dicen las casillas y nada más
# ---------------------------------------------------------------------------
class PruebaExportar(ConServidor):
    def setUp(self):
        ConServidor.setUp(self)
        with open(os.path.join(self.d, ".config.json"), "w", encoding="utf-8") as f:
            json.dump({"sec_contacto": "Persona Secreta secreto@ejemplo.com", "tema": {"id": "hielo", "acento": "#35C3F3"}}, f)
        c = cartera_de("Cuenta Original")
        c["perfil"]["mx_otros_ingresos"] = 654321
        c["objetivos"] = {self.ids["AAA"]: {"venta": 77.7}}
        c["documentos"] = [{"id": "d1", "tipo": "w8ben", "cuenta": "c1", "firmado": "2025-02-11", "estado": "vigente", "nota": "pagué 4321", "archivo": os.path.join(self.d, "w8.pdf")}]
        CAR.Cartera(self.d).guardar(c)
        self.api("PUT", "/api/perfiles/personal/extras", {"avisos": {self.ids["AAA"]: {"precio": 41.5, "sentido": "baja"}}, "vistas": [{"n": "Baratas", "v": {"grp": "industria", "f": {}}}]})
        self.otro = self.nuevo("Perfil Ajeno", activar=False)
        self.per.cartera(self.otro).guardar(cartera_de("Cuenta Que No Debe Salir", "ZZZ", 99, "cz"))
        self.per.biblioteca(self.otro, B).crear("ZZZ", "Empresa Que No Debe Salir", "Carpeta Ajena", "USD", 1)

    def sin_fugas(self, texto):
        for malo in (self.d, self.d.replace("\\", "\\\\"), os.path.basename(self.d), "Persona Secreta", "secreto@ejemplo.com", "sec_contacto", "Cuenta Que No Debe Salir",
                     "Empresa Que No Debe Salir", "Carpeta Ajena", "ZZZ", "Perfil Ajeno", self.otro, "hielo", os.path.expanduser("~"), "w8.pdf", ".perfiles"):
            self.assertNotIn(malo, texto, "el archivo no debe llevar: %s" % malo)

    def test_completo(self):
        d, texto = self.exportar("personal")
        self.assertEqual((d["tipo_archivo"], d["formato"], d["perfil"]["nombre"], d["perfil"]["tipo"], d["contenido"]), ("meisterwerk-perfil", 1, "Personal", "real", {"montos": True, "analisis": False}))
        self.assertRegex(d["perfil"]["origen"], r"^[a-f0-9]{32}$")
        self.assertEqual(self.exportar("personal")[0]["perfil"]["origen"], d["perfil"]["origen"], "el origen es estable")
        self.assertEqual(len(d["cartera"]["operaciones"]), 2)
        self.assertEqual(d["cartera"]["cuentas"][0]["efectivo"]["saldo"], 321.5)
        self.assertEqual(d["cartera"]["objetivos"], {self.ids["AAA"]: {"venta": 77.7}})
        self.assertEqual(d["cartera"]["documentos"][0]["archivo"], None)
        self.assertEqual((list(d["extras"]["avisos"]), d["extras"]["vistas"][0]["n"], d["tenencias"]), ([self.ids["AAA"]], "Baratas", [{"cuenta": "c1", "ticker": "AAA"}]))
        self.assertNotIn("analisis", d)
        self.sin_fugas(texto)
        st, r = self.api("GET", "/api/perfiles/personal/exportar?resumen=1")
        self.assertEqual((r["cuentas"], r["operaciones"], r["tickers"], [a["ticker"] for a in r["analisis"]], r["avisos"], r["vistas"]), (["Cuenta Original"], 2, ["AAA"], ["AAA", "BBB"], 1, 1))

    def test_sin_montos(self):
        d, texto = self.exportar("personal", sin_montos=True)
        self.assertEqual(d["contenido"], {"montos": False, "analisis": False})
        c = d["cartera"]
        self.assertEqual((c["operaciones"], c["objetivos"], c["planes"], c["cuentas"][0]["efectivo"], c["perfil"]["mx_otros_ingresos"]), ([], {}, [], None, None))
        self.assertEqual((c["cuentas"][0]["nombre"], d["tenencias"], d["extras"]["avisos"], c["documentos"][0]["nota"]), ("Cuenta Original", [{"cuenta": "c1", "ticker": "AAA"}], {}, ""))
        for monto in ("321.5", "654321", "77.7", "41.5", "4321", '"cantidad"', '"precio"'):
            self.assertNotIn(monto, texto, "sin montos no debe llevar %s" % monto)
        self.sin_fugas(texto)

    def test_con_los_analisis_de_este_perfil_y_de_ninguno_mas(self):
        d, texto = self.exportar("personal", analisis=True)
        self.assertEqual((d["contenido"], [(a["ticker"], a["carpeta"]) for a in d["analisis"]]), ({"montos": True, "analisis": True}, [("AAA", "Carpeta"), ("BBB", "Carpeta")]))
        self.assertEqual(d["analisis"][0]["datos"]["supuestos"]["Normal"]["g5"], 0.07)
        self.sin_fugas(texto)
        d2, _ = self.exportar("personal", analisis=True, sin_montos=True)
        self.assertEqual(([a["ticker"] for a in d2["analisis"]], d2["cartera"]["operaciones"]), (["AAA", "BBB"], []))
        d3, _ = self.exportar(self.otro, analisis=True)                       # el otro perfil exporta lo suyo, sin activarlo
        self.assertEqual(([a["ticker"] for a in d3["analisis"]], d3["cartera"]["cuentas"][0]["nombre"]), (["ZZZ"], "Cuenta Que No Debe Salir"))
        self.assertEqual(self.api("GET", "/api/perfiles/nadie/exportar")[0], 404)


# ---------------------------------------------------------------------------
# F) Importar: perfil nuevo, actualizar con resumen antes, análisis sin pisar, deshacer
# ---------------------------------------------------------------------------
class PruebaImportar(ConServidor):
    def test_perfil_nuevo_en_otra_instalacion_y_deshacer(self):
        self.api("PUT", "/api/perfiles/personal/extras", {"avisos": {self.ids["AAA"]: {"precio": 41.5, "sentido": "baja"}}, "vistas": [{"n": "Baratas", "v": {"f": {}}}]})
        archivo, _ = self.exportar("personal", analisis=True)
        d2, api2 = self.otra_instalacion()
        B(d2).crear("MIA", "Empresa de quien recibe", "", "USD", 1)
        antes = arbol(d2)
        st, r = api2("POST", "/api/perfiles/importar/revisar", archivo)
        self.assertEqual(st, 200, r)
        self.assertEqual((r["perfil"]["nombre"], r["montos"], r["candidatos"], r["puede_actualizar"], r["nombre_nuevo"]), ("Personal", True, [], False, "Personal (2)"))
        self.assertEqual((r["archivo"]["cuentas"], r["archivo"]["operaciones"], r["archivo"]["analisis"], [(a["ticker"], a["estado"]) for a in r["analisis"]]),
                         (1, 2, 2, [("AAA", "nuevo"), ("BBB", "nuevo")]))
        self.assertIn("1 cuenta y 2 operaciones", r["trae"][0])
        self.assertIn("los 2 análisis", r["analisis_lineas"][0])
        self.assertEqual(arbol(d2), antes, "revisar no escribe nada")
        st, j = api2("POST", "/api/perfiles/importar", {"archivo": archivo, "modo": "nuevo"})
        self.assertEqual(st, 200, j)
        nuevo = j["importado"]["perfil"]
        self.assertEqual((j["activo"], j["importado"]["nombre"], j["importado"]["analisis_traidos"], j["deshacer"]["modo"]), (nuevo, "Personal (2)", 2, "nuevo"))
        st, c = api2("GET", "/api/cartera?precios=0")
        self.assertEqual((c["cartera"]["cuentas"][0]["nombre"], len(c["cartera"]["operaciones"])), ("Cuenta Original", 2))
        self.assertEqual(c["cartera"]["cuentas"][0]["efectivo"]["saldo"], 321.5)
        self.assertEqual((list(j["extras"]["avisos"]), j["extras"]["vistas"][0]["n"]), ([self.ids["AAA"]], "Baratas"))
        self.assertEqual(self.tickers(api2), ["AAA", "BBB"])                  # el perfil nuevo nace con SUS empresas…
        self.assertEqual(api2("GET", "/api/analisis/" + self.ids["AAA"])[1]["supuestos"]["Normal"]["g5"], 0.07)
        self.assertEqual(arbol(d2, salvo=(".perfiles",)), antes, "…y lo de quien recibe no se toca")
        # un clic: deshacer
        st, j = api2("POST", "/api/perfiles/importar/deshacer")
        self.assertEqual(st, 200, j)
        self.assertEqual((j["activo"], [p["id"] for p in j["perfiles"]], [p["id"] for p in j["papelera"]], j["deshacer"]), ("personal", ["personal"], [nuevo], None))
        self.assertEqual(self.tickers(api2), ["MIA"])
        self.assertEqual(arbol(d2, salvo=(".perfiles",)), antes)
        self.assertEqual(api2("POST", "/api/perfiles/importar/deshacer")[0], 404)
        st, j = api2("POST", "/api/perfiles/%s/restaurar" % nuevo)            # y el perfil importado se puede recuperar de la papelera
        self.assertEqual((st, len(j["perfiles"])), (200, 2))

    def test_actualizar_un_perfil_del_mismo_origen(self):
        # quien recibe ya tenía el perfil (lo importó antes)…
        v1, _ = self.exportar("personal")
        d2, api2 = self.otra_instalacion()
        st, j = api2("POST", "/api/perfiles/importar", {"archivo": v1})
        mio = j["importado"]["perfil"]
        api2("PATCH", "/api/perfiles/" + mio, {"nombre": "El de mi amigo", "color": "#0E8F8A"})
        # …y quien lo comparte siguió usándolo: una compra nueva, una operación cambiada, una quitada y una cuenta nueva
        c = CAR.Cartera(self.d).leer()
        c["cuentas"].append({"id": "c2", "nombre": "Casa de Bolsa Nueva", "pais": "MX", "tipo": "casa_bolsa_mx", "moneda": "MXN"})
        c["operaciones"] = [o for o in c["operaciones"] if o["id"] != "dep-c1"]
        c["operaciones"][0]["cantidad"] = 12
        c["operaciones"].append({"id": "nueva", "fecha": datetime.date.today().isoformat(), "tipo": "compra", "cuenta": "c2", "ticker": "BBB", "cantidad": 5, "precio": 30, "moneda": "MXN"})
        CAR.Cartera(self.d).guardar(c)
        v2, _ = self.exportar("personal")
        st, r = api2("POST", "/api/perfiles/importar/revisar", v2)
        self.assertEqual((st, r["puede_actualizar"], [(k["id"], k["nombre"]) for k in r["candidatos"]]), (200, True, [(mio, "El de mi amigo")]))
        k = r["candidatos"][0]["cambios"]
        self.assertEqual((k["operaciones"], k["cuentas"]), ({"nuevas": 1, "cambiadas": 1, "se_quitan": 1, "iguales": 0}, {"nuevas": ["Casa de Bolsa Nueva"], "cambiadas": [], "se_quitan": []}))
        texto = " ".join(r["candidatos"][0]["lineas"])
        for trozo in ("1 operación nueva", "1 operación cambia", "Se quitan 1 operación", "Cuenta nueva: Casa de Bolsa Nueva"):
            self.assertIn(trozo, texto)
        antes = api2("GET", "/api/cartera?precios=0")[1]["cartera"]
        self.assertEqual(len(antes["operaciones"]), 2, "revisar no aplicó nada")
        st, j = api2("POST", "/api/perfiles/importar", {"archivo": v2, "modo": "actualizar", "destino": mio})
        self.assertEqual(st, 200, j)
        self.assertEqual((j["importado"]["perfil"], [p["nombre"] for p in j["perfiles"] if p["id"] == mio], len(j["perfiles"])), (mio, ["El de mi amigo"], 2))   # conserva el nombre que le puse
        despues = api2("GET", "/api/cartera?precios=0")[1]["cartera"]
        self.assertEqual((sorted(o["id"] for o in despues["operaciones"]), [q["nombre"] for q in despues["cuentas"]]), (["com-c1", "nueva"], ["Cuenta Original", "Casa de Bolsa Nueva"]))
        self.assertTrue(os.listdir(os.path.join(d2, ".perfiles", mio, ".versiones", "_cartera")), "queda una versión para regresar")
        # el mismo archivo otra vez: ya no cambia nada, y lo dice
        st, r = api2("POST", "/api/perfiles/importar/revisar", v2)
        self.assertTrue(r["candidatos"][0]["sin_cambios"])
        # deshacer: vuelve exactamente a lo que tenía
        st, j = api2("POST", "/api/perfiles/importar/deshacer")
        self.assertEqual(st, 200, j)
        self.assertEqual(api2("GET", "/api/cartera?precios=0")[1]["cartera"], antes)
        # un archivo de OTRO origen no puede actualizar este perfil
        ajeno = copy.deepcopy(v2)
        ajeno["perfil"]["origen"] = "ab" * 16
        st, j = api2("POST", "/api/perfiles/importar", {"archivo": ajeno, "modo": "actualizar", "destino": mio})
        self.assertEqual(st, 409, j)
        self.assertEqual(api2("POST", "/api/perfiles/importar/revisar", ajeno)[1]["puede_actualizar"], False)
        # y uno sin montos tampoco (borraría las cantidades)
        v3, _ = self.exportar("personal", sin_montos=True)
        st, r = api2("POST", "/api/perfiles/importar/revisar", v3)
        self.assertEqual((r["puede_actualizar"], r["montos"]), (False, False))
        self.assertIn("sin montos", r["motivo"])
        self.assertEqual(api2("POST", "/api/perfiles/importar", {"archivo": v3, "modo": "actualizar", "destino": mio})[0], 409)
        self.assertEqual(api2("GET", "/api/cartera?precios=0")[1]["cartera"], antes)
        st, j = api2("POST", "/api/perfiles/importar", {"archivo": v3, "modo": "nuevo"})
        self.assertEqual(st, 200, j)
        self.assertEqual((j["extras"]["sin_montos"], j["extras"]["tenencias"], [p["sin_montos"] for p in j["perfiles"] if p["activo"]]),
                         (True, [{"cuenta": "c1", "ticker": "AAA"}, {"cuenta": "c2", "ticker": "BBB"}], [True]))

    def test_al_actualizar_los_analisis_nunca_se_pisan_solos(self):
        v1, _ = self.exportar("personal", analisis=True)                      # trae AAA y BBB
        d2, api2 = self.otra_instalacion()
        mio = api2("POST", "/api/perfiles/importar", {"archivo": v1})[1]["importado"]["perfil"]
        per2 = PERF.Perfiles(d2)
        bib2 = per2.biblioteca(mio, B)
        g5 = lambda: bib2.leer(self.ids["AAA"], solo_id=True)[1]["supuestos"]["Normal"]["g5"]
        estados = lambda arch: {x["ticker"]: x["estado"] for x in api2("POST", "/api/perfiles/importar/revisar", arch)[1]["candidatos"][0]["analisis"]}
        self.assertEqual(estados(v1), {"AAA": "igual", "BBB": "igual"})
        # 1) el mío es MÁS NUEVO que el del archivo: se queda el mío aunque lo pidan
        _, e = bib2.leer(self.ids["AAA"], solo_id=True)
        e["supuestos"]["Normal"]["g5"] = 0.11
        bib2.guardar(e, id_url=self.ids["AAA"])
        viejo = copy.deepcopy(v1)
        viejo["analisis"][0]["datos"]["actualizado"] = "2020-01-01T00:00"
        st, r = api2("POST", "/api/perfiles/importar/revisar", viejo)
        self.assertEqual({x["ticker"]: x["estado"] for x in r["candidatos"][0]["analisis"]}, {"AAA": "local_mas_nuevo", "BBB": "igual"})
        self.assertIn("se queda el tuyo", " ".join(r["candidatos"][0]["analisis_lineas"]))
        st, j = api2("POST", "/api/perfiles/importar", {"archivo": viejo, "modo": "actualizar", "destino": mio, "analisis": [self.ids["AAA"], self.ids["BBB"]]})
        self.assertEqual((st, j["importado"]["analisis_traidos"], j["importado"]["analisis_conservados"]), (200, 0, 1))
        self.assertEqual(g5(), 0.11)
        # 2) el del archivo es más nuevo: se OFRECE; sin marcarlo no entra…
        nuevo = copy.deepcopy(v1)
        nuevo["analisis"][0]["datos"]["actualizado"] = "2099-01-01T00:00"
        nuevo["analisis"][0]["datos"]["supuestos"]["Normal"]["g5"] = 0.03
        nuevo["analisis"].append({"carpeta": "Otra carpeta", "datos": dict(mw.analisis_nuevo("CCC", "Empresa nueva del archivo", "", "USD", 1), id="del-archivo")})
        self.assertEqual(estados(nuevo), {"AAA": "archivo_mas_nuevo", "BBB": "igual", "CCC": "nuevo"})
        st, j = api2("POST", "/api/perfiles/importar", {"archivo": nuevo, "modo": "actualizar", "destino": mio})
        self.assertEqual(j["importado"]["analisis_traidos"], 0)
        self.assertEqual((g5(), self.tickers(api2)), (0.11, ["AAA", "BBB"]))
        # …marcados sí (el nuevo y el más reciente), y deshacer regresa el mío y quita el que llegó
        st, j = api2("POST", "/api/perfiles/importar", {"archivo": nuevo, "modo": "actualizar", "destino": mio, "analisis": [self.ids["AAA"], "del-archivo"]})
        self.assertEqual(j["importado"]["analisis_traidos"], 2)
        self.assertEqual((g5(), self.tickers(api2)), (0.03, ["AAA", "BBB", "CCC"]))
        self.assertEqual(bib2.leer("del-archivo", solo_id=True)[0]["carpeta"], "Otra carpeta")
        self.assertTrue(bib2.versiones(self.ids["AAA"]))
        st, j = api2("POST", "/api/perfiles/importar/deshacer")
        self.assertEqual(st, 200, j)
        self.assertEqual((g5(), self.tickers(api2)), (0.11, ["AAA", "BBB"]))
        self.assertEqual(len(bib2.papelera()), 1)                             # el que llegó quedó en la papelera, no destruido
        # 3) la misma empresa analizada por mi cuenta (otro id): se queda la mía y el perfil apunta a la mía
        otro = copy.deepcopy(v1)
        otro["analisis"][0]["datos"]["id"] = "analisis-de-otra-persona"
        otro["cartera"]["objetivos"] = {"analisis-de-otra-persona": {"venta": 90}}
        otro["extras"]["avisos"] = {"analisis-de-otra-persona": {"precio": 33, "sentido": "baja"}}
        st, r = api2("POST", "/api/perfiles/importar/revisar", otro)
        x = r["candidatos"][0]["analisis"][0]
        self.assertEqual((x["estado"], x["local"]), ("otro_local", self.ids["AAA"]))
        st, j = api2("POST", "/api/perfiles/importar", {"archivo": otro, "modo": "actualizar", "destino": mio, "analisis": ["analisis-de-otra-persona"]})
        self.assertEqual((j["importado"]["analisis_traidos"], list(j["extras"]["avisos"])), (0, [self.ids["AAA"]]))
        self.assertEqual(api2("GET", "/api/cartera?precios=0")[1]["cartera"]["objetivos"], {self.ids["AAA"]: {"venta": 90.0}})
        self.assertEqual((g5(), self.tickers(api2)), (0.11, ["AAA", "BBB"]))

    def test_si_se_corta_a_media_importacion_se_puede_deshacer(self):
        v1, _ = self.exportar("personal")
        d2, api2 = self.otra_instalacion()
        mio = api2("POST", "/api/perfiles/importar", {"archivo": v1})[1]["importado"]["perfil"]
        antes = api2("GET", "/api/cartera?precios=0")[1]["cartera"]
        c = CAR.Cartera(self.d).leer()
        c["operaciones"][1]["cantidad"] = 99
        CAR.Cartera(self.d).guardar(c)
        v2, _ = self.exportar("personal")
        per2 = PERF.Perfiles(d2)
        real = PERF.Perfiles.guardar_extras

        def falla(self_, *a, **k):
            raise OSError("se fue la luz (prueba)")
        PERF.Perfiles.guardar_extras = falla                                  # se corta DESPUÉS de reemplazar la cartera
        try:
            with self.assertRaises(OSError):
                PERF.importar(per2, v2, "actualizar", mio, None, B)
        finally:
            PERF.Perfiles.guardar_extras = real
        self.assertEqual(per2.cartera(mio).leer()["operaciones"][1]["cantidad"], 99.0)
        self.assertEqual(PERF.deshacer_pendiente(per2)["modo"], "actualizar")
        PERF.deshacer(per2, B)
        self.assertEqual(api2("GET", "/api/cartera?precios=0")[1]["cartera"], antes)


# ---------------------------------------------------------------------------
# G) Archivos hechos con mala intención (o simplemente rotos)
# ---------------------------------------------------------------------------
class PruebaArchivosHostiles(ConServidor):
    def test_se_rechazan_con_un_mensaje_claro_y_sin_escribir(self):
        bueno, _ = self.exportar("personal", analisis=True)
        antes = arbol(self.d)
        self.assertEqual(self.api("POST", "/api/perfiles/importar/revisar", [1, 2, 3])[0], 400)
        casos = [
            ({"hola": 1}, 400, "no es un perfil de Meisterwerk"),
            (dict(bueno, tipo_archivo="otra-cosa"), 400, "no es un perfil"),
            (dict(bueno, formato=2), 409, "versión más nueva"),
            (dict(bueno, formato="1"), 400, "versión"),
            (dict(bueno, formato=True), 400, "versión"),
            (dict(bueno, cartera=[1]), 400, "no trae la cartera"),
            (dict(bueno, cartera={"perfil": {"residencia": "ZZ"}}), 400, "residencia"),
            (dict(bueno, cartera=dict(bueno["cartera"], cuentas=[{"id": "c%d" % i, "nombre": "x", "tipo": "banco", "moneda": "USD"} for i in range(61)])), 400, "demasiadas"),
            (dict(bueno, cartera=dict(bueno["cartera"], operaciones=[{}] * 50001)), 400, "demasiadas"),
            (dict(bueno, cartera=dict(bueno["cartera"], operaciones=[dict(bueno["cartera"]["operaciones"][1], cantidad="muchas")])), 400, "número"),
            (dict(bueno, cartera=dict(bueno["cartera"], operaciones=[dict(bueno["cartera"]["operaciones"][1], cuenta="no-existe")])), 400, "cuenta que no existe"),
            (dict(bueno, cartera=dict(bueno["cartera"], cuentas="x")), 400, "cartera"),
            (dict(bueno, analisis=[{"datos": {"id": "x%d" % i}} for i in range(401)]), 400, "demasiados análisis"),
        ]
        for archivo, status, trozo in casos:
            for ruta, cuerpo in (("/api/perfiles/importar/revisar", archivo), ("/api/perfiles/importar", {"archivo": archivo, "modo": "nuevo"})):
                st, j = self.api("POST", ruta, cuerpo)
                self.assertEqual(st, status, (trozo, j))
                self.assertIn(trozo, j["error"])
        self.assertEqual(arbol(self.d), antes, "un archivo rechazado no deja nada escrito")
        self.assertEqual(self.api("POST", "/api/perfiles/importar", {"archivo": bueno, "modo": "borrar todo"})[0], 400)
        self.assertEqual(self.api("POST", "/api/perfiles/importar", {"archivo": bueno, "modo": "actualizar", "destino": "../../x"})[0], 404)
        self.assertEqual(self.api("POST", "/api/perfiles/importar", {"archivo": bueno, "modo": "actualizar"})[0], 400)
        self.assertEqual(arbol(self.d), antes)

    def test_rutas_dentro_del_archivo_no_salen_de_la_biblioteca(self):
        afuera = tempfile.mkdtemp(prefix="mwperf-afuera-")
        self.addCleanup(shutil.rmtree, afuera, True)
        bueno, _ = self.exportar("personal", analisis=True)
        base = bueno["analisis"][0]["datos"]
        antes = arbol(self.d)
        malos = []
        for i, (ident, carpeta, ticker) in enumerate((("..\\..\\fuera", "..\\..", "ZZ1"), ("../../../fuera2", "../../..", "ZZ2"), (os.path.join(afuera, "x"), afuera, "ZZ3"),
                                                      ("ok-4", ".oculta", "../ZZ4"), ("con\x00nulo", "", "ZZ5"), ("", "", "ZZ6"), ("x" * 201, "", "ZZ7"), ("CON", "CON", "CON"))):
            a = copy.deepcopy(base)
            a.update({"id": ident, "ticker": ticker, "nombre": "Empresa %d" % i, "carpeta": carpeta, "_privado": "x", "ruta": "C:\\Windows\\x"})
            malos.append({"id": ident, "carpeta": carpeta, "datos": a})
        malos += ["texto", {"datos": [1]}, {"datos": {"id": "sin-estados", "estados": [1]}}, {"sin": "datos"}]
        archivo = dict(bueno, analisis=malos, algo_desconocido={"x": 1}, perfil=dict(bueno["perfil"], nombre="..\\..\\Mal\x00o / <b>", color="javascript:1", origen="../x", tipo="otro", extra=1))
        archivo["cartera"]["documentos"] = [{"id": "d1", "tipo": "otro", "archivo": os.path.join(afuera, "robado.pdf"), "nota": "n"}]
        archivo["extras"] = {"avisos": {"a/../b": {"precio": 5}, "x" * 300: {"precio": 5}, "nan": {"precio": "NaN"}}, "vistas": [{"n": "v", "v": {"f": {"k": "x" * 5000}}}], "otra": 1}
        archivo["tenencias"] = [{"cuenta": "c1", "ticker": "../../x"}, {"cuenta": "no", "ticker": "AAA"}, {"cuenta": "c1", "ticker": "AAA"}]
        st, r = self.api("POST", "/api/perfiles/importar/revisar", archivo)
        self.assertEqual(st, 200, r)
        ids = [x["id"] for x in r["analisis"]]
        self.assertNotIn("", ids)
        self.assertNotIn("x" * 201, ids)
        self.assertNotIn("con\x00nulo", ids)
        st, j = self.api("POST", "/api/perfiles/importar", {"archivo": archivo, "modo": "nuevo"})
        self.assertEqual(st, 200, j)
        p = [x for x in j["perfiles"] if x["activo"]][0]
        self.assertEqual((p["color"], p["tipo"]), (None, "real"))
        self.assertNotIn("\x00", p["nombre"])
        self.assertEqual(j["extras"]["tenencias"], [{"cuenta": "c1", "ticker": "AAA"}])
        self.assertEqual((list(j["extras"]["avisos"]), j["extras"]["vistas"]), (["a/../b"], []))
        self.assertEqual(self.api("GET", "/api/cartera?precios=0")[1]["cartera"]["documentos"][0]["archivo"], None)
        self.assertEqual(os.listdir(afuera), [], "nada se escribió fuera de la biblioteca")
        self.assertFalse([n for n in os.listdir(os.path.dirname(self.d)) if n.lower().startswith("fuera")])
        self.assertEqual(arbol(self.d, salvo=(".perfiles",)), antes_sin(antes), "nada cayó en la biblioteca de otro perfil")
        raiz_p = os.path.realpath(os.path.join(self.d, ".perfiles", p["id"]))
        bp = self.per.biblioteca(p["id"], B)
        self.assertTrue(bp.escanear()[1])
        for e in bp.escanear()[1]:
            self.assertTrue(os.path.realpath(e["ruta"]).startswith(raiz_p + os.sep), e["ruta"])
            self.assertNotIn("_privado", bp.leer(e["id"], solo_id=True)[1])
        permitidas = {os.path.realpath(os.path.join(self.d, ".perfiles", x)) for x in (p["id"], ".deshacer")} | {os.path.realpath(os.path.join(self.d, ".perfiles"))}
        for base_, _, _a in os.walk(os.path.join(self.d, ".perfiles")):
            self.assertTrue(any(os.path.realpath(base_) == x or os.path.realpath(base_).startswith(x + os.sep) for x in permitidas), base_)
        self.assertEqual(self.api("POST", "/api/perfiles/importar/deshacer")[0], 200)

    def test_peticiones_demasiado_grandes(self):
        st, j = self.api("POST", "/api/perfiles", {"nombre": "x", "relleno": "y" * (1024 * 1024 + 10)})
        self.assertEqual(st, 413, j)
        # un archivo que dice pesar más de 48 MB se rechaza sin leerlo
        s = socket.create_connection(("127.0.0.1", self.puerto), timeout=10)
        try:
            s.sendall(("POST /api/perfiles/importar/revisar HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nContent-Type: application/json\r\nContent-Length: %d\r\nConnection: close\r\n\r\n{"
                       % (self.puerto, PERF.MAX_ARCHIVO + 1)).encode())
            resp = b""
            while True:
                trozo = s.recv(4096)
                if not trozo:
                    break
                resp += trozo
            resp = resp.decode("utf-8", "replace")
        finally:
            s.close()
        self.assertIn(" 413 ", resp.split("\r\n")[0])
        self.assertIn("demasiado grande", resp)

    def test_rutas_de_perfiles_con_nombres_raros(self):
        for ruta in ("/api/perfiles/..%2F..%2Fx/activar", "/api/perfiles/%2e%2e/activar", "/api/perfiles/PERSONAL/activar", "/api/perfiles/x%00y/restaurar"):
            st, j = self.api("POST", ruta)
            self.assertEqual(st, 404, (ruta, j))
        self.assertEqual(self.api("DELETE", "/api/perfiles/personal")[0], 409)       # el único
        self.assertEqual(self.api("PATCH", "/api/perfiles/personal", {"nombre": ""})[0], 400)
        self.assertEqual(self.api("PATCH", "/api/perfiles/personal", {"color": "<script>"})[0], 400)
        self.assertEqual(self.api("PUT", "/api/perfiles/importar")[0], 405)
        self.assertEqual(self.api("POST", "/api/perfiles", {"nombre": "Otro", "tipo": "falso"})[0], 400)
        self.assertEqual(self.api("POST", "/api/perfiles", {"nombre": "Otro", "traer": {"de": "../../x", "empresas": "completo"}})[0], 404)
        self.assertEqual(self.api("POST", "/api/perfiles", {"nombre": "Otro", "traer": {"empresas": "../todo"}})[0], 400)
        st, j = self.api("POST", "/api/perfiles", {"nombre": "<img src=x onerror=alert(1)>", "tipo": "real"})
        self.assertEqual(st, 200)                                             # es solo texto: la app lo escapa al pintarlo
        self.assertEqual(len(self.api("GET", "/api/perfiles")[1]["perfiles"]), 2)


def antes_sin(antes):
    return {k: v for k, v in antes.items() if not k.startswith(".perfiles")}


if __name__ == "__main__":
    unittest.main(verbosity=1)
