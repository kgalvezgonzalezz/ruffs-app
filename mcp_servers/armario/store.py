"""
store.py - RUFFS: almacén del armario virtual (prendas, avatar, outfits y pruebas).

Todo vive en data/armario/ (o RUFFS_ARMARIO_DIR), que no se sube al repositorio:

    armario.db          SQLite con prendas, outfits, ajustes y la caché de pruebas
    prendas/            foto original (.jpg) y recorte sin fondo (.png) de cada prenda
    avatar/             tu foto de cuerpo entero y su recorte
    resultados/         pruebas realistas ya generadas (se reutilizan)

El servidor MCP (server.py) y la app web (/armario) usan este mismo módulo, así
lo que guardas desde el chat aparece en la app y al revés.

Quitar el fondo usa rembg en la CPU si está instalado (requirements-optional.txt);
si no, la prenda se guarda igual, solo sin recorte.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import sqlite3
import threading
import unicodedata
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps

ROOT = Path(__file__).resolve().parents[2]

MAX_BYTES = 15 * 1024 * 1024        # foto subida
MAX_LADO_ORIGINAL = 1600            # px, lado mayor de la foto guardada
MAX_LADO_RECORTE = 1000

# categoría -> tipo de prenda para el probador (None = no la viste la IA de prueba
# realista; se pone encima como recorte), capa de dibujo (más alta = encima), grupo
# de la app y si se elige mano/lado.
CATEGORIAS: dict[str, dict[str, Any]] = {
    "calzado": {"tryon": None, "capa": 1, "nombre": "Zapatos / zapatillas", "grupo": "calzado"},
    "inferior": {"tryon": "lower_body", "capa": 2, "nombre": "Parte de abajo", "grupo": "abajo"},
    "vestido": {"tryon": "dresses", "capa": 3, "nombre": "Vestido / enterito", "grupo": "vestidos"},
    "superior": {"tryon": "upper_body", "capa": 4, "nombre": "Polera / camisa", "grupo": "arriba"},
    "corbata": {"tryon": None, "capa": 5, "nombre": "Corbata / humita", "grupo": "accesorios",
                "requiere": "superior"},
    "cinturon": {"tryon": None, "capa": 5, "nombre": "Cinturón", "grupo": "accesorios"},
    "abrigo": {"tryon": "upper_body", "capa": 6, "nombre": "Polerón / chaqueta", "grupo": "abrigos"},
    "bufanda": {"tryon": None, "capa": 7, "nombre": "Bufanda / pañuelo", "grupo": "accesorios"},
    "collar": {"tryon": None, "capa": 8, "nombre": "Collar / cadena", "grupo": "accesorios"},
    "reloj": {"tryon": None, "capa": 8, "nombre": "Reloj", "grupo": "accesorios", "lado": "izquierda"},
    "pulsera": {"tryon": None, "capa": 8, "nombre": "Pulsera", "grupo": "accesorios", "lado": "derecha"},
    "aros": {"tryon": None, "capa": 8, "nombre": "Aros / aretes", "grupo": "accesorios"},
    "bolso": {"tryon": None, "capa": 9, "nombre": "Bolso / cartera", "grupo": "accesorios", "lado": "derecha"},
    "lentes": {"tryon": None, "capa": 10, "nombre": "Lentes", "grupo": "accesorios"},
    "sombrero": {"tryon": None, "capa": 11, "nombre": "Sombrero / gorro", "grupo": "accesorios"},
    "accesorio": {"tryon": None, "capa": 9, "nombre": "Otro accesorio", "grupo": "accesorios"},
    # Traje completo en una sola foto (saco + pantalón): ocupa el lugar de la chaqueta y de la parte de abajo
    "traje": {"tryon": "dresses", "capa": 6, "nombre": "Traje (conjunto)", "grupo": "trajes"},
}
# Lo que no se puede llevar a la vez (por casillero): el vestido reemplaza arriba y abajo; el traje,
# la chaqueta y la parte de abajo.
EXCLUYE: dict[str, tuple[str, ...]] = {
    "vestido": ("superior", "inferior", "traje"), "superior": ("vestido",), "inferior": ("vestido", "traje"),
    "traje": ("abrigo", "inferior", "vestido"), "abrigo": ("traje",),
}
LADOS = ("izquierda", "derecha")   # del avatar: su mano izquierda sale a la derecha de la foto

# La parte de abajo se divide en tipos: el probador los viste igual (Leffa, lower_body), pero los
# largos (pantalón, calza) se alargan después hasta los tobillos con FLUX.1 Kontext, porque Leffa
# tiende a dejarlos a la altura de la rodilla.
TIPOS_ABAJO: dict[str, dict[str, Any]] = {
    "pantalon": {"nombre": "Pantalón", "largo": True, "en": "full-length trousers"},
    "bermuda": {"nombre": "Bermuda / short", "largo": False, "en": "shorts"},
    "falda": {"nombre": "Falda", "largo": False, "en": "skirt"},
    "calza": {"nombre": "Calza / leggings", "largo": True, "en": "full-length leggings"},
    "pantalon_traje": {"nombre": "Pantalón de traje", "largo": True, "en": "full-length tailored suit trousers"},
}
_ALIAS_TIPO = {   # lo más específico primero
    "pantalon_traje": ("pantalon de traje", "pantalones de traje", "pantalon de vestir", "suit trousers", "suit pants"),
    "calza": ("calza", "calzas", "leggings", "legging", "malla", "jegging", "tights"),
    "falda": ("falda", "faldas", "minifalda", "pollera", "skirt", "skort"),
    "bermuda": ("bermuda", "bermudas", "short", "shorts", "pantaloneta", "pantalon corto", "pantalones cortos"),
    "pantalon": ("pantalon", "pantalones", "jeans", "jean", "buzo", "jogger", "chino", "cargo", "pants",
                 "trousers", "palazzo", "culotte"),
}

# Otras categorías con tipos (mismo casillero, pero se ven y se describen distinto). El primero es el
# de siempre: las prendas guardadas antes quedan con ese tipo salvo que el nombre diga otra cosa.
TIPOS_ARRIBA: dict[str, dict[str, Any]] = {
    "polera": {"nombre": "Polera / top", "en": "top (t-shirt, polo or top)"},
    "camisa": {"nombre": "Camisa casual", "en": "casual button-up shirt or blouse"},
    "camisa_formal": {"nombre": "Camisa formal / de vestir", "en": "formal dress shirt"},
}
TIPOS_CALZADO: dict[str, dict[str, Any]] = {
    "zapatos": {"nombre": "Zapatos / zapatillas", "en": "shoes"},
    "sandalias": {"nombre": "Sandalias", "en": "sandals"},
}
TIPOS_ABRIGO: dict[str, dict[str, Any]] = {
    "chaqueta": {"nombre": "Polerón / chaqueta", "en": "outer layer (jacket, coat or hoodie)"},
    "saco": {"nombre": "Saco de traje / blazer", "en": "tailored suit jacket (blazer)"},
}
TIPOS: dict[str, dict[str, dict[str, Any]]] = {
    "superior": TIPOS_ARRIBA, "inferior": TIPOS_ABAJO, "calzado": TIPOS_CALZADO, "abrigo": TIPOS_ABRIGO,
}
TIPO_DEFECTO = {"superior": "polera", "inferior": "pantalon", "calzado": "zapatos", "abrigo": "chaqueta"}
_ALIAS_TIPOS: dict[str, dict[str, tuple[str, ...]]] = {
    "inferior": _ALIAS_TIPO,
    "superior": {"camisa_formal": ("camisa formal", "camisa de vestir", "camisas de vestir", "camisa de traje",
                                   "camisa blanca de vestir", "dress shirt", "camisa de smoking", "camisa francesa"),
                 "camisa": ("camisa", "camisas", "blusa", "blusas", "shirt", "button up", "button-up", "oxford",
                            "guayabera", "camisola"),
                 "polera": ("polera", "poleras", "camiseta", "remera", "playera", "top", "musculosa", "polo",
                            "t-shirt", "tshirt", "tee", "body")},
    "calzado": {"sandalias": ("sandalia", "sandalias", "chala", "chalas", "ojota", "ojotas", "hawaianas",
                              "chancla", "chanclas", "slides", "sandals", "flip flops", "birkenstock"),
                "zapatos": ("zapato", "zapatos", "zapatilla", "zapatillas", "bota", "botas", "botin", "botines",
                            "mocasin", "tacos", "tenis", "sneakers", "shoes")},
    "abrigo": {"saco": ("saco de traje", "saco", "blazer", "americana", "chaqueta de traje", "suit jacket",
                        "vestón", "veston"),
               "chaqueta": ("chaqueta", "polerón", "poleron", "parka", "casaca", "sweater", "hoodie")},
}

# El orden importa: lo más específico primero («chaleco de abrigo» antes que «chaleco»).
_ALIAS = {
    "abrigo": ("chaqueta", "casaca", "parka", "abrigo", "cortaviento", "blazer", "chamarra", "campera",
               "saco", "jacket", "coat", "chaleco de abrigo", "poleron", "polerón", "sudadera", "hoodie",
               "canguro", "sweater", "sueter", "suéter", "chaleco", "jersey", "cardigan", "cárdigan",
               "chomba", "polar", "impermeable", "gabardina", "trench"),
    "superior": ("polera", "camiseta", "remera", "playera", "camisa", "blusa", "top", "musculosa",
                 "polo", "upper", "upper_body", "arriba", "tshirt", "t-shirt", "camisilla", "body"),
    "inferior": ("pantalon", "pantalón", "pantalones", "jeans", "jean", "falda", "pollera", "short", "shorts",
                 "bermuda", "buzo", "jogger", "calza", "calzas", "leggings", "lower", "lower_body", "abajo",
                 "chino", "cargo", "skirt", "pants"),
    "vestido": ("vestido", "enterito", "jumpsuit", "overol", "mono", "dress", "dresses"),
    "calzado": ("zapatilla", "zapatillas", "zapato", "zapatos", "bota", "botas", "botin", "botines",
                "sandalia", "sandalias", "tenis", "shoes", "sneakers", "chala", "chalas", "pantufla",
                "mocasin", "mocasín", "taco", "tacos", "tacones", "alpargata", "calzado"),
    "cinturon": ("cinturon", "cinturón", "correa", "cinto", "belt"),
    "bufanda": ("bufanda", "pañuelo", "panuelo", "foulard", "cuello polar", "scarf"),
    "collar": ("collar", "cadena", "colgante", "gargantilla", "medalla", "necklace"),
    "reloj": ("reloj", "smartwatch", "watch"),
    "pulsera": ("pulsera", "brazalete", "esclava", "bracelet"),
    "aros": ("aros", "aro", "aretes", "arete", "pendientes", "pendiente", "zarcillos", "earrings"),
    "bolso": ("bolso", "cartera", "mochila", "morral", "riñonera", "rinonera", "banano", "bag", "tote"),
    "lentes": ("lentes", "gafas", "anteojos", "lentes de sol", "glasses", "sunglasses"),
    "sombrero": ("sombrero", "gorro", "jockey", "gorra", "boina", "beanie", "hat", "cap", "visera", "capucha"),
    "corbata": ("corbata", "corbatas", "humita", "pajarita", "corbatin", "corbatín", "tie", "bow tie"),
    "accesorio": ("accesorio", "accesorios", "guantes", "pinche", "cintillo", "tirantes", "suspensores"),
    "traje": ("traje", "trajes", "terno", "ternos", "traje completo", "traje formal", "conjunto formal", "suit",
              "smoking", "esmoquin", "tuxedo"),
}

_LOCK = threading.Lock()
_REMBG = {"sesion": None, "error": ""}


# ─── rutas ───────────────────────────────────────────────────────────────────

def base_dir() -> Path:
    base = Path(os.environ.get("RUFFS_ARMARIO_DIR") or (ROOT / "data" / "armario"))
    for sub in ("prendas", "avatar", "resultados"):
        (base / sub).mkdir(parents=True, exist_ok=True)
    return base


def ruta_archivo(tipo: str, nombre: str) -> Path | None:
    """Ruta segura a un archivo del armario (None si no existe o es inválido)."""
    if tipo not in ("prendas", "avatar", "resultados"):
        return None
    if not re.fullmatch(r"[A-Za-z0-9_\-]+\.(jpg|png|webp)", nombre or ""):
        return None
    p = base_dir() / tipo / nombre
    return p if p.is_file() else None


def _conn() -> sqlite3.Connection:
    c = sqlite3.connect(base_dir() / "armario.db", timeout=15)
    c.row_factory = sqlite3.Row
    c.executescript(
        """
        CREATE TABLE IF NOT EXISTS prendas (
            id TEXT PRIMARY KEY, nombre TEXT NOT NULL, categoria TEXT NOT NULL,
            color TEXT DEFAULT '', notas TEXT DEFAULT '', original TEXT NOT NULL,
            recorte TEXT DEFAULT '', huella TEXT DEFAULT '', ajuste TEXT DEFAULT '{}',
            creada TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS outfits (
            id TEXT PRIMARY KEY, nombre TEXT NOT NULL, prendas TEXT NOT NULL,
            resultado TEXT DEFAULT '', creado TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS config (clave TEXT PRIMARY KEY, valor TEXT);
        CREATE TABLE IF NOT EXISTS pruebas (
            clave TEXT PRIMARY KEY, archivo TEXT NOT NULL, modelo TEXT DEFAULT '', creada TEXT NOT NULL
        );
        """
    )
    columnas = {r[1] for r in c.execute("PRAGMA table_info(prendas)")}
    if "lado" not in columnas:                      # bases creadas antes de los accesorios
        c.execute("ALTER TABLE prendas ADD COLUMN lado TEXT DEFAULT ''")
    if "tipo" not in columnas:                      # bases de antes de separar pantalón, bermuda, falda…
        c.execute("ALTER TABLE prendas ADD COLUMN tipo TEXT DEFAULT ''")
    if "deseo" not in columnas:                     # lista de deseos: ropa que aún no tienes
        c.execute("ALTER TABLE prendas ADD COLUMN deseo INTEGER DEFAULT 0")
    if "paleta" not in columnas:                    # tonos medidos de la foto (JSON), para los estilistas
        c.execute("ALTER TABLE prendas ADD COLUMN paleta TEXT DEFAULT ''")
    if "precio" not in columnas:                    # lista de deseos: cuánto cuesta (opcional)
        c.execute("ALTER TABLE prendas ADD COLUMN precio REAL DEFAULT NULL")
        c.execute("ALTER TABLE prendas ADD COLUMN moneda TEXT DEFAULT ''")
    if "medidas" not in {r[1] for r in c.execute("PRAGMA table_info(pruebas)")}:
        c.execute("ALTER TABLE pruebas ADD COLUMN medidas TEXT DEFAULT ''")
    col_pruebas = {r[1] for r in c.execute("PRAGMA table_info(pruebas)")}
    if "costo_usd" not in col_pruebas:              # lo que costó (vista realista con tu API key)
        c.execute("ALTER TABLE pruebas ADD COLUMN costo_usd REAL DEFAULT NULL")
    if "extras" not in col_pruebas:                 # las otras poses (JSON con nombres de archivo)
        c.execute("ALTER TABLE pruebas ADD COLUMN extras TEXT DEFAULT ''")
    if "por_dentro" not in {r[1] for r in c.execute("PRAGMA table_info(outfits)")}:
        c.execute("ALTER TABLE outfits ADD COLUMN por_dentro INTEGER DEFAULT 0")
    if "abrochado" not in {r[1] for r in c.execute("PRAGMA table_info(outfits)")}:
        c.execute("ALTER TABLE outfits ADD COLUMN abrochado INTEGER DEFAULT NULL")
    return c


def _ahora() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


# ─── utilidades ──────────────────────────────────────────────────────────────

def _sin_tildes(s: str) -> str:
    return "".join(ch for ch in unicodedata.normalize("NFD", s) if unicodedata.category(ch) != "Mn")


def normalizar_categoria(valor: str) -> str:
    v = _sin_tildes(str(valor or "").strip().lower())
    if v in CATEGORIAS:
        return v
    for cat, tipos in _ALIAS_TIPOS.items():          # el tipo como categoría: «sandalias», «camisa», «saco»…
        if v in tipos or any(v == _sin_tildes(a) for al in tipos.values() for a in al):
            return cat
    for cat, alias in _ALIAS.items():
        if any(v == _sin_tildes(a) for a in alias):
            return cat
    for cat, alias in _ALIAS.items():
        if any(_sin_tildes(a) in v for a in alias if len(a) > 3):
            return cat
    raise ValueError(
        "Categoría desconocida: %r. Usa una de: %s." % (valor, ", ".join(CATEGORIAS))
    )


def adivinar_tipo(*textos: str, categoria: str = "inferior") -> str:
    """Tipo según el nombre o la categoría escrita («Bermuda de lino» → bermuda, «Camisa Oxford» → camisa)."""
    v = _sin_tildes(" ".join(str(t or "") for t in textos).lower())
    for tipo, alias in _ALIAS_TIPOS.get(categoria, {}).items():
        if any(re.search(r"\b%s\b" % re.escape(_sin_tildes(a)), v) for a in alias):
            return tipo
    return TIPO_DEFECTO.get(categoria, "")


def normalizar_tipo(valor: str, categoria: str = "inferior") -> str:
    v = _sin_tildes(str(valor or "").strip().lower())
    tipos = TIPOS.get(categoria, {})
    if not v:
        return ""
    if v in tipos:
        return v
    for tipo, alias in _ALIAS_TIPOS.get(categoria, {}).items():
        if v in (_sin_tildes(a) for a in alias):
            return tipo
    raise ValueError("Tipo desconocido para %s: %r. Usa uno de: %s." % (categoria, valor, ", ".join(tipos) or "(ninguno)"))


def es_tipo_escrito(valor: str, categoria: str) -> bool:
    """¿La «categoría» que escribieron es en realidad un tipo («sandalias», «bermuda», «camisa»)?"""
    v = _sin_tildes(str(valor or "").strip().lower())
    return v in TIPOS.get(categoria, {}) or any(v == _sin_tildes(a) for al in _ALIAS_TIPOS.get(categoria, {}).values()
                                                   for a in al)


def tipo_clave(prenda: dict[str, Any]) -> str:
    """El tipo para las claves de caché: el de siempre cuenta como «» (así no cambian las claves viejas)."""
    cat = prenda.get("categoria")
    t = prenda.get("tipo") or ""
    return t if cat == "inferior" or t != TIPO_DEFECTO.get(cat) else ""


def es_camisa(prenda: dict[str, Any]) -> bool:
    """Una camisa (casual o formal): se puede mostrar abierta o cerrada."""
    return prenda.get("categoria") == "superior" and prenda.get("tipo") in ("camisa", "camisa_formal")


def sobrecamisa(prendas: list[dict[str, Any]]) -> dict[str, Any] | None:
    """La camisa casual que va abierta ENCIMA de otra prenda de arriba (ocupa el casillero de la chaqueta)."""
    arriba = [p for p in prendas if p["categoria"] == "superior"]
    if len(arriba) < 2:
        return None
    casuales = [p for p in arriba if p.get("tipo") == "camisa"]
    return casuales[-1] if casuales else arriba[-1]


def es_largo(prenda: dict[str, Any]) -> bool:
    return prenda.get("categoria") == "inferior" and TIPOS_ABAJO.get(prenda.get("tipo") or "", {}).get("largo", False)


def normalizar_lado(categoria: str, lado: str = "") -> str:
    """Mano/lado para reloj, pulsera y bolso ('' para lo demás)."""
    defecto = CATEGORIAS.get(categoria, {}).get("lado")
    if not defecto:
        return ""
    v = _sin_tildes(str(lado or "").strip().lower())
    if v in ("izquierda", "izq", "izquierdo", "left", "l"):
        return "izquierda"
    if v in ("derecha", "der", "derecho", "right", "r"):
        return "derecha"
    if v:
        raise ValueError("lado debe ser izquierda o derecha.")
    return defecto


def _es_heic(datos: bytes) -> bool:
    return datos[4:8] == b"ftyp" and datos[8:12] in (b"heic", b"heix", b"hevc", b"heim", b"heis", b"mif1", b"msf1")


def _abrir_imagen(datos: bytes) -> Image.Image:
    if len(datos) > MAX_BYTES:
        raise ValueError("La imagen pesa más de 15 MB.")
    if _es_heic(datos) and not _heic_soportado():
        raise ValueError("La foto está en formato HEIC/HEIF, que RUFFS no abre. En la cámara del teléfono "
                         "elige JPEG («Más compatible»), o compártela o expórtala como JPG.")
    try:
        im = Image.open(io.BytesIO(datos))
        im.load()
    except Exception as e:  # noqa: BLE001
        raise ValueError("No es una imagen válida (%s)." % type(e).__name__) from e
    im = ImageOps.exif_transpose(im)
    if im.mode not in ("RGB", "RGBA"):
        im = im.convert("RGBA" if "A" in im.getbands() else "RGB")
    return im


def _achicar(im: Image.Image, lado: int) -> Image.Image:
    if max(im.size) > lado:
        im = im.copy()
        im.thumbnail((lado, lado), Image.LANCZOS)
    return im


def _plano(im: Image.Image, fondo=(255, 255, 255)) -> Image.Image:
    if im.mode == "RGBA":
        lienzo = Image.new("RGB", im.size, fondo)
        lienzo.paste(im, mask=im.split()[3])
        return lienzo
    return im.convert("RGB")


def leer_origen(origen: str) -> bytes:
    """Bytes de una imagen desde una ruta local (absoluta o relativa a RUFFS) o una URL http(s)."""
    origen = str(origen or "").strip().strip('"').strip("'")
    if not origen:
        raise ValueError("Falta la ruta o URL de la imagen.")
    if re.match(r"^https?://", origen, re.I):
        import urllib.request

        req = urllib.request.Request(origen, headers={"User-Agent": "RUFFS-armario/1.0"})
        with urllib.request.urlopen(req, timeout=30) as r:  # noqa: S310 (URL dada por el usuario)
            datos = r.read(MAX_BYTES + 1)
        return datos
    p = Path(origen).expanduser()
    if not p.is_absolute():
        p = ROOT / p
    if not p.is_file():
        raise ValueError("No encuentro el archivo: %s" % origen)
    return p.read_bytes()


def rembg_disponible() -> bool:
    try:
        import importlib.util

        return importlib.util.find_spec("rembg") is not None
    except Exception:  # noqa: BLE001
        return False


def quitar_fondo(im: Image.Image, ajustar: bool = True, lado: int = MAX_LADO_RECORTE) -> Image.Image | None:
    """Recorte RGBA sin fondo, ajustado a la prenda (o del tamaño de la foto si
    ajustar=False). None si rembg no está o falla."""
    if not rembg_disponible():
        return None
    try:
        with _LOCK:
            if _REMBG["sesion"] is None:
                from rembg import new_session

                _REMBG["sesion"] = new_session(os.environ.get("RUFFS_ARMARIO_REMBG", "isnet-general-use"))
            from rembg import remove

            out = remove(_achicar(im, lado).convert("RGB"), session=_REMBG["sesion"])
        if not isinstance(out, Image.Image):
            out = Image.open(io.BytesIO(out))
        out = out.convert("RGBA")
        caja = out.split()[3].point(lambda a: 255 if a > 16 else 0).getbbox()
        if not caja:
            return None
        return out.crop(caja) if ajustar else out
    except Exception as e:  # noqa: BLE001
        _REMBG["error"] = "%s: %s" % (type(e).__name__, e)
        return None


def _heic_soportado() -> bool:
    try:
        from pillow_heif import register_heif_opener  # opcional
    except ImportError:
        return False
    register_heif_opener()
    return True


def _huella(datos: bytes) -> str:
    return hashlib.sha1(datos).hexdigest()[:16]


# ─── tonos reales de la prenda (medidos de la foto, en tu equipo) ─────────────────────────
# Nombres de color en español con un RGB de referencia; se elige el más cercano en espacio Lab.
_COLORES: tuple[tuple[str, tuple[int, int, int]], ...] = (
    ("negro", (20, 20, 22)), ("gris oscuro", (68, 68, 72)), ("gris", (128, 128, 130)), ("gris claro", (190, 190, 192)),
    ("blanco", (245, 245, 242)), ("crema", (238, 228, 205)), ("beige", (210, 190, 155)), ("camel", (190, 140, 85)),
    ("café", (120, 80, 45)), ("café oscuro", (70, 45, 28)), ("burdeo", (110, 25, 40)), ("rojo", (200, 35, 40)),
    ("rosado", (235, 150, 170)), ("fucsia", (210, 40, 130)), ("naranjo", (235, 120, 35)), ("mostaza", (200, 160, 40)),
    ("amarillo", (240, 215, 50)), ("verde oliva", (110, 110, 50)), ("verde oscuro", (30, 75, 45)), ("verde", (60, 150, 70)),
    ("verde menta", (160, 220, 190)), ("turquesa", (40, 180, 180)), ("celeste", (150, 195, 235)), ("azul", (40, 90, 190)),
    ("azul marino", (25, 35, 70)), ("azul petróleo", (25, 80, 95)), ("lila", (190, 160, 215)), ("morado", (100, 45, 130)),
    # tonos apagados (los de la ropa real, que con nombres «puros» quedarían como gris)
    ("verde militar", (70, 70, 45)), ("verde salvia", (150, 165, 140)), ("verde agua", (170, 210, 190)),
    ("caqui", (150, 140, 100)), ("vino", (70, 25, 35)), ("azul acero", (95, 125, 155)), ("azul grisáceo", (110, 125, 145)),
    ("chocolate", (70, 50, 40)), ("cognac", (135, 70, 45)), ("terracota", (180, 90, 60)), ("topo", (130, 110, 100)),
    ("arena", (205, 195, 180)), ("albaricoque", (240, 190, 150)),
)
VERSION_PALETA = 1


def _lab(rgb: tuple[int, int, int]) -> tuple[float, float, float]:
    def lin(c: float) -> float:
        c /= 255
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (lin(float(x)) for x in rgb)
    x, y, z = (r * .4124 + g * .3576 + b * .1805) / .95047, r * .2126 + g * .7152 + b * .0722, \
        (r * .0193 + g * .1192 + b * .9505) / 1.08883
    f = lambda t: t ** (1 / 3) if t > 0.008856 else 7.787 * t + 16 / 116
    fx, fy, fz = f(x), f(y), f(z)
    return 116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz)


_COLORES_LAB = tuple((n, _lab(rgb)) for n, rgb in _COLORES)


def nombre_color(rgb: tuple[int, int, int]) -> str:
    L, a, b = _lab(rgb)
    # el tono (a, b) pesa más que la luz: la foto puede estar más clara u oscura que la prenda
    return min(_COLORES_LAB, key=lambda c: (0.6 * (c[1][0] - L)) ** 2 + (c[1][1] - a) ** 2 + (c[1][2] - b) ** 2)[0]


def medir_paleta(ruta: str | Path, maximo: int = 3) -> list[dict[str, Any]]:
    """Hasta `maximo` tonos de la prenda recortada (sin fondo): [{nombre, hex, pct}], del que más ocupa al que
    menos. Los tonos que ocupan menos del 8 % (costuras, sombras, logos chicos) no cuentan."""
    with Image.open(ruta) as im:
        im = ImageOps.exif_transpose(im).convert("RGBA")
        im.thumbnail((96, 96))
        datos = getattr(im, "get_flattened_data", None) or im.getdata   # getdata se va en Pillow 14
        pix = [p[:3] for p in datos() if p[3] > 200]
    if len(pix) < 30:
        return []
    muestra = Image.new("RGB", (len(pix), 1))
    muestra.putdata(pix)
    cuant = muestra.quantize(colors=8, method=Image.Quantize.MEDIANCUT)
    pal = cuant.getpalette() or []
    cuentas: dict[str, list[float]] = {}
    total = float(len(pix))
    for n, idx in cuant.getcolors() or []:
        rgb = tuple(pal[idx * 3: idx * 3 + 3])
        nombre = nombre_color(rgb)          # tonos parecidos (mismo nombre) se suman
        acc = cuentas.setdefault(nombre, [0.0, 0.0, 0.0, 0.0])
        acc[0] += n
        for i in range(3):
            acc[i + 1] += rgb[i] * n
    salida = []
    for nombre, (n, r, g, b) in sorted(cuentas.items(), key=lambda kv: -kv[1][0]):
        pct = round(100 * n / total)
        if pct < 8:
            continue
        salida.append({"nombre": nombre, "hex": "#%02x%02x%02x" % (round(r / n), round(g / n), round(b / n)), "pct": pct})
    return salida[:maximo]


def _paleta_de_fila(r: sqlite3.Row) -> list[dict[str, Any]]:
    try:
        d = json.loads(r["paleta"] or "null")
        return d["tonos"] if isinstance(d, dict) and d.get("v") == VERSION_PALETA else None
    except (ValueError, KeyError, TypeError, IndexError):
        return None


def asegurar_paletas() -> None:
    """Mide los tonos de las prendas que aún no los tienen (las guardadas antes de esta función)."""
    with _conn() as c:
        filas = c.execute("SELECT id, recorte, paleta FROM prendas").fetchall()
    for r in filas:
        if _paleta_de_fila(r) is not None:
            continue
        tonos: list[dict[str, Any]] = []
        if r["recorte"]:
            try:
                tonos = medir_paleta(base_dir() / "prendas" / r["recorte"])
            except Exception:  # noqa: BLE001 — una foto rara no debe romper el armario
                tonos = []
        with _conn() as c:
            c.execute("UPDATE prendas SET paleta = ? WHERE id = ?",
                      (json.dumps({"v": VERSION_PALETA, "tonos": tonos}, ensure_ascii=False), r["id"]))


# ─── precio (lista de deseos) ────────────────────────────────────────────────────────────────
MONEDAS = ("CLP", "USD")


def normalizar_moneda(valor: str) -> str:
    v = _sin_tildes(str(valor or "").strip().upper())
    if v in ("USD", "US$", "US", "DOLAR", "DOLARES", "U$S"):
        return "USD"
    if v in ("", "CLP", "$", "PESO", "PESOS", "CLP$"):
        return "CLP"
    raise ValueError("Moneda desconocida: %r. Usa CLP o USD." % valor)


def normalizar_precio(valor: Any, moneda: str = "CLP") -> float | None:
    """«29.990», «$29990», «45,5», 45.5 → número; vacío o 0 → None (sin precio). En CLP no hay decimales:
    los puntos y comas son de miles."""
    if valor is None:
        return None
    if isinstance(valor, (int, float)):
        n = float(valor)
    else:
        s = re.sub(r"(?i)clp|usd|us\$|\$|\s", "", str(valor))
        if not s:
            return None
        if moneda == "CLP":
            s = re.sub(r"[.,]", "", s)
        elif "," in s and "." in s:
            s = s.replace(",", "")                   # 1,234.50
        else:
            s = s.replace(",", ".")                  # 45,50
        try:
            n = float(s)
        except ValueError:
            raise ValueError("Precio inválido: %r." % valor) from None
    if n <= 0:
        return None
    if n >= 1e10:
        raise ValueError("Precio demasiado alto.")
    return round(n) if moneda == "CLP" else round(n, 2)


# ─── prendas ─────────────────────────────────────────────────────────────────

def _prenda_dict(r: sqlite3.Row) -> dict[str, Any]:
    d = dict(r)
    try:
        d["ajuste"] = json.loads(d.get("ajuste") or "{}")
    except ValueError:
        d["ajuste"] = {}
    cat = CATEGORIAS.get(d["categoria"], {})
    d["capa"] = cat.get("capa", 3)
    d["probable"] = bool(cat.get("tryon"))
    d["grupo"] = cat.get("grupo", "accesorios")
    d["lado"] = d.get("lado") or cat.get("lado") or ""
    tipos = TIPOS.get(d["categoria"])
    if tipos:
        d["tipo"] = d.get("tipo") if d.get("tipo") in tipos else adivinar_tipo(d.get("nombre", ""), categoria=d["categoria"])
        d["nombre_categoria"] = tipos[d["tipo"]]["nombre"]
    else:
        d["tipo"] = ""
        d["nombre_categoria"] = cat.get("nombre", d["categoria"])
    d["deseo"] = bool(d.get("deseo"))   # en la lista de deseos: aún no la tienes, pero te la puedes probar
    d["paleta"] = (_paleta_de_fila(r) if "paleta" in r.keys() else None) or []
    d["precio"] = float(d["precio"]) if d.get("precio") else None
    d["moneda"] = (d.get("moneda") or "CLP") if d["precio"] else ""
    d["url"] = "/api/armario/archivo/prendas/" + (d.get("recorte") or d["original"])
    d["url_original"] = "/api/armario/archivo/prendas/" + d["original"]
    return d


def guardar_prenda(datos: bytes, nombre: str, categoria: str, color: str = "", notas: str = "",
                   recortar: bool = True, lado: str = "", tipo: str = "", deseo: bool = False,
                   precio: Any = None, moneda: str = "") -> dict[str, Any]:
    """deseo=True la guarda en la lista de deseos (no en el closet) hasta que la pases a tu armario.
    precio/moneda (CLP o USD): opcional, lo que cuesta comprarla."""
    cat = normalizar_categoria(categoria)
    moneda = normalizar_moneda(moneda)
    precio = normalizar_precio(precio, moneda)
    lado = normalizar_lado(cat, lado)
    if cat in TIPOS:     # «pantalón», «sandalias», «camisa»… como categoría, o el tipo aparte
        tipo = normalizar_tipo(tipo, cat) or (normalizar_tipo(categoria, cat) if es_tipo_escrito(categoria, cat)
                                              else adivinar_tipo(nombre, categoria=cat))
    else:
        tipo = ""
    nombre = (str(nombre or "").strip() or (TIPOS[cat][tipo]["nombre"] if tipo else CATEGORIAS[cat]["nombre"]))[:80]
    im = _abrir_imagen(datos)
    pid = uuid.uuid4().hex[:12]
    carpeta = base_dir() / "prendas"
    original = pid + ".jpg"
    _plano(_achicar(im, MAX_LADO_ORIGINAL)).save(carpeta / original, "JPEG", quality=90)
    recorte = ""
    if im.mode == "RGBA" and im.split()[3].getextrema()[0] < 250:
        caja = im.split()[3].getbbox()            # ya viene sin fondo (PNG transparente)
        rec = im.crop(caja) if caja else None
    else:
        rec = quitar_fondo(im) if recortar else None
    if rec is not None:
        recorte = pid + ".png"
        _achicar(rec, MAX_LADO_RECORTE).save(carpeta / recorte, "PNG", optimize=True)
    with _conn() as c:
        c.execute(
            "INSERT INTO prendas (id, nombre, categoria, color, notas, original, recorte, huella, ajuste, creada, lado, tipo,"
            " deseo) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (pid, nombre, cat, str(color or "")[:40], str(notas or "")[:300], original, recorte,
             _huella(datos), "{}", _ahora(), lado, tipo, 1 if deseo else 0),
        )
        if precio:
            c.execute("UPDATE prendas SET precio = ?, moneda = ? WHERE id = ?", (precio, moneda, pid))
    asegurar_paletas()
    return obtener_prenda(pid)


def obtener_prenda(pid: str) -> dict[str, Any]:
    with _conn() as c:
        r = c.execute("SELECT * FROM prendas WHERE id = ?", (str(pid),)).fetchone()
    if not r:
        raise KeyError("No existe la prenda %r." % pid)
    return _prenda_dict(r)


def listar_prendas(categoria: str = "", deseo: bool | None = None) -> list[dict[str, Any]]:
    """deseo=None: todas; False: solo el closet; True: solo la lista de deseos."""
    asegurar_paletas()
    donde, vals = [], []
    if categoria:
        donde.append("categoria = ?")
        vals.append(normalizar_categoria(categoria))
    if deseo is not None:
        donde.append("COALESCE(deseo, 0) = ?")
        vals.append(1 if deseo else 0)
    with _conn() as c:
        filas = c.execute("SELECT * FROM prendas%s ORDER BY creada DESC" % (" WHERE " + " AND ".join(donde) if donde else ""),
                          vals).fetchall()
    return [_prenda_dict(r) for r in filas]


def actualizar_prenda(pid: str, **campos: Any) -> dict[str, Any]:
    actual = obtener_prenda(pid)
    sets, vals = [], []
    if campos.get("categoria") and not campos.get("tipo"):
        cat_nueva = normalizar_categoria(campos["categoria"])
        if es_tipo_escrito(campos["categoria"], cat_nueva):
            campos = {**campos, "tipo": campos["categoria"]}   # «categoria: bermuda» también cambia el tipo
    if campos.get("precio") is not None or campos.get("moneda"):
        moneda = normalizar_moneda(campos.get("moneda") or actual.get("moneda") or "CLP")
        if campos.get("precio") is not None:     # 0 o vacío: sin precio
            precio = normalizar_precio(campos["precio"], moneda)
        else:
            precio = actual.get("precio")
        sets += ["precio = ?", "moneda = ?"]
        vals += [precio, moneda if precio else ""]
    for k in ("nombre", "categoria", "color", "notas", "ajuste", "lado", "tipo", "deseo"):
        if k not in campos or campos[k] is None:
            continue
        v = campos[k]
        if k == "deseo":                        # pasarla de la lista de deseos a tu armario (o al revés)
            v = 1 if v else 0
        elif k == "tipo":
            cat_t = normalizar_categoria(campos.get("categoria") or actual["categoria"])
            if cat_t not in TIPOS:
                continue
            v = normalizar_tipo(v, cat_t) or TIPO_DEFECTO[cat_t]
        elif k == "categoria":
            v = normalizar_categoria(v)
        elif k == "lado":
            v = normalizar_lado(normalizar_categoria(campos.get("categoria") or actual["categoria"]), v)
        elif k == "ajuste":
            if not isinstance(v, dict):
                raise ValueError("ajuste debe ser un objeto {x, y, escala, rot}.")
            v = json.dumps({kk: float(v[kk]) for kk in ("x", "y", "escala", "rot") if kk in v})
        else:
            v = str(v)[:300 if k == "notas" else 80]
        sets.append("%s = ?" % k)
        vals.append(v)
    if sets:
        with _conn() as c:
            c.execute("UPDATE prendas SET %s WHERE id = ?" % ", ".join(sets), (*vals, pid))
    return obtener_prenda(pid)


def borrar_prenda(pid: str) -> dict[str, Any]:
    p = obtener_prenda(pid)
    with _conn() as c:
        c.execute("DELETE FROM prendas WHERE id = ?", (pid,))
    for nombre in (p["original"], p.get("recorte")):
        if nombre:
            try:
                (base_dir() / "prendas" / nombre).unlink()
            except OSError:
                pass
    return p


# ─── avatar ──────────────────────────────────────────────────────────────────

VERSION_MEDIDAS = 2   # súbela al cambiar cómo se mide: las medidas guardadas se recalculan


def medir_cuerpo(im: Image.Image) -> dict[str, dict[str, float]] | None:
    """Cabeza, hombros, cintura, cadera y pies del recorte del avatar, en % de la imagen.

    Lee la silueta (canal alfa) fila por fila; con proporciones humanas típicas
    acota cada medida para que un brazo pegado al cuerpo no la deforme. Sirve
    para que la vista 2D ponga cada prenda donde va.
    """
    import numpy as np

    if im.mode != "RGBA":
        return None
    a = np.asarray(im.split()[3]) > 64
    H, W = a.shape
    filas = np.flatnonzero(a.any(axis=1))
    if len(filas) < 40:
        return None
    arriba, abajo = int(filas[0]), int(filas[-1])
    h = abajo - arriba + 1

    def tramo(y: int) -> tuple[int, int] | None:
        xs = np.flatnonzero(a[min(max(y, 0), H - 1)])
        if not len(xs):
            return None
        partes = np.split(xs, np.flatnonzero(np.diff(xs) > 1) + 1)
        p = max(partes, key=len)
        return int(p[0]), int(p[-1])

    def ancho(y: int) -> int:
        t = tramo(y)
        return (t[1] - t[0] + 1) if t else 0

    def zona(y: int, minimo: float, maximo: float) -> dict[str, float]:
        t = tramo(y) or (W // 2, W // 2)
        c = (t[0] + t[1]) / 2
        w = min(max(t[1] - t[0] + 1, minimo * h), maximo * h)
        return {"x": round(100 * c / W, 2), "y": round(100 * y / H, 2), "w": round(100 * w / W, 2)}

    cuello = min(range(int(arriba + .09 * h), int(arriba + .20 * h)), key=ancho)
    hombros_y = int(cuello + .035 * h)
    pies = a[int(abajo - .05 * h):abajo + 1].any(axis=0)
    xs_pies = np.flatnonzero(pies)
    pies_x0, pies_x1 = (int(xs_pies[0]), int(xs_pies[-1])) if len(xs_pies) else (0, W - 1)
    hombros = zona(hombros_y, .17, .30)

    def muneca(lado_foto: str) -> dict[str, float]:
        """Muñeca del brazo que cuelga a ese lado de la foto: el punto más bajo de ese brazo
        mientras sigue separado del tronco (o una estimación si va pegado)."""
        cx = hombros["x"] * W / 100
        mitad = hombros["w"] * W / 200
        mejor = None
        for y in range(int(arriba + .30 * h), int(arriba + .62 * h)):
            xs = np.flatnonzero(a[y])
            if not len(xs):
                continue
            partes = np.split(xs, np.flatnonzero(np.diff(xs) > 1) + 1)
            if len(partes) < 2:
                continue
            p = partes[0] if lado_foto == "izq" else partes[-1]
            centro = (p[0] + p[-1]) / 2
            if (lado_foto == "izq" and centro < cx - mitad * .55) or (lado_foto == "der" and centro > cx + mitad * .55):
                mejor = (centro, y)
        if mejor is None:
            sx = cx - mitad * 1.05 if lado_foto == "izq" else cx + mitad * 1.05
            mejor = (sx, arriba + .47 * h)
        x, y = mejor[0], mejor[1] - .065 * h
        return {"x": round(float(100 * x / W), 2), "y": round(float(100 * y / H), 2)}

    return {
        "v": VERSION_MEDIDAS,
        "cuerpo": {"y": round(100 * arriba / H, 2), "alto": round(100 * h / H, 2), "ancho_ref": round(100 * h / W, 2)},
        "munecas": {"derecha": muneca("izq"), "izquierda": muneca("der")},
        "cabeza": zona(int(arriba + .06 * h), .08, .16) | {"y": round(100 * arriba / H, 2)},
        "hombros": hombros,
        "cintura": zona(int(arriba + .42 * h), .12, .26),
        "cadera": zona(int(arriba + .50 * h), .14, .30),
        "pies": {"x": round(100 * (pies_x0 + pies_x1) / 2 / W, 2), "y": round(100 * (abajo - .06 * h) / H, 2),
                 "w": round(100 * min(max(pies_x1 - pies_x0 + 1, .14 * h), .40 * h) / W, 2)},
    }


def _config(clave: str) -> str:
    with _conn() as c:
        r = c.execute("SELECT valor FROM config WHERE clave = ?", (clave,)).fetchone()
    return r["valor"] if r else ""


def _set_config(**valores: str) -> None:
    with _conn() as c:
        for k, v in valores.items():
            c.execute("INSERT INTO config (clave, valor) VALUES (?, ?) "
                      "ON CONFLICT(clave) DO UPDATE SET valor = excluded.valor", (k, v))


def avatar_oculto() -> bool:
    """El usuario prefiere que la app muestre una silueta en vez de su foto (la foto se sigue usando para la
    vista realista)."""
    return _config("avatar_oculto") == "1"


def poner_avatar_oculto(oculto: bool) -> bool:
    _set_config(avatar_oculto="1" if oculto else "")
    return bool(oculto)


def definir_avatar(datos: bytes) -> dict[str, Any]:
    im = _abrir_imagen(datos)
    huella = _huella(datos)
    carpeta = base_dir() / "avatar"
    for viejo in carpeta.glob("*"):
        try:
            viejo.unlink()
        except OSError:
            pass
    original = "avatar_%s.jpg" % huella
    _plano(_achicar(im, MAX_LADO_ORIGINAL)).save(carpeta / original, "JPEG", quality=92)
    rec = quitar_fondo(im, lado=MAX_LADO_ORIGINAL)        # el avatar se ve grande: más resolución
    recorte = ""
    medidas = None
    if rec is not None:
        recorte = "avatar_%s.png" % huella
        rec = _achicar(rec, MAX_LADO_ORIGINAL)
        rec.save(carpeta / recorte, "PNG", optimize=True)
        medidas = _medir_seguro(rec)
    _set_config(avatar_original=original, avatar_recorte=recorte, avatar_huella=huella,
                avatar_medidas=json.dumps(medidas) if medidas else "")
    return obtener_avatar()


def _medir_seguro(im: Image.Image) -> dict[str, Any] | None:
    try:
        return medir_cuerpo(im)
    except Exception:  # noqa: BLE001 — sin medidas la vista 2D usa posiciones típicas
        return None


def obtener_avatar() -> dict[str, Any] | None:
    original = _config("avatar_original")
    if not original or not (base_dir() / "avatar" / original).is_file():
        return None
    recorte = _config("avatar_recorte")
    try:
        medidas = json.loads(_config("avatar_medidas") or "null")
    except ValueError:
        medidas = None
    if (not medidas or medidas.get("v") != VERSION_MEDIDAS) and recorte and (base_dir() / "avatar" / recorte).is_file():
        with Image.open(base_dir() / "avatar" / recorte) as im:   # avatares de antes de las medidas
            medidas = _medir_seguro(im.convert("RGBA"))
        if medidas:
            _set_config(avatar_medidas=json.dumps(medidas))
    return {
        "original": original,
        "recorte": recorte,
        "medidas": medidas,
        "ranuras": ranuras(medidas),
        "huella": _config("avatar_huella"),
        "ruta": str(base_dir() / "avatar" / original),
        "url": "/api/armario/archivo/avatar/" + (recorte or original),
        "url_original": "/api/armario/archivo/avatar/" + original,
    }


# ─── dónde va cada prenda ────────────────────────────────────────────────────

# Sin medidas del cuerpo: posiciones típicas de una persona de frente que ocupa la foto.
_RANURAS_TIPICAS: dict[str, dict[str, Any]] = {
    "superior": {"x": 50, "y": 17.5, "w": 52}, "abrigo": {"x": 50, "y": 16.5, "w": 60},
    "calzado": {"x": 50, "y": 99, "w": 36, "abajo": True},
    "vestido": {"x": 50, "y": 17.5, "w": 54}, "inferior": {"x": 50, "y": 45, "w": 40},
    "sombrero": {"x": 50, "y": 5, "w": 28, "abajo": True},
    "lentes": {"x": 50, "y": 5.5, "w": 20, "centro": True}, "aros": {"x": 50, "y": 7, "w": 24, "centro": True},
    "collar": {"x": 50, "y": 15, "w": 22}, "bufanda": {"x": 50, "y": 14, "w": 32},
    "cinturon": {"x": 50, "y": 46, "w": 38, "centro": True}, "corbata": {"x": 50, "y": 16, "w": 9},
    "accesorio": {"x": 58, "y": 26, "w": 14, "centro": True},
    "reloj@derecha": {"x": 17, "y": 46, "w": 9, "centro": True}, "reloj@izquierda": {"x": 83, "y": 46, "w": 9, "centro": True},
    "pulsera@derecha": {"x": 17, "y": 46, "w": 9, "centro": True}, "pulsera@izquierda": {"x": 83, "y": 46, "w": 9, "centro": True},
    "bolso@derecha": {"x": 16, "y": 47, "w": 26}, "bolso@izquierda": {"x": 84, "y": 47, "w": 26},
}


VERSION_RANURAS = 4   # súbela al cambiar las posiciones: así no se reutilizan fotos compuestas viejas


def ranuras(m: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    """Posición de cada categoría (y de cada mano) en % de la imagen del cuerpo:
    x = centro, y = borde superior (el centro si «centro», el borde de abajo si «abajo»), w = ancho.
    La usan la vista 2D de la app y la foto realista con accesorios."""
    if not m:
        return dict(_RANURAS_TIPICAS)
    h, c, k, f, q = m["hombros"], m["cintura"], m["cadera"], m["pies"], m["cabeza"]
    alto = m.get("cuerpo", {}).get("alto", 98)
    cara = max(h["y"] - q["y"], alto * .08)            # de la parte de arriba de la cabeza a los hombros
    r: dict[str, dict[str, Any]] = {
        "superior": {"x": h["x"], "y": h["y"] - 2.5, "w": h["w"] * 1.45},
        "abrigo": {"x": h["x"], "y": h["y"] - 3.2, "w": h["w"] * 1.6},
        "vestido": {"x": h["x"], "y": h["y"] - 2.5, "w": h["w"] * 1.4},
        "inferior": {"x": k["x"], "y": c["y"] - 1, "w": k["w"] * 1.2},
        # los zapatos se apoyan en el piso: «y» es la planta de los pies
        "calzado": {"x": f["x"], "y": f["y"] + alto * .06, "w": f["w"] * .95, "abajo": True},
        # ojos, frente y orejas como fracción de la distancia cabeza→hombros (el pelo
        # voluminoso sube «la parte de arriba de la cabeza» y engaña a una fracción del alto)
        "sombrero": {"x": q["x"], "y": q["y"] + cara * .33, "w": q["w"] * 1.4, "abajo": True},
        "lentes": {"x": q["x"], "y": q["y"] + cara * .48, "w": q["w"] * .95, "centro": True},
        "aros": {"x": q["x"], "y": q["y"] + cara * .58, "w": q["w"] * 1.12, "centro": True},
        "collar": {"x": h["x"], "y": h["y"] - alto * .012, "w": h["w"] * .42},
        "bufanda": {"x": h["x"], "y": h["y"] - alto * .03, "w": h["w"] * .62},
        # el cinturón va donde se usa: entre la cintura natural y la cadera
        "cinturon": {"x": (c["x"] + k["x"]) / 2, "y": c["y"] + (k["y"] - c["y"]) * .55,
                     "w": max(c["w"], k["w"]) * 1.04, "centro": True},
        "corbata": {"x": h["x"], "y": h["y"] - alto * .016, "w": h["w"] * .2},
        "accesorio": {"x": h["x"] + h["w"] * .2, "y": h["y"] + alto * .07, "w": h["w"] * .3, "centro": True},
    }
    munecas = m.get("munecas") or {}
    for lado in LADOS:
        w_ = munecas.get(lado) or _RANURAS_TIPICAS["reloj@" + lado]
        r["reloj@" + lado] = {"x": w_["x"], "y": w_["y"], "w": q["w"] * .42, "centro": True}
        r["pulsera@" + lado] = {"x": w_["x"], "y": w_["y"] + alto * .006, "w": q["w"] * .42, "centro": True}
        r["bolso@" + lado] = {"x": w_["x"], "y": w_["y"] + alto * .015, "w": h["w"] * .6}
    return {k_: {kk: (round(v, 2) if isinstance(v, float) else v) for kk, v in d.items()} for k_, d in r.items()}


def ranura_de(prenda: dict[str, Any], tabla: dict[str, dict[str, Any]]) -> dict[str, Any]:
    cat = prenda["categoria"]
    return tabla.get("%s@%s" % (cat, prenda.get("lado") or "")) or tabla.get(cat) or tabla["superior"]


def medir_foto(ruta: str | Path) -> dict[str, Any] | None:
    """Medidas del cuerpo sobre una foto completa (con fondo), en % de la foto."""
    with Image.open(ruta) as im:
        im = ImageOps.exif_transpose(im).convert("RGB")
        sil = quitar_fondo(im, ajustar=False)
    return _medir_seguro(sil) if sil is not None else None


def fondo_estudio(origen: str | Path, destino: str | Path) -> Path | None:
    """La persona de la foto sobre un fondo de estudio liso (degradado suave y sombra en el piso).
    None si no se puede recortar (sin rembg)."""
    from PIL import ImageFilter

    with Image.open(origen) as im:
        im = ImageOps.exif_transpose(im).convert("RGB")
    sil = quitar_fondo(im, ajustar=False, lado=MAX_LADO_ORIGINAL)
    if sil is None:
        return None
    W, H = sil.size
    fondo = Image.new("RGB", (W, H))
    arriba, abajo = (246, 243, 248), (222, 216, 228)
    for y in range(H):
        t = y / max(1, H - 1)
        fondo.paste(tuple(int(a + (b - a) * t) for a, b in zip(arriba, abajo)), (0, y, W, y + 1))
    caja = sil.split()[3].point(lambda v: 255 if v > 32 else 0).getbbox()
    if caja:                                            # sombra suave bajo los pies
        sombra = Image.new("L", (W, H), 0)
        ancho = int((caja[2] - caja[0]) * .75)
        cx, cy = (caja[0] + caja[2]) // 2, caja[3]
        from PIL import ImageDraw
        ImageDraw.Draw(sombra).ellipse((cx - ancho // 2, cy - H // 60, cx + ancho // 2, cy + H // 60), fill=90)
        sombra = sombra.filter(ImageFilter.GaussianBlur(H // 80 or 2))
        fondo.paste((120, 110, 130), (0, 0), sombra)
    fondo.paste(sil, (0, 0), sil)
    destino = Path(destino)
    fondo.save(destino, "JPEG", quality=92)
    return destino


def componer_accesorios(base: str | Path, medidas: dict[str, Any] | None, prendas: list[dict[str, Any]],
                        destino: str | Path, medidas_avatar: dict[str, Any] | None = None) -> Path:
    """Pega encima de la foto los accesorios (recortes) en su lugar, con una sombra suave.

    Los ajustes hechos en la vista 2D (mover) están en % de la caja del avatar
    recortado; con las medidas de ambos se pasan a la escala de esta foto."""
    from PIL import ImageFilter

    tabla = ranuras(medidas)
    sx = sy = 1.0
    try:
        ca, cf = medidas_avatar["cuerpo"], medidas["cuerpo"]
        sx, sy = cf["ancho_ref"] / ca["ancho_ref"], cf["alto"] / ca["alto"]
    except (TypeError, KeyError, ZeroDivisionError):
        pass
    with Image.open(base) as im:
        lienzo = ImageOps.exif_transpose(im).convert("RGBA")
    W, H = lienzo.size
    for p in sorted(prendas, key=lambda x: x.get("capa", 9)):
        archivo = base_dir() / "prendas" / (p.get("recorte") or p["original"])
        if not archivo.is_file():
            continue
        r = ranura_de(p, tabla)
        a = p.get("ajuste") or {}
        with Image.open(archivo) as pieza:
            pieza = pieza.convert("RGBA")
            ancho = max(4, int(W * r["w"] * float(a.get("escala", 1)) / 100))
            pieza = pieza.resize((ancho, max(2, int(pieza.height * ancho / pieza.width))), Image.LANCZOS)
            if a.get("rot"):
                pieza = pieza.rotate(-float(a["rot"]), resample=Image.BICUBIC, expand=True)
        x = int(W * (r["x"] + float(a.get("x", 0)) * sx) / 100 - pieza.width / 2)
        y = int(H * (r["y"] + float(a.get("y", 0)) * sy) / 100
                - (pieza.height / 2 if r.get("centro") else pieza.height if r.get("abajo") else 0))
        sombra = Image.new("RGBA", pieza.size, (0, 0, 0, 0))
        sombra.putalpha(pieza.split()[3].point(lambda v: int(v * .35)))
        sombra = sombra.filter(ImageFilter.GaussianBlur(max(2, pieza.width // 40)))
        capa = Image.new("RGBA", lienzo.size, (0, 0, 0, 0))
        capa.paste(sombra, (x + max(1, pieza.width // 60), y + max(2, pieza.width // 30)), sombra)
        capa.paste(pieza, (x, y), pieza)
        lienzo = Image.alpha_composite(lienzo, capa)
    destino = Path(destino)
    lienzo.convert("RGB").save(destino, "JPEG", quality=92)
    return destino


# ─── outfits y pruebas ───────────────────────────────────────────────────────

def puede_ir_por_dentro(prendas: list[dict[str, Any]]) -> bool:
    """La polera/camisa se puede meter si hay parte de abajo (pantalón, falda, traje…) y no hay vestido."""
    cats = {p["categoria"] for p in prendas}
    return "superior" in cats and bool(cats & {"inferior", "traje"}) and "vestido" not in cats


def que_se_abrocha(prendas: list[dict[str, Any]]) -> str:
    """Qué se muestra abierto o cerrado: «chaqueta» (abrigo, saco o traje), «camisa» (una camisa sin nada
    encima) o «» si no hay nada que abrochar. La camisa que va encima de una polera siempre va abierta."""
    cats = {p["categoria"] for p in prendas}
    if cats & {"abrigo", "traje"}:
        return "chaqueta"
    if not sobrecamisa(prendas) and any(es_camisa(p) for p in prendas):
        return "camisa"
    return ""


def puede_abrochar(prendas: list[dict[str, Any]]) -> bool:
    """La chaqueta, el abrigo, el traje o la camisa se puede mostrar abierta o abrochada."""
    return bool(que_se_abrocha(prendas))


def orden_prueba(prendas: list[dict[str, Any]], por_dentro: bool = False) -> list[dict[str, Any]]:
    """Las prendas que el probador sabe poner, de la capa de abajo a la de arriba.

    Con por_dentro la polera/camisa va antes que el pantalón o la falda: la parte de abajo se
    viste encima y la tapa en la cintura, como una camisa metida."""
    validas = [p for p in prendas if CATEGORIAS.get(p["categoria"], {}).get("tryon")]
    meter = por_dentro and puede_ir_por_dentro(prendas)

    def capa(p: dict[str, Any]) -> float:
        if meter and p["categoria"] == "superior":
            return CATEGORIAS["inferior"]["capa"] - 0.5
        return CATEGORIAS[p["categoria"]]["capa"]

    return sorted(validas, key=capa)


def clave_prueba(avatar: dict[str, Any], prendas: list[dict[str, Any]]) -> str:
    partes = [avatar.get("huella", "")] + ["%s:%s" % (p["id"], p.get("huella", "")) for p in prendas]
    return hashlib.sha1("|".join(partes).encode()).hexdigest()[:20]


def medidas_de_prueba(clave: str, ruta: str | Path) -> dict[str, Any] | None:
    """Medidas del cuerpo en una foto ya generada (se calculan una vez y se guardan)."""
    with _conn() as c:
        r = c.execute("SELECT medidas FROM pruebas WHERE clave = ?", (clave,)).fetchone()
    if r and r["medidas"]:
        try:
            m = json.loads(r["medidas"])
            if not m or m.get("v") == VERSION_MEDIDAS:
                return m or None
        except ValueError:
            pass
    m = medir_foto(ruta)
    with _conn() as c:
        c.execute("UPDATE pruebas SET medidas = ? WHERE clave = ?", (json.dumps(m) if m else "{}", clave))
    return m


def prueba_en_cache(clave: str) -> dict[str, Any] | None:
    with _conn() as c:
        r = c.execute("SELECT * FROM pruebas WHERE clave = ?", (clave,)).fetchone()
    if r and (base_dir() / "resultados" / r["archivo"]).is_file():
        d = dict(r)
        d.pop("medidas", None)
        d["ruta"] = str(base_dir() / "resultados" / r["archivo"])
        d["url"] = "/api/armario/archivo/resultados/" + r["archivo"]
        d["urls"] = [d["url"]] + ["/api/armario/archivo/resultados/" + x for x in _lista(d.pop("extras", ""))
                                  if (base_dir() / "resultados" / x).is_file()]
        d["costo_usd"] = d.get("costo_usd")
        return d
    return None


def _lista(texto: str | None) -> list[str]:
    try:
        v = json.loads(texto or "[]")
    except ValueError:
        return []
    return [str(x) for x in v if isinstance(x, str) and re.fullmatch(r"[\w.-]+", x)] if isinstance(v, list) else []


def guardar_resultado(nombre: str, datos: bytes) -> str:
    """Guarda una imagen generada en resultados/ (como JPEG) y devuelve el nombre del archivo."""
    if not re.fullmatch(r"[\w-]+\.jpg", nombre):
        raise ValueError("Nombre de archivo inválido.")
    with Image.open(io.BytesIO(datos)) as im:
        _plano(_achicar(ImageOps.exif_transpose(im), MAX_LADO_ORIGINAL)).save(
            base_dir() / "resultados" / nombre, "JPEG", quality=92)
    return nombre


def prueba_por_archivo(archivo: str) -> dict[str, Any] | None:
    with _conn() as c:
        r = c.execute("SELECT clave FROM pruebas WHERE archivo = ?", (archivo,)).fetchone()
    return prueba_en_cache(r["clave"]) if r else None


def gasto_total_usd() -> float:
    with _conn() as c:
        r = c.execute("SELECT COALESCE(SUM(costo_usd), 0) AS t FROM pruebas").fetchone()
    return round(float(r["t"] or 0), 6)


def guardar_prueba(clave: str, origen: str | Path, modelo: str, ya_guardada: bool = False,
                   costo_usd: float | None = None, extras: list[str] | None = None) -> dict[str, Any]:
    archivo = "prueba_%s.jpg" % clave
    if not ya_guardada:
        with Image.open(origen) as im:
            _plano(_achicar(ImageOps.exif_transpose(im), MAX_LADO_ORIGINAL)).save(
                base_dir() / "resultados" / archivo, "JPEG", quality=92)
    with _conn() as c:
        c.execute("INSERT OR REPLACE INTO pruebas (clave, archivo, modelo, creada, costo_usd, extras) "
                  "VALUES (?,?,?,?,?,?)", (clave, archivo, modelo, _ahora(), costo_usd, json.dumps(extras or [])))
    return prueba_en_cache(clave) or {}


def guardar_outfit(nombre: str, prenda_ids: list[str], resultado: str = "",
                   por_dentro: bool = False, abrochado: bool | None = None) -> dict[str, Any]:
    """abrochado: True abrochada, False abierta, None como sale en la foto de la prenda."""
    prendas = [obtener_prenda(i) for i in prenda_ids]
    ids = [p["id"] for p in prendas]
    if not ids:
        raise ValueError("Un outfit necesita al menos una prenda.")
    oid = uuid.uuid4().hex[:12]
    with _conn() as c:
        c.execute("INSERT INTO outfits (id, nombre, prendas, resultado, creado, por_dentro, abrochado) "
                  "VALUES (?,?,?,?,?,?,?)",
                  (oid, (str(nombre or "").strip() or "Outfit")[:80], json.dumps(ids), resultado or "", _ahora(),
                   1 if por_dentro and puede_ir_por_dentro(prendas) else 0,
                   None if abrochado is None or not puede_abrochar(prendas) else int(bool(abrochado))))
    return obtener_outfit(oid)


def obtener_outfit(oid: str) -> dict[str, Any]:
    with _conn() as c:
        r = c.execute("SELECT * FROM outfits WHERE id = ?", (oid,)).fetchone()
    if not r:
        raise KeyError("No existe el outfit %r." % oid)
    d = dict(r)
    d["prendas"] = json.loads(d["prendas"] or "[]")
    d["por_dentro"] = bool(d.get("por_dentro"))
    d["abrochado"] = None if d.get("abrochado") is None else bool(d["abrochado"])
    if d.get("resultado"):
        d["url"] = "/api/armario/archivo/resultados/" + d["resultado"]
        p = prueba_por_archivo(d["resultado"])
        d["urls"] = (p or {}).get("urls") or [d["url"]]
        d["costo_usd"] = (p or {}).get("costo_usd")
        d["modelo"] = (p or {}).get("modelo") or ""
    return d


def listar_outfits() -> list[dict[str, Any]]:
    with _conn() as c:
        ids = [r["id"] for r in c.execute("SELECT id FROM outfits ORDER BY creado DESC").fetchall()]
    return [obtener_outfit(i) for i in ids]


def borrar_outfit(oid: str) -> None:
    obtener_outfit(oid)
    with _conn() as c:
        c.execute("DELETE FROM outfits WHERE id = ?", (oid,))


# ─── cuenta de Hugging Face (más cuota para la vista realista) ───────────────

_RE_TOKEN = re.compile(r"^hf_[A-Za-z0-9]{20,80}$")


def _cifrar(texto: str) -> str:
    try:
        from src.secret_storage import encrypt
        return encrypt(texto)
    except Exception:  # noqa: BLE001 — sin cryptography o fuera de RUFFS: queda en data/, que no se sube
        return texto


def _descifrar(texto: str) -> str:
    try:
        from src.secret_storage import decrypt
        return decrypt(texto)
    except Exception:  # noqa: BLE001
        return "" if texto.startswith("enc:") else texto


def token_valido(token: str) -> bool:
    return bool(_RE_TOKEN.match((token or "").strip()))


def hf_token() -> str:
    """El token guardado desde RUFFS ('' si no hay)."""
    guardado = _config("hf_token")
    return _descifrar(guardado).strip() if guardado else ""


def guardar_hf(token: str, cuenta: str) -> None:
    token = (token or "").strip()
    if not token_valido(token):
        raise ValueError("Eso no parece un token de Hugging Face (empieza con hf_).")
    _set_config(hf_token=_cifrar(token), hf_cuenta=(cuenta or "")[:80])


def borrar_hf() -> None:
    _set_config(hf_token="", hf_cuenta="")


# ─── tus propios Spaces (duplicados privados): las fotos no van a Spaces de terceros ──

SPACES_PUBLICOS = {
    "leffa": "franciszzj/Leffa",
    "kontext": "black-forest-labs/FLUX.1-Kontext-Dev",
    "idm": "yisol/IDM-VTON",
}
_RE_SPACE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,95}/[A-Za-z0-9][A-Za-z0-9_.-]{0,95}$")


def normalizar_space(valor: str) -> str:
    """«usuario/Leffa», o la dirección https://huggingface.co/spaces/usuario/Leffa."""
    v = str(valor or "").strip().rstrip("/")
    v = re.sub(r"^https?://(www\.)?huggingface\.co/spaces/", "", v)
    v = re.sub(r"^https?://([a-z0-9-]+)-([a-z0-9-]+)\.hf\.space$", r"\1/\2", v)
    if not _RE_SPACE.match(v):
        raise ValueError("Escribe el Space como usuario/nombre (por ejemplo realproska/Leffa).")
    return v


def spaces_propios() -> dict[str, str]:
    return {rol: _config("space_" + rol) for rol in SPACES_PUBLICOS if _config("space_" + rol)}


def guardar_space(rol: str, space: str) -> None:
    if rol not in SPACES_PUBLICOS:
        raise ValueError("Rol desconocido: %r." % rol)
    _set_config(**{"space_" + rol: normalizar_space(space) if space else ""})


def solo_mis_spaces() -> bool:
    """Con tus Spaces configurados, por defecto no se usa ningún Space público."""
    v = _config("solo_mis_spaces")
    return bool(spaces_propios()) if v == "" else v == "1"


def poner_solo_mis_spaces(si: bool) -> None:
    _set_config(solo_mis_spaces="1" if si else "0")


def space_de(rol: str) -> tuple[str, bool]:
    """(Space a usar, si es tuyo). Variable de entorno > tu Space > el público."""
    env = os.environ.get("RUFFS_ARMARIO_" + rol.upper(), "").strip()
    if env:
        return env, True
    propio = _config("space_" + rol)
    return (propio, True) if propio else (SPACES_PUBLICOS[rol], False)


def estado_hf() -> dict[str, Any]:
    """Si hay cuenta conectada y de dónde viene, sin mostrar el token."""
    extra = {"spaces": spaces_propios(), "solo_mis_spaces": solo_mis_spaces(), "publicos": SPACES_PUBLICOS}
    if (os.environ.get("HF_TOKEN") or os.environ.get("HUGGINGFACE_TOKEN") or "").strip():
        return {"conectado": True, "origen": "env", "cuenta": "", **extra}
    if hf_token():
        return {"conectado": True, "origen": "ruffs", "cuenta": _config("hf_cuenta"), **extra}
    return {"conectado": False, "origen": "", "cuenta": "", **extra}


def estado() -> dict[str, Any]:
    return {
        "avatar": obtener_avatar(),
        "prendas": listar_prendas(),
        "outfits": listar_outfits(),
        "categorias": {k: {"nombre": v["nombre"], "capa": v["capa"], "probable": bool(v["tryon"]),
                           "grupo": v["grupo"], "lado": v.get("lado") or "",
                           "requiere": v.get("requiere") or ""}
                       for k, v in CATEGORIAS.items()},
        "tipos_abajo": {k: {"nombre": v["nombre"], "largo": v["largo"]} for k, v in TIPOS_ABAJO.items()},
        "tipos": {cat: {k: {"nombre": v["nombre"], "largo": bool(v.get("largo"))} for k, v in t.items()}
                  for cat, t in TIPOS.items()},
        "tipo_defecto": dict(TIPO_DEFECTO),
        "excluye": {k: list(v) for k, v in EXCLUYE.items()},
        "recorte_disponible": rembg_disponible(),
        "hf": estado_hf(),
        "vista": vista_realista(),
        "preferencias": preferencias_estilistas(),
        "avatar_oculto": avatar_oculto(),
    }


# ─── motor de la vista realista ─────────────────────────────────────────────────────────────
# "auto": con la generación de imágenes de RUFFS si hay una API key con el modelo; si no, Hugging Face.
MOTORES = ("auto", "ruffs", "hf")
MODELO_VISTA = "google/gemini-nano-banana-3"


def vista_realista() -> dict[str, Any]:
    motor = _config("vista_motor")
    return {"motor": motor if motor in MOTORES else "auto",
            "modelo": _config("vista_modelo") or MODELO_VISTA,
            "gasto_total_usd": gasto_total_usd()}


def poner_vista_realista(motor: str | None = None, modelo: str | None = None) -> dict[str, Any]:
    if motor is not None:
        if motor not in MOTORES:
            raise ValueError("Motor desconocido: %r." % motor)
        _set_config(vista_motor=motor)
    if modelo is not None:
        modelo = str(modelo).strip()
        if not re.fullmatch(r"[\w.:/-]{3,120}", modelo):
            raise ValueError("Modelo inválido.")
        _set_config(vista_modelo=modelo)
    return vista_realista()


# ─── lo que los estilistas deben considerar siempre ────────────────────────────────────────────
NOTA_MAX = 300


def preferencias_estilistas() -> dict[str, Any]:
    """Categorías que el usuario quiere en todos los outfits (p. ej. el reloj) y una nota libre."""
    try:
        d = json.loads(_config("estilistas_pref") or "{}")
    except ValueError:
        d = {}
    d = d if isinstance(d, dict) else {}
    siempre = [c for c in (d.get("siempre") or []) if c in CATEGORIAS]
    return {"siempre": list(dict.fromkeys(siempre)), "nota": str(d.get("nota") or "")[:NOTA_MAX]}


def poner_preferencias_estilistas(siempre: list[str] | None = None, nota: str | None = None) -> dict[str, Any]:
    actual = preferencias_estilistas()
    if siempre is not None:
        malas = [c for c in siempre if c not in CATEGORIAS]
        if malas:
            raise ValueError("Categoría desconocida: %s." % ", ".join(map(str, malas)))
        actual["siempre"] = list(dict.fromkeys(siempre))
    if nota is not None:
        actual["nota"] = " ".join(str(nota).split())[:NOTA_MAX]
    _set_config(estilistas_pref=json.dumps(actual, ensure_ascii=False))
    return actual
