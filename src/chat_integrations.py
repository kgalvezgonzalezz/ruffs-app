"""RUFFS: integraciones (servidores MCP) apagadas en un chat en particular.

Se apagan desde el menú «Más herramientas → Integraciones» de la barra del chat.
Solo afectan a ese chat: el resto sigue usando todas las integraciones activas.
Se guarda en data/chat_integrations.json como {id_del_chat: [id_servidor, …]}.
"""
from __future__ import annotations

import json
import os
import threading

_lock = threading.Lock()
_cache: dict | None = None


def _path() -> str:
    try:
        from src.constants import DATA_DIR
        base = DATA_DIR
    except Exception:
        base = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
    return os.path.join(base, "chat_integrations.json")


def _load() -> dict:
    global _cache
    if _cache is None:
        try:
            with open(_path(), encoding="utf-8") as f:
                data = json.load(f)
            _cache = {str(k): [str(x) for x in v] for k, v in data.items() if isinstance(v, list)}
        except Exception:
            _cache = {}
    return _cache


def disabled_servers(session_id: str | None) -> set:
    """Servidores MCP apagados en este chat."""
    if not session_id:
        return set()
    with _lock:
        return set(_load().get(str(session_id), []))


def set_enabled(session_id: str, server_id: str, enabled: bool) -> set:
    """Enciende o apaga un servidor en este chat. Devuelve los apagados."""
    with _lock:
        data = _load()
        off = set(data.get(str(session_id), []))
        if enabled:
            off.discard(str(server_id))
        else:
            off.add(str(server_id))
        if off:
            data[str(session_id)] = sorted(off)
        else:
            data.pop(str(session_id), None)
        try:
            os.makedirs(os.path.dirname(_path()), exist_ok=True)
            tmp = _path() + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=1)
            os.replace(tmp, _path())
        except Exception:
            pass
        return set(off)
