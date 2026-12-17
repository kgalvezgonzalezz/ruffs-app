"""RUFFS: modo conversación — frases cortas de avance mientras trabaja.

Si le hablaste por voz y el pedido toma tiempo, RUFFS confirma lo que va a
hacer y cuenta su avance (máx. 3 por pedido); un pedido simple solo tiene la
respuesta final."""

import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src import spoken_summary as SS  # noqa: E402

VP = (ROOT / "static/js/voiceProgress.js").read_text(encoding="utf-8")
CHAT = (ROOT / "static/js/chat.js").read_text(encoding="utf-8")


def _run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def test_progress_line_uses_only_done_steps_and_is_short(monkeypatch):
    seen = {}

    async def fake(cands, messages, **kw):
        seen["user"] = messages[1]["content"]
        return "Ya tengo tus siete correos sin leer y ahora reviso cuáles son importantes para ti hoy mismo sin falta alguna de verdad"
    monkeypatch.setattr(SS, "_candidates", lambda owner: [("u", "m", {})])
    import src.llm_core as LC
    monkeypatch.setattr(LC, "llm_call_async_with_fallback", fake)
    out = _run(SS.progress_line("Revisa mi correo", "avance",
                                [{"tool": "mail_search", "command": "is:unread", "done": True, "output": "7 correos"},
                                 {"tool": "mail_read", "command": "id 1"}], ["Dale, reviso tu correo."], 12))
    assert "HECHO (bien): mail_search" in seen["user"] and "EN CURSO: mail_read" in seen["user"]
    assert "Ya dijiste: Dale, reviso tu correo." in seen["user"]
    assert 0 < len(out["speech"].split()) <= 22


def test_progress_line_can_say_nothing(monkeypatch):
    async def dash(*a, **k):
        return "-"
    monkeypatch.setattr(SS, "_candidates", lambda owner: [("u", "m", {})])
    import src.llm_core as LC
    monkeypatch.setattr(LC, "llm_call_async_with_fallback", dash)
    assert _run(SS.progress_line("hola")) == {"speech": ""}
    monkeypatch.setattr(SS, "_candidates", lambda owner: [])
    assert _run(SS.progress_line("hola")) == {"speech": ""}


def test_client_limits_and_timing():
    assert "const MAX_SPOKEN = 3;" in VP
    # Solo si sigue trabajando tras la primera herramienta (un pedido rápido no tiene avances).
    assert "ACK_DELAY_MS" in VP and "say('inicio')" in VP
    # Si llegó la respuesta final, la frase de avance se descarta.
    assert "if (!line || st.finished)" in VP
    assert "if (speaking()) return;" in VP


def test_chat_wires_progress_only_for_voice_turns_in_conversation_mode():
    start = CHAT[CHAT.index("_voiceProgress = startVoiceProgress(msg)") - 200:][:260]
    assert "if (_convoTurn)" in start
    decl = CHAT[CHAT.index("const _convoTurn = "):][:200]
    assert "_fromVoice" in decl and "conversationOn()" in decl
    assert "_voiceProgress.onToolStart(json.tool, json.command)" in CHAT
    assert "_voiceProgress.onToolOutput(" in CHAT
    fin = CHAT[CHAT.index("const _convo = _fromVoice") - 200:CHAT.index("const _convo = _fromVoice")]
    assert "_voiceProgress.finish()" in fin
