"""RUFFS: voces para los modelos de Fish Audio (gratis por OpenRouter).

Fish Audio no publica sus voces en OpenRouter. Si no se le indica una, cada
lectura puede salir con una voz distinta. Aquí:

* el catálogo de voces OFICIALES de Fish Audio (no clonan a nadie), desde su
  biblioteca pública (sin key), guardado 24 h y con una lista de respaldo;
* las voces CLONADAS por la persona: un audio de referencia (10–30 s) y lo que
  dice. Se guardan en data/tts_voices/<id>/ y se mandan en cada lectura como
  `input_references`, así la voz es siempre la misma. Solo se permite clonar la
  voz propia o la de alguien que dio su permiso (se pide confirmarlo).
"""

from __future__ import annotations

import base64
import json
import logging
import os
import re
import threading
import time
import uuid
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

FISH_OFFICIAL_AUTHOR = "d8b0991f96b44e489422ca2ddf0bd31d"   # «Fish Official»
FISH_LIST_URL = "https://api.fish.audio/model"
FISH_TTL = 24 * 3600
DEFAULT_FISH_VOICE = "65793e1ac2e545bb9c56e7ca777d806a"     # Fernanda (México), oficial

# Respaldo si no se puede leer la biblioteca de Fish Audio (verificadas 2026-12-17).
FALLBACK_FISH_VOICES = [
    {"id": "65793e1ac2e545bb9c56e7ca777d806a", "name": "Fernanda", "accent": "México", "gender": "female"},
    {"id": "ec0718028a2445fb9be8e8bfb56a0150", "name": "Rodrigo", "accent": "México", "gender": "male"},
    {"id": "26e3847f7fb949c5a083f4ae05cd8197", "name": "Paola", "accent": "México", "gender": "female"},
    {"id": "166c41bfbb184eb2b5534f4c1e8355d8", "name": "Fernando", "accent": "México", "gender": "male"},
    {"id": "02057277c8a64fb19f41cfd0ab79572c", "name": "Florencia", "accent": "Argentina", "gender": "female"},
    {"id": "1c6b981d50c743ed8050ce0aeee84fb0", "name": "Mateo", "accent": "Argentina", "gender": "male"},
    {"id": "fb9d5855f185451983404deb10788ad4", "name": "Isabela", "accent": "Colombia", "gender": "female"},
    {"id": "de3042eb048a4d37baf2e61d10183e23", "name": "Julián", "accent": "Colombia", "gender": "male"},
    {"id": "1b4cc0ad245b402ea72800319efe856a", "name": "Camila", "accent": "EE. UU. (latino)", "gender": "female"},
    {"id": "7bf888807be64764b67aacbfc92c4121", "name": "Gabriel", "accent": "EE. UU. (latino)", "gender": "male"},
    {"id": "3f065d660212478a9c697fa965b4d098", "name": "Carmen", "accent": "España", "gender": "female"},
    {"id": "1bd666ea8ada44c789e0fec21cf78f33", "name": "Pablo", "accent": "España", "gender": "male"},
]

_ACCENTS = {"es-mx": "México", "mexican": "México", "es-ar": "Argentina", "argentine": "Argentina",
            "es-co": "Colombia", "colombian": "Colombia", "es-us": "EE. UU. (latino)",
            "es-es": "España", "castilian": "España"}

_lock = threading.Lock()
_cache: Dict[str, Any] = {}


def _accent(tags: List[str]) -> str:
    for t in tags or []:
        a = _ACCENTS.get(str(t).lower())
        if a:
            return a
    return "Neutro"


def fish_voices(lang: str = "es") -> List[Dict[str, str]]:
    """Voces oficiales de Fish Audio en `lang` (id, nombre, acento, género)."""
    lang = (lang or "es")[:2].lower()
    with _lock:
        hit = _cache.get(lang)
        if hit and time.time() - hit[0] < FISH_TTL:
            return hit[1]
    try:
        import httpx
        r = httpx.get(FISH_LIST_URL, params={"page_size": 100, "author_id": FISH_OFFICIAL_AUTHOR,
                                             "language": lang, "sort_by": "task_count"}, timeout=15)
        r.raise_for_status()
        out = []
        for m in r.json().get("items") or []:
            if m.get("type") != "tts" or m.get("state") != "trained" or (m.get("author") or {}).get("_id") != FISH_OFFICIAL_AUTHOR:
                continue
            if lang not in (m.get("languages") or []):
                continue
            tags = [str(t).lower() for t in (m.get("tags") or [])]
            gender = "female" if "female" in tags else ("male" if "male" in tags else "")
            out.append({"id": m["_id"], "name": str(m.get("title") or "").strip(), "accent": _accent(tags), "gender": gender})
        if out:
            with _lock:
                _cache[lang] = (time.time(), out)
            return out
    except Exception as e:  # noqa: BLE001
        logger.info("Voces de Fish Audio: uso la lista de respaldo (%s)", str(e)[:120])
    return FALLBACK_FISH_VOICES if lang == "es" else []


# ── Voces clonadas ───────────────────────────────────────────────────────────

MAX_BYTES = 15 * 1024 * 1024          # lo que acepta OpenRouter por referencia
MIN_SECONDS, MAX_SECONDS = 5, 90
_ID_RE = re.compile(r"^[0-9a-f]{32}$")


class CloneError(Exception):
    pass


def _root() -> str:
    from src.constants import DATA_DIR
    d = os.path.join(DATA_DIR, "tts_voices")
    os.makedirs(d, exist_ok=True)
    return d


def _meta_path(cid: str) -> str:
    return os.path.join(_root(), cid, "voz.json")


def _load(cid: str) -> Optional[Dict[str, Any]]:
    if not _ID_RE.match(cid or ""):
        return None
    try:
        with open(_meta_path(cid), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def list_clones(owner: Optional[str] = None) -> List[Dict[str, Any]]:
    out = []
    for cid in sorted(os.listdir(_root())):
        m = _load(cid)
        if m and (owner is None or m.get("owner") in (owner, None, "")):
            out.append({"id": cid, "name": m.get("name"), "seconds": m.get("seconds"),
                        "created": m.get("created"), "text": (m.get("text") or "")[:200]})
    return out


def _duration(path: str) -> float:
    from faster_whisper.audio import decode_audio
    return len(decode_audio(path, sampling_rate=16000)) / 16000.0


def create_clone(data: bytes, filename: str, name: str, text: str = "", owner: Optional[str] = None,
                 consent: bool = False) -> Dict[str, Any]:
    """Guarda una voz clonada. `text` = lo que se dice en el audio (si falta, se
    transcribe en el PC con Whisper)."""
    if not consent:
        raise CloneError("Confirma que es tu voz o que la persona te dio permiso para clonarla.")
    if not data:
        raise CloneError("El audio está vacío.")
    if len(data) > MAX_BYTES:
        raise CloneError("El audio pesa más de 15 MB. Basta con 10 a 30 segundos.")
    ext = (os.path.splitext(filename or "")[1].lower() or ".wav")
    if ext not in (".wav", ".mp3", ".m4a", ".ogg", ".opus", ".webm", ".flac", ".aac"):
        raise CloneError("Formato no admitido. Usa WAV, MP3, M4A, OGG, FLAC o WEBM.")
    cid = uuid.uuid4().hex
    folder = os.path.join(_root(), cid)
    os.makedirs(folder, exist_ok=True)
    src = os.path.join(folder, "original" + ext)
    with open(src, "wb") as f:
        f.write(data)
    try:
        secs = _duration(src)
    except Exception:
        _remove(cid)
        raise CloneError("No pude leer el audio. Prueba con otro archivo (WAV o MP3).")
    if secs < MIN_SECONDS or secs > MAX_SECONDS:
        _remove(cid)
        raise CloneError(f"El audio dura {secs:.0f} s; tiene que durar entre {MIN_SECONDS} y {MAX_SECONDS} s "
                         "(lo ideal: 10 a 30 s, hablando claro y sin ruido de fondo).")
    # Siempre se guarda una copia WAV 16 kHz mono (la acepta cualquier modelo).
    ref = os.path.join(folder, "referencia.wav")
    try:
        import io
        import wave
        import numpy as np
        from faster_whisper.audio import decode_audio
        a = decode_audio(src, sampling_rate=16000)
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(16000)
            w.writeframes((np.clip(a, -1, 1) * 32767).astype(np.int16).tobytes())
        with open(ref, "wb") as f:
            f.write(buf.getvalue())
    except Exception as e:  # noqa: BLE001
        _remove(cid)
        raise CloneError(f"No pude preparar el audio: {type(e).__name__}")
    text = (text or "").strip()
    if not text:
        try:
            from services.stt import whisper_local as wl
            text = (wl.transcribe(ref, language=None, timestamps=False, timeout=300, wait=600).get("text") or "").strip()
        except Exception as e:  # noqa: BLE001
            logger.info("Voz clonada sin transcripción (%s)", e)
    meta = {"name": (name or "Mi voz").strip()[:60], "text": text[:10000], "seconds": round(secs, 1),
            "created": time.strftime("%Y-%m-%d %H:%M"), "owner": owner or "", "consent": True}
    with open(_meta_path(cid), "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=1)
    return {"id": cid, **{k: meta[k] for k in ("name", "seconds", "created", "text")}}


def _remove(cid: str) -> None:
    import shutil
    if _ID_RE.match(cid or ""):
        shutil.rmtree(os.path.join(_root(), cid), ignore_errors=True)


def delete_clone(cid: str, owner: Optional[str] = None) -> bool:
    m = _load(cid)
    if not m or (owner and m.get("owner") not in (owner, None, "")):
        return False
    _remove(cid)
    return True


def references(cid: str) -> Optional[List[Dict[str, Any]]]:
    """`input_references` de OpenRouter para la voz clonada `cid`."""
    m = _load(cid)
    path = os.path.join(_root(), cid, "referencia.wav") if m else ""
    if not m or not os.path.isfile(path):
        return None
    with open(path, "rb") as f:
        b64 = base64.b64encode(f.read()).decode("ascii")
    refs: List[Dict[str, Any]] = [{"type": "input_audio", "input_audio": {"data": "data:audio/wav;base64," + b64}}]
    if m.get("text"):
        refs.append({"type": "text", "text": m["text"]})
    return refs
