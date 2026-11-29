# -*- coding: utf-8 -*-
"""Pruebas de impuestos.py (unittest). Casos calculados a mano; la cuenta va en los comentarios.

Uso (desde la carpeta tests):  python -I test_impuestos.py

No tocan nada en disco ni usan la red. Los casos de México usan un INPC inventado
(números redondos) para que la cuenta a mano se pueda seguir; una prueba aparte
revisa que la tabla real de tablas_fiscales.json esté completa.
"""

import datetime
import json
import os
import sys
import unittest

AQUI = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app"))
sys.path.insert(0, AQUI)
sys.dont_write_bytecode = True
import impuestos  # noqa: E402


# ───────────────────────── ayudas ─────────────────────────

def inpc(cambios=None, desde=2013, hasta=2027, base=100.0):
    """INPC de mentira: todo en 100 salvo los meses que se indiquen."""
    serie = {"%04d-%02d" % (a, m): base for a in range(desde, hasta + 1) for m in range(1, 13)}
    serie.update(cambios or {})
    return {"inpc": {"serie": serie}}


def op(ident, fecha, tipo, cuenta, ticker, cantidad, precio, comision=0, moneda=None, tc=None, **extra):
    d = {"id": ident, "fecha": fecha, "tipo": tipo, "cuenta": cuenta, "ticker": ticker,
         "cantidad": cantidad, "precio": precio, "comision": comision, "moneda": moneda, "tc": tc,
         "retencion_ext": 0, "retencion_local": None, "nota": ""}
    d.update(extra)
    return d


CUENTAS = [
    {"id": "gbm", "nombre": "GBM", "pais": "MX", "tipo": "casa_bolsa_mx", "moneda": "MXN"},
    {"id": "ibkr", "nombre": "IBKR", "pais": "US", "tipo": "broker_extranjero", "moneda": "USD"},
    {"id": "schwab", "nombre": "Schwab", "pais": "US", "tipo": "broker_us", "moneda": "USD"},
    {"id": "fidelity", "nombre": "Fidelity", "pais": "US", "tipo": "broker_us", "moneda": "USD"},
    {"id": "ira", "nombre": "IRA", "pais": "US", "tipo": "ira_us", "moneda": "USD"},
    {"id": "renta4", "nombre": "Renta 4", "pais": "ES", "tipo": "broker_es", "moneda": "EUR"},
    {"id": "degiro", "nombre": "Degiro", "pais": "NL", "tipo": "broker_extranjero", "moneda": "EUR"},
]

VALORES = {
    "WALMEX": {"sic": False, "emisora": "WALMEX", "serie": "*", "pais": "MX", "mercado_ue": False},
    "AAPL": {"sic": True, "emisora": "AAPL", "serie": None, "pais": "US", "mercado_ue": False},
    "RARA": {"sic": False, "emisora": "RARA", "serie": None, "pais": "US", "mercado_ue": False},
    "DUDA": {"sic": None, "emisora": "DUDA", "serie": None, "pais": "US", "mercado_ue": None},
    "SAN": {"sic": False, "emisora": "SAN", "serie": None, "pais": "ES", "mercado_ue": True},
}


def cartera(residencia, operaciones, **perfil):
    p = {"residencia": residencia, "us_estado_civil": "soltero", "us_ingreso_gravable": None,
         "us_tasa_ordinaria": None, "mx_otros_ingresos": None, "w8ben_firma": None}
    p.update(perfil)
    return {"perfil": p, "cuentas": CUENTAS, "valores": VALORES, "operaciones": operaciones}


def reg(resultado, clave):
    for r in resultado["regimenes"]:
        if r["clave"] == clave:
            return r
    raise AssertionError("no está el régimen " + clave)


def textos(resultado):
    """Todos los avisos (globales y de cada régimen) en un solo texto."""
    t = list(resultado["avisos"])
    for r in resultado["regimenes"]:
        t += r["avisos"]
    return "\n".join(t)


class Base(unittest.TestCase):
    def cerca(self, a, b, lugares=2):
        self.assertAlmostEqual(a, b, places=lugares)

    def forma(self, r):
        """Todo resultado trae la nota y las llaves del contrato."""
        self.assertIn("no es asesoría fiscal", r["nota"].lower())
        json.dumps(r)   # todo el resultado se puede guardar como JSON
        for k in ("residencia", "anio", "moneda", "regimenes", "avisos", "pendientes", "nota"):
            self.assertIn(k, r)
        for x in r["regimenes"]:
            for k in ("clave", "titulo", "explicacion", "base", "impuesto", "retenido", "por_pagar",
                      "detalle", "avisos"):
                self.assertIn(k, x)


# ───────────────────────── México ─────────────────────────

class Mexico129(Base):
    def test_costo_promedio_dos_compras_inpc_y_venta(self):
        # INPC: dic-2024 = 100, feb-2025 = 102, may-2025 = 105.
        # C1 15-ene-2025: 100 acc × 50 + 100 de comisión = 5,100 → promedio 51.00
        #    mes de referencia = el anterior a la compra = dic-2024.
        # C2 10-mar-2025: 100 acc × 60 + 60 de comisión = 6,060
        #    factor = INPC(feb-2025)/INPC(dic-2024) = 102/100 = 1.0200
        #    promedio previo actualizado = 51.00 × 1.02 = 52.02
        #    promedio nuevo = (100 × 52.02 + 6,060) / 200 = 11,262 / 200 = 56.31
        #    mes de referencia = feb-2025.
        # V1 20-jun-2025: 150 acc × 70 − 105 de comisión = 10,395
        #    factor = INPC(may-2025)/INPC(feb-2025) = 105/102 = 1.02941… → 1.0294 (4 decimales)
        #    costo actualizado = 56.31 × 1.0294 = 57.965514 → × 150 = 8,694.8271
        #    ganancia = 10,395 − 8,694.8271 = 1,700.1729 → 1,700.17
        #    impuesto 10 % = 170.02
        ops = [op("C1", "2025-01-15", "compra", "gbm", "WALMEX", 100, 50, 100),
               op("C2", "2025-03-10", "compra", "gbm", "WALMEX", 100, 60, 60),
               op("V1", "2025-06-20", "venta", "gbm", "WALMEX", 150, 70, 105)]
        t = inpc({"2024-12": 100, "2025-02": 102, "2025-05": 105})
        r = impuestos.calcular(cartera("MX", ops), 2025, t)
        self.forma(r)
        self.assertEqual(r["moneda"], "MXN")
        casa = reg(r, "mx_129_casa_bolsa")
        fila = casa["detalle"][0]
        self.assertEqual(fila["factor_inpc"], 1.0294)
        self.cerca(fila["lote"]["costo_promedio"], 56.31, 4)
        self.cerca(fila["lote"]["costo_promedio_actualizado"], 57.965514, 4)
        self.cerca(fila["producto"], 10395.00)
        self.cerca(fila["costo"], 8694.83)
        self.cerca(fila["ganancia"], 1700.17)
        self.cerca(casa["base"], 1700.17)
        self.cerca(casa["impuesto"], 170.02)
        self.cerca(casa["por_pagar"], 170.02)
        # Con casa de bolsa mexicana la constancia manda: debe decirlo.
        self.assertIn("constancia", " ".join(casa["avisos"]).lower())
        self.assertEqual(r["pendientes"], {})

    def test_factor_menor_que_uno_se_queda_en_uno(self):
        # INPC: may-2025 = 105, jul-2025 = 104 (bajó).
        # Compra 10-jun-2025: 10 × 100 = 1,000 → promedio 100; referencia may-2025.
        # Venta 5-ago-2025: 10 × 110 = 1,100; factor = 104/105 = 0.9904 → se usa 1.
        # ganancia = 1,100 − 1,000 = 100 → impuesto 10.
        ops = [op("C1", "2025-06-10", "compra", "gbm", "WALMEX", 10, 100),
               op("V1", "2025-08-05", "venta", "gbm", "WALMEX", 10, 110)]
        r = impuestos.calcular(cartera("MX", ops), 2025, inpc({"2025-05": 105, "2025-07": 104}))
        casa = reg(r, "mx_129_casa_bolsa")
        self.assertEqual(casa["detalle"][0]["factor_inpc"], 1.0)
        self.cerca(casa["base"], 100.00)
        self.cerca(casa["impuesto"], 10.00)

    def test_perdida_se_arrastra_al_anio_siguiente(self):
        # INPC plano (factor 1).
        # 2024: compra 100 × 100 = 10,000; venta 100 × 80 = 8,000 → pérdida 2,000.
        # 2025: compra 100 × 50 = 5,000; venta 100 × 90 = 9,000 → ganancia 4,000.
        #       base = 4,000 − 2,000 de pérdida de 2024 = 2,000 → impuesto 200.
        ops = [op("C1", "2024-01-10", "compra", "gbm", "WALMEX", 100, 100),
               op("V1", "2024-06-10", "venta", "gbm", "WALMEX", 100, 80),
               op("C2", "2025-02-10", "compra", "gbm", "WALMEX", 100, 50),
               op("V2", "2025-09-10", "venta", "gbm", "WALMEX", 100, 90)]
        r24 = impuestos.calcular(cartera("MX", ops), 2024, inpc())
        self.cerca(reg(r24, "mx_129_casa_bolsa")["base"], -2000.00)
        self.cerca(reg(r24, "mx_129_casa_bolsa")["impuesto"], 0.00)
        self.assertEqual(r24["pendientes"], {"mx_art129": {"2024": 2000.0}})
        r25 = impuestos.calcular(cartera("MX", ops), 2025, inpc())
        casa = reg(r25, "mx_129_casa_bolsa")
        self.cerca(casa["base"], 4000.00)
        self.cerca(r25["perdidas_aplicadas"]["mx_art129"], 2000.00)
        self.cerca(casa["impuesto"], 200.00)
        self.assertEqual(r25["pendientes"], {})

    def test_perdida_caduca_a_los_diez_anios(self):
        # Pérdida de 1,000 en 2014. Sirve hasta 2024 (10 años); en 2025 ya no.
        def caso(anio):
            return [op("C1", "2014-02-10", "compra", "gbm", "WALMEX", 100, 100),
                    op("V1", "2014-06-10", "venta", "gbm", "WALMEX", 100, 90),
                    op("C2", "%d-02-10" % anio, "compra", "gbm", "WALMEX", 100, 50),
                    op("V2", "%d-09-10" % anio, "venta", "gbm", "WALMEX", 100, 90)]
        # 2024: 4,000 − 1,000 = 3,000 → 300.   2025: 4,000 completos → 400.
        r24 = impuestos.calcular(cartera("MX", caso(2024)), 2024, inpc())
        self.cerca(reg(r24, "mx_129_casa_bolsa")["impuesto"], 300.00)
        r25 = impuestos.calcular(cartera("MX", caso(2025)), 2025, inpc())
        self.cerca(reg(r25, "mx_129_casa_bolsa")["impuesto"], 400.00)

    def test_broker_extranjero_sic_en_pesos_con_tipo_de_cambio(self):
        # AAPL (en el SIC) con broker extranjero. INPC plano.
        # Compra: 10 × 100 USD + 1 USD de comisión = 1,001 USD × 17 = 17,017 MXN
        # Venta:  10 × 150 USD − 1 USD = 1,499 USD × 20 = 29,980 MXN
        # ganancia = 29,980 − 17,017 = 12,963 → 10 % = 1,296.30
        ops = [op("C1", "2025-01-10", "compra", "ibkr", "AAPL", 10, 100, 1, "USD", 17),
               op("V1", "2025-07-10", "venta", "ibkr", "AAPL", 10, 150, 1, "USD", 20)]
        r = impuestos.calcular(cartera("MX", ops, w8ben_firma="2024-05-01"), 2025, inpc())
        sic = reg(r, "mx_129_broker_ext_sic")
        self.cerca(sic["base"], 12963.00)
        self.cerca(sic["impuesto"], 1296.30)
        self.assertEqual(sic["detalle"][0]["tc"], 20)
        self.assertIn("Interpretación", " ".join(sic["avisos"]))
        self.cerca(reg(r, "mx_129_casa_bolsa")["impuesto"], 0.00)

    def test_falta_un_mes_de_inpc_avisa_y_no_truena(self):
        # La tabla solo trae dic-2024. La venta de junio pide may-2025: no está.
        # No se inventa: factor 1 y aviso. ganancia = 10 × 120 − 10 × 100 = 200.
        ops = [op("C1", "2025-01-15", "compra", "gbm", "WALMEX", 10, 100),
               op("V1", "2025-06-20", "venta", "gbm", "WALMEX", 10, 120)]
        r = impuestos.calcular(cartera("MX", ops), 2025, {"inpc": {"serie": {"2024-12": 100.0}}})
        casa = reg(r, "mx_129_casa_bolsa")
        self.assertEqual(casa["detalle"][0]["factor_inpc"], 1.0)
        self.assertFalse(casa["detalle"][0]["inpc_completo"])
        self.cerca(casa["base"], 200.00)
        self.assertIn("Falta el INPC de 2025-05", "\n".join(r["avisos"]))
        self.assertIn("Falta el INPC de 2025-05", "\n".join(casa["avisos"]))
        # Y con la tabla vacía tampoco truena.
        r = impuestos.calcular(cartera("MX", ops), 2025, {"inpc": {"serie": {}}})
        self.assertIn("Falta el INPC", "\n".join(r["avisos"]))


class MexicoNoSic(Base):
    OPS = [op("C1", "2022-03-15", "compra", "ibkr", "RARA", 10, 100, 0, "USD", 20),
           op("V1", "2025-09-20", "venta", "ibkr", "RARA", 10, 200, 0, "USD", 18)]
    INPC = {"2022-03": 100, "2025-09": 120}

    # Cuenta común a las dos pruebas:
    #   costo = 10 × 100 USD × 20 = 20,000 MXN
    #   factor (art. 22: mes de compra → mes de venta) = INPC(sep-2025)/INPC(mar-2022) = 120/100 = 1.2
    #   costo actualizado = 24,000;  venta = 10 × 200 USD × 18 = 36,000;  ganancia = 12,000
    #   años completos de tenencia = 3 → parte acumulable = 12,000 / 3 = 4,000; no acumulable = 8,000
    #   posible pago provisional = 20 % × 36,000 = 7,200, a más tardar 5-oct-2025 (15 días)

    def test_sin_otros_ingresos_da_ganancia_y_rango(self):
        # Mínimo (sin otros ingresos), tarifa 2025, primer renglón (1.92 %):
        #   ISR(4,000) = (4,000 − 0.01) × 1.92 % = 76.7998 → tasa = 76.7998 / 4,000 = 1.92 %
        #   no acumulable × tasa = 8,000 × 0.0192 = 153.5996 → total 230.40
        # Máximo: 35 % × 12,000 = 4,200.
        r = impuestos.calcular(cartera("MX", self.OPS, w8ben_firma="2024-05-01"), 2025, inpc(self.INPC))
        self.forma(r)
        g = reg(r, "mx_general_no_sic")
        fila = g["detalle"][0]
        self.cerca(fila["costo"], 24000.00)
        self.cerca(fila["producto"], 36000.00)
        self.cerca(fila["ganancia"], 12000.00)
        self.assertEqual(fila["factor_inpc"], 1.2)
        self.assertEqual(fila["anios_tenencia"], 3)
        self.cerca(fila["pago_provisional_estimado"], 7200.00)
        self.assertEqual(fila["pago_provisional_limite"], "2025-10-05")
        self.cerca(g["base"], 12000.00)
        self.cerca(g["parte_acumulable"], 4000.00)
        self.assertIsNone(g["impuesto"])       # no se inventa el impuesto
        self.assertIsNone(g["por_pagar"])
        self.cerca(g["impuesto_rango"][0], 230.40)
        self.cerca(g["impuesto_rango"][1], 4200.00)
        t = " ".join(g["avisos"])
        self.assertIn("Interpretación", t)
        self.assertIn("pago provisional de 20 %", t)
        self.assertIn("Sin confirmar", t)
        self.assertIn("no están en el SIC", "\n".join(r["avisos"]))
        self.assertFalse(r["totales"]["completo"])
        # No debe caer en el 10 %.
        self.cerca(reg(r, "mx_129_broker_ext_sic")["base"], 0.00)

    def test_con_otros_ingresos_calcula_con_tarifa(self):
        # Otros ingresos 500,000 (tarifa 2025, renglón de 374,837.89: cuota 60,049.40 + 23.52 %):
        #   ISR(500,000) = 60,049.40 + (500,000 − 374,837.89) × 23.52 % = 89,487.5283
        #   ISR(504,000) = 89,487.5283 + 4,000 × 23.52 % = 90,428.3283
        #   por la parte acumulable = 940.80
        #   tasa = 90,428.3283 / 504,000 = 17.94213 % → × 8,000 = 1,435.3703
        #   impuesto = 940.80 + 1,435.37 = 2,376.17
        r = impuestos.calcular(cartera("MX", self.OPS, mx_otros_ingresos=500000,
                                       w8ben_firma="2024-05-01"), 2025, inpc(self.INPC))
        g = reg(r, "mx_general_no_sic")
        self.cerca(g["impuesto"], 2376.17)
        self.cerca(g["por_pagar"], 2376.17)

    def test_sic_sin_dato_se_trata_como_sic_y_avisa(self):
        # DUDA tiene sic=None: va al 10 % con aviso de confirmar.
        # ganancia = 10 × 30 − 10 × 20 = 100 → impuesto 10.
        ops = [op("C1", "2025-01-10", "compra", "ibkr", "DUDA", 10, 20, 0, "MXN"),
               op("V1", "2025-03-10", "venta", "ibkr", "DUDA", 10, 30, 0, "MXN")]
        r = impuestos.calcular(cartera("MX", ops, w8ben_firma="2024-05-01"), 2025, inpc())
        sic = reg(r, "mx_129_broker_ext_sic")
        self.cerca(sic["impuesto"], 10.00)
        self.assertIn("No sé si DUDA está listada en el SIC", " ".join(sic["avisos"]))
        self.assertEqual(reg(r, "mx_general_no_sic")["detalle"], [])


class MexicoDividendos(Base):
    def caso(self, retencion_usd, **perfil):
        ops = [op("D1", "2025-05-15", "dividendo", "ibkr", "AAPL", 100, 1.00, 0, "USD", 20,
                  retencion_ext=retencion_usd)]
        perfil.setdefault("w8ben_firma", "2024-05-01")
        return impuestos.calcular(cartera("MX", ops, **perfil), 2025, inpc())

    def test_dividendo_extranjero_con_retencion_de_tratado_10(self):
        # bruto = 100 × 1 USD × 20 = 2,000 MXN; retención EE. UU. 10 USD × 20 = 200 (10 %)
        # 10 % adicional sobre el neto: (2,000 − 200) × 10 % = 180, a pagar el 17-jun-2025
        # anual (otros ingresos 500,000, renglón de 23.52 %): 2,000 × 23.52 % = 470.40
        #   crédito = 200 (no pasa del 10 % del tratado) → por pagar 270.40
        r = self.caso(10, mx_otros_ingresos=500000)
        self.forma(r)
        d = reg(r, "mx_dividendos_extranjeros_10")
        self.cerca(d["base"], 1800.00)
        self.cerca(d["impuesto"], 180.00)
        self.cerca(d["retenido"], 0.00)
        self.cerca(d["por_pagar"], 180.00)
        self.assertEqual(d["detalle"][0]["fecha_limite"], "2025-06-17")
        self.cerca(d["detalle"][0]["no_acreditable"], 0.00)
        a = reg(r, "mx_dividendos_extranjeros_anual")
        self.cerca(a["base"], 2000.00)
        self.cerca(a["impuesto"], 470.40)
        self.cerca(a["retenido"], 200.00)
        self.cerca(a["por_pagar"], 270.40)
        self.assertNotIn("no se puede acreditar", textos(r))
        self.assertIn("sin confirmar", " ".join(d["avisos"]))

    def test_dividendo_extranjero_con_retencion_de_30(self):
        # retención EE. UU. 30 USD × 20 = 600 (30 %, sin W-8BEN vigente)
        # 10 % adicional: (2,000 − 600) × 10 % = 140
        # acreditable = 10 % del bruto = 200; los otros 400 no se acreditan → aviso
        # anual: 470.40 − 200 = 270.40
        r = self.caso(30, mx_otros_ingresos=500000)
        d = reg(r, "mx_dividendos_extranjeros_10")
        self.cerca(d["impuesto"], 140.00)
        self.cerca(d["detalle"][0]["acreditable"], 200.00)
        self.cerca(d["detalle"][0]["no_acreditable"], 400.00)
        a = reg(r, "mx_dividendos_extranjeros_anual")
        self.cerca(a["retenido"], 200.00)
        self.cerca(a["por_pagar"], 270.40)
        self.assertIn("no se puede acreditar", "\n".join(r["avisos"]))
        self.assertIn("400.00", "\n".join(r["avisos"]))

    def test_sin_otros_ingresos_no_inventa_la_anual(self):
        r = self.caso(10)
        a = reg(r, "mx_dividendos_extranjeros_anual")
        self.assertIsNone(a["impuesto"])
        # rango: de (2,000 − 0.01) × 1.92 % = 38.40 a 35 % × 2,000 = 700
        self.cerca(a["impuesto_rango"][0], 38.40)
        self.cerca(a["impuesto_rango"][1], 700.00)
        self.cerca(reg(r, "mx_dividendos_extranjeros_10")["impuesto"], 180.00)

    def test_dividendo_sic_con_casa_de_bolsa_lo_retiene_ella(self):
        # bruto 2,000; retención extranjera 200; 10 % mexicano = 180, retenido por la casa de bolsa.
        ops = [op("D1", "2025-05-15", "dividendo", "gbm", "AAPL", 100, 1.00, 0, "USD", 20,
                  retencion_ext=10, retencion_local=9)]
        r = impuestos.calcular(cartera("MX", ops), 2025, inpc())
        d = reg(r, "mx_dividendos_extranjeros_10")
        self.cerca(d["impuesto"], 180.00)
        self.cerca(d["retenido"], 180.00)      # 9 USD × 20
        self.cerca(d["por_pagar"], 0.00)
        self.assertIsNone(d["detalle"][0]["fecha_limite"])
        self.assertIsNone(r["w8ben"])          # sin broker de fuera no se revisa el W-8BEN

    def test_dividendo_mexicano(self):
        # 1,000 de dividendo: 10 % retenido definitivo = 100 → por pagar 0.
        # Opción en la anual: acumular 1,000 × 1.4286 = 1,428.60 y acreditar 30 % = 428.58.
        ops = [op("D1", "2025-04-10", "dividendo", "gbm", "WALMEX", 1000, 1.00)]
        r = impuestos.calcular(cartera("MX", ops), 2025, inpc())
        d = reg(r, "mx_dividendos_nacionales")
        self.cerca(d["base"], 1000.00)
        self.cerca(d["impuesto"], 100.00)
        self.cerca(d["retenido"], 100.00)
        self.cerca(d["por_pagar"], 0.00)
        self.cerca(d["detalle"][0]["acumulable_opcional"], 1428.60)
        self.cerca(d["detalle"][0]["credito_isr_corporativo"], 428.58)


class W8Ben(Base):
    OPS = [op("C1", "2025-01-10", "compra", "ibkr", "AAPL", 1, 100, 0, "USD", 20),
           op("D1", "2026-02-01", "dividendo", "ibkr", "AAPL", 1, 1.00, 0, "USD", 20, retencion_ext=0.3)]

    def test_vence_el_ultimo_dia_del_tercer_anio(self):
        # Firmado el 10-jun-2022 → vence el 31-dic-2025.
        self.assertEqual(impuestos.vencimiento_w8ben("2022-06-10"), datetime.date(2025, 12, 31))
        self.assertEqual(impuestos.vencimiento_w8ben("2022-01-01"), datetime.date(2025, 12, 31))
        self.assertIsNone(impuestos.vencimiento_w8ben(None))

    def test_avisa_segun_el_estado(self):
        c = cartera("MX", self.OPS, w8ben_firma="2022-06-10")
        r25 = impuestos.calcular(c, 2025, inpc())
        self.assertEqual(r25["w8ben"], {"firma": "2022-06-10", "vence": "2025-12-31",
                                        "estado": "vence este año"})
        self.assertIn("vence el 2025-12-31", "\n".join(r25["avisos"]))
        r26 = impuestos.calcular(c, 2026, inpc())
        self.assertEqual(r26["w8ben"]["estado"], "vencido")
        self.assertIn("venció el 2025-12-31", "\n".join(r26["avisos"]))
        # El dividendo de feb-2026 se cobró con el formato vencido.
        self.assertIn("con el W-8BEN ya vencido", "\n".join(r26["avisos"]))
        r = impuestos.calcular(cartera("MX", self.OPS, w8ben_firma="2024-03-01"), 2026, inpc())
        self.assertEqual(r["w8ben"]["estado"], "vigente")
        self.assertNotIn("W-8BEN ya vencido", "\n".join(r["avisos"]))
        r = impuestos.calcular(cartera("MX", self.OPS), 2026, inpc())
        self.assertEqual(r["w8ben"]["estado"], "sin registrar")
        self.assertIn("No está registrada la fecha de firma de tu W-8BEN", "\n".join(r["avisos"]))


# ───────────────────────── Estados Unidos ─────────────────────────

class EstadosUnidos(Base):
    OPS_FIFO = [op("L1", "2024-03-10", "compra", "schwab", "AAPL", 100, 10),
                op("L2", "2024-09-01", "compra", "schwab", "AAPL", 100, 20),
                op("S1", "2025-03-10", "venta", "schwab", "AAPL", 60, 15),
                op("S2", "2025-03-11", "venta", "schwab", "AAPL", 40, 15),
                op("S3", "2025-06-01", "venta", "schwab", "AAPL", 50, 30)]

    def test_fifo_y_frontera_exacta_de_un_anio(self):
        # L1 se compró el 10-mar-2024; la tenencia empieza el 11-mar-2024.
        # S1 10-mar-2025: justo 1 año → todavía CORTO. 60 × (15 − 10) = 300
        # S2 11-mar-2025: más de 1 año → LARGO.        40 × (15 − 10) = 200
        # S3 1-jun-2025: ya no queda L1, sale de L2 (comprado sep-2024) → corto. 50 × (30 − 20) = 500
        # corto = 800 × 22 % = 176.00
        # largo = 200 encima de 47,500 + 800 = 48,300; el 0 % llega a 48,350 (soltero, 2025):
        #         50 al 0 % y 150 al 15 % = 22.50
        r = impuestos.calcular(cartera("US", self.OPS_FIFO, us_ingreso_gravable=47500,
                                       us_tasa_ordinaria=0.22), 2025)
        self.forma(r)
        self.assertEqual(r["moneda"], "USD")
        corto, largo = reg(r, "us_corto_plazo"), reg(r, "us_largo_plazo")
        self.assertEqual([(f["op_id"], f["lote"]["id"], f["plazo"]) for f in corto["detalle"]],
                         [("S1", "L1", "corto"), ("S3", "L2", "corto")])
        self.assertEqual([(f["op_id"], f["lote"]["id"], f["plazo"]) for f in largo["detalle"]],
                         [("S2", "L1", "largo")])
        self.cerca(corto["base"], 800.00)
        self.cerca(corto["impuesto"], 176.00)
        self.cerca(largo["base"], 200.00)
        self.cerca(largo["tramos"]["0"], 50.00)
        self.cerca(largo["tramos"]["15"], 150.00)
        self.cerca(largo["impuesto"], 22.50)
        self.cerca(r["totales"]["impuesto"], 198.50)

    def test_sin_tasa_ni_ingreso_reporta_sin_calcular(self):
        r = impuestos.calcular(cartera("US", self.OPS_FIFO), 2025)
        corto, largo = reg(r, "us_corto_plazo"), reg(r, "us_largo_plazo")
        self.cerca(corto["base"], 800.00)
        self.assertIsNone(corto["impuesto"])
        self.assertIn("us_tasa_ordinaria", " ".join(corto["avisos"]))
        self.assertIsNone(largo["impuesto"])
        self.assertIn("NIIT", "\n".join(r["avisos"]))   # falta el ingreso → aviso de NIIT
        self.assertFalse(r["totales"]["completo"])

    def test_tramo_de_20_por_ciento(self):
        # Soltero 2026: 15 % hasta 545,500. Ingreso 545,000; largo plazo 1,000:
        #   500 al 15 % = 75 y 500 al 20 % = 100 → 175.
        ops = [op("L1", "2024-01-05", "compra", "schwab", "AAPL", 10, 100),
               op("S1", "2026-02-01", "venta", "schwab", "AAPL", 10, 200)]
        r = impuestos.calcular(cartera("US", ops, us_ingreso_gravable=545000, us_tasa_ordinaria=0.37), 2026)
        self.cerca(reg(r, "us_largo_plazo")["impuesto"], 175.00)
        self.assertIn("NIIT de 3.8", "\n".join(r["avisos"]))   # 546,000 > 200,000

    def test_lote_especifico(self):
        # La venta pide el lote L2 (costo 20) aunque L1 sea más antiguo: 50 × (30 − 20) = 500.
        ops = self.OPS_FIFO[:2] + [op("S1", "2025-06-01", "venta", "schwab", "AAPL", 50, 30, lotes=["L2"])]
        r = impuestos.calcular(cartera("US", ops, us_tasa_ordinaria=0.10), 2025)
        fila = reg(r, "us_corto_plazo")["detalle"][0]
        self.assertEqual(fila["lote"]["id"], "L2")
        self.assertEqual(fila["lote"]["metodo"], "lote indicado")
        self.cerca(fila["ganancia"], 500.00)

    def test_wash_sale_entre_dos_cuentas(self):
        # A1 10-ene-2025 (Schwab): 100 × 50 = 5,000
        # SA 10-jun-2025 (Schwab): 100 × 40 = 4,000 → pérdida 1,000
        # B1 25-jun-2025 (Fidelity): 100 × 42 → recompra a 15 días, en OTRA cuenta → wash sale
        #    pérdida no deducible = 1,000; costo de B1 = 42 + 10 = 52 por acción
        #    tenencia que arrastra: 10-ene → 10-jun = 151 días → B1 cuenta desde 25-jun − 151 días = 25-ene-2025
        # SB 10-feb-2026 (Fidelity): 100 × 60 = 6,000 − 5,200 = 800, y es LARGO plazo
        #    (10-feb-2026 es posterior al 25-ene-2026; sin el arrastre sería corto).
        ops = [op("A1", "2025-01-10", "compra", "schwab", "AAPL", 100, 50),
               op("SA", "2025-06-10", "venta", "schwab", "AAPL", 100, 40),
               op("B1", "2025-06-25", "compra", "fidelity", "AAPL", 100, 42),
               op("SB", "2026-02-10", "venta", "fidelity", "AAPL", 100, 60)]
        c = cartera("US", ops, us_ingreso_gravable=100000, us_tasa_ordinaria=0.24)
        r25 = impuestos.calcular(c, 2025)
        fila = reg(r25, "us_corto_plazo")["detalle"][0]
        self.cerca(fila["ganancia"], -1000.00)
        self.cerca(fila["wash_no_deducible"], 1000.00)
        self.cerca(fila["ganancia_fiscal"], 0.00)
        self.assertEqual(fila["wash"][0]["lote_reemplazo"], "B1")
        self.assertEqual(fila["wash"][0]["cuenta"], "fidelity")
        self.cerca(reg(r25, "us_corto_plazo")["base"], 0.00)
        self.assertEqual(r25["pendientes"], {})
        self.assertIn("Wash sale", " ".join(reg(r25, "us_corto_plazo")["avisos"]))
        # Al cierre de 2025 solo quedan las 100 de Fidelity.
        p = impuestos.posiciones(c, hasta="2025-12-31")
        self.assertEqual([(x["cuenta"], x["cantidad"]) for x in p["posiciones"]], [("fidelity", 100.0)])
        r26 = impuestos.calcular(c, 2026)
        largo = reg(r26, "us_largo_plazo")
        self.assertEqual(len(largo["detalle"]), 1)
        f26 = largo["detalle"][0]
        self.cerca(f26["lote"]["costo_unitario"], 52.00, 4)
        self.assertEqual(f26["lote"]["inicio_tenencia"], "2025-01-25")
        self.cerca(f26["ganancia"], 800.00)
        self.cerca(largo["impuesto"], 120.00)   # 800 × 15 % (100,000 está en el tramo de 15 %)

    def test_wash_sale_parcial_y_con_compra_anterior(self):
        # Parcial: se recompran solo 40 de las 100 → no deducibles 40 × 10 = 400; se deducen 600.
        ops = [op("A1", "2025-01-10", "compra", "schwab", "AAPL", 100, 50),
               op("SA", "2025-06-10", "venta", "schwab", "AAPL", 100, 40),
               op("B1", "2025-07-10", "compra", "fidelity", "AAPL", 40, 42)]   # día 30: todavía cuenta
        r = impuestos.calcular(cartera("US", ops), 2025)
        self.cerca(reg(r, "us_corto_plazo")["detalle"][0]["wash_no_deducible"], 400.00)
        self.cerca(reg(r, "us_corto_plazo")["base"], -600.00)
        # Día 31 (11-jul): ya no es wash sale.
        ops[2] = op("B1", "2025-07-11", "compra", "fidelity", "AAPL", 40, 42)
        r = impuestos.calcular(cartera("US", ops), 2025)
        self.cerca(reg(r, "us_corto_plazo")["detalle"][0]["wash_no_deducible"], 0.00)
        self.cerca(reg(r, "us_corto_plazo")["base"], -1000.00)
        # Compra 9 días ANTES de la venta, en otra cuenta: también es wash sale.
        ops = [op("A1", "2025-01-10", "compra", "schwab", "AAPL", 100, 50),
               op("B0", "2025-06-01", "compra", "fidelity", "AAPL", 100, 45),
               op("SA", "2025-06-10", "venta", "schwab", "AAPL", 100, 40)]
        r = impuestos.calcular(cartera("US", ops), 2025)
        fila = reg(r, "us_corto_plazo")["detalle"][0]
        self.assertEqual(fila["lote"]["id"], "A1")          # FIFO es por cuenta
        self.cerca(fila["wash_no_deducible"], 1000.00)
        self.assertEqual(fila["wash"][0]["lote_reemplazo"], "B0")

    def test_wash_sale_con_ira_la_perdida_se_pierde(self):
        # Igual que el caso de dos cuentas, pero la recompra es dentro de una IRA:
        # los 1,000 no se deducen y NO se suman al costo (se pierden).
        ops = [op("A1", "2025-01-10", "compra", "schwab", "AAPL", 100, 50),
               op("SA", "2025-06-10", "venta", "schwab", "AAPL", 100, 40),
               op("I1", "2025-06-20", "compra", "ira", "AAPL", 100, 41),
               op("SI", "2025-12-01", "venta", "ira", "AAPL", 50, 80)]
        c = cartera("US", ops, us_tasa_ordinaria=0.24)
        r = impuestos.calcular(c, 2025)
        corto = reg(r, "us_corto_plazo")
        self.assertEqual(len(corto["detalle"]), 1)           # la venta dentro de la IRA no aparece
        fila = corto["detalle"][0]
        self.cerca(fila["wash_no_deducible"], 1000.00)
        self.cerca(fila["ganancia_fiscal"], 0.00)
        self.assertIn("IRA", fila["wash"][0]["destino"])
        self.cerca(corto["base"], 0.00)
        self.assertIn("Wash sale con IRA", "\n".join(r["avisos"]))
        self.assertEqual(r["pendientes"], {})
        # En posiciones el lote de la IRA conserva su costo de 41.
        p = impuestos.posiciones(c)
        self.assertEqual(len(p["posiciones"]), 1)
        self.cerca(p["posiciones"][0]["costo_promedio"], 41.00, 4)
        self.cerca(p["posiciones"][0]["cantidad"], 50.0, 4)

    OPS_PERDIDAS = [op("X1", "2022-01-03", "compra", "schwab", "AAPL", 100, 50),
                    op("Y1", "2023-02-01", "compra", "fidelity", "AAPL", 10, 100),
                    op("Z1", "2024-01-05", "compra", "ira", "RARA", 1, 1),   # no estorba
                    op("W1", "2024-01-05", "compra", "schwab", "RARA", 100, 100),
                    op("SW", "2024-03-01", "venta", "schwab", "RARA", 100, 30),
                    op("SX", "2024-06-01", "venta", "schwab", "AAPL", 100, 30),
                    op("SY", "2025-05-01", "venta", "fidelity", "AAPL", 10, 600)]

    def test_tope_de_perdidas_y_arrastre(self):
        # 2024: SW corto: 100 × (30 − 100) = −7,000.  SX largo (ene-2022 → jun-2024): 100 × (30 − 50) = −2,000.
        #   pérdida neta 9,000 → se restan 3,000 de otros ingresos (primero del corto)
        #   se arrastran: corto 7,000 − 3,000 = 4,000; largo 2,000 (cada una conserva su carácter).
        # 2025: SY largo: 10 × (600 − 100) = +5,000.
        #   largo = 5,000 − 2,000 = 3,000; corto = −4,000 → neto −1,000 (queda como corto)
        #   se restan 1,000 de otros ingresos; ya no queda nada por arrastrar.
        c = cartera("US", self.OPS_PERDIDAS, us_ingreso_gravable=80000, us_tasa_ordinaria=0.22)
        r24 = impuestos.calcular(c, 2024)
        corto, largo = reg(r24, "us_corto_plazo"), reg(r24, "us_largo_plazo")
        self.cerca(corto["base"], -7000.00)
        self.cerca(largo["base"], -2000.00)
        self.cerca(corto["deduccion_contra_otros_ingresos"], 3000.00)
        self.cerca(corto["impuesto"], 0.00)
        self.cerca(largo["impuesto"], 0.00)
        self.assertEqual(r24["pendientes"], {"us_corto_plazo": {"2024": 4000.0},
                                             "us_largo_plazo": {"2024": 2000.0}})
        r25 = impuestos.calcular(c, 2025)
        corto, largo = reg(r25, "us_corto_plazo"), reg(r25, "us_largo_plazo")
        self.cerca(largo["neto_del_anio"], 5000.00)
        self.cerca(largo["perdida_arrastrada_aplicada"], 2000.00)
        self.cerca(corto["perdida_arrastrada_aplicada"], 4000.00)
        self.cerca(corto["base"], -1000.00)
        self.cerca(largo["base"], 0.00)
        self.cerca(corto["deduccion_contra_otros_ingresos"], 1000.00)
        self.cerca(r25["totales"]["impuesto"], 0.00)
        self.assertEqual(r25["pendientes"], {})

    def test_tope_de_1500_para_casados_por_separado(self):
        # Mismo 2024 con «separado»: se restan 1,500 → corto arrastra 5,500 y largo 2,000.
        c = cartera("US", self.OPS_PERDIDAS, us_estado_civil="separado")
        r24 = impuestos.calcular(c, 2024)
        self.cerca(reg(r24, "us_corto_plazo")["deduccion_contra_otros_ingresos"], 1500.00)
        self.assertEqual(r24["pendientes"], {"us_corto_plazo": {"2024": 5500.0},
                                             "us_largo_plazo": {"2024": 2000.0}})

    def test_dividendo_calificado_60_de_121_dias(self):
        # Fecha ex 1-mar-2025 → ventana del 31-dic-2024 al 30-abr-2025.
        # Compra 1-feb-2025 (cuenta desde el 2-feb). Dividendo 100 × 0.50 = 50.
        #   venta 2-abr: feb 27 días + mar 31 + abr 2 = 60 días → NO calificado → 50 × 22 % = 11.00
        #   venta 3-abr: 61 días → calificado → 50 × 15 % = 7.50 (ingreso 100,000, soltero)
        def caso(venta):
            ops = [op("L1", "2025-02-01", "compra", "schwab", "AAPL", 100, 10),
                   op("D1", "2025-03-15", "dividendo", "schwab", "AAPL", 100, 0.50, fecha_ex="2025-03-01"),
                   op("S1", venta, "venta", "schwab", "AAPL", 100, 10)]
            return reg(impuestos.calcular(cartera("US", ops, us_ingreso_gravable=100000,
                                                  us_tasa_ordinaria=0.22), 2025), "us_dividendos")
        d = caso("2025-04-02")
        self.cerca(d["ordinarios"], 50.00)
        self.cerca(d["calificados"], 0.00)
        self.cerca(d["impuesto"], 11.00)
        d = caso("2025-04-03")
        self.cerca(d["calificados"], 50.00)
        self.cerca(d["impuesto"], 7.50)


# ───────────────────────── España ─────────────────────────

class Espana(Base):
    def test_escala_del_ahorro(self):
        t = impuestos.cargar_tablas()["es_escala_ahorro"]["tramos"]
        # 6,000 × 19 % = 1,140
        self.cerca(impuestos._escala_ahorro(6000, t), 1140.00)
        # + 44,000 × 21 % = 9,240 → 10,380
        self.cerca(impuestos._escala_ahorro(50000, t), 10380.00)
        # + 150,000 × 23 % = 34,500 → 44,880
        self.cerca(impuestos._escala_ahorro(200000, t), 44880.00)
        # + 100,000 × 27 % = 27,000 → 71,880
        self.cerca(impuestos._escala_ahorro(300000, t), 71880.00)
        # + 100,000 × 30 % = 30,000 → 101,880
        self.cerca(impuestos._escala_ahorro(400000, t), 101880.00)
        self.cerca(impuestos._escala_ahorro(0, t), 0.00)

    def test_ganancia_simple_con_comisiones(self):
        # compra 1,000 × 10 + 20 = 10,020; venta 1,000 × 20 − 20 = 19,980 → ganancia 9,960
        # 6,000 × 19 % + 3,960 × 21 % = 1,140 + 831.60 = 1,971.60
        ops = [op("E1", "2024-01-10", "compra", "renta4", "SAN", 1000, 10, 20),
               op("V1", "2025-05-10", "venta", "renta4", "SAN", 1000, 20, 20)]
        r = impuestos.calcular(cartera("ES", ops), 2025)
        self.forma(r)
        self.assertEqual(r["moneda"], "EUR")
        g = reg(r, "es_ganancias")
        self.cerca(g["base"], 9960.00)
        self.cerca(g["impuesto"], 1971.60)
        self.assertIn("sin confirmar", " ".join(g["avisos"]))   # FIFO global

    def test_regla_de_dos_meses_difiere_y_luego_libera(self):
        # E1 10-ene-2025: 100 × 10.  E2 1-mar-2025: 100 × 8.
        # V1 20-mar-2025: 100 × 7 → FIFO vende E1: 700 − 1,000 = −300.
        #    E2 se compró 19 días antes (dentro de 2 meses) y sigue en cartera → los 300 quedan en espera.
        #    2025: ganancia computable 0.
        # V2 1-feb-2026: 100 × 9 → vende E2: 900 − 800 = +100, y libera los 300 → −200 en 2026.
        ops = [op("E1", "2025-01-10", "compra", "renta4", "SAN", 100, 10),
               op("E2", "2025-03-01", "compra", "renta4", "SAN", 100, 8),
               op("V1", "2025-03-20", "venta", "renta4", "SAN", 100, 7),
               op("V2", "2026-02-01", "venta", "renta4", "SAN", 100, 9)]
        c = cartera("ES", ops)
        r25 = impuestos.calcular(c, 2025)
        g = reg(r25, "es_ganancias")
        fila = g["detalle"][0]
        self.assertEqual(fila["lote"]["compras"][0]["id"], "E1")
        self.cerca(fila["ganancia"], -300.00)
        self.cerca(fila["perdida_diferida"], 300.00)
        self.cerca(fila["ganancia_computable"], 0.00)
        self.cerca(g["base"], 0.00)
        self.cerca(g["impuesto"], 0.00)
        self.assertEqual(r25["pendientes"], {"es_perdidas_en_espera_por_recompra": {"2025": 300.0}})
        self.assertIn("Regla de recompra", " ".join(g["avisos"]))
        r26 = impuestos.calcular(c, 2026)
        g = reg(r26, "es_ganancias")
        fila = g["detalle"][0]
        self.cerca(fila["ganancia"], 100.00)
        self.cerca(fila["perdida_liberada"], 300.00)
        self.cerca(fila["ganancia_computable"], -200.00)
        self.cerca(g["base"], -200.00)
        self.assertEqual(r26["pendientes"], {"es_perdidas_patrimoniales": {"2026": 200.0}})

    def test_recompra_posterior_frontera_y_plazo_de_un_anio(self):
        # Venta con pérdida de 300 el 20-mar-2025 (100 acciones, 3 por acción).
        def caso(ticker, fecha_recompra, cantidad=50):
            ops = [op("E1", "2025-01-10", "compra", "renta4", ticker, 100, 10),
                   op("V1", "2025-03-20", "venta", "renta4", ticker, 100, 7),
                   op("E3", fecha_recompra, "compra", "renta4", ticker, cantidad, 7)]
            return impuestos.calcular(cartera("ES", ops), 2025)
        # Recompra de 50 el 20-may (justo 2 meses): 50 × 3 = 150 en espera; computa −150.
        r = caso("SAN", "2025-05-20")
        self.cerca(reg(r, "es_ganancias")["detalle"][0]["perdida_diferida"], 150.00)
        self.cerca(reg(r, "es_ganancias")["base"], -150.00)
        # El 21-may ya pasó el plazo: la pérdida de 300 computa completa.
        r = caso("SAN", "2025-05-21")
        self.cerca(reg(r, "es_ganancias")["base"], -300.00)
        # Valor fuera de mercados de la UE (mercado_ue=False): el plazo es 1 año → sí difiere.
        r = caso("AAPL", "2025-09-20", 100)
        self.cerca(reg(r, "es_ganancias")["base"], 0.00)
        # mercado_ue sin dato: se usan 2 meses y se avisa.
        r = caso("DUDA", "2025-09-20", 100)
        self.cerca(reg(r, "es_ganancias")["base"], -300.00)
        self.assertIn("No sé si DUDA cotiza", " ".join(reg(r, "es_ganancias")["avisos"]))

    def test_fifo_global_entre_cuentas(self):
        # Compra en Renta 4 a 10 y después en Degiro a 12. Se venden 100 en Degiro a 15:
        # el FIFO global toma las de Renta 4 → 1,500 − 1,000 = 500 (por cuenta habrían sido 300).
        ops = [op("E1", "2024-01-10", "compra", "renta4", "SAN", 100, 10),
               op("E2", "2024-02-10", "compra", "degiro", "SAN", 100, 12),
               op("V1", "2025-05-10", "venta", "degiro", "SAN", 100, 15)]
        r = impuestos.calcular(cartera("ES", ops), 2025)
        g = reg(r, "es_ganancias")
        self.assertEqual(g["detalle"][0]["lote"]["compras"][0]["id"], "E1")
        self.cerca(g["base"], 500.00)
        self.cerca(g["impuesto"], 95.00)   # 500 × 19 %
        self.assertIn("sin confirmar", " ".join(g["avisos"]))

    def test_acciones_en_dolares_criterio_dgt(self):
        # compra 10 × 100 USD; venta 10 × 120 USD → ganancia 200 USD
        # se pasa a euros con el tipo de cambio de la venta (0.80 EUR por USD) = 160 EUR
        # (no 1,200 × 0.80 − 1,000 × 0.90 = 60).
        ops = [op("E1", "2024-01-10", "compra", "degiro", "AAPL", 10, 100, 0, "USD", 0.90),
               op("V1", "2025-05-10", "venta", "degiro", "AAPL", 10, 120, 0, "USD", 0.80)]
        r = impuestos.calcular(cartera("ES", ops), 2025)
        g = reg(r, "es_ganancias")
        self.cerca(g["base"], 160.00)
        self.assertIn("fuente secundaria", " ".join(g["avisos"]))

    OPS_COMP = [op("E1", "2024-01-10", "compra", "renta4", "SAN", 1000, 10),
                op("V1", "2025-05-10", "venta", "renta4", "SAN", 500, 4),
                op("D1", "2025-06-10", "dividendo", "renta4", "SAN", 4000, 1.00),
                op("V2", "2026-05-10", "venta", "renta4", "SAN", 500, 20)]

    def test_compensacion_25_por_ciento_y_arrastre(self):
        # 2025: V1: 500 × 4 − 500 × 10 = −3,000. Dividendos 4,000.
        #   la pérdida se resta de los dividendos hasta 25 % × 4,000 = 1,000 → dividendos 3,000
        #   cuota = 3,000 × 19 % = 570; retención 19 % × 4,000 = 760 → por pagar −190 (a favor)
        #   quedan 2,000 de pérdida para los 4 años siguientes.
        # 2026: V2: 500 × 20 − 500 × 10 = +5,000 − 2,000 pendientes = 3,000 → 570.
        c = cartera("ES", self.OPS_COMP)
        r25 = impuestos.calcular(c, 2025)
        g, d = reg(r25, "es_ganancias"), reg(r25, "es_dividendos")
        self.cerca(g["base"], -3000.00)
        self.cerca(g["impuesto"], 0.00)
        self.cerca(d["base"], 4000.00)
        self.cerca(d["base_tras_compensar"], 3000.00)
        self.cerca(d["impuesto"], 570.00)
        self.cerca(d["retenido"], 760.00)
        self.cerca(d["por_pagar"], -190.00)
        self.assertEqual(r25["pendientes"], {"es_perdidas_patrimoniales": {"2025": 2000.0}})
        r26 = impuestos.calcular(c, 2026)
        g = reg(r26, "es_ganancias")
        self.cerca(g["base"], 5000.00)
        self.cerca(g["base_tras_compensar"], 3000.00)
        self.cerca(g["impuesto"], 570.00)
        self.assertEqual(r26["pendientes"], {})

    def test_perdida_caduca_a_los_cuatro_anios(self):
        # Pérdida de 3,000 en 2020 (sin dividendos). Ganancia de 5,000 en el año de la venta.
        #   2024 (4 años después): 5,000 − 3,000 = 2,000 × 19 % = 380
        #   2025 (5 años después): ya caducó → 5,000 × 19 % = 950
        def caso(anio):
            ops = [op("E1", "2019-01-10", "compra", "renta4", "SAN", 1000, 10),
                   op("V1", "2020-05-10", "venta", "renta4", "SAN", 500, 4),
                   op("V2", "%d-05-10" % anio, "venta", "renta4", "SAN", 500, 20)]
            return reg(impuestos.calcular(cartera("ES", ops), anio), "es_ganancias")
        self.cerca(caso(2024)["impuesto"], 380.00)
        self.cerca(caso(2025)["impuesto"], 950.00)

    def test_dividendo_de_eeuu_doble_imposicion(self):
        # Dividendo 1,000 USD × 0.90 = 900 EUR; retención EE. UU. 15 % = 135 EUR (tasa del tratado).
        # cuota = 900 × 19 % = 171; deducción = menor entre 135 y 19 % × 900 = 171 → 135
        # impuesto = 171 − 135 = 36; con broker extranjero no hay retención española.
        ops = [op("D1", "2025-06-10", "dividendo", "degiro", "AAPL", 1000, 1.00, 0, "USD", 0.90,
                  retencion_ext=150)]
        r = impuestos.calcular(cartera("ES", ops), 2025)
        d = reg(r, "es_dividendos")
        self.cerca(d["base"], 900.00)
        self.cerca(d["deduccion_doble_imposicion"], 135.00)
        self.cerca(d["impuesto"], 36.00)
        self.cerca(d["retenido"], 0.00)
        self.assertIn("sin confirmar", " ".join(d["avisos"]))


# ───────────────────────── generales ─────────────────────────

class Generales(Base):
    def test_libro_vacio_en_las_tres_residencias(self):
        for res, moneda in (("MX", "MXN"), ("US", "USD"), ("ES", "EUR")):
            for c in (cartera(res, []), {"perfil": {"residencia": res}}):
                r = impuestos.calcular(c, 2026)
                self.forma(r)
                self.assertEqual((r["residencia"], r["anio"], r["moneda"]), (res, 2026, moneda))
                self.assertTrue(r["regimenes"])
                for x in r["regimenes"]:
                    self.assertEqual((x["base"], x["impuesto"], x["retenido"], x["por_pagar"]),
                                     (0.0, 0.0, 0.0, 0.0))
                    self.assertEqual(x["detalle"], [])
                self.assertEqual(r["pendientes"], {})
                self.assertEqual(r["totales"]["por_pagar"], 0.0)
                self.assertEqual(impuestos.posiciones(c)["posiciones"], [])

    def test_residencia_desconocida_y_datos_malos_no_truenan(self):
        r = impuestos.calcular({"perfil": {"residencia": "FR"}}, 2025)
        self.assertEqual(r["regimenes"], [])
        self.assertIn("residencia", r["avisos"][0])
        self.assertIn("no es asesoría fiscal", r["nota"].lower())
        # Operaciones incompletas, cuenta que no existe, venta sin compras y moneda sin tipo de cambio.
        ops = [{"id": "malo"}, "basura",
               op("V0", "2025-02-01", "venta", "gbm", "WALMEX", 10, 50),
               op("C1", "2025-01-10", "compra", "fantasma", "AAPL", 1, 100, 0, "USD", None)]
        for res in ("MX", "US", "ES"):
            r = impuestos.calcular(cartera(res, ops), 2025, inpc())
            self.forma(r)
            self.assertIn("se ignoró", "\n".join(r["avisos"]))
            self.assertIn("fantasma", "\n".join(r["avisos"]))

    def test_posiciones(self):
        # C1 100 × 50 + 100 = 5,100; C2 100 × 60 + 60 = 6,060 (60.60 por acción); se venden 150.
        # FIFO: se acaba C1 y quedan 50 de C2 → costo 50 × 60.60 = 3,030.
        ops = [op("C1", "2025-01-15", "compra", "gbm", "WALMEX", 100, 50, 100),
               op("C2", "2025-03-10", "compra", "gbm", "WALMEX", 100, 60, 60),
               op("V1", "2025-06-20", "venta", "gbm", "WALMEX", 150, 70, 105),
               op("C3", "2025-07-01", "compra", "ibkr", "AAPL", 2, 100, 0, "USD", 18.5)]
        p = impuestos.posiciones(cartera("MX", ops))
        self.assertEqual(p["moneda_local"], "MXN")
        self.assertEqual(len(p["posiciones"]), 2)
        w = [x for x in p["posiciones"] if x["ticker"] == "WALMEX"][0]
        self.cerca(w["cantidad"], 50.0)
        self.cerca(w["costo_promedio"], 60.60, 4)
        self.cerca(w["costo_local"], 3030.00)
        self.assertEqual([(l["id"], l["cantidad"]) for l in w["lotes"]], [("C2", 50.0)])
        a = [x for x in p["posiciones"] if x["ticker"] == "AAPL"][0]
        self.cerca(a["costo_total"], 200.00)       # en dólares
        self.cerca(a["costo_local"], 3700.00)      # 200 × 18.5
        # Foto al 30-abr: todavía están las 200 de WALMEX y no existe AAPL.
        p = impuestos.posiciones(cartera("MX", ops), hasta="2025-04-30")
        self.assertEqual([(x["ticker"], x["cantidad"]) for x in p["posiciones"]], [("WALMEX", 200.0)])
        self.assertIn("no es asesoría fiscal", p["nota"].lower())


class Tablas(Base):
    def test_tablas_reales_completas_y_con_fuente(self):
        t = impuestos.cargar_tablas()
        for bloque in ("mx_tarifa_152", "us_largo_plazo", "us_niit", "es_escala_ahorro",
                       "tratados_dividendos", "inpc"):
            self.assertIn("url", t[bloque], bloque)
            self.assertIn("consultado", t[bloque], bloque)
        serie = t["inpc"]["serie"]
        ultimo = t["inpc"]["ultimo_mes"]
        self.assertGreaterEqual(ultimo, "2026-10")
        # Todos los meses desde 2010-01 hasta el último publicado, o listados como faltantes.
        faltan = []
        a, m = 2010, 1
        while "%04d-%02d" % (a, m) <= ultimo:
            k = "%04d-%02d" % (a, m)
            if not (isinstance(serie.get(k), (int, float)) and serie[k] > 0):
                faltan.append(k)
            a, m = (a + 1, 1) if m == 12 else (a, m + 1)
        self.assertEqual(sorted(faltan), sorted(t["inpc_faltantes"]))
        # Valores conocidos de la serie oficial (base 2.ª quincena de julio de 2018 = 100).
        self.cerca(serie["2018-12"], 103.020, 3)
        self.cerca(serie["2010-01"], 72.552046, 6)
        self.assertEqual(len(t["mx_tarifa_152"]["2025"]), 11)
        self.assertEqual(len(t["mx_tarifa_152"]["2026"]), 11)
        self.assertEqual(t["us_largo_plazo"]["2027"]["casados"], [102100, 633600])
        self.assertEqual(t["tratados_dividendos"]["MX"]["US"], 0.10)

    def test_tarifa_152(self):
        t = impuestos.cargar_tablas()["mx_tarifa_152"]
        # 2026, base 100,000: renglón de 86,022.12 → 5,051.37 + (100,000 − 86,022.12) × 10.88 % = 6,572.16
        self.cerca(impuestos._isr_tarifa(100000, t["2026"]), 5051.37 + 13977.88 * 0.1088)
        self.cerca(impuestos._isr_tarifa(100000, t["2026"]), 6572.16)
        self.cerca(impuestos._isr_tarifa(0, t["2026"]), 0.00)

    def test_con_la_tabla_real_un_mes_futuro_avisa(self):
        # Compra y venta en el mismo mes de 2099: el INPC de ese entonces no existe → aviso, factor 1.
        ops = [op("C1", "2099-01-10", "compra", "gbm", "WALMEX", 10, 100),
               op("V1", "2099-03-10", "venta", "gbm", "WALMEX", 10, 120)]
        r = impuestos.calcular(cartera("MX", ops), 2099)
        self.cerca(reg(r, "mx_129_casa_bolsa")["base"], 200.00)
        self.assertIn("Falta el INPC de 2099-02", "\n".join(r["avisos"]))


if __name__ == "__main__":
    unittest.main(verbosity=1)
