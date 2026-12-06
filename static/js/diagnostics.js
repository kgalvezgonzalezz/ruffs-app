// RUFFS: Ajustes → Diagnóstico. Pide /api/health/report y lo muestra por
// secciones con ✓ / ! / ✗. Se carga solo al abrir la pestaña (import dinámico).

const ICON = { ok: '✓', warn: '!', error: '✗', off: '–' };
let _last = null;
let _busy = false;

function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text != null) e.textContent = text;
  return e;
}

function asText(r) {
  const lines = [`RUFFS ${r.app.version} · ${r.app.system} · Python ${r.app.python} · encendido ${r.app.uptime}`,
    `Revisado: ${r.checked_at}`, ''];
  for (const s of r.sections) {
    lines.push(`## ${s.title}`);
    for (const i of s.items) lines.push(`[${ICON[i.status] || '?'}] ${i.name}: ${i.detail || ''}`);
    lines.push('');
  }
  if (r.recent_errors.length) {
    lines.push('## Errores recientes');
    for (const e of r.recent_errors) lines.push(`${e.time} ${e.level} ${e.where}: ${e.message}`);
  }
  return lines.join('\n');
}

function draw(panel, r) {
  panel.innerHTML = '';
  const card = el('div', 'admin-card diag-card');
  const head = el('div', 'diag-head');
  const title = el('h2', '', 'Diagnóstico');
  const { errors, warnings } = r.summary;
  const badge = el('span', 'diag-summary ' + (errors ? 'error' : warnings ? 'warn' : 'ok'),
    errors ? `${errors} ${errors === 1 ? 'problema' : 'problemas'}` + (warnings ? ` · ${warnings} ${warnings === 1 ? 'aviso' : 'avisos'}` : '')
      : warnings ? `Todo funciona · ${warnings} ${warnings === 1 ? 'aviso' : 'avisos'}` : 'Todo funciona');
  title.appendChild(badge);
  const actions = el('div', 'diag-actions');
  const again = el('button', 'admin-btn-add', 'Volver a revisar');
  again.addEventListener('click', () => load(panel, true));
  const copy = el('button', 'admin-btn-add', 'Copiar informe');
  copy.addEventListener('click', async () => {
    try { await navigator.clipboard.writeText(asText(r)); copy.textContent = 'Copiado'; }
    catch { copy.textContent = 'No se pudo copiar'; }
    setTimeout(() => { copy.textContent = 'Copiar informe'; }, 1800);
  });
  actions.append(again, copy);
  head.append(title, actions);
  card.appendChild(head);
  card.appendChild(el('div', 'admin-toggle-sub',
    `RUFFS ${r.app.version} · ${r.app.system} · encendido hace ${r.app.uptime} · revisado ${r.checked_at}`));

  for (const s of r.sections) {
    const sec = el('div', 'diag-section');
    sec.appendChild(el('h3', '', s.title));
    for (const i of s.items) {
      const row = el('div', 'diag-row diag-' + i.status);
      row.appendChild(el('span', 'diag-icon', ICON[i.status] || '?'));
      const txt = el('div', 'diag-text');
      txt.appendChild(el('div', 'diag-name', i.name));
      if (i.detail) txt.appendChild(el('div', 'diag-detail', i.detail + (i.when ? ` · ${i.when}` : '')));
      row.appendChild(txt);
      sec.appendChild(row);
    }
    card.appendChild(sec);
  }

  const errs = el('details', 'diag-section diag-errors');
  errs.appendChild(el('summary', '', `Errores y avisos recientes (${r.recent_errors.length})`));
  if (!r.recent_errors.length) errs.appendChild(el('div', 'diag-detail', 'Nada desde que RUFFS arrancó.'));
  for (const e of r.recent_errors) {
    const row = el('div', 'diag-log ' + (e.level === 'ERROR' || e.level === 'CRITICAL' ? 'diag-error' : 'diag-warn'));
    row.appendChild(el('span', 'diag-log-time', e.time));
    row.appendChild(el('span', 'diag-log-msg', `${e.where}: ${e.message}`));
    errs.appendChild(row);
  }
  card.appendChild(errs);
  panel.appendChild(card);
}

async function load(panel, force) {
  if (_busy) return;
  if (_last && !force) { draw(panel, _last); return; }
  _busy = true;
  panel.innerHTML = '';
  const wait = el('div', 'admin-card diag-card');
  wait.appendChild(el('h2', '', 'Diagnóstico'));
  wait.appendChild(el('div', 'admin-toggle-sub', 'Revisando conexiones, modelos, servidores MCP y tareas…'));
  panel.appendChild(wait);
  try {
    const res = await fetch('/api/health/report', { credentials: 'same-origin' });
    if (!res.ok) throw new Error('HTTP ' + res.status);
    _last = await res.json();
    draw(panel, _last);
  } catch (e) {
    wait.appendChild(el('div', 'diag-detail', 'No se pudo revisar: ' + e.message));
  } finally {
    _busy = false;
  }
}

/** Dibuja el diagnóstico (usa el último si ya se revisó en esta sesión). */
export function render(panel) {
  return load(panel, false);
}
