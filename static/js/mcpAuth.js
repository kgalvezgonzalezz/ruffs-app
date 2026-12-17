// RUFFS: «Autorizar» de los MCP remotos (trii…). Abre la página del servicio,
// donde el usuario inicia sesión, y espera a que el servidor quede conectado.
export function authorizeButton(srv, cls) {
  if (!srv.remote_oauth) {
    return `<a href="/api/mcp/oauth/authorize/${srv.id}" target="_blank" class="${cls}" style="background:var(--red);color:#fff;text-decoration:none">Authorize</a>`;
  }
  return `<button type="button" class="${cls}" data-mcp-authorize="${srv.id}" style="background:var(--accent,#6d5cff);color:#fff">Autorizar</button>`;
}

export async function authorizeRemote(id, say, done) {
  const isLocal = ['localhost', '127.0.0.1', '[::1]'].includes(location.hostname);
  if (!isLocal) {
    // Desde el teléfono, la vuelta a «localhost» no llega a RUFFS: página para pegarla.
    window.open(`/api/mcp/oauth/remote-authorize/${id}`, '_blank');
    say('Sigue los pasos en la página que se abrió.');
  } else {
    say('Abriendo la página del servicio…');
    const r = await fetch(`/api/mcp/oauth/remote-start/${id}`, { method: 'POST', credentials: 'same-origin' });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) { say(d.detail || 'No se pudo iniciar la autorización', true); return; }
    if (d.auth_url) {
      window.open(d.auth_url, '_blank', 'noopener');
      say('Inicia sesión en la página que se abrió. RUFFS no ve tu contraseña.');
    }
  }
  const end = Date.now() + 5 * 60 * 1000;
  const tick = async () => {
    if (Date.now() > end) { say('La autorización venció. Vuelve a pulsar «Autorizar».', true); return; }
    try {
      const list = await (await fetch('/api/mcp/servers', { credentials: 'same-origin' })).json();
      const s = list.find(x => x.id === id);
      if (s && s.status === 'connected') { say(`Conectado (${s.tool_count} herramientas)`); if (done) done(); return; }
    } catch (_) { /* se reintenta */ }
    setTimeout(tick, 2500);
  };
  setTimeout(tick, 2500);
}

export function bindAuthorize(root, say, done) {
  root.querySelectorAll('[data-mcp-authorize]').forEach(b => b.addEventListener('click', (e) => {
    e.stopPropagation();
    authorizeRemote(b.dataset.mcpAuthorize, say, done).catch(err => say(err.message, true));
  }));
}
