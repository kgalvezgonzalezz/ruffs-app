"""RUFFS: rutas del panel «Navegador» (el navegador del agente, en vivo).

Las imágenes llegan por SSE (pasa por el mismo inicio de sesión que el resto
de RUFFS y funciona en la app de Android) y los clics/teclas por POST. Solo
administradores: el navegador tiene las sesiones iniciadas de la persona.
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Dict, Optional

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse

from core.middleware import require_admin
from src import browser_live as bl

logger = logging.getLogger(__name__)


def _sse(obj: Dict[str, Any]) -> str:
    return "data: " + json.dumps(obj, ensure_ascii=False) + "\n\n"


async def _body(request: Request) -> Dict[str, Any]:
    try:
        data = await request.json()
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


async def _target(target: Optional[str]) -> str:
    tabs = await bl.list_tabs()
    if target and any(t["id"] == target for t in tabs):
        return target
    if not tabs:
        return (await bl.new_tab())["id"]
    return tabs[-1]["id"]


def setup_browser_live_routes() -> APIRouter:
    router = APIRouter(prefix="/api/browser-live", tags=["browser-live"])

    @router.get("/status")
    async def status(request: Request):
        require_admin(request)
        return await bl.status()

    @router.post("/start")
    async def start(request: Request):
        require_admin(request)
        r = await bl.ensure_running()
        if not r.get("ok"):
            raise HTTPException(503, r.get("error") or "No pude abrir el navegador")
        return await bl.status()

    @router.post("/stop")
    async def stop(request: Request):
        require_admin(request)
        await asyncio.to_thread(bl.stop)
        return {"ok": True}

    @router.post("/window")
    async def window(request: Request):
        require_admin(request)
        b = await _body(request)
        return await bl.set_window(bool(b.get("visible")))

    @router.post("/tabs/new")
    async def tabs_new(request: Request):
        require_admin(request)
        b = await _body(request)
        r = await bl.ensure_running()
        if not r.get("ok"):
            raise HTTPException(503, r.get("error"))
        url = (b.get("url") or "").strip()
        tab = await bl.new_tab("about:blank")
        if url:
            await bl.navigate(tab["id"], url)
        return tab

    @router.post("/tabs/close")
    async def tabs_close(request: Request):
        require_admin(request)
        b = await _body(request)
        await bl.close_tab(str(b.get("target") or ""))
        return {"ok": True}

    @router.post("/action")
    async def action(request: Request):
        """{target, action: navigate|back|forward|reload|mobile|input, ...}"""
        require_admin(request)
        b = await _body(request)
        try:
            target = await _target(b.get("target"))
            act = b.get("action")
            if act == "navigate":
                await bl.navigate(target, str(b.get("url") or ""))
            elif act == "back":
                await bl.history(target, -1)
            elif act == "forward":
                await bl.history(target, 1)
            elif act == "reload":
                await bl.reload(target)
            elif act == "mobile":
                await bl.set_mobile(target, bool(b.get("on")), int(b.get("width") or 412), int(b.get("height") or 860))
            elif act == "input":
                await bl.send_input(target, list(b.get("events") or []))
            else:
                raise HTTPException(400, "Acción desconocida")
        except HTTPException:
            raise
        except LookupError as e:
            raise HTTPException(404, str(e))
        except Exception as e:  # noqa: BLE001
            raise HTTPException(502, f"El navegador no respondió: {e}")
        return {"ok": True, "target": target}

    @router.get("/stream")
    async def stream(request: Request, target: str = "", w: int = 1280, h: int = 900, q: int = 60):
        """Imágenes de la pestaña en vivo (SSE). Termina si la pestaña se cierra."""
        require_admin(request)
        r = await bl.ensure_running()
        if not r.get("ok"):
            raise HTTPException(503, r.get("error"))
        tid = await _target(target or None)
        q = max(30, min(85, q))
        w, h = max(200, min(1920, w)), max(200, min(1600, h))

        async def gen():
            viewer = None
            sub = None
            try:
                viewer = await bl.open_viewer(tid)
                sub = viewer.subscribe(size=4)
                await viewer.call("Page.enable")
                info = next((t for t in await bl.list_tabs() if t["id"] == tid), {"id": tid})
                yield _sse({"type": "tab", **info})
                await viewer.call("Page.startScreencast",
                                  {"format": "jpeg", "quality": q, "maxWidth": w, "maxHeight": h, "everyNthFrame": 1})
                idle = 0
                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        m = await asyncio.wait_for(sub.get(), timeout=15)
                    except asyncio.TimeoutError:
                        idle += 1
                        yield ": ping\n\n"  # mantiene viva la conexión (proxies, WebView)
                        continue
                    meth = m.get("method")
                    if meth == "__closed__":
                        yield _sse({"type": "closed"})
                        break
                    if meth == "Page.screencastFrame":
                        p = m["params"]
                        md = p.get("metadata") or {}
                        yield _sse({"type": "frame", "data": p["data"],
                                    "w": md.get("deviceWidth"), "h": md.get("deviceHeight"),
                                    "top": md.get("offsetTop", 0)})
                        try:
                            await viewer.call("Page.screencastFrameAck", {"sessionId": p["sessionId"]})
                        except Exception:
                            break
                    elif meth == "Page.frameNavigated":
                        fr = (m.get("params") or {}).get("frame") or {}
                        if not fr.get("parentId"):
                            yield _sse({"type": "nav", "url": fr.get("url", "")})
            except LookupError:
                yield _sse({"type": "closed"})
            except Exception as e:  # noqa: BLE001
                logger.info("Navegador en vivo: transmisión terminó: %s", e)
                yield _sse({"type": "error", "error": str(e)})
            finally:
                if viewer is not None:
                    if sub is not None:
                        viewer.unsubscribe(sub)
                    try:
                        await asyncio.wait_for(viewer.call("Page.stopScreencast"), 2)
                    except Exception:
                        pass
                    await viewer.close()

        return StreamingResponse(gen(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    return router
