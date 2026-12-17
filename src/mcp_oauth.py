"""RUFFS: inicio de sesión (OAuth) en servidores MCP remotos, como el de trii.

Cómo funciona:
1. RUFFS intenta conectar. Si el servidor pide autorización, queda en estado
   «needs_oauth» y Ajustes → Integraciones muestra «Autorizar».
2. Al pulsarlo, se abre la página del propio servicio (trii, etc.). El usuario
   inicia sesión AHÍ: RUFFS nunca ve su contraseña.
3. El servicio vuelve a ``/api/mcp/oauth/remote-callback`` con un código de un
   solo uso, atado a un ``state`` aleatorio, y RUFFS lo cambia por un permiso.

El permiso se guarda cifrado en data/mcp_oauth/ y se renueva solo. Se borra al
quitar el servidor de Ajustes.

Servicios de dinero (``READ_ONLY_HOSTS``): RUFFS pide solo permisos de lectura y
esconde las herramientas que envían o cancelan órdenes. El usuario opera él mismo.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import parse_qs, urlparse

from mcp.client.auth import OAuthClientProvider
from mcp.shared.auth import (OAuthClientInformationFull, OAuthClientMetadata, OAuthMetadata, OAuthToken,
                             ProtectedResourceMetadata)

from src.constants import DATA_DIR
from src.ruffs_config import MCP_CLIENT_METADATA_URL
from src.secret_storage import decrypt, encrypt

logger = logging.getLogger(__name__)

CALLBACK_PATH = "/api/mcp/oauth/remote-callback"
AUTH_TIMEOUT = 300.0        # lo que tiene el usuario para iniciar sesión
READ_ONLY_HOSTS = {"mcp.trii.ws"}
# Identidad de RUFFS para los servicios que no registran clientes al vuelo
# (trii): una ficha pública en una dirección fija. Vacía = no publicada todavía.
CLIENT_METADATA_URL = MCP_CLIENT_METADATA_URL or None

_ORDER_TOOL = re.compile(r"(create|send|submit|place|cancel|execute|confirm|buy|sell|enviar|crear|cancelar|"
                         r"confirmar|comprar|vender)", re.I)
_ORDER_NOUN = re.compile(r"(order|orden|trade|buy|sell|comprar|vender)", re.I)


class AuthorizationRequired(Exception):
    """El servidor pide que el usuario inicie sesión."""


class _QuietAuth(logging.Filter):
    """Que falte iniciar sesión no es un fallo: sin volcado de error en la consola."""

    def filter(self, record: logging.LogRecord) -> bool:
        return not (record.exc_info and isinstance(record.exc_info[1], AuthorizationRequired))


logging.getLogger("mcp.client.auth.oauth2").addFilter(_QuietAuth())


# ─── Solo lectura en servicios de dinero ─────────────────────────────────────

def is_read_only(url: Optional[str]) -> bool:
    return (urlparse(url or "").hostname or "").lower() in READ_ONLY_HOSTS


def allowed_scopes(url: str, scope: Optional[str]) -> Optional[str]:
    if not scope or not is_read_only(url):
        return scope
    return " ".join(s for s in scope.split() if s.endswith(":read"))


def visible_tools(url: str, tools: List[Any]) -> List[Any]:
    """Quita las herramientas que operan. Las de consulta y simulación se quedan."""
    if not is_read_only(url):
        return tools
    out = []
    for t in tools:
        notes = getattr(t, "annotations", None)
        if getattr(notes, "readOnlyHint", None) is True:
            out.append(t)
            continue
        if getattr(notes, "destructiveHint", None) is True:
            continue
        if _ORDER_TOOL.search(t.name) and _ORDER_NOUN.search(t.name):
            continue
        out.append(t)
    return out


# ─── Permisos guardados ──────────────────────────────────────────────────────

class TokenStore:
    """Un archivo cifrado por servidor. Solo vale para la misma URL."""

    def __init__(self, server_id: str, url: str):
        safe = re.sub(r"[^A-Za-z0-9_\-]", "_", server_id)
        self.path = os.path.join(DATA_DIR, "mcp_oauth", f"remote_{safe}.json")
        self.url = url

    def load(self) -> Dict[str, Any]:
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.loads(decrypt(f.read()) or "{}")
        except (OSError, ValueError):
            return {}
        return data if data.get("url") == self.url else {}

    def save(self, **fields: Any) -> None:
        data = {**self.load(), "url": self.url, **fields}
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(encrypt(json.dumps(data)))
        os.replace(tmp, self.path)

    def clear(self) -> None:
        try:
            os.remove(self.path)
        except OSError:
            pass

    async def get_tokens(self) -> Optional[OAuthToken]:
        t = self.load().get("tokens")
        return OAuthToken.model_validate(t) if t else None

    async def set_tokens(self, tokens: OAuthToken) -> None:
        old = self.load().get("tokens") or {}
        new = tokens.model_dump(mode="json", exclude_none=True)
        # Algunos servicios no repiten el permiso de renovación al renovar.
        if not new.get("refresh_token") and old.get("refresh_token"):
            new["refresh_token"] = tokens.refresh_token = old["refresh_token"]
        self.save(tokens=new, expires_at=time.time() + tokens.expires_in if tokens.expires_in else None)

    async def get_client_info(self) -> Optional[OAuthClientInformationFull]:
        c = self.load().get("client")
        return OAuthClientInformationFull.model_validate(c) if c else None

    async def set_client_info(self, info: OAuthClientInformationFull) -> None:
        self.save(client=info.model_dump(mode="json", exclude_none=True))


# ─── Un inicio de sesión en curso ────────────────────────────────────────────

class Flow:
    """Espera a que el usuario autorice. Se crea al pulsar «Autorizar»."""

    def __init__(self, server_id: str):
        loop = asyncio.get_running_loop()
        self.server_id = server_id
        self.auth_url: asyncio.Future = loop.create_future()
        self.code: asyncio.Future = loop.create_future()
        self.state = ""
        self.issuer = ""
        self.task: Optional[asyncio.Task] = None
        self.active = True

    async def on_redirect(self, url: str) -> None:
        self.state = (parse_qs(urlparse(url).query).get("state") or [""])[0]
        if not self.auth_url.done():
            self.auth_url.set_result(url)

    async def on_callback(self) -> tuple[str, Optional[str]]:
        try:
            return await asyncio.wait_for(self.code, AUTH_TIMEOUT)
        except asyncio.TimeoutError:
            raise AuthorizationRequired("El inicio de sesión venció") from None

    def close(self) -> None:
        self.active = False
        for fut in (self.auth_url, self.code):
            if not fut.done():
                fut.cancel()
        if _flows.get(self.server_id) is self:
            _flows.pop(self.server_id, None)


_flows: Dict[str, Flow] = {}


class RemoteProvider(OAuthClientProvider):
    """El cliente OAuth del SDK de MCP, más: recordar el vencimiento y las
    direcciones del servicio entre reinicios (sin eso no podía renovar el
    permiso y habría que iniciar sesión en cada arranque) y pedir solo lectura
    donde corresponde."""

    def __init__(self, server_id: str, url: str, flow: Optional[Flow], on_needed: Callable[[], None]):
        from core.constants import server_port
        self._store = TokenStore(server_id, url)
        self._flow = flow
        self._on_needed = on_needed
        super().__init__(
            server_url=url,
            client_metadata=OAuthClientMetadata(
                client_name="RUFFS",
                redirect_uris=[f"http://localhost:{server_port()}{CALLBACK_PATH}"],
                grant_types=["authorization_code", "refresh_token"],
                response_types=["code"],
                token_endpoint_auth_method="none",
            ),
            storage=self._store,
            redirect_handler=self._redirect,
            callback_handler=self._callback,
            client_metadata_url=CLIENT_METADATA_URL,
        )

    async def _redirect(self, url: str) -> None:
        # También con el inicio de sesión abierto: si el usuario cierra esa página
        # sin terminar, «Autorizar» tiene que seguir a la vista.
        self._on_needed()
        if not self._flow or not self._flow.active:
            raise AuthorizationRequired("Falta iniciar sesión en el servicio")
        meta = self.context.oauth_metadata
        self._flow.issuer = str(meta.issuer).rstrip("/") if meta else ""
        await self._flow.on_redirect(url)

    async def _callback(self) -> tuple[str, Optional[str]]:
        assert self._flow is not None
        return await self._flow.on_callback()

    async def _initialize(self) -> None:
        await super()._initialize()
        saved = self._store.load()
        self.context.token_expiry_time = saved.get("expires_at")
        try:
            if saved.get("metadata"):
                self.context.oauth_metadata = OAuthMetadata.model_validate(saved["metadata"])
            if saved.get("resource"):
                self.context.protected_resource_metadata = ProtectedResourceMetadata.model_validate(saved["resource"])
        except ValueError:
            logger.debug("mcp_oauth: datos guardados del servicio no válidos; se vuelven a pedir")

    async def _perform_authorization(self):
        self.context.client_metadata.scope = allowed_scopes(self.context.server_url, self.context.client_metadata.scope)
        return await super()._perform_authorization()

    async def _handle_token_response(self, response) -> None:
        await super()._handle_token_response(response)
        c = self.context
        self._store.save(
            metadata=c.oauth_metadata.model_dump(mode="json", exclude_none=True) if c.oauth_metadata else None,
            resource=(c.protected_resource_metadata.model_dump(mode="json", exclude_none=True)
                      if c.protected_resource_metadata else None))


async def start(manager, server_id: str, name: str, url: str) -> str:
    """Empieza el inicio de sesión y devuelve la dirección que debe abrir el
    usuario ("" si el servidor ya estaba autorizado y conectó)."""
    old = _flows.get(server_id)
    if old:
        old.close()
        if old.task:
            old.task.cancel()
    await manager.disconnect_server(server_id)
    flow = Flow(server_id)
    _flows[server_id] = flow

    async def _run() -> bool:
        try:
            return await manager.connect_server(server_id=server_id, name=name, transport="http", url=url,
                                                oauth_flow=flow)
        finally:
            flow.close()

    flow.task = asyncio.create_task(_run())
    await asyncio.wait({flow.task, flow.auth_url}, timeout=40, return_when=asyncio.FIRST_COMPLETED)
    if flow.auth_url.done() and not flow.auth_url.cancelled():
        return flow.auth_url.result()
    if flow.task.done() and not flow.task.cancelled() and flow.task.result():
        return ""
    flow.task.cancel()
    flow.close()
    raise RuntimeError(manager.get_server_status(server_id).get("error")
                       or "El servicio no respondió al pedir la autorización.")


async def finish(manager, params: Dict[str, str]) -> Dict[str, Any]:
    """Vuelta del servicio. El ``state`` de un solo uso identifica la sesión."""
    state = params.get("state") or ""
    flow = next((f for f in _flows.values() if f.state and f.state == state), None) if state else None
    if not flow or flow.code.done():
        raise ValueError("Esta autorización ya se usó o venció. Vuelve a pulsar «Autorizar» en Ajustes → Integraciones.")
    iss = (params.get("iss") or "").rstrip("/")
    if iss and flow.issuer and iss != flow.issuer:
        raise ValueError("La respuesta no viene del servicio esperado; no se autorizó nada.")
    if params.get("error") or not params.get("code"):
        if flow.task:
            flow.task.cancel()
        flow.close()
        detail = params.get("error_description") or params.get("error") or "no llegó el código"
        raise ValueError(f"El servicio no dio la autorización: {detail}")
    flow.code.set_result((params["code"], state))
    ok = False
    if flow.task:
        try:
            ok = await asyncio.wait_for(asyncio.shield(flow.task), 60)
        except asyncio.TimeoutError:
            ok = False
    return {"server_id": flow.server_id, "connected": bool(ok), **manager.get_server_status(flow.server_id)}


def forget(server_id: str, url: Optional[str]) -> None:
    """Borra el permiso guardado (al quitar el servidor)."""
    flow = _flows.get(server_id)
    if flow:
        if flow.task:
            flow.task.cancel()
        flow.close()
    TokenStore(server_id, url or "").clear()
