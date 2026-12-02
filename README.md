# Meisterwerk

Tu screener de valuación: valúa empresas de cualquier país con DCF y ve en un vistazo cuáles están en zona de compra. Tu IA llena los estados financieros.

- **Screener en la terminal:** cada empresa con su precio en vivo, su riel de valuación y un veredicto claro (en compra, subvaluada, precio justo, sobrevaluada o sin valuar). Te avisa cuando una entra en zona de compra. Se usa con ratón o teclado.
- **Valuación** con 3 escenarios (optimista, normal y pesimista), a 5 y 10 años, con margen de seguridad.
- **Fuentes oficiales primero:** SEC (EE.UU. y ADR) y ESEF (Europa). Yahoo solo de respaldo, y siempre marcado.
- **Tu biblioteca** por carpetas, con precio en vivo, apuntes por sección y calificación de 1 a 10 por área.
- **Funciona con tu IA:** Claude, Codex, Cursor, Copilot, Gemini y LM Studio, por conector MCP. Con ChatGPT o Gemini en el navegador, con un texto para copiar.

Todo corre en tu computadora. Tus análisis viven en tu carpeta `Documentos/Meisterwerk` y nunca se suben a ningún lado.

## Instalar

**Windows** · abre PowerShell y pega:

```powershell
irm https://maxgarcia399.github.io/meisterwerk/install.ps1 | iex
```

**Mac** · abre la Terminal (⌘ Espacio, escribe «Terminal») y pega:

```bash
curl -fsSL https://maxgarcia399.github.io/meisterwerk/install.sh | bash
```

En Linux funciona el mismo comando.

El instalador:
1. Revisa Python 3.9 o más nuevo; si falta, te ofrece instalarlo (en Mac, con Homebrew si lo tienes).
2. Baja la última versión.
3. Crea el comando `meisterwerk`. En Mac, además, la app **Meisterwerk** en tus Aplicaciones (búscala en Spotlight o Launchpad).
4. Te pregunta qué IA conectar.

## Usar

Escribe `meisterwerk` en cualquier terminal y se abre el menú: **Abrir Meisterwerk en el navegador**, **Screener**, agregar una empresa, conectar tu IA, compartir y **Configuración** (navegador, carpeta, sonido de alertas, rango de precio justo, actualizar y desinstalar).

En el navegador, la app abre en **Inicio**: tu biblioteca por carpetas, el **Screener** de compra y venta, tu **Cartera** (compras, ventas y dividendos, con historial a Excel), **Impuestos** estimados según tu país y tus cuentas, y **Ajustes**. En cada análisis, «↓ Excel» baja un libro con el mismo diseño para compartirlo. Los impuestos son un estimado para organizarte: no sustituyen a tu contador.

En el screener de la terminal:

| Con el ratón | Con el teclado | Qué hace |
|---|---|---|
| Clic en una empresa | ↑ ↓ | Elegirla y ver su página (veredicto, gráfica, escenarios, fundamentales); en ventana angosta, «Ver ›» |
| Botón «↗ Abrir en el navegador» | F8 | Abrir la app para valuar |
| Botón «‹ Menú» | Esc | Volver al menú |
| Clic en un filtro | Tab | Ver solo las que están en compra, subvaluadas, etc. |
| Clic en una columna | F2 | Ordenar por estado, potencial, día… |
| Clic en la alerta | F4 | Ver los cambios de veredicto |
| Rueda | RePág AvPág | Desplazarte |
| | Ticker + Enter | Ir a esa empresa o agregarla (como en Yahoo: `AAPL`, `SAP.DE`, `7203.T`) |
| | F5 · F6 · F7 · F9 | Actualizar datos · agregar · conectar tu IA · texto para IA de chat |

**Veredictos:** solo en las empresas donde pusiste tus supuestos (con los de fábrica dice «sin valuar» y no opina). Compara el precio en vivo con tu valor intrínseco (el escenario, método y periodo que elegiste en la app). En compra: el precio está en tu valor menos tu margen de seguridad, o debajo. Subvaluada: más de 10 % abajo de tu valor. Precio justo: ±10 %. Sobrevaluada: más de 10 % arriba.

Con tu IA conectada solo pídele, por ejemplo: «agrega Nestlé a Meisterwerk».

## Preguntas

- **Windows dice «protegió su PC»:** pasa con programas nuevos bajados de internet. Elige «Más información › Ejecutar de todas formas».
- **Mac pregunta si Meisterwerk puede usar tu carpeta Documentos:** elige «Permitir»; ahí viven tus análisis.
- **¿Y si actualizo?** Menú › Configuración › Buscar actualización, o `meisterwerk actualizar`. Solo se reemplaza el programa; tus análisis no se tocan.
- **Desinstalar:** Menú › Configuración › Desinstalar, o `meisterwerk desinstalar`. Quita los conectores de tus IA, los accesos directos (en Mac, la app), el comando y el programa. Tus análisis siguen en `Documentos/Meisterwerk`.

## Para agentes

`ia/AGENTS.md` explica a cualquier modelo cómo encontrar, llenar y validar los datos. `ia/skill/SKILL.md` es la misma guía en formato de skill.

---

© Meisterwerk. Todos los derechos reservados. Puedes descargarlo y usarlo; para redistribuirlo o modificarlo, pide permiso.

## Abrir sin instalar (Mac, Linux o Windows)

Solo necesitas Python 3.9 o más nuevo. Desde la carpeta del proyecto:

```
python3 app/mw.py --datos ./mis-analisis serve
```

Abre la app en tu navegador en `http://127.0.0.1:8765` y guarda tus análisis en la carpeta que indiques. `python3 app/mw.py --datos ./mis-analisis menu` abre el menú de la terminal.

## Qué hay en este repositorio

| Carpeta | Qué es |
|---|---|
| `app/` | El programa: `mw.py` (servidor local, comandos y conector para IA), `Meisterwerk.html` (la app), `terminal.py` (menú y screener de terminal), `valuacion.py` (motor DCF), `cartera.py` (cuentas, operaciones, tipo de cambio), `impuestos.py` + `tablas_fiscales.json` (estimado de impuestos de México, EE. UU. y España), `excel_export.py` (exportar a Excel) e `instalador.py`. |
| `app/_vendor/` | openpyxl y et_xmlfile (MIT), incluidas para armar el Excel sin instalar nada. |
| `ia/` | Instrucciones para que cualquier IA llene o actualice análisis. |
| `ejemplos/` | Un análisis de ejemplo. |
| `docs/` | La página de descarga y los instaladores: `install.ps1` (Windows) e `install.sh` (Mac y Linux). |
| `tests/` | Las pruebas. |
| `empaquetar.py` | Arma `dist/meisterwerk.zip`, el paquete que baja el instalador. |

## Pruebas

Desde `tests/`, cada archivo se corre solo (no necesitan internet; con `MW_SIN_RED=1` se saltan las pocas que sí):

```
python -I test_mw.py
python -I test_inicio.py
python -I test_impuestos.py
python -I test_precios.py
python -I test_vivo.py
python -I test_excel.py
python -I test_mac.py
```

## Estado

Versión 1.5. Funciona en Windows y en Mac:

- **Cuantitativo:** estados financieros, 9 áreas de análisis, valuación DCF con 3 escenarios y precios en vivo.
- **Tesis** (en cada empresa): mitad evidencia y mitad escritura, con la evidencia en el tiempo (documentos, noticias, directivos y tus números cruzados en una gráfica), buscador para todo, citas textuales y los 14 pasos de tu método.
- **Mapa** (lo primero que ves): todas tus empresas de un vistazo, coloreadas por qué tan lejos está el precio de tu valuación o por cómo se mueve el mercado. Panel fijo con Vista y Filtros, y dos formas más de ver lo mismo: Escalera y Tabla.
- **Buscador** (Ctrl K): abre, compra o agrega una empresa, o te lleva a impuestos, documentos o tu perfil.
- **Archivero:** tus análisis por carpetas, con su avance y sus acciones (abrir, comprar, Excel, mover, compartir, duplicar).
- **Perfiles:** varios en la misma instalación, cada uno con sus empresas y su dinero; se comparten o actualizan pasando un archivo.
- **Perfil:** todo lo que no es análisis. Cuentas por broker con sus comisiones y efectivo, impuestos estimados por cuenta (México, EE. UU. o España), documentos con vencimientos y guía, y rendimiento.
- **Excel:** cada análisis en un libro con el mismo diseño.
- Screener de terminal y conector para IA.

Primera versión de las secciones nuevas: probadas con pruebas automáticas y en navegador, todavía con poco uso real. Las empresas que no reportan a la SEC aún no tienen reportes automáticos.

Los impuestos son un estimado para organizarte; no sustituyen a un contador. Los precios vienen de fuentes públicas gratuitas y pueden llevar retraso. Meisterwerk no envía nada a brokers ni a autoridades fiscales.
