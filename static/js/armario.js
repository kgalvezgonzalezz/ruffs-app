// RUFFS · Armario virtual (/armario)
// Vista 2D instantánea: tus prendas recortadas sobre tu avatar (arrastrar, escalar, girar).
// Vista realista: Leffa / IDM-VTON en Hugging Face vía /api/armario/probar (se guarda y se reutiliza).
(() => {
  'use strict';

  const $ = (s, el = document) => el.querySelector(s);
  const API = '/api/armario';
  const REDUCIR = matchMedia('(prefers-reduced-motion: reduce)').matches;
  const SEG_POR_PRENDA = 22;

  // Por si el servidor no manda posiciones (versión vieja): x = centro, y = borde superior, w = ancho, en %.
  const RANURAS = {
    superior: { x: 50, y: 17.5, w: 52 }, abrigo: { x: 50, y: 16.5, w: 60 }, vestido: { x: 50, y: 17.5, w: 54 },
    inferior: { x: 50, y: 45, w: 40 }, calzado: { x: 50, y: 89, w: 36 }, accesorio: { x: 58, y: 26, w: 14, centro: true },
  };
  const EXCLUYE = { vestido: ['superior', 'inferior'], superior: ['vestido'], inferior: ['vestido'] };
  const FILTROS = [['', 'Todo'], ['arriba', 'Arriba'], ['abrigos', 'Polerones y chaquetas'], ['abajo', 'Abajo'],
    ['vestidos', 'Vestidos'], ['calzado', 'Calzado'], ['accesorios', 'Accesorios']];
  // Del nombre del archivo a la categoría (lo más específico primero).
  const ADIVINAR = [
    ['corbata', /corbat|humita|pajarita|\btie\b/i], ['reloj', /reloj|smartwatch|watch/i], ['pulsera', /pulsera|brazalete|esclava|bracelet/i],
    ['collar', /collar|cadena|colgante|gargantilla|necklace/i], ['aros', /\baros?\b|arete|pendiente|earring/i],
    ['lentes', /lentes|gafas|anteojos|glasses/i], ['sombrero', /sombrero|gorr[oa]|jockey|boina|beanie|\bhat\b|\bcap\b/i],
    ['cinturon', /cintur[oó]n|correa|\bbelt\b/i], ['bufanda', /bufanda|pa[nñ]uelo|scarf/i],
    ['bolso', /bolso|cartera|mochila|morral|ri[nñ]onera|\bbag\b|tote/i],
    ['calzado', /zapat|bota|botin|sandalia|tenis|chala|mocas|taco|shoe|sneaker/i],
    ['vestido', /vestido|enterito|jumpsuit|overol|dress/i],
    ['calza', /calza|legging|jegging|tights/i], ['falda', /falda|pollera|skirt/i],
    ['bermuda', /bermuda|\bshorts?\b|pantaloneta/i], ['pantalon', /pantal|jean|buzo|jogger|pants|chino|cargo|trouser/i],
    ['abrigo', /chaqueta|casaca|parka|abrigo|blazer|campera|jacket|coat|cortaviento|poler[oó]n|sudadera|hoodie|sweater|su[eé]ter|chaleco|jersey|cardigan|polar/i],
    ['superior', /polera|camis|blusa|\btop\b|musculosa|\bpolo\b|shirt|\btee\b/i],
  ];
  const CON_LADO = cat => !!((S.categorias[cat] || {}).lado);
  const ORDEN_TIPOS = ['pantalon', 'bermuda', 'falda', 'calza'];
  const nombreCategoria = p => p.nombre_categoria || (S.categorias[p.categoria] || {}).nombre || p.categoria;

  const S = {
    avatar: null, prendas: [], outfits: [], categorias: {}, probador: false,
    puestas: new Map(),       // categoria -> id de prenda
    filtro: '', elegida: null, vista: '2d',
    pruebas: new Map(),       // clave de outfit -> url del resultado
    conAccesorios: new Set(), // claves cuyo resultado tiene accesorios pegados (se pueden pasar por IA)
    porDentro: false,         // polera/camisa metida en el pantalón o la falda
    guardarTimer: null,
    hf: { conectado: false, origen: '', cuenta: '' },
  };

  const el = {
    figura: $('#figura'), capas: $('#capas'), avatarImg: $('#avatar-img'), silueta: $('#silueta'),
    fotoReal: $('#foto-real'), rejilla: $('#rejilla'), filtros: $('#filtros'), contador: $('#contador'),
    vacioCloset: $('#vacio-closet'), vacioAvatar: $('#vacio-avatar'), ajuste: $('#panel-ajuste'),
    ajusteNombre: $('#ajuste-nombre'), btnReal: $('#btn-realista'), btnOutfit: $('#btn-guardar-outfit'),
    btnQuitar: $('#btn-quitar-todo'), vista2d: $('#vista-2d'), vistaReal: $('#vista-real'),
    pista: $('.interruptor-pista'), progreso: $('#progreso'), progresoRelleno: $('#progreso-relleno'),
    progresoTexto: $('#progreso-texto'), outfits: $('#outfits'), bloqueOutfits: $('#bloque-outfits'),
    avisos: $('#avisos'),
  };

  // ─── utilidades ───────────────────────────────────────────────────────────
  async function api(ruta, opciones = {}) {
    const r = await fetch(API + ruta, { credentials: 'same-origin', ...opciones });
    if (r.status === 401) { location.href = '/login?next=/armario'; throw new Error('Sesión cerrada'); }
    let datos = null;
    try { datos = await r.json(); } catch (_) { /* sin cuerpo */ }
    if (!r.ok) {
      let msg = datos && (datos.detail || datos.error);
      if (Array.isArray(msg)) msg = msg.map(d => d.msg || JSON.stringify(d)).join('; ');
      throw new Error(msg || `Error ${r.status}`);
    }
    return datos;
  }
  const json = (cuerpo, metodo = 'POST') => ({ method: metodo, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(cuerpo) });
  const prenda = id => S.prendas.find(p => p.id === id);
  const crear = (tag, clase, texto) => { const n = document.createElement(tag); if (clase) n.className = clase; if (texto != null) n.textContent = texto; return n; };
  const esperar = ms => new Promise(r => setTimeout(r, ms));

  function aviso(texto, tipo = '') {
    const n = crear('div', `aviso-item ${tipo}`, texto);
    el.avisos.appendChild(n);
    setTimeout(() => { n.classList.add('fuera'); n.addEventListener('animationend', () => n.remove(), { once: true }); }, tipo === 'error' ? 6500 : 3200);
  }

  function confirmar(titulo, texto) {
    const d = $('#modal-confirmar');
    $('#confirmar-titulo').textContent = titulo;
    $('#confirmar-texto').textContent = texto;
    d.returnValue = '';
    d.showModal();
    return new Promise(res => d.addEventListener('close', () => res(d.returnValue === 'si'), { once: true }));
  }

  function guardarPuestasLocal() {
    try { localStorage.setItem('armario.puestas', JSON.stringify([...S.puestas.values()])); } catch (_) { /* privado */ }
  }

  // ─── avatar ───────────────────────────────────────────────────────────────
  function pintarAvatar() {
    const a = S.avatar;
    el.vacioAvatar.hidden = !!a;
    el.silueta.toggleAttribute('hidden', !!a);
    el.avatarImg.hidden = !a;
    if (a) {
      el.avatarImg.onload = () => {
        const { naturalWidth: w, naturalHeight: h } = el.avatarImg;
        if (w && h) el.figura.style.aspectRatio = `${w} / ${h}`;
        recolocarTodo();
      };
      el.avatarImg.src = a.url;
    } else {
      el.figura.style.aspectRatio = '';
    }
    actualizarBotones();
  }

  // ─── closet ───────────────────────────────────────────────────────────────
  function pintarFiltros() {
    el.filtros.replaceChildren(...FILTROS.map(([valor, nombre]) => {
      const b = crear('button', 'chip' + (S.filtro === valor ? ' activo' : ''), nombre);
      b.type = 'button';
      b.addEventListener('click', () => { S.filtro = valor; pintarFiltros(); pintarCloset(); });
      return b;
    }));
  }

  function tarjeta(p, i) {
    const t = crear('div', 'tarjeta' + ([...S.puestas.values()].includes(p.id) ? ' puesta-ya' : ''));
    t.tabIndex = 0;
    t.setAttribute('role', 'button');
    t.dataset.id = p.id;
    t.style.setProperty('--i', i);
    t.title = 'Ponérmela / quitármela';
    const cuerpo = crear('div', 'tarjeta-cuerpo');
    const foto = crear('div', 'tarjeta-foto');
    const img = crear('img');
    img.src = p.url; img.alt = p.nombre; img.loading = 'lazy';
    foto.appendChild(img);
    const info = crear('div', 'tarjeta-info');
    info.appendChild(crear('div', 'tarjeta-nombre', p.nombre));
    const meta = crear('div', 'tarjeta-meta', nombreCategoria(p));
    if (p.lado) meta.appendChild(crear('span', 'solo-2d', p.lado === 'izquierda' ? 'mano izq.' : 'mano der.'));
    info.appendChild(meta);
    cuerpo.append(foto, info);
    const borrar = crear('button', 'tarjeta-borrar', '✕');
    borrar.type = 'button'; borrar.title = 'Borrar del closet'; borrar.setAttribute('aria-label', `Borrar ${p.nombre}`);
    borrar.addEventListener('click', e => { e.stopPropagation(); borrarPrenda(p, t); });
    t.append(borrar, cuerpo);
    const accion = () => alternar(p.id, img);
    t.addEventListener('click', accion);
    t.addEventListener('keydown', e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); accion(); } });
    return t;
  }

  function pintarCloset() {
    const lista = S.prendas.filter(p => !S.filtro || (p.grupo || (S.categorias[p.categoria] || {}).grupo) === S.filtro);
    el.rejilla.replaceChildren(...lista.map(tarjeta));
    el.vacioCloset.hidden = S.prendas.length > 0;
    el.rejilla.hidden = S.prendas.length === 0;
    el.contador.textContent = S.prendas.length;
  }

  function marcarTarjetas() {
    const puestas = new Set(S.puestas.values());
    el.rejilla.querySelectorAll('.tarjeta').forEach(t => t.classList.toggle('puesta-ya', puestas.has(t.dataset.id)));
  }

  function saltoContador() {
    el.contador.classList.add('salto');
    setTimeout(() => el.contador.classList.remove('salto'), 350);
  }

  // ─── prendas puestas (vista 2D) ───────────────────────────────────────────
  // El servidor calcula dónde va cada cosa con las medidas del cuerpo del avatar
  // (hombros, cintura, muñecas, cabeza…); la foto realista usa la misma tabla.
  function ranura(p) {
    const t = (S.avatar && S.avatar.ranuras) || {};
    return t[`${p.categoria}@${p.lado || ''}`] || t[p.categoria] || RANURAS[p.categoria] || RANURAS.accesorio;
  }

  function geometria(p) {
    const r = ranura(p);
    const a = p.ajuste || {};
    const w = r.w * (a.escala || 1);
    return { left: r.x - w / 2 + (a.x || 0), top: r.y + (a.y || 0), w, rot: a.rot || 0,
      ancla: r.centro ? 'translateY(-50%) ' : r.abajo ? 'translateY(-100%) ' : '' };
  }

  function colocar(nodo, p) {
    const g = geometria(p);
    nodo.style.left = g.left + '%';
    nodo.style.top = g.top + '%';
    nodo.style.width = g.w + '%';
    nodo.style.transform = `${g.ancla}rotate(${g.rot}deg)`;
    nodo.style.zIndex = 10 + 2 * (p.capa || 3);
    if (p.categoria === 'superior' || p.categoria === 'inferior') fajar();
  }

  // ─── polera por dentro / por fuera ────────────────────────────────────────
  // Por dentro: la polera queda bajo el pantalón o la falda y se corta un poco bajo
  // su pretina, así no asoma por los lados. La foto realista la mete con IA.
  const puedeMeter = () => S.puestas.has('superior') && S.puestas.has('inferior') && !S.puestas.has('vestido');
  const vaPorDentro = () => S.porDentro && puedeMeter();

  function fajar() {
    const sup = prenda(S.puestas.get('superior'));
    const n = sup && nodoPuesta(sup.id);
    if (!n) return;
    const inf = vaPorDentro() && prenda(S.puestas.get('inferior'));
    if (!inf) { n.style.clipPath = ''; n.style.zIndex = 10 + 2 * (sup.capa || 4); return; }
    n.style.zIndex = 10 + 2 * (inf.capa || 2) - 1;
    const alto = el.figura.offsetHeight ? n.offsetHeight / el.figura.offsetHeight * 100 : 0;
    if (!alto) { n.style.clipPath = ''; return; }
    const cintura = geometria(inf).top + 1.2;          // apenas bajo el borde de arriba del pantalón
    const corte = Math.min(92, Math.max(0, (geometria(sup).top + alto - cintura) / alto * 100));
    n.style.clipPath = `inset(0 0 ${corte.toFixed(1)}% 0)`;
  }

  function pintarFajado() {
    const caja = $('#fajado');
    caja.hidden = !puedeMeter();
    caja.querySelectorAll('button').forEach(b => {
      const activo = (b.dataset.fajado === 'dentro') === S.porDentro;
      b.classList.toggle('activo', activo);
      b.setAttribute('aria-pressed', activo);
    });
  }

  function ponerFajado(dentro, silencioso = false) {
    S.porDentro = !!dentro;
    try { localStorage.setItem('armario.porDentro', S.porDentro ? '1' : '0'); } catch (_) { /* privado */ }
    const sup = prenda(S.puestas.get('superior'));
    const n = sup && nodoPuesta(sup.id);
    if (n && !REDUCIR && !silencioso) {
      n.style.transition = 'clip-path .4s var(--suave)';
      setTimeout(() => { n.style.transition = ''; }, 450);
    }
    fajar();
    pintarFajado();
    cambioDeOutfit();
  }

  function nodoPuesta(id) { return el.capas.querySelector(`.puesta[data-id="${id}"]`); }

  function recolocarTodo() {
    for (const id of S.puestas.values()) { const p = prenda(id); const n = nodoPuesta(id); if (p && n) colocar(n, p); }
  }

  function crearPuesta(p) {
    const n = crear('div', 'puesta');
    n.dataset.id = p.id;
    const img = crear('img');
    img.src = p.url; img.alt = p.nombre;
    n.appendChild(img);
    colocar(n, p);
    activarArrastre(n, p);
    el.capas.appendChild(n);
    img.addEventListener('load', fajar);
    fajar();
    return n;
  }

  async function volar(desde, hacia, url) {
    if (REDUCIR || !desde) return;
    const a = desde.getBoundingClientRect();
    const b = hacia.getBoundingClientRect();
    if (!a.width || !b.width) return;
    const clon = crear('img');
    clon.src = url;
    Object.assign(clon.style, { position: 'fixed', left: b.left + 'px', top: b.top + 'px', width: b.width + 'px',
      zIndex: 200, pointerEvents: 'none', transformOrigin: '0 0', filter: 'drop-shadow(0 14px 18px rgba(0,0,0,.35))' });
    document.body.appendChild(clon);
    const s0 = Math.min(a.width / b.width, a.height / Math.max(b.height, 1));
    const dx = a.left - b.left, dy = a.top - b.top;
    const anim = clon.animate([
      { transform: `translate(${dx}px, ${dy}px) scale(${s0}) rotate(-6deg)`, opacity: .9 },
      { transform: `translate(${dx * 0.45}px, ${dy * 0.45 - 90}px) scale(${(s0 + 1) / 2}) rotate(8deg)`, opacity: 1, offset: .55 },
      { transform: 'translate(0, 0) scale(1) rotate(0)', opacity: 1 },
    ], { duration: 720, easing: 'cubic-bezier(.22,1,.36,1)' });
    await anim.finished.catch(() => {});
    clon.remove();
  }

  async function poner(id, desdeImg) {
    const p = prenda(id);
    if (!p) return;
    const req = (S.categorias[p.categoria] || {}).requiere;
    if (req && !S.puestas.has(req)) {
      aviso(`${p.nombre} va con camisa: ponte primero una camisa o polera`, 'error');
      const t = el.rejilla.querySelector(`.tarjeta[data-id="${id}"]`);
      if (t && !REDUCIR) t.animate([{ transform: 'translateX(0)' }, { transform: 'translateX(-6px)' }, { transform: 'translateX(6px)' }, { transform: 'translateX(0)' }], { duration: 320 });
      return;
    }
    for (const otra of [p.categoria, ...(EXCLUYE[p.categoria] || [])]) {
      if (S.puestas.has(otra) && S.puestas.get(otra) !== id) quitar(S.puestas.get(otra), true);
    }
    S.puestas.set(p.categoria, id);
    const n = crearPuesta(p);
    n.style.opacity = '0';
    marcarTarjetas();
    actualizarBotones();
    cambioDeOutfit();
    await volar(desdeImg, n, p.url);
    n.style.opacity = '';
    if (!REDUCIR) n.animate([{ transform: `${n.style.transform} scale(1.08)` }, { transform: `${n.style.transform} scale(1)` }],
      { duration: 480, easing: 'cubic-bezier(.34,1.56,.64,1)' });
    guardarPuestasLocal();
  }

  function quitar(id, silencioso = false) {
    const p = prenda(id);
    if (p && S.puestas.get(p.categoria) === id) S.puestas.delete(p.categoria);
    // sin camisa no hay corbata
    for (const [cat, v] of Object.entries(S.categorias)) {
      if (p && v.requiere === p.categoria && S.puestas.has(cat)) quitar(S.puestas.get(cat), true);
    }
    const n = nodoPuesta(id);
    if (n) {
      if (REDUCIR) n.remove();
      else { n.classList.add('cayendo'); n.addEventListener('animationend', () => n.remove(), { once: true }); }
    }
    if (S.elegida === id) elegir(null);
    fajar();
    marcarTarjetas();
    actualizarBotones();
    if (!silencioso) cambioDeOutfit();
    guardarPuestasLocal();
  }

  function alternar(id, desdeImg) {
    if (S.vista === 'real') ponerVista('2d');
    if ([...S.puestas.values()].includes(id)) quitar(id); else poner(id, desdeImg);
  }

  // ─── ajustar (arrastrar, escalar, girar) ──────────────────────────────────
  function elegir(id) {
    S.elegida = id;
    el.capas.querySelectorAll('.puesta').forEach(n => n.classList.toggle('elegida', n.dataset.id === id));
    const p = id && prenda(id);
    el.ajuste.hidden = !p;
    if (p) el.ajusteNombre.textContent = p.nombre;
    $('#btn-mano').hidden = !(p && CON_LADO(p.categoria));
    const bt = $('#btn-tipo');
    bt.hidden = !(p && p.categoria === 'inferior' && S.tiposAbajo && Object.keys(S.tiposAbajo).length);
    if (!bt.hidden) bt.title = `Es: ${nombreCategoria(p)}. Toca para cambiar el tipo`;
  }

  function guardarAjuste(p) {
    clearTimeout(S.guardarTimer);
    S.guardarTimer = setTimeout(() => {
      api(`/prendas/${p.id}`, json({ ajuste: p.ajuste }, 'PATCH')).catch(e => aviso('No se guardó el ajuste: ' + e.message, 'error'));
    }, 450);
  }

  function activarArrastre(n, p) {
    let inicio = null;
    n.addEventListener('pointerdown', e => {
      if (S.vista === 'real') return;
      e.preventDefault();
      elegir(p.id);
      const caja = el.figura.getBoundingClientRect();
      inicio = { x: e.clientX, y: e.clientY, ax: (p.ajuste || {}).x || 0, ay: (p.ajuste || {}).y || 0, w: caja.width, h: caja.height, movio: false };
      n.setPointerCapture(e.pointerId);
      n.classList.add('arrastrando');
    });
    n.addEventListener('pointermove', e => {
      if (!inicio) return;
      const dx = (e.clientX - inicio.x) / inicio.w * 100;
      const dy = (e.clientY - inicio.y) / inicio.h * 100;
      if (Math.abs(dx) + Math.abs(dy) > 0.4) inicio.movio = true;
      p.ajuste = { ...(p.ajuste || {}), x: +(inicio.ax + dx).toFixed(2), y: +(inicio.ay + dy).toFixed(2) };
      colocar(n, p);
    });
    const fin = () => {
      if (!inicio) return;
      n.classList.remove('arrastrando');
      if (inicio.movio) guardarAjuste(p);
      inicio = null;
    };
    n.addEventListener('pointerup', fin);
    n.addEventListener('pointercancel', fin);
    n.addEventListener('dblclick', () => quitar(p.id));
    n.addEventListener('wheel', e => {
      if (S.elegida !== p.id) return;
      e.preventDefault();
      ajustar(e.deltaY < 0 ? 'mas' : 'menos', 0.03);
    }, { passive: false });
  }

  function ajustar(accion, paso = 0.06) {
    const p = S.elegida && prenda(S.elegida);
    if (!p) return;
    if (accion === 'quitar') { quitar(p.id); return; }
    if (accion === 'mano') { cambiarMano(p); return; }
    if (accion === 'tipo') { cambiarTipo(p); return; }
    const a = { escala: 1, rot: 0, x: 0, y: 0, ...(p.ajuste || {}) };
    if (accion === 'mas') a.escala = Math.min(2.5, a.escala + paso);
    if (accion === 'menos') a.escala = Math.max(0.3, a.escala - paso);
    if (accion === 'izq') a.rot -= 4;
    if (accion === 'der') a.rot += 4;
    if (accion === 'reset') Object.assign(a, { escala: 1, rot: 0, x: 0, y: 0 });
    p.ajuste = a;
    const n = nodoPuesta(p.id);
    if (n) { n.style.transition = 'left .35s var(--resorte), top .35s var(--resorte), width .35s var(--resorte), transform .35s var(--resorte)'; colocar(n, p);
      setTimeout(() => { n.style.transition = ''; fajar(); }, 380); }
    guardarAjuste(p);
  }

  async function cambiarMano(p) {
    const lado = p.lado === 'izquierda' ? 'derecha' : 'izquierda';
    try {
      const nuevo = await api(`/prendas/${p.id}`, json({ lado, ajuste: { ...(p.ajuste || {}), x: 0, y: 0 } }, 'PATCH'));
      Object.assign(p, nuevo);
      const n = nodoPuesta(p.id);
      if (n) {
        n.style.transition = 'left .6s var(--resorte), top .6s var(--resorte)';
        colocar(n, p);
        setTimeout(() => { n.style.transition = ''; }, 650);
      }
      cambioDeOutfit();
      pintarCloset(); marcarTarjetas();
      aviso(`Ahora en la mano ${lado}`);
    } catch (e) { aviso(e.message, 'error'); }
  }

  async function cambiarTipo(p) {
    const i = ORDEN_TIPOS.indexOf(p.tipo);
    const tipo = ORDEN_TIPOS[(i + 1) % ORDEN_TIPOS.length];
    try {
      Object.assign(p, await api(`/prendas/${p.id}`, json({ tipo }, 'PATCH')));
      cambioDeOutfit();
      pintarCloset(); marcarTarjetas(); elegir(p.id);
      aviso(`«${p.nombre}» ahora es: ${nombreCategoria(p)}`);
    } catch (e) { aviso(e.message, 'error'); }
  }

  // ─── vista realista ───────────────────────────────────────────────────────
  const puestas = () => [...S.puestas.values()];
  const probables = () => puestas().filter(id => (prenda(id) || {}).probable);
  const claveDe = (ids, dentro) => ids.map(id => { const p = prenda(id) || {}; return `${id}:${p.lado || ''}:${p.tipo || ''}:${JSON.stringify(p.ajuste || {})}`; }).sort().join('|') + (dentro ? '|dentro' : '');
  const claveOutfit = () => claveDe(puestas(), vaPorDentro());

  function cambioDeOutfit() {
    const url = S.pruebas.get(claveOutfit());
    el.vistaReal.disabled = !url;
    if (S.vista === 'real' && !url) ponerVista('2d');
    $('#btn-ia').hidden = !(S.vista === 'real' && S.conAccesorios.has(claveOutfit()));
  }

  function actualizarBotones() {
    pintarFajado();
    const hay = S.puestas.size > 0;
    el.btnQuitar.disabled = !hay;
    el.btnOutfit.disabled = !hay;
    const faltaProbador = probables().length && !S.probador;
    el.btnReal.disabled = !(S.avatar && S.puestas.size && !faltaProbador);
    el.btnReal.title = faltaProbador ? 'Falta gradio_client en este RUFFS (requirements-optional.txt)'
      : !S.avatar ? 'Primero crea tu avatar' : !S.puestas.size ? 'Ponte algo de tu closet' : '';
  }

  function moverPista() {
    const b = S.vista === 'real' ? el.vistaReal : el.vista2d;
    el.pista.style.width = b.offsetWidth + 'px';
    el.pista.style.transform = `translateX(${b.offsetLeft - 3}px)`;
  }

  function ponerVista(v) {
    const url = S.pruebas.get(claveOutfit());
    if (v === 'real' && !url) return;
    S.vista = v;
    el.vista2d.classList.toggle('activo', v === '2d');
    el.vistaReal.classList.toggle('activo', v === 'real');
    el.vista2d.setAttribute('aria-selected', v === '2d');
    el.vistaReal.setAttribute('aria-selected', v === 'real');
    moverPista();
    $('#btn-ia').hidden = !(v === 'real' && S.conAccesorios.has(claveOutfit()));
    if (v === 'real') {
      elegir(null);
      const mostrar = () => { el.fotoReal.hidden = false; requestAnimationFrame(() => requestAnimationFrame(() => el.fotoReal.classList.add('visible'))); el.figura.classList.add('en-real'); };
      if (el.fotoReal.getAttribute('src') !== url) { el.fotoReal.onload = mostrar; el.fotoReal.src = url; } else mostrar();
    } else {
      el.fotoReal.classList.remove('visible');
      el.figura.classList.remove('en-real');
      setTimeout(() => { if (S.vista === '2d') el.fotoReal.hidden = true; }, 650);
    }
  }

  function destellos() {
    if (REDUCIR) return;
    const caja = el.figura.getBoundingClientRect();
    const padre = el.figura.parentElement.getBoundingClientRect();
    for (let i = 0; i < 18; i++) {
      const d = crear('span', 'destello');
      const ang = (i / 18) * Math.PI * 2;
      const dist = 80 + Math.random() * 110;
      d.style.left = (caja.left - padre.left + caja.width / 2) + 'px';
      d.style.top = (caja.top - padre.top + caja.height * 0.4) + 'px';
      d.style.setProperty('--dx', Math.cos(ang) * dist + 'px');
      d.style.setProperty('--dy', Math.sin(ang) * dist + 'px');
      d.style.animationDelay = (Math.random() * 180) + 'ms';
      el.figura.parentElement.appendChild(d);
      d.addEventListener('animationend', () => d.remove(), { once: true });
    }
  }

  async function verRealista(conIA = false) {
    const ids = puestas();
    if (!ids.length) return;
    const clave = claveOutfit();
    if (!conIA && S.pruebas.has(clave)) { ponerVista('real'); return; }
    const boton = conIA ? $('#btn-ia') : el.btnReal;
    boton.disabled = true;
    el.btnReal.classList.add('trabajando');
    el.btnReal.querySelector('.brillo-texto').textContent = 'Probando…';
    el.progreso.hidden = false;
    const total = conIA ? 38 * Math.ceil((S.puestas.size - probables().length) / 3)
      : Math.max(4, SEG_POR_PRENDA * probables().length + 3
        + (vaPorDentro() || puestas().some(id => { const q = prenda(id) || {}; return q.categoria === 'inferior' && ((S.tiposAbajo || {})[q.tipo] || {}).largo; }) ? 35 : 0));
    const t0 = performance.now();
    el.progresoRelleno.style.width = '3%';
    const tic = setInterval(() => {
      const s = (performance.now() - t0) / 1000;
      el.progresoRelleno.style.width = Math.min(94, 3 + 91 * (1 - Math.exp(-s / (total * 0.55)))) + '%';
      const resta = Math.max(1, Math.round(total - s));
      el.progresoTexto.textContent = conIA ? `La IA te está poniendo los accesorios… unos ${resta} s`
        : !probables().length ? 'Poniendo tus accesorios…'
        : s < total ? `Vistiéndote con IA… unos ${resta} s` : 'Casi listo… (el Space puede tener cola)';
    }, 400);
    try {
      const r = await api('/probar', json({ prendas: ids, accesorios_ia: conIA, por_dentro: vaPorDentro() }));
      S.pruebas.set(clave, r.url);
      const ia = /Kontext/.test(r.modelo || '');
      if (r.agregados && r.agregados.length && !ia) S.conAccesorios.add(clave); else S.conAccesorios.delete(clave);
      if (conIA) { el.fotoReal.classList.remove('visible'); await esperar(REDUCIR ? 0 : 450); el.fotoReal.removeAttribute('src'); }
      el.progresoRelleno.style.width = '100%';
      await esperar(280);
      cambioDeOutfit();
      ponerVista('real');
      destellos();
      aviso(r.desde_cache ? 'Ya la tenías generada ✦' : `¡Listo! (${r.modelo || 'IA'})`, 'ok');
      if (r.aviso) aviso(r.aviso, 'error');
      else if (r.agregados && r.agregados.length && !ia) aviso('Accesorios pegados encima. Para que se vean reales: ✦ Accesorios con IA');
    } catch (e) {
      aviso(e.message, 'error');
      if (/cuota/i.test(e.message) && !(S.hf || {}).conectado) setTimeout(() => $('#modal-hf').showModal(), 600);
    } finally {
      clearInterval(tic);
      el.progreso.hidden = true;
      el.btnReal.classList.remove('trabajando');
      boton.disabled = false;
      actualizarBotones();
      el.btnReal.querySelector('.brillo-texto').textContent = '✦ Verla realista';
    }
  }

  // ─── outfits ──────────────────────────────────────────────────────────────
  function pintarOutfits() {
    el.bloqueOutfits.hidden = !S.outfits.length;
    el.outfits.replaceChildren(...S.outfits.map((o, i) => {
      const c = crear('div', 'outfit');
      c.style.animationDelay = (i * 50) + 'ms';
      c.tabIndex = 0;
      c.setAttribute('role', 'button');
      const minis = crear('div', 'outfit-miniaturas');
      o.prendas.slice(0, 4).forEach(id => { const p = prenda(id); if (p) { const m = crear('img'); m.src = p.url; m.alt = ''; minis.appendChild(m); } });
      const borrar = crear('button', '', '✕');
      borrar.type = 'button'; borrar.title = 'Borrar outfit';
      borrar.addEventListener('click', async e => {
        e.stopPropagation();
        if (!(await confirmar('¿Borrar el outfit?', `«${o.nombre}» se borra; las prendas siguen en tu closet.`))) return;
        try { await api(`/outfits/${o.id}`, { method: 'DELETE' }); S.outfits = S.outfits.filter(x => x.id !== o.id); pintarOutfits(); }
        catch (err) { aviso(err.message, 'error'); }
      });
      c.append(minis, crear('span', '', o.nombre), borrar);
      const usar = () => usarOutfit(o);
      c.addEventListener('click', usar);
      c.addEventListener('keydown', e => { if (e.key === 'Enter') usar(); });
      return c;
    }));
  }

  async function usarOutfit(o) {
    ponerVista('2d');
    if (o.por_dentro !== undefined && o.por_dentro !== null) ponerFajado(o.por_dentro, true);
    for (const id of [...S.puestas.values()]) quitar(id, true);
    await esperar(REDUCIR ? 0 : 260);
    for (const id of o.prendas) {
      const img = el.rejilla.querySelector(`.tarjeta[data-id="${id}"] img`);
      poner(id, img);
      await esperar(REDUCIR ? 0 : 160);
    }
    if (o.url) { S.pruebas.set(claveOutfit(), o.url); cambioDeOutfit(); }
  }

  // ─── borrar prenda ────────────────────────────────────────────────────────
  async function borrarPrenda(p, t) {
    if (!(await confirmar('¿Borrar la prenda?', `«${p.nombre}» y sus fotos se borran para siempre.`))) return;
    try {
      await api(`/prendas/${p.id}`, { method: 'DELETE' });
      if ([...S.puestas.values()].includes(p.id)) quitar(p.id);
      t.classList.add('saliendo');
      await esperar(REDUCIR ? 0 : 430);
      S.prendas = S.prendas.filter(x => x.id !== p.id);
      pintarCloset();
      saltoContador();
    } catch (e) { aviso(e.message, 'error'); }
  }

  // ─── subidas ──────────────────────────────────────────────────────────────
  function zonaArrastre(zona, input, vista) {
    const mostrar = archivo => {
      if (!archivo) return;
      vista.src = URL.createObjectURL(archivo);
      vista.hidden = false;
    };
    input.addEventListener('change', () => mostrar(input.files[0]));
    ['dragenter', 'dragover'].forEach(ev => zona.addEventListener(ev, e => { e.preventDefault(); zona.classList.add('encima'); }));
    ['dragleave', 'drop'].forEach(ev => zona.addEventListener(ev, () => zona.classList.remove('encima')));
    zona.addEventListener('drop', e => {
      e.preventDefault();
      if (e.dataTransfer.files.length) { input.files = e.dataTransfer.files; mostrar(input.files[0]); input.dispatchEvent(new Event('change')); }
    });
    return () => { input.value = ''; vista.hidden = true; vista.removeAttribute('src'); };
  }

  const limpiarPrenda = zonaArrastre($('#zona-prenda'), $('#archivo-prenda'), $('#vista-prenda'));
  const limpiarAvatar = zonaArrastre($('#zona-avatar'), $('#archivo-avatar'), $('#vista-avatar'));

  $('#archivo-prenda').addEventListener('change', () => {
    const f = $('#archivo-prenda').files[0];
    const form = $('#form-prenda');
    if (!f) return;
    const base = f.name.replace(/\.[^.]+$/, '').replace(/[_-]+/g, ' ');
    if (!form.nombre.value) form.nombre.value = base.slice(0, 80);
    for (const [cat, re] of ADIVINAR) if (re.test(base)) { form.categoria.value = cat; break; }
    mostrarLado();
  });

  function mostrarLado() {
    const form = $('#form-prenda');
    const cat = form.categoria.value;
    $('#campo-lado').hidden = !CON_LADO(cat);
    if (CON_LADO(cat)) form.lado.value = S.categorias[cat].lado;
  }
  $('#sel-categoria').addEventListener('change', mostrarLado);

  // Fotos del teléfono: 12–200 MP y varios MB. Se achican aquí (el servidor guarda 1600 px igual),
  // respetando la orientación de la cámara, y así suben rápido y no pasan del límite de 15 MB.
  const LADO_MAX = 1600;
  async function prepararFoto(archivo) {
    if (!archivo || !/^image\//.test(archivo.type || 'image/')) return archivo;
    let bmp;
    try { bmp = await createImageBitmap(archivo, { imageOrientation: 'from-image' }); }
    catch (_) { return archivo; }                       // HEIC u otro formato que el navegador no abre: lo ve el servidor
    try {
      const esc = Math.min(1, LADO_MAX / Math.max(bmp.width, bmp.height));
      if (esc === 1 && archivo.size <= 2.5 * 1024 * 1024) return archivo;
      const lienzo = document.createElement('canvas');
      lienzo.width = Math.round(bmp.width * esc); lienzo.height = Math.round(bmp.height * esc);
      lienzo.getContext('2d').drawImage(bmp, 0, 0, lienzo.width, lienzo.height);
      const conAlfa = /png|webp/.test(archivo.type);   // una prenda ya recortada conserva su transparencia
      const tipo = conAlfa ? 'image/png' : 'image/jpeg';
      const blob = await new Promise(res => lienzo.toBlob(res, tipo, 0.92));
      if (!blob || blob.size >= archivo.size) return archivo;
      const nombre = archivo.name.replace(/\.[^.]+$/, '') + (conAlfa ? '.png' : '.jpg');
      return new File([blob], nombre, { type: tipo });
    } finally { bmp.close && bmp.close(); }
  }

  function subir(ruta, datos, alAvanzar) {
    return new Promise((ok, mal) => {
      const x = new XMLHttpRequest();
      x.open('POST', API + ruta);
      x.withCredentials = true;
      x.responseType = 'json';
      x.upload.onprogress = e => { if (e.lengthComputable) alAvanzar(e.loaded / e.total); };
      x.upload.onload = () => alAvanzar(1);
      x.onerror = () => mal(new Error('Sin conexión con RUFFS. Revisa la red y vuelve a intentarlo.'));
      x.ontimeout = () => mal(new Error('La subida tardó demasiado. Prueba con otra red.'));
      x.onload = () => {
        if (x.status === 401) { location.href = '/login?next=/armario'; mal(new Error('Sesión cerrada')); return; }
        const datosR = x.response;
        if (x.status < 200 || x.status >= 300) {
          let msg = datosR && (datosR.detail || datosR.error);
          if (Array.isArray(msg)) msg = msg.map(d => d.msg || JSON.stringify(d)).join('; ');
          mal(new Error(msg || `Error ${x.status}`));
          return;
        }
        ok(datosR);
      };
      x.timeout = 10 * 60 * 1000;
      x.send(datos);
    });
  }

  async function enviar(form, boton, ruta, textoTrabajando) {
    const original = boton.textContent;
    boton.disabled = true;
    boton.textContent = 'Preparando la foto…';
    try {
      const datos = new FormData(form);
      const archivo = datos.get('archivo');
      if (archivo && archivo.size) datos.set('archivo', await prepararFoto(archivo));
      return await subir(ruta, datos, f => {
        boton.textContent = f < 1 ? `Subiendo… ${Math.round(f * 100)} %` : textoTrabajando;
      });
    } finally { boton.disabled = false; boton.textContent = original; }
  }

  $('#form-prenda').addEventListener('submit', async e => {
    e.preventDefault();
    const form = e.currentTarget;
    const lento = setTimeout(() => aviso('La primera vez se descarga el modelo que quita el fondo (~170 MB)…'), 6000);
    try {
      const p = await enviar(form, $('#enviar-prenda'), '/prendas', 'Quitando el fondo…');
      S.prendas.unshift(p);
      $('#modal-prenda').close();
      form.reset(); limpiarPrenda(); mostrarLado();
      if (S.filtro && S.filtro !== p.grupo) { S.filtro = ''; pintarFiltros(); }
      pintarCloset();
      saltoContador();
      aviso(p.recorte ? `«${p.nombre}» ya cuelga en tu closet` : `«${p.nombre}» guardada (sin quitar el fondo)`, 'ok');
    } catch (err) { aviso(err.message, 'error'); }
    finally { clearTimeout(lento); }
  });

  $('#form-avatar').addEventListener('submit', async e => {
    e.preventDefault();
    const form = e.currentTarget;
    try {
      S.avatar = await enviar(form, $('#enviar-avatar'), '/avatar', 'Preparando tu avatar…');
      $('#modal-avatar').close();
      form.reset(); limpiarAvatar();
      S.pruebas.clear();
      cambioDeOutfit();
      ponerVista('2d');
      pintarAvatar();
      aviso('¡Avatar listo! Ahora elige prendas de tu closet', 'ok');
    } catch (err) { aviso(err.message, 'error'); }
  });

  $('#form-outfit').addEventListener('submit', async e => {
    e.preventDefault();
    const form = e.currentTarget;
    const url = S.pruebas.get(claveOutfit()) || '';
    try {
      const o = await api('/outfits', json({ nombre: form.nombre.value, prendas: [...S.puestas.values()], resultado: url.split('/').pop() || '', por_dentro: vaPorDentro() }));
      S.outfits.unshift(o);
      pintarOutfits();
      $('#modal-outfit').close();
      form.reset();
      aviso(`Outfit «${o.nombre}» guardado`, 'ok');
    } catch (err) { aviso(err.message, 'error'); }
  });

  // ─── cuenta de Hugging Face (más cuota para la vista realista) ───────────
  function pintarHF() {
    const h = S.hf || {};
    const b = $('#btn-hf');
    b.textContent = h.conectado ? `✓ Hugging Face${h.cuenta ? ': ' + h.cuenta : ''} · cuota de tu cuenta` : '✦ Más cuota para la vista realista';
    b.classList.toggle('conectado', !!h.conectado);
    $('#hf-pasos').hidden = !!h.conectado;
    $('#hf-listo').hidden = !h.conectado;
    $('#hf-nombre').textContent = h.cuenta || (h.origen === 'env' ? 'la cuenta del archivo .env' : 'tu cuenta');
    $('#hf-nota-env').hidden = h.origen !== 'env';
    $('#hf-borrar').hidden = h.origen !== 'ruffs';
    $('#hf-conectar').hidden = !!h.conectado;
    $('#hf-intro').hidden = !!h.conectado;
    const propios = h.spaces || {};
    document.querySelectorAll('#hf-spaces .space-fila').forEach(f => {
      const campo = f.querySelector('input');
      if (document.activeElement !== campo) campo.value = propios[f.dataset.rol] || '';
      const estado = f.querySelector('.space-estado');
      if (!propios[f.dataset.rol] && !estado.classList.contains('alerta')) { estado.textContent = ''; estado.className = 'nota space-estado'; }
    });
    $('#hf-solo').checked = !!h.solo_mis_spaces;
    const sinPropios = !Object.keys(propios).length;
    b.title = sinPropios ? '' : (h.solo_mis_spaces ? 'Tus fotos van solo a tus Spaces' : 'Tus Spaces primero; los públicos de respaldo');
    if (!sinPropios && h.conectado) b.textContent += h.solo_mis_spaces ? ' · solo tus Spaces 🔒' : ' · tus Spaces';
  }

  document.querySelectorAll('#hf-spaces [data-guardar-space]').forEach(boton => boton.addEventListener('click', async () => {
    const fila = boton.closest('.space-fila');
    const campo = fila.querySelector('input');
    const estado = fila.querySelector('.space-estado');
    boton.disabled = true; boton.textContent = 'Revisando…';
    try {
      const r = await api('/spaces', json({ rol: fila.dataset.rol, space: campo.value.trim() }));
      S.hf = r;
      const rev = r.revision;
      if (!rev) { estado.textContent = 'Quitado: se usa el Space público.'; estado.className = 'nota space-estado'; }
      else if (rev.avisos && rev.avisos.length) { estado.textContent = '⚠ ' + rev.avisos.join(' '); estado.className = 'nota space-estado alerta'; }
      else { estado.textContent = `✓ Listo: es tuyo, privado y con GPU (${rev.hardware || 'GPU'}).`; estado.className = 'nota space-estado ok'; }
      pintarHF();
    } catch (err) { estado.textContent = '✗ ' + err.message; estado.className = 'nota space-estado alerta'; }
    finally { boton.disabled = false; boton.textContent = 'Guardar'; }
  }));
  $('#hf-solo').addEventListener('change', async e => {
    try { S.hf = await api('/spaces/solo', json({ solo: e.target.checked })); pintarHF(); }
    catch (err) { aviso(err.message, 'error'); e.target.checked = !e.target.checked; }
  });

  $('#form-hf').addEventListener('submit', async e => {
    e.preventDefault();
    const campo = $('#hf-token');
    const boton = $('#hf-conectar');
    boton.disabled = true; boton.textContent = 'Comprobando…';
    try {
      S.hf = await api('/hf', json({ token: campo.value.trim() }));
      campo.value = '';
      pintarHF();
      aviso(`Listo: la vista realista usa la cuota de ${S.hf.cuenta || 'tu cuenta'} ✦`, 'ok');
    } catch (err) { aviso(err.message, 'error'); }
    finally { boton.disabled = false; boton.textContent = 'Conectar'; }
  });
  $('#hf-borrar').addEventListener('click', async () => {
    if (!(await confirmar('¿Desconectar Hugging Face?', 'Se borra el token de RUFFS. La vista realista vuelve a la cuota gratis sin cuenta.'))) return;
    try { S.hf = await api('/hf', { method: 'DELETE' }); pintarHF(); aviso('Cuenta de Hugging Face desconectada'); }
    catch (err) { aviso(err.message, 'error'); }
  });

  // ─── eventos generales ────────────────────────────────────────────────────
  document.addEventListener('click', e => {
    const abrir = e.target.closest('[data-abrir]');
    if (abrir) $('#' + abrir.dataset.abrir).showModal();
    const cerrar = e.target.closest('[data-cerrar]');
    if (cerrar) cerrar.closest('dialog').close();
    const aj = e.target.closest('[data-ajuste]');
    if (aj) ajustar(aj.dataset.ajuste);
    if (!e.target.closest('.puesta, .ajuste')) elegir(null);
  });
  document.querySelectorAll('dialog').forEach(d => d.addEventListener('click', e => { if (e.target === d) d.close(); }));
  $('#btn-prenda').addEventListener('click', () => $('#modal-prenda').showModal());
  $('#btn-avatar').addEventListener('click', () => $('#modal-avatar').showModal());
  el.btnReal.addEventListener('click', () => verRealista(false));
  $('#btn-ia').addEventListener('click', () => verRealista(true));
  el.btnQuitar.addEventListener('click', () => { ponerVista('2d'); [...S.puestas.values()].forEach(id => quitar(id, true)); cambioDeOutfit(); });
  el.btnOutfit.addEventListener('click', () => $('#modal-outfit').showModal());
  el.vista2d.addEventListener('click', () => ponerVista('2d'));
  el.vistaReal.addEventListener('click', () => ponerVista('real'));
  $('#fajado').addEventListener('click', e => {
    const b = e.target.closest('[data-fajado]');
    if (!b) return;
    if (S.vista === 'real') ponerVista('2d');
    ponerFajado(b.dataset.fajado === 'dentro');
  });
  document.addEventListener('keydown', e => {
    if (!S.elegida || e.target.closest('input, select, dialog')) return;
    const mapa = { Delete: 'quitar', Backspace: 'quitar', '+': 'mas', '-': 'menos', '[': 'izq', ']': 'der' };
    if (mapa[e.key]) { e.preventDefault(); ajustar(mapa[e.key]); }
  });
  addEventListener('resize', moverPista);

  // ─── estilistas (chat) ────────────────────────────────────────────────────
  const C = { lista: [], actual: '', chats: {}, ocupado: false };
  const elC = { cajon: $('#cajon'), equipo: $('#equipo'), conv: $('#conversacion'), sugs: $('#sugerencias'),
    form: $('#form-chat'), texto: $('#chat-texto'), enviar: $('#chat-enviar'), sub: $('#cajon-sub') };
  const iniciales = n => n.split(/\s+/).map(x => x[0]).join('').slice(0, 2).toUpperCase();
  const est = () => C.lista.find(e => e.id === C.actual) || C.lista[0];

  function guardarChats() {
    try {
      localStorage.setItem('armario.chats', JSON.stringify(C.chats));
      localStorage.setItem('armario.estilista', C.actual);
    } catch (_) { /* sin espacio o privado */ }
  }

  // texto seguro: se escapa todo y solo se permite **negrita** y saltos de línea
  function formatear(texto) {
    const esc = String(texto).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
    return esc.split(/\n{2,}/).map(par => '<p>' + par.replace(/\*\*(.+?)\*\*/g, '<b>$1</b>').replace(/\n/g, '<br>') + '</p>').join('');
  }

  function burbujaEstilista(e, contenido, extra = '') {
    const fila = crear('div', 'fila-estilista');
    fila.style.setProperty('--c', e.color);
    const cara = crear('div', 'mini-cara', iniciales(e.nombre));
    const b = crear('div', 'burbuja estilista ' + extra);
    if (typeof contenido === 'string') b.innerHTML = formatear(contenido); else b.appendChild(contenido);
    fila.append(cara, b);
    return { fila, b };
  }

  function propuesta(ids, porDentro = null) {
    const caja = crear('div', 'propuesta');
    const fotos = crear('div', 'propuesta-fotos');
    ids.forEach((id, i) => {
      const p = prenda(id);
      if (!p) return;
      const im = crear('img'); im.src = p.url; im.alt = p.nombre; im.title = p.nombre; im.style.animationDelay = (i * 60) + 'ms';
      fotos.appendChild(im);
    });
    const b = crear('button', 'boton primario', '✦ Ponérmelo');
    b.type = 'button';
    b.addEventListener('click', async () => {
      if (innerWidth < 900) cerrarCajon();
      await usarOutfit({ prendas: ids.filter(prenda), por_dentro: porDentro });
      aviso('Te puse el outfit de ' + est().nombre, 'ok');
    });
    caja.append(fotos, b);
    return caja;
  }

  function pintarEquipo() {
    elC.equipo.replaceChildren(...C.lista.map((e, i) => {
      const m = crear('button', 'miembro' + (e.id === C.actual ? ' activo' : ''));
      m.type = 'button'; m.setAttribute('role', 'option'); m.setAttribute('aria-selected', e.id === C.actual);
      m.style.setProperty('--c', e.color); m.style.setProperty('--i', i);
      m.append(crear('div', 'miembro-cara', iniciales(e.nombre)), crear('div', 'miembro-nombre', e.nombre), crear('div', 'miembro-titulo', e.titulo));
      m.addEventListener('click', () => elegirEstilista(e.id));
      return m;
    }));
  }

  function pintarConversacion() {
    const e = est();
    if (!e) return;
    elC.sub.textContent = `${e.nombre} · ${e.titulo}`;
    elC.cajon.style.setProperty('--c', e.color);
    const filas = [burbujaEstilista(e, e.saludo).fila];
    for (const m of C.chats[e.id] || []) {
      if (m.rol === 'usuario') filas.push(Object.assign(crear('div', 'burbuja usuario'), { innerHTML: formatear(m.texto) }));
      else {
        const { fila, b } = burbujaEstilista(e, m.texto, m.error ? 'error' : '');
        if (m.outfit && m.outfit.length) b.appendChild(propuesta(m.outfit, m.por_dentro ?? null));
        filas.push(fila);
      }
    }
    elC.conv.replaceChildren(...filas);
    elC.conv.scrollTop = elC.conv.scrollHeight;
    elC.sugs.replaceChildren(...(C.chats[e.id] || []).length > 2 ? [] : e.sugerencias.map((t, i) => {
      const c = crear('button', 'chip', t); c.type = 'button'; c.style.animationDelay = (i * 60) + 'ms';
      c.addEventListener('click', () => enviarChat(t));
      return c;
    }));
  }

  function elegirEstilista(id) {
    if (C.ocupado) return;
    C.actual = id;
    guardarChats();
    pintarEquipo();
    pintarConversacion();
    const activo = elC.equipo.querySelector('.miembro.activo');
    if (activo) activo.scrollIntoView({ behavior: REDUCIR ? 'auto' : 'smooth', inline: 'center', block: 'nearest' });
    elC.texto.focus();
  }

  async function enviarChat(texto) {
    texto = (texto || '').trim();
    const e = est();
    if (!texto || !e || C.ocupado) return;
    C.ocupado = true; elC.enviar.disabled = true;
    const hist = C.chats[e.id] = C.chats[e.id] || [];
    hist.push({ rol: 'usuario', texto });
    elC.texto.value = ''; ajustarAlto();
    pintarConversacion();
    const pensando = burbujaEstilista(e, crear('div'));
    pensando.b.classList.add('escribiendo'); pensando.b.innerHTML = '<span></span><span></span><span></span>';
    elC.conv.appendChild(pensando.fila); elC.conv.scrollTop = elC.conv.scrollHeight;
    try {
      const r = await api('/chat', json({ estilista: e.id, mensajes: hist.filter(m => !m.error).map(m => ({ rol: m.rol, texto: m.texto })).slice(-30), puestas: puestas() }));
      hist.push({ rol: 'estilista', texto: r.texto || '', outfit: r.outfit || [], por_dentro: r.por_dentro ?? null });
    } catch (err) {
      hist.push({ rol: 'estilista', texto: 'No pude responder: ' + err.message, error: true });
    } finally {
      C.ocupado = false; elC.enviar.disabled = false;
      guardarChats();
      pintarConversacion();
    }
  }

  function ajustarAlto() { elC.texto.style.height = 'auto'; elC.texto.style.height = Math.min(120, elC.texto.scrollHeight) + 'px'; }
  function abrirCajon() {
    elC.cajon.classList.add('abierto'); elC.cajon.setAttribute('aria-hidden', 'false');
    $('#btn-estilistas').setAttribute('aria-expanded', 'true');
    pintarConversacion();
    setTimeout(() => elC.texto.focus(), 300);
  }
  function cerrarCajon() {
    elC.cajon.classList.remove('abierto'); elC.cajon.setAttribute('aria-hidden', 'true');
    $('#btn-estilistas').setAttribute('aria-expanded', 'false');
  }

  $('#btn-estilistas').addEventListener('click', () => (elC.cajon.classList.contains('abierto') ? cerrarCajon() : abrirCajon()));
  $('#btn-cerrar-cajon').addEventListener('click', cerrarCajon);
  $('#btn-nueva-conv').addEventListener('click', () => { if (C.ocupado) return; C.chats[C.actual] = []; guardarChats(); pintarConversacion(); });
  elC.form.addEventListener('submit', ev => { ev.preventDefault(); enviarChat(elC.texto.value); });
  elC.texto.addEventListener('input', ajustarAlto);
  elC.texto.addEventListener('keydown', ev => { if (ev.key === 'Enter' && !ev.shiftKey) { ev.preventDefault(); enviarChat(elC.texto.value); } });
  document.addEventListener('keydown', ev => { if (ev.key === 'Escape' && elC.cajon.classList.contains('abierto') && !document.querySelector('dialog[open]')) cerrarCajon(); });

  async function iniciarEstilistas() {
    try { C.lista = await api('/estilistas'); } catch (_) { $('#btn-estilistas').hidden = true; return; }
    try { C.chats = JSON.parse(localStorage.getItem('armario.chats') || '{}') || {}; } catch (_) { C.chats = {}; }
    const previo = localStorage.getItem('armario.estilista');
    C.actual = C.lista.some(e => e.id === previo) ? previo : (C.lista[0] || {}).id;
    pintarEquipo();
  }

  // ─── inicio ───────────────────────────────────────────────────────────────
  async function iniciar() {
    try {
      const d = await api('/estado');
      Object.assign(S, { avatar: d.avatar, prendas: d.prendas, outfits: d.outfits, categorias: d.categorias, probador: d.probador_disponible, hf: d.hf || S.hf, tiposAbajo: d.tipos_abajo || {} });
    } catch (e) { aviso('No pude abrir el armario: ' + e.message, 'error'); return; }
    const grupoRopa = crear('optgroup'); grupoRopa.label = 'Ropa';
    const grupoAcc = crear('optgroup'); grupoAcc.label = 'Accesorios';
    const tipos = S.tiposAbajo || {};
    for (const k of ['superior', 'abrigo', 'inferior', 'vestido', 'calzado']) {
      if (!S.categorias[k]) continue;
      if (k === 'inferior' && Object.keys(tipos).length) {
        for (const t of ORDEN_TIPOS) if (tipos[t]) grupoRopa.appendChild(Object.assign(crear('option', '', tipos[t].nombre), { value: t }));
      } else grupoRopa.appendChild(Object.assign(crear('option', '', S.categorias[k].nombre), { value: k }));
    }
    for (const [k, v] of Object.entries(S.categorias)) if (v.grupo === 'accesorios') grupoAcc.appendChild(Object.assign(crear('option', '', v.nombre), { value: k }));
    $('#sel-categoria').replaceChildren(grupoRopa, grupoAcc);
    $('#sel-categoria').value = 'superior';
    mostrarLado();
    pintarFiltros();
    pintarCloset();
    pintarOutfits();
    pintarAvatar();
    pintarHF();
    moverPista();
    let previas = [];
    try { previas = JSON.parse(localStorage.getItem('armario.puestas') || '[]'); } catch (_) { /* nada */ }
    try { S.porDentro = localStorage.getItem('armario.porDentro') === '1'; } catch (_) { /* nada */ }
    for (const id of previas) {
      const p = prenda(id);
      if (p && !S.puestas.has(p.categoria)) { S.puestas.set(p.categoria, id); crearPuesta(p); }
    }
    for (const o of S.outfits) {
      if (!o.url || !o.prendas.length) continue;
      S.pruebas.set(claveDe(o.prendas, o.por_dentro), o.url);
    }
    marcarTarjetas();
    actualizarBotones();
    cambioDeOutfit();
  }
  iniciar();
  iniciarEstilistas();
})();
