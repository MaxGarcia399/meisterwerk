// Paridad del motor de cotización: saca de la app (un Meisterwerk.html con el parche v17) el mismo cálculo que
// hace valuacion.py, para compararlos. Lo usa test_precios.py; no necesita red ni navegador.
// Uso: node paridad_precios.cjs <Meisterwerk.html> <carpeta de análisis> <salida.json> [precio de hoy]
const fs = require('fs'), path = require('path'), vm = require('vm');
const [html, dir, salida, precioHoy] = process.argv.slice(2);
const h = fs.readFileSync(html, 'utf8');
const ctx = { console }; ctx.window = ctx; ctx.globalThis = ctx; vm.createContext(ctx);
for (const m of h.matchAll(/<script>([\s\S]*?)<\/script>/g)) {
  if (!/root\.MWMercado=api|root\.MW = api/.test(m[1])) continue; // solo el motor (cotización + cálculo), no la interfaz
  const hasta = m[1].indexOf('Meisterwerk · gráficas SVG');
  vm.runInContext(m[1], ctx);
  if (hasta >= 0) break;
}
const MW = ctx.MW, MP = ctx.MWMercado;
if (!MW || !MP || !MP.anual) { console.error('La app no trae el motor v17'); process.exit(3); }
const SUP = { g10: 0.08, g5: 0.1, dr: 0.12, tm: 15, mos: 0.2, dy: 0, bb: 0, nm: 0.1 };
const SEL = { escenario: 'Normal', inicial: 'Free Cash Flow', metodo: 'Cash Flow', periodo: 5, tipo: 'Shares', meses: 12, per1: '3 years', per2: '3 years', per3: '3 years', mAnio: '', mBase: 'Revenue', mItems: ['Gross profit', 'Operating income', 'Net income', 'Free Cash Flow'] };
const out = {};
(function rec(d) {
  for (const f of fs.readdirSync(d)) {
    const p = path.join(d, f);
    if (f.startsWith('.')) continue;
    if (fs.statSync(p).isDirectory()) { rec(p); continue; }
    if (!f.endsWith('.mwk.json')) continue;
    const e = JSON.parse(fs.readFileSync(p, 'utf8'));
    e.supuestos = e.supuestos || {}; for (const k of MW.ESCENARIOS) e.supuestos[k] = Object.assign({}, SUP, e.supuestos[k] || {});
    e.sel = Object.assign({}, SEL, e.sel || {}); e.anios = (e.anios || []).map(String).sort();
    e.estados = e.estados || { is: [], bs: [], cf: [] }; e.mapeo = e.mapeo || {}; e.calif = e.calif || {};
    for (const a of MW.AREAS) e.calif[a] = Object.assign({ hist: null, ind: null }, e.calif[a] || {});
    try {
      const c = MP.contexto(e), vivo = precioHoy ? { ticker: c.ticker, moneda: c.moneda, p: +precioHoy } : null;
      const R = MW.calcular(e, { cotizacionViva: vivo });
      const esc = {}; for (const k of MW.ESCENARIOS) { const m = R.V.escenarios[k].metodos; esc[k] = Object.fromEntries(Object.entries(m).map(([n, v]) => [n, [v.iv5, v.iv10]])); }
      const { clave, ...limpio } = c;
      const A = R.R.mercadoA, mercado = {}; for (const k of MP.SERIES.concat(['acciones', 'ajuste', 'lab'])) mercado[k] = A[k];
      out[e.id] = { ctx: limpio, iv: R.V.iv, sm: R.V.sm, esc, precio: R.D.precio, origen: R.opt.mercado.origen, aviso: R.opt.mercado.aviso, mercado, mes: A.mes, falta: A.falta };
    } catch (err) { out[e.id] = { error: String(err && err.stack || err).slice(0, 400) }; }
  }
})(dir);
fs.writeFileSync(salida, JSON.stringify(out));
console.log(Object.keys(out).length, 'análisis');
