"""
proyecto.py - RUFFS karaoke: carpeta y estado de cada karaoke (data/karaoke/proyectos/<id>).

estado.json lo escribe el proceso de trabajo y lo lee el servidor MCP. Todo queda en el equipo.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import uuid
from functools import lru_cache
from pathlib import Path
from typing import Any, Optional

ROOT = Path(__file__).resolve().parents[2]
ACTIVOS = ("en cola", "trabajando")
EXT = (".mp3", ".m4a", ".aac", ".wav", ".flac", ".ogg", ".opus", ".wma", ".mp4", ".mkv", ".webm", ".mov", ".avi", ".aiff", ".amr", ".3gp")


def base() -> Path:
    b = os.environ.get("RUFFS_KARAOKE_DIR")
    p = Path(b) if b else ROOT / "data" / "karaoke"
    (p / "proyectos").mkdir(parents=True, exist_ok=True)
    return p


def carpeta(pid: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{10}", pid or ""):
        raise ValueError("Id de karaoke no válido: «%s». Mira los ids con listar_karaokes." % str(pid)[:40])
    return base() / "proyectos" / pid


def leer(pid: str) -> dict[str, Any]:
    f = carpeta(pid) / "estado.json"
    for _ in range(5):
        try:
            return json.loads(f.read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise ValueError("No existe el karaoke «%s»." % pid) from None
        except (OSError, ValueError):                       # justo se está reemplazando
            time.sleep(0.05)
    raise ValueError("No se pudo leer el karaoke «%s»." % pid)


def guardar(pid: str, d: dict[str, Any]) -> None:
    f = carpeta(pid) / "estado.json"
    t = f.with_suffix(".%s.tmp" % uuid.uuid4().hex[:6])
    t.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    for i in range(20):
        try:
            os.replace(t, f)
            return
        except PermissionError:                             # Windows: alguien lo está leyendo
            time.sleep(0.05)
    os.replace(t, f)


def cambiar(pid: str, **k) -> dict[str, Any]:
    d = leer(pid)
    d.update(k)
    guardar(pid, d)
    return d


def _adjunto(audio: str) -> tuple[Optional[Path], str]:
    """Un archivo adjunto en el chat se guarda como «<32 hex>.mp3»: devuelve su ruta y el nombre que tenía,
    que suele traer artista y título. Vale tanto el id como la ruta."""
    ident = re.split(r"[\\/]", audio)[-1]
    if not re.fullmatch(r"[0-9a-f]{32}\.\w{2,5}", ident):
        return None, ""
    raiz = Path(os.environ.get("RUFFS_DATA_DIR") or ROOT / "data") / "uploads"
    nombre = ""
    try:
        for d in json.loads((raiz / "uploads.json").read_text(encoding="utf-8")).values():
            if d.get("id") == ident:
                nombre = str(d.get("original_name") or d.get("name") or "")
                break
    except (OSError, ValueError, AttributeError):
        pass
    return next(iter(raiz.glob("*/*/*/" + ident)), None), nombre


_NO_DISTINGUEN = ("titulo", "artista", "idioma", "carpeta")            # el modelo los escribe distinto cada vez


def _huella(ruta: Path) -> str:
    h = hashlib.sha256()
    with open(ruta, "rb") as f:
        while b := f.read(1 << 20):
            h.update(b)
    return h.hexdigest()


def _id_video(nombre: str) -> str:
    m = re.search(r"\[([\w-]{11})\]\.\w{2,5}$", nombre or "")
    return m.group(1) if m else ""


def en_marcha(huella: str, nombre: str, tipo: str) -> list[dict[str, Any]]:
    """Trabajos sin terminar de la misma canción: mismo archivo o mismo video (yt-dlp deja su id en el nombre)."""
    v = _id_video(nombre)
    return [d for d in listar() if d["estado"] in ACTIVOS and d["tipo"] == tipo and not (carpeta(d["id"]) / "cancelar").exists()
            and ((d.get("huella") and d["huella"] == huella) or (v and v == _id_video(d["nombre_original"])))]


def crear(audio: str, opciones: dict[str, Any], tipo: str = "karaoke") -> dict[str, Any]:
    """Crea el proyecto. Si ya se está haciendo uno igual devuelve ese, con «repetido»; si es la misma canción
    con otras opciones crea uno nuevo y anota los otros en «tambien»."""
    audio = (audio or "").strip().strip('"')
    if re.match(r"https?://|www\.|youtu\.?be", audio, re.I):
        raise ValueError("eso es un enlace, no un archivo. Descarga primero el MP3 con el MCP yt-dlp: ytdlp_descargar(url, "
                         "solo_audio=true), luego ytdlp_estado(job_id, esperar_segundos=30) hasta que diga «completado», y "
                         "vuelve a llamar aquí con la ruta del .mp3 que aparece en «archivos».")
    src = Path(os.path.expandvars(os.path.expanduser(audio)))
    subido, nombre = _adjunto(audio)
    if subido and not src.is_file():
        src = subido
    if not src.is_file():
        raise ValueError("No encuentro el archivo de audio: %s" % (audio or "(vacío)"))
    if src.suffix.lower() not in EXT:
        raise ValueError("«%s» no parece un audio. Sirven: %s." % (src.name, ", ".join(e[1:] for e in EXT)))
    if shutil.disk_usage(base()).free < 2e9:
        raise ValueError("Queda muy poco espacio en el disco (se necesitan al menos 2 GB libres).")
    nombre = nombre or re.sub(r"^[0-9a-f]{32}(__|(?=[^.]))", "", src.name)
    huella = _huella(src)
    otros = en_marcha(huella, nombre, tipo)
    clave = {k: v for k, v in opciones.items() if k not in _NO_DISTINGUEN}
    for o in otros:
        if {k: v for k, v in o["opciones"].items() if k not in _NO_DISTINGUEN} == clave:
            return dict(o, repetido=True)
    pid = uuid.uuid4().hex[:10]
    d = carpeta(pid)
    d.mkdir(parents=True)
    shutil.copyfile(src, d / ("original" + src.suffix.lower()))
    e = {"id": pid, "tipo": tipo, "estado": "en cola", "etapa": "", "progreso": 0, "creado": time.time(), "error": "",
         "nombre_original": nombre, "huella": huella, "opciones": opciones, "avisos": [], "proceso": 0}
    guardar(pid, e)
    return dict(e, tambien=[o["id"] for o in otros])


def original(pid: str) -> Path:
    return next(p for p in carpeta(pid).iterdir() if p.name.startswith("original."))


@lru_cache(maxsize=None)
def suelto(ruta: str):
    """Un módulo de RUFFS sin su paquete: importar «core» o «services.stt» abriría la base de datos."""
    import importlib.util

    e = importlib.util.spec_from_file_location("_ruffs_" + Path(ruta).stem, ROOT / ruta)
    m = importlib.util.module_from_spec(e)
    e.loader.exec_module(m)
    return m


def vivo(pid_proceso: int) -> bool:
    return bool(pid_proceso) and suelto("core/platform_compat.py").pid_alive(pid_proceso)


def ver(pid: str) -> dict[str, Any]:
    """Estado al día: si el proceso murió (apagón, reinicio), queda «interrumpido»."""
    d = leer(pid)
    if d["estado"] in ACTIVOS and not vivo(d.get("proceso") or 0) and time.time() - (d.get("lanzado") or d.get("creado") or 0) > 20:
        d = cambiar(pid, estado="interrumpido", error="El trabajo se cortó (¿se apagó o reinició el PC?). Se puede retomar.")
    return d


def lanzar(pid: str, desde: str = "todo") -> None:
    """Abre el proceso de trabajo, separado de RUFFS y con prioridad baja."""
    d = leer(pid)
    if d["estado"] in ACTIVOS and vivo(d.get("proceso") or 0):
        raise ValueError("Ese karaoke todavía se está haciendo (%d %%)." % d.get("progreso", 0))
    (carpeta(pid) / "cancelar").unlink(missing_ok=True)
    cambiar(pid, estado="en cola", etapa="Esperando turno", progreso=0, error="", desde=desde, lanzado=time.time(), proceso=0)
    env = dict(os.environ, PYTHONPATH=str(ROOT), PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    kw: dict[str, Any] = {"start_new_session": True}
    if os.name == "nt":
        kw = {"creationflags": getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0x4000)
              | getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200)}
    log = open(carpeta(pid) / "registro.txt", "ab")
    try:
        p = subprocess.Popen([sys.executable, str(Path(__file__).with_name("trabajo.py")), pid], cwd=str(ROOT), env=env,
                             stdin=subprocess.DEVNULL, stdout=log, stderr=log, **kw)
    finally:
        log.close()
    d = leer(pid)
    if not d.get("proceso"):
        cambiar(pid, proceso=p.pid)


def retomar(pid: str) -> bool:
    """Relanza un trabajo que se cortó (p. ej. al reconectar el servidor MCP) sin repetir lo que ya había terminado."""
    d = leer(pid)
    veces = d.get("retomado", 0)
    if d["estado"] != "interrumpido" or veces >= 2 or (carpeta(pid) / "cancelar").exists():
        return False

    def hecho(n: str) -> bool:                             # solo vale lo escrito en este intento
        f = carpeta(pid) / n
        return f.is_file() and f.stat().st_size > 0 and f.stat().st_mtime > (d.get("lanzado") or 0)
    desde = d.get("desde", "todo")
    if d["tipo"] != "separar":
        if desde == "todo" and hecho("escuchado.json"):    # se escribe después de guardar las pistas separadas
            desde = "letra"
        if desde != "video" and hecho("sincronia.json"):
            desde = "video"
    cambiar(pid, retomado=veces + 1)
    lanzar(pid, desde)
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
        raise ValueError("No existe el karaoke «%s»." % pid)
    if ver(pid)["estado"] in ACTIVOS:
        raise ValueError("Se está haciendo ahora: cancélalo primero (cancelar_karaoke).")
    shutil.rmtree(d)


def peso_mb(pid: str) -> int:
    return round(sum(f.stat().st_size for f in carpeta(pid).iterdir() if f.is_file()) / 1e6)
