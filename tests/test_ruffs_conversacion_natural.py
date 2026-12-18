"""RUFFS: modo conversación más natural.

1+2. En un turno por voz el modelo contesta en estilo hablado y RUFFS lo lee
     frase a frase mientras llega (sin resumen aparte; lo de bajo «---» es solo
     para la pantalla).
3.   Muletillas («Ajá», «Mmm, a ver») ya guardadas si la respuesta demora.
4.   Fin de frase flexible: espera más si la frase quedó colgando.
5.   «Gracias, eso es todo» se despide; «espera» espera más.
"""

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src import spoken_summary as SS  # noqa: E402

TTS = (ROOT / "static/js/tts-ai.js").read_text(encoding="utf-8")
CHAT = (ROOT / "static/js/chat.js").read_text(encoding="utf-8")
VR = (ROOT / "static/js/voiceRecorder.js").read_text(encoding="utf-8")
VL = (ROOT / "static/js/voiceLocal.js").read_text(encoding="utf-8")
VP = (ROOT / "static/js/voiceProgress.js").read_text(encoding="utf-8")
NODE = shutil.which("node")


def test_voice_turn_prompt_is_added_to_the_system_message():
    m = [{"role": "system", "content": "base"}, {"role": "user", "content": "hola"}]
    SS.add_voice_turn_prompt(m)
    assert len(m) == 2 and m[0]["content"].startswith("base") and "---" in m[0]["content"]
    m = [{"role": "user", "content": "hola"}]
    SS.add_voice_turn_prompt(m)
    assert m[0]["role"] == "system" and m[0]["content"] == SS.VOICE_TURN_PROMPT
    routes = (ROOT / "routes/chat_routes.py").read_text(encoding="utf-8")
    assert 'form_data.get("voice_turn", "")' in routes and "add_voice_turn_prompt(ctx.messages, name=voice_user_name(ctx.user))" in routes
    assert "fd.append('voice_turn', 'true')" in CHAT


def test_live_reading_wiring():
    assert "startLive(opts = {})" in TTS
    assert "_live.update(_liveRound)" in CHAT and "_live.toolStarted()" in CHAT and "_live.newRound()" in CHAT
    fin = CHAT[CHAT.index("let _liveHandled = false;"):][:500]
    assert "_live.finish(" in fin
    # Lo de bajo «---» no se lee.
    assert "(?:---+|\\\\*\\\\*\\\\*+|___+)" in TTS or "---+" in TTS


def test_no_filler_words_first_line_is_a_contextual_ack():
    # Sin «ajá» ni «a ver»: la primera frase confirma lo pedido (con el nombre).
    assert "speakFiller" not in TTS and "prefetchFillers" not in TTS and "FILLER" not in VP
    assert "fetchLine('inicio')" in VP and "const ACK_MIN_MS = 2500;" in VP
    ack = VP[VP.index("function tryAck()"):][:500]
    assert "st.spoken > 0" in ack and "ACK_NO_TOOL_MS" in ack and "speaking()" in ack
    assert "muletillas sueltas" in SS._PROGRESS_PROMPT and "Entendido, Kevin" in SS._PROGRESS_PROMPT


def test_persona_and_name(monkeypatch):
    assert "compañero fiel" in SS.PERSONA and "perro" in SS.PERSONA
    for prompt in (SS._PROMPT, SS._PROGRESS_PROMPT, SS.VOICE_TURN_PROMPT):
        assert SS.PERSONA in prompt
    import src.settings as ST
    monkeypatch.setattr(ST, "load_settings", lambda: {})
    assert SS.voice_user_name("kevin") == "Kevin"
    assert SS.voice_user_name("prueba") == "" and SS.voice_user_name("user_42") == ""
    monkeypatch.setattr(ST, "load_settings", lambda: {"tts_user_name": "Kevo"})
    assert SS.voice_user_name("kevin") == "Kevo"
    m = [{"role": "system", "content": "x"}]
    SS.add_voice_turn_prompt(m, name="Kevin")
    assert "se llama Kevin" in m[0]["content"]


def test_live_reading_never_reads_reasoning_or_agent_notes():
    live = TTS[TTS.index("startLive(opts = {})"):]
    assert "<\\/think(?:ing)?>" in live                      # razonamiento sin etiqueta de apertura
    assert "thinking process" in live                           # encabezados de razonamiento
    assert "if (opts.agent) return;" in live                     # en modo agente no se lee en vivo
    assert "const foreign = (sent)" in live                     # frases en otro idioma
    assert "startLive({ agent: true, request: msg })" in CHAT


def _node(js):
    r = subprocess.run([NODE, "-e", js], capture_output=True, text=True, encoding="utf-8", timeout=20)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


@pytest.mark.skipif(not NODE, reason="sin node")
def test_adaptive_silence():
    fn = VL[VL.index("const _DANGLING"):VL.index("\n}\n", VL.index("export function adaptiveSilence")) + 2]
    out = _node(fn.replace("export function", "function") + """
console.log(JSON.stringify([adaptiveSilence(1500,'qué hora es'), adaptiveSilence(1500,'pon música y'),
  adaptiveSilence(1500,'eh'), adaptiveSilence(1500,'hola'), adaptiveSilence(800,'una frase completa aquí')]));""")
    complete, dangling, eh, short, floor = json.loads(out)
    assert complete < 1500 and dangling > 2000 and eh > 2000 and short == 1500 and floor == 900
    assert "adaptiveSilence(silenceMs, lastText)" in VL and "voiceLocal.adaptiveSilence(" in VR


@pytest.mark.skipif(not NODE, reason="sin node")
def test_goodbye_and_wait_phrases():
    bye = VR[VR.index("const _BYE_RE = ") + len("const _BYE_RE = "):].split(";\n")[0].split(";\r\n")[0]
    wait = VR[VR.index("const _WAIT_RE = ") + len("const _WAIT_RE = "):].split(";\n")[0].split(";\r\n")[0]
    cases = ["Gracias, eso es todo", "nada más", "Chao", "ok gracias", "eso sería todo", "espera",
             "dame un momento", "gracias por la info del clima", "espera que no entendí", "qué hora es"]
    out = _node(f"""const bye={bye}; const wt={wait};
const n=t=>t.toLowerCase().normalize('NFC').replace(/[¡!¿?.,;:«»"']/g,' ').replace(/\\s+/g,' ').trim();
console.log(JSON.stringify({json.dumps(cases, ensure_ascii=False)}.map(t=>bye.test(n(t))?'bye':(wt.test(n(t))?'wait':'model'))));""")
    assert json.loads(out) == ["bye", "bye", "bye", "bye", "bye", "wait", "wait", "model", "model", "model"]
    assert "_conversationControl(text)" in VR and "_listenAgain({ waitMs: 25000 })" in VR


def test_voice_never_receives_reasoning_and_think_tag_closes_each_round():
    # La voz recibe solo los deltas que NO son razonamiento (json.thinking),
    # sin depender de etiquetas <think> ni del idioma.
    assert "if (_live && !_isBg && !json.thinking) { _liveRound += json.delta; _live.update(_liveRound); }" in CHAT
    assert "_live.update(roundText)" not in CHAT
    # Una ronda que terminó pensando dejaba <think> abierto para la siguiente.
    step = CHAT[CHAT.index("roundHolder = newWrap;"):][:600]
    assert "if (_thinkOpen) { accumulated += '</think>'; _thinkOpen = false; }" in step
    assert "_liveRound = '';" in step


def test_final_is_spoken_once_and_short_when_long():
    live = TTS[TTS.index("async finish(finalText, onDone)"):][:1600]
    # Larga (>450 letras) o con listas/títulos/archivos → resumen hablado.
    assert "plainAll0.length > 450 || listy" in live and "spokenFor(text, 'summary')" in live
    assert "async spokenFor(text, modeOverride)" in TTS


@pytest.mark.skipif(not NODE, reason="sin node")
def test_progress_never_repeats_and_is_spaced():
    assert "const GAPS_MS = [20000, 40000, 60000];" in VP
    assert "st.said.some(x => tooSimilar(x, line))" in VP
    fn = VP[VP.index("const SIMILAR"):VP.index("export function startVoiceProgress")]
    out = _node(fn.replace("export function", "function") + """
console.log(JSON.stringify([
  tooSimilar('Ya analicé tu documento. Ahora reviso las especificaciones de la Galaxy Tab S9 FE.',
             'Ya analicé tu documento y ahora confirmo las especificaciones de la Galaxy Tab S9 FE.'),
  tooSimilar('Entendido, Kevin. Analizo tu Word y preparo la versión de la tablet.',
             'Ya tengo los datos; ahora armo el documento con el mismo formato.')]));""")
    assert json.loads(out) == [True, False]


def test_phone_dictation_shows_live_text_and_stops_by_itself():
    # App de Android por http://: el micrófono es simulado (no se puede medir el
    # volumen). Texto en vivo y corte por los propios resultados del reconocedor.
    assert "function _onBrowserResult()" in VR and "_showPartial(_dictBase, _browserSaid())" in VR
    assert "function _startSttWatch()" in VR and "voiceLocal.adaptiveSilence(_prefs.silenceMs, _browserSaid())" in VR
    assert "_showPartial(_dictBase, '');" in VR          # el parcial se quita antes de insertar el final
    # Al final se junta lo confirmado y lo parcial (no se pierden las últimas palabras).
    assert "_browserTranscript.trim() || _browserInterim.trim()" not in VR
    # Sin voz en un dictado automático no se adjunta un audio vacío.
    assert "Dictado (palabra clave, conversación): sin voz no se adjunta" in VR

