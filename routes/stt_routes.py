# routes/stt_routes.py
"""STT API routes — multi-provider (local Whisper, API endpoint, browser)."""

from fastapi import APIRouter, HTTPException, UploadFile, File, Request
import asyncio
import logging

from src.upload_limits import read_upload_limited

logger = logging.getLogger(__name__)

STT_MAX_AUDIO_BYTES = 25 * 1024 * 1024


def setup_stt_routes(stt_service):
    """Setup STT routes with the provided STT service"""
    router = APIRouter(prefix="/api/stt", tags=["stt"])

    @router.get("/stats")
    async def get_stt_stats():
        """Get STT service statistics"""
        try:
            return stt_service.get_stats()
        except Exception as e:
            logger.error(f"Failed to get STT stats: {e}")
            raise HTTPException(status_code=500, detail=str(e))

    @router.post("/transcribe")
    async def transcribe_audio(file: UploadFile = File(...)):
        """Transcribe uploaded audio file to text"""
        try:
            if not stt_service.available:
                raise HTTPException(
                    status_code=503,
                    detail={"message": "STT service not available or set to browser mode"}
                )

            audio_bytes = await read_upload_limited(file, STT_MAX_AUDIO_BYTES, "Audio file")
            if not audio_bytes:
                raise HTTPException(status_code=400, detail={"message": "Empty audio file"})

            # RUFFS: Whisper local aún sin modelo → mensaje claro (se descarga solo).
            if stt_service._load_settings().get("stt_provider") == "local":
                from services.stt import whisper_local as wl
                st = await asyncio.to_thread(wl.status)
                if not st["ready"]:
                    try:
                        wl.start_download()
                    except Exception:
                        pass
                    pct = round(((wl.download_state(st["model"]) or {}).get("progress") or 0) * 100)
                    raise HTTPException(status_code=503, detail={
                        "message": f"Whisper se está preparando: descargando el modelo «{st['model']}» "
                                   f"({st['size_mb']} MB, {pct} %). Prueba de nuevo en un momento."})

            # En un hilo: transcribir no debe frenar el resto de RUFFS.
            text = await asyncio.to_thread(stt_service.transcribe, audio_bytes)
            if text is None:
                raise HTTPException(
                    status_code=500,
                    detail={"message": "Transcription failed"}
                )

            return {"text": text}

        except HTTPException:
            raise
        except Exception as e:
            logger.error(f"Transcription error: {e}", exc_info=True)
            raise HTTPException(
                status_code=500,
                detail={"message": f"Transcription failed: {str(e)}"}
            )

    # ── RUFFS: Whisper local (estado, descarga del modelo) ──

    @router.get("/whisper/status")
    async def whisper_status(request: Request):
        from src.auth_helpers import require_user
        require_user(request)
        from services.stt import whisper_local as wl
        return await asyncio.to_thread(wl.status)

    @router.post("/whisper/download")
    async def whisper_download(request: Request):
        from src.auth_helpers import require_user
        require_user(request)
        from services.stt import whisper_local as wl
        try:
            body = await request.json()
        except Exception:
            body = {}
        try:
            return await asyncio.to_thread(wl.start_download, (body or {}).get("model") or "")
        except wl.WhisperError as e:
            msg = "El motor Whisper no está instalado en este RUFFS." if str(e) == "engine_missing" else str(e)
            raise HTTPException(status_code=400, detail={"message": msg})

    return router
