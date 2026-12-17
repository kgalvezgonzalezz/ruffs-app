"""Ajustes iniciales de RUFFS al arrancar.

- Precarga de OpenRouter desde el archivo .env: RUFFS está pensado para
  trabajar con claves de API. Si ``.env`` define ``OPENROUTER_API_KEY`` y todavía
  no hay ningún endpoint de OpenRouter, se crea uno al arrancar (la clave se
  guarda cifrada, igual que desde Ajustes) y, si no hay modelo por defecto, se
  usa ``RUFFS_DEFAULT_MODEL``. Nunca sobrescribe un endpoint existente ni un
  modelo por defecto ya elegido.
- Voz gratuita (una sola vez): ver ``enable_free_voice_once``.
"""

from __future__ import annotations

import logging
import os
import uuid

logger = logging.getLogger(__name__)

OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
DEFAULT_MODEL = "deepseek/deepseek-v4-flash"


def seed_openrouter_endpoint() -> str | None:
    """Crea el endpoint de OpenRouter si hace falta. Devuelve su id o None."""
    key = (os.environ.get("OPENROUTER_API_KEY") or "").strip()
    if not key:
        return None
    from core.database import ModelEndpoint, SessionLocal

    db = SessionLocal()
    try:
        existing = db.query(ModelEndpoint).filter(ModelEndpoint.base_url.like("%openrouter.ai%")).first()
        if existing:
            return existing.id
        ep_id = str(uuid.uuid4())[:8]
        db.add(ModelEndpoint(
            id=ep_id,
            name="OpenRouter",
            base_url=OPENROUTER_BASE_URL,
            api_key=key,
            is_enabled=True,
            model_type="llm",
            endpoint_kind="api",
            supports_tools=True,
            owner=None,  # compartido: visible para todos los usuarios de esta instalación
        ))
        db.commit()
        logger.info("RUFFS: endpoint de OpenRouter creado desde OPENROUTER_API_KEY")
    finally:
        db.close()

    try:
        from src.settings import load_settings, save_settings
        settings = dict(load_settings())
        if not settings.get("default_model"):
            settings["default_endpoint_id"] = ep_id
            settings["default_model"] = (os.environ.get("RUFFS_DEFAULT_MODEL") or DEFAULT_MODEL).strip()
            save_settings(settings)
            logger.info(f"RUFFS: modelo por defecto → {settings['default_model']} (OpenRouter)")
    except Exception as e:  # el endpoint ya está creado; esto es solo comodidad
        logger.warning(f"RUFFS: no se pudo fijar el modelo por defecto: {e}")
    return ep_id


VOICE_DEFAULTS_MARKER = "ruffs_free_voice_v1"


def enable_free_voice_once() -> bool:
    """Activa la voz gratuita del dispositivo una sola vez en instalaciones viejas.

    Desde la 1.1.8 el dictado (STT) y la lectura en voz alta (TTS) usan por
    defecto el proveedor "browser": la voz del teléfono o del navegador, gratis
    y sin instalar nada. Las instalaciones anteriores guardaron "disabled" en
    data/settings.json (se guardan todos los valores), así que el cambio de
    valores por defecto no les llegaría.

    Solo se toca lo que sigue en "disabled" (nunca se eligió proveedor); quien
    usa Whisper local, Kokoro, Edge, ElevenLabs o una API se queda como está.
    Deja una marca para no repetirlo: si alguien lo apaga después, sigue apagado.
    Devuelve True si cambió algo.
    """
    from src.settings import load_settings, save_settings

    settings = dict(load_settings())
    if settings.get(VOICE_DEFAULTS_MARKER):
        return False
    changed = []
    if (settings.get("stt_provider") or "disabled") == "disabled":
        settings["stt_enabled"] = True
        settings["stt_provider"] = "browser"
        changed.append("dictado")
    if (settings.get("tts_provider") or "disabled") == "disabled":
        settings["tts_enabled"] = True
        settings["tts_provider"] = "browser"
        changed.append("lectura en voz alta")
    settings[VOICE_DEFAULTS_MARKER] = True
    save_settings(settings)
    if changed:
        logger.info("RUFFS: voz gratuita del dispositivo activada (%s)", ", ".join(changed))
    return bool(changed)


NATURAL_VOICE_MARKER = "ruffs_natural_voice_v1"
NATURAL_VOICE = "es-CL-CatalinaNeural"


def natural_voice_once() -> bool:
    """Voz natural de Microsoft (Edge) una sola vez para quien usa la del dispositivo.

    La voz del dispositivo (Windows, Android) suena robótica. Las voces
    neuronales de Edge son gratis y sin key. Solo se cambia a quien tiene
    «browser» SIN haber elegido una voz concreta del dispositivo; quien eligió
    otra cosa se queda como está. Si después vuelve a la del dispositivo, se
    respeta (queda la marca). Si Edge no está instalado, no se toca nada.
    Devuelve True si cambió algo."""
    from src.settings import load_settings, save_settings

    settings = dict(load_settings())
    if settings.get(NATURAL_VOICE_MARKER):
        return False
    try:
        import edge_tts  # noqa: F401
    except Exception:
        return False          # sin el paquete: se intenta en el próximo arranque
    changed = False
    if settings.get("tts_provider") == "browser" and (settings.get("tts_voice") or "") in ("", "alloy"):
        settings["tts_provider"] = "edge_tts"
        settings["tts_voice"] = NATURAL_VOICE
        changed = True
    settings[NATURAL_VOICE_MARKER] = True
    save_settings(settings)
    if changed:
        logger.info("RUFFS: voz natural de Microsoft activada (%s)", NATURAL_VOICE)
    return changed


WHISPER_AUTO_MARKER = "ruffs_whisper_auto_v1"


def whisper_auto_model_once() -> bool:
    """Whisper local en «Automático» una sola vez en instalaciones viejas.

    settings.json guarda todos los valores, así que las instalaciones anteriores
    tienen stt_model = "base" (el valor por defecto de antes) aunque nadie lo
    eligiera. Se pasa a "auto" (small o base según el equipo), salvo si la
    persona usa el proveedor «Local (Whisper)»: ahí «base» pudo ser su elección.
    Devuelve True si cambió algo."""
    from src.settings import load_settings, save_settings

    settings = dict(load_settings())
    if settings.get(WHISPER_AUTO_MARKER):
        return False
    changed = False
    if (settings.get("stt_model") or "base") == "base" and settings.get("stt_provider") != "local":
        settings["stt_model"] = "auto"
        changed = True
    settings[WHISPER_AUTO_MARKER] = True
    save_settings(settings)
    return changed
