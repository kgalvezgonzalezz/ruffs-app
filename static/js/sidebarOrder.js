// RUFFS: orden de las herramientas de la barra lateral, a gusto de cada persona.
//
// Se cambia arrastrando (⋮⋮) en Ajustes → Apariencia → Sidebar, con el mouse o
// con el dedo, y se aplica a la sección «Herramientas» y a la barra de íconos.
// Por defecto, «Navegador» va primero.

import Storage from './storage.js';

const KEY = 'ruffs-tool-order';
const DEFAULT_FIRST = ['tool-browser-btn'];
// Herramienta → su ícono en la barra de íconos
const RAIL = {
  'tool-browser-btn': 'rail-browser', 'tool-calendar-btn': 'rail-calendar', 'tool-compare-btn': 'rail-compare',
  'tool-cookbook-btn': 'rail-cookbook', 'tool-research-btn': 'rail-research', 'tool-gallery-btn': 'rail-gallery',
  'tool-library-btn': 'rail-archive', 'tool-memory-btn': 'rail-memory', 'tool-notes-btn': 'rail-notes',
  'tool-tasks-btn': 'rail-tasks', 'tool-theme-btn': 'rail-theme',
};

const section = () => document.getElementById('tools-section');
const domTools = () => {
  const s = section();
  return s ? [...s.children].filter(e => /^tool-.+-btn$/.test(e.id)) : [];
};

export function currentOrder() {
  const ids = domTools().map(e => e.id);
  const saved = Storage.getJSON(KEY, null);
  if (!Array.isArray(saved)) {
    return [...DEFAULT_FIRST.filter(i => ids.includes(i)), ...ids.filter(i => !DEFAULT_FIRST.includes(i))];
  }
  return [...saved.filter(i => ids.includes(i)), ...ids.filter(i => !saved.includes(i))];
}

/** Reordena `els` dentro de los mismos huecos que ocupan (los demás no se mueven). */
function reorderInPlace(els, sorted) {
  const marks = els.map(e => {
    const m = document.createComment('slot');
    e.parentNode.insertBefore(m, e);
    return m;
  });
  sorted.forEach((e, i) => marks[i].parentNode.replaceChild(e, marks[i]));
}

export function applyOrder(order = currentOrder()) {
  const items = domTools();
  if (!items.length) return;
  const byId = Object.fromEntries(items.map(e => [e.id, e]));
  reorderInPlace(items, order.map(id => byId[id]).filter(Boolean));
  const railEls = order.map(id => document.getElementById(RAIL[id] || '')).filter(Boolean);
  const railSlots = [...document.querySelectorAll('.icon-rail-btn')].filter(b => railEls.includes(b));
  if (railSlots.length) reorderInPlace(railSlots, railEls);
  syncSettingsRows(order);
}

function settingsRows() {
  return [...document.querySelectorAll('.vis-row')].filter(r => {
    const k = r.querySelector('input[data-ui-key]')?.dataset.uiKey || '';
    return /^tool-/.test(k) && document.getElementById(k + '-btn');
  });
}

const rowTool = (r) => r.querySelector('input[data-ui-key]').dataset.uiKey + '-btn';

function syncSettingsRows(order) {
  const rows = settingsRows();
  if (!rows.length) return;
  const byTool = Object.fromEntries(rows.map(r => [rowTool(r), r]));
  reorderInPlace(rows, order.map(id => byTool[id]).filter(Boolean));
}

function save(order) {
  Storage.setJSON(KEY, order);
  applyOrder(order);
}

export function resetOrder() {
  Storage.remove ? Storage.remove(KEY) : Storage.setJSON(KEY, null);
  applyOrder();
}

// ─── Arrastrar en Ajustes → Apariencia ───────────────────────────────────────

function addHandles() {
  for (const row of settingsRows()) {
    if (row.querySelector('.vis-drag')) continue;
    const h = document.createElement('span');
    h.className = 'vis-drag';
    h.textContent = '⋮⋮';
    h.title = 'Arrastra para cambiar el orden';
    h.setAttribute('aria-hidden', 'true');
    row.insertBefore(h, row.firstChild);
    h.addEventListener('click', (e) => { e.preventDefault(); e.stopPropagation(); });
    h.addEventListener('pointerdown', (e) => startDrag(e, row, h));
  }
}

function startDrag(e, row, handle) {
  e.preventDefault();
  e.stopPropagation();
  try { handle.setPointerCapture(e.pointerId); } catch (_) {}
  row.classList.add('vis-dragging');
  const onMove = (ev) => {
    const rows = settingsRows();
    const over = rows.find(r => {
      if (r === row) return false;
      const b = r.getBoundingClientRect();
      return ev.clientY >= b.top && ev.clientY <= b.bottom;
    });
    if (!over) return;
    const b = over.getBoundingClientRect();
    const after = ev.clientY > b.top + b.height / 2;
    const ia = rows.indexOf(row), ib = rows.indexOf(over);
    // Solo entre filas de herramientas (no se cruza con otras opciones).
    if (after && ib > ia) over.after(row);
    else if (!after && ib < ia) over.before(row);
  };
  const onUp = () => {
    window.removeEventListener('pointermove', onMove, true);
    window.removeEventListener('pointerup', onUp, true);
    window.removeEventListener('pointercancel', onUp, true);
    row.classList.remove('vis-dragging');
    save(settingsRows().map(rowTool));
  };
  // En la ventana (no en el asa): el soltar llega aunque el puntero salga del asa.
  window.addEventListener('pointermove', onMove, true);
  window.addEventListener('pointerup', onUp, true);
  window.addEventListener('pointercancel', onUp, true);
}

function addResetLink() {
  const rows = settingsRows();
  if (!rows.length || document.getElementById('vis-tools-reset')) return;
  const tip = document.createElement('div');
  tip.className = 'vis-order-tip';
  tip.innerHTML = 'Arrastra <b>⋮⋮</b> para ordenar las herramientas. ';
  const a = document.createElement('a');
  a.href = '#';
  a.id = 'vis-tools-reset';
  a.textContent = 'Orden predeterminado';
  a.addEventListener('click', (e) => { e.preventDefault(); resetOrder(); });
  tip.appendChild(a);
  rows[0].before(tip);
}

export function initSidebarOrder() {
  applyOrder();
  addHandles();
  addResetLink();
}
