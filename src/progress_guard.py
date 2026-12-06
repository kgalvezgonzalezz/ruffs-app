"""RUFFS: detector de rondas sin avance aunque cada llamada sea distinta.

El detector de bucles del agente (agent_loop) solo saltaba cuando el modelo
repetía EXACTAMENTE la misma llamada. Visto en uso real: con una foto que el
modelo no podía ver, el agente la buscó por el disco durante decenas de rondas
(ls, glob, dir /s, python os.walk…), cada búsqueda un poco distinta, así que
nunca saltó.

Aquí se mira el resultado de cada ronda:

* Ronda **infructuosa**: todas sus llamadas fallaron o no encontraron nada
  («no matches», «not found», salida vacía, error…).
* Ronda **de búsqueda**: todas sus llamadas solo buscan o consultan (ls, glob,
  grep, read_file, búsquedas web, o bash/python con find, dir, Get-ChildItem,
  os.walk…).

Salta (y el agente debe parar y preguntarle a la persona) cuando:

1. hay ``FRUITLESS_STREAK`` rondas infructuosas seguidas; o
2. hay ``SEARCH_STREAK`` rondas de búsqueda seguidas y al menos
   ``SEARCH_FRUITLESS`` de ellas no encontraron nada (explorar código con
   grep → leer → grep encuentra cosas, así que no cuenta); o
3. en las últimas ``HUNT_WINDOW`` rondas hay ``HUNT_ROUNDS`` de búsqueda que
   persiguen el mismo nombre (un archivo, un id…) y al menos
   ``HUNT_FRUITLESS`` de ellas no encontraron nada.

Una ronda en la que el modelo escribe una respuesta de verdad (≥ 400
caracteres) o hace una acción que funciona (editar un archivo, crear un
documento, ejecutar algo que no es una búsqueda) reinicia las rachas: el
trabajo de varios pasos que avanza nunca se corta.
"""
from __future__ import annotations

import json
import re
from collections import Counter, deque
from typing import Any, Deque, Dict, List, Optional, Set, Tuple

from src.tool_guard import is_read_only

FRUITLESS_STREAK = 6
SEARCH_STREAK = 10
SEARCH_FRUITLESS = 5
HUNT_WINDOW = 8
HUNT_ROUNDS = 5
HUNT_FRUITLESS = 3
REAL_TEXT_CHARS = 400

_NOT_FOUND_RE = re.compile(
    r"no matches|no match found|no files? (?:found|matched)|0 (?:files|matches|results)|"
    r"not found|no such file|cannot find|can't find|could not find|couldn't find|does not exist|"
    r"doesn't exist|filenotfounderror|enoent|nothing found|no results|empty directory|"
    r"no se encontr|no se pudo encontrar|no existe|no hay resultados|"
    r"el sistema no puede encontrar|no se encuentra|file not found|"
    r"get-childitem\s*:\s*cannot find",
    re.IGNORECASE,
)
_SEARCH_CMD_RE = re.compile(
    r"\b(find|locate|where(?:\.exe)?|which|ls|dir|tree|get-childitem|gci|test-path|"
    r"resolve-path|select-string|grep|rg|fd|os\.walk|os\.listdir|os\.scandir|glob\.glob|"
    r"pathlib|\.rglob|\.glob\(|os\.path\.exists|os\.path\.isfile)\b",
    re.IGNORECASE,
)
# Nombres que se buscan: archivos con extensión, ids largos, rutas.
_TARGET_RE = re.compile(
    r"[\w\-]{3,}\.(?:jpe?g|png|gif|webp|heic|pdf|docx?|xlsx?|csv|txt|json|md|py|js|ts|zip)\b|"
    r"\b[0-9a-f]{16,}\b|"
    r"\bIMG[_-]\d{6,}[\w-]*",
    re.IGNORECASE,
)


def _base(tool: str) -> str:
    return tool.split("__", 2)[-1] if tool.startswith("mcp__") else tool


def _command_text(content: str) -> str:
    text = content or ""
    try:
        data = json.loads(text)
        if isinstance(data, dict):
            text = " ".join(str(v) for v in data.values() if isinstance(v, (str, int, float)))
    except (ValueError, TypeError):
        pass
    return text


def is_search_call(tool: str, content: str) -> bool:
    """Busca o consulta en el equipo (las búsquedas web no cuentan: investigar
    algo con muchas búsquedas es trabajo normal)."""
    name = _base(tool).lower()
    if name in ("web_search", "web_fetch", "trigger_research"):
        return False
    if name in ("bash", "python", "shell", "powershell"):
        return bool(_SEARCH_CMD_RE.search(_command_text(content)))
    return is_read_only(tool)


def _result_text(result: Dict[str, Any]) -> str:
    parts = []
    for k in ("error", "output", "stdout", "stderr", "results", "response", "content"):
        v = result.get(k)
        if isinstance(v, str):
            parts.append(v)
        elif v is not None and k in ("output", "results"):
            parts.append(str(v))
    return "\n".join(parts).strip()


def is_fruitless(result: Dict[str, Any]) -> bool:
    """La llamada falló o no encontró nada."""
    if not isinstance(result, dict):
        return True
    if result.get("blocked"):
        return True
    text = _result_text(result)
    code = result.get("exit_code")
    if result.get("error") or (isinstance(code, int) and code != 0):
        return True
    if not text or text.strip().lower() in ("false", "none", "null", "[]", "{}", "0", "nada"):
        return True
    head = text[:600]
    return bool(_NOT_FOUND_RE.search(head)) and len(text) < 2000


def targets_in(content: str) -> Set[str]:
    """Nombres buscados, sin extensión: «IMG_1.jpg» e «IMG_1» son lo mismo."""
    return {re.sub(r"\.[a-z0-9]{1,5}$", "", m.group(0).lower()) for m in _TARGET_RE.finditer(content or "")}


class ProgressGuard:
    """Una instancia por turno del agente."""

    def __init__(self) -> None:
        self._calls: List[Tuple[str, str, Dict[str, Any]]] = []
        self.fruitless_streak = 0
        self.search_streak = 0
        self.search_fruitless = 0
        self._recent: Deque[Tuple[bool, bool, Set[str]]] = deque(maxlen=HUNT_WINDOW)
        self.tripped_reason: Optional[str] = None

    def record(self, tool: str, content: str, result: Dict[str, Any]) -> None:
        self._calls.append((tool, content or "", result or {}))

    def finish_round(self, round_text: str = "") -> Optional[str]:
        """Cierra la ronda; devuelve el motivo si hay que parar (una sola vez)."""
        calls, self._calls = self._calls, []
        if not calls:
            return None
        searching = all(is_search_call(t, c) for t, c, _ in calls)
        fruitless = all(is_fruitless(r) for _, _, r in calls)
        progressed = (len((round_text or "").strip()) >= REAL_TEXT_CHARS
                      or any(not is_search_call(t, c) and not is_fruitless(r) for t, c, r in calls))
        if progressed:
            self.fruitless_streak = 0
            self.search_streak = 0
            self.search_fruitless = 0
            self._recent.clear()
            return None
        self.fruitless_streak = self.fruitless_streak + 1 if fruitless else 0
        if searching:
            self.search_streak += 1
            self.search_fruitless += 1 if fruitless else 0
        else:
            self.search_streak = self.search_fruitless = 0
        targets: Set[str] = set()
        for _, c, _ in calls:
            targets |= targets_in(c)
        self._recent.append((searching, fruitless, targets))
        if self.tripped_reason:
            return None
        reason = None
        if self.fruitless_streak >= FRUITLESS_STREAK:
            reason = f"{self.fruitless_streak} rounds in a row where every call failed or found nothing"
        elif self.search_streak >= SEARCH_STREAK and self.search_fruitless >= SEARCH_FRUITLESS:
            reason = (f"{self.search_streak} rounds in a row only searching "
                      f"({self.search_fruitless} of them found nothing)")
        else:
            hunt = self._hunted_target()
            if hunt:
                reason = f"searching for «{hunt}» round after round without finding it"
        self.tripped_reason = reason
        return reason

    def _hunted_target(self) -> Optional[str]:
        counts: Counter = Counter()
        fruitless_counts: Counter = Counter()
        for searching, fruitless, targets in self._recent:
            if not searching:
                continue
            for t in targets:
                counts[t] += 1
                if fruitless:
                    fruitless_counts[t] += 1
        for t, n in counts.most_common():
            if n >= HUNT_ROUNDS and fruitless_counts[t] >= HUNT_FRUITLESS:
                return t
        return None


STOP_MESSAGE = (
    "STOP: you've been {reason}. Do not call any more tools. End the turn now: "
    "tell the user in one or two sentences what you were looking for and what you "
    "tried, and ask them for what you need (a file, a path, a missing value, or a "
    "decision). If it is something the user already gave you in this conversation "
    "(for example an attached image or a pasted text), it is in the messages above: "
    "use it instead of searching for it."
)
