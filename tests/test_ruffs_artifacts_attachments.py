"""RUFFS: tarjeta de descarga para lo que crea el agente, tipo de los adjuntos
por su contenido y lista de adjuntos para el agente."""
import io
import os
import time
from types import SimpleNamespace

import pytest


@pytest.fixture()
def data_dir(tmp_path, monkeypatch):
    import src.constants as constants
    import src.user_folders as uf
    import src.artifacts as art
    monkeypatch.setattr(constants, "DATA_DIR", str(tmp_path))
    desk = tmp_path / "Escritorio"
    desk.mkdir()
    monkeypatch.setattr(uf, "folders", lambda: {"Escritorio": str(desk)})
    art._seen.clear()
    return tmp_path


def _touch(path, data=b"x" * 10):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def test_python_artifacts_only_deliverables(data_dir):
    from src import artifacts, office_files as of
    t0 = time.time() - 0.5
    _touch(data_dir / "ventas.pptx")                       # entregable en la carpeta de trabajo
    _touch(data_dir / "volcado.txt")                       # borrador: no
    _touch(data_dir / "settings.json")                     # estado de RUFFS: no
    _touch(data_dir / "generated_images" / "x.png")        # carpeta de RUFFS: no
    _touch(data_dir / "Escritorio" / "lista.txt")          # texto en el Escritorio: sí
    files = artifacts.collect("python", "print(1)", {"output": "ok", "exit_code": 0}, t0, "ana")
    names = sorted(f["file_name"] for f in files)
    assert names == ["lista.txt", "ventas.pptx"]
    for f in files:
        assert f["file_url"].startswith("/api/generated-file/")
        assert of.find_file("ana", f["file_url"].rsplit("/", 1)[-1])
    # el mismo archivo sin cambios no vuelve a salir
    assert artifacts.collect("python", "", {"output": "ok", "exit_code": 0}, t0, "ana") == []


def test_write_file_counts_even_text_and_failed_tools_do_not(data_dir):
    from src import artifacts
    p = _touch(data_dir / "notas.md", b"# hola")
    res = {"output": f"Wrote 6 bytes to {p}", "exit_code": 0}
    files = artifacts.collect("write_file", f"{p}\n# hola", res, time.time() - 1, None)
    assert [f["file_name"] for f in files] == ["notas.md"]
    assert artifacts.collect("python", "", {"error": "boom", "exit_code": 1}, 0, None) == []


def test_attach_first_and_extra_files():
    from src import artifacts
    files = [{"file_url": f"/api/generated-file/{i:032x}", "file_name": f"f{i}.png", "file_kind": "png",
              "file_size": 10} for i in range(3)]
    res = artifacts.attach({"output": "listo", "exit_code": 0}, files)
    assert res["file_name"] == "f0.png" and [f["file_name"] for f in res["extra_files"]] == ["f1.png", "f2.png"]
    assert "f2.png" in res["output"]


@pytest.mark.parametrize("head,ext", [
    (b"\x89PNG\r\n\x1a\n....", "png"), (b"\xff\xd8\xff\xe0JFIF", "jpg"), (b"%PDF-1.7", "pdf"),
    (b"RIFF\x00\x00\x00\x00WEBPVP8 ", "webp"), (b"\x00\x00\x00\x18ftypheic", "heic"),
    (b"PK\x03\x04" + b"\x00" * 26 + b"word/document.xml", "docx"),
    (b"PK\x03\x04" + b"\x00" * 26 + b"xl/workbook.xml", "xlsx"),
])
def test_sniff_type(head, ext):
    from src.upload_handler import sniff_type
    assert sniff_type(head)[1] == ext


def test_upload_without_extension_gets_one(tmp_path):
    from src.upload_handler import UploadHandler
    h = UploadHandler(str(tmp_path), str(tmp_path / "uploads"))
    png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
    up = SimpleNamespace(file=io.BytesIO(png), filename="\U0001F4F7\U0001F4F7")   # nombre solo con emojis
    info = h.save_upload(up, "127.0.0.1", owner="ana")
    assert info["name"].endswith(".png") and info["mime"] == "image/png"
    assert h.is_image_file(info["name"], info["mime"])


def test_attachment_manifest_lists_current_and_earlier(tmp_path):
    from src.attachment_context import manifest_message
    paths = {"a.jpg": tmp_path / "a.jpg", "b.xlsx": tmp_path / "b.xlsx"}
    for p in paths.values():
        p.write_bytes(b"1")
    handler = SimpleNamespace(resolve_upload=lambda aid, owner=None: {
        "path": str(paths[aid]), "name": aid, "mime": "image/jpeg" if aid.endswith("jpg") else ""})
    msg = lambda role, atts=None: SimpleNamespace(role=role, metadata={"attachments": atts} if atts else None)
    sess = SimpleNamespace(history=[
        msg("user", [{"id": "b.xlsx", "name": "gastos.xlsx"}]), msg("assistant"),
        msg("user", [{"id": "a.jpg", "name": "boleta.jpg"}]),
    ])
    text = manifest_message(sess, handler, "ana")["content"]
    assert text.index("boleta.jpg") < text.index("gastos.xlsx")
    assert "latest message" in text and "earlier in this chat" in text
    assert str(paths["a.jpg"]) in text and "Never search the disk" in text
    assert manifest_message(SimpleNamespace(history=[msg("user")]), handler, None) is None
