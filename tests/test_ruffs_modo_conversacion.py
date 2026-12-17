"""RUFFS: modo conversación (como JARVIS).

Si le hablas por voz, RUFFS contesta en voz alta (aunque la lectura automática
esté apagada) y, al terminar de hablar, sigue escuchando unos segundos sin que
repitas la palabra clave. Tocar el micrófono o Esc lo interrumpe; en la app de
Android también decir la palabra clave mientras habla.
"""

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import src.settings as S  # noqa: E402

VR = (ROOT / "static/js/voiceRecorder.js").read_text(encoding="utf-8")
TTS = (ROOT / "static/js/tts-ai.js").read_text(encoding="utf-8")
CHAT = (ROOT / "static/js/chat.js").read_text(encoding="utf-8")


def test_setting_is_on_by_default_and_saveable(tmp_path, monkeypatch):
    f = tmp_path / "settings.json"
    monkeypatch.setattr(S, "SETTINGS_FILE", str(f))
    S._invalidate_caches()
    assert S.load_settings()["tts_conversation_mode"] is True
    # /api/auth/settings solo guarda claves que están en los valores por defecto.
    assert "tts_conversation_mode" in S.DEFAULT_SETTINGS
    html = (ROOT / "static/index.html").read_text(encoding="utf-8")
    assert 'id="set-ttsConversationToggle"' in html


def test_voice_turn_is_marked_only_when_sent_by_voice():
    after = VR[VR.index("function _afterTranscript("):]
    after = after[:after.index("\n}")]
    assert "_voiceTurnAt = Date.now()" in after and "_autoSend()" in after
    assert "export function takeVoiceTurn()" in VR
    # chat.js lo consume al enviar (un mensaje escrito después no cuenta).
    assert "window.ruffsVoice.takeVoiceTurn()" in CHAT


def test_reply_to_a_voice_turn_is_spoken_then_listens_again():
    fin = CHAT[CHAT.index("const _convo = _fromVoice"):]
    fin = fin[:fin.index("if (metrics)")]
    assert "window.aiTTSManager.autoPlay || _convo" in fin
    assert "force: _convo, onDone: _afterSpeak" in fin
    assert "afterSpokenReply()" in fin
    # Sin palabra clave y con un tiempo de espera corto si no dices nada.
    follow = VR[VR.index("export function afterSpokenReply()"):]
    follow = follow[:follow.index("function _listenAgain")]
    assert "_listenAgain(" in follow
    again = VR[VR.index("function _listenAgain("):][:600]
    assert "followUp: true" in again
    assert "FOLLOW_UP_WAIT_MS" in VR


def test_tts_calls_on_done_only_when_it_finished_speaking():
    assert "speakFinal(text, button, resetFn, opts = {})" in TTS
    assert "!this.autoPlay && !opts.force" in TTS
    fin = TTS[TTS.index("Terminó de decirlo entero"):][:300]
    assert "item.onDone && this._processing" in fin      # detenido → no vuelve a escuchar


def test_interrupting():
    start = VR[VR.index("export function startRecording("):][:600]
    assert "_stopRuffsSpeaking()" in start                # tocar el micrófono lo calla
    assert "e.key === 'Escape' && _ruffsIsSpeaking()" in VR
    # App de Android: «Ruffs» mientras habla lo interrumpe, salvo que esté
    # diciendo su propio nombre.
    assert "_speakingOwnName()" in VR and "window.aiTTSManager.currentText" in VR
