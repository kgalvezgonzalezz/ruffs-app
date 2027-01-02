"""RUFFS: une el MCP «tablaturas» (mcp_servers/tablaturas) con el chat, igual que src/karaoke_chat.py con el karaoke.

* Al crear o corregir una tablatura queda un trabajo en segundo plano que solo espera: cuando termina, RUFFS vuelve a llamar
  al agente en ese chat y el usuario recibe los videos sin preguntar.
* estado_tablatura de un trabajo listo entrega los archivos como tarjetas «Abrir» / «Descargar».
* «Detente» en ese chat cancela lo que se estaba haciendo, sin depender del modelo.
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, Optional

from src import karaoke_chat as _k

PREFIJO = "mcp__tablaturas__"
LANZAN = {"crear_tablatura", "corregir_tablatura"}


def _esperas(session_id: Optional[str] = None) -> list:
    """Esperas en marcha: [(sesión, trabajo en segundo plano, id de la tablatura)]."""
    from src import bg_jobs

    out = []
    for r in bg_jobs.refresh().values():
        m = re.search(r"tablar\.py\" --esperar ([0-9a-f]{10})\s*$", str(r.get("command") or ""))
        if m and r.get("status") == "running" and not r.get("followed_up") and session_id in (None, r.get("session_id")):
            out.append((r.get("session_id"), r["id"], m.group(1)))
    return out


def detener(mensaje: str, session_id: Optional[str]) -> str:
    """Si el mensaje es solo una orden de detenerse y este chat espera una tablatura, la cancela. Devuelve la indicación
    para el modelo, o "" si no había nada que hacer."""
    if not session_id or not isinstance(mensaje, str) or len(mensaje) > 80:
        return ""
    if not _k._DETENER.match(re.sub(r"\b(?:tablaturas?|tabs?)\b", "karaoke", mensaje, flags=re.I)):
        return ""
    mias = _esperas(session_id)
    if not mias:
        return ""
    from mcp_servers.tablaturas import proyecto
    from src import bg_jobs

    ajenas = {pid for s, _, pid in _esperas() if s != session_id}
    cancelados, siguen = [], []
    for _, trabajo, pid in mias:
        try:
            d = proyecto.ver(pid)
            nombre = "la tablatura de «%s» (id %s)" % (d.get("titulo") or d["opciones"].get("titulo") or d["nombre_original"], pid)
            if d["estado"] in proyecto.ACTIVOS:
                if pid in ajenas:
                    siguen.append(nombre)
                else:
                    proyecto.cancelar(pid)
                    cancelados.append(nombre)
        except (ValueError, OSError):
            pass
        bg_jobs.mark_followed_up(trabajo)                   # ya se responde aquí: no hace falta otro aviso
    out = []
    if cancelados:
        out.append("RUFFS ya canceló %s a petición del usuario." % ", ".join(dict.fromkeys(cancelados)))
    if siguen:
        out.append("Sigue en marcha %s porque el usuario también la pidió en otro chat; aquí ya no se le avisará."
                   % ", ".join(dict.fromkeys(siguen)))
    return " ".join(out + ["Confírmaselo en una frase. No llames herramientas ni la vuelvas a crear."]) if out else ""


def despues(tool: str, result: Dict[str, Any], session_id: Optional[str], owner: Optional[str]) -> Dict[str, Any]:
    """Se llama tras cada herramienta del MCP de tablaturas."""
    nombre = tool[len(PREFIJO):]
    d = _k._datos(result)
    if not d or not re.fullmatch(r"[0-9a-f]{10}", str(d.get("id") or "")):
        return result
    if nombre in LANZAN and session_id:
        from src import bg_jobs

        if d["id"] not in {pid for _, _, pid in _esperas(session_id)}:      # un aviso por tablatura y chat
            guion = _k.ROOT / "mcp_servers" / "tablaturas" / "tablar.py"
            bg_jobs.launch('"%s" "%s" --esperar %s' % (Path(sys.executable).as_posix(), guion.as_posix(), d["id"]),
                           session_id=session_id, cwd=str(_k.ROOT), max_runtime_s=_k.MAX_ESPERA_S)
        result = dict(result)
        if isinstance(result.get("output"), str):
            result["output"] += ("\n[RUFFS: cuando termine se te avisará solo en este chat. Ahora dile al usuario que ya está en "
                                 "marcha y termina tu turno: no esperes con timeout, sleep ni consultas.]")
        return result
    if nombre == "estado_tablatura" and d.get("estado") == "listo":
        from mcp_servers.tablaturas import proyecto
        from src import artifacts

        fuera = _k._fuera(proyecto, d["id"])
        base = Path(os.environ.get("RUFFS_TABLATURAS_DIR") or _k.ROOT / "data" / "tablaturas")
        archivos = [t for t in (_k._entregar(owner, a, base, (".mp4", ".txt", ".mid"), fuera) for a in d.get("archivos") or []) if t]
        if archivos:
            return artifacts.attach(result, archivos)
    return result
