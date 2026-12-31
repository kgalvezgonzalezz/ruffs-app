"""
escuchar.py - RUFFS karaoke: transcribir la voz aislada con Whisper (faster-whisper, en la CPU).

Se usa para comprobar la letra y para saber por dónde va cada verso. Reutiliza los modelos que
RUFFS ya tenga en data/whisper; si no hay uno bueno para canto, baja el que el equipo aguante.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Callable, Optional

import numpy as np

from mcp_servers.karaoke import proyecto

SR = 16000
REPOS = {"large-v3-turbo": "mobiuslabsgmbh/faster-whisper-large-v3-turbo", "small": "Systran/faster-whisper-small"}
MEGAS = {"large-v3-turbo": 1620, "small": 484}
ARCHIVOS = ["config.json", "preprocessor_config.json", "model.bin", "tokenizer.json", "vocabulary.*"]


def _carpeta(modelo: str) -> str:
    base = os.environ.get("RUFFS_WHISPER_DIR") or str(Path(__file__).resolve().parents[2] / "data" / "whisper")
    return os.path.join(base, modelo)


def _listo(modelo: str) -> bool:
    d = _carpeta(modelo)
    return os.path.isfile(os.path.join(d, "model.bin")) and os.path.isfile(os.path.join(d, "config.json"))


def ideal() -> str:
    w = proyecto.suelto("services/stt/whisper_local.py")
    return "large-v3-turbo" if w.total_ram_gb() >= 11 and w.cpu_count() >= 6 else "small"


def modelo_a_usar() -> tuple[str, bool]:
    """(modelo, hay que descargarlo)."""
    m = ideal()
    if _listo(m):
        return m, False
    return m, True


def asegurar(avance: Optional[Callable[[float], None]] = None) -> str:
    """Carpeta de un modelo listo. Si la descarga falla y hay otro en el equipo, sirve ese."""
    m, falta = modelo_a_usar()
    if not falta:
        return _carpeta(m)
    d = _carpeta(m)
    try:
        import threading

        from huggingface_hub import snapshot_download

        os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
        fin = threading.Event()

        def mirar():
            while not fin.wait(1.5):
                n = 0
                for r, _, fs in os.walk(d):
                    for f in fs:
                        try:
                            n += os.path.getsize(os.path.join(r, f))
                        except OSError:
                            pass
                if avance:
                    avance(min(0.99, n / (MEGAS[m] * 1e6)))

        threading.Thread(target=mirar, daemon=True).start()
        try:
            snapshot_download(REPOS[m], local_dir=d, allow_patterns=ARCHIVOS, token=False)
        finally:
            fin.set()
        if _listo(m):
            return d
        raise RuntimeError("la descarga quedó incompleta")
    except Exception as e:  # noqa: BLE001
        for otro in ("large-v3-turbo", "medium", "small", "base"):
            if _listo(otro):
                return _carpeta(otro)
        raise RuntimeError("No se pudo descargar Whisper para escuchar la letra (%s)." % type(e).__name__) from e


def transcribir(x: np.ndarray, nivel: np.ndarray, idioma: str = "", hilos: int = 4, pista: str = "",
                avance: Optional[Callable[[float], None]] = None,
                cancelar: Optional[Callable[[], bool]] = None) -> tuple[list[dict[str, Any]], str, float]:
    """x: voz aislada mono 16 kHz; nivel: voz_activa(x). Devuelve (palabras, idioma, seguridad del idioma)."""
    from faster_whisper import WhisperModel

    m = WhisperModel(asegurar(), device="cpu", compute_type="int8", cpu_threads=hilos)
    seguro = 1.0
    if not idioma:                                        # se decide con trozos donde de verdad hay voz
        canta = np.repeat(nivel > -30, SR // 50)[:len(x)]
        y = x[:len(canta)][canta]
        if len(y) < SR * 2:
            return [], "", 0.0
        votos: dict[str, float] = {}
        partes = [y[a:a + 30 * SR] for a in np.linspace(0, max(0, len(y) - 30 * SR), 3).astype(int)][: 1 + int(len(y) > 40 * SR) * 2]
        for q in partes:
            for l, p in m.detect_language(audio=q)[2]:
                votos[l] = votos.get(l, 0) + p / len(partes)
        idioma, seguro = max(votos.items(), key=lambda v: v[1])
    segs, _ = m.transcribe(x, language=idioma, word_timestamps=True, beam_size=5, condition_on_previous_text=False,
                           vad_filter=False, temperature=[0.0, 0.2, 0.4], initial_prompt=pista or None,
                           hallucination_silence_threshold=2.0)
    out: list[dict[str, Any]] = []
    total = len(x) / SR
    for s in segs:
        ws = list(s.words or [])
        for k, w in enumerate(ws):
            t = w.word.strip()
            if not re.search(r"\w", t):
                continue
            a, b = int(w.start * 50), max(int(w.start * 50) + 3, int(w.end * 50))
            if nivel[a:b].size == 0 or nivel[a:b].max() < -34:      # Whisper «oye» palabras donde nadie canta
                continue
            out.append({"texto": t, "ini": round(float(w.start), 3), "fin": round(float(w.end), 3),
                        "p": round(float(w.probability), 3), "corte": k == len(ws) - 1})
        if avance:
            avance(min(1.0, s.end / total))
        if cancelar and cancelar():
            raise InterruptedError("cancelado")
    return _sin_bucles(out), idioma, round(float(seguro), 3)


def _sin_bucles(p: list[dict]) -> list[dict]:
    """Quita las repeticiones pegadas típicas de Whisper (la misma palabra ≥ 8 veces en menos de 0,12 s cada una)."""
    out: list[dict] = []
    i = 0
    while i < len(p):
        j = i
        while j + 1 < len(p) and p[j + 1]["texto"].lower() == p[i]["texto"].lower():
            j += 1
        if j - i >= 7 and (p[j]["fin"] - p[i]["ini"]) / (j - i + 1) < 0.12:
            out.append(p[i])
        else:
            out += p[i:j + 1]
        i = j + 1
    return out
