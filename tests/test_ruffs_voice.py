"""RUFFS 1.1.13: voz local (Vosk), envío al dejar de hablar, palabra de activación,
«Export as same format», Tidy que recuerda las carpetas y «Guardar como»."""

import io
import os
import time
import zipfile
from pathlib import Path

import pytest

from src import voice_local as vl

ROOT = Path(__file__).resolve().parents[1]


def _read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


# ── Palabra clave ────────────────────────────────────────────────────────────

def test_phonetic_and_keyword_grammar():
    assert vl.phonetic("RUFFS") == "rufs" and vl.phonetic("Rafs") == "rafs"
    assert vl.phonetic("Vosk") == vl.phonetic("bosk")
    g = vl.keyword_grammar("RUFFS")
    assert g[-1] == "[unk]" and "raf" in g
    # alias de dos sílabas que daban falsos positivos con el audio del micrófono
    assert "rafa" not in g and "rufo" not in g
    assert vl.keyword_grammar("Hola Ruffs")[-1] == "[unk]"


def test_fuzzy_keyword_end_uses_word_times():
    words = [{"word": w, "start": i, "end": i + 0.5} for i, w in enumerate("hoy compré pan rufs qué hora es".split())]
    assert vl.fuzzy_keyword_end(words, "RUFFS") == 3.5
    words2 = [{"word": w, "start": i, "end": i + 0.5} for i, w in enumerate("la estructura es rara".split())]
    assert vl.fuzzy_keyword_end(words2, "RUFFS") is None


def test_model_lang_and_status_without_model(tmp_path, monkeypatch):
    import src.constants as c
    monkeypatch.setattr(c, "DATA_DIR", str(tmp_path))
    assert vl.model_lang("es-CL") == "es" and vl.model_lang("") == "es" and vl.model_lang("en") == "en"
    assert vl.model_lang("xx") == "es"
    st = vl.status("es")
    assert st["ready"] is False and st["model"] == vl.MODELS["es"][0]
    if vl.engine_available():
        with pytest.raises(vl.VoiceError, match="model_missing"):
            vl.open_session("k", "dictate", "es")
    with pytest.raises(vl.VoiceError):
        vl.feed("no-existe", "k", b"\0\0")


def test_model_download_extracts_and_blocks_zip_slip(tmp_path, monkeypatch):
    import src.constants as c
    import httpx
    monkeypatch.setattr(c, "DATA_DIR", str(tmp_path))
    name = vl.MODELS["es"][0]

    def make_zip(members):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            for m, data in members.items():
                z.writestr(m, data)
        return buf.getvalue()

    payload = {"data": make_zip({f"{name}/conf/model.conf": "--min-active=200", f"{name}/am/final.mdl": "x"})}

    class FakeStream:
        def __init__(self, *a, **k):
            self.headers = {"content-length": str(len(payload["data"]))}

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def raise_for_status(self):
            pass

        def iter_bytes(self, n):
            d = payload["data"]
            for i in range(0, len(d), 1000):
                yield d[i:i + 1000]

    monkeypatch.setattr(httpx, "stream", FakeStream)
    vl._downloads.clear()
    vl.start_download("es")
    for _ in range(100):
        if vl.model_ready("es"):
            break
        time.sleep(0.05)
    assert vl.model_ready("es") and vl.status("es")["download"]["status"] == "ready"
    assert not any(n.startswith(".") for n in os.listdir(os.path.join(str(tmp_path), "vosk")))

    # Un zip con rutas «../» no se extrae
    import shutil
    shutil.rmtree(os.path.join(str(tmp_path), "vosk"))
    payload["data"] = make_zip({"../fuera.txt": "x", f"{name}/conf/model.conf": "x"})
    vl._downloads.clear()
    vl.start_download("es")
    for _ in range(100):
        if (vl._downloads.get("es") or {}).get("status") == "error":
            break
        time.sleep(0.05)
    assert vl._downloads["es"]["status"] == "error" and not vl.model_ready("es")
    assert not (tmp_path / "fuera.txt").exists()


@pytest.mark.skipif(not os.environ.get("RUFFS_VOSK_TEST_MODEL"), reason="sin modelo de voz local para la prueba real")
def test_real_model_wake_and_dictation(monkeypatch):
    """Con un modelo y audios reales (RUFFS_VOSK_TEST_MODEL=<carpeta con vosk/ y wav/>)."""
    import wave
    import src.constants as c
    base = os.environ["RUFFS_VOSK_TEST_MODEL"]
    monkeypatch.setattr(c, "DATA_DIR", base)

    def run(wav, mode):
        w = wave.open(os.path.join(base, "wav", wav)); pcm = w.readframes(w.getnframes())
        sid = vl.open_session("k", mode, "es", "RUFFS"); woke = False
        for i in range(0, len(pcm), 8000):
            r = vl.feed(sid, "k", pcm[i:i + 8000])   # siempre: el audio sigue tras despertar
            woke = woke or bool(r.get("wake"))
        return woke, vl.finish(sid, "k")

    assert run("wake1.wav", "wake") == (True, "qué tiempo hace mañana en santiago")
    assert run("nada.wav", "wake") == (False, "")
    assert run("dictado.wav", "dictate")[1].startswith("hola esto es una prueba")


# ── Integración ──────────────────────────────────────────────────────────────

def test_routes_settings_and_requirements():
    from routes.voice_routes import setup_voice_routes
    paths = {r.path for r in setup_voice_routes().routes}
    assert {"/api/voice/status", "/api/voice/model", "/api/voice/session",
            "/api/voice/session/{sid}/audio", "/api/voice/session/{sid}/end"} <= paths
    assert "setup_voice_routes()" in _read("app.py")
    assert "vosk>=0.3.44" in _read("requirements.txt")
    from src.settings import DEFAULT_SETTINGS
    assert DEFAULT_SETTINGS["stt_auto_send"] is True and DEFAULT_SETTINGS["stt_silence_ms"] == 1500


def test_frontend_voice_wiring():
    rec = _read("static/js/voiceRecorder.js")
    # dentro de la ventana de RUFFS «browser» usa la voz local
    assert "if (_sttProvider === 'browser' && !_browserSttWorks()) return 'vosk';" in rec
    assert "window.chrome && window.chrome.webview" in rec
    # el envío automático nunca detiene una respuesta en curso
    assert "btn.dataset.mode === 'streaming'" in rec and "window._ruffsSubmitChat" in rec
    app = _read("static/app.js")
    assert "window._ruffsSubmitChat = () => handleSubmit(" in app
    assert "voiceRecorderModule.configure({" in app and "wake: s.tts_wake_word_enabled === true" in app
    # la palabra de activación ya no depende de abrir Ajustes ni usa «odysseus»
    assert "this.keyword = 'ruffs';" in _read("static/js/wakeWord.js")
    st = _read("static/js/settings.js")
    assert "window.wakeWordDetector.onActivate" not in st and "set-sttAutoSendToggle" in st
    html = _read("static/index.html")
    assert '<option value="vosk">RUFFS local (sin internet)</option>' in html and 'id="set-sttAutoSendToggle"' in html


# ── Export as same format, Tidy y Guardar como ───────────────────────────────

def test_source_format_and_export_menu():
    from routes.document_helpers import clean_source_format
    assert clean_source_format(".PY") == ".py" and clean_source_format("xlsx") == ".xlsx"
    assert clean_source_format("../x") is None and clean_source_format("") is None
    from core.database import Document
    assert hasattr(Document, "source_format")
    assert '"source_format":           getattr(doc, "source_format", None)' in _read("routes/document_helpers.py")
    doc_js = _read("static/js/document.js")
    assert "label: 'Export as same format', fn: exportSameFormat" in doc_js
    assert "async function exportSameFormat()" in doc_js and "XLSX.write(wb, { bookType" in doc_js
    assert "source_format: ext" in _read("static/js/documentLibrary.js")
    assert 'source_format=".docx"' in _read("src/docx_doc.py")


def test_tidy_keeps_folder_view_and_save_as_enabled():
    app = _read("static/app.js")
    assert "sessionModule.setSortMode('group');" in app
    assert "sessionModule.setSortMode(null); // clear sort — tidy creates manual folder order" not in app
    desk = _read("ruffs_desktop.py")
    assert "webview.settings['ALLOW_DOWNLOADS'] = True" in desk


def test_mic_does_not_duck_ruffs_voice():
    """Con cancelación de eco Windows trata el micrófono como una llamada y baja
    un 80 % los demás sonidos: la voz de RUFFS no se oía con la palabra de
    activación encendida. Además, mientras RUFFS habla, se suelta el micrófono."""
    loc = _read("static/js/voiceLocal.js")
    assert "echoCancellation: false, noiseSuppression: false, autoGainControl: false" in loc
    assert "echoCancellation: true" not in loc
    rec = _read("static/js/voiceRecorder.js")
    assert "function _watchRuffsSpeech()" in rec and "_pausedForSpeech = true;" in rec
    # En el PC se suelta siempre; solo la app de Android (sin ese problema)
    # sigue escuchando para poder interrumpir con la palabra clave.
    assert "if (_ruffsIsSpeaking() && !_nativeBarge && !_pcBargeIn()) { _pausedForSpeech = true; return; }" in rec
    assert "const _nativeBarge = _inAndroidApp() &&" in rec


def test_mic_picker():
    """Elegir micrófono: botón ▾ y clic derecho/pulsación larga; el dictado y la
    palabra de activación usan el elegido y, si desaparece, el predeterminado."""
    loc = _read("static/js/voiceLocal.js")
    assert "export async function listMics()" in loc and "export async function getMicStream(base)" in loc
    assert "audio.deviceId = { exact: id }" in loc and "Overconstrained|NotFound|NotReadable" in loc
    assert "stream = await getMicStream({ echoCancellation: false" in loc
    assert "voiceLocal.getMicStream()" in _read("static/js/voiceRecorder.js")
    assert 'id="chat-mic-caret"' in _read("static/index.html")
    app = _read("static/app.js")
    assert "micBtn.addEventListener('contextmenu'" in app and "async function _openMicMenu(anchor)" in app
    assert "if (Date.now() - _micMenuAt < 800) return;" in app       # pulsación larga no graba


def test_agent_can_switch_microphone():
    """El agente cambia el micrófono con ui_control set_mic <nombre|predeterminado|menu>."""
    import asyncio
    import src.agent_tools  # noqa: F401  (orden de imports)
    from src.ai_interaction import do_ui_control
    from src.tool_schemas import function_call_to_tool_block, FUNCTION_TOOL_SCHEMAS
    r = asyncio.run(do_ui_control("set_mic fifine"))
    assert r["ui_event"] == "set_mic" and r["query"] == "fifine"
    assert asyncio.run(do_ui_control("set_mic"))["query"] == "menu"
    assert function_call_to_tool_block("ui_control", '{"action": "set_mic", "name": "aula"}').content == "set_mic aula"
    ui = next(s for s in FUNCTION_TOOL_SCHEMAS if s["function"]["name"] == "ui_control")
    assert "set_mic" in ui["function"]["parameters"]["properties"]["action"]["enum"]
    agent = _read("src/agent_loop.py")
    assert "- RUFFS — microphone:" in agent and "`set_mic <microphone name|predeterminado|menu>`" in agent
    assert '"micrófono", "microfono"' in _read("src/tool_index.py")
    assert "uiEvent === 'set_mic'" in _read("static/js/chatStream.js")
    app = _read("static/app.js")
    assert "window.ruffsSetMicByName = async (query)" in app and "camara: ['camera', 'webcam', 'cam']" in app
    assert ".filter((x) => x.score >= 100)" in app      # solo si coinciden todas las palabras
    assert (ROOT / "docs/agente/cambiar-microfono.md").is_file()


_VOZ_JS = r"""
import fs from "fs"; import vm from "vm"; import { pathToFileURL } from "url";
const root = process.argv[2];
Object.assign(globalThis, { window: globalThis, addEventListener() {}, localStorage: { getItem: () => null },
  fetch: async () => ({ json: async () => ({}) }) });
console.error = () => {}; console.log = ((log) => (...a) => { if (!String(a[0]).startsWith("[WakeWord]")) log(...a); })(console.log);
vm.runInThisContext(fs.readFileSync(root + "/static/js/wakeWord.js", "utf8"));
const { speakableNames } = await import(pathToFileURL(root + "/static/js/tts-ai.js").href);
const m = window.wakeWordMatches, d = window.wakeWordDetector;
let got = null; d.setKeyword("RUFFS"); d.onActivate = (c) => { got = c; }; d.stop = () => {};
d._onResult({ resultIndex: 0, results: [Object.assign([{ transcript: "Rúfus abre mi correo" }], { isFinal: true })] });
process.stdout.write(JSON.stringify({
  preview: speakableNames("Hola, soy RUFFS. Así suena esta voz.", "RUFFS"),
  custom: speakableNames("RUFFS y JARVIS; ruffsito igual.", "Jarvis"),
  yes: ["ruffs", "Rufus", "rafs", "Rúfs", "roughs", "rugs"].every((w) => m(w, "ruffs")),
  no: ["rafa", "ruta", "rojo", "rusia", "casa", "rubio"].some((w) => m(w, "ruffs")),
  jarvis: m("jarbis", "jarvis") && !m("jardín", "jarvis"),
  command: got }));
"""


def test_android_says_ruffs_as_a_word_and_hears_it_loosely(tmp_path):
    """Android: la voz de Google leía «RUFFS» letra a letra, y la palabra de
    activación solo aceptaba la palabra exacta (sirve para cualquier palabra)."""
    import json
    import shutil
    import subprocess
    assert "return speakableNames(text, this.wakeWord);" in _read("static/js/tts-ai.js")
    assert "window.ruffsSpeakable(testText, wakeWordInput ? wakeWordInput.value : '')" in _read("static/js/settings.js")
    assert "kw.every((w, j) => wakeWordMatches(words[i + j], w))" in _read("static/js/wakeWord.js")
    node = shutil.which("node")
    if not node:
        pytest.skip("sin Node.js")
    script = tmp_path / "voz.mjs"
    script.write_text(_VOZ_JS, encoding="utf-8")
    out = subprocess.run([node, str(script), str(ROOT).replace("\\", "/")], capture_output=True, text=True,
                         encoding="utf-8", timeout=60)
    r = json.loads(out.stdout.strip().splitlines()[-1])
    assert r["preview"] == "Hola, soy Ruffs. Así suena esta voz."
    assert r["custom"] == "Ruffs y Jarvis; ruffsito igual."
    assert r["yes"] and not r["no"] and r["jarvis"]
    assert r["command"] == "abre mi correo"


def test_android_app_uses_native_recognizer_even_with_local_voice():
    """En la app de Android la página no recibe un flujo de audio real: con
    «Voz local (Vosk)» el dictado fallaba («createMediaStreamSource…»)."""
    vr = _read("static/js/voiceRecorder.js")
    assert "if (_inAndroidApp() && (_sttProvider === 'vosk' || _sttProvider === 'browser') && _browserSttWorks()) return 'browser';" in vr
    assert "const provider = effectiveProvider();" in vr
    assert "if (effectiveProvider() === 'browser') {\n        startBrowserSTT();" in vr.replace("\r\n", "\n")
