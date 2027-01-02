"""RUFFS: une el MCP «karaoke» (mcp_servers/karaoke) con el chat.

* Un karaoke tarda unos minutos y se hace en un proceso aparte. Al crearlo (o corregirlo) desde un
  chat se deja un trabajo en segundo plano que solo espera: cuando termina, src/bg_monitor vuelve a
  llamar al agente en ese chat y el usuario recibe el resultado sin preguntar.
* estado_karaoke de un trabajo listo entrega el MP4 y el MP3 como tarjetas «Abrir» / «Descargar».
* «Detente» (o «para», «cancela el karaoke»…) en ese chat cancela lo que se estaba haciendo, sin depender del modelo.
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import sys
from pathlib import Path
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

PREFIJO = "mcp__karaoke__"
LANZAN = {"crear_karaoke", "separar_voz", "corregir_karaoke"}
ROOT = Path(__file__).resolve().parents[1]
MAX_ESPERA_S = 4 * 3600


def _datos(result: Dict[str, Any]) -> Optional[dict]:
    """El JSON que devolvió la herramienta, o None (mensaje de error o texto)."""
    if not isinstance(result, dict) or result.get("error") or result.get("exit_code") not in (0, None):
        return None
    for k in ("output", "stdout", "content", "response", "results"):
        t = result.get(k)
        if isinstance(t, str) and t.lstrip().startswith("{"):
            try:
                d = json.loads(t[:t.rindex("}") + 1])
                return d if isinstance(d, dict) else None
            except ValueError:
                return None
    return None


def _fuera(proyecto, pid: str) -> set:
    """Archivos de ese trabajo que se dejaron en la carpeta que eligió el usuario (según el propio proyecto)."""
    try:
        return {str(v[0]) for v in (proyecto.leer(pid).get("fuera") or {}).values()}
    except (ValueError, OSError, IndexError, TypeError):
        return set()


def _entregar(owner: Optional[str], ruta: str, carpeta: Optional[Path] = None, tipos: tuple = (".mp4", ".mp3"),
              fuera: Any = ()) -> Optional[Dict[str, Any]]:
    """Pone el archivo a disposición de su dueño. Sin leerlo entero en memoria y, si se puede, sin duplicarlo."""
    import uuid

    from src import office_files as of

    base = Path(carpeta or os.environ.get("RUFFS_KARAOKE_DIR") or ROOT / "data" / "karaoke").resolve()
    p = Path(ruta).resolve()
    if (base not in p.parents and str(ruta) not in fuera) or not p.is_file() or p.suffix.lower() not in tipos:
        return None
    nombre = p.name
    st = p.stat()
    if base not in p.parents:                               # en la carpeta del usuario: un enlace, sin copiarlo
        return _tarjeta(of, of.enlazar(owner, str(p)), nombre, st.st_size)
    destino = Path(of._owner_dir(owner))
    for q in destino.glob("*__" + re.sub(r"([\[\]*?])", r"[\1]", nombre)):      # ya entregado: mismo enlace
        s = q.stat()
        if s.st_size == st.st_size and int(s.st_mtime) == int(st.st_mtime):
            return _tarjeta(of, q.name.split("__", 1)[0], nombre, st.st_size)
    fid = uuid.uuid4().hex
    final = destino / ("%s__%s" % (fid, nombre))
    try:
        os.link(p, final)
    except OSError:
        shutil.copy2(p, final)
    return _tarjeta(of, fid, nombre, st.st_size)


def _tarjeta(of, fid: str, nombre: str, tam: int) -> Dict[str, Any]:
    return {"file_url": of.file_url(fid), "file_name": nombre, "file_kind": nombre.rsplit(".", 1)[-1].lower(), "file_size": tam}


_DETENER = re.compile(
    r"^[\s¡!]*(?:(?:ruffs|por favor|ya|no)[\s,]+)*"
    r"(?:det[eé]n(?:te|lo|la|gan(?:lo|se)?)?|detener(?:lo)?|p[aá]ra(?:lo|la|r)?|basta|alto|stop(?: it)?|cancel(?: it)?|"
    r"cancela(?:lo|la|r|rlo)?|canc[eé]lal[oa]|anula(?:lo)?|an[uú]lalo|d[eé]jalo)"
    r"(?:\s+ya)?(?:\s+(?:el|la|ese|esa|este|esta|mi|the|that|todo|con))*(?:\s+(?:karaokes?|video|trabajo|proceso|separaci[oó]n))?"
    r"(?:[\s,]+(?:por favor|please|ya|ruffs))*[\s.!]*$", re.I)


def _esperas(session_id: Optional[str] = None) -> list:
    """Esperas en marcha: [(sesión, trabajo en segundo plano, id del karaoke)]."""
    from src import bg_jobs

    out = []
    for r in bg_jobs.refresh().values():
        m = re.search(r"trabajo\.py\" --esperar ([0-9a-f]{10})\s*$", str(r.get("command") or ""))
        if m and r.get("status") == "running" and not r.get("followed_up") and session_id in (None, r.get("session_id")):
            out.append((r.get("session_id"), r["id"], m.group(1)))
    return out


def detener(mensaje: str, session_id: Optional[str]) -> str:
    """Si el mensaje es solo una orden de detenerse y este chat espera un karaoke, lo cancela. Devuelve la
    indicación para el modelo, o "" si no había nada que hacer."""
    if not session_id or not isinstance(mensaje, str) or len(mensaje) > 80 or not _DETENER.match(mensaje):
        return ""
    mias = _esperas(session_id)
    if not mias:
        return ""
    from mcp_servers.karaoke import proyecto
    from src import bg_jobs

    ajenas = {pid for s, _, pid in _esperas() if s != session_id}
    cancelados, siguen = [], []
    for _, trabajo, pid in mias:
        try:
            d = proyecto.ver(pid)
            nombre = "«%s» (id %s)" % (d.get("titulo") or d["opciones"].get("titulo") or d["nombre_original"], pid)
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
        out.append("%s sigue en marcha porque el usuario también lo pidió en otro chat; aquí ya no se le avisará."
                   % ", ".join(dict.fromkeys(siguen)))
    return " ".join(out + ["Confírmaselo en una frase. No llames herramientas ni lo vuelvas a crear."]) if out else ""


def despues(tool: str, result: Dict[str, Any], session_id: Optional[str], owner: Optional[str]) -> Dict[str, Any]:
    """Se llama tras cada herramienta del MCP de karaoke."""
    nombre = tool[len(PREFIJO):]
    d = _datos(result)
    if not d or not re.fullmatch(r"[0-9a-f]{10}", str(d.get("id") or "")):
        return result
    if nombre in LANZAN and session_id:
        from src import bg_jobs

        if d["id"] not in {pid for _, _, pid in _esperas(session_id)}:      # un aviso por karaoke y chat
            guion = ROOT / "mcp_servers" / "karaoke" / "trabajo.py"
            bg_jobs.launch('"%s" "%s" --esperar %s' % (Path(sys.executable).as_posix(), guion.as_posix(), d["id"]),
                           session_id=session_id, cwd=str(ROOT), max_runtime_s=MAX_ESPERA_S)
        result = dict(result)
        if isinstance(result.get("output"), str):
            result["output"] += ("\n[RUFFS: cuando termine se te avisará solo en este chat. Ahora dile al usuario que ya está en "
                                 "marcha y termina tu turno: no esperes con timeout, sleep ni consultas. Si pidió algo para "
                                 "después (subirlo a Drive, enviarlo…), hazlo cuando se te avise.]")
        return result
    if nombre == "estado_karaoke" and d.get("estado") == "listo":
        from src import artifacts

        from mcp_servers.karaoke import proyecto

        fuera = _fuera(proyecto, d["id"])
        archivos = [t for t in (_entregar(owner, a, fuera=fuera) for a in d.get("archivos") or []) if t]
        if archivos:
            return artifacts.attach(result, archivos)
    return result
