"""Rondas del agente que solo piensan antes de una herramienta.

Con el razonamiento oculto se veían como barras finas vacías: el razonamiento
quedaba abierto (marcado «en vivo») y el estilo de narración lo recortaba.
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
JS = ROOT / "static" / "js"


def _read(p):
    return p.read_text(encoding="utf-8")


def test_tool_start_cierra_el_razonamiento_abierto():
    src = _read(JS / "chat.js")
    i = src.index("} else if (json.type === 'tool_start') {")
    tramo = src[i:i + 6000]
    cierre = tramo.index("if (_thinkOpen) { accumulated += '</think>'; roundText += '</think>'; _thinkOpen = false; }")
    assert cierre < tramo.index("_renderStream(true);")
    assert "narration-think-only" in tramo


def test_historial_marca_rondas_que_solo_piensan():
    src = _read(JS / "chatRenderer.js")
    assert "markdownModule.visibleTextWithoutThinking(txt)" in src
    assert "narration-think-only" in src


def test_markdown_exporta_texto_visible():
    src = _read(JS / "markdown.js")
    assert "export function visibleTextWithoutThinking" in src
    assert re.search(r"const markdownModule = \{[^}]*visibleTextWithoutThinking", src)


def test_css_oculta_rondas_que_solo_piensan():
    css = _read(ROOT / "static" / "style.css")
    assert "body.hide-thinking .msg.msg-ai.agent-narration.narration-think-only { display: none; }" in css
