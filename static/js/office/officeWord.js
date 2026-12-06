// RUFFS: documento de Word del editor de Office.
//
// * Vista (por defecto): el .docx tal como se ve en Word (docx-preview: páginas,
//   fuentes, tablas, imágenes, encabezados). Se actualiza sola cuando RUFFS
//   cambia el documento.
// * Editar: la hoja se vuelve editable (títulos, párrafos, listas, tablas,
//   negrita y cursiva). Al guardar, los cambios se aplican SOBRE el archivo
//   original: lo que no tocaste conserva su formato exacto (src/docx_doc.py).

const I = {
  bold: '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3"><path d="M6 4h7a4 4 0 0 1 0 8H6zM6 12h8a4 4 0 0 1 0 8H6z"/></svg>',
  italic: '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4"><path d="M10 4h8M6 20h8M15 4 9 20"/></svg>',
  list: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="4" cy="6" r="1.4" fill="currentColor"/><circle cx="4" cy="12" r="1.4" fill="currentColor"/><circle cx="4" cy="18" r="1.4" fill="currentColor"/><path d="M9 6h12M9 12h12M9 18h12"/></svg>',
  edit: '<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M17 3a2.8 2.8 0 1 1 4 4L7.5 20.5 2 22l1.5-5.5Z"/></svg>',
  view: '<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/></svg>',
  save: '<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M19 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11l5 5v11a2 2 0 0 1-2 2z"/><path d="M17 21v-8H7v8M7 3v5h8"/></svg>',
};
const IMAGE_TOKEN = '![imagen]';

let _previewReady = null;
function loadScript(src) {
  return new Promise((res, rej) => { const s = document.createElement('script'); s.src = src; s.onload = res; s.onerror = () => rej(new Error('No se pudo cargar ' + src)); document.head.appendChild(s); });
}
/** docx-preview publica window.docx: se guarda aparte (igual que document.js). */
function ensurePreview() {
  if (window.ruffsDocxPreview) return Promise.resolve();
  if (_previewReady) return _previewReady;
  _previewReady = (async () => {
    if (!window.JSZip) await loadScript('/static/lib/jszip.min.js');
    const prev = window.docx;
    await loadScript('/static/lib/docx-preview.min.js');
    window.ruffsDocxPreview = window.docx;
    if (prev) window.docx = prev; else { try { delete window.docx; } catch (_) { window.docx = undefined; } }
  })();
  _previewReady.catch(() => { _previewReady = null; });
  return _previewReady;
}

// ── Texto del documento ⇄ HTML editable ─────────────────────────────────────
const escHtml = (s) => String(s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));

function inlineToHtml(text) {
  let h = escHtml(text);
  h = h.replace(/\*\*\*(.+?)\*\*\*/g, '<b><i>$1</i></b>')
    .replace(/\*\*(.+?)\*\*/g, '<b>$1</b>')
    .replace(/(^|[^*])\*([^*\s][^*]*?)\*(?!\*)/g, '$1<i>$2</i>');
  return h.split(escHtml(IMAGE_TOKEN)).join('<span class="ofc-img" contenteditable="false">imagen</span>');
}

function htmlToInline(el) {
  let out = '';
  for (const n of el.childNodes) {
    if (n.nodeType === 3) { out += n.nodeValue; continue; }
    if (n.nodeType !== 1) continue;
    if (n.classList.contains('ofc-img')) { out += IMAGE_TOKEN; continue; }
    if (n.tagName === 'BR') { out += ' '; continue; }
    const inner = htmlToInline(n);
    const t = n.tagName;
    const bold = t === 'B' || t === 'STRONG' || /bold|[6-9]00/.test(n.style?.fontWeight || '');
    const ital = t === 'I' || t === 'EM' || n.style?.fontStyle === 'italic';
    if (!inner.trim()) { out += inner; continue; }
    const lead = inner.match(/^\s*/)[0], trail = inner.match(/\s*$/)[0], core = inner.trim();
    if (bold && ital) out += `${lead}***${core}***${trail}`;
    else if (bold) out += `${lead}**${core}**${trail}`;
    else if (ital) out += `${lead}*${core}*${trail}`;
    else out += inner;
  }
  return out.replace(/ /g, ' ');
}

function splitCells(line) {
  let s = line.trim();
  if (s.startsWith('|')) s = s.slice(1);
  if (s.endsWith('|')) s = s.slice(0, -1);
  return s.split(/(?<!\\)\|/).map(c => c.trim().replace(/\\\|/g, '|'));
}

/** Líneas → bloques editables; cada bloque recuerda su línea original. */
function linesToHtml(lines, page) {
  page.innerHTML = '';
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (line.trimStart().startsWith('|')) {
      const raw = [];
      while (i < lines.length && lines[i].trimStart().startsWith('|')) raw.push(lines[i++]);
      const table = document.createElement('table');
      table.dataset.orig = raw.join('\n');
      for (const r of raw) {
        if (/^\s*\|?(\s*:?-{2,}:?\s*\|)+\s*$/.test(r)) continue;
        const tr = document.createElement('tr');
        for (const c of splitCells(r)) { const td = document.createElement('td'); td.innerHTML = inlineToHtml(c); tr.appendChild(td); }
        table.appendChild(tr);
      }
      page.appendChild(table);
      continue;
    }
    let el;
    const m = /^(#{1,6})\s+(.*)$/.exec(line);
    if (m) { el = document.createElement('h' + m[1].length); el.innerHTML = inlineToHtml(m[2]); }
    else if (line.startsWith('- ')) { el = document.createElement('div'); el.className = 'ofc-li'; el.innerHTML = inlineToHtml(line.slice(2)); }
    else { el = document.createElement('p'); el.innerHTML = line.startsWith('\\') ? inlineToHtml(line.slice(1)) : inlineToHtml(line); if (line.startsWith('\\')) el.dataset.esc = '1'; if (!line) el.innerHTML = '<br>'; }
    el.dataset.orig = line;
    page.appendChild(el);
    i++;
  }
  if (!page.children.length) page.appendChild(Object.assign(document.createElement('p'), { innerHTML: '<br>' }));
}

function blockToLine(el) {
  const t = el.tagName;
  if (t === 'TABLE') {
    const rows = [...el.querySelectorAll('tr')].map(tr => [...tr.children].map(td => htmlToInline(td).replace(/\|/g, '\\|').trim()));
    if (!rows.length) return '';
    const n = Math.max(...rows.map(r => r.length), 1);
    const fmt = (r) => '| ' + [...r, ...Array(n - r.length).fill('')].join(' | ') + ' |';
    return [fmt(rows[0]), '|' + '---|'.repeat(n), ...rows.slice(1).map(fmt)].join('\n');
  }
  const text = htmlToInline(el).replace(/\n/g, ' ').trimEnd();
  if (/^H[1-6]$/.test(t)) return text.trim() ? '#'.repeat(+t[1]) + ' ' + text.trim() : '';
  if (el.classList.contains('ofc-li')) return text.trim() ? '- ' + text.trim() : '';
  if (text.startsWith('|') || text.startsWith('#') || text.startsWith('- ') || text.startsWith('<!--')) return '\\' + text;
  return text;
}

function htmlToLines(page) {
  const out = [];
  for (const el of page.children) {
    // Bloque sin tocar → su línea original exacta (conserva el formato del .docx)
    if (el.dataset.orig !== undefined && !el.dataset.dirty) out.push(...el.dataset.orig.split('\n'));
    else out.push(...blockToLine(el).split('\n'));
  }
  while (out.length && !out[out.length - 1].trim()) out.pop();
  return out.join('\n') + '\n';
}

// ── La vista ──────────────────────────────────────────────────────────────────
export async function create(ctx) {
  const { els, api, file } = ctx;
  let mode = 'view';
  let text = '';
  let dirty = false;
  let saveTimer = null;

  els.fbar.innerHTML = '';
  els.sheetbar.innerHTML = '';
  els.body.innerHTML = '';
  const ruler = document.createElement('div');
  ruler.className = 'ofc-ruler';
  ruler.innerHTML = '<div class="ofc-ruler-inner"></div>';
  const scroll = document.createElement('div');
  scroll.className = 'ofc-page-scroll';
  els.body.append(ruler, scroll);

  const statusInfo = document.createElement('span');
  const grow = document.createElement('span');
  grow.className = 'ofc-grow';
  const modeInfo = document.createElement('span');
  els.status.innerHTML = '';
  els.status.append(statusInfo, grow, modeInfo);

  async function fetchText() {
    const r = await fetch(`${api}/api/office/${file.id}`, { credentials: 'same-origin' });
    if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || ('HTTP ' + r.status));
    return (await r.json()).text || '';
  }

  function words(t) { return (t.replace(/[#*|\-\\]/g, ' ').match(/\S+/g) || []).length; }

  async function renderView(flash) {
    scroll.innerHTML = '<div class="ofc-loading" style="color:#ddd;text-align:center;padding:40px">Cargando el documento…</div>';
    await ensurePreview();
    const r = await fetch(`${api}/api/generated-file/${file.id}?inline=1&t=${Date.now()}`, { credentials: 'same-origin' });
    if (!r.ok) throw new Error('HTTP ' + r.status);
    const blob = await r.blob();
    if (mode !== 'view') return;
    scroll.innerHTML = '';
    const host = document.createElement('div');
    scroll.appendChild(host);
    await window.ruffsDocxPreview.renderAsync(blob, host, null, {
      className: 'docx', inWrapper: true, ignoreWidth: false, ignoreHeight: false, breakPages: true,
      renderHeaders: true, renderFooters: true, renderFootnotes: true, useBase64URL: true,
    });
    const pages = host.querySelectorAll('section.docx').length || 1;
    statusInfo.textContent = `${pages} ${pages === 1 ? 'página' : 'páginas'} · ${words(text)} palabras`;
    if (flash) host.querySelectorAll('section.docx').forEach(s => s.classList.add('ofc-word-flash'));
  }

  function renderEdit(changedLines) {
    scroll.innerHTML = '';
    const page = document.createElement('div');
    page.className = 'ofc-page';
    page.contentEditable = 'true';
    page.spellcheck = true;
    scroll.appendChild(page);
    const lines = text.replace(/\n$/, '').split('\n');
    linesToHtml(lines, page);
    if (changedLines && changedLines.length) {
      const want = new Set(changedLines.map(i => lines[i]).filter(Boolean));
      [...page.children].forEach(el => { if (want.has(el.dataset.orig)) el.classList.add('ofc-changed'); });
    }
    page.addEventListener('input', (e) => {
      let blk = window.getSelection()?.anchorNode;
      while (blk && blk.parentNode !== page) blk = blk.parentNode;
      if (blk && blk.dataset) blk.dataset.dirty = '1';
      else [...page.children].forEach(el => { el.dataset.dirty = '1'; });
      // bloques nuevos (Enter) no tienen línea original
      [...page.children].forEach(el => { if (el.dataset.orig === undefined) el.dataset.dirty = '1'; });
      dirty = true;
      ctx.setSaveState('Sin guardar');
      clearTimeout(saveTimer);
      saveTimer = setTimeout(save, 1500);
    });
    page.addEventListener('keydown', (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's') { e.preventDefault(); save(); }
    });
    statusInfo.textContent = `${words(text)} palabras`;
    page.focus();
  }

  async function save() {
    clearTimeout(saveTimer);
    const page = scroll.querySelector('.ofc-page');
    if (!page || !dirty) return;
    const newText = htmlToLines(page);
    ctx.setSaveState('Guardando…');
    try {
      const r = await fetch(`${api}/api/office/${file.id}/text`, {
        method: 'PUT', credentials: 'same-origin', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ text: newText }),
      });
      const data = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(data.detail || ('HTTP ' + r.status));
      text = newText;
      dirty = false;
      // Lo guardado pasa a ser el «original» de cada bloque
      [...page.children].forEach(el => { el.dataset.orig = blockToLine(el); delete el.dataset.dirty; });
      ctx.setSaveState(data.warnings && data.warnings.length ? 'Guardado (con avisos)' : 'Guardado');
    } catch (e) {
      ctx.setSaveState('No se pudo guardar: ' + e.message);
    }
  }

  function exec(cmd, val) { document.execCommand(cmd, false, val); scroll.querySelector('.ofc-page')?.dispatchEvent(new Event('input')); }

  function setBlock(kind) {
    const page = scroll.querySelector('.ofc-page');
    let blk = window.getSelection()?.anchorNode;
    while (blk && blk.parentNode !== page) blk = blk.parentNode;
    if (!blk || blk.tagName === 'TABLE') return;
    const el = kind === 'li' ? Object.assign(document.createElement('div'), { className: 'ofc-li' }) : document.createElement(kind);
    el.innerHTML = blk.innerHTML;
    el.dataset.dirty = '1';
    blk.replaceWith(el);
    dirty = true;
    clearTimeout(saveTimer);
    saveTimer = setTimeout(save, 800);
  }

  function ribbon() {
    const editing = mode === 'edit';
    ctx.setRibbon([
      { label: 'Modo', items: [
        editing
          ? { icon: I.view, big: true, text: 'Ver como Word', title: 'Guardar y ver el documento con su formato', onClick: async () => { await save(); mode = 'view'; ribbon(); modeInfo.textContent = 'Vista'; renderView(); } }
          : { icon: I.edit, big: true, text: 'Editar', title: 'Escribir en el documento', onClick: () => { mode = 'edit'; ribbon(); modeInfo.textContent = 'Edición'; renderEdit(); } },
        { icon: I.save, big: true, text: 'Guardar', disabled: !editing, onClick: save },
      ] },
      { label: 'Fuente', items: [
        { icon: I.bold, title: 'Negrita (Ctrl+B)', disabled: !editing, onClick: () => exec('bold') },
        { icon: I.italic, title: 'Cursiva (Ctrl+I)', disabled: !editing, onClick: () => exec('italic') },
      ] },
      { label: 'Párrafo', items: [
        { icon: I.list, title: 'Lista con viñetas', disabled: !editing, onClick: () => setBlock('li') },
        { text: 'Normal', disabled: !editing, onClick: () => setBlock('p') },
      ] },
      { label: 'Estilos', items: [
        { text: 'Título 1', disabled: !editing, onClick: () => setBlock('h1') },
        { text: 'Título 2', disabled: !editing, onClick: () => setBlock('h2') },
        { text: 'Título 3', disabled: !editing, onClick: () => setBlock('h3') },
      ] },
    ]);
  }

  async function reload(changedLines) {
    if (mode === 'edit' && dirty) await save();
    text = await fetchText();
    if (mode === 'edit') renderEdit(changedLines);
    else await renderView(true);
    if (changedLines && changedLines.length) {
      modeInfo.textContent = `RUFFS cambió ${changedLines.length} ${changedLines.length === 1 ? 'párrafo' : 'párrafos'}`;
    }
  }

  ctx.setRibbonTabs(['Inicio'], 'Inicio', () => ribbon());
  ribbon();
  ctx.setSaveState('Guardado');
  modeInfo.textContent = 'Vista';
  text = await fetchText();
  await renderView(false);

  return {
    reload,
    flush: () => save(),
    destroy: () => save(),
    // documento nuevo en blanco: directo a escribir
    startEditing: () => { mode = 'edit'; ribbon(); modeInfo.textContent = 'Edición'; renderEdit(); },
  };
}
