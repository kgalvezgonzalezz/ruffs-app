"""RUFFS: leer PDF escaneados (páginas que son una foto) con el modelo de visión.

Antes, en cada mensaje con el PDF se mandaban al modelo de visión hasta 3
imágenes sueltas por página, una tras otra, con la instrucción «describe».
Ahora:

* Cada página sin texto se convierte en UNA imagen completa (con pypdfium2 si
  está instalado; si no, la imagen más grande incrustada en la página) y el
  modelo de visión la transcribe completa (VL_TRANSCRIBE_PROMPT: texto exacto
  y tablas enteras).
* Las páginas se leen en paralelo (hasta ``OCR_WORKERS`` a la vez) y como
  mucho ``OCR_MAX_PAGES`` por documento.
* El resultado se guarda en ``uploads/.vision/pdf-<huella>.json``: el mismo PDF
  no se vuelve a leer en el mensaje siguiente.
* ``page_image()`` da la imagen de una página para ``look_at_image``.
"""
from __future__ import annotations

import hashlib
import io
import json
import logging
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Dict, Iterable, Optional, Tuple

logger = logging.getLogger(__name__)

OCR_MAX_PAGES = 30
OCR_WORKERS = 4
RENDER_SCALE = 2.0          # ~144 ppp: legible para el modelo sin pesar demasiado
MAX_SIDE = 2200             # px; páginas enormes se reducen
_cache_lock = threading.Lock()


def has_renderer() -> bool:
    try:
        import pypdfium2  # noqa: F401
        return True
    except Exception:
        return False


def _fingerprint(path: str) -> str:
    st = os.stat(path)
    h = hashlib.sha1(f"{os.path.abspath(path)}|{st.st_size}|{int(st.st_mtime)}".encode("utf-8", "replace"))
    return h.hexdigest()[:24]


def _cache_path(path: str) -> str:
    from src.constants import UPLOAD_DIR
    d = os.path.join(UPLOAD_DIR, ".vision")
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, f"pdf-{_fingerprint(path)}.json")


def _load_cache(path: str) -> Dict[str, str]:
    try:
        with open(_cache_path(path), encoding="utf-8") as f:
            data = json.load(f)
        return {str(k): str(v) for k, v in (data or {}).items()}
    except (OSError, ValueError):
        return {}


def _save_cache(path: str, pages: Dict[str, str]) -> None:
    try:
        with _cache_lock:
            current = _load_cache(path)
            current.update(pages)
            with open(_cache_path(path), "w", encoding="utf-8") as f:
                json.dump(current, f, ensure_ascii=False)
    except OSError as e:
        logger.debug(f"[pdf-ocr] no se pudo guardar la caché: {e}")


def _png_bytes(img) -> bytes:
    """PIL.Image → PNG (reducida si es enorme)."""
    w, h = img.size
    scale = min(1.0, MAX_SIDE / float(max(w, h) or 1))
    if scale < 1.0:
        img = img.resize((int(w * scale), int(h * scale)))
    if img.mode not in ("RGB", "L"):
        img = img.convert("RGB")
    buf = io.BytesIO()
    img.save(buf, "PNG", optimize=True)
    return buf.getvalue()


def page_image(path: str, index: int) -> Optional[bytes]:
    """PNG de la página ``index`` (0 = primera), o None si no se puede."""
    if has_renderer():
        try:
            import pypdfium2 as pdfium
            pdf = pdfium.PdfDocument(path)
            try:
                if not 0 <= index < len(pdf):
                    return None
                page = pdf[index]
                bitmap = page.render(scale=RENDER_SCALE)
                return _png_bytes(bitmap.to_pil())
            finally:
                pdf.close()
        except Exception as e:
            logger.debug(f"[pdf-ocr] pypdfium2 no pudo dibujar la página {index + 1}: {e}")
    # Sin pypdfium2: la imagen más grande incrustada en la página
    try:
        from pypdf import PdfReader
        reader = PdfReader(path)
        if not 0 <= index < len(reader.pages):
            return None
        images = list(reader.pages[index].images)
        if not images:
            return None
        best = max(images, key=lambda im: (getattr(im.image, "size", (0, 0))[0] * getattr(im.image, "size", (0, 0))[1]))
        return _png_bytes(best.image)
    except Exception as e:
        logger.debug(f"[pdf-ocr] no hay imagen para la página {index + 1}: {e}")
        return None


def _ocr_one(path: str, index: int) -> Tuple[int, str]:
    from src.document_processor import VL_TRANSCRIBE_PROMPT, vl_ask
    data = page_image(path, index)
    if not data:
        return index, ""
    res = vl_ask(data, "image/png", VL_TRANSCRIBE_PROMPT)
    text = (res.get("text") or "").strip()
    return index, ("" if text.startswith("[") else text)


def ocr_pages(path: str, indexes: Iterable[int]) -> Dict[int, str]:
    """Transcribe las páginas pedidas (en paralelo, con caché). {índice: texto}."""
    wanted = list(dict.fromkeys(i for i in indexes))[:OCR_MAX_PAGES]
    if not wanted:
        return {}
    cached = _load_cache(path)
    out: Dict[int, str] = {i: cached[str(i)] for i in wanted if str(i) in cached}
    todo = [i for i in wanted if i not in out]
    if todo:
        new: Dict[str, str] = {}
        with ThreadPoolExecutor(max_workers=min(OCR_WORKERS, len(todo))) as ex:
            for idx, text in ex.map(lambda i: _ocr_one(path, i), todo):
                out[idx] = text
                if text:
                    new[str(idx)] = text
        if new:
            _save_cache(path, new)
    return out
