"""RUFFS: prompt ordenado para la caché del proveedor e interrupciones por voz.

1. Lo que cambia en cada mensaje (hora, memorias recuperadas, RAG, adjuntos,
   búsquedas) va justo antes del último mensaje de la persona, y las
   herramientas se mantienen estables durante el chat: así el comienzo del
   pedido es idéntico entre mensajes y el proveedor lo cobra desde su caché.
2. Interrumpir a RUFFS: «Ruffs» mientras habla (también en el PC), pedido en
   cola si estaba trabajando, «para» lo detiene y el siguiente mensaje le
   avisa al modelo que hubo interrupción.
"""

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from routes.chat_helpers import order_for_cache  # noqa: E402
from src import agent_loop as A  # noqa: E402
from src import spoken_summary as SS  # noqa: E402
from src.prompt_security import tail_context_message  # noqa: E402

VR = (ROOT / "static/js/voiceRecorder.js").read_text(encoding="utf-8")
CHAT = (ROOT / "static/js/chat.js").read_text(encoding="utf-8")
NODE = shutil.which("node")


def _hist(n):
    h = []
    for i in range(1, n + 1):
        h.append({"role": "user", "content": f"pregunta {i}"})
        if i < n:
            h.append({"role": "assistant", "content": f"respuesta {i}"})
    return h


def test_variable_context_goes_right_before_the_last_user_message():
    stable = {"role": "system", "content": "instrucciones"}
    tail = dict(tail_context_message("current date and time", "10:01"))
    msgs = order_for_cache([stable, tail], _hist(3))
    assert msgs[0] == stable
    assert msgs[-1]["content"] == "pregunta 3" and "10:01" in msgs[-2]["content"]
    assert all("_tail" not in m for m in msgs)            # la marca interna no se envía


def test_next_turn_reuses_everything_but_the_last_exchange():
    stable = [{"role": "system", "content": "instrucciones " * 50}]
    t3 = order_for_cache(stable + [tail_context_message("hora", "10:03")], _hist(3))
    t4 = order_for_cache(stable + [tail_context_message("hora", "10:04")], _hist(4))
    # El turno 4 empieza igual que el 3 hasta antes del último intercambio.
    assert t4[:4] == t3[:4] == stable + _hist(3)[:3]


def test_agent_time_is_not_at_the_start_of_the_system_prompt():
    src = (ROOT / "src/agent_loop.py").read_text(encoding="utf-8")
    assert "agent_prompt = current_datetime_prompt() + agent_prompt" not in src
    assert "merged.insert(last_user_idx, _time_message)" in src


def test_tools_stay_stable_during_the_chat():
    A._STICKY_TOOLS = None
    assert A.sticky_tools("chat-1", {"a", "b"}) == {"a", "b"}
    assert A.sticky_tools("chat-1", {"b", "c"}) == {"a", "b", "c"}   # lo ofrecido sigue
    assert A.sticky_tools("chat-2", {"z"}) == {"z"}                    # cada chat el suyo
    big = {f"t{i}" for i in range(A.STICKY_TOOLS_MAX - 5)}
    A.sticky_tools("chat-3", big)
    fresh = {f"n{i}" for i in range(10)}
    # Más que el tope: se vuelve a lo elegido para este mensaje.
    assert A.sticky_tools("chat-3", fresh) == fresh


def test_interrupted_note_reaches_the_model():
    m = [{"role": "system", "content": "x"}]
    SS.add_voice_turn_prompt(m, "Kevin", interrupted=True)
    assert "te interrumpió" in m[0]["content"] and "como te dije" in m[0]["content"]
    assert "fd.append('voice_interrupted', 'true')" in CHAT
    routes = (ROOT / "routes/chat_routes.py").read_text(encoding="utf-8")
    assert 'form_data.get("voice_interrupted", "")' in routes


def test_barge_in_queue_and_stop_wiring():
    # PC: la palabra clave se sigue escuchando mientras habla (sin cancelación de eco).
    assert "function _pcBargeIn()" in VR
    assert "shouldIgnoreWake: () => _ruffsIsSpeaking() && (!_pcBargeIn() || _speakingOwnName())" in VR
    # Si estaba trabajando, el pedido queda en cola y se envía al terminar.
    assert "_speak('Anotado, apenas termine lo veo.'" in VR and "'ruffs:turn-idle'" in VR
    assert "window.dispatchEvent(new CustomEvent('ruffs:turn-idle'))" in CHAT
    # «para» detiene (botón ■) y no se envía al modelo.
    assert "_speak('Listo, la detuve.'" in VR
    settings = (ROOT / "src/settings.py").read_text(encoding="utf-8")
    assert '"tts_barge_in": True' in settings


@pytest.mark.skipif(not NODE, reason="sin node")
def test_stop_phrases():
    rx = VR[VR.index("const _STOP_RE = ") + len("const _STOP_RE = "):].split(";\n")[0].split(";\r\n")[0]
    cases = ["para", "Ruffs para", "detente", "cancela", "basta ya", "para por favor",
             "para la música del parque", "qué hora es", "paraguas"]
    out = subprocess.run([NODE, "-e", f"""const rx={rx};
const n=t=>t.toLowerCase().replace(/[¡!¿?.,;:«»"']/g,' ').replace(/\\s+/g,' ').trim();
console.log(JSON.stringify({json.dumps(cases, ensure_ascii=False)}.map(t=>rx.test(n(t)))));"""],
                         capture_output=True, text=True, encoding="utf-8", timeout=20)
    assert json.loads(out.stdout) == [True, True, True, True, True, True, False, False, False]
