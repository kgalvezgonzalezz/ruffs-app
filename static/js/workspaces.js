// RUFFS: espacios de trabajo por proyecto («Universidad», «Trabajo»…).
//
// Selector arriba de la lista de chats. Con un espacio elegido:
//   * la lista muestra solo los chats de ese espacio;
//   * lo nuevo (chats, documentos, memorias) se crea en ese espacio (app.js
//     manda la cabecera X-Ruffs-Workspace);
//   * la Biblioteca muestra sus documentos y el Cerebro sus memorias + las
//     generales.
// «Todos» = sin filtro. El agente usa el espacio del chat en que está.

const API = window.location.origin;
const KEY = 'ruffs-workspace';
let list = [];
let root = null;

function h(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text != null) e.textContent = text;
  return e;
}

export function active() {
  try { return localStorage.getItem(KEY) || ''; } catch (_) { return ''; }
}
export function workspaces() { return list.slice(); }
export function byId(id) { return list.find(w => w.id === id) || null; }

function setActive(id) {
  try { id ? localStorage.setItem(KEY, id) : localStorage.removeItem(KEY); } catch (_) { /* nada */ }
  render();
  window.sessionModule?.renderSessionList?.();
  window.dispatchEvent(new CustomEvent('ruffs-workspace-change', { detail: { id } }));
}

async function api(method, path, body) {
  const r = await fetch(API + '/api' + path, {
    method, credentials: 'same-origin',
    headers: body ? { 'Content-Type': 'application/json' } : undefined,
    body: body ? JSON.stringify(body) : undefined,
  });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.detail || ('HTTP ' + r.status));
  return data;
}

async function refresh() {
  try { list = (await api('GET', '/workspaces')).workspaces || []; } catch (_) { list = []; }
  if (active() && !byId(active())) setActive('');   // se borró en otro dispositivo
  render();
}

function closeMenu() { root?.querySelector('.ws-menu')?.remove(); }

function inlineInput(menu, placeholder, initial, onOk) {
  menu.querySelectorAll('.ws-inline').forEach(n => n.remove());
  const row = h('div', 'ws-inline');
  const input = h('input');
  input.placeholder = placeholder;
  input.value = initial || '';
  input.maxLength = 40;
  const ok = h('button', 'ws-ok', 'OK');
  const go = async () => {
    const v = input.value.trim();
    if (!v) return;
    try { await onOk(v); } catch (e) { window.uiModule?.showToast?.(e.message); }
  };
  ok.addEventListener('click', go);
  input.addEventListener('keydown', (e) => { if (e.key === 'Enter') go(); if (e.key === 'Escape') closeMenu(); });
  row.append(input, ok);
  menu.appendChild(row);
  input.focus();
}

function openMenu() {
  if (root.querySelector('.ws-menu')) { closeMenu(); return; }
  const menu = h('div', 'ws-menu');
  const item = (label, color, on, isActive) => {
    const b = h('button', 'ws-item' + (isActive ? ' active' : ''));
    const dot = h('span', 'ws-dot');
    dot.style.background = color || 'transparent';
    if (!color) dot.classList.add('ws-dot-all');
    b.append(dot, h('span', 'ws-name', label));
    b.addEventListener('click', on);
    menu.appendChild(b);
  };
  item('Todos los chats', '', () => { setActive(''); closeMenu(); }, !active());
  list.forEach(w => item(w.name, w.color, () => { setActive(w.id); closeMenu(); }, active() === w.id));
  menu.appendChild(h('div', 'ws-sep'));
  const add = h('button', 'ws-item ws-action', '+ Nuevo espacio');
  add.addEventListener('click', () => inlineInput(menu, 'Nombre (p. ej. Universidad)', '', async (name) => {
    const ws = (await api('POST', '/workspaces', { name })).workspace;
    list.push(ws);
    setActive(ws.id);
    closeMenu();
    window.uiModule?.showToast?.(`Espacio «${ws.name}» creado: los chats nuevos quedarán ahí`);
  }));
  menu.appendChild(add);
  const cur = byId(active());
  if (cur) {
    const ren = h('button', 'ws-item ws-action', 'Renombrar «' + cur.name + '»');
    ren.addEventListener('click', () => inlineInput(menu, 'Nuevo nombre', cur.name, async (name) => {
      Object.assign(cur, (await api('PATCH', '/workspaces/' + cur.id, { name })).workspace);
      render();
      closeMenu();
    }));
    const del = h('button', 'ws-item ws-action ws-danger', 'Borrar «' + cur.name + '»');
    del.title = 'Sus chats, documentos y memorias pasan a «general» (no se borran)';
    del.addEventListener('click', async () => {
      if (!confirm(`¿Borrar el espacio «${cur.name}»? Sus chats, documentos y memorias NO se borran: pasan a «Todos».`)) return;
      try {
        await api('DELETE', '/workspaces/' + cur.id);
        list = list.filter(w => w.id !== cur.id);
        setActive('');
        await window.sessionModule?.loadSessions?.();
      } catch (e) { window.uiModule?.showToast?.(e.message); }
      closeMenu();
    });
    menu.append(ren, del);
  }
  root.appendChild(menu);
}

function render() {
  if (!root) return;
  const btn = root.querySelector('.ws-current');
  const cur = byId(active());
  btn.innerHTML = '';
  const dot = h('span', 'ws-dot');
  if (cur) dot.style.background = cur.color; else dot.classList.add('ws-dot-all');
  btn.append(dot, h('span', 'ws-name', cur ? cur.name : 'Todos los chats'), h('span', 'ws-caret', '▾'));
  btn.title = cur ? `Espacio «${cur.name}»: ves sus chats, documentos y memorias` : 'Espacios de trabajo: separa chats, documentos y memorias por proyecto';
}

/** Mover un chat a un espacio ('' = general). */
export async function moveSession(sessionId, wsId) {
  await api('POST', `/session/${encodeURIComponent(sessionId)}/workspace`, { workspace: wsId || '' });
}

export async function init() {
  const section = document.getElementById('sessions-section');
  if (!section || document.getElementById('ws-switcher')) return;
  if (!document.getElementById('ws-css')) {
    const st = document.createElement('style');
    st.id = 'ws-css';
    st.textContent = `
      #ws-switcher { position: relative; margin: 4px 8px 2px; }
      #ws-switcher .ws-current { width: 100%; display: flex; align-items: center; gap: 8px; padding: 6px 10px; border-radius: 8px;
        border: 1px solid color-mix(in srgb, var(--border) 70%, transparent); background: color-mix(in srgb, var(--fg) 4%, transparent);
        color: var(--fg); font: inherit; font-size: 12.5px; cursor: pointer; text-align: left; }
      #ws-switcher .ws-current:hover { background: color-mix(in srgb, var(--fg) 8%, transparent); }
      #ws-switcher .ws-name { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
      #ws-switcher .ws-caret { opacity: .6; font-size: 11px; }
      #ws-switcher .ws-dot { width: 9px; height: 9px; border-radius: 50%; flex: none; }
      #ws-switcher .ws-dot-all { background: conic-gradient(#6366f1, #10b981, #f59e0b, #ef4444, #6366f1) !important; }
      #ws-switcher .ws-menu { position: absolute; left: 0; right: 0; top: calc(100% + 4px); z-index: 60; padding: 4px;
        background: var(--panel, var(--bg)); border: 1px solid var(--border); border-radius: 8px; box-shadow: 0 8px 24px rgba(0,0,0,.35); }
      #ws-switcher .ws-item { width: 100%; display: flex; align-items: center; gap: 8px; padding: 6px 8px; border: 0; border-radius: 6px;
        background: transparent; color: var(--fg); font: inherit; font-size: 12.5px; cursor: pointer; text-align: left; }
      #ws-switcher .ws-item:hover, #ws-switcher .ws-item.active { background: color-mix(in srgb, var(--fg) 9%, transparent); }
      #ws-switcher .ws-action { opacity: .85; }
      #ws-switcher .ws-danger { color: #e05d5d; }
      #ws-switcher .ws-sep { height: 1px; margin: 4px 2px; background: var(--border); }
      #ws-switcher .ws-inline { display: flex; gap: 4px; padding: 4px; }
      #ws-switcher .ws-inline input { flex: 1; min-width: 0; padding: 5px 7px; border-radius: 6px; border: 1px solid var(--border);
        background: var(--bg); color: var(--fg); font: inherit; font-size: 12.5px; }
      #ws-switcher .ws-ok { border: 0; border-radius: 6px; padding: 0 10px; background: var(--accent, #6366f1); color: #fff; cursor: pointer; }
      .session-ws-dot { display: inline-block; width: 7px; height: 7px; border-radius: 50%; margin-right: 6px; vertical-align: 1px; flex: none; }
    `;
    document.head.appendChild(st);
  }
  root = h('div');
  root.id = 'ws-switcher';
  const btn = h('button', 'ws-current');
  btn.type = 'button';
  btn.addEventListener('click', (e) => { e.stopPropagation(); openMenu(); });
  root.appendChild(btn);
  section.parentNode.insertBefore(root, section);
  document.addEventListener('click', (e) => { if (root && !root.contains(e.target)) closeMenu(); });
  render();
  await refresh();
  window.sessionModule?.renderSessionList?.();
}

window.ruffsWorkspaces = { active, workspaces, byId, moveSession, refresh };
