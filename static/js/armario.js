// RUFFS · Armario virtual (/armario)
// Vista 2D instantánea: tus prendas recortadas sobre tu avatar (arrastrar, escalar, girar).
// Vista realista vía /api/armario/probar (se guarda y se reutiliza): con la generación de imágenes de
// RUFFS (tu API key, 2 poses que se deslizan, con su costo) o con Hugging Face (gratis).
(() => {
  'use strict';

  const $ = (s, el = document) => el.querySelector(s);
  const API = '/api/armario';
  const REDUCIR = matchMedia('(prefers-reduced-motion: reduce)').matches;
  const SEG_POR_PRENDA = 22;

  // Por si el servidor no manda posiciones (versión vieja): x = centro, y = borde superior, w = ancho, en %.
  const RANURAS = {
    superior: { x: 50, y: 17.5, w: 52 }, abrigo: { x: 50, y: 16.5, w: 60 }, vestido: { x: 50, y: 17.5, w: 54 },
    inferior: { x: 50, y: 45, w: 40 }, calzado: { x: 50, y: 89, w: 36 }, traje: { x: 50, y: 16.5, w: 60 }, accesorio: { x: 58, y: 26, w: 14, centro: true },
  };
  // Lo que no se lleva a la vez, por casillero (el servidor manda la misma tabla en /estado)
  let EXCLUYE = { vestido: ['superior', 'inferior', 'traje'], superior: ['vestido'], inferior: ['vestido', 'traje'],
    traje: ['abrigo', 'inferior', 'vestido'], abrigo: ['traje'] };
  const FILTROS = [['', 'Todo'], ['arriba', 'Arriba'], ['abrigos', 'Polerones y chaquetas'], ['abajo', 'Abajo'],
    ['vestidos', 'Vestidos'], ['trajes', 'Trajes'], ['calzado', 'Calzado'], ['accesorios', 'Accesorios']];
  // Del nombre del archivo a la categoría (lo más específico primero).
  const ADIVINAR = [
    ['corbata', /corbat|humita|pajarita|\btie\b/i], ['reloj', /reloj|smartwatch|watch/i], ['pulsera', /pulsera|brazalete|esclava|bracelet/i],
    ['collar', /collar|cadena|colgante|gargantilla|necklace/i], ['aros', /\baros?\b|arete|pendiente|earring/i],
    ['lentes', /lentes|gafas|anteojos|glasses/i], ['sombrero', /sombrero|gorr[oa]|jockey|boina|beanie|\bhat\b|\bcap\b/i],
    ['cinturon', /cintur[oó]n|correa|\bbelt\b/i], ['bufanda', /bufanda|pa[nñ]uelo|scarf/i],
    ['bolso', /bolso|cartera|mochila|morral|ri[nñ]onera|\bbag\b|tote/i],
    ['sandalias', /sandalia|\bchalas?\b|ojota|hawaiana|chancla|\bslides?\b/i],
    ['zapatos', /zapat|bota|botin|tenis|mocas|taco|shoe|sneaker/i],
    ['pantalon_traje', /pantal\w*\s+de\s+(traje|vestir)/i],
    ['saco', /\bsaco\b|blazer|americana|chaqueta de traje|vest[oó]n/i],
    ['traje', /\btraje\b|\bterno\b|\bsuit\b|smoking|esmoquin|tuxedo/i],
    ['vestido', /vestido|enterito|jumpsuit|overol|dress/i],
    ['calza', /calza|legging|jegging|tights/i], ['falda', /falda|pollera|skirt/i],
    ['bermuda', /bermuda|\bshorts?\b|pantaloneta/i], ['pantalon', /pantal|jean|buzo|jogger|pants|chino|cargo|trouser/i],
    ['chaqueta', /chaqueta|casaca|parka|abrigo|campera|jacket|coat|cortaviento|poler[oó]n|sudadera|hoodie|sweater|su[eé]ter|chaleco|jersey|cardigan|polar/i],
    ['camisa_formal', /camisa\s+(formal|de\s+vestir|de\s+traje|francesa)|dress\s*shirt/i],
    ['camisa', /camis|blusa|oxford|guayabera|\bshirt\b/i],
    ['polera', /polera|camiseta|remera|\btop\b|musculosa|\bpolo\b|t.?shirt|\btee\b/i],
  ];
  const CON_LADO = cat => !!((S.categorias[cat] || {}).lado);
  const ORDEN_TIPOS = ['pantalon', 'bermuda', 'falda', 'calza'];
  // Casilleros de la vista 2D (estilo videojuego), de la cabeza a los pies.
  const CASILLEROS = [['sombrero', '🧢'], ['lentes', '🕶️'], ['aros', '💎'], ['collar', '📿'], ['bufanda', '🧣'],
    ['corbata', '👔'], ['superior', '👕'], ['abrigo', '🧥'], ['vestido', '👗'], ['traje', '🤵'], ['cinturon', '➰'], ['inferior', '👖'],
    ['reloj', '⌚'], ['pulsera', '💫'], ['bolso', '👜'], ['calzado', '👞'], ['accesorio', '✨']];
  const CORTO = { abrigo: 'Chaqueta', inferior: 'Abajo', accesorio: 'Otro', calzado: 'Zapatos', traje: 'Traje' };
  // Orden de los tipos en el selector al subir una prenda (y al tocar «tipo» en el ajuste)
  const ORDEN_TIPOS_DE = { superior: ['polera', 'camisa', 'camisa_formal'], abrigo: ['chaqueta', 'saco'],
    inferior: ['pantalon', 'bermuda', 'falda', 'calza', 'pantalon_traje'], calzado: ['zapatos', 'sandalias'] };
  const esCamisa = p => !!p && p.categoria === 'superior' && (p.tipo === 'camisa' || p.tipo === 'camisa_formal');
  const esCamisaCasual = p => !!p && p.categoria === 'superior' && p.tipo === 'camisa';   // la que va abierta encima
  const casilleroDe = id => { for (const [k, v] of S.puestas) if (v === id) return k; return null; };
  const nombreCategoria = p => p.nombre_categoria || (S.categorias[p.categoria] || {}).nombre || p.categoria;

  const S = {
    avatar: null, avatarOculto: false, prendas: [], outfits: [], categorias: {}, probador: false,
    puestas: new Map(),       // categoria -> id de prenda
    filtro: '', elegida: null, vista: '2d',
    pruebas: new Map(),       // clave de outfit -> url del resultado
    conAccesorios: new Set(), // claves cuyo resultado tiene accesorios pegados (se pueden pasar por IA)
    porDentro: false,         // polera/camisa metida en el pantalón o la falda
    abrochado: null,          // chaqueta/abrigo: true abrochada, false abierta, null como en la foto
    guardarTimer: null,
    hf: { conectado: false, origen: '', cuenta: '' },
    poses: new Map(),         // clave de outfit -> urls de las poses
    costos: new Map(),        // clave de outfit -> { usd, motor, modelo }
    pose: 0,                  // pose que se está viendo
    vistaCfg: null,           // motor y modelo de la vista realista (/vista)
    moneda: 'CLP', dolar: 950,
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
    try { localStorage.setItem('armario.puestas', JSON.stringify(puestas())); } catch (_) { /* privado */ }
  }

  // ─── avatar ───────────────────────────────────────────────────────────────
  function pintarAvatar() {
    const a = S.avatar;
    const ver = !!a && !S.avatarOculto;       // oculto: ni siquiera se carga la foto, queda la silueta
    el.vacioAvatar.hidden = !!a;
    el.silueta.toggleAttribute('hidden', ver);
    el.avatarImg.hidden = !ver;
    pintarOjo();
    if (ver) {
      el.avatarImg.onload = () => {
        const { naturalWidth: w, naturalHeight: h } = el.avatarImg;
        if (w && h) el.figura.style.aspectRatio = `${w} / ${h}`;
        recolocarTodo();
      };
      el.avatarImg.src = a.url;
    } else {
      el.avatarImg.onload = null;
      el.avatarImg.removeAttribute('src');
      el.figura.style.aspectRatio = '';
    }
    actualizarBotones();
  }

  function pintarOjo() {
    const b = $('#btn-ocultar-avatar');
    b.hidden = !S.avatar || S.vista === 'real';
    b.setAttribute('aria-pressed', S.avatarOculto);
    b.title = S.avatarOculto ? 'Volver a mostrar tu foto' : 'Mostrar una silueta en vez de tu foto (la vista realista sigue igual)';
    $('#ojo-texto').textContent = S.avatarOculto ? 'Mostrar mi foto' : 'Ocultar mi foto';
  }
  $('#btn-ocultar-avatar').addEventListener('click', async () => {
    const antes = S.avatarOculto;
    S.avatarOculto = !antes;
    pintarAvatar();
    try { await api('/avatar/oculto', json({ oculto: S.avatarOculto })); }
    catch (e) { S.avatarOculto = antes; pintarAvatar(); aviso('No pude guardar el cambio: ' + e.message, 'error'); }
  });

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
    img.src = p.url; img.alt = p.nombre; img.loading = 'lazy'; img.draggable = false;
    foto.appendChild(img);
    if (p.deseo) { t.classList.add('deseo'); t.appendChild(crear('span', 'deseo-cinta', '♡ Deseo')); t.title = 'Probármela · mantén apretada para más opciones'; }
    const info = crear('div', 'tarjeta-info');
    info.appendChild(crear('div', 'tarjeta-nombre', p.nombre));
    const meta = crear('div', 'tarjeta-meta', nombreCategoria(p));
    if (p.lado) meta.appendChild(crear('span', 'solo-2d', p.lado === 'izquierda' ? 'mano izq.' : 'mano der.'));
    info.appendChild(meta);
    if (p.deseo && p.precio) info.appendChild(crear('div', 'tarjeta-precio', fmtPrecio(p.precio, p.moneda)));
    cuerpo.append(foto, info);
    const borrar = crear('button', 'tarjeta-borrar', '✕');
    borrar.type = 'button'; borrar.title = p.deseo ? 'Borrar de la lista de deseos' : 'Borrar del closet'; borrar.setAttribute('aria-label', `Borrar ${p.nombre}`);
    borrar.addEventListener('click', e => { e.stopPropagation(); borrarPrenda(p, t); });
    t.append(borrar, cuerpo);
    const accion = () => alternar(p.id, img);
    t.addEventListener('click', accion);
    t.addEventListener('keydown', e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); accion(); } });
    return t;
  }

  // La ropa cuelga en el colgador; los accesorios van en los cajones de un estante y los zapatos en la zapatera.
  const grupoDe = p => p.grupo || (S.categorias[p.categoria] || {}).grupo;

  function seccionEstante(titulo, clase, items) {
    const s = crear('div', 'estante-seccion');
    const h = crear('h3', 'estante-titulo', titulo);
    const caja = crear('div', clase);
    items.forEach((p, i) => { const t = tarjeta(p, i); t.classList.add('en-cajon'); caja.appendChild(t); });
    s.append(h, caja);
    return s;
  }

  function pintarCloset() {
    const lista = S.prendas.filter(p => !p.deseo && (!S.filtro || grupoDe(p) === S.filtro));
    const ropa = lista.filter(p => !['accesorios', 'calzado', 'trajes'].includes(grupoDe(p)));
    const trajes = lista.filter(p => grupoDe(p) === 'trajes');
    const accesorios = lista.filter(p => grupoDe(p) === 'accesorios');
    const zapatos = lista.filter(p => grupoDe(p) === 'calzado');
    const hijos = ropa.map(tarjeta);
    if (trajes.length) {      // los trajes completos cuelgan en su funda, aparte del resto
      const s = crear('section', 'trajes');
      s.setAttribute('aria-label', 'Trajes completos');
      s.appendChild(crear('h3', 'trajes-titulo', 'Trajes · conjuntos completos'));
      const caja = crear('div', 'trajes-rejilla');
      trajes.forEach((p, i) => {
        const t = tarjeta(p, i);
        t.classList.add('conjunto');
        t.querySelector('.tarjeta-cuerpo').appendChild(crear('span', 'conjunto-cinta', 'Conjunto completo'));
        caja.appendChild(t);
      });
      s.appendChild(caja);
      hijos.push(s);
    }
    if (accesorios.length || zapatos.length) {
      const est = crear('section', 'estante');
      est.setAttribute('aria-label', 'Estante de accesorios y zapatos');
      if (accesorios.length) est.appendChild(seccionEstante('Cajones · accesorios', 'cajones', accesorios));
      if (zapatos.length) est.appendChild(seccionEstante('Zapatera', 'cajones zapatera', zapatos));
      hijos.push(est);
    }
    el.rejilla.replaceChildren(...hijos);
    const barra = $('.barra-colgador');
    if (barra) barra.hidden = !ropa.length;
    const enCloset = S.prendas.filter(p => !p.deseo).length;
    el.vacioCloset.hidden = S.prendas.length > 0;
    el.rejilla.hidden = enCloset === 0;
    el.contador.textContent = enCloset;
    // la lista de deseos: lo que aún no tienes (también se filtra por categoría)
    const deseos = S.prendas.filter(p => p.deseo);
    const visibles = deseos.filter(p => !S.filtro || grupoDe(p) === S.filtro);
    $('#rejilla-deseos').replaceChildren(...visibles.map(tarjeta));
    $('#contador-deseos').textContent = deseos.length;
    pintarAtajos();
    pintarTotalDeseos();
    $('#deseos-nota').textContent = deseos.length
      ? 'Ropa que aún no tienes: pruébatela antes de comprarla. Mantén apretada una prenda para pasarla a tu armario o eliminarla.'
      : 'Agrega ropa que aún no tienes para ver cómo te queda antes de comprarla.';
  }

  function pintarAtajos() {
    const nd = S.prendas.filter(p => p.deseo).length, no = S.outfits.length;
    $('#atajo-deseos').textContent = nd;
    $('#atajo-outfits').textContent = no;
    $('#atajos [data-ir="bloque-deseos"]').hidden = !nd;
    $('#atajos [data-ir="bloque-outfits"]').hidden = !no;
    $('#atajos').hidden = !nd && !no;
  }
  $('#atajos').addEventListener('click', e => {
    const b = e.target.closest('[data-ir]');
    if (b) document.getElementById(b.dataset.ir).scrollIntoView({ behavior: REDUCIR ? 'auto' : 'smooth', block: 'start' });
  });

  function marcarTarjetas() {
    const puestas = new Set(S.puestas.values());
    $('.closet').querySelectorAll('.tarjeta').forEach(t => t.classList.toggle('puesta-ya', puestas.has(t.dataset.id)));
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
  const puedeMeter = () => S.puestas.has('superior') && (S.puestas.has('inferior') || S.puestas.has('traje')) && !S.puestas.has('vestido');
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
    pintarChaqueta();
    cambioDeOutfit();
  }

  // ─── chaqueta abierta / abrochada (solo en la vista realista) ─────────────
  // Con chaqueta, saco o traje se abrocha la chaqueta; con una camisa sola, la camisa. La camisa que va
  // encima de una polera (en el casillero de la chaqueta) siempre va abierta.
  function queSeAbrocha() {
    const capa = prenda(S.puestas.get('abrigo'));
    if (S.puestas.has('traje') || (capa && !esCamisa(capa))) return 'chaqueta';
    if (capa) return '';
    return esCamisa(prenda(S.puestas.get('superior'))) ? 'camisa' : '';
  }
  const puedeAbrochar = () => !!queSeAbrocha();
  const estadoChaqueta = () => (puedeAbrochar() ? S.abrochado : null);

  function pintarChaqueta() {
    const caja = $('#chaqueta');
    const que = queSeAbrocha();
    caja.hidden = !que;
    caja.querySelector('.fajado-titulo').textContent = que === 'camisa' ? 'Camisa' : 'Chaqueta';
    caja.setAttribute('aria-label', que === 'camisa' ? 'Camisa' : 'Chaqueta o abrigo');
    const cerrar = caja.querySelector('[data-chaqueta="cerrada"]');
    if (cerrar) cerrar.textContent = que === 'camisa' ? 'Cerrada' : 'Abrochada';
    caja.querySelectorAll('button').forEach(b => {
      const activo = S.abrochado !== null && (b.dataset.chaqueta === 'cerrada') === S.abrochado;
      b.classList.toggle('activo', activo);
      b.setAttribute('aria-pressed', activo);
    });
  }

  function ponerChaqueta(valor) {
    S.abrochado = valor === null || valor === undefined ? null : !!valor;
    try { localStorage.setItem('armario.abrochado', S.abrochado === null ? '' : (S.abrochado ? '1' : '0')); } catch (_) { /* privado */ }
    pintarChaqueta();
    cambioDeOutfit();
  }

  // ─── casilleros (vista 2D estilo videojuego) ──────────────────────────────
  function pintarCasilleros() {
    const caja = $('#casilleros');
    if (!caja) return;
    if (!caja.children.length) {
      for (const [cat, icono] of CASILLEROS) {
        if (!S.categorias[cat]) continue;
        const b = crear('div', 'casillero');
        b.dataset.cat = cat;
        b.tabIndex = 0;
        b.setAttribute('role', 'button');
        b.append(crear('span', 'casillero-icono', icono), crear('span', 'casillero-nombre', CORTO[cat] || (S.categorias[cat].nombre || cat).split(' / ')[0]));
        const x = crear('button', 'casillero-quitar', '✕');
        x.type = 'button';
        x.setAttribute('aria-label', 'Quitármela');
        b.appendChild(x);
        caja.appendChild(b);
      }
    }
    caja.querySelectorAll('.casillero').forEach(b => {
      const id = S.puestas.get(b.dataset.cat) || '';
      const p = id && prenda(id);
      const antes = b.dataset.id || '';
      b.dataset.id = p ? id : '';
      b.classList.toggle('lleno', !!p);
      b.classList.toggle('elegido', !!p && S.elegida === id);
      const nombre = (S.categorias[b.dataset.cat] || {}).nombre || b.dataset.cat;
      b.title = p ? `${p.nombre} · toca para ajustarla` : `${nombre}: vacío · toca para ver tus prendas de este tipo`;
      b.setAttribute('aria-label', p ? `${nombre}: ${p.nombre}` : `${nombre}: vacío`);
      let img = b.querySelector('img');
      if (p) {
        if (!img) { img = crear('img'); img.alt = ''; b.insertBefore(img, b.firstChild); }
        if (img.getAttribute('src') !== p.url) img.src = p.url;
        b.querySelector('.casillero-icono').hidden = true;
        if (antes !== id && !REDUCIR && !b.classList.contains('esperando')) { b.classList.remove('recien'); void b.offsetWidth; b.classList.add('recien'); }
      } else {
        if (img) img.remove();
        b.querySelector('.casillero-icono').hidden = false;
      }
    });
  }

  function tocarCasillero(b, quitarla) {
    const id = b.dataset.id;
    if (id && quitarla) { quitar(id); return; }
    if (id) {
      if (S.vista === 'real') ponerVista('2d');
      elegir(id);
      const n = nodoPuesta(id);
      if (n && !REDUCIR) n.animate([{ filter: 'brightness(1.6)' }, { filter: 'brightness(1)' }], { duration: 500 });
      return;
    }
    const grupo = (S.categorias[b.dataset.cat] || {}).grupo || '';
    S.filtro = grupo;
    pintarFiltros();
    pintarCloset();
    const closet = $('.closet');
    if (closet) closet.scrollIntoView({ behavior: REDUCIR ? 'auto' : 'smooth', block: 'start' });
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
    // con la pestaña en segundo plano la animación puede no terminar nunca: no esperar más de ~1 s
    await Promise.race([anim.finished.catch(() => {}), esperar(1000)]);
    clon.remove();
  }

  async function poner(id, desdeImg, casillero_ = null) {
    const p = prenda(id);
    if (!p) return;
    const slot = casillero_ || p.categoria;
    const ya = casilleroDe(id);
    if (ya && ya !== slot) quitar(id, true);
    const req = (S.categorias[p.categoria] || {}).requiere;
    if (req && !S.puestas.has(req)) {
      aviso(`${p.nombre} va con camisa: ponte primero una camisa o polera`, 'error');
      const t = $('.closet').querySelector(`.tarjeta[data-id="${id}"]`);
      if (t && !REDUCIR) t.animate([{ transform: 'translateX(0)' }, { transform: 'translateX(-6px)' }, { transform: 'translateX(6px)' }, { transform: 'translateX(0)' }], { duration: 320 });
      return;
    }
    for (const otra of [slot, ...(EXCLUYE[slot] || [])]) {
      if (S.puestas.has(otra) && S.puestas.get(otra) !== id) quitar(S.puestas.get(otra), true);
    }
    S.puestas.set(slot, id);
    const n = crearPuesta(p);
    n.style.opacity = '0';
    marcarTarjetas();
    actualizarBotones();
    cambioDeOutfit();
    // la prenda vuela a su casillero del inventario (en el avatar 2D ya no se dibuja)
    const casillero = $(`#casilleros .casillero[data-cat="${slot}"]`);
    if (casillero) casillero.classList.add('esperando');
    await volar(desdeImg, casillero || n, p.url);
    if (casillero) {
      casillero.classList.remove('esperando', 'recien');
      if (!REDUCIR) { void casillero.offsetWidth; casillero.classList.add('recien'); }
    }
    n.style.opacity = '';
    if (!REDUCIR) n.animate([{ transform: `${n.style.transform} scale(1.08)` }, { transform: `${n.style.transform} scale(1)` }],
      { duration: 480, easing: 'cubic-bezier(.34,1.56,.64,1)' });
    guardarPuestasLocal();
  }

  function quitar(id, silencioso = false) {
    const p = prenda(id);
    const k = casilleroDe(id);
    if (k) S.puestas.delete(k);
    // sin la polera de abajo, la camisa que iba encima pasa a ser la prenda de arriba
    const encima = k === 'superior' && prenda(S.puestas.get('abrigo'));
    if (encima && encima.categoria === 'superior') { S.puestas.delete('abrigo'); S.puestas.set('superior', encima.id); }
    // sin camisa no hay corbata
    for (const [cat, v] of Object.entries(S.categorias)) {
      if (p && k && v.requiere === k && !S.puestas.has(k) && S.puestas.has(cat)) quitar(S.puestas.get(cat), true);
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
    document.querySelectorAll('#casilleros .casillero').forEach(b => b.classList.toggle('elegido', !!id && b.dataset.id === id));
    el.capas.querySelectorAll('.puesta').forEach(n => n.classList.toggle('elegida', n.dataset.id === id));
    const p = id && prenda(id);
    el.ajuste.hidden = !p;
    if (p) el.ajusteNombre.textContent = p.nombre;
    $('#btn-mano').hidden = !(p && CON_LADO(p.categoria));
    const bt = $('#btn-tipo');
    bt.hidden = !(p && (ORDEN_TIPOS_DE[p.categoria] || []).length > 1 && (S.tipos || {})[p.categoria]);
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
    const orden = ORDEN_TIPOS_DE[p.categoria] || ORDEN_TIPOS;
    const i = orden.indexOf(p.tipo);
    const tipo = orden[(i + 1) % orden.length];
    try {
      Object.assign(p, await api(`/prendas/${p.id}`, json({ tipo }, 'PATCH')));
      cambioDeOutfit();
      pintarCloset(); marcarTarjetas(); elegir(p.id);
      aviso(`«${p.nombre}» ahora es: ${nombreCategoria(p)}`);
    } catch (e) { aviso(e.message, 'error'); }
  }

  // ─── vista realista ───────────────────────────────────────────────────────
  const puestas = () => { const e = [...S.puestas.entries()]; return [...e.filter(([k]) => k !== 'abrigo'), ...e.filter(([k]) => k === 'abrigo')].map(([, id]) => id); };
  // Para poner una lista de prendas: si hay dos de arriba, la camisa va encima (casillero de la chaqueta)
  function casillerosDe(ids) {
    const ps = ids.map(prenda).filter(Boolean);
    const arriba = ps.filter(p => p.categoria === 'superior');
    let sobre = null;
    if (arriba.length >= 2) { const cam = arriba.filter(esCamisaCasual); sobre = (cam.length ? cam[cam.length - 1] : arriba[arriba.length - 1]).id; }
    return [...ps.filter(p => p.id !== sobre).map(p => [p.id, p.categoria]), ...(sobre ? [[sobre, 'abrigo']] : [])];
  }
  const probables = () => puestas().filter(id => (prenda(id) || {}).probable);
  const claveDe = (ids, dentro, abrochado = null) => ids.map(id => { const p = prenda(id) || {}; return `${id}:${p.lado || ''}:${p.tipo || ''}:${JSON.stringify(p.ajuste || {})}`; }).sort().join('|')
    + (dentro ? '|dentro' : '') + (abrochado === null || abrochado === undefined ? '' : (abrochado ? '|cerrada' : '|abierta'));
  const claveOutfit = () => claveDe(puestas(), vaPorDentro(), estadoChaqueta());

  function cambioDeOutfit() {
    S.pose = 0;
    const url = S.pruebas.get(claveOutfit());
    el.vistaReal.disabled = !url;
    if (S.vista === 'real' && !url) ponerVista('2d');
    $('#btn-ia').hidden = !(S.vista === 'real' && S.conAccesorios.has(claveOutfit()));
  }

  function actualizarBotones() {
    pintarFajado();
    pintarChaqueta();
    pintarCasilleros();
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

  // ─── poses y costo de la vista realista ───────────────────────────────────
  const posesDe = clave => S.poses.get(clave) || (S.pruebas.get(clave) ? [S.pruebas.get(clave)] : []);

  function pintarPoses() {
    const lista = posesDe(claveOutfit());
    const caja = $('#poses');
    const varias = lista.length > 1;
    caja.hidden = !(S.vista === 'real' && lista.length);       // siempre, por el botón de descargar
    caja.querySelectorAll('[data-pose]').forEach(b => { b.hidden = !varias; });
    $('#pose-puntos').hidden = !varias;
    const actual = lista[Math.min(S.pose, lista.length - 1)] || '';
    const bajar = $('#btn-descargar');
    bajar.href = actual ? actual + (actual.includes('?') ? '&' : '?') + 'descargar=1' : '#';
    const fecha = new Date().toISOString().slice(0, 10);
    bajar.download = `RUFFS-outfit-${fecha}${varias ? '-pose' + (S.pose + 1) : ''}.jpg`;
    $('#pose-puntos').replaceChildren(...lista.map((_, i) => crear('i', i === S.pose ? 'activo' : '')));
    $('#pose-puntos').setAttribute('aria-label', `Pose ${S.pose + 1} de ${lista.length}`);
  }

  function cambiarPose(paso) {
    if (S.vista !== 'real') return;
    const lista = posesDe(claveOutfit());
    if (lista.length < 2) return;
    S.pose = (S.pose + paso + lista.length) % lista.length;
    const img = el.fotoReal;
    const entra = () => {
      if (!REDUCIR) img.animate([{ transform: `translateX(calc(-50% + ${paso > 0 ? 40 : -40}px))`, opacity: 0 },
        { transform: 'translateX(-50%)', opacity: 1 }], { duration: 320, easing: 'cubic-bezier(.22,1,.36,1)' });
    };
    img.onload = entra;
    img.src = lista[S.pose];
    pintarPoses();
  }

  function fmtCosto(usd) {
    const v = Number(usd);
    if (!(v > 0)) return '';
    if (S.moneda === 'USD') return 'US$' + (v < 0.01 ? v.toFixed(4) : v < 1 ? v.toFixed(3) : v.toFixed(2));
    const clp = v * (S.dolar || 950);
    return '$' + clp.toLocaleString('es-CL', { maximumFractionDigits: clp < 10 ? 1 : 0 }) + ' CLP';
  }

  // Precios de la lista de deseos (en su moneda) y el total, en tu moneda y en la otra
  function fmtPrecio(v, moneda) {
    v = Number(v) || 0;
    return moneda === 'USD' ? 'US$' + v.toLocaleString('es-CL', { maximumFractionDigits: 2 })
      : '$' + Math.round(v).toLocaleString('es-CL') + ' CLP';
  }
  function pintarTotalDeseos() {
    const caja = $('#deseos-total');
    if (!caja) return;
    const deseos = S.prendas.filter(p => p.deseo);
    const con = deseos.filter(p => p.precio);
    caja.hidden = !con.length;
    if (!con.length) return;
    const dolar = S.dolar || 950;
    const clp = con.reduce((s, p) => s + (p.moneda === 'USD' ? p.precio * dolar : p.precio), 0);
    const usd = clp / dolar;
    const [a, b] = S.moneda === 'USD' ? [fmtPrecio(usd, 'USD'), fmtPrecio(clp, 'CLP')] : [fmtPrecio(clp, 'CLP'), fmtPrecio(usd, 'USD')];
    const faltan = deseos.length - con.length;
    caja.replaceChildren(crear('span', 'deseos-total-etiqueta', 'Comprar todo: '), crear('b', '', a), crear('span', 'deseos-total-otra', ` ≈ ${b}`),
      ...(faltan ? [crear('span', 'deseos-total-otra', ` · ${faltan} sin precio`)] : []));
    caja.title = `Con el dólar a $${Math.round(dolar).toLocaleString('es-CL')} CLP`;
  }

  let precioDe = null;
  function abrirPrecio(p) {
    precioDe = p;
    const f = $('#form-precio');
    $('#precio-de').textContent = p.nombre;
    f.precio.value = p.precio ? (p.moneda === 'USD' ? String(p.precio).replace('.', ',') : Math.round(p.precio).toLocaleString('es-CL')) : '';
    f.moneda.value = p.moneda || S.moneda || 'CLP';
    $('#btn-quitar-precio').hidden = !p.precio;
    $('#modal-precio').showModal();
    setTimeout(() => f.precio.focus(), 50);
  }
  async function guardarPrecio(precio, moneda) {
    const p = precioDe;
    if (!p) return;
    try {
      const n = await api(`/prendas/${p.id}`, json({ precio, moneda }, 'PATCH'));
      S.prendas = S.prendas.map(x => (x.id === p.id ? n : x));
      $('#modal-precio').close();
      pintarCloset(); marcarTarjetas();
      aviso(n.precio ? `«${n.nombre}»: ${fmtPrecio(n.precio, n.moneda)}` : `«${n.nombre}» quedó sin precio`, 'ok');
    } catch (e) { aviso(e.message, 'error'); }
  }
  $('#form-precio').addEventListener('submit', e => { e.preventDefault(); const f = e.currentTarget; guardarPrecio(f.precio.value.trim() || 0, f.moneda.value); });
  $('#btn-quitar-precio').addEventListener('click', () => guardarPrecio(0, $('#form-precio').moneda.value));

  async function cargarMoneda() {
    try {
      const r = await fetch('/api/auth/settings', { credentials: 'same-origin' });
      if (r.ok) { const s = await r.json(); S.moneda = String(s.cost_currency || 'CLP').toUpperCase() === 'USD' ? 'USD' : 'CLP'; }
    } catch (_) { /* sin ajustes: pesos */ }
    try {
      const r = await fetch('/api/auth/fx/usd-clp', { credentials: 'same-origin' });
      if (r.ok) { const d = await r.json(); if (d.usd_clp > 0) S.dolar = d.usd_clp; }
    } catch (_) { /* dólar aproximado */ }
    pintarTotalDeseos();
    pintarCosto();
    pintarOutfits();
    pintarVistaCfg();
  }

  function pintarCosto() {
    const p = $('#costo-vista');
    const c = S.costos.get(claveOutfit());
    if (S.vista !== 'real' || !c) { p.hidden = true; return; }
    const total = (S.vistaCfg || {}).gasto_total_usd;
    const n = posesDe(claveOutfit()).length;
    if (c.motor === 'hf' || !(c.usd > 0)) {
      p.textContent = 'Esta vista: gratis (Hugging Face)';
    } else {
      p.replaceChildren('Esta vista costó ', crear('b', '', fmtCosto(c.usd)),
        ` · ${n} pose${n > 1 ? 's' : ''}${c.modelo ? ' · ' + c.modelo : ''}`);
      p.title = 'US$' + Number(c.usd).toFixed(4);
    }
    if (total > 0) p.append(` · Total en el armario: ${fmtCosto(total)}`);
    p.hidden = false;
  }

  // ─── motor de la vista realista ───────────────────────────────────────────
  async function cargarVistaCfg() {
    try { S.vistaCfg = await api('/vista'); } catch (_) { S.vistaCfg = null; }
    pintarVistaCfg();
  }

  function pintarVistaCfg() {
    const v = S.vistaCfg;
    const b = $('#btn-vista');
    if (!v) { b.textContent = '⚙ Vista realista'; return; }
    const activo = (v.modelos || []).find(m => m.id === v.modelo);
    b.textContent = v.usa === 'ruffs' ? `⚙ Vista realista: ${activo ? activo.nombre : v.modelo}` : '⚙ Vista realista: Hugging Face (gratis)';
    document.querySelectorAll('#form-vista input[name=motor]').forEach(r => { r.checked = r.value === v.motor; });
    const sel = $('#vista-modelo');
    sel.replaceChildren(...(v.modelos || []).map(m => {
      const precio = m.usd_pose ? ` · ~${fmtCosto(m.usd_pose * (v.poses || 2))} por vista` : '';
      const o = crear('option', '', `${m.nombre}${precio}${m.nota ? ' · ' + m.nota : ''}${m.disponible ? '' : ' (no está en tus API keys)'}`);
      o.value = m.id;
      o.disabled = !m.disponible;
      return o;
    }));
    sel.value = v.modelo;
    sel.disabled = v.motor === 'hf';
    const nota = $('#vista-nota');
    if (v.motor !== 'hf' && activo && !activo.disponible) {
      nota.textContent = v.motor === 'auto' ? 'Ese modelo no está en tus API keys: por ahora se usa Hugging Face. Agrega una key de OpenRouter en Ajustes.'
        : 'Ese modelo no está en tus API keys: elige otro o agrega una key de OpenRouter en Ajustes.';
    } else nota.textContent = v.usa === 'ruffs' ? `Cada vista son ${v.poses || 2} poses; ya generadas, se reutilizan sin costo.` : '';
    $('#vista-gasto').textContent = v.gasto_total_usd > 0 ? `Llevas gastado en vistas realistas: ${fmtCosto(v.gasto_total_usd)}.` : '';
  }

  $('#form-vista').addEventListener('change', async e => {
    const cuerpo = e.target.name === 'motor' ? { motor: e.target.value } : e.target.id === 'vista-modelo' ? { modelo: e.target.value } : null;
    if (!cuerpo) return;
    try { S.vistaCfg = await api('/vista', json(cuerpo)); pintarVistaCfg(); aviso('Guardado ✓', 'ok'); }
    catch (err) { aviso(err.message, 'error'); pintarVistaCfg(); }
  });

  function ponerVista(v) {
    const lista = posesDe(claveOutfit());
    if (S.pose >= lista.length) S.pose = 0;
    const url = lista[S.pose] || S.pruebas.get(claveOutfit());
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
    pintarOjo();
    el.figura.closest('.tablero').classList.toggle('en-real', v === 'real');   // la foto usa todo el ancho
    pintarPoses();
    pintarCosto();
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
    // Con tu cuenta de Hugging Face conectada, los accesorios (zapatos, cinturón, reloj…) los pone
    // la IA de una vez: pegados encima se ven falsos.
    const nAcc = S.puestas.size - probables().length;
    const conKey = !conIA && (S.vistaCfg || {}).usa === 'ruffs';
    const iaAuto = !conIA && !conKey && nAcc > 0 && !!(S.hf || {}).conectado;
    boton.disabled = true;
    el.btnReal.classList.add('trabajando');
    el.btnReal.querySelector('.brillo-texto').textContent = 'Probando…';
    el.progreso.hidden = false;
    const total = conIA ? 38 * Math.ceil((S.puestas.size - probables().length) / 3)
      : conKey ? 22
      : Math.max(4, SEG_POR_PRENDA * probables().length + 3
        + (vaPorDentro() || estadoChaqueta() !== null || puestas().some(id => { const q = prenda(id) || {}; return q.categoria === 'inferior' && ((S.tiposAbajo || {})[q.tipo] || {}).largo; }) ? 35 : 0)
        + (iaAuto ? 38 * Math.ceil(nAcc / 3) : 0));
    const t0 = performance.now();
    el.progresoRelleno.style.width = '3%';
    const tic = setInterval(() => {
      const s = (performance.now() - t0) / 1000;
      el.progresoRelleno.style.width = Math.min(94, 3 + 91 * (1 - Math.exp(-s / (total * 0.55)))) + '%';
      const resta = Math.max(1, Math.round(total - s));
      el.progresoTexto.textContent = conKey ? (s < total ? `Generando 2 poses con tu API key… unos ${resta} s` : 'Casi listo…')
        : conIA ? `La IA te está poniendo los accesorios… unos ${resta} s`
        : !probables().length ? 'Poniendo tus accesorios…'
        : s < total ? `Vistiéndote con IA… unos ${resta} s` : 'Casi listo… (el Space puede tener cola)';
    }, 400);
    try {
      const r = await api('/probar', json({ prendas: ids, accesorios_ia: conIA || iaAuto, por_dentro: vaPorDentro(), abrochado: estadoChaqueta() }));
      S.pruebas.set(clave, r.url);
      S.poses.set(clave, r.urls && r.urls.length ? r.urls : [r.url]);
      S.costos.set(clave, { usd: r.costo_usd || 0, motor: r.motor || 'hf', modelo: r.modelo || '' });
      S.pose = 0;
      if (!r.desde_cache && r.costo_usd > 0 && S.vistaCfg) S.vistaCfg.gasto_total_usd = (S.vistaCfg.gasto_total_usd || 0) + r.costo_usd;
      const ia = /Kontext/.test(r.modelo || '');
      if (r.agregados && r.agregados.length && !ia) S.conAccesorios.add(clave); else S.conAccesorios.delete(clave);
      if (conIA) { el.fotoReal.classList.remove('visible'); await esperar(REDUCIR ? 0 : 450); el.fotoReal.removeAttribute('src'); }
      el.progresoRelleno.style.width = '100%';
      await esperar(280);
      cambioDeOutfit();
      ponerVista('real');
      destellos();
      const pago = r.costo_usd > 0 ? fmtCosto(r.costo_usd) : '';
      aviso(r.desde_cache ? 'Ya la tenías generada ✦ (sin costo)'
        : `¡Listo! (${r.modelo || 'IA'})${pago ? ' · costó ' + pago : ''}${(r.urls || []).length > 1 ? ' · desliza para ver la otra pose' : ''}`, 'ok');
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
    pintarAtajos();
    el.outfits.replaceChildren(...S.outfits.map((o, i) => {
      const c = crear('div', 'outfit');
      c.dataset.id = o.id;
      c.style.animationDelay = (i * 50) + 'ms';
      c.tabIndex = 0;
      c.setAttribute('role', 'button');
      const minis = crear('div', 'outfit-miniaturas');
      o.prendas.slice(0, 4).forEach(id => { const p = prenda(id); if (p) { const m = crear('img'); m.src = p.url; m.alt = ''; minis.appendChild(m); } });
      const borrar = crear('button', '', '✕');
      borrar.type = 'button'; borrar.title = 'Borrar outfit';
      borrar.addEventListener('click', e => { e.stopPropagation(); borrarOutfit(o); });
      c.append(minis, crear('span', '', o.nombre));
      if (o.costo_usd > 0) {
        const k = crear('span', 'outfit-costo', fmtCosto(o.costo_usd));
        k.title = `La vista realista de este outfit costó US$${Number(o.costo_usd).toFixed(4)}`;
        c.appendChild(k);
      }
      c.appendChild(borrar);
      const usar = () => usarOutfit(o);
      c.addEventListener('click', usar);
      c.addEventListener('keydown', e => { if (e.key === 'Enter') usar(); });
      return c;
    }));
  }

  async function borrarOutfit(o) {
    if (!(await confirmar('¿Borrar el outfit?', `«${o.nombre}» se borra; las prendas siguen en tu closet.`))) return;
    try { await api(`/outfits/${o.id}`, { method: 'DELETE' }); S.outfits = S.outfits.filter(x => x.id !== o.id); pintarOutfits(); }
    catch (err) { aviso(err.message, 'error'); }
  }

  async function usarOutfit(o) {
    ponerVista('2d');
    if (o.por_dentro !== undefined && o.por_dentro !== null) ponerFajado(o.por_dentro, true);
    if ('abrochado' in o) ponerChaqueta(o.abrochado);
    for (const id of [...S.puestas.values()]) quitar(id, true);
    await esperar(REDUCIR ? 0 : 260);
    for (const [id, slot] of casillerosDe(o.prendas)) {
      const img = $('.closet').querySelector(`.tarjeta[data-id="${id}"] img`);
      poner(id, img, slot);
      await esperar(REDUCIR ? 0 : 160);
    }
    if (o.url) {
      const k = claveOutfit();
      S.pruebas.set(k, o.url);
      if (o.urls) S.poses.set(k, o.urls);
      if (o.costo_usd !== undefined) S.costos.set(k, { usd: o.costo_usd || 0, motor: o.costo_usd > 0 ? 'ruffs' : 'hf', modelo: o.modelo || '' });
      cambioDeOutfit();
    }
  }

  // ─── mantener apretado: menú para eliminar, o pasar al armario lo de la lista de deseos ─────
  const MANTENER_MS = 550;
  let apriete = null;
  let sinClick = false;

  function objetivoMenu(nodo) {
    if (!nodo || !nodo.closest || nodo.closest('.menu-prenda, dialog, .tarjeta-borrar, .casillero-quitar')) return null;
    const t = nodo.closest('.tarjeta');
    if (t && t.dataset.id && prenda(t.dataset.id)) return { tipo: 'prenda', id: t.dataset.id, el: t };
    const c = nodo.closest('.casillero.lleno');
    if (c && c.dataset.id && prenda(c.dataset.id)) return { tipo: 'prenda', id: c.dataset.id, el: c, casillero: true };
    const o = nodo.closest('.outfit');
    if (o && o.dataset.id && S.outfits.some(x => x.id === o.dataset.id)) return { tipo: 'outfit', id: o.dataset.id, el: o };
    return null;
  }

  function cancelarApriete() {
    if (!apriete) return;
    clearTimeout(apriete.timer);
    apriete.obj.el.classList.remove('apretando');
    apriete = null;
  }

  function botonMenu(texto, accion, peligro = false) {
    const b = crear('button', peligro ? 'peligro' : '', texto);
    b.type = 'button';
    b.setAttribute('role', 'menuitem');
    b.addEventListener('click', () => { cerrarMenu(); accion(); });
    return b;
  }

  function abrirMenu(obj, x, y) {
    const caja = $('#menu-caja');
    const foto = $('#menu-foto');
    let botones = [];
    if (obj.tipo === 'prenda') {
      const p = prenda(obj.id);
      foto.src = p.url; foto.hidden = false;
      $('#menu-nombre').textContent = p.nombre;
      $('#menu-detalle').textContent = p.deseo ? 'En tu lista de deseos' : nombreCategoria(p);
      if (p.deseo) botones.push(botonMenu('＋  Agregar a mi armario', () => alArmario(p)));
      if (p.deseo) botones.push(botonMenu(p.precio ? `💲  Cambiar precio (${fmtPrecio(p.precio, p.moneda)})` : '💲  Ponerle precio', () => abrirPrecio(p)));
      if ([...S.puestas.values()].includes(p.id)) botones.push(botonMenu('↩  Quitármela', () => quitar(p.id)));
      else botones.push(botonMenu('✦  Probármela', () => alternar(p.id, obj.el.querySelector('img'))));
      const debajo = S.puestas.get('superior');
      if (esCamisaCasual(p) && debajo && debajo !== p.id && casilleroDe(p.id) !== 'abrigo') {
        botones.push(botonMenu('🧥  Abierta, encima de ' + ((prenda(debajo) || {}).nombre || 'la polera'), () => {
          if (S.vista === 'real') ponerVista('2d');
          poner(p.id, obj.el.querySelector('img'), 'abrigo');
        }));
      }
      botones.push(botonMenu('🗑  Eliminar prenda', () => borrarPrenda(p, $('.closet').querySelector(`.tarjeta[data-id="${p.id}"]`) || obj.el), true));
    } else {
      const o = S.outfits.find(x => x.id === obj.id);
      foto.hidden = true;
      $('#menu-nombre').textContent = o.nombre;
      $('#menu-detalle').textContent = `Outfit · ${o.prendas.length} prendas`;
      botones = [botonMenu('✦  Ponérmelo', () => usarOutfit(o)), botonMenu('🗑  Eliminar outfit', () => borrarOutfit(o), true)];
    }
    $('#menu-botones').replaceChildren(...botones);
    const menu = $('#menu-prenda');
    menu.hidden = false;
    // junto al dedo, sin salirse de la pantalla (en el teléfono sale desde abajo, por CSS)
    const r = caja.getBoundingClientRect();
    caja.style.left = Math.max(8, Math.min(x - 20, innerWidth - r.width - 8)) + 'px';
    caja.style.top = Math.max(8, Math.min(y + 8, innerHeight - r.height - 8)) + 'px';
    botones[0].focus({ preventScroll: true });
    if (navigator.vibrate) { try { navigator.vibrate(18); } catch (_) { /* sin vibración */ } }
  }

  function cerrarMenu() { $('#menu-prenda').hidden = true; }

  async function alArmario(p) {
    try {
      const n = await api(`/prendas/${p.id}`, json({ deseo: false }, 'PATCH'));
      const t = $('#rejilla-deseos').querySelector(`.tarjeta[data-id="${p.id}"]`);
      if (t && !REDUCIR) { t.classList.add('saliendo'); await esperar(430); }
      S.prendas = S.prendas.map(x => (x.id === p.id ? n : x));
      pintarCloset();
      marcarTarjetas();
      saltoContador();
      aviso(`«${p.nombre}» ya está en tu armario ✓`, 'ok');
    } catch (e) { aviso(e.message, 'error'); }
  }

  document.addEventListener('pointerdown', e => {
    if (e.button || !$('#menu-prenda').hidden) return;
    const obj = objetivoMenu(e.target);
    if (!obj) return;
    cancelarApriete();
    const x0 = e.clientX, y0 = e.clientY;
    obj.el.classList.add('apretando');
    apriete = { obj, x0, y0, timer: setTimeout(() => {
      const o = apriete && apriete.obj;
      cancelarApriete();
      if (!o) return;
      sinClick = true;                // el «click» que llega al soltar no pone ni quita la prenda
      setTimeout(() => { sinClick = false; }, 800);
      abrirMenu(o, x0, y0);
    }, MANTENER_MS) };
  }, true);
  document.addEventListener('pointermove', e => {
    if (apriete && Math.hypot(e.clientX - apriete.x0, e.clientY - apriete.y0) > 10) cancelarApriete();
  }, true);
  ['pointerup', 'pointercancel', 'scroll'].forEach(ev => document.addEventListener(ev, cancelarApriete, true));
  document.addEventListener('click', e => {
    if (sinClick && !e.target.closest('.menu-prenda')) { sinClick = false; e.preventDefault(); e.stopPropagation(); }
  }, true);
  // clic derecho en el computador (y el «mantener apretado» del navegador): el mismo menú
  document.addEventListener('contextmenu', e => {
    const obj = objetivoMenu(e.target);
    if (!obj) return;
    e.preventDefault();
    if (!$('#menu-prenda').hidden) return;
    cancelarApriete();
    abrirMenu(obj, e.clientX, e.clientY);
  });
  $('#menu-prenda').addEventListener('click', e => { if (e.target.closest('[data-menu-cerrar]')) cerrarMenu(); });
  document.addEventListener('keydown', e => { if (e.key === 'Escape' && !$('#menu-prenda').hidden) cerrarMenu(); });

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
    for (const [cat, re] of ADIVINAR) if (re.test(base) && form.categoria.querySelector(`option[value="${cat}"]`)) { form.categoria.value = cat; break; }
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
      form.reset(); limpiarPrenda(); mostrarLado(); pintarDestino();
      if (S.filtro && S.filtro !== p.grupo) { S.filtro = ''; pintarFiltros(); }
      pintarCloset();
      saltoContador();
      if (p.deseo) $('#bloque-deseos').scrollIntoView({ behavior: REDUCIR ? 'auto' : 'smooth', block: 'nearest' });
      aviso(p.deseo ? `«${p.nombre}» quedó en tu lista de deseos: tócala para probártela`
        : p.recorte ? `«${p.nombre}» ya cuelga en tu closet` : `«${p.nombre}» guardada (sin quitar el fondo)`, 'ok');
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
      const o = await api('/outfits', json({ nombre: form.nombre.value, prendas: puestas(), resultado: url.split('/').pop() || '', por_dentro: vaPorDentro(), abrochado: estadoChaqueta() }));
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
    b.textContent = h.conectado ? `✓ Hugging Face${h.cuenta ? ': ' + h.cuenta : ''} · cuota y Spaces ›` : '✦ Hugging Face (gratis): más cuota y tus Spaces ›';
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
    const cas = e.target.closest('.casillero');
    if (cas) tocarCasillero(cas, !!e.target.closest('.casillero-quitar'));
    const flecha = e.target.closest('[data-pose]');
    if (flecha) cambiarPose(Number(flecha.dataset.pose));
    if (!e.target.closest('.puesta, .ajuste, .casillero')) elegir(null);
  });
  document.addEventListener('keydown', e => {
    const cas = e.target.closest && e.target.closest('.casillero');
    if (cas && (e.key === 'Enter' || e.key === ' ')) { e.preventDefault(); tocarCasillero(cas, false); }
    if (S.vista === 'real' && !e.target.closest('input, textarea, select, dialog')) {
      if (e.key === 'ArrowRight') cambiarPose(1);
      if (e.key === 'ArrowLeft') cambiarPose(-1);
    }
  });
  // deslizar sobre la foto realista para ver la otra pose
  (() => {
    let x0 = null;
    el.figura.addEventListener('pointerdown', e => { if (S.vista === 'real') x0 = e.clientX; });
    el.figura.addEventListener('pointerup', e => {
      if (x0 === null) return;
      const dx = e.clientX - x0;
      x0 = null;
      if (Math.abs(dx) > 40) cambiarPose(dx < 0 ? 1 : -1);
    });
    el.figura.addEventListener('pointercancel', () => { x0 = null; });
  })();
  document.querySelectorAll('dialog').forEach(d => d.addEventListener('click', e => { if (e.target === d) d.close(); }));
  function abrirSubida(deseo) {
    const form = $('#form-prenda');
    form.querySelector(`input[name=deseo][value="${deseo ? 'true' : 'false'}"]`).checked = true;
    pintarDestino();
    $('#modal-prenda').showModal();
  }
  function pintarDestino() {
    const deseo = $('#form-prenda').querySelector('input[name=deseo]:checked').value === 'true';
    $('#form-prenda h2').textContent = deseo ? 'A mi lista de deseos' : 'Nueva prenda';
    $('#enviar-prenda').textContent = deseo ? 'Guardar en mi lista de deseos' : 'Guardar en mi closet';
    const precio = $('#campo-precio');
    const antes = precio.hidden;
    precio.hidden = !deseo;
    if (deseo && antes) $('#form-prenda').moneda.value = S.moneda || 'CLP';
  }
  $('#form-prenda').addEventListener('change', e => { if (e.target.name === 'deseo') pintarDestino(); });
  $('#btn-prenda').addEventListener('click', () => abrirSubida(false));
  $('#btn-deseo').addEventListener('click', () => abrirSubida(true));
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
  $('#chaqueta').addEventListener('click', e => {
    const b = e.target.closest('[data-chaqueta]');
    if (!b) return;
    const valor = b.dataset.chaqueta === 'cerrada';
    ponerChaqueta(S.abrochado === valor ? null : valor);      // tocarla de nuevo: como en la foto
    if (S.vista === 'real' && !S.pruebas.has(claveOutfit())) ponerVista('2d');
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

  function propuesta(ids, porDentro = null, abrochado = null) {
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
      await usarOutfit({ prendas: ids.filter(prenda), por_dentro: porDentro, ...(abrochado === null || abrochado === undefined ? {} : { abrochado }) });
      aviso('Te puse el outfit de ' + est().nombre, 'ok');
    });
    caja.append(fotos, b);
    return caja;
  }

  // La paleta que aconseja el estilista: la imagen se dibuja aquí con los #hex que él da (no usa IA de imágenes)
  const escXML = t => String(t).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const PESO_ROL = { base: 3, secundario: 2, acento: 1 };
  function imagenPaleta(p) {
    const cols = p.colores.filter(c => /^#[0-9a-f]{6}$/i.test(c.hex));
    const W = 320, M = 12, alto = 76, y0 = p.titulo ? 38 : M, filas = Math.ceil(cols.length / 2);
    const H = y0 + alto + 14 + filas * 32 + 4;
    const total = cols.reduce((s, c) => s + (PESO_ROL[c.rol] || 2), 0);
    let x = M;
    const franjas = cols.map(c => {
      const w = (W - 2 * M) * (PESO_ROL[c.rol] || 2) / total;
      const r = `<rect x="${x.toFixed(2)}" y="${y0}" width="${(w + .4).toFixed(2)}" height="${alto}" fill="${c.hex}"/>`;
      x += w;
      return r;
    }).join('');
    const leyenda = cols.map((c, i) => {
      const lx = M + (i % 2) * 150, ly = y0 + alto + 14 + Math.floor(i / 2) * 32;
      return `<circle cx="${lx + 9}" cy="${ly + 11}" r="8.5" fill="${c.hex}" stroke="#00000033"/>`
        + `<text x="${lx + 25}" y="${ly + 10}" font-size="12" font-weight="600" fill="#231d2b">${escXML(c.nombre.length > 19 ? c.nombre.slice(0, 18) + '…' : c.nombre)}</text>`
        + `<text x="${lx + 25}" y="${ly + 23}" font-size="10" fill="#6b6173">${escXML([c.rol, c.hex].filter(Boolean).join(' · '))}</text>`;
    }).join('');
    const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="${W * 2}" height="${H * 2}" viewBox="0 0 ${W} ${H}" font-family="Segoe UI, Roboto, system-ui, sans-serif">`
      + `<rect width="${W}" height="${H}" fill="#fbfaf8"/>`
      + (p.titulo ? `<text x="${M}" y="25" font-size="14" font-weight="700" fill="#231d2b">${escXML(p.titulo.length > 40 ? p.titulo.slice(0, 39) + '…' : p.titulo)}</text>` : '')
      + `<clipPath id="c"><rect x="${M}" y="${y0}" width="${W - 2 * M}" height="${alto}" rx="10"/></clipPath><g clip-path="url(#c)">${franjas}</g>`
      + `<rect x="${M}" y="${y0}" width="${W - 2 * M}" height="${alto}" rx="10" fill="none" stroke="#0000001f"/>${leyenda}</svg>`;
    const im = crear('img');
    im.src = 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(svg);
    im.alt = `Paleta${p.titulo ? ' «' + p.titulo + '»' : ''}: ` + cols.map(c => c.nombre).join(', ');
    im.width = W; im.height = H;
    return im;
  }
  // la paleta ya mostrada vuelve al estilista en su mismo formato, para poder pedirle cambios
  const lineaPaleta = p => `PALETA: ${p.titulo || 'Paleta'} | ` + p.colores.map(c => `${c.nombre} ${c.hex}${c.rol ? ` (${c.rol})` : ''}`).join(', ');
  const textoParaEstilista = m => [m.texto.slice(0, 3000), ...(m.paletas || []).map(lineaPaleta)].filter(Boolean).join('\n').slice(0, 4000);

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
    const ultimo = (C.chats[e.id] || []).slice(-1)[0];
    for (const m of C.chats[e.id] || []) {
      if (m.rol === 'usuario') filas.push(Object.assign(crear('div', 'burbuja usuario'), { innerHTML: formatear(m.texto) }));
      else {
        const { fila, b } = burbujaEstilista(e, m.texto, m.error ? 'error' : '');
        if (m.paletas && m.paletas.length) {
          const caja = crear('div', 'paletas');
          caja.append(...m.paletas.map(imagenPaleta));
          if (m === ultimo) caja.querySelectorAll('img').forEach(im => im.addEventListener('load', () => { elC.conv.scrollTop = elC.conv.scrollHeight; }, { once: true }));
          b.appendChild(caja);
        }
        if (m.outfit && m.outfit.length) b.appendChild(propuesta(m.outfit, m.por_dentro ?? null, m.abrochado ?? null));
        filas.push(fila);
      }
    }
    elC.conv.replaceChildren(...filas);
    elC.conv.scrollTop = elC.conv.scrollHeight;
    const chat = C.chats[e.id] || [];
    const sugs = [
      ...(ultimo && ultimo.rol === 'estilista' && !ultimo.error && !(ultimo.paletas || []).length ? ['Muéstrame la paleta de colores'] : []),
      ...(chat.length > 2 ? [] : e.sugerencias),
      ...(chat.length ? [] : ['¿Qué tipos de prendas y colores van con tu estilo?']),
    ];
    elC.sugs.replaceChildren(...sugs.map((t, i) => {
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
      const r = await api('/chat', json({ estilista: e.id, mensajes: hist.filter(m => !m.error).map(m => ({ rol: m.rol, texto: textoParaEstilista(m) })).slice(-30), puestas: puestas() }));
      hist.push({ rol: 'estilista', texto: r.texto || '', outfit: r.outfit || [], paletas: r.paletas || [], por_dentro: r.por_dentro ?? null, abrochado: r.abrochado ?? null });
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

  // «Siempre considerar»: categorías que todos los estilistas incluyen en cada outfit, y una nota libre
  const elP = { caja: $('#pref-estilo'), chips: $('#pref-chips'), resumen: $('#pref-resumen'), nota: $('#pref-nota'), estado: $('#pref-estado') };
  const nombreCorto = cat => ((S.categorias[cat] || {}).nombre || cat).split(' / ')[0];
  function pintarPrefs() {
    if (!elP.caja) return;
    const p = S.prefs || { siempre: [], nota: '' };
    const tiene = new Set(S.prendas.filter(x => !x.deseo).map(x => x.categoria));
    elP.chips.replaceChildren(...CASILLEROS.filter(([cat]) => S.categorias[cat]).map(([cat, icono]) => {
      const b = crear('button', 'chip pref-chip' + (p.siempre.includes(cat) ? ' activo' : '') + (tiene.has(cat) ? '' : ' sin'), icono + ' ' + nombreCorto(cat));
      b.type = 'button'; b.dataset.cat = cat; b.setAttribute('aria-pressed', p.siempre.includes(cat));
      if (!tiene.has(cat)) b.title = 'Aún no tienes ' + nombreCorto(cat).toLowerCase() + ' en el closet';
      return b;
    }));
    if (document.activeElement !== elP.nota) elP.nota.value = p.nota || '';
    const n = p.siempre.map(nombreCorto);
    elP.resumen.textContent = n.length ? n.join(', ') : (p.nota ? 'Con nota' : 'Nada marcado');
    elP.caja.classList.toggle('con-algo', !!(n.length || p.nota));
  }
  let prefPendiente = null;
  async function guardarPrefs(cambio) {
    try {
      S.prefs = await api('/preferencias', json(cambio));
      elP.estado.textContent = 'Guardado ✓';
      clearTimeout(prefPendiente); prefPendiente = setTimeout(() => { elP.estado.textContent = ''; }, 1800);
    } catch (e) { aviso('No pude guardar tus preferencias: ' + e.message, 'error'); }
    pintarPrefs();
  }
  if (elP.caja) {
    elP.chips.addEventListener('click', ev => {
      const b = ev.target.closest('.pref-chip'); if (!b) return;
      const s = new Set((S.prefs || {}).siempre || []);
      s.has(b.dataset.cat) ? s.delete(b.dataset.cat) : s.add(b.dataset.cat);
      S.prefs = { ...(S.prefs || {}), siempre: [...s] }; pintarPrefs();
      guardarPrefs({ siempre: [...s] });
    });
    let tNota = null;
    elP.nota.addEventListener('input', () => { clearTimeout(tNota); tNota = setTimeout(() => guardarPrefs({ nota: elP.nota.value }), 800); });
    elP.nota.addEventListener('blur', () => { clearTimeout(tNota); if (elP.nota.value.trim() !== ((S.prefs || {}).nota || '')) guardarPrefs({ nota: elP.nota.value }); });
    try { elP.caja.open = localStorage.getItem('armario.prefAbierta') === '1'; } catch (_) { /* nada */ }
    elP.caja.addEventListener('toggle', () => { try { localStorage.setItem('armario.prefAbierta', elP.caja.open ? '1' : '0'); } catch (_) { /* nada */ } });
  }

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
      Object.assign(S, { avatar: d.avatar, avatarOculto: !!d.avatar_oculto, prendas: d.prendas, outfits: d.outfits, categorias: d.categorias, probador: d.probador_disponible, hf: d.hf || S.hf, tiposAbajo: d.tipos_abajo || {}, tipos: d.tipos || { inferior: d.tipos_abajo || {} }, prefs: d.preferencias || { siempre: [], nota: '' } });
      if (d.excluye) EXCLUYE = d.excluye;
    } catch (e) { aviso('No pude abrir el armario: ' + e.message, 'error'); return; }
    const grupoRopa = crear('optgroup'); grupoRopa.label = 'Ropa';
    const grupoAcc = crear('optgroup'); grupoAcc.label = 'Accesorios';
    for (const k of ['superior', 'abrigo', 'inferior', 'vestido', 'traje', 'calzado']) {
      if (!S.categorias[k]) continue;
      const tipos = (S.tipos || {})[k] || {};
      if (Object.keys(tipos).length) {   // el tipo como opción («Camisa / blusa», «Sandalias»…): mismo casillero
        for (const t of (ORDEN_TIPOS_DE[k] || Object.keys(tipos))) if (tipos[t]) grupoRopa.appendChild(Object.assign(crear('option', '', tipos[t].nombre), { value: t }));
      } else grupoRopa.appendChild(Object.assign(crear('option', '', S.categorias[k].nombre), { value: k }));
    }
    for (const [k, v] of Object.entries(S.categorias)) if (v.grupo === 'accesorios') grupoAcc.appendChild(Object.assign(crear('option', '', v.nombre), { value: k }));
    $('#sel-categoria').replaceChildren(grupoRopa, grupoAcc);
    $('#sel-categoria').value = $('#sel-categoria').querySelector('option[value="polera"]') ? 'polera' : 'superior';
    mostrarLado();
    pintarFiltros();
    pintarCloset();
    pintarOutfits();
    pintarAvatar();
    pintarHF();
    pintarPrefs();
    moverPista();
    let previas = [];
    try { previas = JSON.parse(localStorage.getItem('armario.puestas') || '[]'); } catch (_) { /* nada */ }
    try { S.porDentro = localStorage.getItem('armario.porDentro') === '1'; } catch (_) { /* nada */ }
    try { const a = localStorage.getItem('armario.abrochado'); S.abrochado = a === '1' ? true : a === '0' ? false : null; } catch (_) { /* nada */ }
    for (const [id, slot] of casillerosDe(previas)) {
      const p = prenda(id);
      if (p && !S.puestas.has(slot)) { S.puestas.set(slot, id); crearPuesta(p); }
    }
    for (const o of S.outfits) {
      if (!o.url || !o.prendas.length) continue;
      const k = claveDe(o.prendas, o.por_dentro, o.abrochado);
      S.pruebas.set(k, o.url);
      if (o.urls) S.poses.set(k, o.urls);
      if (o.costo_usd !== undefined) S.costos.set(k, { usd: o.costo_usd || 0, motor: o.costo_usd > 0 ? 'ruffs' : 'hf', modelo: o.modelo || '' });
    }
    marcarTarjetas();
    actualizarBotones();
    cambioDeOutfit();
    cargarVistaCfg();
    cargarMoneda();
  }
  iniciar();
  iniciarEstilistas();
})();
