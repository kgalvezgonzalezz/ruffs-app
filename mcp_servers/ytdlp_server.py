"""
ytdlp_server.py - RUFFS: descargar video y audio de miles de sitios con yt-dlp.

Expone yt-dlp (https://github.com/yt-dlp/yt-dlp) como servidor MCP por stdio:

* ytdlp_info        -> metadatos de un enlace (titulo, duracion, formatos) SIN descargar
* ytdlp_buscar      -> busca en YouTube y devuelve enlaces
* ytdlp_descargar   -> encola una descarga en segundo plano y devuelve un job_id
* ytdlp_estado      -> progreso de una descarga (o de todas), opcionalmente esperando
* ytdlp_cancelar    -> cancela una descarga en curso o en cola
* ytdlp_diagnostico -> version, ffmpeg, cookies y carpetas
* ytdlp_actualizar  -> actualiza el paquete yt-dlp en el venv de RUFFS

Las descargas van a data/ytdlp/descargas (o RUFFS_YTDLP_DIR si esta definida).
Variables de entorno opcionales: YTDLP_COOKIES (ruta a cookies.txt),
YTDLP_FFMPEG_DIR (carpeta con ffmpeg/ffprobe), RUFFS_YTDLP_DIR.

FFmpeg es opcional: si no esta instalado, la conversion de audio y la union de video y
audio se hacen con PyAV. Para YouTube, yt-dlp necesita un motor de JavaScript: se usa
Deno, Node.js o Bun, el que haya en el equipo.

Uso: python ytdlp_server.py   (MCP por stdio)
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import yt_dlp  # noqa: E402
from mcp.server.fastmcp import FastMCP  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
BASE = Path(os.environ.get("RUFFS_YTDLP_DIR") or (ROOT / "data" / "ytdlp"))
DESCARGAS = BASE / "descargas"
BASE.mkdir(parents=True, exist_ok=True)
DESCARGAS.mkdir(parents=True, exist_ok=True)

COOKIES = os.environ.get("YTDLP_COOKIES", "").strip()
FFMPEG_DIR = os.environ.get("YTDLP_FFMPEG_DIR", "").strip()

MAX_JOB_HISTORY = 60
PLANTILLA = "%(uploader,channel,uploader_id)s - %(title).120s [%(id)s].%(ext)s"

mcp = FastMCP(
    "ruffs-ytdlp",
    instructions=(
        "Descarga video y audio de miles de sitios (YouTube, Vimeo, Twitter/X, TikTok, "
        "Instagram publico, Twitch, sitios con enlaces directos, etc.) usando yt-dlp. "
        "Flujo tipico: ytdlp_info para ver que hay y en que formatos, ytdlp_descargar "
        "para encolar la descarga, ytdlp_estado para seguir el progreso. Descargar "
        "contenido con derechos de autor no autorizado no es responsabilidad del server. "
        "Para un karaoke desde un enlace: ytdlp_descargar(url, solo_audio=true), luego "
        "ytdlp_estado(job_id, esperar_segundos=30) hasta 'completado', y pasa la ruta del .mp3 de "
        "'archivos' a crear_karaoke, con titulo y artista separados (sacalos del titulo del video). "
        "Para una tablatura o un video que ensene a tocar la cancion es igual, con crear_tablatura."
    ),
)


class _LogCero:
    """Logger que no toca stdout (stdout es el canal del protocolo MCP)."""

    def debug(self, msg: str) -> None:
        pass

    def info(self, msg: str) -> None:
        pass

    def warning(self, msg: str) -> None:
        pass

    def error(self, msg: str) -> None:
        print("[ytdlp] %s" % msg, file=sys.stderr)


_LOG = _LogCero()


class _Cancelado(Exception):
    pass


_LOCK = threading.Lock()
_JOBS: dict[str, dict[str, Any]] = {}
_COLA: list[str] = []
_WORKER: threading.Thread | None = None


def _ahora() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _salida(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, indent=1, default=str)


def _ffmpeg_dir() -> str:
    if FFMPEG_DIR and Path(FFMPEG_DIR).exists():
        return FFMPEG_DIR
    exe = shutil.which("ffmpeg")
    if exe:
        return str(Path(exe).parent)
    return ""


def _js_runtimes() -> dict[str, dict[str, Any]]:
    """Motores de JavaScript del equipo. yt-dlp solo busca Deno por su cuenta."""
    out: dict[str, dict[str, Any]] = {"deno": {}}
    for nombre in ("node", "bun"):
        exe = shutil.which(nombre)
        if not exe and nombre == "node" and os.name == "nt":
            fijo = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "nodejs" / "node.exe"
            exe = str(fijo) if fijo.is_file() else None
        if exe:
            out[nombre] = {"path": exe}
    return out


def _base_opts() -> dict[str, Any]:
    opts: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "logger": _LOG,
        "noplaylist": True,
        "retries": 5,
        "fragment_retries": 5,
        "ignoreerrors": False,
        "js_runtimes": _js_runtimes(),
    }
    loc = _ffmpeg_dir()
    if loc:
        opts["ffmpeg_location"] = loc
    if COOKIES and Path(COOKIES).exists():
        opts["cookiefile"] = COOKIES
    return opts


def _hms(segundos: Any) -> str:
    try:
        s = int(float(segundos))
    except (TypeError, ValueError):
        return ""
    h, resto = divmod(s, 3600)
    m, s = divmod(resto, 60)
    return ("%d:%02d:%02d" % (h, m, s)) if h else ("%02d:%02d" % (m, s))


def _fmt_tamano(n: Any) -> str:
    try:
        v = float(n)
    except (TypeError, ValueError):
        return ""
    for unidad in ("B", "KB", "MB", "GB", "TB"):
        if v < 1024 or unidad == "TB":
            return ("%.0f %s" if unidad == "B" else "%.1f %s") % (v, unidad)
        v /= 1024.0
    return ""


def _resumen_formato(f: dict[str, Any]) -> dict[str, Any]:
    return {
        "format_id": f.get("format_id"),
        "ext": f.get("ext"),
        "resolution": f.get("resolution") or ("audio" if f.get("vcodec") == "none" else ""),
        "height": f.get("height"),
        "fps": f.get("fps"),
        "vcodec": f.get("vcodec"),
        "acodec": f.get("acodec"),
        "abr": f.get("abr"),
        "tbr": f.get("tbr"),
        "filesize": f.get("filesize") or f.get("filesize_approx"),
        "filesize_texto": _fmt_tamano(f.get("filesize") or f.get("filesize_approx")),
        "nota": f.get("format_note"),
    }


def _resumen_info(info: dict[str, Any], max_formatos: int) -> dict[str, Any]:
    datos = {
        "id": info.get("id"),
        "titulo": info.get("title"),
        "canal": info.get("uploader") or info.get("channel"),
        "duracion": info.get("duration"),
        "duracion_texto": _hms(info.get("duration")) or info.get("duration_string"),
        "vistas": info.get("view_count"),
        "likes": info.get("like_count"),
        "fecha": info.get("upload_date") or info.get("release_date"),
        "miniatura": info.get("thumbnail"),
        "url": info.get("webpage_url"),
        "extractor": info.get("extractor_key") or info.get("extractor"),
        "en_vivo": bool(info.get("is_live")),
        "estaba_en_vivo": bool(info.get("was_live")),
        "edad_minima": info.get("age_limit"),
        "descripcion": (info.get("description") or "")[:800],
        "subtitulos": sorted((info.get("subtitles") or {}).keys()),
        "pistas_audio": [
            {"id": t.get("format_id"), "idioma": t.get("language"), "nota": t.get("format_note")}
            for t in (info.get("requested_formats") or [])
            if t.get("vcodec") == "none"
        ],
    }
    formatos = [f for f in (info.get("formats") or []) if not (f.get("vcodec") == "none" and f.get("acodec") == "none")]
    formatos.sort(key=lambda f: (f.get("height") or 0, f.get("tbr") or 0), reverse=True)
    datos["formatos"] = [_resumen_formato(f) for f in formatos[:max_formatos]]
    datos["formatos_totales"] = len(formatos)
    return datos


@mcp.tool()
def ytdlp_info(url: str, listar_entradas: bool = False, max_formatos: int = 12) -> str:
    """Metadatos de un enlace SIN descargar nada.

    Devuelve titulo, canal, duracion, vistas, miniatura y los formatos disponibles
    (resolucion, codecs, tamano aproximado). Con listar_entradas=True, si es una
    lista/playlist/canal devuelve las primeras 30 entradas.

    Args:
        url: enlace del video, lista, canal o busqueda (ej. https://youtu.be/XXXX).
        listar_entradas: para playlists/canales, listar los items en vez de solo contar.
        max_formatos: cuantos formatos devolver (1-40).
    """
    max_formatos = max(1, min(int(max_formatos or 12), 40))
    opts = _base_opts()
    opts["skip_download"] = True
    opts["extract_flat"] = "in_playlist"
    if listar_entradas:
        opts["extract_flat"] = True
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
    except Exception as exc:  # noqa: BLE001
        return _salida({"ok": False, "error": "%s: %s" % (type(exc).__name__, exc)})

    if not info:
        return _salida({"ok": False, "error": "yt-dlp no devolvio informacion para ese enlace."})

    entradas = info.get("entries")
    if entradas and not info.get("formats"):
        items = []
        total = 0
        for e in entradas:
            if not e:
                continue
            total += 1
            if len(items) < 30:
                items.append({
                    "id": e.get("id"),
                    "titulo": e.get("title"),
                    "url": e.get("url") or e.get("webpage_url"),
                    "duracion": e.get("duration"),
                    "duracion_texto": _hms(e.get("duration")),
                })
        return _salida({
            "ok": True,
            "tipo": "lista",
            "titulo": info.get("title"),
            "url": info.get("webpage_url"),
            "extractor": info.get("extractor_key") or info.get("extractor"),
            "entradas": items,
            "mostradas": len(items),
            "total_declarado": total,
            "nota": "Descarga una entrada con ytdlp_descargar(url=...) usando su campo url.",
        })

    datos = _resumen_info(info, max_formatos)
    datos["ok"] = True
    return _salida(datos)


@mcp.tool()
def ytdlp_buscar(consulta: str, cantidad: int = 8, sitio: str = "youtube") -> str:
    """Busca videos y devuelve enlaces listos para ytdlp_info / ytdlp_descargar.

    Args:
        consulta: texto a buscar.
        cantidad: cuantos resultados (1-30).
        sitio: youtube (por defecto) o ytsearch; acepta tambien un prefijo nativo
            como "ytsearch" o "bilisearch".
    """
    cantidad = max(1, min(int(cantidad or 8), 30))
    prefijo = {"youtube": "ytsearch", "yt": "ytsearch", "bilibili": "bilisearch"}.get(
        (sitio or "youtube").strip().lower(), (sitio or "ytsearch").strip()
    )
    if not prefijo.endswith("search"):
        prefijo = "ytsearch"
    opts = _base_opts()
    opts["extract_flat"] = True
    opts["skip_download"] = True
    objetivo = "%s%d:%s" % (prefijo, cantidad, consulta)
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(objetivo, download=False)
    except Exception as exc:  # noqa: BLE001
        return _salida({"ok": False, "error": "%s: %s" % (type(exc).__name__, exc)})
    resultados = []
    for e in (info or {}).get("entries") or []:
        if not e:
            continue
        vid = e.get("id")
        resultados.append({
            "titulo": e.get("title"),
            "canal": e.get("uploader") or e.get("channel"),
            "duracion": e.get("duration"),
            "duracion_texto": _hms(e.get("duration")),
            "vistas": e.get("view_count"),
            "url": e.get("url") or ("https://www.youtube.com/watch?v=%s" % vid if vid else None),
        })
    return _salida({"ok": True, "consulta": consulta, "cantidad": len(resultados), "resultados": resultados})


def _selector_video(calidad: str) -> str:
    c = (calidad or "1080").strip().lower()
    if c in ("max", "mejor", "best", ""):
        return "bv*+ba/b"
    numeros = "".join(ch for ch in c if ch.isdigit())
    h = int(numeros) if numeros else 1080
    return ("bv*[height<=%d]+ba/b[height<=%d]/bv*+ba/b" % (h, h))


# -- sin FFmpeg: PyAV (ya viene con RUFFS) --------------------------------------

_CODECS_AV = {"mp3": ("libmp3lame", "mp3", ".mp3"), "m4a": ("aac", "mp4", ".m4a"), "aac": ("aac", "mp4", ".m4a"),
              "opus": ("libopus", "ogg", ".opus"), "flac": ("flac", "flac", ".flac"), "wav": ("pcm_s16le", "wav", ".wav")}


def _audio_con_av(origen: str, codec: str, calidad: str, meta: dict[str, str]) -> str:
    """Convierte el audio bajado y borra el original. Devuelve la ruta nueva."""
    import av

    if codec not in _CODECS_AV:
        raise ValueError("Sin FFmpeg solo puedo convertir a: %s." % ", ".join(_CODECS_AV))
    nombre, formato, ext = _CODECS_AV[codec]
    src = Path(origen)
    final, tmp = src.with_suffix(ext), src.with_name(src.stem + ".convirtiendo" + ext)
    try:
        kbps = int(calidad)
    except ValueError:
        kbps = 0
    kbps = kbps if 32 <= kbps <= 320 else (320 if codec == "mp3" else 256)
    try:
        with av.open(str(src)) as ent, av.open(str(tmp), "w", format=formato) as sal:
            if not ent.streams.audio:
                raise ValueError("El archivo descargado no tiene audio.")
            pista = ent.streams.audio[0]
            tasa = 48000 if codec == "opus" else (pista.rate or 44100)
            for k, v in meta.items():
                sal.metadata[k] = v
            s = sal.add_stream(nombre, rate=tasa, layout="stereo")
            if codec not in ("flac", "wav"):
                s.bit_rate = kbps * 1000
            r = av.AudioResampler(format=s.format, layout="stereo", rate=tasa, frame_size=s.frame_size or 0)
            pts = 0
            for f in (*_cuadros(ent, pista), None):
                for q in r.resample(f):
                    q.pts = pts
                    pts += q.samples
                    sal.mux(s.encode(q))
            sal.mux(s.encode(None))
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    src.unlink(missing_ok=True)
    os.replace(tmp, final)
    return str(final)


def _cuadros(ent: Any, pista: Any):
    for f in ent.decode(pista):
        f.pts = None
        yield f


def _unir_con_av(video: str, audio: str, final: str) -> str:
    """Junta video y audio sin recomprimir y borra las dos partes."""
    import av

    fin = Path(final)
    tmp = fin.with_name(fin.stem + ".uniendo" + fin.suffix)
    try:
        with av.open(video) as v, av.open(audio) as a, av.open(str(tmp), "w") as sal:
            sv, sa = v.streams.video[0], a.streams.audio[0]
            nv, na = (sal.add_stream_from_template(s, opaque=True) for s in (sv, sa))   # copia sin codificador
            fuentes = [(iter(v.demux(sv)), nv), (iter(a.demux(sa)), na)]
            cola: list[Any] = [None, None]

            def sigue(i: int) -> None:
                cola[i] = next((p for p in fuentes[i][0] if p.dts is not None), None)
            sigue(0), sigue(1)
            while cola[0] or cola[1]:
                i = 0 if cola[1] is None or (cola[0] and cola[0].dts * cola[0].time_base <= cola[1].dts * cola[1].time_base) else 1
                p = cola[i]
                p.stream = fuentes[i][1]
                sal.mux(p)
                sigue(i)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    for parte in (video, audio):
        Path(parte).unlink(missing_ok=True)
    os.replace(tmp, fin)
    return str(fin)


def _sin_ffmpeg(info: dict[str, Any], params: dict[str, Any]) -> list[str]:
    """Termina la descarga de un video sin FFmpeg: convierte el audio o une las dos partes."""
    bajados = [d for d in info.get("requested_downloads") or [] if d.get("filepath") and Path(d["filepath"]).is_file()]
    if params["solo_audio"]:
        meta = {"title": str(info.get("track") or info.get("title") or ""),
                "artist": str(info.get("artist") or info.get("uploader") or "")} if params["mini_metadatos"] else {}
        return [_audio_con_av(d["filepath"], params["codec_audio"].lower(), params["calidad_audio"],
                              {k: v for k, v in meta.items() if v}) for d in bajados]
    v = [d for d in bajados if d.get("acodec") in (None, "none") and d.get("vcodec") not in (None, "none")]
    a = [d for d in bajados if d.get("vcodec") in (None, "none") and d.get("acodec") not in (None, "none")]
    if len(v) == 1 and len(a) == 1:
        p = Path(v[0]["filepath"])
        base = p.stem.removesuffix(".f%s" % v[0].get("format_id"))
        return [_unir_con_av(str(p), a[0]["filepath"], str(p.with_name(base + "." + params["contenedor"])))]
    return [d["filepath"] for d in bajados]


def _nuevo_job(url: str, params: dict[str, Any]) -> dict[str, Any]:
    job_id = uuid.uuid4().hex[:8]
    job = {
        "job_id": job_id,
        "url": url,
        "estado": "en_cola",
        "progreso": 0.0,
        "descargado": "",
        "velocidad": "",
        "eta": "",
        "titulo": None,
        "canal": None,
        "artista": None,
        "cancion": None,
        "duracion": "",
        "archivos": [],
        "error": None,
        "carpeta": params["carpeta"],
        "solo_audio": params["solo_audio"],
        "creado": _ahora(),
        "terminado": None,
        "params": params,
    }
    with _LOCK:
        _JOBS[job_id] = job
        _COLA.append(job_id)
        for viejo in [k for k, v in _JOBS.items() if v["estado"] in ("completado", "error", "cancelado")][:-MAX_JOB_HISTORY]:
            _JOBS.pop(viejo, None)
    return job


def _arrancar_worker() -> None:
    global _WORKER
    with _LOCK:
        if _WORKER and _WORKER.is_alive():
            return
        _WORKER = threading.Thread(target=_worker_loop, name="ytdlp-worker", daemon=True)
        _WORKER.start()


def _worker_loop() -> None:
    while True:
        with _LOCK:
            if not _COLA:
                global _WORKER
                _WORKER = None
                return
            job_id = _COLA.pop(0)
            job = _JOBS.get(job_id)
            if not job or job["estado"] == "cancelado":
                continue
            job["estado"] = "descargando"
        _ejecutar(job)


def _ejecutar(job: dict[str, Any]) -> None:
    params = job["params"]
    opts = _base_opts()
    opts["noplaylist"] = not params["playlist"]
    if params["playlist"] and params["max_items"]:
        opts["playlistend"] = int(params["max_items"])
    plantilla = params["plantilla"] or PLANTILLA
    opts["outtmpl"] = str(Path(params["carpeta"]) / plantilla)
    con_av = not _ffmpeg_dir()

    if params["solo_audio"] and con_av:
        opts["format"] = "bestaudio[ext=m4a]/bestaudio/best"
    elif params["solo_audio"]:
        opts["format"] = "bestaudio/best"
        pp = [{
            "key": "FFmpegExtractAudio",
            "preferredcodec": params["codec_audio"] or "mp3",
            "preferredquality": params["calidad_audio"] or "0",
        }]
        if params["mini_metadatos"]:
            pp.append({"key": "FFmpegMetadata", "add_metadata": True})
        opts["postprocessors"] = pp
    elif con_av:
        # Las dos partes por separado («,» en vez de «+», que exige FFmpeg); luego las une _sin_ffmpeg.
        n = "".join(c for c in str(params["calidad"]) if c.isdigit())
        tope = "[height<=%s]" % n if n else ""
        ext = ("[ext=mp4]", "[ext=m4a]") if params["contenedor"] == "mp4" else ("", "")
        partes = "(bv%s%s,ba%s)" % (tope, ext[0], ext[1])
        if n and int(n) <= 1080 and ext[0]:                # H.264 se ve en cualquier equipo
            partes = "(bv%s[vcodec^=avc1],ba%s)/%s" % (tope, ext[1], partes)
        opts["format"] = params["formato"].replace("+", ",") or "%s/b%s/b" % (partes, tope)
        if "," in opts["format"]:
            opts["outtmpl"] = opts["outtmpl"].removesuffix(".%(ext)s") + ".f%(format_id)s.%(ext)s"
    else:
        opts["format"] = params["formato"] or _selector_video(params["calidad"])
        opts["merge_output_format"] = params["contenedor"] or "mp4"

    if params["subtitulos"]:
        opts["writesubtitles"] = True
        opts["writeautomaticsub"] = True
        opts["subtitleslangs"] = [s.strip() for s in (params["idiomas_sub"] or "es.*,en.*").split(",")]
        opts["subtitlesformat"] = "srt/best"

    if params["miniatura"]:
        opts["writethumbnail"] = True

    def progreso(d: dict[str, Any]) -> None:
        if job.get("cancelar"):
            raise _Cancelado("cancelada por el usuario")
        if d.get("status") == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate")
            hechos = d.get("downloaded_bytes") or 0
            if total:
                job["progreso"] = round(min(100.0, hechos * 100.0 / total), 1)
            job["descargado"] = "%s/%s" % (_fmt_tamano(hechos), _fmt_tamano(total) if total else "?")
            vel = d.get("speed")
            job["velocidad"] = (_fmt_tamano(vel) + "/s") if vel else ""
            eta = d.get("eta")
            job["eta"] = _hms(eta) if eta else ""
            job["titulo"] = job["titulo"] or (d.get("info_dict") or {}).get("title")
        elif d.get("status") == "finished":
            job["progreso"] = 100.0
            job["velocidad"] = ""

    def postproceso(d: dict[str, Any]) -> None:
        info = d.get("info_dict") or {}
        for ruta in (info.get("filepath"), info.get("_filename")):
            if ruta and ruta not in job["archivos"]:
                job["archivos"].append(ruta)
        if info.get("title"):
            job["titulo"] = info.get("title")

    opts["progress_hooks"] = [progreso]
    opts["postprocessor_hooks"] = [postproceso]

    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(job["url"], download=True)
            if info and info.get("title"):
                job["titulo"] = info.get("title")
            for e in (info or {}).get("entries") or []:
                for rd in (e or {}).get("requested_downloads") or []:
                    fp = rd.get("filepath")
                    if fp and fp not in job["archivos"]:
                        job["archivos"].append(fp)
            for rd in (info or {}).get("requested_downloads") or []:
                fp = rd.get("filepath")
                if fp and fp not in job["archivos"]:
                    job["archivos"].append(fp)
            if con_av and info and not job.get("cancelar"):
                for uno in ([e for e in info.get("entries") or [] if e] or [info]):
                    job["archivos"] += _sin_ffmpeg(uno, params)
            job["archivos"] = [a for a in dict.fromkeys(job["archivos"]) if Path(a).is_file()]   # sin los intermedios
            if info:
                job["canal"] = info.get("uploader") or info.get("channel")
                job["artista"], job["cancion"] = info.get("artist"), info.get("track")
                job["duracion"] = _hms(info.get("duration"))
        with _LOCK:
            job["estado"] = "cancelado" if job.get("cancelar") else "completado"
            job["progreso"] = job["progreso"] if job["estado"] == "cancelado" else 100.0
            job["terminado"] = _ahora()
    except _Cancelado:
        with _LOCK:
            job["estado"] = "cancelado"
            job["terminado"] = _ahora()
    except Exception as exc:  # noqa: BLE001
        with _LOCK:
            job["estado"] = "error"
            job["error"] = "%s: %s" % (type(exc).__name__, exc)
            job["terminado"] = _ahora()


@mcp.tool()
def ytdlp_descargar(
    url: str,
    solo_audio: bool = False,
    calidad: str = "1080",
    formato: str = "",
    contenedor: str = "mp4",
    codec_audio: str = "mp3",
    calidad_audio: str = "0",
    playlist: bool = False,
    max_items: int = 10,
    subtitulos: bool = False,
    idiomas_sub: str = "es.*,en.*",
    miniatura: bool = False,
    mini_metadatos: bool = True,
    carpeta: str = "",
    plantilla_nombre: str = "",
) -> str:
    """Encola una descarga en segundo plano y devuelve un job_id (no bloquea).

    Sigue el progreso con ytdlp_estado(job_id). Los archivos quedan en
    data/ytdlp/descargas salvo que indiques otra carpeta.

    Args:
        url: enlace del video o lista.
        solo_audio: True para extraer solo audio (mp3 por defecto). Usalo para hacer un karaoke
            desde un enlace: el .mp3 que aparece en "archivos" se pasa a crear_karaoke.
        calidad: altura maxima del video: 216, 480, 720, 1080, 1440, 2160 o "max".
        formato: selector de formato crudo de yt-dlp (tiene prioridad sobre calidad).
        contenedor: mp4 (por defecto), mkv o webm.
        codec_audio: mp3, m4a, opus, flac o wav (solo con solo_audio).
        calidad_audio: 0 = mejor VBR; o un bitrate tipo 192 / 320 (solo con solo_audio).
        playlist: True para descargar la lista/canal completa (hasta max_items).
        max_items: tope de items al descargar una lista (1-200).
        subtitulos: descargar subtitulos (incluye automaticos) en srt.
        idiomas_sub: idiomas separados por coma, admite comodines (es.*,en.*).
        miniatura: guardar la caratula junto al archivo.
        mini_metadatos: incrustar metadatos en el audio (solo con solo_audio).
        carpeta: carpeta destino alternativa (se crea si no existe).
        plantilla_nombre: plantilla de nombre propia (formato de yt-dlp).
    """
    destino = Path(carpeta).expanduser() if carpeta.strip() else DESCARGAS
    try:
        destino.mkdir(parents=True, exist_ok=True)
    except Exception as exc:  # noqa: BLE001
        return _salida({"ok": False, "error": "No pude crear la carpeta %s: %s" % (destino, exc)})

    params = {
        "solo_audio": bool(solo_audio),
        "calidad": calidad,
        "formato": (formato or "").strip(),
        "contenedor": (contenedor or "mp4").strip(),
        "codec_audio": (codec_audio or "mp3").strip(),
        "calidad_audio": (calidad_audio or "0").strip(),
        "playlist": bool(playlist),
        "max_items": max(1, min(int(max_items or 10), 200)),
        "subtitulos": bool(subtitulos),
        "idiomas_sub": idiomas_sub,
        "miniatura": bool(miniatura),
        "mini_metadatos": bool(mini_metadatos),
        "carpeta": str(destino),
        "plantilla": (plantilla_nombre or "").strip(),
    }
    job = _nuevo_job(url.strip(), params)
    _arrancar_worker()
    return _salida({
        "ok": True,
        "job_id": job["job_id"],
        "estado": job["estado"],
        "carpeta": params["carpeta"],
        "siguiente": "ytdlp_estado(job_id='%s') para ver el progreso" % job["job_id"],
    })


def _job_publico(job: dict[str, Any]) -> dict[str, Any]:
    return {
        **{k: job[k] for k in ("canal", "artista", "cancion", "duracion") if job.get(k)},
        "job_id": job["job_id"],
        "estado": job["estado"],
        "progreso": job["progreso"],
        "descargado": job["descargado"],
        "velocidad": job["velocidad"],
        "eta": job["eta"],
        "titulo": job["titulo"],
        "archivos": job["archivos"],
        "error": job["error"],
        "carpeta": job["carpeta"],
        "creado": job["creado"],
        "terminado": job["terminado"],
    }


@mcp.tool()
def ytdlp_estado(job_id: str = "", esperar_segundos: int = 0) -> str:
    """Progreso de una descarga. Sin job_id devuelve las ultimas descargas.

    Args:
        job_id: identificador devuelto por ytdlp_descargar (vacio = listar todas).
        esperar_segundos: espera hasta N segundos (0-30) a que termine ese job
            antes de responder, util para descargas cortas.
    """
    tope = max(0, min(int(esperar_segundos or 0), 30))
    limite = datetime.now().timestamp() + tope
    while True:
        with _LOCK:
            if job_id:
                job = _JOBS.get(job_id.strip())
                if not job:
                    return _salida({"ok": False, "error": "job_id desconocido: %s" % job_id,
                                    "jobs": [k for k in list(_JOBS)[-10:]]})
                datos = _job_publico(job)
                listo = datos["estado"] in ("completado", "error", "cancelado")
            else:
                todos = sorted(_JOBS.values(), key=lambda j: j["creado"], reverse=True)[:10]
                return _salida({"ok": True, "jobs": [_job_publico(j) for j in todos]})
        if listo or datetime.now().timestamp() >= limite:
            datos["ok"] = True
            return _salida(datos)
        threading.Event().wait(0.5)


@mcp.tool()
def ytdlp_cancelar(job_id: str) -> str:
    """Cancela una descarga en curso o en cola.

    Args:
        job_id: identificador devuelto por ytdlp_descargar.
    """
    with _LOCK:
        job = _JOBS.get(job_id.strip())
        if not job:
            return _salida({"ok": False, "error": "job_id desconocido: %s" % job_id})
        job["cancelar"] = True
        if job["estado"] == "en_cola" and job["job_id"] in _COLA:
            _COLA.remove(job["job_id"])
            job["estado"] = "cancelado"
            job["terminado"] = _ahora()
        return _salida({"ok": True, "job_id": job["job_id"], "estado": job["estado"],
                        "nota": "Una descarga en curso se corta en el siguiente bloque."})


@mcp.tool()
def ytdlp_diagnostico() -> str:
    """Estado del servidor: version de yt-dlp, ffmpeg, cookies, carpetas y trabajos."""
    ffmpeg = shutil.which("ffmpeg")
    ffprobe = shutil.which("ffprobe")
    with _LOCK:
        jobs = len(_JOBS)
        en_curso = [j["job_id"] for j in _JOBS.values() if j["estado"] in ("en_cola", "descargando")]
    return _salida({
        "ok": True,
        "yt_dlp": yt_dlp.version.__version__,
        "python": sys.version.split()[0],
        "ffmpeg": ffmpeg or "no instalado (se usa PyAV para unir y convertir)",
        "javascript": [k for k, v in _js_runtimes().items() if v.get("path")] or shutil.which("deno") or "NO ENCONTRADO (YouTube puede fallar)",
        "ffprobe": ffprobe or "NO ENCONTRADO",
        "ffmpeg_location": _ffmpeg_dir() or "",
        "cookies": COOKIES or "(ninguna)",
        "carpeta_descargas": str(DESCARGAS),
        "jobs_en_memoria": jobs,
        "jobs_activos": en_curso,
        "plantilla": PLANTILLA,
    })


@mcp.tool()
def ytdlp_actualizar() -> str:
    """Actualiza el paquete yt-dlp en el venv de RUFFS (util cuando un sitio cambia).

    Tarda unos segundos y el cambio aplica al reiniciar el servidor MCP.
    """
    antes = yt_dlp.version.__version__
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "pip", "install", "--upgrade", "yt-dlp"],
            capture_output=True, text=True, timeout=300,
        )
    except Exception as exc:  # noqa: BLE001
        return _salida({"ok": False, "version_actual": antes, "error": str(exc)})
    salida = ((proc.stdout or "") + (proc.stderr or "")).strip().splitlines()
    return _salida({
        "ok": proc.returncode == 0,
        "version_antes": antes,
        "codigo": proc.returncode,
        "cola_salida": salida[-12:],
        "nota": "Reinicia el servidor MCP yt-dlp (o RUFFS) para que use la version nueva.",
    })


if __name__ == "__main__":
    mcp.run()
