"""RUFFS: lista de los archivos adjuntos del chat para el agente.

Antes el agente solo veía «[Image attached: foto.jpg (id: …)]» o el texto
extraído de un documento, sin saber dónde estaba el archivo. Cuando quería
usarlo con python (pasar una foto a un Excel, leer todas las filas de una
planilla…) se ponía a buscarlo por el disco, sobre todo con lo que llega desde
el celular. Ahora, en modo agente, recibe la lista de adjuntos de este chat
(el más reciente primero) con su id y su ruta exacta en el equipo.
"""
from __future__ import annotations

import logging
import re
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

MAX_ITEMS = 8


def _kind(name: str, mime: str) -> str:
    mime = (mime or "").lower()
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if mime.startswith("image/") or ext in ("png", "jpg", "jpeg", "webp", "gif", "heic", "bmp"):
        return "image"
    if ext in ("xlsx", "xls", "xlsm", "csv", "ods") or "spreadsheet" in mime or "excel" in mime:
        return "spreadsheet"
    if ext in ("docx", "doc", "odt", "rtf") or "wordprocessing" in mime or "msword" in mime:
        return "Word document"
    if ext == "pdf" or mime == "application/pdf":
        return "PDF"
    if ext in ("pptx", "ppt") or "presentation" in mime:
        return "presentation"
    if mime.startswith("audio/"):
        return "audio"
    if mime.startswith("video/"):
        return "video"
    if mime.startswith("text/"):
        return "text file"
    return "file"


def _size(n: Any) -> str:
    try:
        n = int(n or 0)
    except (TypeError, ValueError):
        return ""
    if n <= 0:
        return ""
    return f"{max(1, round(n / 1024))} KB" if n < 1024 * 1024 else f"{n / 1048576:.1f} MB"


def _clean(s: str, limit: int = 100) -> str:
    return re.sub(r"[\r\n\t\[\]]+", " ", str(s or "")).strip()[:limit]


def collect(sess, upload_handler, owner: Optional[str]) -> List[Dict[str, Any]]:
    """Adjuntos de los mensajes del usuario, el más reciente primero."""
    history = list(getattr(sess, "history", None) or [])
    last_user = next((i for i in range(len(history) - 1, -1, -1)
                      if getattr(history[i], "role", "") == "user"), None)
    out: List[Dict[str, Any]] = []
    seen = set()
    for i in range(len(history) - 1, -1, -1):
        msg = history[i]
        if getattr(msg, "role", "") != "user":
            continue
        for att in reversed((getattr(msg, "metadata", None) or {}).get("attachments") or []):
            aid = (att or {}).get("id")
            if not aid or aid in seen:
                continue
            seen.add(aid)
            info = None
            try:
                info = upload_handler.resolve_upload(aid, owner=owner)
            except Exception:
                info = None
            if not info or not info.get("path"):
                continue
            name = _clean(att.get("name") or info.get("original_name") or info.get("name") or aid)
            out.append({
                "id": aid, "name": name, "path": info["path"],
                "kind": _kind(info.get("name") or name, info.get("mime") or att.get("mime") or ""),
                "size": _size(info.get("size") or att.get("size")),
                "current": i == last_user,
            })
            if len(out) >= MAX_ITEMS:
                return out
    return out


def manifest_message(sess, upload_handler, owner: Optional[str]) -> Optional[Dict[str, str]]:
    """Mensaje de sistema con los adjuntos del chat, o None si no hay."""
    try:
        items = collect(sess, upload_handler, owner)
    except Exception as e:
        logger.debug("attachment manifest: %s", e)
        return None
    if not items:
        return None
    lines = []
    for it in items:
        where = "in the user's latest message" if it["current"] else "earlier in this chat"
        extra = f", {it['size']}" if it["size"] else ""
        lines.append(f"- {it['name']} ({it['kind']}{extra}, {where}) — id: {it['id']} — path: {it['path']}")
    text = (
        "Files the user attached in this chat (newest first). They are already saved on this "
        "computer at these exact paths — use them directly. Never search the disk for them and "
        "never ask the user to send them again.\n"
        + "\n".join(lines)
        + "\nHow to use them: images → you already got them in the message (or use look_at_image / "
        "edit_image with the id); Excel / Word → edit_spreadsheet / edit_word_document with the id, "
        "or read them with python using the path; audio / video → transcribe_audio with the id "
        "(for a song: karaoke video, instrumental or isolated vocals → the karaoke tools with the path; guitar/bass tabs or a "
        "video that teaches how to play it on guitar, bass or piano → the tablaturas tools with the path); "
        "PDFs, text and anything else → python or read_file "
        "with the path. To put an attached image into a document, spreadsheet or poster, use its path."
    )
    return {"role": "system", "content": text}
