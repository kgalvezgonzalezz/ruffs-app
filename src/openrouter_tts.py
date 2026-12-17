"""RUFFS: voz con tu API key de OpenRouter (POST /api/v1/audio/speech).

OpenRouter ofrece decenas de modelos de voz (ElevenLabs, Gemini, Fish Audio,
MiniMax, OpenAI, Kokoro…) en un endpoint compatible con el de OpenAI. Algunos
son gratis (terminan en «:free»). Este módulo:

* lista los modelos y sus voces (catálogo público, guardado 6 h);
* encuentra tu endpoint de OpenRouter (la key no sale de aquí ni se registra);
* pide el audio en el formato que el modelo acepta (mp3 > wav > pcm) y
  convierte PCM crudo a WAV para que el navegador lo pueda reproducir.
"""

from __future__ import annotations

import io
import re
import logging
import threading
import time
import wave
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

CATALOG_URL = "https://openrouter.ai/api/v1/audio/speech/models"
CATALOG_TTL = 6 * 3600
PCM_RATE = 24000           # PCM de 16 bits mono a 24 kHz (lo que entregan estos modelos)
# Recomendado sin costo y con buen español; se usa si no se eligió modelo.
DEFAULT_MODEL = "fish-audio/s3-pro:free"

_lock = threading.Lock()
_catalog: Tuple[float, List[Dict[str, Any]]] = (0.0, [])


def _speech_params(model: dict) -> dict:
    for out in model.get("output_modalities") or []:
        if isinstance(out, dict) and out.get("type") == "speech":
            return out.get("supported_parameters") or {}
    return {}


def _simplify(m: dict) -> Optional[Dict[str, Any]]:
    mid = str(m.get("id") or "")
    if not mid:
        return None
    params = _speech_params(m)
    voice = params.get("voice") or {}
    fmt = params.get("response_format") or {}
    speed = params.get("speed") or {}
    formats = [f for f in (fmt.get("values") or []) if isinstance(f, str)]
    return {
        "id": mid,
        "name": str(m.get("name") or mid),
        "free": mid.endswith(":free"),
        "voices": [v for v in (voice.get("values") or []) if isinstance(v, str)],
        "voice_required": voice.get("type") == "enum",
        "formats": formats or ["mp3"],
        "speed": bool(speed),
        "clone": any(isinstance(i, dict) and i.get("type") == "audio" for i in (m.get("input_modalities") or [])),
        "description": str(m.get("description") or "")[:240],
    }


def catalog(force: bool = False) -> List[Dict[str, Any]]:
    """Modelos de voz de OpenRouter (los gratis primero)."""
    global _catalog
    with _lock:
        ts, items = _catalog
        if items and not force and time.time() - ts < CATALOG_TTL:
            return items
    try:
        import httpx
        r = httpx.get(CATALOG_URL, timeout=15)
        r.raise_for_status()
        data = r.json()
        raw = data.get("data", data) if isinstance(data, dict) else data
        items = [x for x in (_simplify(m) for m in raw if isinstance(m, dict)) if x]
        items.sort(key=lambda x: (not x["free"], x["name"].lower()))
        with _lock:
            _catalog = (time.time(), items)
        return items
    except Exception as e:  # noqa: BLE001
        logger.warning("OpenRouter TTS: no se pudo leer el catálogo (%s)", str(e)[:160])
        return _catalog[1]


def model_info(model_id: str) -> Optional[Dict[str, Any]]:
    for m in catalog():
        if m["id"] == model_id:
            return m
    return None


def find_endpoint(owner: Optional[str] = None) -> Optional[Tuple[str, str]]:
    """(base_url, api_key) de tu endpoint de OpenRouter activo, o None."""
    try:
        from core.database import SessionLocal, ModelEndpoint
        db = SessionLocal()
        try:
            q = db.query(ModelEndpoint).filter(ModelEndpoint.is_enabled == True)  # noqa: E712
            if owner:
                try:
                    from src.auth_helpers import owner_filter
                    q = owner_filter(q, ModelEndpoint, owner)
                except Exception:
                    pass
            for ep in q.all():
                if "openrouter.ai" in (ep.base_url or "") and ep.api_key:
                    return "https://openrouter.ai/api/v1", ep.api_key
        finally:
            db.close()
    except Exception as e:  # noqa: BLE001
        logger.debug("OpenRouter TTS: sin endpoint (%s)", e)
    return None


def available(owner: Optional[str] = None) -> bool:
    return find_endpoint(owner) is not None


def pcm_to_wav(pcm: bytes, rate: int = PCM_RATE) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm[: len(pcm) - (len(pcm) % 2)])
    return buf.getvalue()


def _pick_format(info: Optional[dict]) -> str:
    formats = (info or {}).get("formats") or ["mp3"]
    for f in ("mp3", "wav", "pcm"):
        if f in formats:
            return f
    return formats[0]


def is_fish(model_id: str) -> bool:
    return (model_id or "").startswith("fish-audio/")


class OpenRouterTTSError(Exception):
    pass


def synthesize(text: str, model: str = "", voice: str = "", speed: float = 1.0,
               owner: Optional[str] = None, timeout: float = 60) -> bytes:
    """Audio (mp3 o wav) de `text`. Lanza OpenRouterTTSError con un motivo claro."""
    ep = find_endpoint(owner)
    if not ep:
        raise OpenRouterTTSError("No hay un endpoint de OpenRouter con API key en este RUFFS.")
    base, key = ep
    model = (model or "").strip() or DEFAULT_MODEL
    info = model_info(model)
    fmt = _pick_format(info)
    payload: Dict[str, Any] = {"model": model, "input": text, "response_format": fmt}
    voices = (info or {}).get("voices") or []
    if is_fish(model):
        # RUFFS: sin voz, Fish Audio puede usar una distinta en cada lectura.
        # Siempre una fija: la clonada («clone:<id>»), un id de Fish Audio o la
        # oficial por defecto.
        from src import voice_clones as VC
        if voice.startswith("clone:"):
            refs = VC.references(voice[6:])
            if refs:
                payload["input_references"] = refs
            else:
                payload["voice"] = VC.DEFAULT_FISH_VOICE
        else:
            payload["voice"] = voice if re.fullmatch(r"[0-9a-f]{32}", voice or "") else VC.DEFAULT_FISH_VOICE
    elif voice and (not voices or voice in voices):
        payload["voice"] = voice
    elif voices:
        payload["voice"] = voices[0]          # el modelo exige una voz de su lista
    if (info is None or info.get("speed")) and speed and abs(float(speed) - 1.0) > 0.01:
        payload["speed"] = float(speed)
    import httpx
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json",
               "HTTP-Referer": "https://github.com/kgalvezgonzalezz/ruffs-app", "X-Title": "RUFFS"}
    try:
        r = httpx.post(base + "/audio/speech", json=payload, headers=headers, timeout=timeout)
    except httpx.HTTPError as e:
        raise OpenRouterTTSError(f"No se pudo conectar con OpenRouter: {type(e).__name__}") from e
    if r.status_code >= 400:
        detail = ""
        try:
            j = r.json()
            detail = (j.get("error") or {}).get("message") if isinstance(j.get("error"), dict) else j.get("error") or j.get("detail")
        except Exception:
            detail = r.text[:200]
        raise OpenRouterTTSError(f"OpenRouter respondió {r.status_code}: {str(detail or '')[:240]}")
    data = r.content
    if not data:
        raise OpenRouterTTSError("OpenRouter no devolvió audio.")
    ctype = (r.headers.get("content-type") or "").lower()
    if fmt == "pcm" or "pcm" in ctype or "l16" in ctype:
        if not data[:4] == b"RIFF":
            rate = PCM_RATE
            for part in ctype.split(";"):
                part = part.strip()
                if part.startswith("rate="):
                    try:
                        rate = int(part[5:])
                    except ValueError:
                        pass
            data = pcm_to_wav(data, rate)
    return data
