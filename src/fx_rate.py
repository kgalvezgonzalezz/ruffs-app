"""RUFFS: valor del dólar en pesos chilenos para mostrar el gasto de los chats.

Fuente principal: mindicador.cl (dólar observado del Banco Central de Chile).
Respaldo: open.er-api.com. Se guarda 6 horas en memoria y en data/fx_cache.json;
sin internet se usa el último valor conocido o uno aproximado. No se envía ningún
dato de la persona: solo se pide el valor del día.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time

logger = logging.getLogger(__name__)

FALLBACK_USD_CLP = 950.0
_TTL = 6 * 3600
_lock = threading.Lock()
_mem: dict = {}


def _cache_path() -> str:
    try:
        from src.constants import DATA_DIR  # type: ignore
        base = DATA_DIR
    except Exception:
        base = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
    return os.path.join(base, "fx_cache.json")


def _read_disk() -> dict:
    try:
        with open(_cache_path(), encoding="utf-8") as f:
            d = json.load(f)
        if float(d.get("usd_clp", 0)) > 0:
            return d
    except Exception:
        pass
    return {}


def _write_disk(d: dict) -> None:
    try:
        os.makedirs(os.path.dirname(_cache_path()), exist_ok=True)
        with open(_cache_path(), "w", encoding="utf-8") as f:
            json.dump(d, f)
    except Exception:
        pass


def _fetch() -> tuple[float, str]:
    import httpx
    try:
        r = httpx.get("https://mindicador.cl/api/dolar", timeout=8)
        v = float(r.json()["serie"][0]["valor"])
        if 300 < v < 3000:
            return v, "mindicador.cl (dólar observado)"
    except Exception as e:
        logger.info("[fx] mindicador.cl no respondió: %s", type(e).__name__)
    r = httpx.get("https://open.er-api.com/v6/latest/USD", timeout=6)
    v = float(r.json()["rates"]["CLP"])
    if 300 < v < 3000:
        return v, "open.er-api.com"
    raise ValueError("valor fuera de rango")


def usd_clp() -> dict:
    """{"usd_clp": float, "source": str, "updated": epoch, "estimated": bool}"""
    now = time.time()
    with _lock:
        if _mem and now - _mem.get("updated", 0) < _TTL:
            return dict(_mem)
        disk = _read_disk()
        if disk and now - float(disk.get("updated", 0)) < _TTL:
            _mem.clear(); _mem.update(disk)
            return dict(_mem)
    try:
        v, src = _fetch()
        d = {"usd_clp": round(v, 2), "source": src, "updated": now, "estimated": False}
        _write_disk(d)
    except Exception as e:
        logger.info("[fx] sin valor nuevo del dólar (%s); uso el último conocido", type(e).__name__)
        d = _read_disk() or {"usd_clp": FALLBACK_USD_CLP, "source": "aproximado", "updated": 0, "estimated": True}
        d = dict(d, updated=now - _TTL + 900)   # reintentar en 15 minutos
    with _lock:
        _mem.clear(); _mem.update(d)
    return dict(d)
