"""RUFFS: transcripción gratis en el propio PC con Whisper (faster-whisper),
cuidando la CPU.

Para qué se usa:
* Dictado con «RUFFS local»: Vosk escribe en vivo mientras hablas (es muy
  liviano) y, al terminar, Whisper vuelve a escuchar la frase y la corrige
  (mucho más preciso, con tildes y signos). Si Whisper no está listo o tarda
  demasiado, queda el texto de Vosk.
* Proveedor «Local (Whisper)»: la grabación entera se transcribe aquí.
* Archivos de audio o video (notas de voz, reuniones, clases): herramienta
  ``transcribe_audio`` del agente.

Cómo cuida la CPU:
* Corre en un proceso aparte con prioridad baja: si el PC necesita la CPU para
  otra cosa (la ventana de RUFFS, el navegador, un juego), esa otra cosa va
  primero.
* Usa pocos hilos (según «Uso de CPU»: bajo = 2, equilibrado = la mitad de los
  núcleos con un máximo de 4, alto = casi todos) y el modelo en int8.
* VAD: los silencios no se procesan.
* Una transcripción a la vez; el proceso se cierra solo tras unos minutos sin
  uso y libera la memoria del modelo.
* En modo «bajo», Windows 11 lo marca como proceso de eficiencia (EcoQoS).
"""

from __future__ import annotations

import importlib.util
import json
import logging
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from typing import Optional

logger = logging.getLogger(__name__)

# Modelos de faster-whisper (repositorios de Hugging Face) y su tamaño aproximado.
MODELS = {
    "tiny": ("Systran/faster-whisper-tiny", 75),
    "base": ("Systran/faster-whisper-base", 145),
    "small": ("Systran/faster-whisper-small", 484),
    "medium": ("Systran/faster-whisper-medium", 1530),
    "large-v3-turbo": ("mobiuslabsgmbh/faster-whisper-large-v3-turbo", 1620),
}
_ALLOW = ["config.json", "preprocessor_config.json", "model.bin", "tokenizer.json", "vocabulary.*"]
CPU_MODES = ("bajo", "equilibrado", "alto")
IDLE_SECONDS = 300          # sin uso → se cierra el proceso y se libera la memoria
MAX_FILE_SECONDS = 4 * 3600

_lock = threading.Lock()          # una transcripción a la vez
_state_lock = threading.Lock()
_downloads: dict = {}
_worker = None
_progress: dict = {}


class WhisperError(Exception):
    pass


# ─── Equipo y ajustes ────────────────────────────────────────────────────────

def engine_available() -> bool:
    return importlib.util.find_spec("faster_whisper") is not None


def total_ram_gb() -> float:
    try:
        if os.name == "nt":
            import ctypes

            class _MS(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
            ms = _MS()
            ms.dwLength = ctypes.sizeof(_MS)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(ms))
            return ms.ullTotalPhys / 1e9
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 1e9
    except Exception:
        return 8.0


def cpu_count() -> int:
    return max(1, os.cpu_count() or 2)


def auto_model() -> str:
    """«Automático»: small (muy buen español) si el equipo lo aguanta bien;
    base en equipos modestos."""
    return "small" if total_ram_gb() >= 7.5 and cpu_count() >= 4 else "base"


def threads_for(mode: str, cores: Optional[int] = None) -> int:
    n = cores or cpu_count()
    if mode == "bajo":
        return max(1, min(2, n // 2))
    if mode == "alto":
        return max(2, min(8, n - 2))
    return max(2, min(4, n // 2))


def _settings() -> dict:
    try:
        from src.settings import load_settings
        return load_settings() or {}
    except Exception:
        return {}


def config(settings: Optional[dict] = None) -> dict:
    s = settings if settings is not None else _settings()
    want = (s.get("stt_model") or "auto").strip()
    model = auto_model() if want in ("", "auto") else want
    if model not in MODELS:
        model = auto_model()
    mode = s.get("stt_cpu") if s.get("stt_cpu") in CPU_MODES else "equilibrado"
    lang = (s.get("stt_language") or "").strip().lower()[:2]
    return {
        "model": model,
        "auto": want in ("", "auto") or want not in MODELS,
        "cpu": mode,
        "threads": threads_for(mode),
        "beam": 5 if mode == "alto" else 1,
        "eco": mode == "bajo",
        "language": lang,
        "refine": s.get("stt_refine", True) is not False,
    }


def _base_dir() -> str:
    from src.constants import DATA_DIR
    d = os.path.join(DATA_DIR, "whisper")
    os.makedirs(d, exist_ok=True)
    return d


def model_dir(model: str) -> str:
    return os.path.join(_base_dir(), model)


def model_ready(model: str) -> bool:
    d = model_dir(model)
    return os.path.isfile(os.path.join(d, "model.bin")) and os.path.isfile(os.path.join(d, "config.json"))


# ─── Descarga del modelo (una vez) ───────────────────────────────────────────

def _dir_size(path: str) -> int:
    total = 0
    for root, _d, files in os.walk(path):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    return total


def download_state(model: str) -> dict:
    if model_ready(model):
        return {"status": "ready", "progress": 1.0, "error": ""}
    st = dict(_downloads.get(model) or {"status": "missing", "progress": 0.0, "error": ""})
    if st.get("status") == "downloading":
        size = MODELS[model][1] * 1e6
        st["progress"] = round(min(0.99, _dir_size(model_dir(model)) / max(size, 1)), 3)
    return st


def start_download(model: str = "") -> dict:
    model = model or config()["model"]
    if model not in MODELS:
        raise WhisperError(f"Modelo desconocido: {model}")
    if not engine_available():
        raise WhisperError("engine_missing")
    if model_ready(model):
        return download_state(model)
    with _state_lock:
        if (_downloads.get(model) or {}).get("status") == "downloading":
            return download_state(model)
        _downloads[model] = {"status": "downloading", "progress": 0.0, "error": ""}
    threading.Thread(target=_download, args=(model,), daemon=True, name=f"whisper-dl-{model}").start()
    return download_state(model)


def _download(model: str) -> None:
    repo = MODELS[model][0]
    final = model_dir(model)
    try:
        from huggingface_hub import snapshot_download
        os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
        snapshot_download(repo, local_dir=final, allow_patterns=_ALLOW)
        if not model_ready(model):
            raise WhisperError("la descarga terminó incompleta")
        shutil.rmtree(os.path.join(final, ".cache"), ignore_errors=True)
        _downloads[model] = {"status": "ready", "progress": 1.0, "error": ""}
        logger.info("Modelo Whisper %s listo en %s", model, final)
    except Exception as e:  # noqa: BLE001
        logger.warning("Descarga del modelo Whisper %s falló: %s", model, e)
        _downloads[model] = {"status": "error", "progress": 0.0,
                             "error": f"No se pudo descargar el modelo: {str(e)[:200]}"}


def status() -> dict:
    cfg = config()
    w = _worker
    return {
        "engine": engine_available(),
        "model": cfg["model"],
        "auto": cfg["auto"],
        "size_mb": MODELS[cfg["model"]][1],
        "ready": model_ready(cfg["model"]),
        "download": download_state(cfg["model"]),
        "cpu": cfg["cpu"],
        "threads": cfg["threads"],
        "cores": cpu_count(),
        "ram_gb": round(total_ram_gb(), 1),
        "refine": cfg["refine"],
        "busy": _lock.locked(),
        "progress": dict(_progress),
        "running": bool(w and w.alive()),
    }


# ─── Proceso de trabajo ──────────────────────────────────────────────────────

class _Worker:
    def __init__(self, eco: bool):
        script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "whisper_worker.py")
        env = dict(os.environ)
        env["PYTHONIOENCODING"] = "utf-8"
        env["RUFFS_STT_ECO"] = "1" if eco else "0"
        env.setdefault("HF_HUB_OFFLINE", "1")   # el modelo ya está en disco
        flags = 0
        if os.name == "nt":
            flags = getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0x4000) | getattr(
                subprocess, "CREATE_NO_WINDOW", 0x08000000)
        self.eco = eco
        self.proc = subprocess.Popen(
            [sys.executable, "-I", script], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, env=env, creationflags=flags, text=True, encoding="utf-8", bufsize=1)
        self.q: queue.Queue = queue.Queue()
        self.last = time.time()
        threading.Thread(target=self._read, daemon=True, name="whisper-worker-read").start()
        first = self._get(30)
        if not first or first.get("type") != "ready":
            self.kill()
            raise WhisperError("No arrancó el proceso de transcripción")
        # El python.exe de un .venv es un lanzador que abre otro proceso: este
        # es el que trabaja de verdad.
        self.pid = first.get("pid") or self.proc.pid

    def _read(self):
        try:
            for line in self.proc.stdout:
                try:
                    self.q.put(json.loads(line))
                except ValueError:
                    pass
        except Exception:
            pass
        self.q.put(None)

    def _get(self, timeout):
        try:
            return self.q.get(timeout=max(0.1, timeout))
        except queue.Empty:
            return {"type": "timeout"}

    def alive(self) -> bool:
        return self.proc.poll() is None

    def kill(self):
        try:
            self.proc.kill()
        except Exception:
            pass

    def run(self, req: dict, timeout: float) -> dict:
        req = dict(req, id=uuid.uuid4().hex[:8])
        self.last = time.time()
        self.proc.stdin.write(json.dumps(req, ensure_ascii=False) + "\n")
        self.proc.stdin.flush()
        deadline = time.time() + timeout
        while True:
            msg = self._get(deadline - time.time())
            if msg is None:
                raise WhisperError("El proceso de transcripción se cerró")
            if msg.get("type") == "timeout":
                self.kill()
                raise WhisperError("timeout")
            if msg.get("id") != req["id"]:
                continue
            if msg.get("type") == "progress":
                _progress.update(done=msg.get("done"), total=msg.get("total"))
                continue
            self.last = time.time()
            if msg.get("type") == "error":
                raise WhisperError(msg.get("error") or "error")
            return msg


def _get_worker(eco: bool) -> _Worker:
    global _worker
    w = _worker
    if w and w.alive() and w.eco == eco:
        return w
    if w:
        w.kill()
    _worker = _Worker(eco)
    _ensure_reaper()
    return _worker


_reaper_started = False


def _ensure_reaper():
    global _reaper_started
    if _reaper_started:
        return
    _reaper_started = True

    def loop():
        global _worker
        while True:
            time.sleep(20)
            w = _worker
            if w and not _lock.locked() and time.time() - w.last > IDLE_SECONDS:
                try:
                    w.proc.stdin.write('{"op":"quit"}\n')
                    w.proc.stdin.flush()
                except Exception:
                    pass
                time.sleep(2)
                w.kill()
                if _worker is w:
                    _worker = None
                logger.info("Whisper: proceso cerrado por inactividad (memoria liberada)")

    threading.Thread(target=loop, daemon=True, name="whisper-reaper").start()


def shutdown() -> None:
    global _worker
    if _worker:
        _worker.kill()
        _worker = None


# ─── Transcribir ─────────────────────────────────────────────────────────────

def transcribe(audio_path: str = "", pcm: Optional[bytes] = None, *, language: Optional[str] = None,
               timeout: float = 600, wait: float = 600, timestamps: bool = False,
               settings: Optional[dict] = None) -> dict:
    """Transcribe un archivo (cualquier formato de audio o video) o PCM 16 kHz
    mono de 16 bits. Devuelve {text, language, duration, seconds, ...}.

    ``wait``: cuánto esperar si ya hay otra transcripción en curso."""
    if not engine_available():
        raise WhisperError("engine_missing")
    cfg = config(settings)
    if not model_ready(cfg["model"]):
        raise WhisperError("model_missing")
    if not _lock.acquire(timeout=max(0.0, wait)):
        raise WhisperError("busy")
    tmp = None
    try:
        _progress.clear()
        req = {"op": "transcribe", "model": cfg["model"], "model_dir": model_dir(cfg["model"]),
               "threads": cfg["threads"], "beam": cfg["beam"], "timestamps": timestamps,
               "language": (language if language is not None else cfg["language"]) or ""}
        if pcm is not None:
            fd, tmp = tempfile.mkstemp(suffix=".s16le", prefix="ruffs-stt-")
            with os.fdopen(fd, "wb") as f:
                f.write(pcm)
            req["pcm"] = tmp
        else:
            req["audio"] = os.path.abspath(audio_path)
        worker = _get_worker(cfg["eco"])
        out = worker.run(req, timeout)
        out.update(model=cfg["model"], threads=cfg["threads"], cpu=cfg["cpu"])
        logger.info("Whisper %s: %.1fs de audio en %.1fs (%d hilos)", cfg["model"],
                    out.get("duration") or 0, out.get("seconds") or 0, cfg["threads"])
        return out
    finally:
        _progress.clear()
        _lock.release()
        if tmp:
            try:
                os.remove(tmp)
            except OSError:
                pass


def prewarm() -> None:
    """Al empezar un dictado: carga el modelo en segundo plano mientras la
    persona habla, así la corrección final tarda menos."""
    try:
        cfg = config()
        if not cfg["refine"] or not engine_available() or not model_ready(cfg["model"]):
            return
    except Exception:
        return

    def run():
        if not _lock.acquire(blocking=False):
            return
        try:
            w = _get_worker(cfg["eco"])
            w.run({"op": "load", "model": cfg["model"], "model_dir": model_dir(cfg["model"]),
                   "threads": cfg["threads"]}, 60)
        except Exception as e:  # noqa: BLE001
            logger.debug("whisper prewarm: %s", e)
        finally:
            _lock.release()

    threading.Thread(target=run, daemon=True, name="whisper-prewarm").start()


def refine_pcm(pcm: bytes, language: str = "", fallback: str = "") -> str:
    """Dictado: re-escucha la frase con Whisper. Si no se puede (no está listo,
    hay otra transcripción larga en curso o tarda demasiado), devuelve el texto
    de Vosk tal cual."""
    secs = len(pcm) / 32000.0
    if secs < 0.6:
        return fallback
    cfg = config()
    if not cfg["refine"] or not engine_available():
        return fallback
    if not model_ready(cfg["model"]):
        # Primera vez: se descarga en segundo plano para las próximas.
        try:
            start_download(cfg["model"])
        except Exception:
            pass
        return fallback
    try:
        # wait=4: si el modelo aún se está cargando (prewarm), se espera un poco.
        out = transcribe(pcm=pcm, language=language, timeout=min(45.0, 8.0 + secs * 1.5), wait=4.0)
    except WhisperError as e:
        logger.info("Whisper no corrigió el dictado (%s); queda el texto de Vosk", e)
        return fallback
    text = (out.get("text") or "").strip()
    return text or fallback
