"""RUFFS: panel «Navegador» — el MCP de Playwright usa el navegador de RUFFS (CDP)."""
import asyncio
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src import browser_live as bl  # noqa: E402


@pytest.fixture(autouse=True)
def fresh(monkeypatch, tmp_path):
    monkeypatch.setattr(bl, "_cfg", {"browser": "", "executable": "", "profile": "", "port": 0, "window": "oculta"})
    monkeypatch.setattr(bl, "_playwright_servers", set())
    monkeypatch.setattr(bl, "_free_port", lambda: 45678)
    monkeypatch.setattr(bl, "_active_port", lambda profile: 0)
    exe = tmp_path / "msedge.exe"
    exe.write_text("")
    monkeypatch.setattr(bl, "find_browser", lambda choice="", executable="": str(exe))
    monkeypatch.delenv("RUFFS_BROWSER_LIVE", raising=False)
    yield


def test_detects_playwright_mcp():
    assert bl.is_playwright_mcp("npx", ["-y", "@playwright/mcp@0.0.85", "--browser", "msedge"])
    assert bl.is_playwright_mcp(r"C:\node.exe", [r"C:\Users\x\.ruffs-mcp\node_modules\@playwright\mcp\cli.js"])
    assert not bl.is_playwright_mcp("npx", ["-y", "@modelcontextprotocol/server-filesystem"])


def test_rewrite_uses_ruffs_browser_and_keeps_other_args(tmp_path):
    prof = str(tmp_path / "perfil")
    args = ["cli.js", "--browser", "msedge", "--user-data-dir", prof, "--no-sandbox", "--headless",
            "--caps=vision", "--viewport-size", "1280,720"]
    out = bl.rewrite_playwright_args("playwright", args)
    assert out == ["cli.js", "--caps=vision", "--cdp-endpoint", "http://127.0.0.1:45678"]
    assert bl._cfg["profile"] == os.path.abspath(prof) and bl._cfg["browser"] == "msedge"
    assert bl.is_live_server("playwright") and not bl.is_live_server("otro")


def test_rewrite_can_be_disabled_or_skipped(monkeypatch):
    args = ["-y", "@playwright/mcp", "--browser", "msedge"]
    monkeypatch.setenv("RUFFS_BROWSER_LIVE", "0")
    assert bl.rewrite_playwright_args("p", args) == args
    monkeypatch.delenv("RUFFS_BROWSER_LIVE")
    monkeypatch.setattr(bl, "find_browser", lambda choice="", executable="": None)
    assert bl.rewrite_playwright_args("p", args) == args   # sin Chrome/Edge: el MCP abre el suyo


def test_launch_is_offscreen_on_desktop_and_headless_without_display(monkeypatch, tmp_path):
    bl.rewrite_playwright_args("p", ["@playwright/mcp", "--user-data-dir", str(tmp_path)])
    monkeypatch.setattr(bl, "_has_display", lambda: True)
    cmd = bl._launch_cmd()
    assert "--remote-debugging-port=45678" in cmd and "--window-position=-32000,-32000" in cmd
    assert not any(c.startswith("--headless") for c in cmd)
    bl._cfg["window"] = "visible"
    assert not any(c.startswith("--window-position") for c in bl._launch_cmd())
    monkeypatch.setattr(bl, "_has_display", lambda: False)
    assert "--headless=new" in bl._launch_cmd()


def test_find_browser_prefers_requested(monkeypatch, tmp_path):
    import importlib
    real = importlib.reload(bl)   # sin el reemplazo del fixture
    try:
        f = tmp_path / "chrome"
        f.write_text("")
        assert real.find_browser("", str(f)) == str(f)       # --executable-path manda
    finally:
        importlib.reload(bl)


def test_status_without_browser(monkeypatch):
    monkeypatch.setattr(bl, "_ensure_defaults", lambda: False)
    st = asyncio.run(bl.status())
    assert st["available"] is False and "Chrome" in st["error"]


def test_mcp_manager_and_app_are_wired():
    mgr = (ROOT / "src" / "mcp_manager.py").read_text(encoding="utf-8")
    assert "rewrite_playwright_args" in mgr and "browser_live.ensure_running" in mgr
    app = (ROOT / "app.py").read_text(encoding="utf-8")
    assert "setup_browser_live_routes" in app
    html = (ROOT / "static" / "index.html").read_text(encoding="utf-8")
    assert 'id="tool-browser-btn"' in html and 'id="rail-browser"' in html
    js = (ROOT / "static" / "app.js").read_text(encoding="utf-8")
    assert "browserLive.js" in js and "'rail-browser':   'tool-browser-btn'" in js
    panel = (ROOT / "static" / "js" / "browserLive.js").read_text(encoding="utf-8")
    for needle in ("Modals.minimize", "setFullscreen", "/api/browser-live/stream", "beforeinput", "max-width: 768px"
                   if False else "isPhone"):
        assert needle in panel, needle
    css = (ROOT / "static" / "css" / "browser-live.css").read_text(encoding="utf-8")
    assert "@media (max-width: 768px)" in css and "body.browser-view .blv-pane" in css


@pytest.mark.skipif(os.environ.get("RUFFS_TEST_BROWSER") != "1", reason="abre un navegador real (opcional)")
def test_real_browser_streams_frames(tmp_path):  # pragma: no cover - manual
    import importlib
    real = importlib.reload(bl)
    real._cfg["profile"] = str(tmp_path / "perfil")

    async def run():
        assert (await real.ensure_running())["ok"]
        tid = (await real.list_tabs())[0]["id"]
        v = await real.open_viewer(tid)
        q = v.subscribe()
        await v.call("Page.startScreencast", {"format": "jpeg", "quality": 50})
        meth = None
        for _ in range(10):
            meth = (await asyncio.wait_for(q.get(), 10)).get("method")
            if meth == "Page.screencastFrame":
                break
        await v.close()
        return meth
    try:
        assert asyncio.run(run()) == "Page.screencastFrame"
    finally:
        real.stop()
        importlib.reload(bl)
