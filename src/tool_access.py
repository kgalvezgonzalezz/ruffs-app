"""RUFFS: ¿puede ejecutarse esta herramienta en este turno?

RUFFS elige qué herramientas ofrecer al modelo, pero antes ejecutaba cualquiera
que el modelo nombrara. Visto en uso real: pidió analizar dos ZIP con REA y el
modelo llamó decenas de veces a «marcar correo como leído», que nadie le ofreció.

Reglas para una herramienta que NO se ofreció:
  * MCP: solo si otra del mismo servidor sí se ofreció (p. ej. REA tiene 274 y se
    ofrecen las más útiles; pedir otra de REA es normal).
  * Correo: solo si el usuario habla de correo.
  * El resto de las integradas (notas, documentos, interfaz…): sí; las
    instrucciones las nombran y el usuario puede referirse a ellas sin decirlo.
"""
from __future__ import annotations

import re
from typing import Iterable, Optional, Set

EMAIL_TOOLS = frozenset({
    "list_email_accounts", "send_email", "list_emails", "read_email", "reply_to_email",
    "archive_email", "delete_email", "mark_email_read", "bulk_email", "download_attachment",
})
_EMAIL_INTENT = re.compile(
    r"\b(e-?mails?|g?mails?|correos?|mensajes?|inbox|bandeja|outlook|unread|no le[ií]dos?|adjuntos?|"
    r"reply|send|env[ií]\w*|m[aá]nda\w*|reenv[ií]\w*|archiv(?:a|ar|alos|alas)|spam)\b", re.I)


def canonical(tool: str) -> str:
    """«mcp__email__read_email» y «read_email» son la misma."""
    return tool[len("mcp__email__"):] if tool.startswith("mcp__email__") else tool


def _server(tool: str) -> str:
    parts = tool.split("__", 2)
    return parts[1] if len(parts) == 3 and parts[0] == "mcp" else ""


def wants_email(text: Optional[str]) -> bool:
    return bool(_EMAIL_INTENT.search(text or ""))


def denial(tool: str, offered: Optional[Iterable[str]], user_text: str = "",
           email_open: bool = False) -> Optional[str]:
    """None si puede ejecutarse; si no, el texto que recibe el modelo."""
    if offered is None:
        return None
    names: Set[str] = {canonical(t) for t in offered if t}
    name = canonical(tool)
    if name in names:
        return None
    server = _server(name)
    if server:
        if any(_server(t) == server for t in names):
            return None
    elif name not in EMAIL_TOOLS or email_open or wants_email(user_text):
        return None
    mcp = sorted(t for t in names if t.startswith("mcp__"))
    other = sorted(t for t in names if not t.startswith("mcp__"))
    return (f"NO EJECUTADA: {tool} no está disponible en este turno y no tiene relación con lo que pidió el usuario. "
            "No la vuelvas a llamar. Usa exactamente uno de estos nombres: "
            + ", ".join((mcp[:40] + other[:25]) or ["(ninguna)"])
            + ". Si ninguna sirve, dile al usuario qué falta.")
