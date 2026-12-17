# routes/tts_routes.py
"""
TTS API routes — multi-provider (local Kokoro, API endpoint, browser).
"""

from typing import Optional
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel
import logging

logger = logging.getLogger(__name__)

class TTSRequest(BaseModel):
    text: str
    format: str = "audio"  # "audio" or "base64"
    provider: Optional[str] = None  # Override: use this provider instead of settings
    voice: Optional[str] = None     # Override: use this voice
    speed: Optional[float] = None   # Override: use this speed

def setup_tts_routes(tts_service):
    """Setup TTS routes with the provided TTS service"""
    router = APIRouter(prefix="/api/tts", tags=["tts"])

    # ── RUFFS: voces fijas y clonadas para Fish Audio (OpenRouter) ──────────
    @router.get("/fish-voices")
    async def fish_voices(request: Request, lang: str = "es"):
        """Voces oficiales de Fish Audio (no clonan a nadie)."""
        from src.auth_helpers import require_user
        import asyncio as _aio
        from src import voice_clones as VC
        require_user(request)
        return {"voices": await _aio.to_thread(VC.fish_voices, lang), "default": VC.DEFAULT_FISH_VOICE}

    @router.get("/clones")
    async def list_voice_clones(request: Request):
        from src.auth_helpers import require_user
        from src import voice_clones as VC
        owner = require_user(request)
        return {"clones": VC.list_clones(owner or None)}

    @router.post("/clones")
    async def create_voice_clone(request: Request):
        """Clona una voz a partir de un audio de 10–30 s (multipart: file, name,
        text opcional, consent=true). Solo tu voz o la de alguien que te dio permiso."""
        from src.auth_helpers import require_user
        import asyncio as _aio
        from src import voice_clones as VC
        owner = require_user(request)
        form = await request.form()
        up = form.get("file")
        if up is None or not hasattr(up, "read"):
            raise HTTPException(400, "Falta el audio")
        data = await up.read()
        try:
            return await _aio.to_thread(
                VC.create_clone, data, getattr(up, "filename", "") or "", str(form.get("name") or ""),
                str(form.get("text") or ""), owner or None, str(form.get("consent") or "").lower() in ("1", "true", "on", "si", "sí"))
        except VC.CloneError as e:
            raise HTTPException(400, str(e))

    @router.delete("/clones/{cid}")
    async def delete_voice_clone(request: Request, cid: str):
        from src.auth_helpers import require_user
        from src import voice_clones as VC
        owner = require_user(request)
        if not VC.delete_clone(cid, owner or None):
            raise HTTPException(404, "No existe esa voz")
        try:
            tts_service.clear_cache()
        except Exception:
            pass
        return {"ok": True}

    @router.post("/progress")
    async def progress_line(request: Request):
        """RUFFS (modo conversación): una frase corta de avance mientras RUFFS
        trabaja en un pedido hecho por voz. Solo se escucha; no se guarda."""
        from src.auth_helpers import require_user
        from src.spoken_summary import progress_line as _pl
        owner = require_user(request)
        try:
            body = await request.json()
        except Exception:
            body = {}
        return await _pl(str(body.get("request") or ""), str(body.get("kind") or "inicio"),
                         body.get("steps") or [], body.get("said") or [],
                         float(body.get("elapsed") or 0), owner=owner or None)

    @router.post("/spoken")
    async def spoken_text(request: Request):
        """RUFFS: texto para LEER en voz alta una respuesta (resumen hablado si
        trae tablas/código/listas o es larga). Solo para el audio: no se guarda
        en el chat ni se muestra."""
        from src.auth_helpers import require_user
        from src.spoken_summary import spoken_version
        owner = require_user(request)
        try:
            body = await request.json()
        except Exception:
            body = {}
        mode = body.get("mode") or "smart"
        if mode not in ("smart", "summary", "full"):
            mode = "smart"
        return await spoken_version(str(body.get("text") or ""), mode=mode, owner=owner or None)

    @router.get("/stats")
    async def get_tts_stats():
        """Get TTS service statistics"""
        try:
            stats = tts_service.get_stats()
            # Inject user-level settings into stats
            try:
                from src.settings import load_settings
                settings = load_settings()
                stats["auto_play"] = settings.get("tts_auto_play", False)
                stats["auto_play_mode"] = settings.get("tts_auto_play_mode", "smart")
                stats["wake_word"] = settings.get("tts_wake_word", "RUFFS")
                stats["wake_word_enabled"] = settings.get("tts_wake_word_enabled", False)
                stats["conversation_mode"] = settings.get("tts_conversation_mode", True)
            except Exception:
                stats["auto_play"] = False
                stats["wake_word"] = "RUFFS"
                stats["wake_word_enabled"] = False
            return stats
        except Exception as e:
            logger.error(f"Failed to get TTS stats: {e}")
            raise HTTPException(status_code=500, detail=str(e))

    @router.post("/synthesize")
    async def synthesize_speech(request: TTSRequest):
        """Synthesize speech from text"""
        try:
            # If provider override is given, bypass the global available check
            override_provider = request.provider
            if not override_provider and not tts_service.available:
                raise HTTPException(
                    status_code=503,
                    detail={"message": "TTS service not available"}
                )
            
            # RUFFS: en un hilo — la síntesis tarda 1–3 s (o más con una API) y
            # en el hilo principal dejaba a todo RUFFS esperando; además así la
            # frase siguiente se prepara mientras suena la actual.
            import asyncio as _aio
            if request.format == "base64":
                audio_b64 = await _aio.to_thread(tts_service.synthesize_to_base64, request.text, provider=override_provider, voice=request.voice, speed=request.speed)
                if not audio_b64:
                    raise HTTPException(
                        status_code=500,
                        detail={"message": "Synthesis failed"}
                    )
                return {"audio": audio_b64}
            
            else:  # audio format
                tts_service.last_error = ""
                audio_data = await _aio.to_thread(
                    tts_service.synthesize,
                    request.text,
                    provider=override_provider,
                    voice=request.voice,
                    speed=request.speed
                )
                if not audio_data:
                    raise HTTPException(
                        status_code=502,
                        detail={"message": tts_service.last_error or "No se pudo generar la voz"}
                    )
                
                # Detect format from magic bytes (MP3: ID3 tag or sync word ff e0+)
                is_mp3 = audio_data[:3] == b'ID3' or (len(audio_data) >= 2 and audio_data[0] == 0xff and (audio_data[1] & 0xe0) == 0xe0)
                mime = "audio/mpeg" if is_mp3 else "audio/wav"
                return Response(
                    content=audio_data,
                    media_type=mime,
                    headers={
                        "Content-Disposition": "inline; filename=speech.mp3" if "mpeg" in mime else "inline; filename=speech.wav"
                    }
                )
        
        except HTTPException:
            raise
        except Exception as e:
            logger.error(f"Synthesis error: {e}", exc_info=True)
            raise HTTPException(
                status_code=500,
                detail={"message": f"Synthesis failed: {str(e)}"}
            )

    @router.post("/clear-cache")
    async def clear_tts_cache():
        """Clear TTS cache"""
        try:
            tts_service.clear_cache()
            return {"success": True, "message": "Cache cleared"}
        except Exception as e:
            logger.error(f"Failed to clear cache: {e}")
            raise HTTPException(status_code=500, detail=str(e))

    @router.get("/voices")
    async def list_voices(provider: str = None):
        """List available voices for a TTS provider"""
        try:
            if provider == "edge_tts":
                voices = tts_service.list_edge_voices()
                return {"provider": "edge_tts", "voices": voices}
            elif provider == "elevenlabs":
                voices = tts_service.list_elevenlabs_voices()
                return {"provider": "elevenlabs", "voices": voices}
            elif provider == "openrouter":
                from src import openrouter_tts
                import asyncio as _aio
                models = await _aio.to_thread(openrouter_tts.catalog)
                return {"provider": "openrouter", "models": models,
                        "default_model": openrouter_tts.DEFAULT_MODEL,
                        "configured": await _aio.to_thread(openrouter_tts.available)}
            else:
                # Return all providers
                result = {"edge_tts": tts_service.list_edge_voices()}
                if tts_service.elevenlabs_available:
                    result["elevenlabs"] = tts_service.list_elevenlabs_voices()
                return {"voices": result}
        except Exception as e:
            logger.error(f"Failed to list voices: {e}")
            raise HTTPException(status_code=500, detail=str(e))

    @router.post("/settings/toggle")
    async def toggle_tts_setting(setting: str, value: bool):
        """Toggle a TTS boolean setting (auto_play, wake_word_enabled)"""
        try:
            from src.settings import load_settings, save_settings
            settings = load_settings()
            key_map = {"auto_play": "tts_auto_play", "wake_word_enabled": "tts_wake_word_enabled"}
            if setting in key_map:
                settings[key_map[setting]] = value
                save_settings(settings)
                return {"success": True, setting: value}
            raise HTTPException(status_code=400, detail=f"Unknown setting: {setting}")
        except HTTPException:
            raise
        except Exception as e:
            logger.error(f"Failed to toggle TTS setting: {e}")
            raise HTTPException(status_code=500, detail=str(e))

    return router
