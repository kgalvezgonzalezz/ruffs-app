"""
routes/armario_routes.py - RUFFS: API de la app del closet virtual (/armario).

Usa el mismo almacén que el MCP del armario (mcp_servers/armario/store.py), así
lo que guardas en el chat aparece en la app y al revés. Todas las rutas quedan
tras el login de RUFFS (AuthMiddleware).
"""

from __future__ import annotations

import logging
import os
from typing import Any, Dict, List, Optional, Union

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from mcp_servers.armario import estilistas, generador, store, tryon

logger = logging.getLogger(__name__)

_MIME = {"jpg": "image/jpeg", "png": "image/png", "webp": "image/webp"}


class EditarPrenda(BaseModel):
    nombre: Optional[str] = Field(None, max_length=80)
    categoria: Optional[str] = Field(None, max_length=40)
    color: Optional[str] = Field(None, max_length=40)
    notas: Optional[str] = Field(None, max_length=300)
    lado: Optional[str] = Field(None, max_length=12)
    tipo: Optional[str] = Field(None, max_length=20)
    ajuste: Optional[Dict[str, float]] = None
    deseo: Optional[bool] = None          # False: pasarla de la lista de deseos a tu armario
    precio: Optional[Union[float, str]] = None   # lista de deseos; 0 o "" lo quita
    moneda: Optional[str] = Field(None, max_length=8)


class Probar(BaseModel):
    prendas: List[str] = Field(..., min_length=1, max_length=20)
    seed: int = 42
    nueva: bool = False
    accesorios_ia: bool = False
    fondo_limpio: bool = True
    por_dentro: bool = False
    abrochado: Optional[bool] = None     # chaqueta/abrigo: True abrochada, False abierta, None como en la foto


class VistaRealista(BaseModel):
    motor: Optional[str] = Field(None, pattern="^(auto|ruffs|hf)$")
    modelo: Optional[str] = Field(None, max_length=120)


def _estado_vista() -> Dict[str, Any]:
    v = store.vista_realista()
    modelos = []
    for m in generador.MODELOS + (({"id": v["modelo"], "nombre": v["modelo"].split("/")[-1], "nota": "elegido por ti",
                                    "usd_pose": None},) if v["modelo"] not in {x["id"] for x in generador.MODELOS} else ()):
        ok, por_que = generador.disponible(m["id"])
        modelos.append({**m, "disponible": ok, "por_que": "" if ok else por_que[:200]})
    activo = next((m for m in modelos if m["id"] == v["modelo"]), None)
    usa = "ruffs" if v["motor"] == "ruffs" or (v["motor"] == "auto" and activo and activo["disponible"]) else "hf"
    return {**v, "modelos": modelos, "usa": usa, "poses": len(generador.POSES)}


class NuevoOutfit(BaseModel):
    nombre: str = Field("Outfit", max_length=80)
    prendas: List[str] = Field(..., min_length=1, max_length=20)
    resultado: str = Field("", max_length=80)
    por_dentro: bool = False
    abrochado: Optional[bool] = None


class TokenHF(BaseModel):
    token: str = Field(..., max_length=200)


def _cuenta_hf(token: str) -> str:
    """Comprueba el token con Hugging Face y devuelve el nombre de la cuenta."""
    import httpx

    try:
        r = httpx.get("https://huggingface.co/api/whoami-v2", headers={"Authorization": "Bearer " + token},
                      timeout=12)
    except httpx.HTTPError as e:
        raise HTTPException(502, "No pude comprobar el token: sin conexión con Hugging Face (%s)." % type(e).__name__)
    if r.status_code in (401, 403):
        raise HTTPException(400, "Hugging Face no aceptó ese token. Revisa que lo copiaste completo.")
    if r.status_code >= 400:
        raise HTTPException(502, "Hugging Face respondió %s; prueba de nuevo en un rato." % r.status_code)
    try:
        datos = r.json()
    except ValueError:
        datos = {}
    return str(datos.get("name") or datos.get("fullname") or "tu cuenta")


class SpacePropio(BaseModel):
    rol: str = Field(..., pattern="^(leffa|kontext|idm)$")
    space: str = Field("", max_length=200)


class SoloMisSpaces(BaseModel):
    solo: bool


def _revisar_space(space: str, token: str, cuenta: str) -> Dict[str, Any]:
    """Pregunta a Hugging Face por el Space: si existe, de quién es, si es privado y qué hardware tiene."""
    import httpx

    try:
        r = httpx.get("https://huggingface.co/api/spaces/" + space,
                      headers={"Authorization": "Bearer " + token} if token else {}, timeout=12)
    except httpx.HTTPError as e:
        raise HTTPException(502, "No pude revisar el Space: sin conexión con Hugging Face (%s)." % type(e).__name__)
    if r.status_code in (401, 403, 404):
        raise HTTPException(400, "No encuentro el Space %s con tu cuenta. Revisa el nombre y que tu token sea "
                                 "de esa cuenta." % space)
    if r.status_code >= 400:
        raise HTTPException(502, "Hugging Face respondió %s; prueba de nuevo en un rato." % r.status_code)
    d = r.json() if r.content else {}
    runtime = d.get("runtime") or {}
    hw = (runtime.get("hardware") or {})
    hardware = hw.get("current") or hw.get("requested") or ""
    avisos = []
    autor = str(d.get("author") or space.split("/")[0])
    if cuenta and autor.lower() != cuenta.lower():
        raise HTTPException(400, "Ese Space es de %s, no de tu cuenta (%s): tus fotos irían a su dueño. Toca "
                                 "«Duplicar ↗» para tener uno tuyo y pega su nombre." % (autor, cuenta))
    if not d.get("private"):
        avisos.append("El Space es público: cualquiera puede usarlo y ver su código. Déjalo privado en su "
                      "Settings → Change visibility.")
    if hardware and not str(hardware).startswith(("zero", "t4", "a10", "a100", "l4", "l40", "h100", "gpu")):
        avisos.append("Está en %s (sin GPU): no va a poder vestirte. Elige «ZeroGPU» en su Settings → Space "
                      "hardware (una cuenta gratis lo permite desde los 30 días)." % hardware)
    etapa = str(runtime.get("stage") or "")
    if etapa in ("RUNTIME_ERROR", "BUILD_ERROR", "CONFIG_ERROR"):
        avisos.append("El Space tiene un error (%s): ábrelo en Hugging Face para ver qué falta (para FLUX.1 "
                      "Kontext suele ser aceptar su licencia y agregar el secreto HF_TOKEN)." % etapa)
    return {"space": space, "autor": autor, "privado": bool(d.get("private")), "hardware": hardware,
            "etapa": etapa, "avisos": avisos}


class AvatarOculto(BaseModel):
    oculto: bool


class PrefEstilistas(BaseModel):
    siempre: Optional[List[str]] = Field(None, max_length=len(store.CATEGORIAS))
    nota: Optional[str] = Field(None, max_length=600)


class MensajeChat(BaseModel):
    rol: str = Field(..., pattern="^(usuario|estilista)$")
    texto: str = Field(..., max_length=4000)


class Chat(BaseModel):
    estilista: str = Field(..., max_length=40)
    mensajes: List[MensajeChat] = Field(..., min_length=1, max_length=60)
    puestas: List[str] = Field(default_factory=list, max_length=20)


async def conversar(owner: Optional[str], req: Chat) -> Dict[str, Any]:
    """Una respuesta del estilista con el modelo que el usuario configuró en RUFFS."""
    from src.endpoint_resolver import resolve_endpoint
    from src.llm_core import llm_call_async
    from src.text_helpers import strip_think

    try:
        estilistas.obtener(req.estilista)
    except KeyError as e:
        raise HTTPException(404, e.args[0])
    url, model, headers = resolve_endpoint("default", owner=owner)
    if not url or not model:
        raise HTTPException(503, "No hay un modelo configurado en RUFFS. Elige uno en Ajustes → Modelos.")
    prendas = await run_in_threadpool(store.listar_prendas)
    hay_avatar = bool(await run_in_threadpool(store.obtener_avatar))
    pref = await run_in_threadpool(store.preferencias_estilistas)
    msgs = estilistas.mensajes(req.estilista, [m.model_dump() for m in req.mensajes], prendas, req.puestas,
                               hay_avatar, preferencias=pref)
    # Los modelos que «piensan» (p. ej. DeepSeek V4 en OpenRouter) gastaban los 900 tokens razonando y la
    # respuesta llegaba vacía. Más margen, razonamiento corto y sin devolverlo; si igual llega vacía, un
    # segundo intento con más espacio.
    extra = {"reasoning": {"effort": "low", "exclude": True}} if "openrouter.ai" in (url or "") else None
    limpio = ""
    for intento, tope in enumerate((2400, 4800)):
        try:
            crudo = await llm_call_async(url, model, msgs, temperature=0.7, max_tokens=tope, headers=headers,
                                         prompt_type="armario_estilista", extra_body=extra)
        except Exception as e:  # noqa: BLE001
            logger.warning("Estilista %s: %s", req.estilista, e)
            raise HTTPException(502, "El modelo no respondió: %s" % str(e)[:200])
        limpio = strip_think(crudo or "").strip()
        if limpio:
            break
        logger.warning("Estilista %s: respuesta vacía de %s (intento %d, max_tokens=%d)", req.estilista, model,
                       intento + 1, tope)
    limpio, paletas = estilistas.separar_paletas(limpio)
    if not estilistas.pide_paleta([m.model_dump() for m in req.mensajes]):
        paletas = []                      # la imagen de la paleta, solo cuando la piden
    texto, outfit = estilistas.separar_outfit(limpio, prendas, pref["siempre"], req.puestas)
    if not texto and not outfit and not paletas:
        raise HTTPException(502, "El modelo respondió vacío. Prueba de nuevo.")
    if paletas and not texto:
        texto = "Esta es la paleta que te aconsejo:"
    return {"texto": texto, "outfit": outfit, "por_dentro": estilistas.por_dentro_de(limpio),
            "abrochado": estilistas.abrochado_de(limpio), "paletas": paletas, "modelo": model}


async def _leer(archivo: UploadFile) -> bytes:
    datos = await archivo.read(store.MAX_BYTES + 1)
    if not datos:
        raise HTTPException(400, "El archivo está vacío.")
    if len(datos) > store.MAX_BYTES:
        raise HTTPException(413, "La imagen pesa más de 15 MB.")
    return datos


def setup_armario_routes() -> APIRouter:
    router = APIRouter(prefix="/api/armario", tags=["armario"])

    @router.get("/estado")
    async def estado() -> Dict[str, Any]:
        datos = await run_in_threadpool(store.estado)
        datos["probador_disponible"] = tryon.disponible()
        return datos

    @router.get("/hf")
    async def hf_estado() -> Dict[str, Any]:
        return await run_in_threadpool(store.estado_hf)

    @router.post("/hf")
    async def hf_conectar(request: Request, req: TokenHF) -> Dict[str, Any]:
        from core.middleware import require_admin

        require_admin(request)
        token = req.token.strip()
        if not store.token_valido(token):
            raise HTTPException(400, "Eso no parece un token de Hugging Face: empieza con hf_.")
        cuenta = await run_in_threadpool(_cuenta_hf, token)
        await run_in_threadpool(store.guardar_hf, token, cuenta)
        return await run_in_threadpool(store.estado_hf)

    @router.post("/spaces")
    async def space_propio(request: Request, req: SpacePropio) -> Dict[str, Any]:
        from core.middleware import require_admin

        require_admin(request)
        if not req.space.strip():
            await run_in_threadpool(store.guardar_space, req.rol, "")
            return {**await run_in_threadpool(store.estado_hf), "revision": None}
        try:
            space = store.normalizar_space(req.space)
        except ValueError as e:
            raise HTTPException(400, str(e))
        token = (os.environ.get("HF_TOKEN") or os.environ.get("HUGGINGFACE_TOKEN") or "").strip() or store.hf_token()
        if not token:
            raise HTTPException(400, "Primero conecta tu cuenta de Hugging Face (arriba en esta ventana).")
        revision = await run_in_threadpool(_revisar_space, space, token, store.estado_hf().get("cuenta") or "")
        await run_in_threadpool(store.guardar_space, req.rol, space)
        return {**await run_in_threadpool(store.estado_hf), "revision": revision}

    @router.get("/vista")
    async def vista_estado() -> Dict[str, Any]:
        return await run_in_threadpool(_estado_vista)

    @router.post("/vista")
    async def vista_poner(request: Request, req: VistaRealista) -> Dict[str, Any]:
        from core.middleware import require_admin

        require_admin(request)
        try:
            await run_in_threadpool(store.poner_vista_realista, req.motor, req.modelo)
        except ValueError as e:
            raise HTTPException(400, str(e))
        return await run_in_threadpool(_estado_vista)

    @router.post("/spaces/solo")
    async def solo_spaces(request: Request, req: SoloMisSpaces) -> Dict[str, Any]:
        from core.middleware import require_admin

        require_admin(request)
        await run_in_threadpool(store.poner_solo_mis_spaces, req.solo)
        return await run_in_threadpool(store.estado_hf)

    @router.delete("/hf")
    async def hf_desconectar(request: Request) -> Dict[str, Any]:
        from core.middleware import require_admin

        require_admin(request)
        await run_in_threadpool(store.borrar_hf)
        return await run_in_threadpool(store.estado_hf)

    @router.post("/avatar/oculto")
    async def ocultar_avatar(req: AvatarOculto) -> Dict[str, bool]:
        """Mostrar una silueta en vez de la foto del avatar (vale para todos los equipos)."""
        return {"oculto": await run_in_threadpool(store.poner_avatar_oculto, req.oculto)}

    @router.post("/avatar")
    async def subir_avatar(archivo: UploadFile = File(...)):
        datos = await _leer(archivo)
        try:
            return await run_in_threadpool(store.definir_avatar, datos)
        except ValueError as e:
            raise HTTPException(400, str(e))

    @router.post("/prendas")
    async def subir_prenda(archivo: UploadFile = File(...), nombre: str = Form(""),
                           categoria: str = Form(...), color: str = Form(""), notas: str = Form(""),
                           lado: str = Form(""), tipo: str = Form(""), deseo: bool = Form(False),
                           precio: str = Form(""), moneda: str = Form("")):
        datos = await _leer(archivo)
        try:
            return await run_in_threadpool(lambda: store.guardar_prenda(datos, nombre, categoria, color, notas,
                                                                        lado=lado, tipo=tipo, deseo=deseo,
                                                                        precio=precio if deseo else None,
                                                                        moneda=moneda))
        except ValueError as e:
            raise HTTPException(400, str(e))

    @router.patch("/prendas/{pid}")
    async def editar_prenda(pid: str, cambios: EditarPrenda):
        try:
            return await run_in_threadpool(lambda: store.actualizar_prenda(pid, **cambios.model_dump()))
        except KeyError as e:
            raise HTTPException(404, e.args[0])
        except ValueError as e:
            raise HTTPException(400, str(e))

    @router.delete("/prendas/{pid}")
    async def borrar_prenda(pid: str):
        try:
            p = await run_in_threadpool(store.borrar_prenda, pid)
        except KeyError as e:
            raise HTTPException(404, e.args[0])
        return {"ok": True, "id": p["id"]}

    @router.post("/probar")
    async def probar(req: Probar):
        try:
            r = await run_in_threadpool(lambda: tryon.probar(req.prendas, req.seed, not req.nueva,
                                                             accesorios_ia=req.accesorios_ia,
                                                             fondo_limpio=req.fondo_limpio,
                                                             por_dentro=req.por_dentro,
                                                             abrochado=req.abrochado))
        except tryon.ErrorProbador as e:
            raise HTTPException(409, str(e))
        except KeyError as e:
            raise HTTPException(404, e.args[0])
        r.pop("ruta", None)
        return r

    @router.get("/outfits")
    async def outfits():
        return await run_in_threadpool(store.listar_outfits)

    @router.post("/outfits")
    async def nuevo_outfit(req: NuevoOutfit):
        try:
            return await run_in_threadpool(store.guardar_outfit, req.nombre, req.prendas, req.resultado,
                                         req.por_dentro, req.abrochado)
        except KeyError as e:
            raise HTTPException(404, e.args[0])
        except ValueError as e:
            raise HTTPException(400, str(e))

    @router.delete("/outfits/{oid}")
    async def borrar_outfit(oid: str):
        try:
            await run_in_threadpool(store.borrar_outfit, oid)
        except KeyError as e:
            raise HTTPException(404, e.args[0])
        return {"ok": True}

    @router.get("/estilistas")
    async def lista_estilistas():
        return estilistas.listar()

    @router.get("/preferencias")
    async def preferencias():
        return await run_in_threadpool(store.preferencias_estilistas)

    @router.post("/preferencias")
    async def poner_preferencias(req: PrefEstilistas):
        try:
            return await run_in_threadpool(store.poner_preferencias_estilistas, req.siempre, req.nota)
        except ValueError as e:
            raise HTTPException(400, str(e))

    @router.post("/chat")
    async def chat(request: Request, req: Chat):
        from src.auth_helpers import get_current_user

        return await conversar(get_current_user(request), req)

    @router.get("/archivo/{tipo}/{nombre}")
    async def archivo(tipo: str, nombre: str, descargar: bool = False):
        p = store.ruta_archivo(tipo, nombre)
        if not p:
            raise HTTPException(404, "No existe.")
        tipo_mime = _MIME.get(p.suffix.lstrip(".").lower(), "application/octet-stream")
        if descargar:   # «Descargar»: como archivo adjunto (también lo guarda la app de Android y la de escritorio)
            return FileResponse(str(p), media_type=tipo_mime, filename="RUFFS-armario-%s" % p.name,
                                headers={"Cache-Control": "private, max-age=86400"})
        return FileResponse(str(p), media_type=tipo_mime, headers={"Cache-Control": "private, max-age=86400"})

    return router
