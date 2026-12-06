"""RUFFS: PDF escaneados leídos con el modelo de visión (src/pdf_ocr.py)."""
import threading

import pytest


@pytest.fixture()
def scanned_pdf(tmp_path, monkeypatch):
    from PIL import Image, ImageDraw
    import src.constants as constants
    monkeypatch.setattr(constants, "UPLOAD_DIR", str(tmp_path / "uploads"))
    pages = []
    for i in range(3):
        img = Image.new("RGB", (600, 800), "white")
        ImageDraw.Draw(img).text((40, 40), f"Pagina escaneada {i + 1}", fill="black")
        pages.append(img)
    path = tmp_path / "escaneado.pdf"
    pages[0].save(path, "PDF", save_all=True, append_images=pages[1:])
    return str(path)


def test_scanned_pages_are_read_in_parallel_and_cached(scanned_pdf, monkeypatch):
    import src.document_processor as dp
    calls = []
    lock = threading.Lock()

    def fake_vl(data, mime, prompt):
        assert data[:4] == b"\x89PNG" and mime == "image/png"
        with lock:
            calls.append(1)
            n = len(calls)
        return {"text": f"texto de la página leída #{n}", "model": "v"}
    monkeypatch.setattr(dp, "vl_ask", fake_vl)

    out = dp._process_pdf(scanned_pdf)
    assert out.count("scanned, read by the vision model") == 3 and len(calls) == 3
    out2 = dp._process_pdf(scanned_pdf)          # segunda vez: desde la caché
    assert len(calls) == 3 and out2 == out


def test_vision_unavailable_does_not_break(scanned_pdf, monkeypatch):
    import src.document_processor as dp
    monkeypatch.setattr(dp, "vl_ask", lambda d, m, p: {"text": "[No vision model configured]", "model": ""})
    assert "no readable content" in dp._process_pdf(scanned_pdf)


def test_page_image_out_of_range(scanned_pdf):
    from src import pdf_ocr
    assert pdf_ocr.page_image(scanned_pdf, 0)[:4] == b"\x89PNG"
    assert pdf_ocr.page_image(scanned_pdf, 99) is None
