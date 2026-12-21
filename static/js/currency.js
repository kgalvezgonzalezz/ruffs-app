// RUFFS: el gasto de los chats en la moneda elegida (Ajustes → Apariencia).
// Por defecto pesos chilenos; el valor del dólar lo entrega el servidor
// (/api/auth/fx/usd-clp, dólar observado) y se guarda unas horas.

const _RATE_KEY = 'ruffs-fx-usd-clp';
const _RATE_TTL = 6 * 3600 * 1000;
let _currency = 'CLP';
let _rate = null;

function _readCachedRate() {
  try {
    const d = JSON.parse(localStorage.getItem(_RATE_KEY) || 'null');
    if (d && d.rate > 0) return d;
  } catch (_) {}
  return null;
}

export function getCurrency() { return _currency; }

export function setCurrency(c) {
  const next = String(c || 'CLP').toUpperCase() === 'USD' ? 'USD' : 'CLP';
  const changed = next !== _currency;
  _currency = next;
  if (next === 'CLP') loadRate();
  if (changed) { try { window.dispatchEvent(new Event('ruffs:currency')); } catch (_) {} }
}

export async function loadRate() {
  const cached = _readCachedRate();
  if (cached) _rate = cached.rate;
  if (cached && Date.now() - cached.t < _RATE_TTL) return _rate;
  try {
    const r = await fetch('/api/auth/fx/usd-clp', { credentials: 'same-origin' });
    if (r.ok) {
      const d = await r.json();
      if (d && d.usd_clp > 0) {
        _rate = d.usd_clp;
        try { localStorage.setItem(_RATE_KEY, JSON.stringify({ rate: _rate, t: Date.now(), source: d.source || '' })); } catch (_) {}
        try { window.dispatchEvent(new Event('ruffs:currency')); } catch (_) {}
      }
    }
  } catch (_) {}
  return _rate;
}

export function getRate() { return _rate || 950; }

function _usd(v) {
  return '$' + (v < 0.01 ? v.toFixed(4) : v < 1 ? v.toFixed(3) : v.toFixed(2));
}

/** Monto en la moneda elegida. «» si no hay gasto. */
export function formatCost(usd) {
  const v = Number(usd);
  if (!(v > 0)) return '';
  if (_currency === 'USD') return _usd(v);
  const clp = v * getRate();
  const n = clp.toLocaleString('es-CL', { minimumFractionDigits: 0, maximumFractionDigits: clp < 10 ? 1 : 0 });
  return '$' + n + ' CLP';
}

/** Texto de ayuda con las dos monedas (para el «title»). */
export function costDetail(usd) {
  const v = Number(usd);
  if (!(v > 0)) return '';
  if (_currency === 'USD') return _usd(v) + ' USD';
  return formatCost(v) + ' (US' + _usd(v) + ', 1 USD = ' + Math.round(getRate()).toLocaleString('es-CL') + ' CLP)';
}

const currencyModule = { getCurrency, setCurrency, loadRate, getRate, formatCost, costDetail };
try { window.ruffsCurrency = currencyModule; } catch (_) {}
export default currencyModule;
