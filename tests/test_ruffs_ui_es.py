"""RUFFS 1.6: fotos comprimidas para el modelo, tarjeta del archivo en vivo, razonamiento
plegado, Navegador primero y reordenable, e interfaz en español."""
import io
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
STATIC = ROOT / "static"


def _read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


def test_big_photos_are_shrunk_small_ones_untouched(tmp_path):
    from PIL import Image
    import numpy as np
    from src.document_processor import image_for_model, MODEL_IMAGE_MAX_SIDE
    big = tmp_path / "foto.jpg"
    arr = (np.random.default_rng(1).random((3000, 4000, 3)) * 255).astype("uint8")
    Image.fromarray(arr).save(big, quality=95)
    fmt, data = image_for_model(str(big), "jpg")
    assert fmt == "jpeg" and len(data) < big.stat().st_size / 4
    assert max(Image.open(io.BytesIO(data)).size) == MODEL_IMAGE_MAX_SIDE
    small = tmp_path / "chica.png"
    Image.new("RGB", (800, 600), (10, 20, 30)).save(small)
    assert image_for_model(str(small), "png") == ("png", small.read_bytes())
    logo = tmp_path / "logo.png"
    Image.new("RGBA", (3000, 3000), (255, 0, 0, 128)).save(logo)
    fmt, data = image_for_model(str(logo), "png")
    assert fmt == "png" and Image.open(io.BytesIO(data)).mode == "RGBA"


def test_live_file_card_helpers_are_exported():
    js = _read("static/js/chatRenderer.js")
    export_block = js[js.rindex("const chatRenderer = {"):]
    assert "fileEventsOf," in export_block and "buildFileCard," in export_block
    chat = _read("static/js/chat.js")
    assert "chatRenderer.fileEventsOf(json)" in chat


def test_agent_narration_is_folded_while_streaming():
    chat = _read("static/js/chat.js")
    assert "function _ruffsNarrationWhileStreaming()" in chat
    assert "_ruffsNarrationWhileStreaming();" in chat
    assert chat.count("narration-pending") >= 4   # se pliega, se decide y se limpia al terminar


def test_browser_first_and_toggle_in_appearance():
    html = _read("static/index.html")
    tools = html[html.index('id="tools-section"'):]
    first_tool = re.search(r'id="(tool-[a-z]+-btn)"', tools).group(1)
    assert first_tool == "tool-browser-btn"
    assert html.index('id="rail-browser"') < html.index('id="rail-calendar"')
    assert 'data-ui-key="tool-browser"' in html
    order = _read("static/js/sidebarOrder.js")
    assert "DEFAULT_FIRST = ['tool-browser-btn']" in order and "'tool-browser-btn': 'rail-browser'" in order
    app = _read("static/app.js")
    assert "sidebarOrder.js" in app and "import './js/i18n.js'" in app


def test_spanish_dictionary_is_valid_and_complete():
    src = _read("static/js/i18n/es.js")
    data = json.loads(src[src.index("export default ") + len("export default "):].rstrip().rstrip(";"))
    assert len(data) > 1500
    assert all(isinstance(v, str) and v.strip() for v in data.values())
    assert all(k != v for k, v in data.items())
    for en, es in {"Settings": "Ajustes", "New chat": "Chat nuevo", "Tools": "Herramientas",
                   "Appearance": "Apariencia", "View thinking process": "Ver razonamiento", "Delete": "Borrar"}.items():
        assert data[en] == es


def test_translator_never_touches_chat_content():
    js = _read("static/js/i18n.js")
    assert ".msg') && !el.closest(MSG_UI)" in js        # dentro de un mensaje, solo los controles
    for sel in ("textarea", "pre", "code", "contenteditable", ".ofc-body", ".blv-stage"):
        assert sel in js
    assert "ruffs-lang" in js                           # se puede volver al inglés


def test_login_page_in_spanish():
    html = _read("static/login.html")
    assert '<html lang="es"' in html and ">Usuario</label>" in html and ">Entrar</button>" in html
    assert "Sign In" not in html.replace("submitBtn.textContent = 'Entrar'", "")
