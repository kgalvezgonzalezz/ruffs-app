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
    assert 'form_data.get("voice_turn", "")' in routes and "add_voice_turn_prompt(ctx.messages)" in routes
    assert "fd.append('voice_turn', 'true')" in CHAT


def test_live_reading_wiring():
    assert "startLive(opts = {})" in TTS
    assert "_live.update(roundText)" in CHAT and "_live.toolStarted()" in CHAT and "_live.newRound()" in CHAT
    fin = CHAT[CHAT.index("let _liveHandled = false;"):][:500]
    assert "_live.finish(" in fin
    # Lo de bajo «---» no se lee.
    assert "(?:---+|\\\\*\\\\*\\\\*+|___+)" in TTS or "---+" in TTS


def test_fillers_are_cached_and_only_if_slow():
    assert "prefetchFillers()" in TTS and "speakFiller()" in TTS
    assert "const FILLER_MS = 1300;" in VP and "m.speakFiller()" in VP
    assert "!speaking()" in VP[VP.index("st.fillerTimer = setTimeout"):][:300]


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
