# Meisterwerk · instrucciones para agentes (cualquier modelo)

Meisterwerk es una app para analizar y valuar empresas con DCF. Este archivo explica dónde están los datos y cómo llenarlos o actualizarlos cuando te lo pidan («llena Meisterwerk AAPL», «actualiza los estados de WALMEX con el 2024»).

## Dónde está todo

| Qué | Dónde |
|---|---|
| App (la abre el menú: escribe `meisterwerk` y Enter) | `app/Meisterwerk.html` |
| Programa local: servidor, MCP, comandos y menú | `app/mw.py` (Python 3.9+, sin dependencias). En la terminal, `meisterwerk <comando>` es lo mismo que `python app/mw.py <comando>` |
| Análisis guardados | `Documentos/Meisterwerk/<carpeta>/<TICKER>.mwk.json` (un archivo por empresa; `meisterwerk listar` muestra la ruta exacta) |
| Versiones anteriores de cada análisis | `Documentos/Meisterwerk/.versiones/<id>/` |
| Papelera (nada se borra de verdad) | `Documentos/Meisterwerk/.papelera/` |

## Cómo trabajar (en este orden de preferencia)

1. **MCP**: `meisterwerk mcp` expone las herramientas `listar_analisis`, `leer_analisis`, `esquema`, `crear_analisis`, `llenar_auto`, `llenar_desde_sec`, `guardar_cuentas`, `guardar_estado`, `validar`, `precio`, `historico`, `mover_analisis` y `crear_carpeta`.
   La forma fácil de conectarlo: `meisterwerk conectar --todas` (o la opción «Conectar mi IA» del menú). Registra el conector en Claude Code, Claude Desktop, Codex, Cursor, VS Code, Gemini CLI, Windsurf y LM Studio, y guarda una copia de cada configuración antes de tocarla.
   A mano, en cualquier cliente MCP: `{"command": "<ruta de python>", "args": ["<carpeta de Meisterwerk>/app/mw.py", "mcp"]}`. En Mac usa `python3`.
2. **Comandos** (si solo puedes correr terminal):
   - `meisterwerk listar`
   - `meisterwerk leer TICKER`
   - `meisterwerk auto TICKER --carpeta "…"` (crea o actualiza, de cualquier país)
   - `meisterwerk sec TICKER --carpeta "…"` (solo SEC)
   - `meisterwerk esquema`
   - `meisterwerk nuevo TICKER --nombre "…" --carpeta "…" --moneda USD --escala 1000000`
   - `meisterwerk cuentas TICKER --archivo cuentas.json --fuente "10-K 2024" [--moneda MXN]`
   - `meisterwerk validar TICKER`
   - `meisterwerk precio TICKER`
   Usa `--json` para la salida en formato máquina; `meisterwerk --help` muestra el resto.
3. Editar el JSON a mano **solo** si no hay otra opción. Después corre `meisterwerk validar TICKER`.

La app, si está abierta, se actualiza sola cuando guardas: no hace falta pedir que la recarguen.

## Llenar o actualizar los estados financieros

1. **Ubica el análisis** con `listar` o `leer`. Puede que ya exista vacío: la app lo crea así cuando el usuario te pide ayuda. En ese caso úsalo y no crees otro.
2. **Primero intenta el llenado automático**: `meisterwerk auto TICKER` o la herramienta `llenar_auto` (tickers como en Yahoo: `AAPL`, `SAP.DE`, `WALMEX.MX`, `7203.T`). Prueba en orden la SEC (EE.UU. y extranjeras con ADR registrado, hasta 10 años), los reportes ESEF de Europa y Reino Unido (filings.xbrl.org, unos 5 años) y Yahoo Finance (agregador, unos 4 años). Aplica signos, escala y moneda, valida y, si el análisis no existe, lo crea. Reporta `tipo_fuente` (oficial o agregador), `faltan`, `derivadas` y `avisos`. Si la fuente fue un **agregador**, o si responde que no encontró datos, sigue con el paso 3: el reporte anual oficial manda.
3. **Busca la fuente oficial más reciente** según el país:
   - **EE.UU.** (si el paso 2 falló): el 10-K en SEC EDGAR o el JSON de `https://data.sec.gov/api/xbrl/companyfacts/CIK##########.json`. La SEC pide un User-Agent descriptivo. Usa uno genérico, como `Meisterwerk research`, y no pongas nombres ni correos de nadie salvo que el usuario te dé un contacto para eso.
   - **México (BMV)**: el reporte anual o el XBRL trimestral (4T) en `bmv.com.mx` › Emisoras › Información financiera, o el sitio de relación con inversionistas. El 4T trae el año completo.
   - **Otros países**: el reporte anual del sitio de relación con inversionistas, o el regulador local (SEDAR+ en Canadá, Companies House en Reino Unido, filings.xbrl.org para ESEF en Europa).
   - Agregadores como FMP o Yahoo solo sirven para **cruzar** cifras; no los uses como fuente única.
4. **Pasa las cifras a las 27 cuentas estándar** (`meisterwerk esquema` muestra la lista completa). Reglas:
   - **Escala**: usa la misma del análisis (1, 1000 o 1 000 000). Las acciones van siempre en unidades. Si el reporte viene en miles y el análisis en millones, divide entre 1000.
   - **Moneda**: si el reporte viene en otra moneda que la del análisis, pásala con `--moneda` (o `moneda` en `guardar_cuentas`).
   - **Signos**: intereses, CAPEX y dividendos pagados van en **negativo**.
   - **Utilidad neta**: la atribuible a la controladora.
   - **Acciones**: el promedio ponderado diluido del año, salvo que el análisis diga otra cosa.
   - **Ingresos**: los totales, no solo las ventas de mercancía, si el reporte los separa.
   - **Activo no circulante (`nca`)**: es el TOTAL no circulante (activo total − activo circulante), no solo propiedades, planta y equipo.
   - **Si una cuenta no aparece** en la fuente (p. ej. Apple ya no reporta el gasto por intereses), déjala vacía y dilo en el reporte. No la inventes ni la rellenes con 0.
   - **Años anteriores**: usa las cifras del reporte más reciente que las incluya, porque pueden venir reexpresadas, y anótalo.
5. **Guarda**: escribe un `cuentas.json` como `{"cuentas": {"rev": {"2024": 391035}, "ni": {...}}}` y corre `cuentas` (o la herramienta `guardar_cuentas`) con `--fuente` indicando documento y página. Si usaste XBRL, en lugar de la página pon el número de acceso del filing (p. ej. `10-K FY2026 · 0000320193-26-000026`).
   - Si el análisis usa estados propios (no la plantilla), usa `guardar_estado`, que trae las líneas tal cual vienen en el reporte.
6. **Valida** con `meisterwerk validar TICKER`. Corrige lo que salga: el balance debe cuadrar (activo = pasivo + capital, ±0.5 %) y los signos y años deben estar completos.
7. **Reporta** al usuario en pocas líneas: qué años cargaste, de qué fuente (documento y página), el resultado de la validación y cualquier supuesto que hayas tomado.

## Lo que NO tocas sin que te lo pidan

Los supuestos del DCF (`supuestos`), las calificaciones (`calif`), los apuntes (`notas`) y el historial de versiones son criterio del usuario. Tampoco borres análisis: la papelera existe para no hacerlo.

## Precio de la acción

La app lo trae en vivo mientras está abierta con `meisterwerk serve`. Desde la terminal: `meisterwerk precio TICKER`. Los tickers de México llevan `.MX` (p. ej. `WALMEX.MX`). Si los estados vienen en otra moneda que el ADR (p. ej. TSMC en TWD), usa el ticker local en esa moneda (`2330.TW`) para que precio y valor intrínseco sean comparables.
