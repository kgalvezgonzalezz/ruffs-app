"""RUFFS: tarjeta de descarga para todo archivo que cree el agente.

create_spreadsheet, create_word_document y create_poster ya devuelven su
archivo. Aquí se suman los que el agente crea por su cuenta: con write_file o
con un script de python / bash (p. ej. un .pptx con python-pptx, un .csv, un
.zip o una imagen). Se copian a data/generated_files/<dueño>/ y el chat muestra
la misma tarjeta con «Abrir» y «Descargar»; en la app de Android, Descargar lo
guarda en el teléfono aunque el archivo esté en el PC.

Solo se recogen entregables recién creados o cambiados, en la carpeta de
trabajo del agente y en las carpetas del usuario (Escritorio, Documentos,
Descargas, Imágenes). Documentos, imágenes, audio, video y comprimidos cuentan
siempre; texto, datos y código (.txt, .csv, .json, .py…) solo si van a una
carpeta del usuario o si el agente los escribió con write_file a propósito.
"""
from __future__ import annotations

import logging
import os
import re
import threading
import time
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

MAX_BYTES = 60 * 1024 * 1024
MAX_FILES = 5
# Entregables claros: cuentan donde sea que el agente los cree.
FILE_EXT = {
    "xlsx", "xls", "xlsm", "ods", "docx", "doc", "odt", "rtf", "pdf", "pptx", "ppt", "odp",
    "epub", "ics", "vcf", "kml", "gpx",
    "png", "jpg", "jpeg", "gif", "webp", "bmp", "svg", "heic",
    "mp3", "wav", "ogg", "m4a", "flac", "aac", "opus", "mp4", "webm", "mov", "mkv", "avi",
    "zip", "rar", "7z", "tgz", "apk",
}
# Texto y datos: en la carpeta de trabajo del agente suelen ser borradores
# (volcados, notas, estado de RUFFS), así que solo cuentan si van a una
# carpeta del usuario o si el agente los escribió con write_file.
TEXT_EXT = {
    "csv", "tsv", "txt", "md", "html", "htm", "json", "xml",
    "py", "js", "ts", "css", "sql", "sh", "ps1", "bat", "yaml", "yml", "ipynb", "java",
    "c", "cpp", "cs", "go", "rs", "php", "rb", "kt", "swift", "ini", "toml",
}
# Carpetas de RUFFS dentro de data/ con archivos de RUFFS o de otras herramientas.
_SKIP_DIRS = {"generated_files", "generated_images", "uploads", "fastembed_cache", "cache",
              "logs", "backups", "vectors", "chroma", "chromadb", "rag", "tts_cache", "vosk",
              "personal_docs", "mail-attachments", "skills", "computer_use", "deep_research",
              "docx_sources", "empleos", "google_oauth", "__pycache__", "node_modules", ".venv"}
_WROTE_RE = re.compile(r"Wrote \d+ bytes to (.+?)\s*$", re.M)

# (dueño, ruta) → (tamaño, mtime) ya entregados: no repetir la tarjeta si el
# archivo no cambió (el agente suele reescribir y volver a ejecutar).
_seen: Dict[tuple, tuple] = {}
_seen_lock = threading.Lock()


def _ext(path: str) -> str:
    return os.path.splitext(path)[1].lower().lstrip(".")


def _agent_dir() -> str:
    from src.constants import DATA_DIR
    return os.path.realpath(DATA_DIR)


def _user_dirs() -> List[str]:
    try:
        from src.user_folders import folders
        return [os.path.realpath(p) for p in folders().values()]
    except Exception:
        return []


def _wanted(path: str, explicit: bool) -> bool:
    ext = _ext(path)
    if ext in FILE_EXT:
        return True
    if ext in TEXT_EXT:
        if explicit:
            return True
        real = os.path.realpath(path)
        return any(real.startswith(d + os.sep) for d in _user_dirs())
    return False


def _recent_files(since: float) -> List[str]:
    """Archivos cambiados desde *since* en la carpeta de trabajo y las del usuario."""
    found: List[str] = []
    agent = _agent_dir()
    roots = [(agent, 2)] + [(d, 1) for d in _user_dirs()]
    for root, depth in roots:
        if not os.path.isdir(root):
            continue
        stack = [(root, 0)]
        scanned = 0
        while stack and scanned < 3000:
            d, lvl = stack.pop()
            try:
                with os.scandir(d) as it:
                    for e in it:
                        scanned += 1
                        if e.name.startswith((".", "~$")):
                            continue
                        try:
                            if e.is_dir(follow_symlinks=False):
                                if lvl + 1 < depth and e.name not in _SKIP_DIRS:
                                    stack.append((e.path, lvl + 1))
                            elif e.is_file(follow_symlinks=False):
                                st = e.stat()
                                if st.st_mtime >= since - 1 and 0 < st.st_size <= MAX_BYTES:
                                    found.append(e.path)
                        except OSError:
                            continue
            except OSError:
                continue
    return found


def _register(owner: Optional[str], path: str) -> Optional[Dict[str, Any]]:
    from src import office_files as of
    try:
        st = os.stat(path)
    except OSError:
        return None
    if not (0 < st.st_size <= MAX_BYTES):
        return None
    key = (owner or "", os.path.realpath(path).lower())
    sig = (st.st_size, int(st.st_mtime))
    with _seen_lock:
        if _seen.get(key) == sig:
            return None
        _seen[key] = sig
        if len(_seen) > 5000:
            _seen.clear()
    name = os.path.basename(path)
    safe = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "", name).strip(" .")[:120] or "archivo"
    try:
        with open(path, "rb") as f:
            data = f.read()
        fid, _ = of.save_file(owner, safe, data)
    except OSError as e:
        logger.debug("artifacts: no se pudo copiar %s: %s", path, e)
        return None
    return {"file_url": of.file_url(fid), "file_name": safe, "file_kind": _ext(safe) or "bin",
            "file_size": st.st_size, "source_path": path}


def collect(tool: str, content: str, result: Dict[str, Any], started: float,
            owner: Optional[str]) -> List[Dict[str, Any]]:
    """Entregables que creó esta herramienta, ya copiados y con su enlace."""
    if not isinstance(result, dict) or result.get("exit_code") not in (0, None) or result.get("error"):
        return []
    paths: List[str] = []
    explicit = False
    if tool == "write_file":
        explicit = True
        m = _WROTE_RE.search(str(result.get("output") or ""))
        raw = m.group(1) if m else (content or "").split("\n", 1)[0].strip()
        if raw:
            try:
                from src.tool_execution import _resolve_tool_path
                paths = [_resolve_tool_path(raw)]
            except Exception:
                paths = []
    elif tool in ("python", "bash"):
        paths = sorted(_recent_files(started), key=lambda p: os.path.getmtime(p), reverse=True)
    out: List[Dict[str, Any]] = []
    for p in paths:
        if len(out) >= MAX_FILES:
            break
        if os.path.isfile(p) and _wanted(p, explicit):
            item = _register(owner, p)
            if item:
                out.append(item)
    return out


def attach(result: Dict[str, Any], files: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Añade los archivos al resultado: el primero como file_*, el resto en extra_files."""
    if not files:
        return result
    result = dict(result)
    first, rest = files[0], files[1:]
    if not result.get("file_url"):
        for k in ("file_url", "file_name", "file_kind", "file_size"):
            result[k] = first[k]
    else:
        rest = files
    if rest:
        result["extra_files"] = [{k: f[k] for k in ("file_url", "file_name", "file_kind", "file_size")} for f in rest]
    names = ", ".join(f["file_name"] for f in files)
    note = (f"\n[RUFFS: el usuario ya tiene en el chat un botón para abrir y descargar: {names}. "
            "No hace falta darle rutas ni enlaces.]")
    if isinstance(result.get("output"), str):
        result["output"] = result["output"] + note
    return result


def now() -> float:
    return time.time()
