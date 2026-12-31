"""RUFFS: rutas de «Olvidé mi contraseña» (la lógica está en core/recovery.py)."""

import asyncio
import secrets
import subprocess
import time
from typing import Any, Dict, Optional
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from core import identidad_sistema
from core.auth import AuthManager
from core.recovery import RecoveryError, RecoveryManager
from routes.auth_routes import SESSION_COOKIE
from src.rate_limiter import RateLimiter

#: Rutas que se usan sin haber iniciado sesión (app.py las deja pasar).
RUTAS_SIN_SESION = (
    "/api/auth/recovery/options",
    "/api/auth/recovery/code",
    "/api/auth/recovery/device/start",
    "/api/auth/recovery/device/status",
    "/api/auth/recovery/reset",
)

# Un proxy o túnel (cloudflared, nginx, Tailscale Serve…) se conecta desde 127.0.0.1:
# estas cabeceras delatan que quien pide está en otro sitio.
_DE_UN_PROXY = ("cf-connecting-ip", "cf-ray", "cf-visitor", "x-forwarded-for", "x-forwarded-host",
                "x-forwarded-proto", "x-real-ip", "forwarded", "tailscale-user-login")
_LOCALES = ("127.0.0.1", "::1", "localhost")
ESPERA_VENTANA = 120  # segundos para responder a la ventana del sistema


def es_este_equipo(request: Request) -> bool:
    """Petición directa desde un navegador de este mismo equipo y de la propia página de RUFFS."""
    if (request.client.host if request.client else "") not in ("127.0.0.1", "::1"):
        return False
    if any(request.headers.get(h) for h in _DE_UN_PROXY):
        return False
    if (request.url.hostname or "") not in _LOCALES:  # DNS apuntado a 127.0.0.1 por otra web
        return False
    origen = request.headers.get("origin")
    return not origen or (urlsplit(origen).hostname or "") in _LOCALES


class CodeBody(BaseModel):
    username: str = Field(max_length=200)
    code: str = Field(max_length=100)


class ResetBody(BaseModel):
    ticket: str = Field(max_length=100)
    username: str = Field(max_length=200)
    new_password: str = Field(max_length=1000)
    totp_code: str = Field("", max_length=20)
    remove_totp: bool = False


class StatusBody(BaseModel):
    id: str = Field(max_length=100)


class OwnPasswordBody(BaseModel):
    password: str = Field(max_length=1000)
    totp_code: str = Field("", max_length=20)


def setup_recovery_routes(auth_manager: AuthManager) -> APIRouter:
    router = APIRouter(prefix="/api/auth", tags=["auth"])
    rec = RecoveryManager(auth_manager)
    lim_codigo = RateLimiter(max_requests=10, window_seconds=600)
    lim_todos = RateLimiter(max_requests=60, window_seconds=600)
    lim_equipo = RateLimiter(max_requests=6, window_seconds=300)
    lim_guardar = RateLimiter(max_requests=20, window_seconds=600)
    lim_propia = RateLimiter(max_requests=10, window_seconds=600)
    ventana: Dict[str, Any] = {}  # la única ventana del sistema abierta a la vez

    def _error(e: RecoveryError) -> JSONResponse:
        return JSONResponse(status_code=e.estado, content={"detail": str(e), "reason": e.clave})

    def _limite(lim: RateLimiter, clave: str) -> None:
        if not lim.check(clave):
            raise HTTPException(429, "Demasiados intentos. Espera unos minutos.")

    def _ip(request: Request) -> str:
        return request.client.host if request.client else ""

    def _usuario(request: Request) -> str:
        u = auth_manager.get_username_for_token(request.cookies.get(SESSION_COOKIE))
        if not u:
            raise HTTPException(401, "Not authenticated")
        return u

    async def _confirmar_identidad(request: Request, body: OwnPasswordBody) -> str:
        """Con la sesión abierta no basta: se pide otra vez la contraseña (y la 2FA)."""
        u = _usuario(request)
        _limite(lim_propia, u)
        if not await asyncio.to_thread(auth_manager.verify_password, u, body.password):
            raise HTTPException(400, "Current password is incorrect")
        if auth_manager.totp_enabled(u) and not await asyncio.to_thread(
                auth_manager.totp_verify, u, body.totp_code):
            raise HTTPException(400, "Invalid 2FA code")
        return u

    # ── Sin sesión: pantalla de acceso ───────────────────────────────────────

    @router.get("/recovery/options")
    async def options(request: Request):
        m = identidad_sistema.metodo() if es_este_equipo(request) else None
        return {"device": m}

    @router.post("/recovery/device/start")
    async def device_start(request: Request):
        if not es_este_equipo(request) or not identidad_sistema.metodo():
            raise HTTPException(403, "Esto solo se puede hacer en el equipo donde está instalado RUFFS.")
        _limite(lim_equipo, "equipo")
        previa = ventana.get("proc")
        if previa is not None and identidad_sistema.se_puede_reusar(previa):
            proc = previa
        else:
            if previa is not None:
                identidad_sistema.cerrar(previa)
            try:
                proc = await asyncio.to_thread(identidad_sistema.lanzar)
            except (OSError, subprocess.SubprocessError):
                raise HTTPException(500, "No se pudo abrir la ventana del sistema.")
        ventana.clear()
        ventana.update(id=secrets.token_urlsafe(24), proc=proc, vence=time.monotonic() + ESPERA_VENTANA)
        return {"id": ventana["id"], "seconds": ESPERA_VENTANA}

    @router.post("/recovery/device/status")
    async def device_status(body: StatusBody, request: Request):
        if not es_este_equipo(request) or not ventana.get("id") or not secrets.compare_digest(
                body.id.encode(), ventana["id"].encode()):
            return {"state": "expired"}
        proc: subprocess.Popen = ventana["proc"]
        # Fuera de plazo no vale ni una aprobación. El proceso se conserva por si se vuelve a pedir.
        if time.monotonic() >= ventana["vence"]:
            ventana["id"] = None
            return {"state": "expired"}
        codigo: Optional[int] = proc.poll()
        if codigo is None:
            return {"state": "waiting"}
        ventana.clear()  # el resultado se entrega una sola vez
        if codigo == identidad_sistema.APROBADO:
            return {"state": "approved", **rec.permiso_del_equipo()}
        return {"state": "denied" if codigo == identidad_sistema.RECHAZADO else "unavailable"}

    @router.post("/recovery/code")
    async def redeem_code(body: CodeBody, request: Request):
        _limite(lim_codigo, _ip(request))
        _limite(lim_todos, "todos")
        try:
            return rec.canjear(body.username, body.code)
        except RecoveryError as e:
            return _error(e)

    @router.post("/recovery/reset")
    async def reset(body: ResetBody, request: Request):
        _limite(lim_guardar, _ip(request))
        try:
            r = await asyncio.to_thread(rec.restablecer, body.ticket, body.username, body.new_password,
                                        body.totp_code, body.remove_totp)
        except RecoveryError as e:
            return _error(e)
        return {"ok": True, **r}

    # ── Con sesión: Ajustes → Cuenta ─────────────────────────────────────────

    @router.get("/recovery/status")
    async def status(request: Request):
        return rec.estado(_usuario(request))

    @router.post("/recovery/codes")
    async def create_codes(body: OwnPasswordBody, request: Request):
        u = await _confirmar_identidad(request, body)
        return {"codes": await asyncio.to_thread(rec.crear_codigos, u)}

    @router.post("/recovery/notice-seen")
    async def notice_seen(request: Request):
        rec.aviso_visto(_usuario(request))
        return {"ok": True}

    @router.post("/users/{username}/recovery-code")
    async def admin_code(username: str, body: OwnPasswordBody, request: Request):
        """Un administrador ayuda a otra cuenta; confirma con su propia contraseña."""
        if not auth_manager.is_admin(_usuario(request)):
            raise HTTPException(403, "Admin only")
        admin = await _confirmar_identidad(request, body)
        username = username.strip().lower()
        if username == admin or username not in auth_manager.users:
            raise HTTPException(404, "User not found")
        return {"code": await asyncio.to_thread(rec.crear_codigo_admin, username, admin), "minutes": 15}

    return router
