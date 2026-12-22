"""Vista realista de una sola pasada con la generación de imágenes de RUFFS (la API key de la persona).

En vez de vestir una prenda a la vez (Leffa + retoques de Kontext, que van perdiendo detalles y
mezclan colores), se manda al modelo la foto del avatar y las fotos de TODAS las prendas juntas,
con instrucciones: polera por dentro o por fuera, chaqueta abierta o abrochada, zapatos en los dos
pies, reloj visible, etc. Se generan 2 poses a la vez y se guarda lo que costó.

Probado (dic. 2026, OpenRouter): google/gemini-nano-banana-3 respeta mejor la cara, los estampados y
los detalles (~US$0,05 por pose); google/gemini-3.1-flash-lite-image es el más barato (~US$0,036)
pero cambia más los detalles; gemini-3-pro-image cuesta el triple y no salió mejor.
"""
from __future__ import annotations

import asyncio
import concurrent.futures
import hashlib
import io
import json
import re
from pathlib import Path
from typing import Any, Callable

from PIL import Image, ImageOps

from . import store

VERSION = 1          # súbela si cambian las instrucciones: así no se reutilizan fotos viejas
MAX_TOKENS = 4096    # tope de salida: sin él OpenRouter reserva el máximo y rechaza con poco saldo
MAX_PRENDAS = 12     # fotos de prendas por pedido (más la del avatar)

POSES = (   # 2 poses por vista (se ven deslizando); cada una es una imagen aparte y se cobra aparte
    "standing straight and facing the camera, arms relaxed at the sides",
    "walking towards the camera in a natural mid-stride, in a slight three-quarter view",
)

# Qué es cada categoría, en inglés (el modelo lo entiende mejor).
_QUE_ES = {
    "superior": "top (t-shirt, shirt or blouse)", "vestido": "dress", "abrigo": "outer layer (jacket, coat or hoodie)",
    "calzado": "shoes", "corbata": "tie", "cinturon": "belt", "bufanda": "scarf", "collar": "necklace",
    "reloj": "watch", "pulsera": "bracelet", "aros": "earrings", "bolso": "bag", "lentes": "glasses",
    "sombrero": "hat or cap", "accesorio": "accessory",
    "traje": "complete matching suit (jacket and trousers of the same fabric)",
}
_DONDE = {
    "calzado": "worn as a matching pair, one shoe on each foot",
    "corbata": "knotted at the shirt collar", "cinturon": "through the belt loops at the waist",
    "bufanda": "around the neck", "collar": "around the neck", "reloj": "on the {lado} wrist, visible above the sleeve cuff",
    "pulsera": "on the {lado} wrist", "aros": "on both ears", "bolso": "held in the {lado} hand or on that shoulder",
    "lentes": "over the eyes", "sombrero": "on the head", "accesorio": "where it is normally worn",
    "traje": "the jacket and the trousers worn together as one matching suit",
}

MODELOS = (
    {"id": "google/gemini-nano-banana-3", "nombre": "Nano Banana 3", "nota": "recomendado: el más fiel",
     "usd_pose": 0.05},
    {"id": "google/gemini-3.1-flash-lite-image", "nombre": "Gemini 3.1 Flash Lite", "nota": "el más barato",
     "usd_pose": 0.036},
)


class ErrorGenerador(RuntimeError):
    pass


# ─── conexión con la generación de imágenes de RUFFS (se reemplaza en las pruebas) ─────────

def _elegir(modelo: str):
    from src import image_gen
    return image_gen.pick_model(modelo, editing=True)


async def _editar(prompt: str, imagenes: list, modelo: str, proporcion: str) -> tuple[bytes, str, float | None]:
    from src import image_gen
    return await image_gen.edit_bytes(prompt, imagenes, model_spec=modelo, size=proporcion, max_tokens=MAX_TOKENS)


def disponible(modelo: str) -> tuple[bool, str]:
    """¿Hay una API key con ese modelo de imagen? → (sí/no, por qué no)."""
    try:
        _elegir(modelo)
        return True, ""
    except Exception as e:  # noqa: BLE001 — sin key, modelo inexistente o RUFFS sin cargar
        return False, str(e) or type(e).__name__


def _correr(coro):
    """Corre la corrutina aunque ya haya un bucle de asyncio en este hilo (servidor MCP)."""
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as ex:
        return ex.submit(asyncio.run, coro).result()


# ─── fotos e instrucciones ─────────────────────────────────────────────────────────────────

def _jpg(im: Image.Image, lado: int) -> bytes:
    im = ImageOps.exif_transpose(im)
    if im.mode in ("RGBA", "LA", "P"):
        im = im.convert("RGBA")
        fondo = Image.new("RGB", im.size, "white")
        fondo.paste(im, (0, 0), im)
        im = fondo
    else:
        im = im.convert("RGB")
    im.thumbnail((lado, lado), Image.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=90)
    return buf.getvalue()


def _foto_prenda(p: dict[str, Any]) -> bytes:
    carpeta = store.base_dir() / "prendas"
    with Image.open(carpeta / (p.get("recorte") or p["original"])) as im:
        return _jpg(im, 768)


def _foto_avatar(avatar: dict[str, Any]) -> tuple[bytes, str]:
    with Image.open(avatar["ruta"]) as im:
        w, h = im.size
        datos = _jpg(im, 1024)
    return datos, ("%dx%d" % (w, h))


def _que_es(p: dict[str, Any]) -> str:
    tipos = store.TIPOS.get(p["categoria"])
    if tipos:
        return tipos.get(p.get("tipo") or "", tipos[store.TIPO_DEFECTO[p["categoria"]]])["en"]
    return _QUE_ES.get(p["categoria"], "clothing item")


def _donde(p: dict[str, Any], sobre: dict[str, Any] | None) -> str:
    if sobre is not None and p is sobre:
        return "worn OPEN and unbuttoned as an overshirt over the other top, which stays visible underneath"
    if p["categoria"] == "calzado" and p.get("tipo") == "sandalias":
        return "worn as a matching pair, one sandal on each foot, with the bare feet and toes visible"
    return _DONDE.get(p["categoria"], "")


def instrucciones(prendas: list[dict[str, Any]], por_dentro: bool, abrochado: bool | None, pose: str) -> str:
    """El pedido al modelo: imagen 1 = la persona; imagen 2… = cada prenda, en el orden de `prendas`."""
    lineas = []
    sobre = store.sobrecamisa(prendas)
    for i, p in enumerate(prendas, 2):
        lado = ("left" if p.get("lado") == "izquierda" else "right")
        donde = _donde(p, sobre)
        donde = (", " + donde.format(lado=lado)) if donde else ""
        lineas.append("image %d: «%s», a %s%s" % (i, p["nombre"], _que_es(p), donde))
    cats = {p["categoria"] for p in prendas}
    abajo = next((p for p in prendas if p["categoria"] == "inferior"), None)
    abajo_en = _que_es(abajo) if abajo else ("suit trousers" if "traje" in cats else "bottoms")
    estilo = []
    if store.puede_ir_por_dentro(prendas):
        if por_dentro:
            estilo.append("The top is neatly tucked into the %s, with the waistband visible all around the waist." % abajo_en)
        else:
            estilo.append("The top is worn untucked: its hem hangs loose over the waistband%s, covering the top "
                          "of the %s." % (" and the belt" if "cinturon" in cats else "", abajo_en))
    que = store.que_se_abrocha(prendas)
    if que == "chaqueta":
        if abrochado is True:
            estilo.append("The jacket or coat is closed: zipped up or buttoned all the way down the front.")
        elif abrochado is False:
            estilo.append("The jacket or coat is worn open (unzipped or unbuttoned), showing what is underneath.")
        else:
            estilo.append("The jacket or coat is worn as shown in its product photo.")
    elif que == "camisa":
        if abrochado is True:
            estilo.append("The shirt is buttoned up all the way down the front.")
        elif abrochado is False:
            estilo.append("The shirt is worn open and unbuttoned, relaxed, showing the chest underneath.")
    if sobre is not None and "abrigo" not in cats and "traje" not in cats:
        estilo.append("The open overshirt is the outer layer: do not add a jacket.")
    if "cinturon" in cats and (por_dentro or "superior" not in cats):
        estilo.append("The belt buckle is visible at the front.")
    if abajo and store.es_largo(abajo):
        estilo.append("The %s reach down to the ankles." % abajo_en)
    return (
        "Virtual try-on photo. Image 1 is a photo of a person. The other images are product photos of clothes and "
        "accessories: " + "; ".join(lineas) + ". "
        "Create ONE photorealistic full-body photo of the SAME person from image 1 wearing exactly these items. "
        "Keep the person's identity exactly: the same face, facial hair, hairstyle, skin tone, body shape and height. "
        "Reproduce every item faithfully: the same color, fabric, texture, pattern (keep stripes, checks and prints "
        "exactly), cut, collar, pockets, buttons, zippers and logos; never recolor, merge or invent garments, and "
        "every item at its real-world size. " + " ".join(estilo) + " "
        "For anything not provided (for example shoes or trousers), keep what the person already wears in image 1; "
        "do not add other clothes or accessories. The person is " + pose + ". Full body from head to feet in the "
        "frame, plain light-grey studio background, soft even lighting, sharp focus."
    )


def _mensaje(e: Exception) -> str:
    t = str(e)
    tl = t.lower()
    if "402" in t or "credit" in tl or "insufficient" in tl or "saldo" in tl:
        return ("No te alcanza el saldo de tu API key para la vista realista. Carga saldo en tu proveedor "
                "(OpenRouter) o cambia a «Hugging Face (gratis)» en «Vista realista».")
    if "429" in t or "rate" in tl:
        return "El proveedor está limitando las peticiones; prueba de nuevo en un minuto."
    return re.sub(r"\s+", " ", t)[:300] or type(e).__name__


# ─── generar ──────────────────────────────────────────────────────────────────────────────

def clave(avatar: dict[str, Any], prendas: list[dict[str, Any]], por_dentro: bool, abrochado: bool | None,
          modelo: str, poses: int) -> str:
    partes = [avatar.get("huella", ""), sorted([p["id"], p.get("huella"), p.get("lado"), store.tipo_clave(p)]
                                                for p in prendas),
              bool(por_dentro), abrochado, modelo, int(poses), VERSION]
    return "gen_" + hashlib.sha1(json.dumps(partes, sort_keys=True).encode()).hexdigest()[:20]


def generar(avatar: dict[str, Any], prendas: list[dict[str, Any]], por_dentro: bool, abrochado: bool | None,
            modelo: str, poses: int = 2, usar_cache: bool = True,
            progreso: Callable[[str], None] | None = None) -> dict[str, Any]:
    """→ {ruta, url, urls, modelo, costo_usd, desde_cache, aviso}. Lanza ErrorGenerador si no sale ninguna."""
    poses = max(1, min(len(POSES), int(poses or 1)))
    prendas = prendas[:MAX_PRENDAS]
    k = clave(avatar, prendas, por_dentro, abrochado, modelo, poses)
    hecho = store.prueba_en_cache(k) if usar_cache else None
    if hecho:
        return {**hecho, "clave": k, "desde_cache": True, "aviso": ""}
    foto, tam = _foto_avatar(avatar)
    from src.image_gen import aspect_ratio  # noqa: PLC0415 — solo cuando se genera de verdad
    proporcion = aspect_ratio(tam)
    imagenes = [(foto, "image/jpeg")] + [(_foto_prenda(p), "image/jpeg") for p in prendas]
    if progreso:
        progreso("Generando %d pose%s con tu API key…" % (poses, "s" if poses > 1 else ""))

    async def todas():
        return await asyncio.gather(*[_editar(instrucciones(prendas, por_dentro, abrochado, POSES[i]),
                                              imagenes, modelo, proporcion) for i in range(poses)],
                                    return_exceptions=True)

    salidas = _correr(todas())
    buenas = [s for s in salidas if not isinstance(s, BaseException)]
    errores = [s for s in salidas if isinstance(s, BaseException)]
    if not buenas:
        raise ErrorGenerador(_mensaje(errores[0]))
    costo = sum(float(s[2]) for s in buenas if s[2]) or None
    usado = buenas[0][1] or modelo
    extras = [store.guardar_resultado("prueba_%s_%d.jpg" % (k, i), s[0]) for i, s in enumerate(buenas[1:], 2)]
    primera = store.base_dir() / "resultados" / ("prueba_%s_1.tmp" % k)
    primera.write_bytes(buenas[0][0])
    try:
        nombre = next((m["nombre"] for m in MODELOS if m["id"] == usado), usado.split("/")[-1])
        hecho = store.guardar_prueba(k, primera, nombre, costo_usd=costo, extras=extras)
    finally:
        primera.unlink(missing_ok=True)
    aviso = ""
    if errores:
        aviso = "Salieron %d de %d poses (%s)." % (len(buenas), poses, _mensaje(errores[0]))
    return {**hecho, "clave": k, "desde_cache": False, "aviso": aviso}
