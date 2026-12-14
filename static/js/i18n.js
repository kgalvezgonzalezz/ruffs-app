// RUFFS: interfaz en español.
//
// RUFFS hereda de Odysseus una interfaz con miles de textos en inglés repartidos
// en el HTML y en decenas de módulos. En vez de reescribir cada archivo (y
// perder la compatibilidad con los cambios de Odysseus), este módulo traduce la
// INTERFAZ al mostrarse: textos, títulos (tooltips), placeholders y etiquetas
// accesibles, con un diccionario de frases exactas (i18n/es.js) y unos pocos
// patrones. Nunca toca lo que escribe la persona ni lo que responde la IA: los
// mensajes del chat, documentos, editores y campos de texto quedan como están.
//
// Para ver la interfaz original en inglés: localStorage «ruffs-lang» = «en».

import ES from './i18n/es.js';

const ATTRS = ['title', 'placeholder', 'aria-label', 'data-tooltip', 'alt'];
const PATTERNS = [
  [/^(.*) · (\d+) messages?$/, (m, a, n) => `${a} · ${n} ${n === '1' ? 'mensaje' : 'mensajes'}`],
  [/^(\d+) messages?$/, (m, n) => `${n} ${n === '1' ? 'mensaje' : 'mensajes'}`],
  [/^Context (~?\d+(?:\.\d+)?%)$/, (m, p) => `Contexto ${p}`],
  [/^Context —$/, () => 'Contexto —'],
  [/^Task finished: (.+)$/, (m, t) => `Tarea terminada: ${t}`],
  [/^Task failed: (.+)$/, (m, t) => `Tarea fallida: ${t}`],
  [/^(\d+) selected$/, (m, n) => `${n} seleccionados`],
  [/^(\d+) results?$/, (m, n) => `${n} ${n === '1' ? 'resultado' : 'resultados'}`],
  [/^(\d+) recalled$/, (m, n) => `${n} ${n === '1' ? 'recordada' : 'recordadas'}`],
  [/^(\d+(?:\.\d+)?)s$/, null],   // tiempos: no se tocan
  [/^(\d+) tasks?$/, (m, n) => `${n} ${n === '1' ? 'tarea' : 'tareas'}`],
  [/^(\d+) photos?$/, (m, n) => `${n} ${n === '1' ? 'foto' : 'fotos'}`],
  [/^(\d+) documents?$/, (m, n) => `${n} ${n === '1' ? 'documento' : 'documentos'}`],
  [/^(\d+) memor(?:y|ies)$/, (m, n) => `${n} ${n === '1' ? 'memoria' : 'memorias'}`],
  [/^(\d+) research$/, (m, n) => `${n} ${n === '1' ? 'investigación' : 'investigaciones'}`],
  [/^(\d+) models?$/, (m, n) => `${n} ${n === '1' ? 'modelo' : 'modelos'}`],
  [/^all \((\d+)\)$/, (m, n) => `todas (${n})`],
  [/^(Other|Calendar|Email|Chats|Documents|Memory|Research|Skills) \((\d+)\)$/, (m, c, n) => `${CAT[c]} (${n})`],
  [/^Every (\d+) (session|document|memory|research|skill) (?:created|added|completed)s?$/,
    (m, n, w) => `Cada ${n} ${EVERY[w]}`],
  [/^Cron: (.*)$/, (m, rest) => 'Cron: ' + rest.replace('Next: in', 'Próxima: en').replace(/(\d+) runs?\b/,
    (x, k) => `${k} ${k === '1' ? 'ejecución' : 'ejecuciones'}`).replace('Next:', 'Próxima:')],
  [/^(\d+)([mhdw]) ago$/, (m, n, u) => `hace ${n} ${UNIT[u][n === '1' ? 0 : 1]}`],
  [/^(January|February|March|April|May|June|July|August|September|October|November|December) (\d{4})$/,
    (m, mo, y) => `${MONTHS[mo]} ${y}`],
  [/^(\d+)\/(\d+) models enabled$/, (m, a, b) => `${a}/${b} modelos activos`],
  [/^(\d+)\/(\d+) tools$/, (m, a, b) => `${a}/${b} herramientas`],
  [/^(.*) \(key set\)$/, (m, u) => `${u} (clave guardada)`],
  [/^Active: (.+) · (\d+) results$/, (m, p, n) => `Activo: ${p} · ${n} resultados`],
  [/^Max tokens: (.*)$/, (m, r) => 'Tokens máx.: ' + r.replace('Extract:', 'Extracción:').replace('Parallel:', 'En paralelo:')
    .replace('Max time:', 'Tiempo máx.:')],
  [/^(\d+(?:\.\d+)?)% of the model's ([\d,.]+)-token context window$/,
    (m, p, t) => `${p} % de la ventana de contexto del modelo (${t} tokens)`],
  [/^About (~?\d+(?:\.\d+)?)% of the model's ([\d,.]+)-token context window.*$/,
    (m, p, t) => `Aprox. ${p} % de la ventana de contexto del modelo (${t} tokens); exacto tras la primera respuesta`],
  [/^(\d+(?:\.\d+)?)% context used — click for details$/, (m, p) => `${p} % del contexto usado: toca para ver detalles`],
  [/^Persona: (.+) — click to configure$/, (m, p) => `Persona: ${p} (toca para configurar)`],
  [/^Injected into chat context (\d+) times?$/, (m, n) => `Agregada al contexto ${n} ${n === '1' ? 'vez' : 'veces'}`],
  [/^\[recalled\] (.+)$/, (m, t) => `[recordada] ${t}`],
];
const CAT = { Other: 'Otros', Calendar: 'Calendario', Email: 'Correo', Chats: 'Chats', Documents: 'Documentos',
  Memory: 'Memoria', Research: 'Investigación', Skills: 'Habilidades' };
const EVERY = { session: 'chats creados', document: 'documentos creados', memory: 'memorias agregadas',
  research: 'investigaciones terminadas', skill: 'habilidades agregadas' };
const UNIT = { m: ['minuto', 'minutos'], h: ['hora', 'horas'], d: ['día', 'días'], w: ['semana', 'semanas'] };
const MONTHS = { January: 'Enero', February: 'Febrero', March: 'Marzo', April: 'Abril', May: 'Mayo', June: 'Junio',
  July: 'Julio', August: 'Agosto', September: 'Septiembre', October: 'Octubre', November: 'Noviembre',
  December: 'Diciembre' };

// Lo que nunca se traduce: lo que escribe la persona o la IA.
const SKIP = 'textarea, input, pre, code, [contenteditable=""], [contenteditable="true"], .no-i18n, '
  + '#doc-editor-pane .doc-editor-wrap, #doc-editor-pane .doc-md-preview, .ofc-body, .blv-stage, '
  + '.cm-editor, .katex, .mermaid-container';
// Dentro de un mensaje solo se traducen los controles (no el texto del mensaje).
const MSG_UI = '.thinking-header, .agent-thread-header, .msg-footer, .msg-actions, .generated-file-actions, '
  + '.generated-file-meta, .role, .sources-box-header, .agent-thread-status';

function enabled() {
  try { return (localStorage.getItem('ruffs-lang') || 'es') !== 'en'; } catch (_) { return true; }
}

function lookup(raw) {
  const key = raw.trim();
  if (!key || key.length > 200) return null;
  let t = ES[key];
  if (t === undefined) {
    const norm = key.replace(/\s+/g, ' ');
    t = ES[norm];
    if (t === undefined) {
      for (const [re, fn] of PATTERNS) {
        const m = norm.match(re);
        if (m) { t = fn ? fn(...m) : undefined; break; }
      }
    }
  }
  if (t === undefined || t === key) return null;
  const lead = raw.match(/^\s*/)[0], trail = raw.match(/\s*$/)[0];
  return lead + t + trail;
}

function skipped(el) {
  if (!el || el.nodeType !== 1) return true;
  if (el.closest(SKIP)) return true;
  if (el.closest('.msg') && !el.closest(MSG_UI)) return true;
  return false;
}

function translateText(node) {
  const p = node.parentElement;
  if (!p || p.tagName === 'SCRIPT' || p.tagName === 'STYLE' || skipped(p)) return;
  const t = lookup(node.nodeValue);
  if (t !== null && t !== node.nodeValue) node.nodeValue = t;
}

function translateAttrs(el) {
  if (skipped(el) && !(el.matches && el.matches('textarea, input'))) return;
  for (const a of ATTRS) {
    const v = el.getAttribute(a);
    if (!v) continue;
    const t = lookup(v);
    if (t !== null && t !== v) el.setAttribute(a, t);
  }
}

function walk(root) {
  if (!root) return;
  if (root.nodeType === 3) { translateText(root); return; }
  if (root.nodeType !== 1) return;
  if (root.closest && root.closest(SKIP) && !root.matches('textarea, input')) return;
  translateAttrs(root);
  const it = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT, {
    acceptNode(n) {
      if (n.nodeType === 1) {
        if (n.tagName === 'SCRIPT' || n.tagName === 'STYLE') return NodeFilter.FILTER_REJECT;
        if (n.matches(SKIP) && !n.matches('textarea, input')) return NodeFilter.FILTER_REJECT;
      }
      return NodeFilter.FILTER_ACCEPT;
    },
  });
  let n = it.nextNode();
  while (n) {
    if (n.nodeType === 3) translateText(n); else translateAttrs(n);
    n = it.nextNode();
  }
}

let pending = new Set();
let scheduled = false;

function flush() {
  scheduled = false;
  const items = pending;
  pending = new Set();
  for (const n of items) if (n.isConnected) walk(n);
}

function schedule(n) {
  pending.add(n);
  if (!scheduled) { scheduled = true; queueMicrotask(flush); }
}

export function translateNow(root = document.body) { walk(root); }

export function startI18n() {
  if (!enabled() || window.__ruffsI18n) return;
  window.__ruffsI18n = true;
  document.documentElement.lang = 'es';
  walk(document.body);
  new MutationObserver((muts) => {
    for (const m of muts) {
      if (m.type === 'childList') {
        m.addedNodes.forEach(schedule);
      } else if (m.type === 'characterData') {
        const p = m.target.parentElement;
        // El chat en vivo cambia texto sin parar: no se revisa (mensajes = contenido).
        if (p && !p.closest('.msg .body')) schedule(m.target);
        else if (p && p.closest(MSG_UI)) schedule(m.target);
      } else if (m.type === 'attributes' && m.target.nodeType === 1) {
        translateAttrs(m.target);   // solo ese atributo (no todo el subárbol)
      }
    }
  }).observe(document.body, { childList: true, subtree: true, characterData: true,
    attributes: true, attributeFilter: ATTRS });
}

startI18n();
