// RUFFS: «Más herramientas → Integraciones»: encender o apagar cada integración
// (servidor MCP) solo en el chat abierto, al estilo del menú de plugins.
// Lo apagado aquí no lo ve el agente en ESTE chat; los demás chats no cambian.

import settingsModule from './settings.js';

let _panel = null;
let _trigger = null;
let _menu = null;
let _loading = false;

function _esc(s) {
  return String(s == null ? '' : s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

function _sessionId() {
  try { return window.sessionModule && window.sessionModule.getCurrentSessionId(); } catch (_) { return null; }
}

function _position() {
  if (!_panel || _panel.hidden || !_trigger) return;
  const r = _trigger.getBoundingClientRect();
  const w = _panel.offsetWidth || 280;
  const h = _panel.offsetHeight || 200;
  const vw = window.innerWidth, vh = window.innerHeight;
  let left = r.right + 6;
  if (left + w > vw - 8) left = Math.max(8, r.left);          // sin espacio a la derecha: encima
  let top = r.bottom - h;
  if (left === Math.max(8, r.left)) top = r.top - h - 6;
  top = Math.max(8, Math.min(top, vh - h - 8));
  _panel.style.left = left + 'px';
  _panel.style.top = top + 'px';
}

function _setStatus(msg) {
  const st = _panel && _panel.querySelector('.integ-status');
  if (st) { st.textContent = msg || ''; st.hidden = !msg; }
}

function _render(servers) {
  const list = _panel.querySelector('.integ-list');
  const search = _panel.querySelector('.integ-search');
  search.hidden = servers.length < 7;
  if (!servers.length) {
    list.innerHTML = '<div class="integ-empty">No hay integraciones activas. Agrégalas en Administrar integraciones.</div>';
    return;
  }
  list.innerHTML = servers.map(s => {
    const letter = _esc((s.name || '?').trim().charAt(0).toUpperCase());
    const off = s.status && s.status !== 'connected';
    const hint = off ? '<span class="vis-hint">sin conexión</span>' : '';
    return `<label class="vis-row integ-row" data-name="${_esc((s.name || '').toLowerCase())}" title="${_esc(s.name)}${s.tool_count ? ' · ' + s.tool_count + ' herramientas' : ''}">
      <span class="vis-icon"><span class="integ-letter">${letter}</span></span>
      <span class="vis-label">${_esc(s.name)} ${hint}</span>
      <input type="checkbox" data-server="${_esc(s.id)}" ${s.on ? 'checked' : ''}><span class="vis-switch"></span>
    </label>`;
  }).join('');
  list.querySelectorAll('input[type="checkbox"]').forEach(chk => {
    chk.addEventListener('change', async () => {
      const sid = _sessionId();
      if (!sid) return;
      const want = chk.checked;
      try {
        const r = await fetch(`/api/mcp/chat/${encodeURIComponent(sid)}`, {
          method: 'POST', credentials: 'same-origin',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ server_id: chk.dataset.server, enabled: want }),
        });
        if (!r.ok) throw new Error(String(r.status));
        _setStatus('');
        _markTrigger();
      } catch (_) {
        chk.checked = !want;
        _setStatus('No se pudo guardar. Intenta de nuevo.');
      }
    });
  });
}

function _markTrigger() {
  if (!_trigger || !_panel) return;
  const off = _panel.querySelectorAll('.integ-list input[type="checkbox"]:not(:checked)').length;
  const badge = _trigger.querySelector('.integ-off-count');
  if (badge) {
    badge.textContent = off ? String(off) : '';
    badge.title = off ? `${off} integraci${off === 1 ? 'ón apagada' : 'ones apagadas'} en este chat` : '';
    badge.hidden = !off;
  }
}

async function _load() {
  if (_loading) return;
  const list = _panel.querySelector('.integ-list');
  const sid = _sessionId();
  if (!sid) {
    list.innerHTML = '<div class="integ-empty">Escribe el primer mensaje del chat y luego elige sus integraciones.</div>';
    return;
  }
  _loading = true;
  list.innerHTML = '<div class="integ-empty">Cargando…</div>';
  try {
    const r = await fetch(`/api/mcp/chat/${encodeURIComponent(sid)}`, { credentials: 'same-origin' });
    if (r.status === 403) {
      list.innerHTML = '<div class="integ-empty">Solo quien administra RUFFS puede cambiar las integraciones.</div>';
      return;
    }
    const d = await r.json();
    _render(d.servers || []);
    _markTrigger();
  } catch (_) {
    list.innerHTML = '<div class="integ-empty">No se pudieron cargar las integraciones.</div>';
  } finally {
    _loading = false;
    _position();
  }
}

function _build() {
  _panel = document.createElement('div');
  _panel.className = 'integ-panel';
  _panel.hidden = true;
  _panel.innerHTML = `
    <div class="integ-head">Integraciones de este chat</div>
    <input type="search" class="integ-search" placeholder="Buscar integraciones" hidden>
    <div class="integ-list"></div>
    <div class="integ-status" hidden></div>
    <button type="button" class="integ-manage">
      <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06A1.65 1.65 0 0 0 4.68 15a1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06A1.65 1.65 0 0 0 9 4.68a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06A1.65 1.65 0 0 0 19.4 9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z"/></svg>
      <span>Administrar integraciones</span><span class="integ-arrow">↗</span>
    </button>`;
  _panel.addEventListener('pointerdown', (e) => {
    if (!e.target.closest('input[type="search"]')) e.preventDefault();   // no robar el foco del cuadro de mensaje
  });
  _panel.querySelector('.integ-search').addEventListener('input', (e) => {
    const q = e.target.value.trim().toLowerCase();
    _panel.querySelectorAll('.integ-row').forEach(row => { row.hidden = q && !row.dataset.name.includes(q); });
  });
  _panel.querySelector('.integ-manage').addEventListener('click', () => {
    _close();
    const plus = document.getElementById('overflow-plus-btn');
    if (plus && _menu && !_menu.classList.contains('hidden')) plus.click();   // cierra el menú
    try { settingsModule.open('integrations'); } catch (_) {}
  });
  // Va en <body>: dentro del menú (que usa backdrop-filter) «fixed» se mediría
  // desde el menú y la lista quedaba fuera de pantalla. Un clic aquí no debe
  // llegar al documento, que cerraría el menú por «clic afuera».
  _panel.addEventListener('click', (e) => e.stopPropagation());
  document.body.appendChild(_panel);
}

function _open() {
  if (!_panel) _build();
  _panel.hidden = false;
  _trigger.classList.add('active-sub');
  _trigger.setAttribute('aria-expanded', 'true');
  _position();
  _load();
}

function _close() {
  if (!_panel || _panel.hidden) return;
  _panel.hidden = true;
  _trigger.classList.remove('active-sub');
  _trigger.setAttribute('aria-expanded', 'false');
}

export function initChatIntegrations() {
  _trigger = document.getElementById('overflow-integrations-btn');
  _menu = document.getElementById('overflow-menu');
  if (!_trigger || !_menu || _trigger.dataset.wired) return;
  _trigger.dataset.wired = '1';
  _trigger.addEventListener('pointerdown', (e) => e.preventDefault());
  _trigger.addEventListener('click', (e) => {
    e.stopPropagation();
    if (_panel && !_panel.hidden) _close(); else _open();
  });
  // Al cerrar el menú «Más herramientas», se cierra también la lista.
  new MutationObserver(() => {
    if (_menu.classList.contains('hidden') || _menu.classList.contains('closing')) _close();
  }).observe(_menu, { attributes: true, attributeFilter: ['class'] });
  window.addEventListener('resize', _position);
}

export default { initChatIntegrations };
