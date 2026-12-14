"""RUFFS: un adjunto nunca debe pasar el tope de tamaño del proveedor.

Visto en uso real: dos audios (4,4 + 1,6 MB) adjuntos → «OpenRouter returned HTTP
400: The total text input size exceeds 8 MB», y como el audio quedaba guardado en
el historial, todos los mensajes siguientes de ese chat fallaban igual.
"""
import base64
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


class _Uploads:
    def __init__(self, uploads):
        self.uploads = uploads

    def resolve_upload(self, fid, owner=None):
        return self.uploads.get(fid)

    def _inside_upload_dir(self, path):
        return True

    def is_image_file(self, name, mime):
        return mime.startswith("image/")

    def is_audio_file(self, name, mime):
        return mime.startswith("audio/")

    def is_document_file(self, name, mime):
        return False


def _size(obj) -> int:
    return len(json.dumps(obj, ensure_ascii=False))


def test_audio_attachments_are_not_inlined(tmp_path):
    import src.document_processor as dp
    ups = {}
    for fid, name, mb in (("a1", "diapo 6 8 y 9 kevin.mp3", 4.4), ("a2", "diapo 10 kevin.mp3", 1.6)):
        p = tmp_path / name
        p.write_bytes(b"\xff\xfb" * int(mb * 1048576 / 2))
        ups[fid] = {"path": str(p), "name": name, "mime": "audio/mpeg"}
    content = dp.build_user_content("ahora transcribe en el mismo word estos 2 audios", ["a1", "a2"],
                                    str(tmp_path), _Uploads(ups))
    parts = content if isinstance(content, list) else [{"type": "text", "text": content}]
    assert not any(p.get("type") == "audio" for p in parts)
    text = " ".join(p.get("text", "") for p in parts)
    assert "transcribe_audio" in text and "(id: a1, 4.4 MB" in text and "(id: a2, 1.6 MB" in text
    assert _size(parts) < 5000


def test_old_chat_with_saved_audio_is_repaired_before_sending():
    from src.llm_core import _sanitize_llm_messages, MAX_REQUEST_CHARS
    big_audio = "data:audio/mp3;base64," + base64.b64encode(b"\x00" * 6_000_000).decode()
    history = [
        {"role": "system", "content": "Eres RUFFS."},
        {"role": "user", "content": [{"type": "text", "text": "transcribe esto"},
                                     {"type": "audio", "audio": {"url": big_audio}}]},
        {"role": "assistant", "content": "Listo."},
        {"role": "user", "content": "y ahora otro"},
    ]
    assert _size(history) > 8_000_000
    out = _sanitize_llm_messages(history)
    assert _size(out) < MAX_REQUEST_CHARS
    assert not any(isinstance(m["content"], list) and any(p.get("type") == "audio" for p in m["content"])
                   for m in out)
    assert "transcribe_audio" in json.dumps(out, ensure_ascii=False)
    assert out[-1]["content"] == "y ahora otro"


def test_too_many_images_drop_oldest_first():
    from src.llm_core import _sanitize_llm_messages, MAX_REQUEST_CHARS
    img = "data:image/png;base64," + "A" * 2_000_000
    msgs = []
    for i in range(5):
        msgs.append({"role": "user", "content": [{"type": "text", "text": f"foto {i}"},
                                                 {"type": "image_url", "image_url": {"url": img}}]})
        msgs.append({"role": "assistant", "content": f"vi la foto {i}"})
    msgs.pop()
    out = _sanitize_llm_messages(msgs)
    assert _size(out) <= MAX_REQUEST_CHARS
    kinds = [[p["type"] for p in m["content"]] for m in out if m["role"] == "user"]
    assert kinds[-1] == ["text", "image_url"]                 # la más nueva se conserva
    assert kinds[0] == ["text", "text"]                       # la más antigua se omitió
    assert "Imagen omitida" in out[0]["content"][1]["text"]


def test_small_requests_untouched():
    from src.llm_core import _sanitize_llm_messages
    msgs = [{"role": "user", "content": [{"type": "text", "text": "hola"},
                                         {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}}]}]
    assert _sanitize_llm_messages(msgs) == msgs
