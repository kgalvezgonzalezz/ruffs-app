"""RUFFS: tope de imágenes con IA por mensaje (generate_image / edit_image).

Visto en uso real: con un cartel de texto, el agente generó una imagen tras
otra (cada una cuesta saldo) porque el modelo de imagen cambiaba el texto.
Por mensaje se permiten ``DEFAULT_LIMIT`` imágenes, o las que la persona pida
(«hazme 4 variantes» → 4), hasta ``MAX_LIMIT``. Al llegar al tope, la llamada
no se hace y el agente recibe la explicación (y la alternativa create_poster
si lo que hace falta es texto exacto).

Se cambia con RUFFS_MAX_IMAGES_PER_MESSAGE en el .env (0 = sin tope).
"""
from __future__ import annotations

import os
import re
from typing import Optional

IMAGE_TOOLS = ("generate_image", "edit_image")
MAX_LIMIT = 10
_WORDS = {"una": 1, "un": 1, "dos": 2, "tres": 3, "cuatro": 4, "cinco": 5, "seis": 6, "siete": 7,
          "ocho": 8, "nueve": 9, "diez": 10, "two": 2, "three": 3, "four": 4, "five": 5}
_ASK_RE = re.compile(
    r"\b(\d{1,2}|" + "|".join(_WORDS) + r")\s+(?:\w+\s+){0,2}?"
    r"(imágenes|imagenes|imagen|variantes|variaciones|versiones|opciones|propuestas|fotos|logos|diseños|disenos|"
    r"ilustraciones|dibujos|images|variants|versions|options)\b",
    re.IGNORECASE,
)


def default_limit() -> int:
    try:
        return max(0, int(os.environ.get("RUFFS_MAX_IMAGES_PER_MESSAGE", "2")))
    except ValueError:
        return 2


def limit_for(user_message: Optional[str]) -> int:
    """Cuántas imágenes con IA se permiten en este mensaje (0 = sin tope)."""
    base = default_limit()
    if base == 0:
        return 0
    asked = 0
    for m in _ASK_RE.finditer(user_message or ""):
        tok = m.group(1).lower()
        n = int(tok) if tok.isdigit() else _WORDS.get(tok, 0)
        asked = max(asked, n)
    return max(base, min(asked, MAX_LIMIT))


def blocked_message(tool: str, used: int, limit: int) -> str:
    return (f"Límite alcanzado: ya hiciste {used} {'imagen' if used == 1 else 'imágenes'} con IA en este mensaje "
            f"(tope {limit}; cada una cuesta saldo). No generes más. Si el problema es que el texto no sale exacto, "
            "usa create_poster (dibuja el texto tal cual, sin costo). Si no, muestra lo que ya tienes y pregúntale a "
            "la persona si quiere otra versión.")
