---
name: meisterwerk
description: Llenar o actualizar en Meisterwerk (app local de análisis y valuación DCF) los estados financieros de una empresa de cualquier país, a pedido («agrega Nestlé a Meisterwerk», «actualiza AAPL con el 2025»). Usa el conector MCP de Meisterwerk o su programa local.
---

# Meisterwerk

Meisterwerk guarda un análisis por empresa en la computadora del usuario y lo valúa con DCF. Tu trabajo es llenar sus estados financieros con cifras oficiales, sin inventar nada.

## Cómo

1. Si tienes las herramientas MCP de Meisterwerk (`llenar_auto`, `guardar_cuentas`, `validar`…), úsalas. Si no, usa el programa: `python "{{MW}}" <comando>`, o `meisterwerk <comando>` si está instalado.
2. Primero lo automático: `llenar_auto` (o `meisterwerk auto TICKER`). Prueba SEC (EE.UU. y ADR), luego ESEF (Europa) y luego Yahoo, que es un agregador.
3. Si la fuente salió «agregador», o falta algo, busca el reporte anual oficial (informe anual, 10-K, 20-F o el reporte a su bolsa) y pásalo a las 27 cuentas estándar (`esquema` las explica):
   - la escala del análisis (las acciones van en número real);
   - interés, CAPEX y dividendos en negativo;
   - utilidad neta de la controladora;
   - cuentas que no aparezcan, vacías.
   Guarda con `guardar_cuentas` (o `meisterwerk cuentas ID --archivo cuentas.json --fuente "documento y página"`).
4. Valida (`validar`): el balance debe cuadrar. Corrige lo que salga.
5. Reporta en pocas líneas: los años, la fuente (documento y página o número de acceso), la validación y lo que faltó.

No cambies supuestos del DCF, calificaciones ni apuntes: son criterio del usuario. No borres análisis. Las instrucciones completas están en `AGENTS.md`, junto a la carpeta `app/` de Meisterwerk.
