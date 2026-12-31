// RUFFS: códigos de recuperación (Ajustes → Cuenta), ayuda del administrador
// (Ajustes → Usuarios) y aviso cuando la contraseña se cambió sin la anterior.

import uiModule from './ui.js';

const esc = (s) => uiModule.esc(s);

async function api(ruta, cuerpo) {
  const r = await fetch('/api/auth/' + ruta, cuerpo === undefined
    ? { credentials: 'same-origin' }
    : { method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(cuerpo) });
  const d = await r.json().catch(() => ({}));
  if (!r.ok) {
    throw new Error({
      'Current password is incorrect': 'La contraseña no es correcta',
      'Invalid 2FA code': 'El código de la verificación en dos pasos no es correcto',
      'User not found': 'Esa cuenta ya no existe',
    }[d.detail] || (typeof d.detail === 'string' ? d.detail : 'No se pudo completar'));
  }
  return d;
}

const fecha = (s) => new Date(s * 1000).toLocaleString('es', { dateStyle: 'medium', timeStyle: 'short' });
const FORMAS = {
  equipo: () => 'confirmando la identidad en este equipo',
  terminal: () => 'con el comando de terminal',
  codigo: () => 'con un código de recuperación',
  admin: (de) => `con un código que creó el administrador «${de || '?'}»`,
};
const describir = (u) => `el ${fecha(u.cuando)}, ${(FORMAS[u.forma] || FORMAS.codigo)(u.de)}`;

/** Diálogo propio. `hacer` recibe el diálogo; se cierra con cerrar(). */
function dialogo(titulo, html, { alCerrar } = {}) {
  const previo = document.activeElement;
  const capa = document.createElement('div');
  capa.className = 'modal rec-dialogo';
  capa.innerHTML = `
    <div class="modal-content styled-confirm-box" role="dialog" aria-modal="true" aria-label="${esc(titulo)}" style="width:min(440px,94vw);">
      <div class="modal-header"><h4>${esc(titulo)}</h4></div>
      <div class="modal-body">${html}</div>
    </div>`;
  function cerrar() {
    document.removeEventListener('keydown', tecla, true);
    capa.remove();
    try { previo?.focus?.(); } catch { /* ya no está */ }
    alCerrar?.();
  }
  function tecla(e) {
    if (e.key === 'Escape') { e.preventDefault(); e.stopImmediatePropagation(); cerrar(); return; }
    if (e.key !== 'Tab') return;
    const f = [...capa.querySelectorAll('input:not([disabled]),button:not([disabled])')];
    const i = f.indexOf(document.activeElement);
    e.preventDefault();
    f[(i + (e.shiftKey ? -1 : 1) + f.length) % f.length]?.focus();
  }
  document.addEventListener('keydown', tecla, true);
  document.body.appendChild(capa);
  return { capa, cerrar, $: (s) => capa.querySelector(s) };
}

const CAMPO = 'width:100%;box-sizing:border-box;padding:8px 10px;margin:4px 0 10px;background:var(--bg);border:1px solid var(--border);border-radius:6px;color:var(--fg);font:inherit;font-size:14px;';
const CAJA = 'font-family:ui-monospace,Consolas,monospace;font-size:14px;line-height:1.9;letter-spacing:.5px;padding:10px 12px;background:var(--bg);border:1px solid var(--border);border-radius:6px;margin:8px 0 12px;user-select:text;text-align:center;overflow-wrap:anywhere;';

/** Pide la contraseña (y la 2FA) y ejecuta `accion`; devuelve lo que ella devuelva, o null. */
async function confirmarContrasena(titulo, texto, accion) {
  const dosPasos = (await api('2fa/status').catch(() => ({}))).enabled;
  return new Promise((listo) => {
    let resultado = null;
    const d = dialogo(titulo, `
      <form>
        <p style="margin:0 0 10px;line-height:1.5;">${esc(texto)}</p>
        <label style="font-size:12px;">Tu contraseña<input name="clave" type="password" autocomplete="current-password" required style="${CAMPO}"></label>
        ${dosPasos ? `<label style="font-size:12px;">Código de la verificación en dos pasos<input name="codigo" type="text" autocomplete="one-time-code" maxlength="8" required style="${CAMPO}"></label>` : ''}
        <div role="alert" data-error style="color:var(--color-error,#e55);font-size:12px;min-height:16px;"></div>
        <div class="modal-footer" style="padding:8px 0 0;">
          <button type="button" class="confirm-btn confirm-btn-secondary" data-no>Cancelar</button>
          <button type="submit" class="confirm-btn confirm-btn-primary">Continuar</button>
        </div>
      </form>`, { alCerrar: () => listo(resultado) });
    const form = d.$('form');
    form.clave.focus();
    d.$('[data-no]').addEventListener('click', d.cerrar);
    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      const b = d.$('[type="submit"]');
      if (b.disabled) return;
      b.disabled = true;
      d.$('[data-error]').textContent = '';
      try {
        resultado = await accion({ password: form.clave.value, totp_code: form.codigo?.value.trim() || '' });
        d.cerrar();
      } catch (err) {
        d.$('[data-error]').textContent = err.message;
        b.disabled = false;
      }
    });
  });
}

function descargar(usuario, codigos) {
  const texto = `RUFFS — códigos de recuperación de «${usuario}»\r\nCreados el ${new Date().toLocaleDateString('es')}. Cada uno sirve una sola vez.\r\n`
    + 'Úsalos en la pantalla de acceso: «¿Olvidaste tu contraseña?» → «Tengo un código».\r\n\r\n' + codigos.join('\r\n') + '\r\n';
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob([texto], { type: 'text/plain;charset=utf-8' }));
  a.download = 'codigos-recuperacion-RUFFS.txt';
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 5000);
}

/** Tarjeta de Ajustes → Cuenta. */
export async function pintarCodigos(zona) {
  if (!zona) return;
  let e;
  try { e = await api('recovery/status'); } catch (_) {
    zona.innerHTML = '<div style="font-size:12px;opacity:.6;">No se pudo cargar</div>';
    return;
  }
  const hay = e.quedan > 0;
  const estado = hay
    ? `<span style="color:var(--color-save-green,#4caf50);font-weight:600;">✓ ${e.quedan === 1 ? 'Te queda 1 código' : `Te quedan ${e.quedan} códigos`}</span>`
    : `<span style="color:var(--color-warning,#e0a030);font-weight:600;">${e.creados ? 'Ya no te quedan códigos' : 'Aún no tienes códigos'}</span>`;
  zona.innerHTML = `
    <div style="font-size:12px;margin-bottom:6px;">${estado}</div>
    <div style="font-size:12px;opacity:.7;line-height:1.5;margin-bottom:8px;">Si olvidas tu contraseña, uno de estos códigos te deja elegir otra desde cualquier dispositivo. Guárdalos fuera de RUFFS: en papel o en un gestor de contraseñas.</div>
    ${e.ultimo ? `<div style="font-size:11px;opacity:.6;margin-bottom:8px;">Último restablecimiento: ${esc(describir(e.ultimo))}.</div>` : ''}
    <div class="settings-row" style="justify-content:flex-end;"><button class="admin-btn-add" type="button">${hay ? 'Crear códigos nuevos' : 'Crear códigos'}</button></div>`;
  zona.querySelector('button').addEventListener('click', async () => {
    const codigos = await confirmarContrasena('Códigos de recuperación',
      hay ? 'Confirma que eres tú. Los códigos que ya tienes dejarán de servir.' : 'Confirma que eres tú para crear los códigos.',
      async (c) => (await api('recovery/codes', c)).codes);
    if (!codigos) return;
    const d = dialogo('Guarda estos códigos ahora', `
      <p style="margin:0;line-height:1.5;">No se volverán a mostrar. Cada uno sirve una sola vez.</p>
      <div style="${CAJA}">${codigos.map(c => `<div>${esc(c)}</div>`).join('')}</div>
      <div class="modal-footer" style="padding:0;flex-wrap:wrap;">
        <button type="button" class="confirm-btn confirm-btn-secondary" data-copiar>Copiar</button>
        <button type="button" class="confirm-btn confirm-btn-secondary" data-bajar>Descargar</button>
        <button type="button" class="confirm-btn confirm-btn-primary" data-ok>Ya los guardé</button>
      </div>`, { alCerrar: () => pintarCodigos(zona) });
    const usuario = document.getElementById('settings-account-username')?.textContent || '';
    d.$('[data-copiar]').addEventListener('click', () => uiModule.copyToClipboard(codigos.join('\n')));
    d.$('[data-bajar]').addEventListener('click', () => descargar(usuario, codigos));
    d.$('[data-ok]').addEventListener('click', d.cerrar);
    d.$('[data-ok]').focus();
  });
}

/** Ajustes → Usuarios: código de un solo uso para otra cuenta. */
export async function ayudarAUsuario(usuario) {
  const r = await confirmarContrasena(`Ayudar a «${usuario}»`,
    `Se creará un código para que «${usuario}» elija una contraseña nueva. Tú no verás esa contraseña. Asegúrate de que quien te lo pide es de verdad esa persona.`,
    (c) => api(`users/${encodeURIComponent(usuario)}/recovery-code`, c));
  if (!r) return;
  const d = dialogo(`Código para «${usuario}»`, `
    <div style="${CAJA}">${esc(r.code)}</div>
    <p style="margin:0 0 12px;line-height:1.5;">Sirve una sola vez y vence en ${r.minutes} minutos. Se usa en la pantalla de acceso: «¿Olvidaste tu contraseña?» → «Tengo un código».</p>
    <div class="modal-footer" style="padding:0;">
      <button type="button" class="confirm-btn confirm-btn-secondary" data-copiar>Copiar</button>
      <button type="button" class="confirm-btn confirm-btn-primary" data-ok>Listo</button>
    </div>`);
  d.$('[data-copiar]').addEventListener('click', () => uiModule.copyToClipboard(r.code));
  d.$('[data-ok]').addEventListener('click', d.cerrar);
  d.$('[data-ok]').focus();
}

/** Al entrar: si la contraseña se cambió sin la anterior, se avisa una vez. */
export async function avisarSiSeRestablecio(abrirCuenta) {
  let u;
  try { u = (await api('recovery/status')).ultimo; } catch (_) { return; }
  if (!u || u.visto) return;
  const visto = () => api('recovery/notice-seen', {}).catch(() => {});
  const d = dialogo('Tu contraseña se restableció', `
    <p style="margin:0 0 10px;line-height:1.5;">Se cambió ${esc(describir(u))}.${u.sin_dos_pasos ? ' También se desactivó la verificación en dos pasos.' : ''}</p>
    <p style="margin:0 0 12px;line-height:1.5;">Si no fuiste tú, cambia la contraseña y crea códigos nuevos en Ajustes → Cuenta.</p>
    <div class="modal-footer" style="padding:0;">
      <button type="button" class="confirm-btn confirm-btn-secondary" data-cuenta>Abrir Cuenta</button>
      <button type="button" class="confirm-btn confirm-btn-primary" data-ok>Fui yo</button>
    </div>`);
  d.$('[data-cuenta]').addEventListener('click', () => { visto(); d.cerrar(); abrirCuenta(); });
  d.$('[data-ok]').addEventListener('click', () => { visto(); d.cerrar(); });
  d.$('[data-ok]').focus();
}
