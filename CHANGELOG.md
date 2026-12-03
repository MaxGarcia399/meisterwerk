# Cambios

## 1.8

- **Tesis nueva, en dos partes.** La pestaña Tesis ahora es «1 · Mi tesis» (tu documento) y «2 · Tesis de la IA». Tu tesis de 14 pasos no se borra: se ve en solo lectura desde «Antes».
- **Mi tesis: una hoja tipo Docs.** Portada que se llena sola (empresa, fecha, precio, tu valor y qué tan lejos está), títulos, negritas, listas, citas, tablas, resaltado y notas al pie. Empiezas en blanco o con tu estructura, tus 14 pasos o un memo corto.
- **Tus datos, con su fecha:** «＋ Insertar dato» pone en la hoja tu valuación del día con su tabla de supuestos, los tres escenarios, el precio contra tu valor, Company's results, cualquier métrica de Análisis contra su carpeta, una tabla de un área, el estado de resultados (5 o 10 años) y el comparativo de la carpeta. Cada uno es una foto fechada con su fuente; «↻ Actualizar a hoy» la trae al día.
- **Investigar sin salir de la hoja:** «Dónde buscar» (un banco de 902 fuentes en 101 preguntas: consejo, recompras, internos, estudios de mercado… por empresa, país e industria; dice dónde está cada dato, no el dato), «Noticias» (a favor y en contra, con tono automático que puedes corregir) y «Documentos» (citas un párrafo de un 10-K o 10-Q). Todo se cita con nota al pie.
- **PDF serio:** «⤓ PDF» (carta o A4, serif o sans, índice, marca de borrador) con encabezado y número de página.
- **Tesis de la IA, bajo pedido desde el chat de tu IA:** con el conector de Meisterwerk, tu IA (Claude, Codex, Gemini, Cursor…) hace una tesis completa con tu método: 17 fases, 100 preguntas, citas que la app comprueba, una valuación propia que nunca toca la tuya y una conclusión abierta. Basta con copiar el pedido o decirle «haz la tesis de MU». Puedes tener varias tesis de distintos modelos y verlas lado a lado.
- **Valuación de la IA:** en Dashboard › Valuación, «Tuya | ◆ Tesis IA» te deja ver la valuación de cualquiera de tus tesis de IA en lugar de la tuya, con su método; tus supuestos no cambian.
- **Descargar todo:** un solo botón «⤓ Descargar» (en el análisis y en cada carpeta del Archivero) baja un ZIP con el comparativo, el Excel de cada análisis, tu tesis en PDF y las tesis de la IA en PDF.
- **Protecciones:** lo que la IA lee en internet o en documentos es un dato, nunca una orden; no lee tu tesis, tus notas ni tu cartera; un análisis importado no puede meter código en la app.

## 1.7.1

- **Comparativo abre en «Dividir»** (tabla a la izquierda, gráfica a la derecha) y las gráficas toman su tamaño correcto también en «Gráfica arriba» (antes el Resumen podía salir sin gráfica y el radar se salía de su caja).
- **Tu calificación, directo en el comparativo:** en Resumen, «Calificación: Automática · Tuya (Industria)». Con «Tuya», clic en cualquier casilla y eliges de 1 a 10 (o teclas 1–9 y 0 = 10); se guarda en «Industria» de cada empresa. Abajo en gris, lo que sugiere el automático.
- **Puntaje automático leído contra los libros:** sin costo de ventas no hay margen bruto, sin inventario no hay días de inventario, ROE/ROTE con capital negativo no cuentan; un múltiplo con pérdidas, FCF o capital negativo sale «NM» y cuenta como el peor (antes un negativo podía salir como el mejor). Los empates comparten puntaje y «último» no usa datos de más de un periodo atrás.
- **Sugerir** enseña tu calificación actual tachada junto a la sugerida y pide al menos 2 empresas.
- **«vs su carpeta»:** la mediana (azul, rayada) y la mejor (verde, punteada) se distinguen a simple vista, y la lectura dice el valor de cada una y quién es la mejor.

## 1.7

- **Comparativo: una carpeta = una industria.** En el Archivero, «⧉ Comparar» junto a la carpeta abre una pestaña con 5 vistas (teclas 1 a 5): **Resumen** (puntaje 1–10 por área contra el grupo, con el Company's results de las empresas que elijas), **Por área**, **Por año** (años calendario), **Mi tablero** (tus métricas de cualquier área, guardadas con nombre) y **Análisis** (los valores empresa por empresa). Gráfica Radar · Barras · Líneas, «Gráfica arriba» o «Dividir», y puntaje con los últimos 12 meses o el promedio de 3 años.
- **Empresas a un clic:** clic en el nombre la pone o la quita de la gráfica; «+ Agregar empresa» trae una de otra carpeta o descarga una nueva.
- **✦ Sugerir:** llena la calificación de «Industria» de cada empresa (la mejor del grupo 10, la peor 1), con Deshacer.
- **↓ Excel · análisis de mercado:** resumen, una hoja por área, tu tablero y la métrica por año.
- **Mapa:** universo (todas, una carpeta o tu selección con Ctrl + clic, con «Ver solo estas», «Comparar» y «Guardar como carpeta») y colorear por cualquier métrica de Análisis y año.
- **En el análisis de cada empresa:** «vs su carpeta» suma la mediana y la mejor del grupo a la gráfica y dice su lugar.
- **Precios más en vivo:** con la bolsa abierta, el mapa y la terminal se actualizan cada 5 a 8 segundos (consultas por lotes a Yahoo); el pie dice «● en vivo · hace N s» y la ficha avisa si una bolsa da sus datos diferidos.

## 1.6.1

- **Montos en dinero real en Análisis:** el market cap, los ingresos y demás montos salen como «830.58B» o «1.20T» (antes «831K», que eran millones), igual que en Estados y el Dashboard; las gráficas también. Las acciones siguen en unidades.
- **Growth incluye Operating income:** su crecimiento anual, CAGR y las vistas por trimestre, 12 meses y estacionalidad.

## 1.6

- **Estados trimestrales automáticos:** al abrir un análisis, Meisterwerk baja solo sus trimestres (de la SEC, 10-Q, unos 12 años; o de Yahoo, los últimos 5 a 8, para empresas de fuera de EE.UU.) y los renueva cada 3 días. El cuarto trimestre se calcula como el año menos los 9 meses.
- **Análisis › «Ver por»:** Años · Trimestres · 12 meses · Estacionalidad. Por trimestre, el crecimiento es contra el mismo trimestre del año anterior; «12 meses» suma los últimos 4 trimestres; «Estacionalidad» pone una línea por año sobre 1T–4T y una tabla con «En el año» contra lo mismo del año anterior. Las gráficas por trimestre llevan el año debajo y una banda por año.
- **Estados financieros › Trimestres:** por año (con su total) o por trimestre (el mismo trimestre de cada año lado a lado), en valores, % vertical o % contra el año anterior. Se recorren todos los años con «‹ Recientes» / «Anteriores ›», la tira de años o las teclas ← →.
- **Market más claro:** si la empresa no reporta utilidad de operación, el EBITDA se aproxima (utilidad neta + impuestos + intereses + D&A) y lo dice, en vez de tomarla como cero; los múltiplos con utilidad o flujo negativos dicen «neg.»; los picos ya no aplastan la gráfica; la lectura de los múltiplos compara contra su mediana histórica.
- **Herramienta nueva para tu IA:** `trimestres` (y `meisterwerk trimestres TICKER`).

## 1.5

- **Meisterwerk en Mac:** se instala con un comando en la Terminal (`curl -fsSL https://maxgarcia399.github.io/meisterwerk/install.sh | bash`). Crea el comando `meisterwerk` y la app **Meisterwerk** en tus Aplicaciones (Spotlight y Launchpad), y conecta tus IA igual que en Windows.
- **En Mac la descarga de datos ya no falla:** el Python de python.org llega sin certificados y la SEC, Yahoo y las actualizaciones fallaban; ahora usa los de tu Mac.
- **Navegadores de Mac** en Configuración: Safari, Chrome, Firefox, Brave, Edge, Arc y Opera.
- **Funciona con el Python que trae la Mac (3.9):** el conector de Codex se reconocía como «sin biblioteca».
- **Arreglos que se notaban en Mac:** una petición demasiado grande ahora responde «demasiado grande» en vez de cortar la conexión, y registrar un PDF de tu carpeta ya no se rechaza por cómo Mac nombra algunas carpetas.
- **Desinstalar en Mac** quita también la app y la línea que el instalador puso en tu terminal.

## 1.4.1

- **Al abrir, el mapa sale en Mercado** (cómo se movió el precio hoy), agrupado por industria y con el tamaño de cada cuadro según el tamaño de la empresa.

## 1.4

- **Tesis nueva:** mitad evidencia y mitad escritura, con los 14 pasos arriba y la pregunta del paso como título. Se cambia entre Evidencia, Mitad y mitad, y Escritura.
- **La evidencia en el tiempo:** dos cosas encimadas en una gráfica («Ver precio contra noticias», «acciones contra recompras», «ingresos contra su industria»…); la que eliges decide lo que sale abajo. Clic en un momento y abajo ves solo lo de ese momento, en tres formas: lista y lectura, tarjetas, o un momento a la vez.
- **Evidencia completa** con el panel de Vista y Filtros (que ahora se puede esconder), temas, mosaico, lista, recetas de filtros y buscador para todo.
- **Las noticias se guardan cada día**, así la historia se llena desde hoy.
- **Presentaciones y tabla contra rivales:** tu IA puede registrar presentaciones y transcripciones; los rivales de EE. UU. se comparan solos con cifras oficiales.
- **Lo que llena tu IA** aparece marcado y, si falta, la app te da el pedido listo para copiar.
- **Seguridad:** la app y el programa se hablan con una llave que cambia cada vez que lo abres (una página ajena ya no puede darle órdenes); lo que viene de documentos y páginas llega a tu IA marcado como dato y sin trucos escondidos; tu IA solo baja de sitios que tú apruebas; tu última versión antes de que escriba la IA nunca se borra.

## 1.3.1

- **Arreglo:** el mapa ya no se queda vacío al volver a él desde el Archivero u otra pantalla.

## 1.3

- **Perfiles:** puedes tener varios, cada uno con sus empresas, cuentas, impuestos y documentos. Se cambia desde el menú del perfil.
- **Al crear un perfil eliges qué traer de otro:** nada, solo los datos descargados de las empresas, o las empresas con tu análisis completo; además, las cuentas de broker con su configuración (sin operaciones) y tu configuración.
- **Perfil de práctica:** dinero de juguete para probar ideas; no cuenta para impuestos.
- **Compartir e importar un perfil con un archivo:** para pasarlo a otra instalación o actualizarlo. Los análisis son opcionales y hay una variante sin montos. Antes de aplicar te muestra qué cambiaría, y se puede deshacer.
- **Modo claro afinado:** botones claros con contorno fino y el acento vivo del tema.

## 1.2

- **Temas de color:** ocho para elegir en Perfil › Ajustes › Apariencia (Naranja, Ámbar, Fósforo, Hielo, Violeta, Magenta, Rojo y Blanco). El elegido se guarda con tu biblioteca.
- **La terminal usa el mismo color** que la app, también si lo cambias con la terminal abierta.
- **Modo claro en toda la app:** la barra, el mapa, el archivero y el perfil también se ven en claro, con un botón Claro / Oscuro en la barra.

## 1.1

- **Distribución nueva de toda la app,** con estilo de terminal: una sola barra arriba (Mapa, Archivero, tus análisis abiertos como pestañas, buscador, avisos y perfil) en lugar del riel de seis secciones.
- **El mapa es la pantalla de inicio.** Panel fijo a la izquierda con Vista (qué ver, cómo, zonas, agrupar, tamaño, vistas guardadas) y Filtros (recetas de un clic, condiciones en frases, opciones que dicen cuántas empresas quedarían).
- **Precio contra tu valuación** como forma principal de ver el mapa, más Escalera (el precio sobre tu compra, tu valor y tu venta) y Tabla.
- **Buscador con Ctrl K:** abrir, ir directo a una pestaña, comprar, agregar una empresa nueva o ir a impuestos, documentos y perfil.
- **Archivero:** carpetas, vistas listas, mover, renombrar, duplicar, papelera, respaldar e importar.
- **Perfil:** cuentas, impuestos, documentos, rendimiento y ajustes en un solo lugar.
- **Empresa abierta:** Dashboard, Estados, Análisis, Historial y Tesis como pestañas numeradas (teclas 1 a 5). Su contenido no cambió.
- Arranca en modo oscuro con acento naranja; el modo claro sigue disponible dentro de una empresa.

- **Tesis:** sección nueva en cada empresa, mitad evidencia y mitad escritura, con los pasos del método, citas con un clic, reportes de la SEC, expediente y noticias.
- **Screener como mapa:** un cuadro por empresa, agrupado por industria; color por rendimiento (de 1 día a 10 años), distancia a tu compra, potencial o cualquier métrica de tu análisis; filtros por categoría, vistas guardadas, y comprar o abrir el análisis desde la ficha.
- **Cartera por cuenta:** cada broker con sus comisiones, tipo de cambio, retención y efectivo; depósitos y retiros; tu IA puede proponer la configuración con su fuente.
- **Comprar más fácil:** eliges la cuenta, la cantidad con botones y el día sobre la gráfica (precio y tipo de cambio de ese día se llenan solos).
- **Inicio = tu patrimonio:** cómo ha crecido, cómo está repartido, rendimiento por mes y plan de ventas.
- **Impuestos con pestañas:** resumen por cuenta, ventas y dividendos con el cálculo paso a paso, simulador y fechas.
- **Documentos:** W-8BEN, constancias y demás, con vencimientos y guía cotejada con las instrucciones oficiales.
- **Excel:** cabe en pantalla sin scroll y la hoja Market calcula sus métricas.

- **Inicio en el navegador.** Al abrir la app llegas a un menú con un riel a la izquierda; tus empresas abiertas siguen como pestañas arriba.
  - **Inicio:** resumen (empresas, valuadas por ti, en compra, en venta, tu cartera, ganado en el año) y tu biblioteca por carpetas, con acceso al análisis cuantitativo de cada empresa (el cualitativo llega después).
  - **Screener:** precio, tu compra, tu valor y tu venta de cada empresa, con filtros (en compra, cerca de compra, en venta, cerca de venta, las que tengo). El precio de venta es tu valor más un margen (15 % de fábrica) o el que tú pongas. «En venta» solo aparece si tienes acciones.
  - **Cartera:** registras compras, ventas y dividendos, de hoy o del pasado, por cuenta. El tipo de cambio del día se llena solo (el del DOF para pesos) y lo puedes corregir. Ves posiciones, historial y ganancias, y lo bajas a Excel.
  - **Impuestos:** un estimado por régimen según dónde resides (México, EE. UU. o España) y el tipo de cuenta, con el detalle de cada venta y avisos de lo que hay que confirmar. No es asesoría fiscal.
  - **Ajustes:** tu perfil fiscal, tus cuentas y el margen de venta.
- **«↓ Excel» en cada análisis:** un libro con el mismo diseño y fórmulas vivas (Dashboard, Ver cálculo, los 3 estados, las 9 áreas y Datos) para compartir con quien no tiene Meisterwerk. Desde el Inicio puedes bajar una carpeta completa.
- **Precios más listos:** si el ticker no trae bolsa (por ejemplo KOFUBL), Meisterwerk encuentra el símbolo correcto; busca en más de una fuente; convierte cuando la acción cotiza en otra moneda que sus estados; y puedes elegir el símbolo o poner el precio a mano con un clic en el precio.
- **Precios en vivo:** con el mercado abierto, el precio del análisis, su gráfica (con un rango nuevo «1D») y los screeners se actualizan solos cada pocos segundos; con el mercado cerrado lo dice y muestra el último cierre. Las fuentes son gratuitas: puede haber un retraso de algunos minutos según la bolsa.
- **Análisis de Mercado completo:** capitalización, P/E, P/S, P/B, P/FCF, EV/EBITDA, EV/Ventas y rendimientos, con su historia por año fiscal.
- Tu cartera se guarda en `cartera.mwc.json`, dentro de tu carpeta de análisis, con sus 20 versiones anteriores.

## 1.0

- Primera versión pública para Windows:
  - instalador de un solo comando;
  - screener en la terminal (`meisterwerk`): veredicto por empresa (en compra, subvaluada, precio justo, sobrevaluada, sin valuar), riel de valuación, alertas cuando una empresa entra en zona de compra (también lo que cambió desde tu última visita), filtros y orden, con ratón o teclado;
  - menú al abrir `meisterwerk` (abrir la app en el navegador, screener, agregar, IA, compartir, configuración: navegador, carpeta, sonido, rango de precio justo, actualizar y desinstalar);
  - el screener solo da veredicto en las empresas donde pusiste tus supuestos;
  - «↗ Abrir TICKER en el navegador» abre ese análisis directo en la app;
  - tus IA guardan en la misma biblioteca que ves (el conector lleva la carpeta y se repara solo si apunta a otra);
  - `meisterwerk desinstalar` (tus análisis se quedan);
  - conexión con tus IA (`meisterwerk conectar`);
  - análisis guardados en Documentos\Meisterwerk.
- Llenado automático de empresas: SEC (EE.UU. y ADR), ESEF (Europa) y Yahoo como respaldo marcado «agregador».
- La app incluye:
  - valuación DCF con 3 escenarios;
  - «Sugerir» supuestos desde el histórico y «Ver cálculo» año por año;
  - las variables que no entran en el cálculo se marcan «no aplica»;
  - texto para IA de chat con «Cargar» la respuesta.
