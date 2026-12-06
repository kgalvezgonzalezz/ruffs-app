"""RUFFS: diagnóstico con un clic (Ajustes → Diagnóstico).

Reúne en un solo informe qué funciona y qué no, para no tener que adivinar:

* RUFFS: versión, tiempo encendido, Python, sistema.
* Modelos: cada conexión (endpoint) responde o no, cuánto tarda y cuántos
  modelos ofrece; saldo de OpenRouter si hay una conexión con su clave.
* Modelos por defecto: chat, visión, imágenes (configurados o no).
* MCP: qué servidores activados están conectados y con cuántas herramientas.
* Tareas programadas: las que fallaron en los últimos 7 días.
* Disco: espacio libre y lo que ocupan tus archivos subidos y creados.
* Errores recientes: los últimos avisos y errores del registro (en memoria).

Todo corre en paralelo y con tiempos cortos: el informe tarda lo que tarde la
conexión más lenta (máx. ~6 s). Las claves nunca salen en el informe.
"""
from __future__ import annotations

import asyncio
import collections
import logging
import os
import platform
import shutil
import sys
import time
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

import httpx

logger = logging.getLogger(__name__)

_STARTED = time.time()
PROBE_TIMEOUT = 6.0
_SIZE_SCAN_SECONDS = 1.5


# ─── Errores recientes (búfer en memoria, sin escribir nada a disco) ─────────

class _RecentErrors(logging.Handler):
    def __init__(self, size: int = 60):
        super().__init__(level=logging.WARNING)
        self.records: collections.deque = collections.deque(maxlen=size)

    def emit(self, record: logging.LogRecord) -> None:
        try:
            msg = record.getMessage()
        except Exception:
            msg = str(record.msg)
        # sin claves ni tokens largos en el informe
        import re
        msg = re.sub(r"(sk-[A-Za-z0-9_-]{6})[A-Za-z0-9_-]+", r"\1…", msg)
        msg = re.sub(r"(Bearer\s+)\S+", r"\1…", msg)
        self.records.append({
            "time": datetime.fromtimestamp(record.created).strftime("%d/%m %H:%M:%S"),
            "level": record.levelname,
            "where": record.name,
            "message": msg[:400],
        })


_recent = _RecentErrors()


def install_error_buffer() -> None:
    root = logging.getLogger()
    if _recent not in root.handlers:
        root.addHandler(_recent)


install_error_buffer()


# ─── Comprobaciones ──────────────────────────────────────────────────────────

def _item(name: str, status: str, detail: str = "", **extra) -> Dict[str, Any]:
    """status: ok | warn | error | off"""
    return {"name": name, "status": status, "detail": detail, **extra}


def _app_info() -> Dict[str, Any]:
    try:
        from src.constants import BASE_DIR
        with open(os.path.join(BASE_DIR, "VERSION"), encoding="utf-8") as f:
            version = f.read().strip()
    except Exception:
        version = "?"
    up = int(time.time() - _STARTED)
    h, m = divmod(up // 60, 60)
    return {"version": version, "uptime": f"{h} h {m} min" if h else f"{m} min",
            "python": platform.python_version(), "system": f"{platform.system()} {platform.release()}"}


async def _probe_endpoint(client: httpx.AsyncClient, ep) -> Dict[str, Any]:
    base = (ep.base_url or "").rstrip("/")
    headers = {"Authorization": f"Bearer {ep.api_key}"} if ep.api_key else {}
    t0 = time.perf_counter()
    try:
        r = await client.get(base + "/models", headers=headers)
        ms = int((time.perf_counter() - t0) * 1000)
        if r.status_code in (401, 403):
            return _item(ep.name or base, "error", "La clave no es válida o expiró (HTTP %d)" % r.status_code, ms=ms)
        if r.status_code >= 400:
            return _item(ep.name or base, "error", f"Respondió con error HTTP {r.status_code}", ms=ms)
        try:
            n = len((r.json() or {}).get("data") or [])
        except Exception:
            n = 0
        # La lista de modelos de OpenRouter es pública: la clave se prueba aparte
        if "openrouter.ai" in base and ep.api_key:
            k = await client.get("https://openrouter.ai/api/v1/key", headers=headers)
            if k.status_code in (401, 403):
                return _item(ep.name or base, "error", "La clave de OpenRouter no es válida o fue revocada", ms=ms)
        slow = ms > 3000
        return _item(ep.name or base, "warn" if slow else "ok",
                     (f"{n} modelos · " if n else "") + f"{ms} ms" + (" (lento)" if slow else ""), ms=ms)
    except httpx.TimeoutException:
        return _item(ep.name or base, "error", f"No respondió en {int(PROBE_TIMEOUT)} s")
    except Exception as e:
        return _item(ep.name or base, "error", f"No se pudo conectar ({type(e).__name__})")


async def _openrouter_credits(client: httpx.AsyncClient, key: str) -> Optional[Dict[str, Any]]:
    headers = {"Authorization": f"Bearer {key}"}
    try:
        r = await client.get("https://openrouter.ai/api/v1/credits", headers=headers)
        if r.status_code == 200:
            d = (r.json() or {}).get("data") or {}
            total, used = float(d.get("total_credits") or 0), float(d.get("total_usage") or 0)
            left = total - used
            status = "error" if left <= 0.05 else ("warn" if left < 2 else "ok")
            return _item("Saldo de OpenRouter", status, f"US${left:,.2f} disponibles (usado: US${used:,.2f})", left=left)
        r = await client.get("https://openrouter.ai/api/v1/key", headers=headers)
        if r.status_code == 200:
            d = (r.json() or {}).get("data") or {}
            rem = d.get("limit_remaining")
            if rem is None:
                return _item("Saldo de OpenRouter", "ok", f"Clave sin límite · usado: US${float(d.get('usage') or 0):,.2f}")
            rem = float(rem)
            return _item("Saldo de OpenRouter", "error" if rem <= 0.05 else ("warn" if rem < 2 else "ok"),
                         f"US${rem:,.2f} disponibles en el límite de la clave", left=rem)
    except Exception:
        pass
    return None


def _endpoints_for(owner: Optional[str], is_admin: bool):
    from core.database import ModelEndpoint, SessionLocal
    db = SessionLocal()
    try:
        rows = db.query(ModelEndpoint).filter(ModelEndpoint.is_enabled == True).all()  # noqa: E712
        return [r for r in rows if is_admin or not r.owner or r.owner == owner]
    finally:
        db.close()


def _defaults() -> List[Dict[str, Any]]:
    from src.settings import get_setting
    out = []
    for key, label, hint in (
        ("default_model", "Modelo de chat por defecto", "Elígelo en Ajustes → AI Defaults."),
        ("vision_model", "Modelo de visión (lee fotos y PDF escaneados)", "Sin él, los modelos que no ven imágenes no pueden leer tus fotos."),
        ("image_model", "Modelo para crear imágenes", "Opcional: «Auto» usa el primero que encuentre."),
    ):
        val = get_setting(key, "") or ""
        if key == "vision_model" and not val:
            fb = get_setting("vision_model_fallbacks", []) or []
            if fb:
                val = (fb[0] or {}).get("model", "") if isinstance(fb[0], dict) else str(fb[0])
        if val:
            out.append(_item(label, "ok", str(val).split("/")[-1] if len(str(val)) > 40 else str(val)))
        else:
            out.append(_item(label, "warn" if key != "image_model" else "off", hint))
    return out


def _mcp_status() -> List[Dict[str, Any]]:
    from core.database import McpServer, SessionLocal
    try:
        from src.agent_tools import get_mcp_manager
        mgr = get_mcp_manager()
    except Exception:
        mgr = None
    conns = dict(getattr(mgr, "_connections", {}) or {}) if mgr else {}
    tools = dict(getattr(mgr, "_tools", {}) or {}) if mgr else {}
    db = SessionLocal()
    try:
        rows = db.query(McpServer).filter(McpServer.is_enabled == True).all()  # noqa: E712
    finally:
        db.close()
    out = []
    for r in rows:
        n = len(tools.get(r.id) or [])
        c = conns.get(r.id) or {}
        if n or c.get("status") == "connected":
            out.append(_item(r.name, "ok", f"{n} herramientas"))
        else:
            err = c.get("error") or c.get("status") or "no conectado"
            out.append(_item(r.name, "error", f"Activado pero sin conectar ({str(err)[:120]})"))
    for sid in conns:
        if mgr and mgr.is_builtin(sid):
            n = len(tools.get(sid) or [])
            out.append(_item((conns[sid] or {}).get("name") or sid, "ok" if n else "warn", f"{n} herramientas (integrado)"))
    return out


def _failed_tasks(owner: Optional[str], is_admin: bool) -> List[Dict[str, Any]]:
    from core.database import ScheduledTask, SessionLocal, TaskRun
    db = SessionLocal()
    try:
        since = datetime.utcnow() - timedelta(days=7)
        q = (db.query(TaskRun, ScheduledTask)
             .join(ScheduledTask, ScheduledTask.id == TaskRun.task_id)
             .filter(TaskRun.started_at >= since, TaskRun.status == "error"))
        if not is_admin:
            q = q.filter(ScheduledTask.owner == owner)
        rows = q.order_by(TaskRun.started_at.desc()).limit(10).all()
        return [_item(t.name, "error", (run.error or "falló")[:200],
                      when=run.started_at.strftime("%d/%m %H:%M") if run.started_at else "")
                for run, t in rows]
    finally:
        db.close()


def _dir_size(path: str, deadline: float) -> Optional[int]:
    total = 0
    for root, _dirs, files in os.walk(path):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
        if time.time() > deadline:
            return None   # demasiados archivos: no se demora el informe
    return total


def _fmt_bytes(n: Optional[int]) -> str:
    if n is None:
        return "muchos archivos"
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:,.0f} {unit}" if unit in ("B", "KB") else f"{n:,.1f} {unit}"
        n /= 1024
    return "?"


def _disk() -> List[Dict[str, Any]]:
    from src.constants import DATA_DIR, UPLOAD_DIR
    out = []
    try:
        du = shutil.disk_usage(DATA_DIR)
        free_gb = du.free / 1024 ** 3
        out.append(_item("Espacio libre en disco", "error" if free_gb < 1 else ("warn" if free_gb < 5 else "ok"),
                         f"{free_gb:,.1f} GB libres de {du.total / 1024 ** 3:,.0f} GB"))
    except OSError:
        pass
    deadline = time.time() + _SIZE_SCAN_SECONDS
    for label, path in (("Archivos subidos", UPLOAD_DIR),
                        ("Archivos creados (Excel, Word)", os.path.join(DATA_DIR, "generated_files"))):
        if os.path.isdir(path):
            out.append(_item(label, "ok", _fmt_bytes(_dir_size(path, deadline))))
    return out


async def build_report(owner: Optional[str], is_admin: bool) -> Dict[str, Any]:
    eps = await asyncio.to_thread(_endpoints_for, owner, is_admin)
    async with httpx.AsyncClient(timeout=PROBE_TIMEOUT, follow_redirects=True) as client:
        probes = [_probe_endpoint(client, ep) for ep in eps]
        or_keys = list({ep.api_key for ep in eps if ep.api_key and "openrouter.ai" in (ep.base_url or "")})
        credit_tasks = [_openrouter_credits(client, k) for k in or_keys[:1]]
        sync_parts = asyncio.gather(
            asyncio.to_thread(_defaults), asyncio.to_thread(_mcp_status),
            asyncio.to_thread(_failed_tasks, owner, is_admin), asyncio.to_thread(_disk),
            return_exceptions=True,
        )
        ep_results, credits, sync_results = await asyncio.gather(
            asyncio.gather(*probes), asyncio.gather(*credit_tasks), sync_parts)

    def _ok(x):
        if isinstance(x, Exception):
            logger.debug(f"[diagnóstico] sección falló: {x}")
            return [_item("No se pudo revisar", "warn", type(x).__name__)]
        return x

    defaults, mcp, tasks, disk = (_ok(x) for x in sync_results)
    models = list(ep_results) + [c for c in credits if c]
    if not eps:
        models = [_item("Conexiones de modelos", "error", "No hay ninguna: agrega una en Ajustes → Add Models.")]
    sections = [
        {"id": "models", "title": "Modelos y conexiones", "items": models},
        {"id": "defaults", "title": "Modelos por defecto", "items": defaults},
        {"id": "mcp", "title": "Servidores MCP", "items": mcp or [_item("Servidores MCP", "off", "Ninguno activado")]},
        {"id": "tasks", "title": "Tareas programadas (7 días)",
         "items": tasks or [_item("Tareas programadas", "ok", "Ninguna falló")]},
        {"id": "disk", "title": "Disco", "items": disk},
    ]
    errors = list(_recent.records)[-25:][::-1]
    n_err = sum(1 for s in sections for i in s["items"] if i["status"] == "error")
    n_warn = sum(1 for s in sections for i in s["items"] if i["status"] == "warn")
    return {"app": _app_info(), "sections": sections, "recent_errors": errors,
            "summary": {"errors": n_err, "warnings": n_warn},
            "checked_at": datetime.now().strftime("%d/%m/%Y %H:%M:%S")}
