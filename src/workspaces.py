"""RUFFS: espacios de trabajo por proyecto («Universidad», «Trabajo», «Personal»…).

Cada persona tiene sus espacios (``data/workspaces.json``). Los chats y los
documentos guardan a qué espacio pertenecen (columna ``workspace``) y las
memorias llevan la clave ``workspace``. Lo que no tiene espacio es «general».

* El navegador manda el espacio elegido en la cabecera ``X-Ruffs-Workspace``:
  lo nuevo que creas (chat, documento, memoria) queda en ese espacio, y las
  listas de documentos y memorias muestran ese espacio + lo general.
* El agente usa el espacio del CHAT en que está: recuerda solo las memorias
  generales y las de ese espacio, y lo que guarda queda ahí. Así no se mezclan
  los apuntes de la universidad con los del trabajo.
"""
from __future__ import annotations

import json
import os
import re
import threading
import uuid
from typing import Any, Dict, List, Optional

HEADER = "x-ruffs-workspace"
MAX_WORKSPACES = 30
COLORS = ["#6366f1", "#10b981", "#f59e0b", "#ef4444", "#06b6d4", "#a855f7", "#84cc16", "#ec4899"]
_lock = threading.Lock()
_ID_RE = re.compile(r"^[a-z0-9]{8,32}$")


def _path() -> str:
    from src.constants import DATA_DIR
    return os.path.join(DATA_DIR, "workspaces.json")


def _load() -> Dict[str, List[Dict[str, Any]]]:
    try:
        with open(_path(), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(data: Dict[str, Any]) -> None:
    tmp = _path() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, _path())


def _key(owner: Optional[str]) -> str:
    return owner or "_local"


def list_workspaces(owner: Optional[str]) -> List[Dict[str, Any]]:
    return list(_load().get(_key(owner), []))


def get(owner: Optional[str], ws_id: Optional[str]) -> Optional[Dict[str, Any]]:
    if not ws_id:
        return None
    return next((w for w in list_workspaces(owner) if w.get("id") == ws_id), None)


def _clean_name(name: str) -> str:
    name = re.sub(r"\s+", " ", str(name or "")).strip()[:40]
    if not name:
        raise ValueError("Ponle un nombre al espacio")
    return name


def create(owner: Optional[str], name: str, color: str = "") -> Dict[str, Any]:
    name = _clean_name(name)
    with _lock:
        data = _load()
        items = data.setdefault(_key(owner), [])
        if len(items) >= MAX_WORKSPACES:
            raise ValueError(f"Máximo {MAX_WORKSPACES} espacios")
        if any(w["name"].lower() == name.lower() for w in items):
            raise ValueError(f"Ya existe el espacio «{name}»")
        ws = {"id": uuid.uuid4().hex[:12], "name": name,
              "color": color if re.fullmatch(r"#[0-9a-fA-F]{6}", color or "") else COLORS[len(items) % len(COLORS)]}
        items.append(ws)
        _save(data)
        return ws


def update(owner: Optional[str], ws_id: str, name: Optional[str] = None, color: Optional[str] = None) -> Dict[str, Any]:
    with _lock:
        data = _load()
        items = data.get(_key(owner), [])
        ws = next((w for w in items if w.get("id") == ws_id), None)
        if not ws:
            raise LookupError("No existe ese espacio")
        if name is not None:
            new = _clean_name(name)
            if any(w["name"].lower() == new.lower() and w["id"] != ws_id for w in items):
                raise ValueError(f"Ya existe el espacio «{new}»")
            ws["name"] = new
        if color and re.fullmatch(r"#[0-9a-fA-F]{6}", color):
            ws["color"] = color
        _save(data)
        return ws


def delete(owner: Optional[str], ws_id: str) -> int:
    """Borra el espacio; sus chats, documentos y memorias pasan a «general»."""
    with _lock:
        data = _load()
        items = data.get(_key(owner), [])
        if not any(w.get("id") == ws_id for w in items):
            raise LookupError("No existe ese espacio")
        data[_key(owner)] = [w for w in items if w.get("id") != ws_id]
        _save(data)
    moved = 0
    from core.database import Document, Session, SessionLocal
    db = SessionLocal()
    try:
        for model in (Session, Document):
            q = db.query(model).filter(model.workspace == ws_id)
            if owner:
                q = q.filter(model.owner == owner)
            moved += q.update({model.workspace: None}, synchronize_session=False)
        db.commit()
    finally:
        db.close()
    try:
        from src.ai_interaction import get_session_manager
        for s in (get_session_manager().sessions or {}).values():
            if getattr(s, "workspace", None) == ws_id:
                s.workspace = None
    except Exception:
        pass
    unassign_memories(owner, ws_id)
    return moved


def unassign_memories(owner: Optional[str], ws_id: str) -> None:
    try:
        from src import ai_interaction
        mm = ai_interaction._memory_manager
    except Exception:
        mm = None
    if mm is None:
        return
    entries = mm.load_all()
    changed = False
    for e in entries:
        if e.get("workspace") == ws_id and (not owner or e.get("owner") in (None, owner)):
            e.pop("workspace", None)
            changed = True
    if changed:
        mm.save(entries)


def from_request(request, owner: Optional[str]) -> Optional[str]:
    """El espacio elegido en el navegador (solo si existe y es de esa persona)."""
    try:
        ws_id = (request.headers.get(HEADER) or "").strip()
    except Exception:
        return None
    if not ws_id or not _ID_RE.match(ws_id):
        return None
    return ws_id if get(owner, ws_id) else None


def of_session(session_id: Optional[str]) -> Optional[str]:
    if not session_id:
        return None
    try:
        from src.ai_interaction import get_session_manager
        s = get_session_manager().sessions.get(session_id)
        if s is not None:
            return getattr(s, "workspace", None)
    except Exception:
        pass
    try:
        from core.database import Session, SessionLocal
        db = SessionLocal()
        try:
            row = db.query(Session.workspace).filter(Session.id == session_id).first()
            return row[0] if row else None
        finally:
            db.close()
    except Exception:
        return None


def visible(entry: Dict[str, Any], ws_id: Optional[str]) -> bool:
    """¿Se ve esta memoria en el espacio ``ws_id``? (las generales, siempre)."""
    ew = entry.get("workspace") if isinstance(entry, dict) else None
    return not ew or ew == ws_id


def filter_memories(entries: List[Dict[str, Any]], ws_id: Optional[str]) -> List[Dict[str, Any]]:
    return [e for e in entries or [] if visible(e, ws_id)]
