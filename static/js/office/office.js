// RUFFS: editor de Office (Excel y Word) en una ventana propia.
//
// Se abre al tocar «Abrir» en la tarjeta de un archivo, o solo, cuando el
// agente crea o edita una planilla o un documento: así ves en vivo cómo va
// quedando. Los cambios que hagas aquí se guardan en el mismo archivo (el que
// descargas con «Descargar»).
//
// Este módulo es la ventana (barra de título, pestañas de la cinta, arrastrar,
// maximizar). El contenido lo pone officeSheet.js o officeWord.js, que se
// descargan solo la primera vez que hacen falta.

import { makeWindowDraggable } from '../windowDrag.js';

const API = window.location.origin;
let win = null;          // elementos de la ventana
let view = null;         // vista activa (hoja o Word)
let current = null;      // { id, name, kind }
let loadSeq = 0;

function ensureCss() {
  if (document.getElementById('ofc-css')) return;
  const l = document.createElement('link');
  l.id = 'ofc-css';
  l.rel = 'stylesheet';
  l.href = '/static/css/office.css?v=3';
  document.head.appendChild(l);
}

function h(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text != null) e.textContent = text;
  return e;
}

function build() {
  ensureCss();
  const root = h('div', 'ofc-window hidden');
  root.id = 'office-window';
  const frame = h('div', 'ofc-frame');
  frame.setAttribute('role', 'dialog');
  frame.setAttribute('aria-label', 'Editor de Office');
  const title = h('div', 'ofc-titlebar');
  const icon = h('span', 'ofc-appicon', 'X');
  const name = h('div', 'ofc-title', '');
  const saveState = h('span', 'ofc-save-state', '');
  const dl = h('button', 'ofc-winbtn', '⤓');
  dl.title = 'Descargar';
  const max = h('button', 'ofc-winbtn', '▢');
  max.title = 'Maximizar';
  const close = h('button', 'ofc-winbtn ofc-close', '✕');
  close.title = 'Cerrar';
  title.append(icon, name, saveState, dl, max, close);
  const tabs = h('div', 'ofc-tabs');
  const ribbon = h('div', 'ofc-ribbon');
  const fbar = h('div', 'ofc-fbar');
  const body = h('div', 'ofc-body');
  const sheetbar = h('div', 'ofc-sheetbar');
  const status = h('div', 'ofc-status');
  frame.append(title, tabs, ribbon, fbar, body, sheetbar, status);
  root.appendChild(frame);
  document.body.appendChild(root);

  close.addEventListener('click', closeOffice);
  max.addEventListener('click', () => root.classList.toggle('ofc-max'));
  title.addEventListener('dblclick', (e) => { if (!e.target.closest('button')) root.classList.toggle('ofc-max'); });
  dl.addEventListener('click', () => {
    if (!current) return;
    const a = document.createElement('a');
    a.href = `${API}/api/generated-file/${current.id}`;
    a.download = current.name;
    document.body.appendChild(a);
    a.click();
    a.remove();
  });
  try {
    makeWindowDraggable(root, { content: frame, header: title, skipSelector: 'button, input, select', enableDock: false });
  } catch (_) { /* sin arrastre: la ventana sigue usable */ }
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && !root.classList.contains('hidden') && !e.target.closest('input, textarea, [contenteditable="true"]')) closeOffice();
  });
  win = { root, frame, icon, name, saveState, tabs, ribbon, fbar, body, sheetbar, status };
}

/** Lo que la vista usa para dibujar la cinta y avisar. */
function ctx() {
  return {
    api: API,
    file: current,
    els: win,
    setSaveState(text) { win.saveState.textContent = text || ''; },
    setRibbonTabs(names, active, onSelect) {
      win.tabs.innerHTML = '';
      const file = h('button', 'ofc-tab ofc-file', 'Archivo');
      file.title = 'Descargar el archivo';
      file.addEventListener('click', () => win.root.querySelector('.ofc-winbtn')?.click());
      win.tabs.appendChild(file);
      names.forEach(n => {
        const b = h('button', 'ofc-tab' + (n === active ? ' active' : ''), n);
        b.addEventListener('click', () => {
          win.tabs.querySelectorAll('.ofc-tab').forEach(t => t.classList.toggle('active', t === b));
          onSelect(n);
        });
        win.tabs.appendChild(b);
      });
    },
    /** groups: [{label, items:[{icon, text, title, big, onClick, active, disabled, el}]}] */
    setRibbon(groups) {
      win.ribbon.innerHTML = '';
      for (const g of groups) {
        const ge = h('div', 'ofc-group');
        const gb = h('div', 'ofc-group-body');
        for (const it of g.items) {
          if (it.el) { gb.appendChild(it.el); continue; }
          const b = h('button', 'ofc-btn' + (it.big ? ' ofc-big' : '') + (it.active ? ' active' : ''));
          if (it.icon) b.insertAdjacentHTML('beforeend', it.icon);
          if (it.text) b.appendChild(h('span', '', it.text));
          b.title = it.title || it.text || '';
          b.disabled = !!it.disabled;
          b.addEventListener('click', (e) => { e.preventDefault(); it.onClick && it.onClick(e); });
          b.addEventListener('mousedown', (e) => e.preventDefault());   // no robar el foco del editor
          gb.appendChild(b);
        }
        ge.appendChild(gb);
        ge.appendChild(h('div', 'ofc-group-label', g.label || ''));
        win.ribbon.appendChild(ge);
      }
    },
  };
}

async function mount(file, changed) {
  const seq = ++loadSeq;
  const sameFile = current && view && current.id === file.id && current.kind === file.kind;
  current = { id: file.id, name: file.name || current?.name || 'archivo', kind: file.kind };
  win.name.textContent = current.name;
  win.root.classList.toggle('ofc-word', current.kind === 'docx');
  win.icon.textContent = current.kind === 'docx' ? 'W' : 'X';
  if (sameFile) {                     // el agente cambió el archivo que ya está abierto
    await view.reload(changed || []);
    return;
  }
  if (view && view.destroy) view.destroy();
  view = null;
  win.body.innerHTML = '';
  win.fbar.innerHTML = '';
  win.sheetbar.innerHTML = '';
  win.status.innerHTML = '';
  win.ribbon.innerHTML = '';
  win.body.appendChild(h('div', 'ofc-loading', 'Abriendo…'));
  try {
    const mod = current.kind === 'docx' ? await import('./officeWord.js') : await import('./officeSheet.js');
    if (seq !== loadSeq) return;
    view = await mod.create(ctx(), changed || []);
  } catch (e) {
    if (seq !== loadSeq) return;
    win.body.innerHTML = '';
    win.body.appendChild(h('div', 'ofc-error', 'No se pudo abrir el archivo: ' + (e.message || e)));
  }
}

/** Abre (o actualiza) un archivo en el editor. file = {id, name, kind}. */
export async function openOffice(file, changed) {
  if (!file || !/^[0-9a-f]{32}$/.test(file.id || '')) return;
  if (!win) build();
  win.root.classList.remove('hidden');
  await mount(file, changed);
}

export function closeOffice() {
  if (!win) return;
  if (view && view.flush) view.flush();
  win.root.classList.add('hidden');
}

export function isOpenOn(id) {
  return !!(win && !win.root.classList.contains('hidden') && current && current.id === id);
}

/** Evento de una herramienta del agente con un archivo (file_url…). */
export function handleToolFile(ev) {
  const m = /\/api\/generated-file\/([0-9a-f]{32})$/.exec(String(ev && ev.file_url || ''));
  if (!m) return;
  const kind = ev.file_kind === 'docx' ? 'docx' : 'xlsx';
  const file = { id: m[1], name: ev.file_name, kind };
  if (isOpenOn(file.id)) { openOffice(file, ev.file_changed || []); return; }
  let auto = true;
  try { auto = localStorage.getItem('ruffs-office-autoopen') !== '0'; } catch (_) { /* sin almacenamiento */ }
  if (ev.file_open && auto) openOffice(file, ev.file_changed || []);
}

// ── Crear, abrir y recientes (menú del «+» de la Biblioteca) ──────────────────

async function postJson(path, body) {
  const r = await fetch(API + path, {
    method: 'POST', credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body || {}),
  });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.detail || ('HTTP ' + r.status));
  return data;
}

/** Nueva planilla ('xlsx') o documento de Word ('docx') en blanco, abierto en el editor. */
export async function createBlank(kind) {
  const d = await postJson('/api/office/new', { kind });
  await openOffice({ id: d.file_id, name: d.name, kind: d.kind });
  if (kind === 'docx' && view && view.startEditing) view.startEditing();
}

/** Elegir un .xlsx/.docx del equipo y abrirlo (se edita una copia). */
export function importLocal() {
  const input = document.createElement('input');
  input.type = 'file';
  input.accept = '.xlsx,.docx,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet,application/vnd.openxmlformats-officedocument.wordprocessingml.document';
  input.addEventListener('change', async () => {
    const f = input.files && input.files[0];
    if (!f) return;
    const fd = new FormData();
    fd.append('file', f);
    try {
      const r = await fetch(API + '/api/office/import', { method: 'POST', credentials: 'same-origin', body: fd });
      const d = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(d.detail || ('HTTP ' + r.status));
      await openOffice({ id: d.file_id, name: d.name, kind: d.kind });
    } catch (e) {
      window.uiModule?.showError?.('No se pudo abrir el archivo: ' + e.message);
    }
  });
  input.click();
}

function fmtWhen(ts) {
  const d = new Date(ts * 1000);
  const today = new Date();
  return d.toDateString() === today.toDateString()
    ? d.toLocaleTimeString('es', { hour: '2-digit', minute: '2-digit' })
    : d.toLocaleDateString('es', { day: '2-digit', month: 'short' });
}

/** Menú bajo `anchor`: documento de texto, Excel, Word, abrir y recientes. */
export async function showLauncher(anchor, { onTextDocument } = {}) {
  ensureCss();
  document.querySelector('.ofc-launcher')?.remove();
  const menu = h('div', 'ofc-launcher');
  const r = anchor.getBoundingClientRect();
  menu.style.left = Math.min(r.left, window.innerWidth - 270) + 'px';
  menu.style.top = (r.bottom + 4) + 'px';
  const item = (icon, cls, label, sub, on) => {
    const b = h('button', 'ofc-launch-item');
    const ic = h('span', 'ofc-launch-icon ' + cls, icon);
    const txt = h('span', 'ofc-launch-text');
    txt.append(h('span', 'ofc-launch-label', label));
    if (sub) txt.append(h('span', 'ofc-launch-sub', sub));
    b.append(ic, txt);
    b.addEventListener('click', async (e) => {
      e.stopPropagation();
      menu.remove();
      try { await on(); } catch (err) { window.uiModule?.showError?.(err.message || String(err)); }
    });
    menu.appendChild(b);
  };
  item('X', 'xl', 'Planilla de Excel', 'Hoja de cálculo en blanco', () => createBlank('xlsx'));
  item('W', 'wd', 'Documento de Word', 'Página en blanco', () => createBlank('docx'));
  if (onTextDocument) item('¶', 'tx', 'Documento de texto', 'Editor de RUFFS (Markdown, código)', onTextDocument);
  item('⤒', 'op', 'Abrir Excel o Word…', 'Desde tu equipo (.xlsx, .docx)', importLocal);
  const recentBox = h('div', 'ofc-launch-recent');
  recentBox.append(h('div', 'ofc-launch-head', 'Recientes'));
  const loading = h('div', 'ofc-launch-empty', 'Cargando…');
  recentBox.append(loading);
  menu.appendChild(recentBox);
  document.body.appendChild(menu);
  const close = (e) => { if (!menu.contains(e.target)) { menu.remove(); document.removeEventListener('mousedown', close, true); } };
  setTimeout(() => document.addEventListener('mousedown', close, true), 0);
  try {
    const res = await fetch(API + '/api/office-files', { credentials: 'same-origin' });
    const files = ((await res.json()).files || []).slice(0, 8);
    loading.remove();
    if (!files.length) recentBox.append(h('div', 'ofc-launch-empty', 'Todavía no hay archivos'));
    files.forEach(f => {
      const b = h('button', 'ofc-launch-file');
      b.append(h('span', 'ofc-launch-icon sm ' + (f.kind === 'docx' ? 'wd' : 'xl'), f.kind === 'docx' ? 'W' : 'X'),
        h('span', 'ofc-launch-fname', f.name), h('span', 'ofc-launch-when', fmtWhen(f.modified)));
      b.addEventListener('click', (e) => { e.stopPropagation(); menu.remove(); openOffice({ id: f.id, name: f.name, kind: f.kind }); });
      recentBox.append(b);
    });
  } catch (_) {
    loading.textContent = 'No se pudieron cargar';
  }
}

window.ruffsOffice = { openOffice, closeOffice, handleToolFile, isOpenOn, createBlank, importLocal, showLauncher };
