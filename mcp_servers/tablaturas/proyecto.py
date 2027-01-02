"""
proyecto.py - RUFFS tablaturas: carpeta y estado de cada canción (data/tablaturas/proyectos/<id>).

estado.json lo escribe el proceso de trabajo (tablar.py) y lo lee el servidor MCP. Todo queda en el equipo.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any

from mcp_servers.karaoke import proyecto as _k

ROOT = Path(__file__).resolve().parents[2]
ACTIVOS, EXT = _k.ACTIVOS, _k.EXT
vivo = _k.vivo
_NO_DISTINGUEN = ("titulo", "artista", "carpeta")


def base() -> Path:
    b = os.environ.get("RUFFS_TABLATURAS_DIR")
    p = Path(b) if b else ROOT / "data" / "tablaturas"
    (p / "proyectos").mkdir(parents=True, exist_ok=True)
    return p


def carpeta(pid: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{10}", pid or ""):
        raise ValueError("Id de tablatura no válido: «%s». Mira los ids con listar_tablaturas." % str(pid)[:40])
    return base() / "proyectos" / pid


def leer(pid: str) -> dict[str, Any]:
    f = carpeta(pid) / "estado.json"
    for _ in range(5):
        try:
            return json.loads(f.read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise ValueError("No existe la tablatura «%s»." % pid) from None
        except (OSError, ValueError):                       # justo se está reemplazando
            time.sleep(0.05)
    raise ValueError("No se pudo leer la tablatura «%s»." % pid)


def guardar_json(f: Path, d: Any) -> None:
    t = f.with_suffix(".%s.tmp" % uuid.uuid4().hex[:6])
    t.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    for _ in range(20):
        try:
            os.replace(t, f)
            return
        except PermissionError:                             # Windows: alguien lo está leyendo
            time.sleep(0.05)
    os.replace(t, f)


def cambiar(pid: str, **k) -> dict[str, Any]:
    d = leer(pid)
    d.update(k)
    guardar_json(carpeta(pid) / "estado.json", d)
    return d


def crear(audio: str, opciones: dict[str, Any]) -> dict[str, Any]:
    """Crea el proyecto. Si esa canción ya se está haciendo con las mismas opciones, devuelve ese con «repetido»."""
    audio = (audio or "").strip().strip('"')
    if re.match(r"https?://|www\.|youtu\.?be", audio, re.I):
        raise ValueError("eso es un enlace, no un archivo. Descarga primero el MP3 con el MCP yt-dlp: ytdlp_descargar(url, "
                         "solo_audio=true), luego ytdlp_estado(job_id, esperar_segundos=30) hasta que diga «completado», y "
                         "vuelve a llamar aquí con la ruta del .mp3 que aparece en «archivos».")
    src = Path(os.path.expandvars(os.path.expanduser(audio)))
    subido, nombre = _k._adjunto(audio)
    if subido and not src.is_file():
        src = subido
    if not src.is_file():
        raise ValueError("No encuentro el archivo de audio: %s" % (audio or "(vacío)"))
    if src.suffix.lower() not in EXT:
        raise ValueError("«%s» no parece un audio. Sirven: %s." % (src.name, ", ".join(e[1:] for e in EXT)))
    if shutil.disk_usage(base()).free < 2e9:
        raise ValueError("Queda muy poco espacio en el disco (se necesitan al menos 2 GB libres).")
    nombre = nombre or re.sub(r"^[0-9a-f]{32}(__|(?=[^.]))", "", src.name)
    huella, video = _k._huella(src), _k._id_video(nombre)
    clave = {k: v for k, v in opciones.items() if k not in _NO_DISTINGUEN}
    for o in listar():
        if o["estado"] in ACTIVOS and not (carpeta(o["id"]) / "cancelar").exists() \
                and (o["huella"] == huella or (video and video == _k._id_video(o["nombre_original"]))) \
                and {k: v for k, v in o["opciones"].items() if k not in _NO_DISTINGUEN} == clave:
            return dict(o, repetido=True)
    pid = uuid.uuid4().hex[:10]
    d = carpeta(pid)
    d.mkdir(parents=True)
    shutil.copyfile(src, d / ("original" + src.suffix.lower()))
    e = {"id": pid, "estado": "en cola", "etapa": "", "progreso": 0, "creado": time.time(), "error": "", "nombre_original": nombre,
         "huella": huella, "opciones": opciones, "avisos": [], "proceso": 0}
    guardar_json(d / "estado.json", e)
    return e


def original(pid: str) -> Path:
    return next(p for p in carpeta(pid).iterdir() if p.name.startswith("original."))


def ver(pid: str) -> dict[str, Any]:
    """Estado al día: si el proceso murió (apagón, reinicio), queda «interrumpido»."""
    d = leer(pid)
    if d["estado"] in ACTIVOS and not vivo(d.get("proceso") or 0) and time.time() - (d.get("lanzado") or d.get("creado") or 0) > 20:
        d = cambiar(pid, estado="interrumpido", error="El trabajo se cortó (¿se apagó o reinició el PC?). Se puede retomar.")
    return d


def lanzar(pid: str) -> None:
    """Abre el proceso de trabajo, separado de RUFFS y con prioridad baja. Lo ya hecho (pistas, notas) no se repite."""
    d = leer(pid)
    if d["estado"] in ACTIVOS and vivo(d.get("proceso") or 0):
        raise ValueError("Esa tablatura todavía se está haciendo (%d %%)." % d.get("progreso", 0))
    (carpeta(pid) / "cancelar").unlink(missing_ok=True)
    cambiar(pid, estado="en cola", etapa="Esperando turno", progreso=0, error="", lanzado=time.time(), proceso=0)
    env = dict(os.environ, PYTHONPATH=str(ROOT), PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    kw: dict[str, Any] = {"start_new_session": True}
    if os.name == "nt":
        kw = {"creationflags": getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0x4000)
              | getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200)}
    with open(carpeta(pid) / "registro.txt", "ab") as log:
        p = subprocess.Popen([sys.executable, str(Path(__file__).with_name("tablar.py")), pid], cwd=str(ROOT), env=env,
                             stdin=subprocess.DEVNULL, stdout=log, stderr=log, **kw)
    if not leer(pid).get("proceso"):
        cambiar(pid, proceso=p.pid)


def retomar(pid: str) -> bool:
    """Relanza un trabajo que se cortó solo, hasta dos veces."""
    d = leer(pid)
    veces = d.get("retomado", 0)
    if d["estado"] != "interrumpido" or veces >= 2 or (carpeta(pid) / "cancelar").exists():
        return False
    cambiar(pid, retomado=veces + 1)
    lanzar(pid)
    return True


def cancelar(pid: str) -> None:
    (carpeta(pid) / "cancelar").write_text("1", encoding="utf-8")


def listar() -> list[dict[str, Any]]:
    out = []
    for p in (base() / "proyectos").iterdir():
        try:
            out.append(ver(p.name))
        except (ValueError, OSError):
            continue
    return sorted(out, key=lambda d: -d.get("creado", 0))


def borrar(pid: str) -> None:
    d = carpeta(pid)
    if not d.is_dir():
        raise ValueError("No existe la tablatura «%s»." % pid)
    if ver(pid)["estado"] in ACTIVOS:
        raise ValueError("Se está haciendo ahora: cancélala primero (cancelar_tablatura).")
    shutil.rmtree(d)


def peso_mb(pid: str) -> int:
    return round(sum(f.stat().st_size for f in carpeta(pid).iterdir() if f.is_file()) / 1e6)
