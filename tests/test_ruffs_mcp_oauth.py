"""RUFFS: inicio de sesión en MCP remotos, contra un servicio falso que imita a trii
(OAuth con PKCE, sin registro de clientes, permisos de lectura y de órdenes)."""
import asyncio
import base64
import hashlib
import json
import secrets
import socket
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCOPES = ["portfolio:read", "market:read", "stocks.order:create", "stocks.order:cancel"]


def _fake(port, st):
    """Servidor MCP + servidor de autorización en un solo proceso."""
    import uvicorn
    from starlette.applications import Starlette
    from starlette.responses import JSONResponse, RedirectResponse, Response
    from starlette.routing import Route
    base = f"http://127.0.0.1:{port}"

    async def prm(_):
        return JSONResponse({"resource": f"{base}/mcp", "authorization_servers": [base], "scopes_supported": SCOPES})

    async def asm(_):
        return JSONResponse({"issuer": base, "authorization_endpoint": f"{base}/authorize",
                             "token_endpoint": f"{base}/oauth2/token", "response_types_supported": ["code"],
                             "code_challenge_methods_supported": ["S256"], "scopes_supported": SCOPES,
                             "client_id_metadata_document_supported": True})

    async def authorize(req):
        q = dict(req.query_params)
        st["authorize"] = q
        code = secrets.token_hex(8)
        st["codes"][code] = q
        return RedirectResponse(f"{q['redirect_uri']}?code={code}&state={q['state']}&iss={base}")

    async def token(req):
        f = dict(await req.form())
        st["grants"].append(f["grant_type"])
        if f["grant_type"] == "authorization_code":
            q = st["codes"].pop(f["code"])
            want = base64.urlsafe_b64encode(hashlib.sha256(f["code_verifier"].encode()).digest()).decode().rstrip("=")
            assert want == q["code_challenge"]
        elif f["refresh_token"] not in st["refresh"]:
            return JSONResponse({"error": "invalid_grant"}, 400)
        at, rt = secrets.token_hex(8), secrets.token_hex(8)
        st["access"].add(at)
        st["refresh"].add(rt)
        return JSONResponse({"access_token": at, "refresh_token": rt, "token_type": "Bearer", "expires_in": 3600})

    async def mcp(req):
        if req.headers.get("authorization", "").removeprefix("Bearer ") not in st["access"]:
            return Response(status_code=401, headers={"WWW-Authenticate":
                            f'Bearer scope="{" ".join(SCOPES)}", resource_metadata="{base}/.well-known/oauth-protected-resource/mcp"'})
        if req.method != "POST":
            return Response(status_code=405)
        m = await req.json()
        if "id" not in m:
            return Response(status_code=202)
        tool = lambda n: {"name": n, "description": n, "inputSchema": {"type": "object"}}  # noqa: E731
        res = {"initialize": {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}},
                              "serverInfo": {"name": "falso", "version": "1"}},
               "tools/list": {"tools": [tool(n) for n in ("get_portfolio", "get_stock_price", "simulate_order",
                                                          "create_stock_order", "cancel_order")]},
               "tools/call": {"content": [{"type": "text", "text": "10 SQM-B"}]}}[m["method"]]
        return JSONResponse({"jsonrpc": "2.0", "id": m["id"], "result": res})

    app = Starlette(routes=[
        Route("/.well-known/oauth-protected-resource/mcp", prm), Route("/.well-known/oauth-authorization-server", asm),
        Route("/authorize", authorize), Route("/oauth2/token", token, methods=["POST"]),
        Route("/mcp", mcp, methods=["GET", "POST", "DELETE"])])
    return uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))


@pytest.fixture
def svc(monkeypatch, tmp_path):
    from src import mcp_oauth
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    st = {"codes": {}, "access": set(), "refresh": set(), "grants": [], "authorize": None}
    server = _fake(port, st)
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    monkeypatch.setattr(mcp_oauth, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(mcp_oauth, "READ_ONLY_HOSTS", {"127.0.0.1"})
    monkeypatch.setattr(mcp_oauth, "CLIENT_METADATA_URL", "https://ejemplo.test/oauth/ruffs.json")
    yield SimpleNamespace(url=f"http://127.0.0.1:{port}/mcp", st=st, o=mcp_oauth, dir=tmp_path)
    server.should_exit = True
    t.join(5)


async def _login(m, svc, sid="trii"):
    """Lo que hace el navegador: abrir la página y volver con el código."""
    import httpx
    url = await svc.o.start(m, sid, "trii", svc.url)
    async with httpx.AsyncClient() as c:
        back = (await c.get(url)).headers["location"]
    return {k: v[0] for k, v in parse_qs(urlparse(back).query).items()}


def test_full_login_read_only_and_survives_restart(svc):
    from src.mcp_manager import McpManager

    async def run():
        m = McpManager()
        # Sin sesión: pide autorizar, no es un error.
        assert await m.connect_server("trii", "trii", "http", url=svc.url) is False
        assert m.get_server_status("trii")["status"] == "needs_oauth"

        r = await svc.o.finish(m, await _login(m, svc))
        assert r["connected"], r
        assert svc.st["authorize"]["scope"] == "portfolio:read market:read"   # nunca los de órdenes
        assert svc.st["authorize"]["client_id"] == svc.o.CLIENT_METADATA_URL
        names = {t["name"] for t in m.get_all_tools()}
        assert names == {"get_portfolio", "get_stock_price", "simulate_order"}
        out = await m.call_tool("mcp__trii__get_portfolio", {})
        assert "SQM-B" in json.dumps(out)
        await m.disconnect_server("trii")

        # Guardado cifrado.
        saved = next((svc.dir / "mcp_oauth").glob("*.json")).read_text()
        assert not any(tok in saved for tok in svc.st["access"] | svc.st["refresh"])

        # RUFFS se reinicia con el permiso vencido: se renueva solo, sin pedir nada.
        store = svc.o.TokenStore("trii", svc.url)
        store.save(expires_at=time.time() - 10)
        m2 = McpManager()
        assert await m2.connect_server("trii", "trii", "http", url=svc.url) is True
        assert svc.st["grants"] == ["authorization_code", "refresh_token"]
        await m2.disconnect_server("trii")

        # Si el usuario revoca el acceso en el servicio, vuelve a pedir autorización.
        svc.st["access"].clear(), svc.st["refresh"].clear()
        m3 = McpManager()
        assert await m3.connect_server("trii", "trii", "http", url=svc.url) is False
        assert m3.get_server_status("trii")["status"] == "needs_oauth"

        # Al quitar el servidor se borra el permiso.
        svc.o.forget("trii", svc.url)
        assert not list((svc.dir / "mcp_oauth").glob("*.json"))
    asyncio.run(run())


def test_callback_rejects_forged_reused_and_denied(svc):
    from src.mcp_manager import McpManager

    async def run():
        m = McpManager()
        good = await _login(m, svc)
        for bad in ({}, {"code": "x"}, {"code": "x", "state": "inventado"}, {**good, "iss": "https://otro.example"}):
            with pytest.raises(ValueError):
                await svc.o.finish(m, bad)
        assert (await svc.o.finish(m, good))["connected"]
        with pytest.raises(ValueError):
            await svc.o.finish(m, good)               # un solo uso
        await m.disconnect_server("trii")
        svc.o.forget("trii", svc.url)
        denied = await _login(m, svc)
        with pytest.raises(ValueError, match="no dio la autorización"):
            await svc.o.finish(m, {"error": "access_denied", "state": denied["state"]})
        assert m.get_server_status("trii").get("status") != "connected"
    asyncio.run(run())


def test_abandoned_login_can_be_retried(svc, monkeypatch):
    """Cerrar la página del servicio sin terminar no esconde «Autorizar»."""
    from src.mcp_manager import McpManager

    async def run():
        m = McpManager()
        await svc.o.start(m, "trii", "trii", svc.url)
        assert m.get_server_status("trii")["status"] == "needs_oauth"
        assert (await svc.o.finish(m, await _login(m, svc)))["connected"]     # segundo intento
        await m.disconnect_server("trii")
        svc.o.forget("trii", svc.url)
        monkeypatch.setattr(svc.o, "AUTH_TIMEOUT", 0.3)                       # vence solo
        await svc.o.start(m, "trii", "trii", svc.url)
        await asyncio.sleep(1)
        assert m.get_server_status("trii")["status"] == "needs_oauth" and not svc.o._flows
    asyncio.run(run())


def test_trii_is_read_only_and_hidden_until_published(monkeypatch):
    from src import mcp_oauth as o
    assert o.is_read_only("https://mcp.trii.ws/mcp") and not o.CLIENT_METADATA_URL
    assert o.allowed_scopes("https://mcp.otro.com/mcp", "a:write") == "a:write"
    assert f'"{o.CALLBACK_PATH}"' in (ROOT / "app.py").read_text("utf-8")
    if not (ROOT / "src" / "mcp_catalog.py").exists():
        return
    from src import mcp_catalog, ruffs_config
    # Sin su ficha pública, trii rechaza a RUFFS: no se ofrece un botón que no sirve.
    assert not any(x["key"] == "trii" for x in mcp_catalog.catalog())
    monkeypatch.setattr(ruffs_config, "MCP_CLIENT_METADATA_URL", "https://ejemplo.test/ruffs.json")
    e = next(x for x in mcp_catalog.catalog() if x["key"] == "trii")
    assert e["transport"] == "http" and not e.get("enabled")
