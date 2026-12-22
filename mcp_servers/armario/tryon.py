"""
tryon.py - RUFFS: probador virtual realista con Spaces gratuitos de Hugging Face.

Le pasa tu foto y la foto de cada prenda a un modelo de "virtual try-on" y
devuelve una foto tuya con la ropa puesta. Corre en la GPU de Hugging Face, no
en la tuya.

* Leffa (franciszzj/Leffa): parte de arriba, de abajo y vestidos. Principal.
* IDM-VTON (yisol/IDM-VTON): solo parte de arriba. Respaldo si Leffa falla.

Un outfit se arma por capas: primero la parte de abajo o el vestido, después la
de arriba y al final el abrigo; cada paso usa como persona la foto del paso
anterior. Con la polera/camisa por dentro, va primero la de arriba y después la
de abajo, y FLUX.1 Kontext la mete en el pantalón o la falda (Leffa sola deja la
de arriba como está). Los pantalones y calzas largos también los termina Kontext:
Leffa tiende a dejarlos a la altura de la rodilla.

Cuota: una cuenta gratis de Hugging Face tiene unos minutos de GPU al día
(sin cuenta, menos). Con HF_TOKEN en el entorno se usa la cuota de tu cuenta.
Los Spaces se pueden cambiar por duplicados privados tuyos (Armario → Más cuota →
Tus propios Spaces, o RUFFS_ARMARIO_LEFFA / _IDM / _KONTEXT): así tus fotos no
pasan por Spaces de terceros. Con «solo mis Spaces» no se usa ningún Space público.

Requiere gradio_client (requirements.txt).
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from pathlib import Path
from typing import Any, Callable

from PIL import Image

from . import generador, store

_NOMBRES = {"leffa": "Leffa", "kontext": "FLUX.1 Kontext", "idm": "IDM-VTON"}

# Cómo se pone cada accesorio, para la instrucción a FLUX.1 Kontext (en inglés, que la entiende mejor).
_COMO = {
    "sombrero": "on the head", "lentes": "over the eyes", "aros": "on both ears",
    "collar": "around the neck", "bufanda": "around the neck", "corbata": "knotted at the shirt collar",
    "cinturon": "threaded through the belt loops of the trousers at the waistline, at its real width, buckle centered",
    "reloj": "strapped on the {lado} wrist", "pulsera": "on the {lado} wrist", "bolso": "held in the {lado} hand",
    "calzado": "worn as a matching pair on both feet (left and right shoe), replacing the current shoes or bare feet",
    "accesorio": "where it is normally worn",
}

# Cómo debe seguir la ropa mientras Kontext pone los accesorios (None: no aplica).
_COMO_POLERA = {True: ", with the top still tucked into the waistband",
                False: ", with the top still worn untucked, hanging over the waistband"}
_COMO_CHAQUETA = {True: ", with the jacket or coat still closed (buttoned or zipped up)",
                  False: ", with the jacket or coat still worn open"}

_CLIENTES: dict[str, Any] = {}


class ErrorProbador(RuntimeError):
    pass


def disponible() -> bool:
    import importlib.util

    return importlib.util.find_spec("gradio_client") is not None


def _token() -> str | None:
    """HF_TOKEN del entorno (o .env) o, si no, la cuenta conectada en RUFFS (Armario → Más cuota)."""
    return ((os.environ.get("HF_TOKEN") or os.environ.get("HUGGINGFACE_TOKEN") or "").strip()
            or store.hf_token() or None)


def _predict(rol: str, *args: Any, api_name: str) -> Any:
    """Llama al Space de ese rol: el tuyo si lo configuraste; el público solo si está permitido."""
    space, propio = store.space_de(rol)
    solo = store.solo_mis_spaces()
    if not propio and solo:
        raise ErrorProbador("«Solo mis Spaces» está activado y no tienes tu propio Space de %s. Agrégalo en "
                            "Más cuota → Tus propios Spaces, o desactiva esa opción." % _NOMBRES[rol])
    try:
        return _cliente(space).predict(*args, api_name=api_name)
    except Exception:
        if not propio or solo:
            raise
        # tu Space falló (dormido, sin GPU…) y permitiste el respaldo: el público
        return _cliente(store.SPACES_PUBLICOS[rol]).predict(*args, api_name=api_name)


def _cliente(space: str):
    token = _token()
    clave = (space, hashlib.sha1((token or "").encode()).hexdigest())   # al cambiar de cuenta se reconecta
    if clave not in _CLIENTES:
        from gradio_client import Client

        _CLIENTES[clave] = Client(space, token=token, verbose=False)
    return _CLIENTES[clave]


def _ruta_resultado(r: Any) -> str:
    x = r[0] if isinstance(r, (list, tuple)) else r
    if isinstance(x, dict):
        x = x.get("path") or x.get("url")
    if not x or not Path(str(x)).is_file():
        raise ErrorProbador("El Space no devolvió una imagen.")
    return str(x)


def _mensaje(e: Exception) -> str:
    if isinstance(e, ErrorProbador):
        return str(e)
    t = str(e)
    tl = t.lower()
    if "quota" in tl or ("gpu" in tl and "exceed" in tl):
        if _token():
            return ("Se acabó la cuota de GPU de tu cuenta de Hugging Face por hoy. Vuelve a intentarlo "
                    "mañana; con Hugging Face PRO hay 8 veces más.")
        return ("Se acabó la cuota gratis de GPU de Hugging Face por hoy. Conecta tu cuenta gratis de "
                "Hugging Face en «Más cuota» para tener más, o vuelve a intentarlo mañana.")
    if "runtime_error" in tl or "invalid state" in tl or "sleeping" in tl or "building" in tl:
        return "El Space no está disponible ahora mismo (dormido o con error)."
    if "queue" in tl and "full" in tl:
        return "La cola del Space está llena; prueba en unos minutos."
    return "%s: %s" % (type(e).__name__, t[:300])


def _prenda_para_modelo(prenda: dict[str, Any], tmp: Path) -> str:
    """Foto de la prenda sobre fondo blanco (los modelos se entrenaron así)."""
    carpeta = store.base_dir() / "prendas"
    if prenda.get("recorte"):
        with Image.open(carpeta / prenda["recorte"]) as im:
            im = im.convert("RGBA")
            lado = int(max(im.size) * 1.15)
            lienzo = Image.new("RGB", (int(lado * 0.75), lado), (255, 255, 255))
            esc = min(lienzo.width * 0.9 / im.width, lienzo.height * 0.9 / im.height)
            im = im.resize((max(1, int(im.width * esc)), max(1, int(im.height * esc))), Image.LANCZOS)
            lienzo.paste(im, ((lienzo.width - im.width) // 2, (lienzo.height - im.height) // 2), im)
            destino = tmp / ("prenda_%s.jpg" % prenda["id"])
            lienzo.save(destino, "JPEG", quality=92)
            return str(destino)
    return str(carpeta / prenda["original"])


def _leffa(persona: str, prenda: str, tipo: str, seed: int) -> str:
    from gradio_client import handle_file

    modelo = "viton_hd" if tipo == "upper_body" else "dress_code"
    r = _predict("leffa", handle_file(persona), handle_file(prenda), False, 30, 2.5, seed, modelo, tipo, False,
                 api_name="/leffa_predict_vt")
    return _ruta_resultado(r)


def _idm(persona: str, prenda: str, descripcion: str, seed: int) -> str:
    from gradio_client import handle_file

    r = _predict("idm", {"background": handle_file(persona), "layers": [], "composite": None},
                 handle_file(prenda), descripcion or "garment", True, False, 30, seed, api_name="/tryon")
    return _ruta_resultado(r)


def _vestir(avatar: dict[str, Any], orden: list[dict[str, Any]], seed: int, usar_cache: bool,
            progreso: Callable[[str], None] | None) -> dict[str, Any]:
    """Foto realista con la ropa que la IA sabe poner (arriba, abajo, vestido, abrigo)."""
    if not disponible():
        raise ErrorProbador("Falta gradio_client. Instálalo con: pip install -r requirements.txt")
    clave = store.clave_prueba(avatar, orden)
    if usar_cache:
        hecho = store.prueba_en_cache(clave)
        if hecho:
            return {**hecho, "clave": clave, "desde_cache": True}
    persona = avatar["ruta"]
    modelos = []
    with tempfile.TemporaryDirectory(prefix="ruffs_armario_") as tmpd:
        tmp = Path(tmpd)
        for i, p in enumerate(orden, 1):
            tipo = store.CATEGORIAS[p["categoria"]]["tryon"]
            if progreso:
                progreso("Probando %s (%d de %d)…" % (p["nombre"], i, len(orden)))
            ruta_prenda = _prenda_para_modelo(p, tmp)
            try:
                salida = _leffa(persona, ruta_prenda, tipo, seed)
                modelos.append("Leffa")
            except Exception as e:  # noqa: BLE001
                if tipo != "upper_body":
                    raise ErrorProbador(_mensaje(e)) from e
                try:
                    salida = _idm(persona, ruta_prenda, p["nombre"], seed)
                    modelos.append("IDM-VTON")
                except Exception as e2:  # noqa: BLE001
                    raise ErrorProbador("Leffa: %s | IDM-VTON: %s" % (_mensaje(e), _mensaje(e2))) from e2
            # copia local: el siguiente paso parte de esta foto
            paso = tmp / ("paso_%d%s" % (i, Path(salida).suffix or ".png"))
            paso.write_bytes(Path(salida).read_bytes())
            persona = str(paso)
        hecho = store.guardar_prueba(clave, persona, "+".join(dict.fromkeys(modelos)))
    return {**hecho, "clave": clave, "desde_cache": False}


POR_TANDA = 3      # con más accesorios por llamada, Kontext se salta varios
VERSION_ACCESORIOS = 3   # súbela si cambian las instrucciones de los accesorios


def _integrar_con_ia(base: str | Path, agregados: list[dict[str, Any]], destino: Path, seed: int,
                     progreso: Callable[[str], None] | None = None, por_dentro: bool | None = False,
                     abrochado: bool | None = None) -> Path:
    """Pone los accesorios con FLUX.1 Kontext, de a POR_TANDA por llamada (~35 s cada una)."""
    actual = Path(base)
    tandas = [agregados[i:i + POR_TANDA] for i in range(0, len(agregados), POR_TANDA)]
    with tempfile.TemporaryDirectory(prefix="ruffs_armario_") as tmpd:
        for n, tanda in enumerate(tandas, 1):
            if progreso:
                progreso("Poniendo accesorios con IA (%d de %d)…" % (n, len(tandas)))
            salida = destino if n == len(tandas) else Path(tmpd) / ("tanda_%d.jpg" % n)
            _tanda_con_ia(actual, tanda, salida, seed, por_dentro, abrochado)
            actual = salida
    return destino


def _tanda_con_ia(base: str | Path, agregados: list[dict[str, Any]], destino: Path, seed: int,
                  por_dentro: bool | None = False, abrochado: bool | None = None) -> Path:
    """La foto vestida con los accesorios al lado como referencia y la instrucción de ponérselos;
    después se recorta solo la persona. Queda con luz, sombras y perspectiva reales, a cambio de
    retocar un poco la cara y el fondo."""
    from gradio_client import handle_file

    carpeta = store.base_dir() / "prendas"
    with Image.open(base) as im:
        persona = im.convert("RGB")
    alto = 1024
    persona = persona.resize((max(1, int(persona.width * alto / persona.height)), alto), Image.LANCZOS)
    cols = 1 if len(agregados) <= 4 else 2
    filas = -(-len(agregados) // cols)
    panel_w = int(persona.width * (.45 if cols == 1 else .8))
    panel = Image.new("RGB", (panel_w, alto), "white")
    celda_w, celda_h = panel_w // cols, alto // filas
    frases = []
    for i, p in enumerate(agregados):
        with Image.open(carpeta / (p.get("recorte") or p["original"])) as pieza:
            pieza = pieza.convert("RGBA")
            pieza.thumbnail((celda_w - 50, celda_h - 60))
            x = (i % cols) * celda_w + (celda_w - pieza.width) // 2
            y = (i // cols) * celda_h + (celda_h - pieza.height) // 2
            panel.paste(pieza, (x, y), pieza)
        # la mano izquierda del avatar sale a la derecha de la foto (te mira de frente)
        lado = ("their left (on the right side of the picture)" if p.get("lado") == "izquierda"
                else "their right (on the left side of the picture)")
        como = _COMO.get(p["categoria"], _COMO["accesorio"]).format(lado=lado)
        frases.append("item %d (%s) %s" % (i + 1, p["nombre"], como))
    lienzo = Image.new("RGB", (persona.width + panel_w, alto), "white")
    lienzo.paste(persona, (0, 0))
    lienzo.paste(panel, (persona.width, 0))
    prompt = ("The person on the left puts on the items shown on the right, numbered from top to bottom and "
              "left to right: " + "; ".join(frases) + ". Every item at its real-world size relative to the body, never oversized. "
              "Photorealistic, natural lighting, materials and contact shadows. Keep the person's face, hair, body, pose and clothes unchanged" +
              _COMO_POLERA.get(por_dentro, "") + _COMO_CHAQUETA.get(abrochado, "") +
              ". Remove the items from the right side, leaving it plain white.")
    with tempfile.TemporaryDirectory(prefix="ruffs_armario_") as tmpd:
        entrada = Path(tmpd) / "entrada.jpg"
        lienzo.save(entrada, "JPEG", quality=92)
        r = _predict("kontext", handle_file(str(entrada)), prompt, seed, False, 2.5, 28, api_name="/infer")
        with Image.open(_ruta_resultado(r)) as salida:
            salida = salida.convert("RGB")
            corte = int(round(salida.width * persona.width / lienzo.width))
            salida.crop((0, 0, corte, salida.height)).save(destino, "JPEG", quality=92)
    return destino


VERSION_RETOQUE = 2   # súbela si cambian las instrucciones: así no se reutilizan fotos viejas

_PROMPT_POR_DENTRO = (
    "Tuck the person's top (shirt, blouse or t-shirt) neatly into the waistband of their trousers or skirt, "
    "like a classic tucked-in shirt: the hem of the top is hidden inside and the waistband is visible all "
    "around the waist, with a slight natural blousing of the fabric. Keep the person's face, hair, body, pose, "
    "hands, shoes and background exactly the same, and keep both garments' colors, fabric, prints and logos "
    "unchanged. Photorealistic, natural lighting.")


_ABRIGO = {
    True: ("Close the person's outer jacket or coat: buttoned or zipped up the front so it is closed over the top "
           "underneath, with the collar and lapels lying flat and natural."),
    False: ("Open the person's outer jacket or coat: unbuttoned or unzipped, the two front panels hanging apart "
            "naturally and showing the top underneath."),
}


def _prompt_retoque(por_dentro: bool, abrochado: bool | None) -> str:
    """Instrucción sin pantalón que alargar: meter la polera y/o abrir o cerrar la chaqueta."""
    if abrochado is None:
        return _PROMPT_POR_DENTRO
    acciones = ([_PROMPT_POR_DENTRO.split(" Keep the person's")[0]] if por_dentro else []) + [_ABRIGO[abrochado]]
    return (" ".join(acciones) + " Keep the person's face, hair, body, pose, hands, shoes and background exactly "
            "the same, and keep every garment's colors, fabric, prints and logos unchanged. Photorealistic, "
            "natural lighting.")


def _prompt_largo(abajo: dict[str, Any], por_dentro: bool, abrochado: bool | None = None) -> str:
    que = store.TIPOS_ABAJO.get(abajo.get("tipo") or "pantalon", store.TIPOS_ABAJO["pantalon"])["en"]
    meter = (" The top is neatly tucked into the waistband, with the waistband visible all around the waist."
             if por_dentro else " Keep the top exactly as it is, including how it falls over the waist.")
    if abrochado is not None:
        meter += " " + _ABRIGO[abrochado]
    return ("The person on the left is wearing a lower garment that looks too short. Change it into the %s shown "
            "on the right: the same color, fabric, texture, waistband, pleats and fit, with the legs reaching all "
            "the way down to the ankles, just above the shoes, covering the knees and shins.%s Keep the person's "
            "face, hair, body, pose, hands, shoes, upper garment and background exactly the same. Photorealistic, "
            "natural lighting and folds. Remove the item from the right side, leaving it plain white." % (que, meter))


def _retocar(base: dict[str, Any], abajo_largo: dict[str, Any] | None, por_dentro: bool, seed: int,
             usar_cache: bool, progreso: Callable[[str], None] | None,
             abrochado: bool | None = None) -> dict[str, Any]:
    """Una sola pasada de FLUX.1 Kontext (~35 s) sobre la foto ya vestida: alarga el pantalón o la calza
    hasta los tobillos (con la foto de la prenda como referencia) y/o mete la polera por dentro.
    Si no se puede (sin cuota, Space caído), devuelve la misma foto con un aviso."""
    huella = "%s|retoque|%d|%s|%s" % (base["clave"], VERSION_RETOQUE,
                                     "%s:%s:%s" % (abajo_largo["id"], abajo_largo.get("huella"), abajo_largo.get("tipo"))
                                     if abajo_largo else "-", "dentro" if por_dentro else "fuera")
    if abrochado is not None:          # sin elegir, la huella queda como antes (no se rehacen fotos viejas)
        huella += "|chaqueta-%s" % ("cerrada" if abrochado else "abierta")
    if abajo_largo:
        que = "alargar el pantalón"
    elif abrochado is not None:
        que = "abrochar la chaqueta" if abrochado else "abrir la chaqueta"
    else:
        que = "meter la polera"
    clave = hashlib.sha1(huella.encode()).hexdigest()[:20]
    hecho = store.prueba_en_cache(clave) if usar_cache else None
    if hecho:
        return {**hecho, "clave": clave, "desde_cache": True}
    if progreso:
        progreso({"alargar el pantalón": "Alargando el pantalón…", "abrochar la chaqueta": "Abrochando la chaqueta…",
                  "abrir la chaqueta": "Abriendo la chaqueta…"}.get(que, "Metiendo la polera por dentro…"))
    try:
        from gradio_client import handle_file

        with Image.open(base["ruta"]) as im:
            persona = im.convert("RGB")
        alto = 1024
        persona = persona.resize((max(1, int(persona.width * alto / persona.height)), alto), Image.LANCZOS)
        lienzo, prompt = persona, _prompt_retoque(por_dentro, abrochado)
        if abajo_largo:                     # la prenda al lado, como referencia de tela y largo
            panel_w = int(persona.width * .45)
            panel = Image.new("RGB", (panel_w, alto), "white")
            carpeta = store.base_dir() / "prendas"
            with Image.open(carpeta / (abajo_largo.get("recorte") or abajo_largo["original"])) as pieza:
                pieza = pieza.convert("RGBA")
                pieza.thumbnail((panel_w - 40, alto - 80))
                panel.paste(pieza, ((panel_w - pieza.width) // 2, (alto - pieza.height) // 2), pieza)
            lienzo = Image.new("RGB", (persona.width + panel_w, alto), "white")
            lienzo.paste(persona, (0, 0))
            lienzo.paste(panel, (persona.width, 0))
            prompt = _prompt_largo(abajo_largo, por_dentro, abrochado)
        with tempfile.TemporaryDirectory(prefix="ruffs_armario_") as tmpd:
            entrada = Path(tmpd) / "entrada.jpg"
            lienzo.save(entrada, "JPEG", quality=92)
            r = _predict("kontext", handle_file(str(entrada)), prompt, seed, False, 2.5, 28, api_name="/infer")
            salida = Path(tmpd) / "salida.jpg"
            with Image.open(_ruta_resultado(r)) as res:
                res = res.convert("RGB")
                if lienzo is not persona:        # quedarse solo con la persona
                    res = res.crop((0, 0, int(round(res.width * persona.width / lienzo.width)), res.height))
                res.save(salida, "JPEG", quality=92)
            modelo = "+".join(x for x in (base.get("modelo"), "FLUX.1 Kontext") if x)
            hecho = store.guardar_prueba(clave, salida, modelo)
    except Exception as e:  # noqa: BLE001 — sin cuota o Space caído: queda como la vistió el probador
        return {**base, "aviso": "No se pudo %s con IA (%s); quedó como la vistió el probador." % (que, _mensaje(e))}
    return {**hecho, "clave": clave, "desde_cache": False}


def _con_fondo_estudio(res: dict[str, Any], usar_cache: bool) -> dict[str, Any]:
    """La misma foto con un fondo de estudio limpio en vez de tu pieza (rembg en la CPU, ~3 s)."""
    if not res.get("archivo") or not store.rembg_disponible():
        return res
    clave = hashlib.sha1((res["archivo"] + "|estudio").encode()).hexdigest()[:20]
    hecho = store.prueba_en_cache(clave) if usar_cache else None
    if not hecho:
        destino = store.base_dir() / "resultados" / ("prueba_%s.jpg" % clave)
        if not store.fondo_estudio(res["ruta"], destino):
            return res
        hecho = store.guardar_prueba(clave, destino, res.get("modelo", ""), ya_guardada=True)
    return {**res, **{k: hecho[k] for k in ("archivo", "ruta", "url")}, "fondo": "estudio"}


def probar(prenda_ids: list[str], seed: int = 42, usar_cache: bool = True,
           progreso: Callable[[str], None] | None = None, accesorios_ia: bool = False,
           fondo_limpio: bool = True, por_dentro: bool = False, abrochado: bool | None = None,
           motor: str | None = None) -> dict[str, Any]:
    """Foto realista del avatar con esas prendas.

    Con la generación de imágenes de RUFFS (motor "ruffs", o "auto" si hay una API key con el modelo) se
    hace de una sola pasada con todas las prendas y salen 2 poses; si no, con Hugging Face (Leffa +
    Kontext, gratis). por_dentro=True mete la polera/camisa; abrochado: True cierra la chaqueta/abrigo,
    False la deja abierta, None como en su foto. fondo_limpio (solo Hugging Face) cambia el fondo por
    uno de estudio liso. Devuelve también motor, urls (las poses) y costo_usd."""
    vista = store.vista_realista()
    elegido = motor or vista["motor"]
    if elegido in ("auto", "ruffs"):
        ok, por_que = generador.disponible(vista["modelo"])
        if ok:
            return _probar_generado(prenda_ids, vista["modelo"], usar_cache, progreso, por_dentro, abrochado)
        if elegido == "ruffs":
            raise ErrorProbador("No se pudo usar la generación de imágenes de RUFFS: %s Elige otro modelo o "
                                "«Hugging Face (gratis)» en «Vista realista»." % por_que.rstrip("."))
    res = _probar(prenda_ids, seed, usar_cache, progreso, accesorios_ia, por_dentro, abrochado)
    if fondo_limpio:
        if progreso:
            progreso("Limpiando el fondo…")
        res = _con_fondo_estudio(res, usar_cache)
    return {**res, "motor": "hf", "urls": res.get("urls") or [res.get("url")], "costo_usd": 0.0}


def _validar(prenda_ids: list[str]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    avatar = store.obtener_avatar()
    if not avatar:
        raise ErrorProbador("Primero define tu avatar: una foto tuya de cuerpo entero, de frente y con buena luz.")
    prendas = [store.obtener_prenda(i) for i in prenda_ids]
    if not prendas:
        raise ErrorProbador("Elige al menos una prenda.")
    cats = {p["categoria"] for p in prendas}
    for p in prendas:
        req = store.CATEGORIAS.get(p["categoria"], {}).get("requiere")
        if req and req not in cats:
            raise ErrorProbador("«%s» va con una camisa o polera: agrégala al outfit." % p["nombre"])
    return avatar, prendas


def _probar_generado(prenda_ids: list[str], modelo: str, usar_cache: bool,
                     progreso: Callable[[str], None] | None, por_dentro: bool,
                     abrochado: bool | None) -> dict[str, Any]:
    avatar, prendas = _validar(prenda_ids)
    por_dentro = bool(por_dentro) and store.puede_ir_por_dentro(prendas)
    abrochado = None if abrochado is None or not store.puede_abrochar(prendas) else bool(abrochado)
    # de la capa de abajo a la de arriba, como se visten
    prendas = sorted(prendas, key=lambda p: store.CATEGORIAS.get(p["categoria"], {}).get("capa", 9))
    try:
        res = generador.generar(avatar, prendas, por_dentro, abrochado, modelo, usar_cache=usar_cache,
                                progreso=progreso)
    except generador.ErrorGenerador as e:
        raise ErrorProbador(str(e)) from e
    return {**res, "motor": "ruffs", "agregados": [], "por_dentro": por_dentro, "abrochado": abrochado}


def _probar(prenda_ids: list[str], seed: int = 42, usar_cache: bool = True,
            progreso: Callable[[str], None] | None = None, accesorios_ia: bool = False,
            por_dentro: bool = False, abrochado: bool | None = None) -> dict[str, Any]:
    """Foto realista del avatar con esas prendas y accesorios.

    La ropa de arriba, de abajo, vestidos y abrigos la viste la IA (Leffa / IDM-VTON);
    el calzado y los accesorios (reloj, collar, sombrero…) se pegan después en su lugar,
    según las medidas del cuerpo en la foto. Con solo accesorios, van sobre tu foto.
    Con accesorios_ia=True los accesorios los pone FLUX.1 Kontext (más realista, ~35 s, retoca un poco
    la cara); si falla, se pegan. Devuelve {ruta, url, modelo, desde_cache, agregados, aviso}.
    """
    avatar = store.obtener_avatar()
    if not avatar:
        raise ErrorProbador("Primero define tu avatar: una foto tuya de cuerpo entero, de frente y con buena luz.")
    prendas = [store.obtener_prenda(i) for i in prenda_ids]
    if not prendas:
        raise ErrorProbador("Elige al menos una prenda.")
    cats = {p["categoria"] for p in prendas}
    for p in prendas:
        req = store.CATEGORIAS.get(p["categoria"], {}).get("requiere")
        if req and req not in cats:
            raise ErrorProbador("«%s» va con una camisa o polera: agrégala al outfit." % p["nombre"])
    por_dentro = bool(por_dentro) and store.puede_ir_por_dentro(prendas)
    abrochado = None if abrochado is None or not store.puede_abrochar(prendas) else bool(abrochado)
    polera = por_dentro if store.puede_ir_por_dentro(prendas) else None   # para las instrucciones de Kontext
    orden = store.orden_prueba(prendas, por_dentro)
    agregados = [p for p in prendas if p not in orden]

    if orden:
        base = _vestir(avatar, orden, seed, usar_cache, progreso)
        abajo_largo = next((p for p in orden if store.es_largo(p)), None)
        if por_dentro or abajo_largo or abrochado is not None:
            base = _retocar(base, abajo_largo, por_dentro, seed, usar_cache, progreso, abrochado)
        medidas = store.medidas_de_prueba(base["clave"], base["ruta"]) if agregados else None
    else:                                   # solo accesorios: van sobre tu foto
        clave_foto = store.clave_prueba(avatar, [])
        if not store.prueba_en_cache(clave_foto):
            store.guardar_prueba(clave_foto, avatar["ruta"], "foto")
        base = {**store.prueba_en_cache(clave_foto), "clave": clave_foto, "desde_cache": True, "modelo": ""}
        medidas = store.medidas_de_prueba(clave_foto, base["ruta"])
    nombres = [p["nombre"] for p in agregados]
    aviso_base = base.pop("aviso", "")
    if not agregados:
        return {**base, "agregados": [], "aviso": aviso_base, "por_dentro": por_dentro, "abrochado": abrochado}

    def huella_de(modo: str) -> str:
        return hashlib.sha1(json.dumps(
            [base["clave"], modo, store.VERSION_RANURAS]
            + [[p["id"], p.get("huella"), p.get("lado"), p.get("ajuste")] for p in agregados],
            sort_keys=True).encode()).hexdigest()[:20]

    aviso = aviso_base
    if accesorios_ia and disponible():
        huella = huella_de("ia-tandas-%d-v%d" % (POR_TANDA, VERSION_ACCESORIOS))
        final = store.prueba_en_cache(huella) if usar_cache else None
        if final:
            return {**final, "desde_cache": True, "agregados": nombres, "aviso": aviso, "por_dentro": por_dentro, "abrochado": abrochado}
        destino = store.base_dir() / "resultados" / ("prueba_%s.jpg" % huella)
        if progreso:
            progreso("Poniendo los accesorios con IA…")
        try:
            _integrar_con_ia(base["ruta"], agregados, destino, seed, progreso, por_dentro=polera,
                             abrochado=abrochado)
            modelo = "+".join(x for x in (base.get("modelo"), "FLUX.1 Kontext") if x and x != "foto")
            final = store.guardar_prueba(huella, destino, modelo, ya_guardada=True)
            return {**final, "desde_cache": False, "agregados": nombres, "aviso": aviso, "por_dentro": por_dentro, "abrochado": abrochado}
        except Exception as e:  # noqa: BLE001 — sin cuota o Space caído: se pegan como siempre
            aviso = " ".join(x for x in (aviso, "La IA no pudo poner los accesorios (%s); van pegados." % _mensaje(e)) if x)

    huella = huella_de("pegado")
    final = store.prueba_en_cache(huella) if usar_cache else None
    if final:
        return {**final, "desde_cache": True, "agregados": nombres, "aviso": aviso, "por_dentro": por_dentro, "abrochado": abrochado}
    destino = store.base_dir() / "resultados" / ("prueba_%s.jpg" % huella)
    if progreso:
        progreso("Agregando accesorios…")
    store.componer_accesorios(base["ruta"], medidas, agregados, destino, avatar.get("medidas"))
    modelo = "+".join(x for x in (base.get("modelo"), "accesorios") if x and x != "foto")
    final = store.guardar_prueba(huella, destino, modelo, ya_guardada=True)
    return {**final, "desde_cache": False, "agregados": nombres, "aviso": aviso, "por_dentro": por_dentro, "abrochado": abrochado}
