"""RUFFS: Google Drive — buscar, leer, descargar y subir archivos.

Usa la misma conexión «Conectar con Google» (src/google_oauth.py) que Gmail y
Calendar: quien ya la tiene solo pulsa «Añadir Google Drive» para dar el
permiso nuevo. La herramienta del agente es ``google_drive`` (JSON):

  {"action": "search",   "query": "presupuesto 2026", "limit": 15}
  {"action": "read",     "file": "<id o enlace de Drive>"}
  {"action": "download", "file": "<id o enlace>", "format": "docx|xlsx|pptx|pdf"}
  {"action": "upload",   "file": "last | /api/generated-file/<id> | ruta", "folder": "RUFFS", "convert": false}

Lo que se descarga queda en el chat con sus botones Abrir/Descargar; lo que se
lee vuelve como texto. También detecta Google Drive para escritorio (la
carpeta «Mi unidad» sincronizada en el equipo), la opción sin configurar nada.
"""
from __future__ import annotations

import json
import logging
import mimetypes
import os
import re
import string
import sys
import time
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

API = "https://www.googleapis.com/drive/v3"
UPLOAD_API = "https://www.googleapis.com/upload/drive/v3/files"
FOLDER_MIME = "application/vnd.google-apps.folder"
MAX_DOWNLOAD = 60 * 1024 * 1024
MAX_UPLOAD = 200 * 1024 * 1024
MAX_TEXT = 20_000
_FILE_FIELDS = "id,name,mimeType,modifiedTime,size,webViewLink,parents,owners(displayName)"

# Documentos de Google → formato al leer (texto) y al descargar (archivo)
_GOOGLE_READ = {
    "application/vnd.google-apps.document": ("text/plain", "txt"),
    "application/vnd.google-apps.spreadsheet": ("text/csv", "csv"),
    "application/vnd.google-apps.presentation": ("text/plain", "txt"),
}
_EXPORT = {
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "pdf": "application/pdf",
    "txt": "text/plain",
    "csv": "text/csv",
    "png": "image/png",
}
_GOOGLE_DEFAULT_EXPORT = {
    "application/vnd.google-apps.document": "docx",
    "application/vnd.google-apps.spreadsheet": "xlsx",
    "application/vnd.google-apps.presentation": "pptx",
    "application/vnd.google-apps.drawing": "png",
}
# Al subir con convert=true: Office → formato de Google
_CONVERT_TO = {
    "docx": "application/vnd.google-apps.document",
    "doc": "application/vnd.google-apps.document",
    "txt": "application/vnd.google-apps.document",
    "md": "application/vnd.google-apps.document",
    "xlsx": "application/vnd.google-apps.spreadsheet",
    "xls": "application/vnd.google-apps.spreadsheet",
    "csv": "application/vnd.google-apps.spreadsheet",
    "pptx": "application/vnd.google-apps.presentation",
}
_KIND_LABEL = {
    FOLDER_MIME: "carpeta",
    "application/vnd.google-apps.document": "Documento de Google",
    "application/vnd.google-apps.spreadsheet": "Hoja de cálculo de Google",
    "application/vnd.google-apps.presentation": "Presentación de Google",
    "application/vnd.google-apps.form": "Formulario de Google",
    "application/pdf": "PDF",
}
_ID_IN_URL = re.compile(r"(?:/d/|/folders/|[?&]id=)([A-Za-z0-9_-]{10,})")
_BARE_ID = re.compile(r"^[A-Za-z0-9_-]{20,}$")


class DriveError(Exception):
    pass


# ─── Google Drive para escritorio (sin configurar nada) ─────────────────────

_MY_DRIVE_NAMES = ("Mi unidad", "My Drive", "Meine Ablage", "Mon Drive", "Il mio Drive", "O meu disco", "Meu Drive")


def desktop_folder() -> str:
    """La carpeta «Mi unidad» de Google Drive para escritorio, o ""."""
    cands: List[str] = []
    home = os.path.expanduser("~")
    if sys.platform == "win32":
        for letter in string.ascii_uppercase[3:]:  # D: … Z:
            root = f"{letter}:\\"
            for n in _MY_DRIVE_NAMES:
                cands.append(os.path.join(root, n))
        cands.append(os.path.join(home, "Google Drive"))
    elif sys.platform == "darwin":
        cs = os.path.join(home, "Library", "CloudStorage")
        try:
            for d in sorted(os.listdir(cs)):
                if d.startswith("GoogleDrive"):
                    for n in _MY_DRIVE_NAMES:
                        cands.append(os.path.join(cs, d, n))
        except OSError:
            pass
        cands.append(os.path.join(home, "Google Drive"))
    else:
        cands += [os.path.join(home, "GoogleDrive"), os.path.join(home, "Google Drive")]
    for c in cands:
        try:
            if os.path.isdir(c):
                return c
        except OSError:
            continue
    return ""


# ─── API ────────────────────────────────────────────────────────────────────

def has_scope(owner: Optional[str]) -> bool:
    from src import google_oauth
    t = google_oauth.load_tokens(owner) or {}
    return google_oauth.SCOPE_DRIVE in (t.get("scope") or "").split()


def _friendly(status: int, text: str) -> str:
    from src import google_oauth
    low = (text or "").lower()
    if status == 403 and ("accessnotconfigured" in low or "service_disabled" in low or "has not been used" in low):
        url = google_oauth.enable_apis_url()
        return ("Falta un paso: activa «Google Drive API» en tu proyecto de Google Cloud (un clic en «Habilitar»): "
                f"{url} — y vuelve a intentarlo en un minuto.")
    if status == 403 and ("insufficient" in low or "scope" in low):
        return ("RUFFS todavía no tiene permiso para Google Drive. En Ajustes → Integraciones → Google, "
                "pulsa «Añadir Google Drive» y acepta el permiso.")
    if status == 404:
        return "No encontré ese archivo en Google Drive (o la cuenta conectada no tiene acceso)."
    if status == 401:
        return "Google rechazó el acceso de RUFFS. Vuelve a conectar Google en Ajustes → Integraciones."
    try:
        msg = json.loads(text).get("error", {}).get("message", "")
    except Exception:
        msg = ""
    return f"Google Drive respondió HTTP {status}" + (f": {msg[:200]}" if msg else "")


def _request(owner: Optional[str], method: str, url: str, **kw):
    """Petición autenticada (renueva el token una vez si Google lo rechaza)."""
    import httpx
    from src import google_oauth
    if not has_scope(owner):
        st = google_oauth.status(owner)
        if not st.get("connected"):
            raise DriveError("Google Drive no está conectado. Conéctalo en Ajustes → Integraciones → Google "
                             "(o instala Google Drive para escritorio y usa su carpeta «Mi unidad»).")
        raise DriveError("RUFFS todavía no tiene permiso para Google Drive. En Ajustes → Integraciones → Google, "
                         "pulsa «Añadir Google Drive».")
    try:
        token = google_oauth.get_access_token(owner)
    except google_oauth.GoogleAuthError as e:
        raise DriveError(str(e))
    timeout = kw.pop("timeout", 60.0)
    for attempt in (0, 1):
        headers = dict(kw.pop("headers", {}) or {})
        headers["Authorization"] = f"Bearer {token}"
        with httpx.Client(timeout=timeout, follow_redirects=True) as h:
            r = h.request(method, url, headers=headers, **kw)
        if r.status_code == 401 and attempt == 0:
            t = google_oauth.load_tokens(owner) or {}
            t["expires_at"] = 0
            google_oauth._save_tokens(owner, t)
            try:
                token = google_oauth.get_access_token(owner)
            except google_oauth.GoogleAuthError as e:
                raise DriveError(str(e))
            kw["headers"] = {k: v for k, v in headers.items() if k != "Authorization"}
            continue
        if r.status_code >= 400:
            raise DriveError(_friendly(r.status_code, r.text))
        return r
    raise DriveError("Google Drive no respondió")


def check(owner: Optional[str]) -> Dict[str, Any]:
    """¿Funciona Drive con esta cuenta? (permiso + API activada)."""
    try:
        r = _request(owner, "GET", f"{API}/about", params={"fields": "user(emailAddress),storageQuota"}, timeout=15.0)
        d = r.json()
        return {"ok": True, "email": (d.get("user") or {}).get("emailAddress", "")}
    except DriveError as e:
        return {"ok": False, "error": str(e)}


def file_id_from(ref: str) -> str:
    ref = str(ref or "").strip()
    m = _ID_IN_URL.search(ref)
    if m:
        return m.group(1)
    if _BARE_ID.match(ref):
        return ref
    return ""


def _q_escape(s: str) -> str:
    return s.replace("\\", "\\\\").replace("'", "\\'")


def _size_label(n: Any) -> str:
    try:
        n = int(n)
    except (TypeError, ValueError):
        return ""
    if n < 1024:
        return f"{n} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.0f} KB"
    return f"{n / 1024 / 1024:.1f} MB"


def _describe(f: Dict[str, Any]) -> str:
    kind = _KIND_LABEL.get(f.get("mimeType", ""), "")
    if not kind:
        ext = os.path.splitext(f.get("name", ""))[1].lstrip(".").upper()
        kind = ext or f.get("mimeType", "archivo")
    bits = [kind]
    if f.get("size"):
        bits.append(_size_label(f["size"]))
    if f.get("modifiedTime"):
        bits.append("modificado " + f["modifiedTime"][:10])
    return f"- {f.get('name')} ({', '.join(bits)}) — id: {f.get('id')} — {f.get('webViewLink', '')}"


def search(owner: Optional[str], query: str = "", limit: int = 15, folder: str = "") -> List[Dict[str, Any]]:
    limit = max(1, min(int(limit or 15), 50))
    clauses = ["trashed = false"]
    full_text = False
    query = (query or "").strip()
    if query and "'" in query and re.search(r"\scontains\s|=|\sin\sparents|mimeType", query):
        clauses.append(f"({query})")  # ya viene como consulta de Drive
    elif query:
        q = _q_escape(query)
        clauses.append(f"(name contains '{q}' or fullText contains '{q}')")
        full_text = True
    if folder:
        fid = file_id_from(folder) or _find_folder(owner, folder)
        if not fid:
            raise DriveError(f"No encontré la carpeta «{folder}» en tu Drive.")
        clauses.append(f"'{fid}' in parents")
    params = {
        "q": " and ".join(clauses), "pageSize": limit, "fields": f"files({_FILE_FIELDS})",
        "supportsAllDrives": "true", "includeItemsFromAllDrives": "true", "spaces": "drive",
    }
    if not full_text:  # Drive no ordena las búsquedas de texto completo
        params["orderBy"] = "folder,modifiedTime desc"
    r = _request(owner, "GET", f"{API}/files", params=params)
    return r.json().get("files", [])


def _find_folder(owner: Optional[str], name: str) -> str:
    q = f"mimeType = '{FOLDER_MIME}' and trashed = false and name = '{_q_escape(name)}'"
    r = _request(owner, "GET", f"{API}/files", params={"q": q, "pageSize": 1, "fields": "files(id)",
                                                       "supportsAllDrives": "true", "includeItemsFromAllDrives": "true"})
    files = r.json().get("files", [])
    return files[0]["id"] if files else ""


def _ensure_folder(owner: Optional[str], name: str) -> str:
    fid = file_id_from(name) or _find_folder(owner, name)
    if fid:
        return fid
    r = _request(owner, "POST", f"{API}/files", params={"fields": "id", "supportsAllDrives": "true"},
                 json={"name": name, "mimeType": FOLDER_MIME})
    return r.json()["id"]


def metadata(owner: Optional[str], file_id: str) -> Dict[str, Any]:
    r = _request(owner, "GET", f"{API}/files/{file_id}", params={"fields": _FILE_FIELDS, "supportsAllDrives": "true"})
    return r.json()


def fetch(owner: Optional[str], meta: Dict[str, Any], fmt: str = "") -> Tuple[bytes, str]:
    """(bytes, nombre de archivo) — los documentos de Google se exportan."""
    mime = meta.get("mimeType", "")
    name = meta.get("name") or "archivo"
    if mime == FOLDER_MIME:
        raise DriveError("Eso es una carpeta: usa action «search» con «folder» para ver lo que tiene.")
    if mime.startswith("application/vnd.google-apps."):
        ext = (fmt or _GOOGLE_DEFAULT_EXPORT.get(mime, "pdf")).lower()
        if ext not in _EXPORT:
            raise DriveError(f"Formato no válido: {ext} (usa docx, xlsx, pptx, pdf, txt o csv)")
        r = _request(owner, "GET", f"{API}/files/{meta['id']}/export", params={"mimeType": _EXPORT[ext]}, timeout=120.0)
        data = r.content
        if not name.lower().endswith("." + ext):
            name = f"{name}.{ext}"
    else:
        size = int(meta.get("size") or 0)
        if size > MAX_DOWNLOAD:
            raise DriveError(f"El archivo pesa {_size_label(size)}; el máximo para traerlo a RUFFS es {_size_label(MAX_DOWNLOAD)}.")
        r = _request(owner, "GET", f"{API}/files/{meta['id']}", params={"alt": "media", "supportsAllDrives": "true"},
                     timeout=180.0)
        data = r.content
    if len(data) > MAX_DOWNLOAD:
        raise DriveError(f"El archivo supera {_size_label(MAX_DOWNLOAD)}.")
    return data, name


def _text_of(path: str, name: str) -> str:
    """Texto de un archivo descargado (PDF, Office o texto)."""
    from src import document_processor as dp
    ext = os.path.splitext(name)[1].lower()
    try:
        if ext == ".pdf":
            return dp._process_pdf(path)
        if ext in (".docx", ".xlsx", ".pptx", ".epub", ".doc", ".xls", ".ppt"):
            return dp._process_office_document(path, name)
        if dp._is_text_file(path):
            with open(path, encoding="utf-8", errors="replace") as f:
                return f.read(MAX_TEXT + 1)
    except Exception as e:  # noqa: BLE001
        logger.warning("google_drive: no pude extraer texto de %s: %s", name, e)
    return ""


def _save(owner: Optional[str], name: str, data: bytes) -> Tuple[str, str, str]:
    """Lo guarda en los archivos de la persona → (id, ruta, nombre)."""
    from src import office_files as of
    base, ext = os.path.splitext(name)
    ext = ext.lstrip(".").lower() or "bin"
    fname = of.safe_filename(base, ext) if ext in ("xlsx", "csv", "docx", "doc", "pdf", "png") else \
        (re.sub(r'[\\/:*?"<>|\x00-\x1f]', "", name).strip(" .")[:90] or f"archivo.{ext}")
    fid, path = of.save_file(owner, fname, data)
    return fid, path, fname


def _resolve_local(owner: Optional[str], ref: str) -> Tuple[str, str]:
    """(ruta, nombre) del archivo a subir: «last», un archivo creado en RUFFS o una ruta."""
    from src import office_files as of
    ref = str(ref or "").strip()
    if not ref:
        raise DriveError("Falta «file»: qué archivo subir (last, /api/generated-file/<id> o una ruta).")
    if ref.lower() in ("last", "ultimo", "último"):
        d = of._owner_dir(owner)
        best = None
        for entry in os.listdir(d):
            if "__" not in entry or entry.endswith((".tmp", ".json")):
                continue
            p = os.path.join(d, entry)
            try:
                m = os.path.getmtime(p)
            except OSError:
                continue
            if best is None or m > best[0]:
                best = (m, p, entry.split("__", 1)[1])
        if not best:
            raise DriveError("No hay archivos creados en RUFFS todavía.")
        return best[1], best[2]
    m = re.search(r"/api/generated-file/([0-9a-f]{32})", ref) or re.fullmatch(r"([0-9a-f]{32})", ref)
    if m:
        found = of.find_file(owner, m.group(1))
        if not found:
            raise DriveError("No encontré ese archivo de RUFFS.")
        return found
    from src.tool_execution import _resolve_tool_path, _is_sensitive_path
    try:
        path = _resolve_tool_path(ref)
    except ValueError:
        path = os.path.realpath(os.path.expanduser(ref))
        from src import user_folders
        roots = [os.path.normcase(os.path.realpath(p)) for p in user_folders.folders().values()]
        inside = any(os.path.normcase(path) == r or os.path.normcase(path).startswith(r + os.sep) for r in roots)
        if not inside or _is_sensitive_path(path):
            raise DriveError("Solo puedo subir archivos de RUFFS, de los adjuntos o de tus carpetas personales "
                             "(Escritorio, Documentos, Descargas, Imágenes).")
    if not os.path.isfile(path):
        raise DriveError(f"No existe el archivo: {ref}")
    name = os.path.basename(path)
    if "__" in name and re.match(r"^[0-9a-f]{32}__", name):
        name = name.split("__", 1)[1]
    return path, name


def upload(owner: Optional[str], ref: str, folder: str = "", convert: bool = False, name: str = "") -> Dict[str, Any]:
    path, fname = _resolve_local(owner, ref)
    size = os.path.getsize(path)
    if size > MAX_UPLOAD:
        raise DriveError(f"El archivo pesa {_size_label(size)}; el máximo es {_size_label(MAX_UPLOAD)}.")
    fname = (name or fname).strip() or fname
    mime = mimetypes.guess_type(fname)[0] or "application/octet-stream"
    meta: Dict[str, Any] = {"name": fname}
    ext = os.path.splitext(fname)[1].lstrip(".").lower()
    if convert and ext in _CONVERT_TO:
        meta["mimeType"] = _CONVERT_TO[ext]
        meta["name"] = os.path.splitext(fname)[0]
    if folder:
        meta["parents"] = [_ensure_folder(owner, folder)]
    r = _request(owner, "POST", UPLOAD_API,
                 params={"uploadType": "resumable", "supportsAllDrives": "true", "fields": "id,name,webViewLink"},
                 headers={"X-Upload-Content-Type": mime, "X-Upload-Content-Length": str(size),
                          "Content-Type": "application/json; charset=UTF-8"},
                 content=json.dumps(meta).encode("utf-8"))
    session_url = r.headers.get("Location")
    if not session_url:
        raise DriveError("Google Drive no abrió la subida.")
    with open(path, "rb") as f:
        data = f.read()
    r2 = _request(owner, "PUT", session_url, headers={"Content-Type": mime}, content=data, timeout=600.0)
    return r2.json()


# ─── Herramienta del agente ─────────────────────────────────────────────────

def _args(content: str) -> Dict[str, Any]:
    content = (content or "").strip()
    if not content:
        return {"action": "search"}
    try:
        d = json.loads(content)
        if isinstance(d, dict):
            return d
    except ValueError:
        pass
    # Formato de líneas: «search\npresupuesto»
    lines = [l.strip() for l in content.splitlines() if l.strip()]
    act = lines[0].lower() if lines else "search"
    rest = lines[1] if len(lines) > 1 else ""
    if act in ("search", "list", "buscar"):
        return {"action": "search", "query": rest}
    if act in ("read", "download", "upload"):
        return {"action": act, "file": rest, "folder": lines[2] if len(lines) > 2 else ""}
    return {"action": "search", "query": content}


def tool_google_drive(content: str, owner: Optional[str] = None, session_id: Optional[str] = None) -> Dict[str, Any]:
    a = _args(content)
    action = str(a.get("action") or "search").lower().strip()
    try:
        if action in ("search", "list", "buscar", "listar"):
            files = search(owner, str(a.get("query") or ""), int(a.get("limit") or 15), str(a.get("folder") or ""))
            if not files:
                return {"output": "No encontré archivos en Google Drive con esa búsqueda.", "exit_code": 0}
            lines = "\n".join(_describe(f) for f in files)
            return {"output": f"Archivos en Google Drive ({len(files)}):\n{lines}\n\n"
                              "Para ver el contenido usa action «read» con el id; para traer el archivo, «download».",
                    "exit_code": 0}

        if action in ("read", "leer", "download", "descargar"):
            fid = file_id_from(a.get("file") or a.get("id") or a.get("url") or "")
            if not fid:
                q = str(a.get("file") or a.get("name") or "").strip()
                if not q:
                    raise DriveError("Falta «file»: el id o el enlace del archivo (búscalo antes con action «search»).")
                hits = [f for f in search(owner, q, 5) if f.get("mimeType") != FOLDER_MIME]
                if not hits:
                    raise DriveError(f"No encontré «{q}» en tu Drive.")
                fid = hits[0]["id"]
            meta = metadata(owner, fid)
            mime = meta.get("mimeType", "")
            if action in ("read", "leer"):
                if mime in _GOOGLE_READ:
                    exp, _ = _GOOGLE_READ[mime]
                    r = _request(owner, "GET", f"{API}/files/{fid}/export", params={"mimeType": exp}, timeout=120.0)
                    text = r.content.decode("utf-8", errors="replace")
                    path = ""
                else:
                    data, name = fetch(owner, meta)
                    _, path, _ = _save(owner, name, data)
                    text = _text_of(path, name)
                cut = len(text) > MAX_TEXT
                text = text[:MAX_TEXT]
                head = f"Contenido de «{meta.get('name')}» ({meta.get('webViewLink', '')}):"
                tail = ("\n[… recortado: el archivo es más largo. Descárgalo con action «download» para trabajarlo completo.]"
                        if cut else "")
                extra = f"\n(Copia local para procesarlo con python: {path})" if path else ""
                if not text.strip():
                    text = "[No tiene texto legible: es una imagen, audio o un archivo binario.]"
                return {"output": f"{head}\n{text}{tail}{extra}", "exit_code": 0}

            data, name = fetch(owner, meta, str(a.get("format") or ""))
            fid_local, path, fname = _save(owner, name, data)
            from src import office_files as of
            url = of.file_url(fid_local)
            ext = os.path.splitext(fname)[1].lstrip(".").lower()
            return {"output": f"Descargué «{fname}» ({_size_label(len(data))}) desde Google Drive. Ya aparece en el chat "
                              f"con sus botones Abrir/Descargar: [{fname}]({url})\nRuta local para procesarlo: {path}",
                    "exit_code": 0, "file_url": url, "file_name": fname, "file_kind": ext, "file_size": len(data),
                    "file_open": False}

        if action in ("upload", "subir", "save", "guardar"):
            info = upload(owner, str(a.get("file") or a.get("path") or "last"), str(a.get("folder") or ""),
                          bool(a.get("convert")), str(a.get("name") or ""))
            where = f" en la carpeta «{a.get('folder')}»" if a.get("folder") else ""
            return {"output": f"Subí «{info.get('name')}» a Google Drive{where}: {info.get('webViewLink', '')}",
                    "exit_code": 0}

        return {"error": f"Acción no válida: {action}. Usa search, read, download o upload.", "exit_code": 1}
    except DriveError as e:
        return {"error": str(e), "exit_code": 1}
    except Exception as e:  # noqa: BLE001
        logger.exception("google_drive")
        return {"error": f"Google Drive falló: {e}", "exit_code": 1}
