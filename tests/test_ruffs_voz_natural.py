"""RUFFS: voz más natural y gratis, voz con la key de OpenRouter, botón ▶ que
lee un resumen y palabra de activación que no se activa sola."""

import io
import json
import sys
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src import openrouter_tts as OT  # noqa: E402
from src import voice_local as VL  # noqa: E402
from services.tts import tts_service as TS  # noqa: E402

SAMPLE = {
    "id": "google/gemini-3.8-flash-lite-tts", "name": "Google: Gemini TTS",
    "input_modalities": [{"type": "text"}],
    "output_modalities": [{"type": "speech", "supported_parameters": {
        "voice": {"type": "enum", "values": ["Kore", "Puck"]},
        "response_format": {"type": "enum", "values": ["pcm", "wav"]}}}],
}
FREE = {
    "id": "fish-audio/s3-pro:free", "name": "Fish Audio: S3 Pro (free)",
    "input_modalities": [{"type": "text"}, {"type": "audio"}],
    "output_modalities": [{"type": "speech", "supported_parameters": {
        "voice": {"type": "unknown"}, "response_format": {"type": "enum", "values": ["mp3", "pcm"]},
        "speed": {"type": "range", "min": 0.5, "max": 2}}}],
}


# ── OpenRouter ────────────────────────────────────────────────────────────────

def test_catalog_parsing():
    g = OT._simplify(SAMPLE)
    assert g["voices"] == ["Kore", "Puck"] and g["voice_required"] and not g["free"]
    assert OT._pick_format(g) == "wav"
    f = OT._simplify(FREE)
    assert f["free"] and f["clone"] and f["speed"] and f["voices"] == []
    assert OT._pick_format(f) == "mp3"


def test_pcm_becomes_playable_wav():
    pcm = b"\x00\x01" * 2400
    data = OT.pcm_to_wav(pcm, 24000)
    with wave.open(io.BytesIO(data)) as w:
        assert w.getframerate() == 24000 and w.getnchannels() == 1 and w.getnframes() == 2400


class _Resp:
    def __init__(self, status=200, content=b"ID3abc", ctype="audio/mpeg"):
        self.status_code, self.content, self.headers, self.text = status, content, {"content-type": ctype}, ""

    def json(self):
        return {"error": {"message": "sin créditos"}}


def test_synthesize_payload_voice_and_format(monkeypatch):
    sent = {}

    def post(url, json=None, headers=None, timeout=None):
        sent.update(url=url, payload=json, auth=headers["Authorization"])
        return _Resp(content=b"\x00\x00" * 100, ctype="audio/pcm;rate=24000")
    import httpx
    monkeypatch.setattr(httpx, "post", post)
    monkeypatch.setattr(OT, "find_endpoint", lambda owner=None: ("https://openrouter.ai/api/v1", "k"))
    monkeypatch.setattr(OT, "catalog", lambda force=False: [OT._simplify(SAMPLE), OT._simplify(FREE)])
    audio = OT.synthesize("Hola", "google/gemini-3.8-flash-lite-tts", "alloy", 1.0)
    assert sent["url"].endswith("/audio/speech")
    # «alloy» no es de este modelo → la primera voz de su lista.
    assert sent["payload"]["voice"] == "Kore" and sent["payload"]["response_format"] == "wav"
    assert "speed" not in sent["payload"]
    assert audio[:4] == b"RIFF"
    # Sin modelo elegido → el recomendado gratis (Fish Audio), siempre con una
    # voz fija (sin ella Fish cambiaba de voz en cada lectura).
    OT.synthesize("Hola", "", "", 1.25)
    assert sent["payload"]["model"] == OT.DEFAULT_MODEL
    from src import voice_clones as VC
    assert sent["payload"]["voice"] == VC.DEFAULT_FISH_VOICE and sent["payload"]["speed"] == 1.25


def test_synthesize_errors_are_clear(monkeypatch):
    import httpx
    monkeypatch.setattr(OT, "find_endpoint", lambda owner=None: None)
    try:
        OT.synthesize("Hola")
        raise AssertionError("debía fallar")
    except OT.OpenRouterTTSError as e:
        assert "OpenRouter" in str(e)
    monkeypatch.setattr(OT, "find_endpoint", lambda owner=None: ("https://openrouter.ai/api/v1", "k"))
    monkeypatch.setattr(OT, "catalog", lambda force=False: [])
    monkeypatch.setattr(httpx, "post", lambda *a, **k: _Resp(status=402))
    try:
        OT.synthesize("Hola", "x/y")
        raise AssertionError("debía fallar")
    except OT.OpenRouterTTSError as e:
        assert "402" in str(e) and "sin créditos" in str(e)


# ── Edge ──────────────────────────────────────────────────────────────────────

def test_edge_backup_voice_same_language():
    assert TS._edge_backup_voice("es-CL-CatalinaNeural") == "es-CL-LorenzoNeural"
    assert TS._edge_backup_voice("es-AR-ElenaNeural").startswith("es-")
    assert TS._edge_backup_voice("en-GB-RyanNeural").startswith("en-")


def test_edge_retries_before_giving_up(monkeypatch):
    p = TS.EdgeTTSProvider.__new__(TS.EdgeTTSProvider)
    p._available = True
    calls = []

    async def fake(text, voice, speed):
        calls.append(voice)
        return None if len(calls) < 3 else b"ID3ok"
    p.synthesize_async = fake
    assert p.synthesize("hola", "es-CL-CatalinaNeural") == b"ID3ok"
    assert calls == ["es-CL-CatalinaNeural", "es-CL-CatalinaNeural", "es-CL-LorenzoNeural"]


def test_tts_routes_synthesize_off_the_event_loop():
    src = (ROOT / "routes/tts_routes.py").read_text(encoding="utf-8")
    assert "await _aio.to_thread(" in src and 'provider == "openrouter"' in src


# ── Botón ▶ y cola de frases ─────────────────────────────────────────────────

def test_play_button_reads_the_spoken_summary_not_everything():
    js = (ROOT / "static/js/tts-ai.js").read_text(encoding="utf-8")
    click = js[js.index("playButton.addEventListener('click'"):]
    assert "mgr.speakMessage(text, playButton, resetButton)" in click
    assert "mgr.enqueue(text, playButton" not in click
    assert "fetch('/api/tts/spoken'" in js[js.index("async spokenFor("):]
    # La frase siguiente se prepara mientras suena la actual.
    assert "this._synthOnce(next.text)" in js


# ── Palabra de activación ────────────────────────────────────────────────────

def test_grammar_has_decoys_but_only_aliases_wake():
    g = VL.keyword_grammar("RUFFS")
    assert "raf" in g and "rafael" in g and "tráfico" in g and g[-1] == "[unk]"
    assert "rafael" not in VL.keyword_aliases("RUFFS")
    src = (ROOT / "src/voice_local.py").read_text(encoding="utf-8")
    # Los acentos tienen que llegar a Vosk tal cual (con \\u00e1 los ignoraba).
    assert "json.dumps(keyword_grammar(self.keyword), ensure_ascii=False)" in src


def _session(words=(), partial=()):
    s = VL._Session.__new__(VL._Session)
    s.keyword, s.words, s.partial = "RUFFS", list(words), list(partial)
    s._pending, s._audio_secs, s.kw_end = None, 1.0, None
    return s


def test_keyword_inside_a_longer_word_is_ignored():
    s = _session(partial=[{"word": w, "start": 1e9, "end": 1e9} for w in ("el", "tráfico", "está")])
    assert s._check_keyword([{"word": "raf", "conf": 1.0, "start": 0.9, "end": 1.1}]) is False
    s._audio_secs += 1
    assert s._check_keyword([]) is False and s._pending is None


def test_real_keyword_wakes_after_a_short_confirmation():
    s = _session(partial=[{"word": "tras", "start": 1e9, "end": 1e9}])
    assert s._check_keyword([{"word": "raf", "conf": 0.98, "start": 0.6, "end": 0.9}]) is False
    s._audio_secs += VL.CONFIRM_SECONDS
    assert s._check_keyword([]) is True and s.kw_end == 0.9


def test_decoy_words_never_wake():
    s = _session()
    assert s._check_keyword([{"word": "rafael", "conf": 1.0, "start": 0.6, "end": 1.0}]) is False
    assert s._pending is None


def test_android_app_uses_native_wake_instead_of_google_loop():
    vr = (ROOT / "static/js/voiceRecorder.js").read_text(encoding="utf-8")
    start = vr.index("async function _startWake()")
    body = vr[start:vr.index("export function configure", start)]
    assert body.index("nativeWake") < body.index("window.wakeWordDetector && _browserSttWorks()")
