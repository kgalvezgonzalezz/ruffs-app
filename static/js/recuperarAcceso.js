// RUFFS: «¿Olvidaste tu contraseña?» en la pantalla de acceso.
// La lógica y las comprobaciones están en el servidor (routes/recovery_routes.py).

const $ = (id) => document.getElementById(id);
const VENTANA = {
  windows: { nombre: 'Windows', pista: 'Con Windows Hello (PIN, huella o cara) o tu contraseña de Windows' },
  macos: { nombre: 'tu Mac', pista: 'Con la contraseña de tu Mac' },
  linux: { nombre: 'Linux', pista: 'Con tu contraseña de Linux' },
};

async function api(ruta, cuerpo) {
  let r;
  try {
    r = await fetch('/api/auth/recovery/' + ruta, cuerpo === undefined
      ? { credentials: 'same-origin' }
      : { method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(cuerpo) });
  } catch (_) {
    throw new Error('No hay conexión con RUFFS');
  }
  const d = await r.json().catch(() => ({}));
  if (!r.ok) {
    const e = new Error(typeof d.detail === 'string' ? d.detail : 'Revisa los datos e inténtalo de nuevo');
    e.motivo = d.reason;
    throw e;
  }
  return d;
}

export function iniciarRecuperacion({ alVolver, alTerminar }) {
  const zona = $('recuperar');
  const error = $('error');
  let permiso = null;      // { permiso, cuentas, puede_quitar_dos_pasos }
  let intento = 0;         // cambia al salir de la espera: descarta respuestas viejas

  const falla = (m) => { error.textContent = m || ''; error.style.display = m ? 'block' : 'none'; };

  function paso(nombre) {
    intento++;
    falla('');
    for (const p of zona.querySelectorAll('[data-paso]')) p.hidden = p.dataset.paso !== nombre;
    const foco = zona.querySelector(`[data-paso="${nombre}"] [data-foco]`);
    if (foco) foco.focus();
  }

  async function abrir() {
    permiso = null;
    zona.hidden = false;
    paso('elegir');
    $('recEquipo').hidden = true;
    let equipo = null;
    try { equipo = (await api('options')).device; } catch (_) { /* queda el código */ }
    const v = VENTANA[equipo];
    if (v) {
      $('recEquipoTitulo').textContent = `Confirmar con ${v.nombre}`;
      $('recEquipoPista').textContent = v.pista;
      $('recEquipo').hidden = false;
    }
    $('recAyudaEquipo').hidden = !!v;
  }

  function cerrar() {
    intento++;
    permiso = null;
    zona.hidden = true;
    zona.querySelectorAll('input').forEach(i => { if (i.type === 'checkbox') i.checked = false; else i.value = ''; });
    falla('');
  }

  function pedirNueva(datos) {
    permiso = datos;
    const lista = $('recCuenta');
    lista.replaceChildren(...datos.cuentas.map(c => new Option(c.usuario, c.usuario)));
    const previa = $('username').value.trim().toLowerCase();
    if (datos.cuentas.some(c => c.usuario === previa)) lista.value = previa;
    $('recCuentaGrupo').hidden = datos.cuentas.length < 2;
    $('recCuentaUnica').hidden = datos.cuentas.length > 1;
    $('recCuentaUnica').textContent = `Contraseña nueva para «${datos.cuentas[0]?.usuario || ''}»`;
    $('recQuitar2fa').checked = false;
    ver2fa();
    paso('nueva');
  }

  function ver2fa() {
    const c = permiso.cuentas.find(x => x.usuario === $('recCuenta').value);
    const tiene = !!(c && c.dos_pasos);
    const quitar = tiene && permiso.puede_quitar_dos_pasos && $('recQuitar2fa').checked;
    $('rec2faGrupo').hidden = !tiene;
    $('recQuitarGrupo').hidden = !permiso.puede_quitar_dos_pasos;
    $('rec2fa').disabled = quitar;
    $('rec2fa').required = tiene && !quitar;
  }

  async function confirmarEnEquipo() {
    paso('esperando');
    const mio = intento;
    try {
      const { id } = await api('device/start', {});
      while (mio === intento) {
        await new Promise(r => setTimeout(r, 700));
        if (mio !== intento) return;
        const d = await api('device/status', { id });
        if (mio !== intento) return;
        if (d.state === 'waiting') continue;
        if (d.state === 'approved') { pedirNueva(d); return; }
        paso('elegir');
        falla({
          denied: 'No se confirmó tu identidad.',
          expired: 'Se acabó el tiempo. Inténtalo de nuevo.',
          unavailable: 'Este equipo no pudo mostrar la ventana del sistema. Usa un código.',
        }[d.state] || 'No se pudo confirmar.');
      }
    } catch (e) {
      if (mio !== intento) return;
      paso('elegir');
      falla(e.message);
    }
  }

  /** Envía un formulario una sola vez y enseña el error si falla. */
  function alEnviar(form, hacer) {
    form.addEventListener('submit', async (ev) => {
      ev.preventDefault();
      const boton = form.querySelector('button[type="submit"]');
      if (boton.disabled) return;
      falla('');
      boton.disabled = true;
      try { await hacer(); } catch (e) {
        if (e.motivo === 'caducado') paso('elegir');
        falla(e.message);
        if (e.motivo === 'dos_pasos') $('rec2fa').focus();
      } finally { boton.disabled = false; }
    });
  }

  $('recEquipo').addEventListener('click', confirmarEnEquipo);
  $('recCodigo').addEventListener('click', () => {
    $('recUsuario').value = $('username').value.trim();
    paso('codigo');
    if ($('recUsuario').value) $('recCodigoTexto').focus();
  });
  zona.querySelectorAll('[data-volver]').forEach(b => b.addEventListener('click', () => {
    if (b.dataset.volver === 'login') { cerrar(); alVolver(); } else { permiso = null; paso('elegir'); }
  }));
  $('recCuenta').addEventListener('change', ver2fa);
  $('recQuitar2fa').addEventListener('change', ver2fa);

  alEnviar($('recFormCodigo'), async () => {
    const usuario = $('recUsuario').value.trim();
    const d = await api('code', { username: usuario, code: $('recCodigoTexto').value });
    pedirNueva(d);
  });

  alEnviar($('recFormNueva'), async () => {
    const clave = $('recNueva').value;
    if (clave.length < 8) throw new Error('La contraseña debe tener al menos 8 caracteres');
    if (clave !== $('recRepetir').value) throw new Error('Las contraseñas no coinciden');
    const r = await api('reset', {
      ticket: permiso.permiso, username: $('recCuenta').value, new_password: clave,
      totp_code: $('rec2fa').disabled ? '' : $('rec2fa').value.trim(),
      remove_totp: permiso.puede_quitar_dos_pasos && $('recQuitar2fa').checked && !$('rec2faGrupo').hidden,
    });
    cerrar();
    alTerminar(r.usuario);
  });

  return { abrir };
}
