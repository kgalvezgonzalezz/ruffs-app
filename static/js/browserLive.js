// RUFFS: panel «Navegador» — el navegador del agente (Playwright), en vivo.
//
// Se abre a la derecha como el editor de documentos: se puede ensanchar
// arrastrando el borde, expandir a pantalla completa o minimizar como burbuja
// (en el dock de abajo). En el teléfono ocupa toda la pantalla.
//
// Lo que se ve es la pestaña real del navegador de RUFFS (el mismo que usa el
// agente): imágenes por SSE y clics, teclas y desplazamiento de vuelta por POST.

import Modals from './modalManager.js';

const API = window.location.origin;
const BUBBLE_ID = 'browser-live-panel';
const WIDTH_KEY = 'ruffs-browser-live-width';
const ICON = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10"/><path d="M2 12h20"/><path d="M12 2a15.3 15.3 0 0 1 4 10 15.3 15.3 0 0 1-4 10 15.3 15.3 0 0 1-4-10 15.3 15.3 0 0 1 4-10z"/></svg>';

let ui = null;            // elementos del panel
let es = null;            // EventSource de la transmisión
let target = null;        // id de la pestaña que se ve
let meta = { w: 1280, h: 800 };
let statusTimer = null;
let knownTabs = new Set();
let isOpen = false;
let mobileView = false;
let windowVisible = false;
let retryTimer = null;
let pending = [];
let flushTimer = null;

const isPhone = () => window.matchMedia('(max-width: 768px)').matches;

function ensureCss() {
  if (document.getElementById('blv-css')) return;
  const l = document.createElement('link');
  l.id = 'blv-css';
  l.rel = 'stylesheet';
  l.href = '/static/css/browser-live.css?v=2';
  document.head.appendChild(l);
}

function h(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text != null) e.textContent = text;
  return e;
}

function btn(cls, html, title) {
  const b = h('button', 'blv-btn ' + (cls || ''));
  b.type = 'button';
  b.innerHTML = html;
  b.title = title;
  b.setAttribute('aria-label', title);
  return b;
}

async function api(path, body) {
  const r = await fetch(`${API}/api/browser-live${path}`, {
    method: body === undefined ? 'GET' : 'POST',
    credentials: 'same-origin',
    headers: body === undefined ? {} : { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  let data = null;
  try { data = await r.json(); } catch (_) {}
  if (!r.ok) throw new Error((data && (data.detail || data.error)) || `Error ${r.status}`);
  return data;
}

// ─── Construcción ────────────────────────────────────────────────────────────

function build() {
  ensureCss();
  const divider = h('div', 'blv-divider');
  divider.id = 'browser-live-divider';
  const pane = h('div', 'blv-pane');
  pane.id = 'browser-live-pane';
  pane.tabIndex = -1;
  pane.setAttribute('role', 'region');
  pane.setAttribute('aria-label', 'Navegador');

  const grab = h('div', 'blv-grabber');           // asa para deslizar hacia abajo (teléfono)
  const top = h('div', 'blv-top');
  const title = h('div', 'blv-title');
  title.innerHTML = ICON + '<span>Navegador</span>';
  const tabSel = h('select', 'blv-tabs');
  tabSel.title = 'Pestañas';
  const newTab = btn('', '+', 'Nueva pestaña');
  const closeTab = btn('', '×', 'Cerrar esta pestaña');
  const spacer = h('div', 'blv-spacer');
  const winBtn = btn('blv-desktop-only', '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="3" y="4" width="18" height="14" rx="2"/><path d="M8 21h8"/></svg>', 'Mostrar la ventana real del navegador');
  const mobBtn = btn('', '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="7" y="2" width="10" height="20" rx="2"/><path d="M11 18h2"/></svg>', 'Ver la página como en un teléfono');
  const expBtn = btn('blv-desktop-only', '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M15 3h6v6"/><path d="M9 21H3v-6"/><path d="M21 3l-7 7"/><path d="M3 21l7-7"/></svg>', 'Expandir a pantalla completa');
  const minBtn = btn('', '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4"><path d="M6 9l6 6 6-6"/></svg>', 'Minimizar como burbuja');
  const closeBtn = btn('', '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4"><path d="M18 6 6 18M6 6l12 12"/></svg>', 'Cerrar el panel (el navegador sigue abierto para el agente)');
  top.append(title, tabSel, newTab, closeTab, spacer, winBtn, mobBtn, expBtn, minBtn, closeBtn);

  const nav = h('form', 'blv-nav');
  const back = btn('', '‹', 'Atrás');
  const fwd = btn('', '›', 'Adelante');
  const rel = btn('', '⟳', 'Recargar');
  const url = h('input', 'blv-url');
  url.type = 'text';
  url.placeholder = 'Escribe una dirección o lo que quieras buscar';
  url.autocomplete = 'off';
  url.spellcheck = false;
  url.setAttribute('autocapitalize', 'off');
  url.setAttribute('enterkeyhint', 'go');
  const kbd = btn('blv-phone-only', '⌨', 'Teclado (escribir en la página)');
  nav.append(back, fwd, rel, url, kbd);

  const stage = h('div', 'blv-stage');
  const img = h('img', 'blv-screen');
  img.alt = 'Página del navegador';
  img.draggable = false;
  const msg = h('div', 'blv-msg', 'Abriendo el navegador…');
  const typer = h('textarea', 'blv-typer');      // recibe el teclado del teléfono
  typer.setAttribute('autocapitalize', 'off');
  typer.setAttribute('autocomplete', 'off');
  typer.spellcheck = false;
  typer.setAttribute('aria-label', 'Escribir en la página');
  stage.append(img, msg, typer);

  const foot = h('div', 'blv-foot');
  const stateTxt = h('span', 'blv-state', '');
  const power = btn('blv-power', 'Apagar navegador', 'Cierra el navegador (el agente lo vuelve a abrir cuando lo necesite)');
  foot.append(stateTxt, power);

  pane.append(grab, top, nav, stage, foot);
  ui = { pane, divider, tabSel, newTab, closeTab, winBtn, mobBtn, expBtn, minBtn, closeBtn, back, fwd, rel,
         url, kbd, stage, img, msg, typer, stateTxt, power, grab, nav };
  wire();
}

function place() {
  const container = document.getElementById('chat-container');
  if (!container || !container.parentNode) { document.body.appendChild(ui.pane); return; }
  const sidebar = document.getElementById('sidebar');
  const onLeft = sidebar && sidebar.classList.contains('right-side');
  ui.pane.classList.toggle('blv-left', !!onLeft);
  if (onLeft) {
    container.parentNode.insertBefore(ui.pane, container);
    container.parentNode.insertBefore(ui.divider, container);
  } else {
    container.after(ui.divider);
    ui.divider.after(ui.pane);
  }
  const w = parseInt(localStorage.getItem(WIDTH_KEY) || '', 10);
  if (w && !isPhone()) ui.pane.style.width = Math.max(320, Math.min(w, window.innerWidth - 320)) + 'px';
}

// ─── Abrir / cerrar / minimizar / expandir ───────────────────────────────────

export async function openBrowser() {
  if (!ui) build();
  if (Modals.isRegistered(BUBBLE_ID)) Modals.unregister(BUBBLE_ID);
  // El editor de documentos y el navegador usan el mismo lado: el editor queda como burbuja.
  if (document.getElementById('doc-editor-pane')) {
    try { (await import('./document.js')).closePanel('down'); } catch (_) {}
  }
  if (!ui.pane.isConnected) place();
  ui.pane.classList.remove('blv-hidden', 'blv-leaving');
  ui.divider.classList.remove('blv-hidden');
  document.body.classList.add('browser-view');
  isOpen = true;
  setMsg('Abriendo el navegador…');
  try {
    const st = await api('/start', {});
    applyStatus(st, true);
  } catch (e) {
    setMsg(e.message || 'No pude abrir el navegador.');
    return;
  }
  startStatusPolling();
  // En el teléfono, la página se ve como en un teléfono (si no, queda diminuta).
  if (isPhone() && !mobileView) await setMobileView(true, true);
  connect();
  if (!isPhone()) setTimeout(() => ui.pane.focus({ preventScroll: true }), 50);
}

let mobileAuto = false;   // la vista móvil la puso el panel (no la persona)

async function setMobileView(on, auto = false) {
  mobileView = on;
  mobileAuto = on && auto;
  ui.mobBtn.classList.toggle('active', on);
  const r = ui.stage.getBoundingClientRect();
  const w = Math.round(Math.max(360, Math.min(480, r.width || 412)));
  await action('mobile', { on, width: w, height: Math.round(Math.max(600, r.height || 860)) });
}

export function toggleBrowser() {
  if (Modals.isRegistered(BUBBLE_ID) && Modals.isMinimized(BUBBLE_ID)) { Modals.restore(BUBBLE_ID); return; }
  if (isOpen) closeBrowser(); else openBrowser();
}

function hidePane() {
  isOpen = false;
  disconnect();
  stopStatusPolling();
  if (!ui) return;
  // La vista móvil automática del teléfono no se queda puesta para el agente.
  if (mobileAuto) { mobileAuto = false; mobileView = false; ui.mobBtn.classList.remove('active'); action('mobile', { on: false }); }
  setFullscreen(false);
  ui.pane.classList.add('blv-hidden');
  ui.divider.classList.add('blv-hidden');
  document.body.classList.remove('browser-view');
  try { ui.typer.blur(); } catch (_) {}
}

export function closeBrowser() {
  hidePane();
  if (Modals.isRegistered(BUBBLE_ID)) Modals.unregister(BUBBLE_ID);
}

function minimizeBrowser() {
  hidePane();
  if (!Modals.isRegistered(BUBBLE_ID)) {
    Modals.register(BUBBLE_ID, {
      label: 'Navegador',
      icon: ICON,
      railBtnId: 'rail-browser',
      sidebarBtnId: 'tool-browser-btn',
      restoreFn: () => openBrowser(),
      closeFn: () => closeBrowser(),
    });
  }
  Modals.minimize(BUBBLE_ID);
}

function setFullscreen(on) {
  if (!ui) return;
  ui.pane.classList.toggle('blv-full', on);
  const chat = document.getElementById('chat-container');
  if (chat) chat.style.display = on ? 'none' : '';
  ui.divider.classList.toggle('blv-hidden', on);
  ui.expBtn.title = on ? 'Volver al tamaño normal' : 'Expandir a pantalla completa';
  ui.expBtn.classList.toggle('active', on);
  // El tamaño cambió: pide imágenes del nuevo tamaño.
  if (isOpen) setTimeout(connect, 220);
}

// ─── Transmisión ─────────────────────────────────────────────────────────────

function setMsg(text) {
  if (!ui) return;
  ui.msg.textContent = text || '';
  ui.msg.classList.toggle('blv-hidden', !text);
}

function disconnect() {
  if (es) { try { es.close(); } catch (_) {} es = null; }
  clearTimeout(retryTimer);
}

function connect() {
  if (!isOpen || !ui) return;
  disconnect();
  const r = ui.stage.getBoundingClientRect();
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  const w = Math.round(Math.max(320, Math.min(1600, r.width * dpr)));
  const hgt = Math.round(Math.max(320, Math.min(1400, r.height * dpr)));
  const q = isPhone() ? 55 : 65;
  const qs = new URLSearchParams({ w, h: hgt, q });
  if (target) qs.set('target', target);
  es = new EventSource(`${API}/api/browser-live/stream?${qs}`, { withCredentials: true });
  es.onmessage = (ev) => {
    let m;
    try { m = JSON.parse(ev.data); } catch (_) { return; }
    if (m.type === 'frame') {
      ui.img.src = 'data:image/jpeg;base64,' + m.data;
      if (m.w && m.h) meta = { w: m.w, h: m.h };
      setMsg('');
    } else if (m.type === 'tab') {
      target = m.id;
      if (m.url && document.activeElement !== ui.url) ui.url.value = cleanUrl(m.url);
      selectTabInList();
    } else if (m.type === 'nav') {
      if (document.activeElement !== ui.url) ui.url.value = cleanUrl(m.url);
    } else if (m.type === 'closed') {
      target = null;
      refreshStatus().then(connect);
    } else if (m.type === 'error') {
      setMsg('Se cortó la conexión con el navegador. Reintentando…');
    }
  };
  es.onerror = () => {
    if (!isOpen) return;
    disconnect();
    setMsg('Reconectando…');
    retryTimer = setTimeout(connect, 2000);
  };
}

function cleanUrl(u) { return u === 'about:blank' ? '' : (u || ''); }

// ─── Estado y pestañas ───────────────────────────────────────────────────────

function applyStatus(st, first) {
  if (!ui || !st) return;
  windowVisible = st.window === 'visible';
  ui.winBtn.classList.toggle('active', windowVisible);
  ui.winBtn.title = windowVisible ? 'Esconder la ventana real' : 'Mostrar la ventana real del navegador';
  ui.winBtn.style.display = st.headless ? 'none' : '';
  ui.stateTxt.textContent = st.linked_to_agent
    ? 'El agente usa este mismo navegador. Puedes tomar el control cuando quieras.'
    : 'Navegador de RUFFS';
  const tabs = st.tabs || [];
  const ids = new Set(tabs.map(t => t.id));
  // Pestaña nueva (p. ej. la abrió el agente) → se muestra esa.
  const fresh = !first ? tabs.filter(t => !knownTabs.has(t.id)) : [];
  knownTabs = ids;
  ui.tabSel.innerHTML = '';
  tabs.forEach((t, i) => {
    const o = document.createElement('option');
    o.value = t.id;
    o.textContent = `${i + 1}. ${t.title || cleanUrl(t.url) || 'Pestaña nueva'}`.slice(0, 60);
    ui.tabSel.appendChild(o);
  });
  if (fresh.length) {
    target = fresh[fresh.length - 1].id;
    connect();
  } else if (target && !ids.has(target)) {
    target = null;
    connect();
  }
  selectTabInList();
}

function selectTabInList() {
  if (ui && target) ui.tabSel.value = target;
}

async function refreshStatus() {
  try { applyStatus(await api('/status')); } catch (_) {}
}

function startStatusPolling() {
  stopStatusPolling();
  statusTimer = setInterval(() => { if (isOpen && !document.hidden) refreshStatus(); }, 2500);
}

function stopStatusPolling() { clearInterval(statusTimer); statusTimer = null; }

async function action(name, extra) {
  try { await api('/action', { target, action: name, ...(extra || {}) }); }
  catch (e) { setMsg(e.message); setTimeout(() => setMsg(''), 2500); }
}

// ─── Entrada: ratón, toque, teclado ──────────────────────────────────────────

function queue(ev) {
  pending.push(ev);
  if (!flushTimer) flushTimer = setTimeout(flush, 35);
}

async function flush() {
  flushTimer = null;
  const events = pending;
  pending = [];
  if (!events.length || !target) return;
  try { await api('/action', { target, action: 'input', events }); } catch (_) {}
}

function toPage(clientX, clientY) {
  const r = ui.img.getBoundingClientRect();
  if (!r.width || !r.height) return null;
  const x = (clientX - r.left) / r.width * meta.w;
  const y = (clientY - r.top) / r.height * meta.h;
  if (x < 0 || y < 0 || x > meta.w || y > meta.h) return null;
  return { x: Math.round(x), y: Math.round(y), scale: meta.w / r.width };
}

function mods(e) { return { ctrl: e.ctrlKey, shift: e.shiftKey, alt: e.altKey, meta: e.metaKey }; }

const BTN = ['left', 'middle', 'right'];
const SPECIAL = new Set(['Enter', 'Backspace', 'Tab', 'Escape', 'Delete', 'ArrowLeft', 'ArrowUp', 'ArrowRight',
  'ArrowDown', 'Home', 'End', 'PageUp', 'PageDown']);

function wireInput() {
  const img = ui.img;
  let lastMove = 0;
  let touch = null;

  img.addEventListener('contextmenu', (e) => e.preventDefault());
  img.addEventListener('pointerdown', (e) => {
    const p = toPage(e.clientX, e.clientY);
    if (!p) return;
    if (e.pointerType === 'touch' || e.pointerType === 'pen') {
      touch = { x: e.clientX, y: e.clientY, lx: e.clientX, ly: e.clientY, t: Date.now(), moved: false, id: e.pointerId };
      try { img.setPointerCapture(e.pointerId); } catch (_) {}
      return;
    }
    e.preventDefault();
    ui.pane.focus({ preventScroll: true });
    queue({ type: 'mouse', action: 'mouseMoved', x: p.x, y: p.y });
    queue({ type: 'mouse', action: 'mousePressed', x: p.x, y: p.y, button: BTN[e.button] || 'left',
            clickCount: e.detail || 1, ...mods(e) });
  });
  img.addEventListener('pointerup', (e) => {
    const p = toPage(e.clientX, e.clientY);
    if (touch && e.pointerId === touch.id) {
      const quick = Date.now() - touch.t < 600;
      if (!touch.moved && quick && p) {
        // Toque = clic
        queue({ type: 'mouse', action: 'mouseMoved', x: p.x, y: p.y });
        queue({ type: 'mouse', action: 'mousePressed', x: p.x, y: p.y, button: 'left', clickCount: 1 });
        queue({ type: 'mouse', action: 'mouseReleased', x: p.x, y: p.y, button: 'left', clickCount: 1 });
      }
      touch = null;
      return;
    }
    if (!p) return;
    queue({ type: 'mouse', action: 'mouseReleased', x: p.x, y: p.y, button: BTN[e.button] || 'left',
            clickCount: e.detail || 1, ...mods(e) });
  });
  img.addEventListener('pointercancel', () => { touch = null; });
  img.addEventListener('pointermove', (e) => {
    if (touch && e.pointerId === touch.id) {
      // Arrastrar con el dedo = desplazar la página.
      const dx = e.clientX - touch.lx, dy = e.clientY - touch.ly;
      if (Math.abs(e.clientX - touch.x) > 8 || Math.abs(e.clientY - touch.y) > 8) touch.moved = true;
      if (!touch.moved) return;
      touch.lx = e.clientX; touch.ly = e.clientY;
      const p = toPage(e.clientX, e.clientY);
      if (p) queue({ type: 'mouse', action: 'mouseWheel', x: p.x, y: p.y, deltaX: -dx * p.scale, deltaY: -dy * p.scale });
      e.preventDefault();
      return;
    }
    const now = Date.now();
    if (now - lastMove < 50) return;
    lastMove = now;
    const p = toPage(e.clientX, e.clientY);
    if (p) queue({ type: 'mouse', action: 'mouseMoved', x: p.x, y: p.y, ...mods(e) });
  });
  img.addEventListener('wheel', (e) => {
    const p = toPage(e.clientX, e.clientY);
    if (!p) return;
    e.preventDefault();
    const k = e.deltaMode === 1 ? 40 : (e.deltaMode === 2 ? 800 : 1);
    queue({ type: 'mouse', action: 'mouseWheel', x: p.x, y: p.y, deltaX: e.deltaX * k * p.scale, deltaY: e.deltaY * k * p.scale });
  }, { passive: false });

  // Teclado del PC: cuando el panel tiene el foco (no la barra de direcciones).
  ui.pane.addEventListener('keydown', (e) => {
    if (e.target === ui.url || e.target === ui.tabSel) return;
    if (e.target === ui.typer) return;   // lo maneja beforeinput
    if (e.isComposing) return;
    const k = e.key;
    if ((e.ctrlKey || e.metaKey) && (k === 'v' || k === 'V')) return;   // lo maneja paste
    if (SPECIAL.has(k) || ((e.ctrlKey || e.metaKey || e.altKey) && k.length === 1)) {
      queue({ type: 'key', key: k, code: e.code, ...mods(e) });
      e.preventDefault();
    } else if (k.length === 1) {
      queue({ type: 'text', text: k });
      e.preventDefault();
    }
  });
  ui.pane.addEventListener('paste', (e) => {
    if (e.target === ui.url) return;
    const t = (e.clipboardData && e.clipboardData.getData('text')) || '';
    if (t) { queue({ type: 'text', text: t }); e.preventDefault(); }
  });

  // Teclado del teléfono: un cuadro invisible que recibe lo escrito.
  ui.typer.addEventListener('beforeinput', (e) => {
    const t = e.inputType;
    if (t === 'insertText' || t === 'insertCompositionText' || t === 'insertReplacementText') {
      if (e.data) queue({ type: 'text', text: e.data });
    } else if (t === 'insertLineBreak' || t === 'insertParagraph') {
      queue({ type: 'key', key: 'Enter', code: 'Enter' });
    } else if (t === 'deleteContentBackward') {
      queue({ type: 'key', key: 'Backspace', code: 'Backspace' });
    } else if (t === 'deleteContentForward') {
      queue({ type: 'key', key: 'Delete', code: 'Delete' });
    }
    e.preventDefault();
  });
  ui.typer.addEventListener('input', () => { ui.typer.value = ''; });
  ui.typer.addEventListener('keydown', (e) => {
    if (SPECIAL.has(e.key) && e.key !== 'Backspace' && e.key !== 'Enter') {
      queue({ type: 'key', key: e.key, code: e.code });
      e.preventDefault();
    }
  });
}

// ─── Botones ─────────────────────────────────────────────────────────────────

function wireDivider() {
  let start = null;
  ui.divider.addEventListener('pointerdown', (e) => {
    if (isPhone()) return;
    start = { x: e.clientX, w: ui.pane.getBoundingClientRect().width };
    ui.divider.setPointerCapture(e.pointerId);
    document.body.classList.add('blv-resizing');
    e.preventDefault();
  });
  ui.divider.addEventListener('pointermove', (e) => {
    if (!start) return;
    const dx = e.clientX - start.x;
    const left = ui.pane.classList.contains('blv-left');
    const w = Math.max(320, Math.min(window.innerWidth - 320, start.w + (left ? dx : -dx)));
    ui.pane.style.width = w + 'px';
  });
  const end = () => {
    if (!start) return;
    start = null;
    document.body.classList.remove('blv-resizing');
    localStorage.setItem(WIDTH_KEY, String(Math.round(ui.pane.getBoundingClientRect().width)));
    connect();
  };
  ui.divider.addEventListener('pointerup', end);
  ui.divider.addEventListener('pointercancel', end);
  ui.divider.addEventListener('dblclick', () => setFullscreen(true));
}

function wireSwipeDown() {
  // En el teléfono, deslizar el asa hacia abajo minimiza (como las hojas del editor).
  let y0 = null;
  ui.grab.addEventListener('pointerdown', (e) => { y0 = e.clientY; ui.grab.setPointerCapture(e.pointerId); });
  ui.grab.addEventListener('pointerup', (e) => {
    if (y0 != null && e.clientY - y0 > 60) minimizeBrowser();
    y0 = null;
  });
}

function wire() {
  ui.closeBtn.addEventListener('click', closeBrowser);
  ui.minBtn.addEventListener('click', minimizeBrowser);
  ui.expBtn.addEventListener('click', () => setFullscreen(!ui.pane.classList.contains('blv-full')));
  ui.back.addEventListener('click', () => action('back'));
  ui.fwd.addEventListener('click', () => action('forward'));
  ui.rel.addEventListener('click', () => action('reload'));
  ui.nav.addEventListener('submit', (e) => {
    e.preventDefault();
    const v = ui.url.value.trim();
    if (!v) return;
    action('navigate', { url: v });
    ui.url.blur();
    ui.pane.focus({ preventScroll: true });
  });
  ui.tabSel.addEventListener('change', () => { target = ui.tabSel.value; connect(); });
  ui.newTab.addEventListener('click', async () => {
    try {
      const t = await api('/tabs/new', {});
      knownTabs.add(t.id);
      target = t.id;
      await refreshStatus();
      connect();
      ui.url.value = '';
      ui.url.focus();
    } catch (e) { setMsg(e.message); }
  });
  ui.closeTab.addEventListener('click', async () => {
    if (!target) return;
    const old = target;
    target = null;
    try { await api('/tabs/close', { target: old }); } catch (_) {}
    await refreshStatus();
    connect();
  });
  ui.winBtn.addEventListener('click', async () => {
    try { const r = await api('/window', { visible: !windowVisible }); applyStatus({ ...(await api('/status')), window: r.window }); }
    catch (e) { setMsg(e.message); }
  });
  ui.mobBtn.addEventListener('click', async () => {
    await setMobileView(!mobileView);
    setTimeout(connect, 300);
  });
  ui.kbd.addEventListener('click', () => {
    ui.typer.value = '';
    ui.typer.focus();
  });
  ui.power.addEventListener('click', async () => {
    if (!confirm('¿Apagar el navegador? Se cierran sus pestañas. El agente lo vuelve a abrir si lo necesita.')) return;
    try { await api('/stop', {}); } catch (_) {}
    closeBrowser();
  });
  wireInput();
  wireDivider();
  wireSwipeDown();
  window.addEventListener('resize', debounce(() => { if (isOpen) connect(); }, 400));
  document.addEventListener('visibilitychange', () => {
    if (!isOpen) return;
    if (document.hidden) disconnect(); else connect();
  });
  // Si se abre el editor de documentos (mismo lado), el navegador pasa a burbuja.
  const host = document.getElementById('chat-container')?.parentNode;
  if (host) {
    new MutationObserver(() => {
      if (isOpen && document.getElementById('doc-editor-pane')) minimizeBrowser();
    }).observe(host, { childList: true });
  }
}

function debounce(fn, ms) {
  let t = null;
  return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); };
}

window.ruffsBrowser = { open: openBrowser, close: closeBrowser, toggle: toggleBrowser };
