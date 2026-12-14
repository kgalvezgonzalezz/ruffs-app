"""RUFFS: navegador en vivo (el mismo que usa el agente, visible dentro de RUFFS).

RUFFS abre un Chrome/Edge propio con la depuración remota (CDP) solo en
127.0.0.1, y el MCP de Playwright se conecta a ESE navegador
(``--cdp-endpoint``) en vez de abrir otro. Así el panel «Navegador» de RUFFS
muestra en vivo lo que hace el agente (capturas por CDP, ``Page.startScreencast``)
y la persona puede tomar el control desde el PC o el teléfono: clics, escribir,
desplazarse, pestañas, iniciar sesión o resolver un captcha.

En el escritorio la ventana real queda fuera de la pantalla (no estorba y no
cuenta como «headless», que muchas webs bloquean); se puede traer con
«Ventana real». Sin pantalla (Linux sin escritorio / Docker) va headless.
"""

from __future__ import annotations

import asyncio
import atexit
import glob
import itertools
import json
import logging
import os
import shutil
import socket
import subprocess
import sys
import time
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

IS_WINDOWS = os.name == "nt"
OFFSCREEN = (-32000, -32000)
WINDOW_SIZE = (1280, 860)
# Argumentos del MCP de Playwright que solo sirven para que él lance su navegador.
_LAUNCH_FLAGS_WITH_VALUE = {"--browser", "--user-data-dir", "--executable-path", "--cdp-endpoint",
                            "--device", "--viewport-size", "--cdp-header", "--cdp-timeout"}
_LAUNCH_FLAGS = {"--headless", "--no-sandbox", "--isolated", "--extension"}

_cfg: Dict[str, Any] = {"browser": "", "executable": "", "profile": "", "port": 0, "window": "oculta"}
_proc: Optional[subprocess.Popen] = None
_lock: Optional[asyncio.Lock] = None
_playwright_servers: set = set()


# ─── Configuración ───────────────────────────────────────────────────────────

def enabled() -> bool:
    """Se puede desactivar con RUFFS_BROWSER_LIVE=0 (el MCP vuelve a abrir su navegador)."""
    return (os.environ.get("RUFFS_BROWSER_LIVE", "1").strip().lower() not in ("0", "false", "no", "off"))


def _has_display() -> bool:
    if IS_WINDOWS or sys.platform == "darwin":
        return True
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def _default_profile() -> str:
    try:
        from src.constants import DATA_DIR
    except Exception:  # pragma: no cover
        DATA_DIR = "data"
    return os.path.abspath(os.path.join(DATA_DIR, "playwright-profile"))


def find_browser(choice: str = "", executable: str = "") -> Optional[str]:
    """Ruta de Chrome/Edge/Chromium. ``choice`` como el --browser de Playwright."""
    if executable and os.path.isfile(executable):
        return executable
    choice = (choice or "").lower()
    cands: List[str] = []
    if IS_WINDOWS:
        pf = [os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
              os.environ.get("ProgramFiles", r"C:\Program Files"), os.environ.get("LOCALAPPDATA", "")]
        edge = [os.path.join(p, "Microsoft", "Edge", "Application", "msedge.exe") for p in pf if p]
        chrome = [os.path.join(p, "Google", "Chrome", "Application", "chrome.exe") for p in pf if p]
        cands = (chrome + edge) if choice.startswith("chrome") else (edge + chrome)
    elif sys.platform == "darwin":
        edge = ["/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"]
        chrome = ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
                  "/Applications/Chromium.app/Contents/MacOS/Chromium"]
        cands = (edge + chrome) if choice.startswith("msedge") else (chrome + edge)
    else:
        names = ["google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "microsoft-edge"]
        if choice.startswith("msedge"):
            names = ["microsoft-edge"] + names
        cands = [p for p in (shutil.which(n) for n in names) if p]
    # Chromium de Playwright (instaladores de macOS / Linux).
    pw = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
    if pw:
        pats = ["chromium-*/chrome-win/chrome.exe", "chromium-*/chrome-linux/chrome",
                "chromium-*/chrome-mac/Chromium.app/Contents/MacOS/Chromium"]
        for pat in pats:
            cands += sorted(glob.glob(os.path.join(pw, pat)), reverse=True)
    return next((c for c in cands if c and os.path.isfile(c)), None)


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _active_port(profile: str) -> int:
    """Puerto de un navegador que YA está abierto con este perfil (p. ej. tras
    reiniciar RUFFS): así se reutiliza en vez de chocar con él."""
    try:
        with open(os.path.join(profile, "DevToolsActivePort"), encoding="utf-8") as f:
            port = int((f.readline() or "0").strip() or 0)
    except (OSError, ValueError):
        return 0
    if not port:
        return 0
    import urllib.request
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=0.8) as r:
            return port if b"webSocketDebuggerUrl" in r.read() else 0
    except Exception:
        return 0   # archivo viejo de un navegador que ya se cerró


def is_playwright_mcp(command: Optional[str], args: Optional[List[str]]) -> bool:
    text = " ".join([command or "", *(args or [])]).replace("\\", "/").lower()
    return "@playwright/mcp" in text


def rewrite_playwright_args(server_id: str, args: List[str]) -> List[str]:
    """Toma la configuración del navegador de los argumentos del MCP de Playwright
    y los cambia por ``--cdp-endpoint`` hacia el navegador de RUFFS."""
    if not enabled():
        return args
    opts: Dict[str, str] = {}
    out: List[str] = []
    i = 0
    while i < len(args):
        a = str(args[i])
        key, _, inline = a.partition("=")
        if key in _LAUNCH_FLAGS_WITH_VALUE:
            val = inline if inline else (str(args[i + 1]) if i + 1 < len(args) else "")
            opts[key] = val
            i += 1 if inline else 2
            continue
        if key in _LAUNCH_FLAGS:
            opts[key] = "1"
            i += 1
            continue
        out.append(a)
        i += 1
    exe = find_browser(opts.get("--browser", ""), opts.get("--executable-path", ""))
    if not exe:
        logger.warning("Navegador en vivo: no encontré Chrome/Edge; el MCP de Playwright abre el suyo.")
        return args
    _cfg["browser"] = opts.get("--browser", "")
    _cfg["executable"] = exe
    _cfg["profile"] = os.path.abspath(opts.get("--user-data-dir") or _cfg["profile"] or _default_profile())
    if not _cfg["port"]:
        _cfg["port"] = _active_port(_cfg["profile"]) or _free_port()
    _playwright_servers.add(server_id)
    return out + ["--cdp-endpoint", endpoint()]


def endpoint() -> str:
    return f"http://127.0.0.1:{_cfg['port']}"


def is_live_server(server_id: str) -> bool:
    return server_id in _playwright_servers


def _ensure_defaults() -> bool:
    if _cfg["executable"]:
        return True
    from_env = ""
    try:
        from src.builtin_mcp import browser_choice
        from_env = browser_choice()
    except Exception:
        pass
    exe = find_browser(from_env)
    if not exe:
        return False
    _cfg.update(browser=from_env, executable=exe, profile=_cfg["profile"] or _default_profile())
    if not _cfg["port"]:
        _cfg["port"] = _active_port(_cfg["profile"]) or _free_port()
    return True


# ─── Proceso del navegador ───────────────────────────────────────────────────

def _get_lock() -> asyncio.Lock:
    global _lock
    if _lock is None:
        _lock = asyncio.Lock()
    return _lock


async def _http(path: str, method: str = "GET", timeout: float = 3.0):
    import httpx
    async with httpx.AsyncClient(timeout=timeout) as c:
        r = await c.request(method, endpoint() + path)
        r.raise_for_status()
        return r.json() if r.content else None


async def _alive() -> bool:
    if not _cfg["port"]:
        return False
    try:
        await _http("/json/version", timeout=1.5)
        return True
    except Exception:
        return False


def _launch_cmd() -> List[str]:
    w, h = WINDOW_SIZE
    cmd = [
        _cfg["executable"],
        f"--remote-debugging-port={_cfg['port']}",
        f"--user-data-dir={_cfg['profile']}",
        "--no-first-run", "--no-default-browser-check", "--disable-sync",
        # Que siga dibujando aunque la ventana esté fuera de la pantalla.
        "--disable-backgrounding-occluded-windows", "--disable-renderer-backgrounding",
        "--disable-background-timer-throttling", "--disable-features=CalculateNativeWinOcclusion",
        f"--window-size={w},{h}",
    ]
    if not _has_display():
        cmd += ["--headless=new", "--no-sandbox"]
    elif _cfg["window"] != "visible":
        cmd.append(f"--window-position={OFFSCREEN[0]},{OFFSCREEN[1]}")
    cmd.append("about:blank")
    return cmd


async def ensure_running() -> Dict[str, Any]:
    """Abre el navegador si no está abierto. Devuelve el estado."""
    global _proc
    async with _get_lock():
        if not _ensure_defaults():
            return {"ok": False, "error": "No encontré Chrome ni Edge en este equipo. Instala uno de los dos."}
        if await _alive():
            return {"ok": True, "port": _cfg["port"]}
        os.makedirs(_cfg["profile"], exist_ok=True)
        kw: Dict[str, Any] = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL,
                              "stdin": subprocess.DEVNULL}
        if IS_WINDOWS:
            kw["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        try:
            _proc = subprocess.Popen(_launch_cmd(), **kw)
        except OSError as e:
            return {"ok": False, "error": f"No pude abrir el navegador: {e}"}
        deadline = time.time() + 20
        while time.time() < deadline:
            if await _alive():
                logger.info("Navegador en vivo abierto (%s, puerto %s)", os.path.basename(_cfg["executable"]),
                            _cfg["port"])
                return {"ok": True, "port": _cfg["port"]}
            if _proc.poll() is not None and not await _alive():
                break
            await asyncio.sleep(0.3)
        # Otro navegador con el mismo perfil (p. ej. abierto a mano) se queda con él.
        return {"ok": False, "error": ("El navegador no respondió. Si tienes abierta otra ventana con el "
                                       "mismo perfil de Playwright, ciérrala y vuelve a intentar.")}


def stop() -> None:
    global _proc
    p = _proc
    _proc = None
    if p and p.poll() is None:
        try:
            p.terminate()
            p.wait(timeout=5)
        except Exception:
            try:
                p.kill()
            except Exception:
                pass


atexit.register(stop)


async def status() -> Dict[str, Any]:
    if not _ensure_defaults():
        return {"available": False, "running": False,
                "error": "No encontré Chrome ni Edge en este equipo."}
    running = await _alive()
    tabs: List[Dict[str, Any]] = []
    if running:
        try:
            tabs = await list_tabs()
        except Exception:
            tabs = []
    return {"available": True, "running": running, "tabs": tabs, "window": _cfg["window"],
            "headless": not _has_display(), "linked_to_agent": bool(_playwright_servers),
            "browser": os.path.basename(_cfg["executable"] or "")}


async def list_tabs() -> List[Dict[str, Any]]:
    data = await _http("/json/list") or []
    return [{"id": t["id"], "title": t.get("title") or "", "url": t.get("url") or ""}
            for t in data if t.get("type") == "page" and not str(t.get("url", "")).startswith("devtools://")]


async def new_tab(url: str = "about:blank") -> Dict[str, Any]:
    from urllib.parse import quote
    try:
        t = await _http("/json/new?" + quote(url or "about:blank", safe=":/?&=#%"), method="PUT")
    except Exception:
        t = await _http("/json/new?" + quote(url or "about:blank", safe=":/?&=#%"))
    return {"id": t["id"], "title": t.get("title") or "", "url": t.get("url") or ""}


async def close_tab(target_id: str) -> None:
    import httpx
    async with httpx.AsyncClient(timeout=3) as c:
        await c.get(f"{endpoint()}/json/close/{target_id}")


async def activate_tab(target_id: str) -> None:
    import httpx
    async with httpx.AsyncClient(timeout=3) as c:
        await c.get(f"{endpoint()}/json/activate/{target_id}")


async def _ws_url(target_id: str) -> str:
    for t in await _http("/json/list") or []:
        if t.get("id") == target_id and t.get("webSocketDebuggerUrl"):
            return t["webSocketDebuggerUrl"]
    raise LookupError("Esa pestaña ya no existe.")


# ─── Conexión CDP ────────────────────────────────────────────────────────────

class CdpConn:
    """Una sesión CDP con una pestaña (comandos + eventos)."""

    def __init__(self, ws_url: str):
        self.ws_url = ws_url
        self.ws = None
        self._ids = itertools.count(1)
        self._pending: Dict[int, asyncio.Future] = {}
        self._subs: List[asyncio.Queue] = []
        self._reader: Optional[asyncio.Task] = None
        self.closed = False

    async def open(self) -> "CdpConn":
        import websockets
        self.ws = await websockets.connect(self.ws_url, max_size=None, ping_interval=None, open_timeout=10)
        self._reader = asyncio.create_task(self._read())
        return self

    async def _read(self) -> None:
        try:
            async for raw in self.ws:
                msg = json.loads(raw)
                mid = msg.get("id")
                if mid is not None:
                    fut = self._pending.pop(mid, None)
                    if fut and not fut.done():
                        fut.set_result(msg)
                    continue
                for q in list(self._subs):
                    if q.full():
                        try:
                            q.get_nowait()
                        except asyncio.QueueEmpty:
                            pass
                    q.put_nowait(msg)
        except Exception:
            pass
        finally:
            self.closed = True
            for fut in self._pending.values():
                if not fut.done():
                    fut.set_exception(ConnectionError("pestaña cerrada"))
            for q in list(self._subs):
                try:
                    q.put_nowait({"method": "__closed__"})
                except asyncio.QueueFull:
                    pass

    async def call(self, method: str, params: Optional[dict] = None, timeout: float = 10.0) -> dict:
        if self.closed or self.ws is None:
            raise ConnectionError("pestaña cerrada")
        mid = next(self._ids)
        fut = asyncio.get_running_loop().create_future()
        self._pending[mid] = fut
        await self.ws.send(json.dumps({"id": mid, "method": method, "params": params or {}}))
        msg = await asyncio.wait_for(fut, timeout)
        if "error" in msg:
            raise RuntimeError(msg["error"].get("message", "error CDP"))
        return msg.get("result") or {}

    def subscribe(self, size: int = 8) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=size)
        self._subs.append(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        if q in self._subs:
            self._subs.remove(q)

    async def close(self) -> None:
        self.closed = True
        try:
            if self.ws is not None:
                await self.ws.close()
        except Exception:
            pass
        if self._reader:
            self._reader.cancel()


_input_conns: Dict[str, CdpConn] = {}


async def _input_conn(target_id: str) -> CdpConn:
    c = _input_conns.get(target_id)
    if c is None or c.closed:
        c = await CdpConn(await _ws_url(target_id)).open()
        _input_conns[target_id] = c
    return c


async def open_viewer(target_id: str) -> CdpConn:
    """Conexión propia para transmitir (cada pantalla que mira tiene la suya)."""
    return await CdpConn(await _ws_url(target_id)).open()


# ─── Acciones ────────────────────────────────────────────────────────────────

_SPECIAL_KEYS = {
    "Enter": (13, "\r"), "Backspace": (8, ""), "Tab": (9, ""), "Escape": (27, ""), "Delete": (46, ""),
    "ArrowLeft": (37, ""), "ArrowUp": (38, ""), "ArrowRight": (39, ""), "ArrowDown": (40, ""),
    "Home": (36, ""), "End": (35, ""), "PageUp": (33, ""), "PageDown": (34, ""),
}
_MODS = {"alt": 1, "ctrl": 2, "meta": 4, "shift": 8}


def _mods(ev: dict) -> int:
    return sum(v for k, v in _MODS.items() if ev.get(k))


async def send_input(target_id: str, events: List[dict]) -> None:
    c = await _input_conn(target_id)
    for ev in events[:60]:
        kind = ev.get("type")
        if kind == "mouse":
            params = {"type": ev.get("action", "mouseMoved"), "x": float(ev.get("x", 0)), "y": float(ev.get("y", 0)),
                      "modifiers": _mods(ev)}
            if params["type"] in ("mousePressed", "mouseReleased"):
                params.update(button=ev.get("button", "left"), clickCount=int(ev.get("clickCount", 1)))
            elif params["type"] == "mouseWheel":
                params.update(deltaX=float(ev.get("deltaX", 0)), deltaY=float(ev.get("deltaY", 0)))
            await c.call("Input.dispatchMouseEvent", params)
        elif kind == "text":
            text = str(ev.get("text", ""))[:5000]
            if text:
                await c.call("Input.insertText", {"text": text})
        elif kind == "key":
            key = str(ev.get("key", ""))
            code, text = _SPECIAL_KEYS.get(key, (0, ""))
            if not code and len(key) == 1:
                # Atajos (Ctrl+A, Ctrl+C…): la tecla con sus modificadores.
                code = ord(key.upper())
            base = {"key": key, "code": ev.get("code") or "", "windowsVirtualKeyCode": code,
                    "nativeVirtualKeyCode": code, "modifiers": _mods(ev)}
            await c.call("Input.dispatchKeyEvent", {**base, "type": "rawKeyDown" if not text else "keyDown",
                                                    **({"text": text} if text else {})})
            await c.call("Input.dispatchKeyEvent", {**base, "type": "keyUp"})


async def navigate(target_id: str, url: str) -> None:
    url = (url or "").strip()
    if not url:
        return
    if "://" not in url and not url.startswith(("about:", "data:")):
        url = ("https://" + url) if ("." in url and " " not in url) else \
              "https://www.google.com/search?q=" + __import__("urllib.parse").parse.quote(url)
    c = await _input_conn(target_id)
    await c.call("Page.navigate", {"url": url})


async def history(target_id: str, step: int) -> None:
    c = await _input_conn(target_id)
    h = await c.call("Page.getNavigationHistory")
    idx = h.get("currentIndex", 0) + step
    entries = h.get("entries") or []
    if 0 <= idx < len(entries):
        await c.call("Page.navigateToHistoryEntry", {"entryId": entries[idx]["id"]})


async def reload(target_id: str) -> None:
    c = await _input_conn(target_id)
    await c.call("Page.reload")


async def set_mobile(target_id: str, on: bool, width: int = 412, height: int = 860) -> None:
    c = await _input_conn(target_id)
    if on:
        await c.call("Emulation.setDeviceMetricsOverride",
                     {"width": int(width), "height": int(height), "deviceScaleFactor": 2, "mobile": True})
        await c.call("Emulation.setTouchEmulationEnabled", {"enabled": True, "maxTouchPoints": 5})
    else:
        await c.call("Emulation.clearDeviceMetricsOverride")
        await c.call("Emulation.setTouchEmulationEnabled", {"enabled": False})


async def set_window(visible: bool) -> Dict[str, Any]:
    """Trae la ventana real a la pantalla o la vuelve a esconder (solo escritorio)."""
    _cfg["window"] = "visible" if visible else "oculta"
    if not _has_display() or not await _alive():
        return {"window": _cfg["window"]}
    tabs = await list_tabs()
    if not tabs:
        return {"window": _cfg["window"]}
    c = await _input_conn(tabs[0]["id"])
    info = await c.call("Browser.getWindowForTarget", {"targetId": tabs[0]["id"]})
    w, h = WINDOW_SIZE
    bounds = {"left": 80, "top": 60, "width": w, "height": h, "windowState": "normal"} if visible else \
        {"left": OFFSCREEN[0], "top": OFFSCREEN[1], "windowState": "normal"}
    await c.call("Browser.setWindowBounds", {"windowId": info["windowId"], "bounds": bounds})
    return {"window": _cfg["window"]}
