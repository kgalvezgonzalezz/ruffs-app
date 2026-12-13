"""RUFFS: transcripción gratis con Whisper local (services/stt/whisper_local.py),
corrección del dictado de Vosk y herramienta transcribe_audio. Sin modelo real:
el proceso de Whisper se simula."""

import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from services.stt import whisper_local as wl  # noqa: E402


def _read(p):
    return (ROOT / p).read_text(encoding="utf-8")


# ─── Configuración y cuidado de la CPU ───────────────────────────────────────

def test_threads_never_take_the_whole_cpu():
    for cores in (1, 2, 4, 8, 12, 16, 32):
        low, mid, high = (wl.threads_for(m, cores) for m in ("bajo", "equilibrado", "alto"))
        assert 1 <= low <= 2 and low <= mid <= 4 and mid <= high <= 8
        if cores >= 4:
            assert high <= cores - 2 or high == 2


def test_config_auto_model_and_modes(monkeypatch):
    monkeypatch.setattr(wl, "total_ram_gb", lambda: 16.0)
    monkeypatch.setattr(wl, "cpu_count", lambda: 8)
    c = wl.config({"stt_model": "auto", "stt_cpu": "equilibrado"})
    assert c["model"] == "small" and c["auto"] and c["threads"] == 4 and c["beam"] == 1 and not c["eco"]
    monkeypatch.setattr(wl, "total_ram_gb", lambda: 4.0)
    assert wl.config({"stt_model": "auto"})["model"] == "base"
    c = wl.config({"stt_model": "whisper-1", "stt_cpu": "bajo"})   # modelo de una API → automático
    assert c["auto"] and c["eco"] and c["threads"] == 2
    c = wl.config({"stt_model": "medium", "stt_cpu": "alto", "stt_refine": False})
    assert c["model"] == "medium" and c["beam"] == 5 and c["refine"] is False


def test_settings_defaults():
    from src.settings import DEFAULT_SETTINGS
    assert DEFAULT_SETTINGS["stt_model"] == "auto"
    assert DEFAULT_SETTINGS["stt_cpu"] == "equilibrado" and DEFAULT_SETTINGS["stt_refine"] is True
    assert "faster-whisper" in _read("requirements.txt")


# ─── Proceso de trabajo (simulado) ───────────────────────────────────────────

class FakeWorker:
    calls = []

    def __init__(self, eco):
        self.eco, self.pid = eco, 1234

    def alive(self):
        return True

    def kill(self):
        pass

    def run(self, req, timeout):
        FakeWorker.calls.append(dict(req))
        if req.get("pcm"):
            assert os.path.isfile(req["pcm"])          # el PCM llega en un archivo temporal
        if req["op"] == "load":
            return {"type": "loaded"}
        return {"type": "result", "text": "Hola, ¿qué tal?", "language": "es", "duration": 3.0,
                "seconds": 0.5, "segments": [{"start": 0.0, "end": 1.5, "text": "Hola,"},
                                             {"start": 1.5, "end": 3.0, "text": "¿qué tal?"}]}


@pytest.fixture
def fake_whisper(monkeypatch, tmp_path):
    FakeWorker.calls = []
    monkeypatch.setattr(wl, "_Worker", FakeWorker)
    monkeypatch.setattr(wl, "_worker", None)
    monkeypatch.setattr(wl, "_ensure_reaper", lambda: None)
    monkeypatch.setattr(wl, "engine_available", lambda: True)
    monkeypatch.setattr(wl, "model_ready", lambda m: True)
    monkeypatch.setattr(wl, "_settings", lambda: {"stt_model": "base", "stt_cpu": "equilibrado",
                                                  "stt_language": "es"})
    monkeypatch.setattr(wl, "_base_dir", lambda: str(tmp_path))
    yield FakeWorker


def test_transcribe_pcm_cleans_temp_file(fake_whisper):
    out = wl.transcribe(pcm=b"\x00\x00" * 16000)
    req = fake_whisper.calls[-1]
    assert out["text"] == "Hola, ¿qué tal?" and req["threads"] == wl.threads_for("equilibrado")
    assert req["language"] == "es" and not os.path.exists(req["pcm"])
    assert not wl._lock.locked()


def test_refine_uses_whisper_and_falls_back(fake_whisper, monkeypatch):
    pcm = b"\x01\x00" * 32000          # 2 s
    assert wl.refine_pcm(pcm, "es", "hola que tal") == "Hola, ¿qué tal?"
    assert wl.refine_pcm(b"\x00\x00" * 4000, "es", "corto") == "corto"        # < 0,6 s: no vale la pena
    monkeypatch.setattr(wl, "_settings", lambda: {"stt_refine": False})
    assert wl.refine_pcm(pcm, "es", "vosk") == "vosk"
    monkeypatch.setattr(wl, "_settings", lambda: {})

    def boom(**k):
        raise wl.WhisperError("timeout")
    monkeypatch.setattr(wl, "transcribe", boom)
    assert wl.refine_pcm(pcm, "es", "vosk") == "vosk"


def test_refine_starts_download_when_model_missing(monkeypatch):
    started = []
    monkeypatch.setattr(wl, "engine_available", lambda: True)
    monkeypatch.setattr(wl, "model_ready", lambda m: False)
    monkeypatch.setattr(wl, "_settings", lambda: {})
    monkeypatch.setattr(wl, "start_download", lambda m="": started.append(m))
    assert wl.refine_pcm(b"\x01\x00" * 32000, "es", "texto de vosk") == "texto de vosk"
    assert started


def test_busy_returns_quickly(fake_whisper):
    wl._lock.acquire()
    try:
        with pytest.raises(wl.WhisperError, match="busy"):
            wl.transcribe(pcm=b"\x00\x00" * 100, wait=0.05)
    finally:
        wl._lock.release()


def test_worker_script_is_standalone():
    src = _read("services/stt/whisper_worker.py")
    assert "from src" not in src and "import src" not in src
    assert "vad_filter=True" in src and "condition_on_previous_text=False" in src
    assert 'compute_type="int8"' in src and "cpu_threads" in src
    loc = _read("services/stt/whisper_local.py")
    assert "BELOW_NORMAL_PRIORITY_CLASS" in loc and "IDLE_SECONDS" in loc


# ─── Dictado: el audio después de la palabra clave ───────────────────────────

def test_dictation_pcm_after_keyword():
    vl = pytest.importorskip("src.voice_local")
    s = vl._Session.__new__(vl._Session)
    s.mode, s.kw_end = "wake", None
    s.audio, s.audio_start = bytearray(), 0
    one_sec = b"\x01\x00" * vl.SAMPLE_RATE
    for _ in range(20):                       # 20 s esperando la palabra clave
        s._keep_audio(one_sec)
    assert len(s.audio) == vl.WAKE_KEEP_BYTES and s.audio_start == 5 * 2 * vl.SAMPLE_RATE
    s.kw_end = 18.0                           # «RUFFS» terminó en el segundo 18
    s.mode = "dictate"
    s._keep_audio(one_sec * 3)
    pcm = s.dictation_pcm()
    assert len(pcm) == (20 + 3 - 18) * 2 * vl.SAMPLE_RATE


# ─── Herramienta transcribe_audio ────────────────────────────────────────────

def test_transcribe_audio_tool(fake_whisper, monkeypatch, tmp_path):
    from src import audio_transcribe as at
    f = tmp_path / "nota de voz.opus"
    f.write_bytes(b"fake")
    monkeypatch.setattr(at, "resolve", lambda ref, owner, sid=None: (str(f), f.name))
    saved = {}

    def save_file(owner, name, data):
        saved["name"], saved["data"] = name, data
        p = tmp_path / name
        p.write_bytes(data)
        return "a" * 32, str(p)
    import src.office_files as of
    monkeypatch.setattr(of, "save_file", save_file)
    r = at.tool_transcribe_audio("last", owner="u", session_id="s")
    assert r["exit_code"] == 0 and "Hola, ¿qué tal?" in r["output"] and "file_url" not in r
    r = at.tool_transcribe_audio(json.dumps({"file": "last", "timestamps": True}), owner="u")
    assert "[00:00] Hola," in r["output"] and r["file_name"].endswith(".txt")
    assert "Transcripción - nota de voz.txt" == saved["name"]
    assert b"[00:01] \xc2\xbfqu\xc3\xa9 tal?" in saved["data"]


def test_transcribe_audio_errors(monkeypatch, tmp_path):
    from src import audio_transcribe as at
    monkeypatch.setattr(wl, "engine_available", lambda: False)
    assert "no está instalado" in at.tool_transcribe_audio("last")["error"]
    monkeypatch.setattr(wl, "engine_available", lambda: True)
    assert "No hay ningún audio" in at.tool_transcribe_audio("last", session_id=None)["error"]
    txt = tmp_path / "x.txt"
    txt.write_text("hola")
    monkeypatch.setattr(at, "resolve", lambda ref, owner, sid=None: (str(txt), "x.txt"))
    assert "no parece un audio" in at.tool_transcribe_audio("x.txt")["error"]


def test_tool_registered_everywhere():
    from src.agent_tools import TOOL_TAGS
    from src.tool_schemas import FUNCTION_TOOL_SCHEMAS
    assert "transcribe_audio" in TOOL_TAGS
    assert any(s["function"]["name"] == "transcribe_audio" for s in FUNCTION_TOOL_SCHEMAS)
    assert '"transcribe_audio": """```transcribe_audio' in _read("src/agent_loop.py")
    assert 'elif tool == "transcribe_audio":' in _read("src/tool_execution.py")
    ti = _read("src/tool_index.py")
    assert '"transcribe_audio": "Transcribe' in ti and "nota de voz" in ti
    assert "transcribe_audio with the id" in _read("src/attachment_context.py")


def test_settings_ui_and_routes():
    html = _read("static/index.html")
    for i in ("set-sttWhisperWrap", "set-sttRefineToggle", "set-sttCpuSelect", "set-sttWhisperModelSelect",
              "set-sttWhisperDownload", 'value="auto"', 'value="large-v3-turbo"'):
        assert i in html, i
    js = _read("static/js/settings.js")
    assert "/api/stt/whisper/status" in js and "stt_cpu:" in js and "stt_refine:" in js
    from routes.stt_routes import setup_stt_routes
    paths = {r.path for r in setup_stt_routes(object()).routes}
    assert {"/api/stt/whisper/status", "/api/stt/whisper/download", "/api/stt/transcribe"} <= paths
    assert "asyncio.to_thread(stt_service.transcribe" in _read("routes/stt_routes.py")
