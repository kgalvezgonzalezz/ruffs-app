"""RUFFS: herramienta ``transcribe_audio`` — pasar a texto audios y videos
(notas de voz de WhatsApp, reuniones, clases, entrevistas, videos) gratis y en
el propio PC, con Whisper local (services/stt/whisper_local.py: proceso aparte,
prioridad baja y CPU limitada).

El archivo puede ser un adjunto del chat («last» = el último audio o video
adjuntado), un archivo creado por RUFFS o una ruta de tus carpetas personales.
La transcripción completa se guarda además como .txt (con botón Abrir/Descargar
en el chat) cuando es larga o se pide con tiempos.
"""

from __future__ import annotations

import json
import os
import re
import time
from typing import Any, Dict, Optional, Tuple

MEDIA_EXTS = {
    "mp3", "wav", "m4a", "ogg", "oga", "opus", "webm", "flac", "aac", "wma", "amr", "aiff", "aif",
    "mp4", "m4v", "mov", "mkv", "avi", "3gp", "mpeg", "mpg", "wmv", "ts",
}
MAX_OUTPUT_CHARS = 20_000
SAVE_OVER_CHARS = 1_500
MAX_BYTES = 2 * 1024 ** 3


class TranscribeError(Exception):
    pass


def _ext(name: str) -> str:
    return name.rsplit(".", 1)[-1].lower() if "." in (name or "") else ""


def _is_media(name: str, mime: str = "") -> bool:
    mime = (mime or "").lower()
    return _ext(name) in MEDIA_EXTS or mime.startswith(("audio/", "video/"))


def _upload(ref: str, owner: Optional[str]) -> Optional[Dict[str, Any]]:
    try:
        from src.constants import UPLOAD_DIR
        from src.upload_handler import UploadHandler
        return UploadHandler(os.path.dirname(os.path.abspath(UPLOAD_DIR)), UPLOAD_DIR).resolve_upload(ref, owner=owner)
    except Exception:
        return None


def _last_media_in_session(session_id: Optional[str], owner: Optional[str]) -> Optional[Tuple[str, str]]:
    if not session_id:
        return None
    try:
        from src.ai_interaction import get_session_manager
        sess = get_session_manager().get_session(session_id)
    except Exception:
        return None
    for msg in reversed(getattr(sess, "history", None) or []):
        meta = getattr(msg, "metadata", None) or (msg.get("metadata") if isinstance(msg, dict) else None) or {}
        for a in reversed(meta.get("attachments") or []):
            if not _is_media(str(a.get("name") or ""), str(a.get("mime") or "")):
                continue
            info = _upload(str(a.get("id") or ""), owner)
            if info and info.get("path"):
                return info["path"], str(a.get("name") or info.get("name") or os.path.basename(info["path"]))
    return None


def resolve(ref: str, owner: Optional[str], session_id: Optional[str] = None) -> Tuple[str, str]:
    """(ruta, nombre) del audio o video a transcribir."""
    ref = str(ref or "").strip().strip('"')
    if not ref or ref.lower() in ("last", "ultimo", "último", "latest", "adjunto"):
        found = _last_media_in_session(session_id, owner)
        if not found:
            raise TranscribeError("No hay ningún audio o video adjunto en este chat. Pide a la persona que lo "
                                  "adjunte, o indica su ruta.")
        return found
    m = re.search(r"/api/generated-file/([0-9a-f]{32})", ref) or re.fullmatch(r"([0-9a-f]{32})", ref)
    if m:
        from src import office_files as of
        found = of.find_file(owner, m.group(1))
        if found:
            return found
    info = _upload(ref, owner)
    if info and info.get("path"):
        return info["path"], str(info.get("original_name") or info.get("name") or os.path.basename(info["path"]))
    from src.tool_execution import _resolve_tool_path, _is_sensitive_path
    try:
        path = _resolve_tool_path(ref)
    except ValueError:
        path = os.path.realpath(os.path.expanduser(ref))
        from src import user_folders
        roots = [os.path.normcase(os.path.realpath(p)) for p in user_folders.folders().values()]
        inside = any(os.path.normcase(path) == r or os.path.normcase(path).startswith(r + os.sep) for r in roots)
        if not inside or _is_sensitive_path(path):
            raise TranscribeError("Solo puedo transcribir adjuntos del chat, archivos de RUFFS o archivos de tus "
                                  "carpetas personales (Escritorio, Documentos, Descargas, Imágenes, Google Drive).")
    if not os.path.isfile(path):
        raise TranscribeError(f"No existe el archivo: {ref}")
    return path, os.path.basename(path)


def _args(content: str) -> Dict[str, Any]:
    content = (content or "").strip()
    if not content:
        return {"file": "last"}
    try:
        d = json.loads(content)
        if isinstance(d, dict):
            return d
    except ValueError:
        pass
    lines = [l.strip() for l in content.splitlines() if l.strip()]
    out: Dict[str, Any] = {"file": lines[0] if lines else "last"}
    for l in lines[1:]:
        low = l.lower()
        if low in ("timestamps", "tiempos", "con tiempos"):
            out["timestamps"] = True
        elif re.fullmatch(r"[a-z]{2}", low):
            out["language"] = low
    return out


def _clock(sec: float) -> str:
    sec = int(sec or 0)
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h:d}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def _wait_model(wl, timeout: float = 900) -> None:
    """Si falta el modelo, se descarga (una sola vez) y se espera."""
    model = wl.config()["model"]
    if wl.model_ready(model):
        return
    wl.start_download(model)
    t0 = time.time()
    while time.time() - t0 < timeout:
        st = wl.download_state(model)
        if st.get("status") == "ready":
            return
        if st.get("status") == "error":
            raise TranscribeError(st.get("error") or "No se pudo descargar el modelo de Whisper.")
        time.sleep(1.5)
    raise TranscribeError("El modelo de Whisper aún se está descargando. Prueba de nuevo en unos minutos.")


def tool_transcribe_audio(content: str, owner: Optional[str] = None,
                          session_id: Optional[str] = None) -> Dict[str, Any]:
    from services.stt import whisper_local as wl
    a = _args(content)
    try:
        if not wl.engine_available():
            raise TranscribeError("El motor de transcripción local (Whisper) no está instalado en este RUFFS. "
                                  "Se instala con la actualización de RUFFS.")
        path, name = resolve(str(a.get("file") or a.get("path") or a.get("id") or "last"), owner, session_id)
        if not _is_media(name) and not _is_media(path):
            raise TranscribeError(f"«{name}» no parece un audio o video.")
        if os.path.getsize(path) > MAX_BYTES:
            raise TranscribeError("El archivo pesa más de 2 GB.")
        _wait_model(wl)
        stamps = bool(a.get("timestamps"))
        lang = str(a.get("language") or "").strip().lower()[:2] or None
        out = wl.transcribe(path, language=lang, timestamps=stamps, timeout=wl.MAX_FILE_SECONDS, wait=3600)
    except (TranscribeError, wl.WhisperError) as e:
        msg = str(e)
        if msg == "model_missing":
            msg = "Falta el modelo de Whisper (se está descargando)."
        return {"error": msg, "exit_code": 1}
    except Exception as e:  # noqa: BLE001
        return {"error": f"No se pudo transcribir: {type(e).__name__}: {str(e)[:300]}", "exit_code": 1}

    text = (out.get("text") or "").strip()
    if not text:
        return {"output": f"«{name}»: no se escuchó voz en el audio ({_clock(out.get('duration'))}).",
                "exit_code": 0}
    if stamps and out.get("segments"):
        body = "\n".join(f"[{_clock(s['start'])}] {s['text']}" for s in out["segments"])
    else:
        body = text
    head = (f"Transcripción de «{name}» — {_clock(out.get('duration'))} de audio, idioma «{out.get('language')}», "
            f"Whisper {out.get('model')} en este PC ({out.get('seconds')} s, {out.get('threads')} hilos).")
    result: Dict[str, Any] = {"exit_code": 0}
    if stamps or len(body) > SAVE_OVER_CHARS or a.get("save"):
        from src import office_files as of
        base = os.path.splitext(name)[0][:70] or "audio"
        fname = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "", f"Transcripción - {base}.txt").strip(" .")
        fid, fpath = of.save_file(owner, fname, (head + "\n\n" + body + "\n").encode("utf-8"))
        result.update(file_url=f"/api/generated-file/{fid}", file_name=fname, file_kind="txt",
                      file_size=os.path.getsize(fpath), file_open=False)
        head += f" Guardada completa en «{fname}» (botón en el chat)."
    shown = body if len(body) <= MAX_OUTPUT_CHARS else body[:MAX_OUTPUT_CHARS] + \
        f"\n… (recortado: {len(body)} caracteres en total; el texto completo está en el archivo)"
    result["output"] = head + "\n\n" + shown
    return result
