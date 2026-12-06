// RUFFS: hoja de cálculo del editor de Office.
//
// * Cuadrícula virtual: solo se dibujan las filas visibles (miles de filas
//   sin trabar la página).
// * Fórmulas: SUMA/SUM, PROMEDIO/AVERAGE, MIN, MAX, CONTAR/COUNT, CONTARA,
//   REDONDEAR/ROUND, ABS, SI/IF, Y/AND, O/OR, CONCATENAR, LARGO, MAYUSC,
//   MINUSC, HOY, referencias (A1, $B$2) y rangos (A1:C9) — se calculan aquí
//   para mostrarlas; Excel las vuelve a calcular al abrir el archivo.
// * Formatos de número (moneda, porcentaje, fecha, miles) como en Excel.
// * Gráficos (columnas, barras, líneas, torta) dibujados sobre la hoja.
// * Editar: escribir o doble clic, Enter / Tab, Supr, Ctrl+Z. Los cambios se
//   guardan solos en el archivo.

const ROW_H = 22;
const HEAD_H = 23;
const RH_W = 46;
const DEF_W = 72;
const BUFFER = 12;
const PALETTE = ['#4472C4', '#ED7D31', '#A5A5A5', '#FFC000', '#5B9BD5', '#70AD47', '#264478', '#9E480E'];

// ── Direcciones ───────────────────────────────────────────────────────────────
export function colName(n) { let s = ''; while (n > 0) { const m = (n - 1) % 26; s = String.fromCharCode(65 + m) + s; n = Math.floor((n - 1) / 26); } return s; }
export function colNum(s) { let n = 0; for (const ch of s.toUpperCase()) n = n * 26 + (ch.charCodeAt(0) - 64); return n; }
export function parseAddr(a) { const m = /^\$?([A-Za-z]{1,3})\$?(\d+)$/.exec(String(a).trim()); return m ? { c: colNum(m[1]), r: +m[2] } : null; }
const addr = (c, r) => colName(c) + r;

// ── Números ───────────────────────────────────────────────────────────────────
export function parseNumber(s) {
  if (typeof s === 'number') return s;
  let t = String(s || '').trim();
  if (!t || !/^[\s$€%()\-+\d.,]+$/.test(t) || !/\d/.test(t)) return null;
  const neg = /^\(.*\)$/.test(t) || /^-/.test(t.replace(/[\s$€]/g, ''));
  const pct = t.includes('%');
  t = t.replace(/[^\d.,]/g, '');
  if (t.includes(',') && t.includes('.')) {
    const dec = t.lastIndexOf(',') > t.lastIndexOf('.') ? ',' : '.';
    t = t.split(dec === ',' ? '.' : ',').join('').replace(dec, '.');
  } else if (t.includes(',') || t.includes('.')) {
    const sep = t.includes(',') ? ',' : '.';
    const parts = t.split(sep);
    if (parts.length > 2 || (parts.length === 2 && parts[1].length === 3 && parts[0] !== '0' && parts[0] !== '')) t = parts.join('');
    else t = parts.join('.');
  }
  let n = parseFloat(t);
  if (Number.isNaN(n)) return null;
  if (neg) n = -n;
  return pct ? n / 100 : n;
}

const _nf = new Map();
function nfmt(decimals) {
  if (!_nf.has(decimals)) _nf.set(decimals, new Intl.NumberFormat('es-CL', { minimumFractionDigits: decimals, maximumFractionDigits: decimals }));
  return _nf.get(decimals);
}

/** Texto a mostrar según el formato de número de Excel. */
export function formatValue(v, nf, isDate) {
  if (v == null || v === '') return '';
  if (typeof v === 'string' && v.startsWith('#')) return v;
  if (isDate || (nf && /d+[\/\-.]m+|y{2,4}/i.test(nf) && typeof v === 'string')) {
    const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(v));
    return m ? `${m[3]}/${m[2]}/${m[1]}` : String(v);
  }
  if (typeof v === 'boolean') return v ? 'VERDADERO' : 'FALSO';
  if (typeof v !== 'number') return String(v);
  if (!nf || nf === 'General') {
    const r = parseFloat(v.toPrecision(15));          // como Excel: 15 cifras
    if (Number.isInteger(r)) return String(r);
    return String(parseFloat(r.toPrecision(11))).replace('.', ',');
  }
  const section = nf.split(';')[0];
  const dm = /0\.(0+)/.exec(section);
  const decimals = dm ? dm[1].length : 0;
  if (section.includes('%')) return nfmt(decimals).format(v * 100) + '%';
  const sym = (/"([^"]+)"/.exec(section) || [])[1] || (section.includes('$') ? '$' : '');
  const body = section.includes('#,##') || sym ? nfmt(decimals).format(Math.abs(v)) : Math.abs(v).toFixed(decimals).replace('.', ',');
  return (v < 0 ? '-' : '') + sym + body;
}

// ── Fórmulas ──────────────────────────────────────────────────────────────────
class FErr extends Error { constructor(code) { super(code); this.code = code; } }

function tokenize(src) {
  const toks = [];
  let i = 0;
  const s = src;
  while (i < s.length) {
    const ch = s[i];
    if (/\s/.test(ch)) { i++; continue; }
    if (ch === '"') {
      let j = i + 1; let out = '';
      while (j < s.length && !(s[j] === '"' && s[j + 1] !== '"')) { if (s[j] === '"') j++; out += s[j]; j++; }
      toks.push({ t: 'str', v: out }); i = j + 1; continue;
    }
    const num = /^\d+(?:[.,]\d+)?(?:[eE][+-]?\d+)?/.exec(s.slice(i));
    if (num && !/^[A-Za-z]/.test(s.slice(i))) { toks.push({ t: 'num', v: parseFloat(num[0].replace(',', '.')) }); i += num[0].length; continue; }
    const ref = /^\$?[A-Za-z]{1,3}\$?\d+(?::\$?[A-Za-z]{1,3}\$?\d+)?/.exec(s.slice(i));
    if (ref && !/^[A-Za-z]+\s*\(/.test(s.slice(i))) {
      const after = s[i + ref[0].length];
      if (!after || !/[A-Za-z_.]/.test(after)) { toks.push({ t: 'ref', v: ref[0].replace(/\$/g, '').toUpperCase() }); i += ref[0].length; continue; }
    }
    const fn = /^[A-Za-zÁÉÍÓÚÑáéíóúñ_][A-Za-z0-9ÁÉÍÓÚÑáéíóúñ_.]*/.exec(s.slice(i));
    if (fn) { toks.push({ t: 'id', v: fn[0].toUpperCase() }); i += fn[0].length; continue; }
    const op = /^(<=|>=|<>|[-+*/^&=<>(),;%:])/.exec(s.slice(i));
    if (op) { toks.push({ t: 'op', v: op[0] === ';' ? ',' : op[0] }); i += op[0].length; continue; }
    throw new FErr('#NOMBRE?');
  }
  return toks;
}

const FN_ALIASES = {
  SUMA: 'SUM', PROMEDIO: 'AVERAGE', CONTAR: 'COUNT', CONTARA: 'COUNTA', REDONDEAR: 'ROUND',
  SI: 'IF', Y: 'AND', O: 'OR', CONCATENAR: 'CONCAT', CONCATENATE: 'CONCAT', LARGO: 'LEN',
  MAYUSC: 'UPPER', MINUSC: 'LOWER', HOY: 'TODAY', ENTERO: 'INT', 'SUMAR.SI': 'SUMIF', PRODUCTO: 'PRODUCT',
};

function flat(args) {
  const out = [];
  for (const a of args) Array.isArray(a) ? out.push(...a.flat(Infinity)) : out.push(a);
  return out;
}
const nums = (args) => flat(args).filter(x => typeof x === 'number');
const toNum = (x) => {
  if (typeof x === 'number') return x;
  if (typeof x === 'boolean') return x ? 1 : 0;
  if (x == null || x === '') return 0;
  const n = parseNumber(x);
  if (n == null) throw new FErr('#¡VALOR!');
  return n;
};

function callFn(name, args) {
  const f = FN_ALIASES[name] || name;
  switch (f) {
    case 'SUM': return nums(args).reduce((a, b) => a + b, 0);
    case 'PRODUCT': return nums(args).reduce((a, b) => a * b, 1);
    case 'AVERAGE': { const n = nums(args); if (!n.length) throw new FErr('#¡DIV/0!'); return n.reduce((a, b) => a + b, 0) / n.length; }
    case 'MIN': { const n = nums(args); return n.length ? Math.min(...n) : 0; }
    case 'MAX': { const n = nums(args); return n.length ? Math.max(...n) : 0; }
    case 'COUNT': return nums(args).length;
    case 'COUNTA': return flat(args).filter(x => x !== null && x !== '' && x !== undefined).length;
    case 'ROUND': { const p = Math.pow(10, toNum(args[1] ?? 0)); return Math.round(toNum(args[0]) * p) / p; }
    case 'INT': return Math.floor(toNum(args[0]));
    case 'ABS': return Math.abs(toNum(args[0]));
    case 'IF': return (args[0] && args[0] !== 0) ? (args[1] ?? true) : (args[2] ?? false);
    case 'AND': return flat(args).every(Boolean);
    case 'OR': return flat(args).some(Boolean);
    case 'CONCAT': return flat(args).map(x => x == null ? '' : String(x)).join('');
    case 'LEN': return String(args[0] ?? '').length;
    case 'UPPER': return String(args[0] ?? '').toUpperCase();
    case 'LOWER': return String(args[0] ?? '').toLowerCase();
    case 'TODAY': { const d = new Date(); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`; }
    case 'SUMIF': {
      const range = flat([args[0]]); const crit = args[1]; const sum = args[2] !== undefined ? flat([args[2]]) : range;
      const m = /^(<=|>=|<>|<|>|=)?(.*)$/.exec(String(crit)); const op = m[1] || '='; const cv = parseNumber(m[2]) ?? m[2];
      let total = 0;
      range.forEach((v, i) => {
        const ok = { '=': v == cv, '<>': v != cv, '<': v < cv, '>': v > cv, '<=': v <= cv, '>=': v >= cv }[op]; // eslint-disable-line eqeqeq
        if (ok && typeof sum[i] === 'number') total += sum[i];
      });
      return total;
    }
    default: throw new FErr('#¿NOMBRE?');
  }
}

/** Evalúa «=…» con getCell(addr) → valor y getRange(a, b) → matriz. */
export function evaluate(formula, getCell, getRange) {
  const toks = tokenize(formula.replace(/^=/, ''));
  let p = 0;
  const peek = () => toks[p];
  const take = (v) => { const t = toks[p]; if (v && (!t || t.v !== v)) throw new FErr('#¡VALOR!'); p++; return t; };
  function primary() {
    const t = take();
    if (!t) throw new FErr('#¡VALOR!');
    if (t.t === 'num' || t.t === 'str') return t.v;
    if (t.t === 'ref') { if (t.v.includes(':')) { const [a, b] = t.v.split(':'); return getRange(a, b); } return getCell(t.v); }
    if (t.t === 'id') {
      if (t.v === 'TRUE' || t.v === 'VERDADERO') return true;
      if (t.v === 'FALSE' || t.v === 'FALSO') return false;
      take('(');
      const args = [];
      if (peek() && peek().v !== ')') { args.push(comparison()); while (peek() && peek().v === ',') { p++; args.push(comparison()); } }
      take(')');
      return callFn(t.v, args);
    }
    if (t.v === '(') { const v = comparison(); take(')'); return v; }
    if (t.v === '-') return -toNum(unaryOperand());
    if (t.v === '+') return toNum(unaryOperand());
    throw new FErr('#¡VALOR!');
  }
  function unaryOperand() { return power(); }
  function postfix() { let v = primary(); while (peek() && peek().v === '%') { p++; v = toNum(v) / 100; } return v; }
  function power() { let v = postfix(); while (peek() && peek().v === '^') { p++; v = Math.pow(toNum(v), toNum(postfix())); } return v; }
  function mult() {
    let v = power();
    while (peek() && (peek().v === '*' || peek().v === '/')) {
      const op = take().v; const r = toNum(power());
      if (op === '/') { if (r === 0) throw new FErr('#¡DIV/0!'); v = toNum(v) / r; } else v = toNum(v) * r;
    }
    return v;
  }
  function add() { let v = mult(); while (peek() && (peek().v === '+' || peek().v === '-')) { const op = take().v; const r = toNum(mult()); v = op === '+' ? toNum(v) + r : toNum(v) - r; } return v; }
  function concat() { let v = add(); while (peek() && peek().v === '&') { p++; v = String(v ?? '') + String(add() ?? ''); } return v; }
  function comparison() {
    let v = concat();
    while (peek() && ['=', '<>', '<', '>', '<=', '>='].includes(peek().v)) {
      const op = take().v; const r = concat();
      const a = typeof v === 'number' || typeof r === 'number' ? toNum(v) : String(v ?? '').toLowerCase();
      const b = typeof v === 'number' || typeof r === 'number' ? toNum(r) : String(r ?? '').toLowerCase();
      v = { '=': a === b, '<>': a !== b, '<': a < b, '>': a > b, '<=': a <= b, '>=': a >= b }[op];
    }
    return v;
  }
  const v = comparison();
  if (p < toks.length) throw new FErr('#¡VALOR!');
  return Array.isArray(v) ? (v[0] && v[0][0]) : v;
}

// ── Gráficos (SVG) ────────────────────────────────────────────────────────────
function niceStep(v) { if (v <= 0) return 1; const p = Math.pow(10, Math.floor(Math.log10(v))); const n = v / p; return (n <= 1 ? 1 : n <= 2 ? 2 : n <= 2.5 ? 2.5 : n <= 5 ? 5 : 10) * p; }
function niceMax(v) { const s = niceStep(Math.max(v, 1e-9) / 4); return Math.ceil(v / s) * s || s; }
function shortNum(v) {
  const a = Math.abs(v);
  if (a >= 1e9) return (v / 1e9).toFixed(1).replace('.0', '') + ' mil M';
  if (a >= 1e6) return String(parseFloat((v / 1e6).toFixed(2))).replace('.', ',') + ' M';
  if (a >= 1e3) return nfmt(0).format(v);
  return String(Math.round(v * 100) / 100).replace('.', ',');
}
const esc = (s) => String(s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));

export function chartSvg(spec, cats, series) {
  const W = 460, H = 270, padL = 58, padR = 14, padT = spec.title ? 34 : 14, padB = 46;
  let out = `<svg viewBox="0 0 ${W} ${H}" xmlns="http://www.w3.org/2000/svg" font-family="Calibri, Segoe UI, sans-serif">`;
  if (spec.title) out += `<text x="${W / 2}" y="22" text-anchor="middle" font-size="15" fill="#404040">${esc(spec.title)}</text>`;
  const n = Math.max(cats.length, ...series.map(s => s.values.length), 0);
  if (!n) return out + `<text x="${W / 2}" y="${H / 2}" text-anchor="middle" font-size="12" fill="#888">Sin datos</text></svg>`;
  if (spec.type === 'pie') {
    const vals = (series[0]?.values || []).map(v => Math.max(0, v || 0));
    const total = vals.reduce((a, b) => a + b, 0) || 1;
    const cx = 150, cy = padT + (H - padT - 10) / 2, r = Math.min(110, (H - padT - 20) / 2);
    let a0 = -Math.PI / 2;
    vals.forEach((v, i) => {
      const a1 = a0 + (v / total) * Math.PI * 2;
      const large = a1 - a0 > Math.PI ? 1 : 0;
      const x0 = cx + r * Math.cos(a0), y0 = cy + r * Math.sin(a0), x1 = cx + r * Math.cos(a1), y1 = cy + r * Math.sin(a1);
      out += vals.length === 1 ? `<circle cx="${cx}" cy="${cy}" r="${r}" fill="${PALETTE[0]}"/>`
        : `<path d="M${cx},${cy} L${x0},${y0} A${r},${r} 0 ${large} 1 ${x1},${y1} Z" fill="${PALETTE[i % PALETTE.length]}" stroke="#fff" stroke-width="1.5"/>`;
      a0 = a1;
    });
    vals.slice(0, 10).forEach((v, i) => {
      const y = padT + 12 + i * 20;
      out += `<rect x="290" y="${y - 9}" width="10" height="10" fill="${PALETTE[i % PALETTE.length]}"/>`;
      out += `<text x="306" y="${y}" font-size="11.5" fill="#404040">${esc(String(cats[i] ?? i + 1).slice(0, 18))} (${Math.round(v / total * 100)}%)</text>`;
    });
    return out + '</svg>';
  }
  const all = series.flatMap(s => s.values.filter(v => typeof v === 'number'));
  const maxV = niceMax(Math.max(0, ...all));
  const minV = Math.min(0, ...all) < 0 ? -niceMax(-Math.min(0, ...all)) : 0;
  const horiz = spec.type === 'bar';
  const plotW = W - padL - padR, plotH = H - padT - padB;
  const span = maxV - minV || 1;
  const ticks = Math.max(1, Math.round(span / niceStep(span / 4)));
  for (let k = 0; k <= ticks; k++) {
    const val = minV + span * k / ticks;
    if (horiz) {
      const x = padL + plotW * k / ticks;
      out += `<line x1="${x}" y1="${padT}" x2="${x}" y2="${padT + plotH}" stroke="#e3e3e3"/><text x="${x}" y="${padT + plotH + 14}" text-anchor="middle" font-size="10.5" fill="#595959">${shortNum(val)}</text>`;
    } else {
      const y = padT + plotH - plotH * k / ticks;
      out += `<line x1="${padL}" y1="${y}" x2="${padL + plotW}" y2="${y}" stroke="#e3e3e3"/><text x="${padL - 6}" y="${y + 4}" text-anchor="end" font-size="10.5" fill="#595959">${shortNum(val)}</text>`;
    }
  }
  const band = (horiz ? plotH : plotW) / n;
  // Fechas «01/12/2026» → «01/12»; se saltan etiquetas que no caben
  cats = cats.map(c => { const s = String(c ?? ''); return /^\d{2}\/\d{2}\/\d{4}$/.test(s) ? s.slice(0, 5) : s; });
  const longest = Math.max(1, ...cats.map(c => Math.min(String(c).length, 10)));
  const step = horiz ? Math.max(1, Math.ceil(n / 14)) : Math.max(1, Math.ceil((longest * 5.6 + 6) / band));
  const pos = (v) => (v - minV) / span;
  if (spec.type === 'line') {
    series.forEach((s, si) => {
      const pts = s.values.map((v, i) => typeof v === 'number' ? `${padL + band * (i + 0.5)},${padT + plotH - pos(v) * plotH}` : null).filter(Boolean);
      out += `<polyline points="${pts.join(' ')}" fill="none" stroke="${PALETTE[si % PALETTE.length]}" stroke-width="2.2"/>`;
      if (n <= 40) pts.forEach(pt => { const [x, y] = pt.split(','); out += `<circle cx="${x}" cy="${y}" r="2.6" fill="${PALETTE[si % PALETTE.length]}"/>`; });
    });
  } else {
    const groupW = band * 0.72, bw = groupW / Math.max(series.length, 1);
    series.forEach((s, si) => {
      s.values.forEach((v, i) => {
        if (typeof v !== 'number') return;
        const p0 = pos(Math.max(minV, 0)), p1 = pos(v);
        if (horiz) {
          const y = padT + band * i + (band - groupW) / 2 + bw * si;
          out += `<rect x="${padL + Math.min(p0, p1) * plotW}" y="${y}" width="${Math.abs(p1 - p0) * plotW}" height="${Math.max(bw - 1, 1)}" fill="${PALETTE[si % PALETTE.length]}"/>`;
        } else {
          const x = padL + band * i + (band - groupW) / 2 + bw * si;
          out += `<rect x="${x}" y="${padT + plotH - Math.max(p0, p1) * plotH}" width="${Math.max(bw - 1, 1)}" height="${Math.abs(p1 - p0) * plotH}" fill="${PALETTE[si % PALETTE.length]}"/>`;
        }
      });
    });
  }
  cats.forEach((c, i) => {
    if (i % step) return;
    const label = esc(String(c ?? '').slice(0, 10));
    if (horiz) out += `<text x="${padL - 6}" y="${padT + band * (i + 0.5) + 4}" text-anchor="end" font-size="10" fill="#595959">${label}</text>`;
    else out += `<text x="${padL + band * (i + 0.5)}" y="${padT + plotH + 14}" text-anchor="middle" font-size="10" fill="#595959">${label}</text>`;
  });
  if (series.length > 1) {
    let x = padL;
    series.forEach((s, si) => {
      out += `<rect x="${x}" y="${H - 14}" width="9" height="9" fill="${PALETTE[si % PALETTE.length]}"/><text x="${x + 13}" y="${H - 6}" font-size="10.5" fill="#404040">${esc(String(s.name).slice(0, 18))}</text>`;
      x += 24 + Math.min(String(s.name).length, 18) * 6;
    });
  }
  out += `<line x1="${padL}" y1="${padT + plotH}" x2="${padL + plotW}" y2="${padT + plotH}" stroke="#bfbfbf"/>`;
  return out + '</svg>';
}

// ── Iconos de la cinta ───────────────────────────────────────────────────────
const I = {
  bold: '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3"><path d="M6 4h7a4 4 0 0 1 0 8H6zM6 12h8a4 4 0 0 1 0 8H6z"/></svg>',
  left: '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M3 6h18M3 12h12M3 18h16"/></svg>',
  center: '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M3 6h18M6 12h12M4 18h16"/></svg>',
  right: '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M3 6h18M9 12h12M5 18h16"/></svg>',
  sortUp: '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M7 4v16M3 8l4-4 4 4"/><text x="13" y="11" font-size="8" fill="currentColor" stroke="none">A</text><text x="13" y="21" font-size="8" fill="currentColor" stroke="none">Z</text></svg>',
  sortDown: '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M7 4v16M3 16l4 4 4-4"/><text x="13" y="11" font-size="8" fill="currentColor" stroke="none">Z</text><text x="13" y="21" font-size="8" fill="currentColor" stroke="none">A</text></svg>',
  column: '<svg width="24" height="24" viewBox="0 0 24 24"><rect x="3" y="11" width="4" height="9" fill="#4472C4"/><rect x="10" y="5" width="4" height="15" fill="#4472C4"/><rect x="17" y="8" width="4" height="12" fill="#4472C4"/></svg>',
  bar: '<svg width="24" height="24" viewBox="0 0 24 24"><rect x="3" y="3" width="10" height="4" fill="#ED7D31"/><rect x="3" y="10" width="17" height="4" fill="#ED7D31"/><rect x="3" y="17" width="13" height="4" fill="#ED7D31"/></svg>',
  line: '<svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="#70AD47" stroke-width="2.4"><path d="M3 18l6-7 4 4 8-10"/></svg>',
  pie: '<svg width="24" height="24" viewBox="0 0 24 24"><path d="M12 3a9 9 0 1 1-9 9h9z" fill="#4472C4"/><path d="M12 3v9H3a9 9 0 0 1 9-9z" fill="#FFC000"/></svg>',
  freeze: '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="3" y="3" width="18" height="18" rx="1"/><path d="M3 9h18M9 3v18"/></svg>',
  trash: '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M3 6h18M8 6V4h8v2M6 6l1 14h10l1-14"/></svg>',
};
const FILLS = ['', '#FFF2CC', '#E2EFDA', '#DDEBF7', '#FCE4D6', '#EDEDED'];

// ── La vista ──────────────────────────────────────────────────────────────────
export async function create(ctx, changed) {
  const { els, api, file } = ctx;
  let model = null;
  let sheetIdx = 0;
  let sel = { c: 1, r: 1, c2: 1, r2: 1 };
  let zoom = 1;
  let editing = null;
  const undo = [];
  const pending = new Map();
  let flushTimer = null;
  let cache = new Map();
  let ribbonTab = 'Inicio';

  const sheet = () => model.sheets[sheetIdx];
  const cellOf = (a) => sheet().cells[a];
  const width = (c) => (sheet().widths[colName(c)] || DEF_W);

  async function fetchModel() {
    const r = await fetch(`${api}/api/office/${file.id}`, { credentials: 'same-origin' });
    if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || ('HTTP ' + r.status));
    return r.json();
  }

  // Valor calculado (fórmulas con caché por versión de la hoja)
  function valueAt(a, stack = new Set()) {
    const cell = cellOf(a);
    if (!cell) return null;
    if (!cell.f) return cell.t === 'd' ? cell.v : cell.v ?? null;
    if (cache.has(a)) return cache.get(a);
    if (stack.has(a)) return '#¡REF!';
    stack.add(a);
    let v;
    try {
      v = evaluate(cell.f, (ref) => {
        const x = valueAt(ref, stack);
        if (typeof x === 'string' && x.startsWith('#')) throw new FErr(x);
        return x;
      }, (ra, rb) => {
        const A = parseAddr(ra), B = parseAddr(rb);
        const out = [];
        for (let r = Math.min(A.r, B.r); r <= Math.max(A.r, B.r); r++) {
          const row = [];
          for (let c = Math.min(A.c, B.c); c <= Math.max(A.c, B.c); c++) row.push(valueAt(addr(c, r), stack));
          out.push(row);
        }
        return out;
      });
    } catch (e) {
      v = e instanceof FErr ? e.code : '#¡ERROR!';
    }
    stack.delete(a);
    cache.set(a, v);
    return v;
  }

  // ── DOM ──
  const scroll = document.createElement('div');
  scroll.className = 'ofc-grid-scroll';
  scroll.tabIndex = 0;
  const table = document.createElement('table');
  table.className = 'ofc-grid';
  const colgroup = document.createElement('colgroup');
  const thead = document.createElement('thead');
  const tbody = document.createElement('tbody');
  table.append(colgroup, thead, tbody);
  const charts = document.createElement('div');
  charts.className = 'ofc-charts';
  scroll.append(table, charts);
  els.body.innerHTML = '';
  els.body.appendChild(scroll);

  const nameBox = document.createElement('input');
  nameBox.className = 'ofc-namebox';
  const fx = document.createElement('span');
  fx.className = 'ofc-fx';
  fx.textContent = 'fx';
  const formula = document.createElement('input');
  formula.className = 'ofc-formula';
  formula.placeholder = 'Escribe un valor o una fórmula (=SUMA(B2:B10))';
  els.fbar.innerHTML = '';
  els.fbar.append(nameBox, fx, formula);

  const statusInfo = document.createElement('span');
  const grow = document.createElement('span');
  grow.className = 'ofc-grow';
  const stats = document.createElement('span');
  const zoomBox = document.createElement('label');
  zoomBox.className = 'ofc-zoom';
  const zoomIn = document.createElement('input');
  zoomIn.type = 'range'; zoomIn.min = '50'; zoomIn.max = '200'; zoomIn.value = '100';
  const zoomTxt = document.createElement('span');
  zoomTxt.textContent = '100%';
  zoomBox.append(zoomIn, zoomTxt);
  els.status.innerHTML = '';
  els.status.append(statusInfo, grow, stats, zoomBox);
  zoomIn.addEventListener('input', () => { zoom = +zoomIn.value / 100; zoomTxt.textContent = zoomIn.value + '%'; table.style.zoom = zoom; charts.style.zoom = zoom; renderRows(); });

  let nRows = 60, nCols = 26;

  function layoutSize() {
    nRows = Math.max(sheet().rows + 30, 60);
    nCols = Math.max(sheet().cols + 6, 26);
    for (const ch of sheet().charts || []) {
      const p = parseAddr(ch.anchor || 'E2');
      if (p) { nCols = Math.max(nCols, p.c + 8); nRows = Math.max(nRows, p.r + 16); }
    }
  }

  function renderHead() {
    colgroup.innerHTML = '';
    const c0 = document.createElement('col');
    c0.style.width = RH_W + 'px';
    colgroup.appendChild(c0);
    let totalW = RH_W;
    for (let c = 1; c <= nCols; c++) {
      const col = document.createElement('col');
      col.style.width = width(c) + 'px';
      totalW += width(c);
      colgroup.appendChild(col);
    }
    table.style.width = totalW + 'px';
    const tr = document.createElement('tr');
    const corner = document.createElement('th');
    corner.className = 'ofc-corner';
    tr.appendChild(corner);
    for (let c = 1; c <= nCols; c++) {
      const th = document.createElement('th');
      th.textContent = colName(c);
      th.dataset.c = c;
      tr.appendChild(th);
    }
    thead.innerHTML = '';
    thead.appendChild(tr);
  }

  function cellHtml(c, r) {
    const a = addr(c, r);
    const cell = cellOf(a);
    const td = document.createElement('td');
    td.dataset.c = c;
    td.dataset.r = r;
    if (!cell) return td;
    const v = valueAt(a);
    const text = formatValue(v, cell.nf, cell.t === 'd');
    td.textContent = text;
    const isNum = typeof v === 'number';
    let cls = cell.al ? cell.al[0] : (isNum || cell.t === 'd' ? 'n' : '');
    if (cell.b) cls += ' b';
    if (cell.i) cls += ' i';
    if (typeof v === 'string' && v.startsWith('#')) cls += ' err';
    td.className = cls.trim();
    if (cell.bg) td.style.background = cell.bg;
    if (cell.fg) td.style.color = cell.fg;
    return td;
  }

  let lastRange = [0, 0];
  function renderRows(force) {
    const top = scroll.scrollTop / zoom;
    const vh = scroll.clientHeight / zoom;
    const r0 = Math.max(1, Math.floor((top - HEAD_H) / ROW_H) - BUFFER);
    const r1 = Math.min(nRows, Math.ceil((top + vh) / ROW_H) + BUFFER);
    if (!force && r0 === lastRange[0] && r1 === lastRange[1]) return;
    lastRange = [r0, r1];
    const frag = document.createDocumentFragment();
    const sp1 = document.createElement('tr');
    sp1.className = 'ofc-spacer';
    sp1.innerHTML = `<td colspan="${nCols + 1}" style="height:${(r0 - 1) * ROW_H}px"></td>`;
    frag.appendChild(sp1);
    for (let r = r0; r <= r1; r++) {
      const tr = document.createElement('tr');
      const rh = document.createElement('td');
      rh.className = 'ofc-rh';
      rh.textContent = r;
      rh.dataset.r = r;
      tr.appendChild(rh);
      for (let c = 1; c <= nCols; c++) tr.appendChild(cellHtml(c, r));
      frag.appendChild(tr);
    }
    const sp2 = document.createElement('tr');
    sp2.className = 'ofc-spacer';
    sp2.innerHTML = `<td colspan="${nCols + 1}" style="height:${Math.max(0, nRows - r1) * ROW_H}px"></td>`;
    frag.appendChild(sp2);
    tbody.innerHTML = '';
    tbody.appendChild(frag);
    paintSelection();
  }

  function colLeft(c) { let x = RH_W; for (let i = 1; i < c; i++) x += width(i); return x; }

  function renderCharts(flashIdx) {
    charts.innerHTML = '';
    (sheet().charts || []).forEach((spec, i) => {
      const p = parseAddr(spec.anchor || 'E2') || { c: 5, r: 2 };
      const box = document.createElement('div');
      box.className = 'ofc-chart' + (flashIdx === i ? ' ofc-flash-chart' : '');
      box.style.left = colLeft(p.c) + 'px';
      box.style.top = (HEAD_H + (p.r - 1) * ROW_H) + 'px';
      const rangeVals = (rng) => {
        const [a, b] = rng.split(':');
        const A = parseAddr(a), B = parseAddr(b || a);
        if (!A || !B) return [];
        const out = [];
        for (let r = Math.min(A.r, B.r); r <= Math.max(A.r, B.r); r++)
          for (let c = Math.min(A.c, B.c); c <= Math.max(A.c, B.c); c++) out.push(valueAt(addr(c, r)));
        return out;
      };
      const cats = spec.categories ? rangeVals(spec.categories).map(v => formatValue(v, '', typeof v === 'string' && /^\d{4}-\d\d-\d\d/.test(v))) : [];
      const series = (spec.values || []).map((rng, si) => ({
        name: (spec.series_titles || [])[si] || rng,
        values: rangeVals(rng).map(v => (typeof v === 'number' ? v : parseNumber(v))),
      }));
      box.innerHTML = chartSvg(spec, cats, series);
      charts.appendChild(box);
    });
  }

  function inSel(c, r) {
    return c >= Math.min(sel.c, sel.c2) && c <= Math.max(sel.c, sel.c2) && r >= Math.min(sel.r, sel.r2) && r <= Math.max(sel.r, sel.r2);
  }

  function paintSelection() {
    tbody.querySelectorAll('td.sel, td.act').forEach(td => td.classList.remove('sel', 'act'));
    thead.querySelectorAll('th.hl').forEach(th => th.classList.remove('hl'));
    tbody.querySelectorAll('td.ofc-rh.hl').forEach(td => td.classList.remove('hl'));
    const multi = sel.c !== sel.c2 || sel.r !== sel.r2;
    for (const tr of tbody.children) {
      for (const td of tr.children) {
        const c = +td.dataset.c, r = +td.dataset.r;
        if (!c) { if (r && r >= Math.min(sel.r, sel.r2) && r <= Math.max(sel.r, sel.r2)) td.classList.add('hl'); continue; }
        if (c === sel.c && r === sel.r) td.classList.add('act');
        else if (multi && inSel(c, r)) td.classList.add('sel');
      }
    }
    for (const th of thead.querySelectorAll('th[data-c]')) {
      const c = +th.dataset.c;
      if (c >= Math.min(sel.c, sel.c2) && c <= Math.max(sel.c, sel.c2)) th.classList.add('hl');
    }
    const a = addr(sel.c, sel.r);
    nameBox.value = multi ? `${addr(Math.min(sel.c, sel.c2), Math.min(sel.r, sel.r2))}:${addr(Math.max(sel.c, sel.c2), Math.max(sel.r, sel.r2))}` : a;
    if (document.activeElement !== formula) {
      const cell = cellOf(a);
      formula.value = cell ? (cell.f || (cell.t === 'd' ? formatValue(cell.v, '', true) : (cell.v ?? ''))) : '';
    }
    // Suma / promedio / recuento de la selección (como la barra de Excel)
    let sum = 0, cnt = 0, nums = 0;
    if (multi) {
      for (let r = Math.min(sel.r, sel.r2); r <= Math.max(sel.r, sel.r2) && r <= nRows; r++)
        for (let c = Math.min(sel.c, sel.c2); c <= Math.max(sel.c, sel.c2); c++) {
          const v = valueAt(addr(c, r));
          if (v != null && v !== '') cnt++;
          if (typeof v === 'number') { sum += v; nums++; }
        }
    }
    stats.textContent = multi && cnt ? (nums ? `Promedio: ${formatValue(sum / nums, '#,##0.00')}   Recuento: ${cnt}   Suma: ${formatValue(sum, '#,##0.##'.replace('.##', ''))}` : `Recuento: ${cnt}`) : '';
  }

  function ensureVisible(c, r) {
    const y = (HEAD_H + (r - 1) * ROW_H) * zoom;
    if (y < scroll.scrollTop + HEAD_H * zoom) scroll.scrollTop = y - HEAD_H * zoom;
    else if (y + ROW_H * zoom > scroll.scrollTop + scroll.clientHeight) scroll.scrollTop = y + ROW_H * zoom - scroll.clientHeight + 4;
    const x = colLeft(c) * zoom;
    if (x < scroll.scrollLeft + RH_W * zoom) scroll.scrollLeft = x - RH_W * zoom;
    else if (x + width(c) * zoom > scroll.scrollLeft + scroll.clientWidth) scroll.scrollLeft = x + width(c) * zoom - scroll.clientWidth + 4;
  }

  function select(c, r, extend) {
    c = Math.max(1, Math.min(c, nCols)); r = Math.max(1, Math.min(r, nRows));
    if (extend) { sel.c2 = c; sel.r2 = r; } else sel = { c, r, c2: c, r2: r };
    ensureVisible(extend ? sel.c2 : c, extend ? sel.r2 : r);
    renderRows();
    paintSelection();
  }

  // ── Guardar ──
  function setLocal(a, raw) {
    const prev = cellOf(a) ? { ...cellOf(a) } : null;
    const keep = prev ? { nf: prev.nf, b: prev.b, i: prev.i, bg: prev.bg, fg: prev.fg, al: prev.al } : {};
    Object.keys(keep).forEach(k => keep[k] === undefined && delete keep[k]);
    if (raw === '' || raw == null) {
      if (Object.keys(keep).length) sheet().cells[a] = keep; else delete sheet().cells[a];
    } else if (String(raw).startsWith('=')) {
      sheet().cells[a] = { ...keep, f: String(raw) };
    } else {
      const n = parseNumber(raw);
      const dm = /^(\d{1,2})[\/\-](\d{1,2})[\/\-](\d{2,4})$/.exec(String(raw).trim());
      if (dm && (prev?.t === 'd' || /d+[\/\-]m/.test(prev?.nf || ''))) {
        const y = dm[3].length === 2 ? '20' + dm[3] : dm[3];
        sheet().cells[a] = { ...keep, v: `${y}-${dm[2].padStart(2, '0')}-${dm[1].padStart(2, '0')}`, t: 'd' };
      } else if (n != null) sheet().cells[a] = { ...keep, v: n, t: 'n' };
      else sheet().cells[a] = { ...keep, v: String(raw) };
    }
    const p = parseAddr(a);
    sheet().rows = Math.max(sheet().rows, p.r);
    sheet().cols = Math.max(sheet().cols, p.c);
    cache = new Map();
    return prev;
  }

  function queue(a, raw) {
    pending.set(sheet().name + '!' + a, { sheet: sheet().name, cell: a, value: raw });
    ctx.setSaveState('Guardando…');
    clearTimeout(flushTimer);
    flushTimer = setTimeout(flush, 500);
  }

  async function flush() {
    clearTimeout(flushTimer);
    if (!pending.size) return;
    const bySheet = new Map();
    for (const e of pending.values()) {
      if (!bySheet.has(e.sheet)) bySheet.set(e.sheet, []);
      bySheet.get(e.sheet).push({ cell: e.cell, value: e.value });
    }
    pending.clear();
    try {
      for (const [sh, edits] of bySheet) {
        const r = await fetch(`${api}/api/office/${file.id}/cells`, {
          method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ sheet: sh, edits }),
        });
        if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || ('HTTP ' + r.status));
      }
      ctx.setSaveState('Guardado');
    } catch (e) {
      ctx.setSaveState('No se pudo guardar: ' + e.message);
    }
  }

  function rawOf(a) {
    const cell = cellOf(a);
    if (!cell) return '';
    if (cell.f) return cell.f;
    if (cell.t === 'd') return formatValue(cell.v, '', true);
    return cell.v ?? '';
  }

  function commit(a, raw) {
    if (String(rawOf(a)) === String(raw)) return;
    const prev = setLocal(a, raw);
    undo.push({ sheet: sheetIdx, a, prevRaw: prev ? (prev.f || (prev.t === 'd' ? formatValue(prev.v, '', true) : prev.v ?? '')) : '' });
    if (undo.length > 200) undo.shift();
    queue(a, raw);
    renderRows(true);
    renderCharts();
  }

  async function ops(operations, okMsg) {
    await flush();
    ctx.setSaveState('Aplicando…');
    try {
      const r = await fetch(`${api}/api/office/${file.id}/ops`, {
        method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ sheet: sheet().name, operations }),
      });
      const data = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(data.detail || ('HTTP ' + r.status));
      await reload(data.changed || [], true, true);
      ctx.setSaveState(okMsg || 'Guardado');
    } catch (e) {
      ctx.setSaveState('Error: ' + e.message);
    }
  }

  // ── Edición en la celda ──
  function startEdit(initial) {
    if (editing) return;
    const td = tbody.querySelector(`td[data-c="${sel.c}"][data-r="${sel.r}"]`);
    if (!td) return;
    const a = addr(sel.c, sel.r);
    const input = document.createElement('input');
    input.className = 'ofc-cell-input';
    const rect = td.getBoundingClientRect();
    const host = els.body.getBoundingClientRect();
    input.style.left = (rect.left - host.left) + 'px';
    input.style.top = (rect.top - host.top) + 'px';
    input.style.minWidth = rect.width + 'px';
    input.style.height = rect.height + 'px';
    input.value = initial != null ? initial : String(rawOf(a));
    els.body.appendChild(input);
    input.focus();
    if (initial == null) input.select();
    editing = { input, a };
    input.addEventListener('input', () => { formula.value = input.value; });
    input.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' || e.key === 'Tab') { e.preventDefault(); endEdit(true); select(sel.c + (e.key === 'Tab' ? (e.shiftKey ? -1 : 1) : 0), sel.r + (e.key === 'Enter' ? (e.shiftKey ? -1 : 1) : 0)); scroll.focus(); }
      else if (e.key === 'Escape') { e.preventDefault(); endEdit(false); scroll.focus(); }
    });
    input.addEventListener('blur', () => endEdit(true));
  }

  function endEdit(save) {
    if (!editing) return;
    const { input, a } = editing;
    editing = null;
    if (save) commit(a, input.value);
    input.remove();
    paintSelection();
  }

  // ── Eventos ──
  let dragging = false;
  scroll.addEventListener('scroll', () => requestAnimationFrame(() => renderRows()));
  scroll.addEventListener('mousedown', (e) => {
    const td = e.target.closest('td[data-c]');
    if (!td) {
      const th = e.target.closest('th[data-c]');
      if (th) { const c = +th.dataset.c; sel = { c, r: 1, c2: c, r2: Math.max(sheet().rows, 1) }; paintSelection(); }
      return;
    }
    endEdit(true);
    select(+td.dataset.c, +td.dataset.r, e.shiftKey);
    dragging = true;
    scroll.focus();
  });
  scroll.addEventListener('mouseover', (e) => {
    if (!dragging) return;
    const td = e.target.closest('td[data-c]');
    if (td) { sel.c2 = +td.dataset.c; sel.r2 = +td.dataset.r; paintSelection(); }
  });
  document.addEventListener('mouseup', () => { dragging = false; });
  scroll.addEventListener('dblclick', (e) => { if (e.target.closest('td[data-c]')) startEdit(); });
  scroll.addEventListener('keydown', (e) => {
    if (editing) return;
    const k = e.key;
    if ((e.ctrlKey || e.metaKey) && k.toLowerCase() === 'z') { e.preventDefault(); doUndo(); return; }
    if ((e.ctrlKey || e.metaKey) && k.toLowerCase() === 'c') { copySel(); return; }
    const moves = { ArrowUp: [0, -1], ArrowDown: [0, 1], ArrowLeft: [-1, 0], ArrowRight: [1, 0], Enter: [0, 1], Tab: [1, 0] };
    if (moves[k]) {
      e.preventDefault();
      const [dx, dy] = moves[k];
      if (e.shiftKey && k.startsWith('Arrow')) select(sel.c2 + dx, sel.r2 + dy, true);
      else select(sel.c + (k === 'Tab' && e.shiftKey ? -1 : dx), sel.r + (k === 'Enter' && e.shiftKey ? -1 : dy));
      return;
    }
    if (k === 'Delete' || k === 'Backspace') {
      e.preventDefault();
      for (let r = Math.min(sel.r, sel.r2); r <= Math.max(sel.r, sel.r2); r++)
        for (let c = Math.min(sel.c, sel.c2); c <= Math.max(sel.c, sel.c2); c++) if (cellOf(addr(c, r))) commit(addr(c, r), '');
      return;
    }
    if (k === 'F2') { e.preventDefault(); startEdit(); return; }
    if (k.length === 1 && !e.ctrlKey && !e.metaKey && !e.altKey) { e.preventDefault(); startEdit(k); }
  });
  formula.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') { e.preventDefault(); commit(addr(sel.c, sel.r), formula.value); select(sel.c, sel.r + 1); scroll.focus(); }
    else if (e.key === 'Escape') { paintSelection(); scroll.focus(); }
  });
  nameBox.addEventListener('keydown', (e) => {
    if (e.key !== 'Enter') return;
    e.preventDefault();
    const [a, b] = nameBox.value.split(':');
    const A = parseAddr(a), B = parseAddr(b || a);
    if (A && B) { sel = { c: A.c, r: A.r, c2: B.c, r2: B.r }; ensureVisible(A.c, A.r); renderRows(); paintSelection(); scroll.focus(); }
  });

  function doUndo() {
    const u = undo.pop();
    if (!u) return;
    if (u.sheet !== sheetIdx) switchSheet(u.sheet);
    setLocal(u.a, u.prevRaw);
    queue(u.a, u.prevRaw);
    renderRows(true);
    renderCharts();
  }

  function copySel() {
    const rows = [];
    for (let r = Math.min(sel.r, sel.r2); r <= Math.max(sel.r, sel.r2); r++) {
      const row = [];
      for (let c = Math.min(sel.c, sel.c2); c <= Math.max(sel.c, sel.c2); c++) { const a = addr(c, r); row.push(formatValue(valueAt(a), cellOf(a)?.nf, cellOf(a)?.t === 'd')); }
      rows.push(row.join('\t'));
    }
    navigator.clipboard?.writeText(rows.join('\n')).catch(() => {});
  }

  scroll.addEventListener('paste', (e) => {
    const text = e.clipboardData?.getData('text/plain');
    if (!text || editing) return;
    e.preventDefault();
    text.replace(/\r/g, '').replace(/\n$/, '').split('\n').forEach((line, i) => {
      line.split('\t').forEach((val, j) => commit(addr(sel.c + j, sel.r + i), val));
    });
  });

  // ── Hojas ──
  function renderSheetTabs() {
    els.sheetbar.innerHTML = '';
    model.sheets.forEach((s, i) => {
      const b = document.createElement('button');
      b.className = 'ofc-sheettab' + (i === sheetIdx ? ' active' : '');
      b.textContent = s.name;
      b.addEventListener('click', () => switchSheet(i));
      els.sheetbar.appendChild(b);
    });
    const add = document.createElement('button');
    add.className = 'ofc-sheettab';
    add.textContent = '+';
    add.title = 'Nueva hoja';
    add.addEventListener('click', () => ops([{ op: 'add_sheet', name: `Hoja${model.sheets.length + 1}` }]).then(() => switchSheet(model.sheets.length - 1)));
    els.sheetbar.appendChild(add);
  }

  function switchSheet(i) {
    endEdit(true);
    sheetIdx = Math.max(0, Math.min(i, model.sheets.length - 1));
    cache = new Map();
    sel = { c: 1, r: 1, c2: 1, r2: 1 };
    layoutSize();
    renderHead();
    scroll.scrollTop = 0;
    scroll.scrollLeft = 0;
    renderRows(true);
    renderCharts();
    renderSheetTabs();
    statusInfo.textContent = `Listo · ${sheet().rows} filas` + (model.truncated ? ' (se muestran las primeras 5.000)' : '');
  }

  // ── Cinta ──
  function selRange() { return `${addr(Math.min(sel.c, sel.c2), Math.min(sel.r, sel.r2))}:${addr(Math.max(sel.c, sel.c2), Math.max(sel.r, sel.r2))}`; }

  function chartFromSelection(type) {
    let c1 = Math.min(sel.c, sel.c2), c2 = Math.max(sel.c, sel.c2), r1 = Math.min(sel.r, sel.r2), r2 = Math.max(sel.r, sel.r2);
    if (c1 === c2 && r1 === r2) {   // sin selección: toda la tabla (col. A = categorías)
      c1 = 1; c2 = Math.max(sheet().cols, 2); r1 = 1; r2 = Math.max(sheet().rows, 2);
      while (r2 > 2 && /^=SUM|^=SUMA/i.test(String(cellOf(addr(c2, r2))?.f || '')) ) r2--;
    }
    const headerRow = typeof valueAt(addr(c2, r1)) === 'string' ? r1 : null;
    const first = headerRow ? r1 + 1 : r1;
    const values = [];
    const titles = [];
    for (let c = c1 + 1; c <= c2; c++) {
      const sample = valueAt(addr(c, first));
      if (typeof sample === 'number' || cellOf(addr(c, first))?.f) {
        values.push(`${colName(c)}${first}:${colName(c)}${r2}`);
        titles.push(headerRow ? String(valueAt(addr(c, headerRow)) ?? '') : colName(c));
      }
    }
    if (!values.length) { ctx.setSaveState('Selecciona una tabla con números para el gráfico'); return; }
    const title = titles.length === 1 ? titles[0] : '';
    ops([{ op: 'add_chart', chart: type, title, categories: `${colName(c1)}${first}:${colName(c1)}${r2}`, values, series_titles: titles,
      anchor: `${colName(Math.max(sheet().cols, c2) + 2)}2` }], 'Gráfico agregado');
  }

  function numberFormat(type, decimals) {
    ops([{ op: 'format', range: selRange(), type, decimals }]);
  }

  function ribbon(tab) {
    ribbonTab = tab;
    const active = cellOf(addr(sel.c, sel.r)) || {};
    const fillItems = FILLS.map(fc => ({
      icon: `<span class="ofc-swatch" style="background:${fc || 'transparent'};outline:1px solid #666;height:12px"></span>`,
      title: fc ? 'Relleno ' + fc : 'Sin relleno',
      onClick: () => ops([{ op: 'format', range: selRange(), fill: fc || 'FFFFFF' }]),
    }));
    const groups = {
      Inicio: [
        { label: 'Fuente', items: [
          { icon: I.bold, title: 'Negrita', active: !!active.b, onClick: () => ops([{ op: 'format', range: selRange(), bold: !active.b }]) },
          ...fillItems,
        ] },
        { label: 'Alineación', items: [
          { icon: I.left, title: 'Izquierda', onClick: () => ops([{ op: 'format', range: selRange(), align: 'left' }]) },
          { icon: I.center, title: 'Centrar', onClick: () => ops([{ op: 'format', range: selRange(), align: 'center' }]) },
          { icon: I.right, title: 'Derecha', onClick: () => ops([{ op: 'format', range: selRange(), align: 'right' }]) },
        ] },
        { label: 'Número', items: [
          { text: '$', title: 'Moneda sin decimales', onClick: () => numberFormat('currency', 0) },
          { text: '$,00', title: 'Moneda con 2 decimales', onClick: () => numberFormat('currency', 2) },
          { text: '%', title: 'Porcentaje', onClick: () => numberFormat('percent', 0) },
          { text: '000', title: 'Número con miles', onClick: () => numberFormat('integer', 0) },
          { text: ',00', title: 'Número con 2 decimales', onClick: () => numberFormat('number', 2) },
          { text: 'Fecha', title: 'Fecha dd/mm/aaaa', onClick: () => numberFormat('date') },
        ] },
        { label: 'Editar', items: [
          { icon: I.sortUp, big: true, text: 'Ordenar A→Z', onClick: () => ops([{ op: 'sort', column: colName(sel.c), descending: false }]) },
          { icon: I.sortDown, big: true, text: 'Ordenar Z→A', onClick: () => ops([{ op: 'sort', column: colName(sel.c), descending: true }]) },
          { text: 'Deshacer', title: 'Ctrl+Z', disabled: !undo.length, onClick: doUndo },
        ] },
      ],
      Insertar: [
        { label: 'Gráficos', items: [
          { icon: I.column, big: true, text: 'Columnas', onClick: () => chartFromSelection('column') },
          { icon: I.bar, big: true, text: 'Barras', onClick: () => chartFromSelection('bar') },
          { icon: I.line, big: true, text: 'Líneas', onClick: () => chartFromSelection('line') },
          { icon: I.pie, big: true, text: 'Circular', onClick: () => chartFromSelection('pie') },
        ] },
        { label: 'Quitar', items: [
          { icon: I.trash, big: true, text: 'Quitar gráficos', disabled: !(sheet().charts || []).length, onClick: () => ops([{ op: 'remove_charts' }]) },
        ] },
        { label: 'Filas', items: [
          { text: 'Fila al final', onClick: () => { select(1, sheet().rows + 1); } },
          { text: 'Borrar fila', title: 'Borra las filas seleccionadas', onClick: () => ops([{ op: 'delete_rows', from: Math.min(sel.r, sel.r2), to: Math.max(sel.r, sel.r2) }]) },
          { text: 'Borrar columna', onClick: () => ops([{ op: 'delete_columns', from: colName(Math.min(sel.c, sel.c2)), to: colName(Math.max(sel.c, sel.c2)) }]) },
        ] },
      ],
      Datos: [
        { label: 'Ordenar', items: [
          { icon: I.sortUp, big: true, text: 'A→Z', onClick: () => ops([{ op: 'sort', column: colName(sel.c) }]) },
          { icon: I.sortDown, big: true, text: 'Z→A', onClick: () => ops([{ op: 'sort', column: colName(sel.c), descending: true }]) },
        ] },
        { label: 'Fórmulas', items: [
          { text: 'Σ Suma', title: 'Suma de la columna debajo', onClick: () => autoSum('SUMA') },
          { text: 'Promedio', onClick: () => autoSum('PROMEDIO') },
          { text: 'Máx', onClick: () => autoSum('MAX') },
          { text: 'Mín', onClick: () => autoSum('MIN') },
        ] },
      ],
      Vista: [
        { label: 'Ventana', items: [
          { icon: I.freeze, big: true, text: 'Inmovilizar fila 1', onClick: () => ops([{ op: 'freeze', cell: 'A2' }], 'Fila 1 inmovilizada') },
        ] },
        { label: 'Zoom', items: [
          { text: '100%', onClick: () => { zoomIn.value = '100'; zoomIn.dispatchEvent(new Event('input')); } },
          { text: '+', onClick: () => { zoomIn.value = String(Math.min(200, +zoomIn.value + 10)); zoomIn.dispatchEvent(new Event('input')); } },
          { text: '−', onClick: () => { zoomIn.value = String(Math.max(50, +zoomIn.value - 10)); zoomIn.dispatchEvent(new Event('input')); } },
        ] },
        { label: 'Al editar el agente', items: [
          { text: autoOpenLabel(), title: 'Abrir esta ventana sola cuando RUFFS crea o edita un Excel o Word', onClick: toggleAutoOpen },
        ] },
      ],
    };
    ctx.setRibbon(groups[tab] || groups.Inicio);
  }

  function autoOpenLabel() {
    let on = true;
    try { on = localStorage.getItem('ruffs-office-autoopen') !== '0'; } catch (_) { /* nada */ }
    return on ? 'Abrir sola: sí' : 'Abrir sola: no';
  }
  function toggleAutoOpen() {
    try { localStorage.setItem('ruffs-office-autoopen', localStorage.getItem('ruffs-office-autoopen') === '0' ? '1' : '0'); } catch (_) { /* nada */ }
    ribbon(ribbonTab);
  }

  function autoSum(fn) {
    const c = sel.c;
    let r = sel.r;
    let top = r - 1;
    while (top >= 1 && typeof valueAt(addr(c, top)) === 'number') top--;
    if (top + 1 > r - 1) { ctx.setSaveState('Pon el cursor debajo de una columna con números'); return; }
    commit(addr(c, r), `=${fn}(${colName(c)}${top + 1}:${colName(c)}${r - 1})`);
  }

  // ── Carga y recarga (cuando el agente cambia el archivo) ──
  async function reload(changedCells, keepSel, byUser) {
    await flush();
    const prevName = model ? sheet().name : null;
    const prevCharts = model ? (sheet().charts || []).length : 0;
    model = await fetchModel();
    let idx = model.sheets.findIndex(s => s.name === prevName);
    const firstChanged = (changedCells || [])[0];
    if (firstChanged && firstChanged.includes('!')) {
      const ci = model.sheets.findIndex(s => s.name === firstChanged.split('!')[0]);
      if (ci >= 0) idx = ci;
    }
    sheetIdx = idx >= 0 ? idx : model.active || 0;
    cache = new Map();
    layoutSize();
    renderHead();
    if (!keepSel) sel = { c: 1, r: 1, c2: 1, r2: 1 };
    const cells = (changedCells || []).filter(x => !x.includes('!') || x.split('!')[0] === sheet().name).map(x => x.split('!').pop());
    if (cells.length) {
      const p = parseAddr(cells[0]);
      if (p) ensureVisible(p.c, p.r);
    }
    renderRows(true);
    const nowCharts = (sheet().charts || []).length;
    renderCharts(nowCharts > prevCharts ? nowCharts - 1 : undefined);
    renderSheetTabs();
    ribbon(ribbonTab);
    statusInfo.textContent = `Listo · ${sheet().rows} filas` + (model.truncated ? ' (se muestran las primeras 5.000)' : '');
    if (cells.length) {
      const set = new Set(cells);
      tbody.querySelectorAll('td[data-c]').forEach(td => {
        if (set.has(addr(+td.dataset.c, +td.dataset.r))) td.classList.add('ofc-flash');
      });
      if (!byUser) statusInfo.textContent += ` · RUFFS cambió ${cells.length} ${cells.length === 1 ? 'celda' : 'celdas'}`;
    }
  }

  ctx.setRibbonTabs(['Inicio', 'Insertar', 'Datos', 'Vista'], 'Inicio', (t) => ribbon(t));
  model = await fetchModel();
  sheetIdx = model.active || 0;
  layoutSize();
  renderHead();
  renderRows(true);
  renderCharts();
  renderSheetTabs();
  ribbon('Inicio');
  ctx.setSaveState('Guardado');
  statusInfo.textContent = `Listo · ${sheet().rows} filas` + (model.truncated ? ' (se muestran las primeras 5.000)' : '');
  if (changed && changed.length) await reload(changed, false);
  scroll.focus();
  scroll.addEventListener('mouseup', () => ribbon(ribbonTab));

  return {
    reload: (changedCells) => reload(changedCells, true),
    flush,
    destroy() { flush(); },
  };
}
