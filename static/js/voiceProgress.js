// static/js/voiceProgress.js
// RUFFS: modo conversación — frases cortas de avance mientras RUFFS trabaja.
//
// Si le hablaste por voz y el pedido toma tiempo (usa herramientas: buscar,
// leer el correo, transcribir…), RUFFS te va contando, como una persona:
//   1. al empezar: confirma lo que va a hacer («Dale, reviso tu correo»);
//   2. si se alarga: hasta 2 avances con lo que ya terminó.
// Máximo 3 por cada vez que le hablas. Un pedido simple (sin herramientas o que
// termina enseguida) no tiene ninguna: solo la respuesta final.
// Las frases las redacta el modelo rápido de RUFFS (/api/tts/progress) solo con
// los pasos que de verdad terminaron.

const MAX_SPOKEN = 3;
const ACK_DELAY_MS = 1200;        // tras la primera herramienta: si ya terminó todo, no se dice nada
// Espacio mínimo antes de cada avance (tras la confirmación, tras el 1.º…):
// así los avances se reparten en tareas largas y no se gastan en el primer minuto.
const GAPS_MS = [20000, 40000, 60000];
// Una frase que se parece demasiado a otra ya dicha no se dice (ni cuenta).
const SIMILAR = 0.5;
function _words(t) {
  return new Set(String(t || '').toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g, '')
    .replace(/[^a-z0-9ñ\s]/g, ' ').split(/\s+/).filter(w => w.length > 3));
}
export function tooSimilar(a, b) {
  const A = _words(a), B = _words(b);
  if (!A.size || !B.size) return false;
  let inter = 0;
  A.forEach(w => { if (B.has(w)) inter++; });
  return inter / Math.min(A.size, B.size) >= SIMILAR;
}
const LONG_TOOL_MS = 20000;       // una sola herramienta larga (p. ej. transcribir) → un avance
const TICK_MS = 1000;
// Primera frase («Entendido, Kevin, reviso tu correo…»): se prepara apenas
// envías y se dice solo si la tarea no es instantánea — al menos ACK_MIN_MS sin
// respuesta y, si aún no usa herramientas, ACK_NO_TOOL_MS.
const ACK_MIN_MS = 2500;
const ACK_NO_TOOL_MS = 3500;

export function startVoiceProgress(request) {
  const st = {
    request: String(request || '').slice(0, 600),
    steps: [],
    said: [],
    spoken: 0,          // frases dichas o en camino (tope MAX_SPOKEN)
    busy: false,        // pidiendo una frase al servidor
    finished: false,
    t0: Date.now(),
    lastAt: 0,
    doneSinceLast: 0,
    ackTimer: null,
    tick: null,
    ackText: null,      // confirmación con contexto, ya redactada (y su audio preparado)
    ackFailed: false,
  };

  const mgr = () => window.aiTTSManager;
  const speaking = () => { const m = mgr(); return !!(m && (m.isPlaying || m._processing)); };

  async function fetchLine(kind) {
    const r = await fetch('/api/tts/progress', {
      method: 'POST', credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        request: st.request, kind, said: st.said,
        elapsed: (Date.now() - st.t0) / 1000,
        steps: st.steps.slice(-8).map(s => ({ tool: s.tool, command: s.command, done: s.done, ok: s.ok, output: s.output })),
      }),
    });
    const j = r.ok ? await r.json() : {};
    return (j && typeof j.speech === 'string') ? j.speech.trim() : '';
  }

  // La confirmación inicial, cuando ya vale la pena decirla.
  function tryAck() {
    if (st.finished || st.spoken > 0 || !st.ackText || speaking()) return;
    const el = Date.now() - st.t0;
    if (el < ACK_MIN_MS || (!st.steps.length && el < ACK_NO_TOOL_MS)) return;
    const m = mgr();
    if (!m || !m.available || m._provider === 'disabled') return;
    st.spoken = 1;
    st.said.push(st.ackText);
    st.lastAt = Date.now();
    st.doneSinceLast = 0;
    m.enqueueSpeech(st.ackText, null, null);
  }

  async function say(kind) {
    if (st.finished || st.busy || st.spoken >= MAX_SPOKEN) return;
    const m = mgr();
    if (!m || !m.available || m._provider === 'disabled') return;
    if (speaking()) return;                       // no pisar lo que está diciendo
    st.busy = true;
    st.spoken++;
    st.lastAt = Date.now();
    st.doneSinceLast = 0;
    try {
      const line = await fetchLine(kind);
      // Si mientras tanto llegó la respuesta final, la frase ya no viene al caso.
      if (!line || st.finished) { if (!line) st.spoken--; return; }
      // Nunca repetir (ni casi repetir) lo que ya dijo.
      // (se vuelve a intentar en ~10 s, no tras toda la espera).
      if (st.said.some(x => tooSimilar(x, line))) {
        st.spoken--;
        st.lastAt = Date.now() - Math.max(0, GAPS_MS[Math.min(Math.max(st.spoken - 1, 0), GAPS_MS.length - 1)] - 10000);
        return;
      }
      st.said.push(line);
      st.lastAt = Date.now();
      m.enqueueSpeech(line, null, null);
    } catch (_) {
      st.spoken--;
    } finally {
      st.busy = false;
    }
  }

  function consider() {
    if (st.spoken === 0) { tryAck(); return; }
    if (st.finished || st.spoken >= MAX_SPOKEN) return;
    const now = Date.now();
    if (now - st.lastAt < GAPS_MS[Math.min(st.spoken - 1, GAPS_MS.length - 1)]) return;
    const running = st.steps.some(s => !s.done);
    const runningLong = running && st.steps.filter(s => !s.done).some(s => now - s.at > LONG_TOOL_MS);
    if (st.doneSinceLast >= 2 || (runningLong && now - st.lastAt > LONG_TOOL_MS)) say('avance');
  }

  // Redactar ya la confirmación (y preparar su audio) para que suene al tiro
  // cuando haga falta; si el pedido se resuelve enseguida, no se dice.
  (async () => {
    const m = mgr();
    if (!m || !m.available || m._provider === 'disabled') return;
    try {
      const line = await fetchLine('inicio');
      if (!line) { st.ackFailed = true; return; }
      st.ackText = line;
      // Su audio se prepara recién a los 1,5 s: si la respuesta llega antes, no se gasta.
      if (!m.useBrowserTTS && m._synthOnce) {
        const pre = () => { if (!st.finished && st.spoken === 0) m._synthOnce(line).catch(() => {}); };
        setTimeout(pre, Math.max(0, 1500 - (Date.now() - st.t0)));
      }
      tryAck();
    } catch (_) { st.ackFailed = true; }
  })();
  st.tick = setInterval(consider, TICK_MS);

  return {
    onToolStart(tool, command) {
      if (st.finished) return;
      st.steps.push({ tool: String(tool || ''), command: String(command || '').slice(0, 200), done: false, ok: true, output: '', at: Date.now() });
      // Respaldo: si la confirmación preparada falló, pedirla ahora.
      if (st.spoken === 0 && st.ackFailed && !st.ackTimer) {
        st.ackTimer = setTimeout(() => { st.ackTimer = null; say('inicio'); }, ACK_DELAY_MS);
      }
      consider();
    },
    onToolOutput(tool, ok, output) {
      if (st.finished) return;
      const s = [...st.steps].reverse().find(x => !x.done && (!tool || x.tool === tool)) || [...st.steps].reverse().find(x => !x.done);
      if (s) { s.done = true; s.ok = ok !== false; s.output = String(output || '').slice(0, 300); }
      st.doneSinceLast++;
      consider();
    },
    // La propia respuesta ya dijo un aviso en voz alta («voy a revisar…»).
    noteSpoken() {
      if (st.finished) return;
      if (st.ackTimer) { clearTimeout(st.ackTimer); st.ackTimer = null; }
      st.spoken = Math.min(MAX_SPOKEN, st.spoken + 1);
      st.lastAt = Date.now();
      st.doneSinceLast = 0;
    },
    finish() {
      st.finished = true;
      if (st.ackTimer) { clearTimeout(st.ackTimer); st.ackTimer = null; }
      if (st.tick) { clearInterval(st.tick); st.tick = null; }
    },
    get spoken() { return st.spoken; },
  };
}

export default { startVoiceProgress };
