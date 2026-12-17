"""RUFFS: subir archivos grandes al chat (p. ej. un mp3 de 40 MB) y que RUFFS
espere a tenerlos antes de responder.

Antes el límite era de 10 MB y, si la subida fallaba, el mensaje se mandaba
igual sin el archivo: RUFFS nunca lo encontraba. Ahora el límite es de 2 GB,
la burbuja muestra una ruedita con el avance y, si falla, el mensaje no se envía.
"""

import io
import os
import re
import sys
from pathlib import Path

import pytest
from fastapi import HTTPException

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src import upload_handler as UH  # noqa: E402


class _Up:
    def __init__(self, name, data):
        self.filename = name
        self.file = io.BytesIO(data)


def test_default_limit_is_2gb_and_env_overrides(monkeypatch):
    monkeypatch.delenv("RUFFS_MAX_UPLOAD_MB", raising=False)
    assert UH.max_upload_bytes() == 2048 * 1024 * 1024
    monkeypatch.setenv("RUFFS_MAX_UPLOAD_MB", "500")
    assert UH.max_upload_bytes() == 500 * 1024 * 1024
    monkeypatch.setenv("RUFFS_MAX_UPLOAD_MB", "no-es-numero")
    assert UH.max_upload_bytes() == 2048 * 1024 * 1024


def test_40mb_mp3_is_accepted(tmp_path, monkeypatch):
    monkeypatch.delenv("RUFFS_MAX_UPLOAD_MB", raising=False)
    h = UH.UploadHandler(str(tmp_path), str(tmp_path / "uploads"))
    data = b"ID3" + os.urandom(40 * 1024 * 1024)
    meta = h.save_upload(_Up("clase.mp3", data), "127.0.0.1", owner="persona")
    assert meta["size"] == len(data)
    assert os.path.getsize(meta["path"]) == len(data)


def test_too_big_is_413_with_spanish_reason(tmp_path, monkeypatch):
    monkeypatch.setenv("RUFFS_MAX_UPLOAD_MB", "1")
    h = UH.UploadHandler(str(tmp_path), str(tmp_path / "uploads"))
    with pytest.raises(HTTPException) as e:
        h.save_upload(_Up("grande.mp3", b"ID3" + b"0" * (2 * 1024 * 1024)), "127.0.0.1")
    assert e.value.status_code == 413
    assert "grande.mp3" in e.value.detail and "límite" in e.value.detail


def test_limits_route_and_upload_off_the_event_loop():
    src = (ROOT / "routes/upload_routes.py").read_text(encoding="utf-8")
    assert '@router.get("/limits")' in src
    # /limits tiene que ir antes de /{file_id}, o la tomaría como un id.
    assert src.index('@router.get("/limits")') < src.index('@router.get("/{file_id}")')
    assert "asyncio.to_thread(upload_handler.save_upload" in src


def test_frontend_uploads_with_progress_and_can_cancel():
    fh = (ROOT / "static/js/fileHandler.js").read_text(encoding="utf-8")
    assert "new XMLHttpRequest()" in fh and "xhr.upload.onprogress" in fh
    assert "xhr.abort()" in fh
    assert "getMaxUploadBytes" in fh            # avisa antes de subir lo que no cabe
    rend = (ROOT / "static/js/chatRenderer.js").read_text(encoding="utf-8")
    assert "export function setUploadProgress" in rend and "stroke-dashoffset" in rend


def test_chat_does_not_send_the_message_when_the_upload_fails():
    chat = (ROOT / "static/js/chat.js").read_text(encoding="utf-8")
    start = chat.index("uploadPending({")
    block = chat[start:chat.index("fd.append('message'", start)]
    assert "strict: true" in block and "signal: _upAbort.signal" in block
    # Si falla: se quita la burbuja, el texto vuelve al cuadro y se sale ANTES
    # de armar la petición a /api/chat.
    fail = block[block.index("if (_upErr || _upAbort.signal.aborted)"):]
    assert "_userMsgEl.remove()" in fail and "messageInput.value = msg" in fail
    assert re.search(r"return;\s*//", fail)
