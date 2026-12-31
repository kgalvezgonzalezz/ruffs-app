"""
server.py - RUFFS: armario virtual como servidor MCP integrado (stdio).

Herramientas:

* ver_armario      -> prendas guardadas (por categoría), avatar y outfits
* guardar_prenda   -> guarda la foto de una prenda (quita el fondo en la CPU)
* definir_avatar   -> guarda tu foto de cuerpo entero como avatar
* probar_outfit    -> foto realista tuya con esas prendas (Leffa / IDM-VTON en Hugging Face)
* guardar_outfit   -> guarda una combinación con nombre
* editar_prenda    -> cambia nombre, categoría, color o notas
* borrar_prenda    -> borra una prenda (pide confirmar)
* abrir_armario    -> enlace a la app del closet (/armario)

Los datos quedan en data/armario/ y los comparte la app web.

Uso: python -m mcp_servers.armario.server   o   python mcp_servers/armario/server.py
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from mcp.server.fastmcp import FastMCP, Image  # noqa: E402

from mcp_servers.armario import estilistas, store, tryon  # noqa: E402

mcp = FastMCP(
    "ruffs-armario",
    instructions=(
        "Armario virtual del usuario: guarda fotos de su ropa, define su avatar (foto de cuerpo entero) y "
        "genera una foto realista de él vestido con las prendas que elija. Flujo: definir_avatar una vez → "
        "guardar_prenda por cada foto de ropa (la ruta del adjunto sirve tal cual) → ver_armario para ver los "
        "ids → probar_outfit con los ids. probar_outfit tarda ~20 s por prenda y gasta cuota gratis de GPU de "
        "Hugging Face: úsalo cuando el usuario pida verse con la ropa, no para explorar. Zapatos y accesorios "
        "(sombrero, lentes, aros, collar, bufanda, corbata, cinturón, reloj, pulsera, bolso) no los viste la IA: se pegan "
        "sobre la foto en su lugar; reloj, pulsera y bolso van en la mano que diga «lado». "
        "Antes de borrar_prenda con confirmar=true, pregunta."
    ),
)


_ULTIMAS: dict[tuple, str] = {}      # combinación de prendas -> archivo de su última foto realista


def _json(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, indent=1, default=str)


def _resumen_prenda(p: dict[str, Any]) -> dict[str, Any]:
    return {k: p.get(k) for k in ("id", "nombre", "categoria", "tipo", "lado", "color", "notas", "probable", "creada", "deseo")} | {
        "recorte": bool(p.get("recorte"))}


def _url_app() -> str:
    """Enlace relativo: abre el armario en el mismo RUFFS desde el PC, otro equipo o la app Android
    (127.0.0.1 en el teléfono sería el propio teléfono)."""
    return "/armario"


@mcp.tool()
def ver_armario(categoria: str = "") -> str:
    """Lista las prendas guardadas (opcional: solo una categoría, ver guardar_prenda), si hay avatar y
    los outfits guardados."""
    try:
        prendas = store.listar_prendas(categoria)
    except ValueError as e:
        return "Error: %s" % e
    avatar = store.obtener_avatar()
    closet = [p for p in prendas if not p.get("deseo")]
    return _json({
        "avatar": bool(avatar),
        "total": len(closet),
        "prendas": [_resumen_prenda(p) for p in closet],
        # ropa que aún no tiene: se la puede probar, pero no es de su closet
        "lista_de_deseos": [_resumen_prenda(p) for p in prendas if p.get("deseo")],
        "outfits": [{"id": o["id"], "nombre": o["nombre"], "prendas": o["prendas"]} for o in store.listar_outfits()],
        "app": _url_app(),
        "probador_disponible": tryon.disponible(),
    })


@mcp.tool()
def guardar_prenda(imagen: str, nombre: str, categoria: str, color: str = "", notas: str = "",
                   lado: str = "", lista_de_deseos: bool = False, precio: str = "", moneda: str = "") -> str:
    """Guarda una prenda o accesorio a partir de una foto (ruta local del adjunto o URL http).
    categoria: superior (polera o camisa), abrigo (polerón, chaqueta, parka, o saco de traje / blazer), inferior (pantalon,
    bermuda o short, falda, calza, pantalon_traje: se puede poner directo el tipo como categoría), vestido, traje (un traje
    completo en una sola foto: saco + pantalón), calzado (zapatos, zapatillas, botas… o sandalias), sombrero (gorro, jockey), lentes, aros, collar,
    bufanda, corbata (o humita; va con camisa), cinturon, reloj, pulsera, bolso (cartera, mochila) u
    accesorio (otro). Se aceptan sinónimos.
    lado: para reloj, pulsera y bolso, «izquierda» o «derecha» (la mano del usuario).
    lista_de_deseos=true: es ropa que aún no tiene y quiere probarse (va a «Mi lista de deseos», no al closet);
    ahí puede llevar precio (opcional) y moneda CLP o USD.
    Mejor una foto de la prenda sola, sobre fondo liso."""
    try:
        p = store.guardar_prenda(store.leer_origen(imagen), nombre, categoria, color, notas, lado=lado,
                                 deseo=bool(lista_de_deseos), precio=(precio or None) if lista_de_deseos else None,
                                 moneda=moneda)
    except (ValueError, OSError) as e:
        return "Error: %s" % e
    aviso = "" if p.get("recorte") else (
        " (sin recorte: instala rembg para quitar el fondo)" if not store.rembg_disponible() else
        " (no se pudo quitar el fondo)")
    return "Prenda guardada%s.\n%s" % (aviso, _json(_resumen_prenda(p)))


@mcp.tool()
def definir_avatar(imagen: str) -> str:
    """Define el avatar del usuario con una foto suya de cuerpo entero (ruta local o URL). Para mejores
    resultados: de frente, brazos a los costados, ropa ajustada, buena luz y fondo simple."""
    try:
        a = store.definir_avatar(store.leer_origen(imagen))
    except (ValueError, OSError) as e:
        return "Error: %s" % e
    return "Avatar listo%s. Ya puedes probarte ropa con probar_outfit o verla en %s" % (
        "" if a.get("recorte") else " (sin recorte de fondo)", _url_app())


@mcp.tool()
def probar_outfit(prenda_ids: list[str], seed: int = 42, accesorios_ia: bool = False,
                  fondo_limpio: bool = True, por_dentro: bool = False, abrochado: bool | None = None) -> list:
    """Genera una foto realista del usuario con esas prendas y accesorios (ids de ver_armario). Si hay una
    API key con un modelo de imagen (motor de la vista realista: auto/ruffs), se hace de una sola pasada con
    todas las prendas y salen 2 poses (~US$0,05 cada una, ~20 s). Si no, con Hugging Face (gratis): la IA
    viste la ropa por capas (~20 s por prenda) y luego se agregan zapatos y accesorios; ahí
    accesorios_ia=true hace que FLUX.1 Kontext los ponga con luz y sombras reales. Si ya se generó,
    sale al instante (sin costo). fondo_limpio=false deja el fondo original de la foto. por_dentro=true mete la
    polera/camisa en el pantalón o la falda (lo clásico en looks formales, semi formales y de oficina);
    por defecto va por fuera. abrochado=true cierra la chaqueta/abrigo/polerón, false la deja abierta;
    sin indicarlo queda como la viste el probador."""
    try:
        r = tryon.probar([str(i) for i in prenda_ids], seed=int(seed), accesorios_ia=bool(accesorios_ia),
                         fondo_limpio=bool(fondo_limpio), por_dentro=bool(por_dentro),
                         abrochado=None if abrochado is None else bool(abrochado))
    except (tryon.ErrorProbador, KeyError, ValueError) as e:
        return ["Error: %s" % (e.args[0] if e.args else e)]
    _ULTIMAS[(tuple(sorted(str(i) for i in prenda_ids)), bool(r.get("por_dentro")),
              r.get("abrochado"))] = Path(r["ruta"]).name
    texto = "Listo%s (modelo: %s). Imagen: %s" % (
        " (ya estaba generada)" if r.get("desde_cache") else "", r.get("modelo") or "?", r.get("ruta"))
    if r.get("agregados"):
        texto += "\nAccesorios %s: %s." % ("puestos con IA" if "Kontext" in (r.get("modelo") or "")
                                             else "pegados encima", ", ".join(r["agregados"]))
    if r.get("aviso"):
        texto += "\n" + r["aviso"]
    if r.get("por_dentro"):
        texto += "\nPolera/camisa por dentro."
    if r.get("costo_usd"):
        texto += "\nCostó US$%.3f (%d pose%s)." % (r["costo_usd"], len(r.get("urls") or [1]),
                                                  "s" if len(r.get("urls") or [1]) > 1 else "")
    if len(r.get("urls") or []) > 1:
        texto += "\nOtras poses: %s" % ", ".join(r["urls"][1:])
    if r.get("abrochado") is not None:
        texto += "\nChaqueta %s." % ("abrochada" if r["abrochado"] else "abierta")
    return [texto, Image(path=r["ruta"])]


@mcp.tool()
def guardar_outfit(nombre: str, prenda_ids: list[str], por_dentro: bool = False,
                   abrochado: bool | None = None) -> str:
    """Guarda una combinación de prendas con un nombre (por ejemplo «Lunes oficina»).
    por_dentro=true: la polera/camisa va metida en el pantalón o la falda.
    abrochado=true/false: la chaqueta o abrigo abrochado o abierto (sin indicarlo, como en la foto)."""
    try:
        abrochado = None if abrochado is None else bool(abrochado)
        resultado = _ULTIMAS.get((tuple(sorted(str(i) for i in prenda_ids)), bool(por_dentro), abrochado), "")
        o = store.guardar_outfit(nombre, [str(i) for i in prenda_ids], resultado, bool(por_dentro), abrochado)
    except (KeyError, ValueError) as e:
        return "Error: %s" % (e.args[0] if e.args else e)
    return "Outfit guardado.\n%s" % _json({"id": o["id"], "nombre": o["nombre"], "prendas": o["prendas"],
                                            "por_dentro": o["por_dentro"], "abrochado": o["abrochado"]})


@mcp.tool()
def editar_prenda(prenda_id: str, nombre: str = "", categoria: str = "", color: str = "", notas: str = "",
                  lado: str = "", tipo: str = "") -> str:
    """Cambia los datos de una prenda (lado: izquierda/derecha para reloj, pulsera o bolso; tipo para la
    parte de abajo: pantalon, bermuda, falda, calza o pantalon_traje; de arriba: polera o camisa; calzado: zapatos o
    sandalias; abrigo: chaqueta o saco); los campos vacíos no se tocan."""
    campos = {k: v for k, v in {"nombre": nombre, "categoria": categoria, "color": color, "notas": notas,
                                "lado": lado, "tipo": tipo}.items() if v}
    try:
        p = store.actualizar_prenda(prenda_id, **campos)
    except (KeyError, ValueError) as e:
        return "Error: %s" % (e.args[0] if e.args else e)
    return _json(_resumen_prenda(p))


@mcp.tool()
def mover_prenda(prenda_id: str, destino: str) -> str:
    """Pasa una prenda de la lista de deseos a su armario (destino «armario», por ejemplo cuando ya la
    compró) o del armario a la lista de deseos (destino «deseos»)."""
    d = str(destino or "").strip().lower()
    if d not in ("armario", "closet", "deseos", "lista_de_deseos", "lista de deseos"):
        return "Error: destino debe ser «armario» o «deseos»."
    try:
        p = store.actualizar_prenda(prenda_id, deseo=d.startswith(("deseo", "lista")))
    except KeyError as e:
        return "Error: %s" % e.args[0]
    return "«%s» ahora está en %s." % (p["nombre"], "su lista de deseos" if p["deseo"] else "su armario")


@mcp.tool()
def borrar_prenda(prenda_id: str, confirmar: bool = False) -> str:
    """Borra una prenda y sus fotos. Sin confirmar=true solo muestra cuál se borraría: pregunta antes."""
    try:
        p = store.obtener_prenda(prenda_id)
        if not confirmar:
            return "Se borraría «%s» (%s) para siempre. Pide confirmación y vuelve a llamar con confirmar=true." % (
                p["nombre"], p["categoria"])
        store.borrar_prenda(prenda_id)
    except KeyError as e:
        return "Error: %s" % e.args[0]
    return "Prenda «%s» borrada." % p["nombre"]


@mcp.tool()
def estilista(estilista_id: str = "") -> str:
    """Sin id: lista los estilistas del armario (old money, casual, semi formal, formal, streetwear,
    minimalista, athleisure, oficina…). Con id: su criterio de estilo y el closet del usuario, para que
    respondas como ese estilista y armes outfits con prendas reales (luego probar_outfit con los ids)."""
    if not estilista_id:
        return _json([{k: e[k] for k in ("id", "nombre", "titulo", "para")} for e in estilistas.listar()])
    try:
        avatar = store.obtener_avatar()
        return estilistas.instrucciones(estilista_id, store.listar_prendas(), [], bool(avatar),
                                        store.preferencias_estilistas()).replace(
            "Cuando propongas un outfit concreto con prendas del closet, termina con UNA línea exacta",
            "Cuando propongas un outfit concreto, puedes mostrárselo con probar_outfit; si lo prefieres, deja").replace(
            estilistas.REGLA_PALETA,
            "- Si el usuario pide ver la paleta de colores, dásela como tabla: color, #hex y rol (base, secundario, acento).")
    except KeyError as e:
        return "Error: %s" % e.args[0]


@mcp.tool()
def abrir_armario() -> str:
    """Enlace a la app del closet virtual, donde el usuario ve su avatar y le pone las prendas en 2D.
    Muéstralo como enlace Markdown tal cual: [Abrir el armario](/armario)."""
    return ("Closet virtual: [Abrir el armario](%s). También está en la barra lateral de RUFFS, «Armario»."
            % _url_app())


if __name__ == "__main__":
    mcp.run()
