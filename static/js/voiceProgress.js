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
const MIN_GAP_MS = 8000;          // entre una frase y la siguiente
const LONG_TOOL_MS = 20000;       // una sola herramienta larga (p. ej. transcribir) → un avance
const TICK_MS = 2500;
const FILLER_MS = 1300;          // sin nada que decir aún a este tiempo → «Ajá», «Mmm, a ver»…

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
    fillerTimer: null,
  };

  const mgr = () => window.aiTTSManager;
  const speaking = () => { const m = mgr(); return !!(m && (m.isPlaying || m._processing)); };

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
      const line = (j && typeof j.speech === 'string') ? j.speech.trim() : '';
      // Si mientras tanto llegó la respuesta final, la frase ya no viene al caso.
      if (!line || st.finished) { if (!line) st.spoken--; return; }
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
    if (st.finished || st.spoken >= MAX_SPOKEN || st.spoken === 0) return;
    const now = Date.now();
    if (now - st.lastAt < MIN_GAP_MS) return;
    const running = st.steps.some(s => !s.done);
    const runningLong = running && st.steps.filter(s => !s.done).some(s => now - s.at > LONG_TOOL_MS);
    if (st.doneSinceLast >= 2 || (runningLong && now - st.lastAt > LONG_TOOL_MS)) say('avance');
  }

  // Muletilla si la respuesta demora (y aún no se ha dicho nada).
  st.fillerTimer = setTimeout(() => {
    st.fillerTimer = null;
    const m = mgr();
    if (!st.finished && m && !speaking() && m.speakFiller) m.speakFiller();
  }, FILLER_MS);

  return {
    onToolStart(tool, command) {
      if (st.finished) return;
      st.steps.push({ tool: String(tool || ''), command: String(command || '').slice(0, 200), done: false, ok: true, output: '', at: Date.now() });
      if (st.spoken === 0 && !st.ackTimer) {
        st.ackTimer = setTimeout(() => { st.ackTimer = null; say('inicio'); }, ACK_DELAY_MS);
      }
      if (!st.tick) st.tick = setInterval(consider, TICK_MS);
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
      if (st.fillerTimer) { clearTimeout(st.fillerTimer); st.fillerTimer = null; }
      if (st.ackTimer) { clearTimeout(st.ackTimer); st.ackTimer = null; }
      if (st.tick) { clearInterval(st.tick); st.tick = null; }
    },
    get spoken() { return st.spoken; },
  };
}

export default { startVoiceProgress };
