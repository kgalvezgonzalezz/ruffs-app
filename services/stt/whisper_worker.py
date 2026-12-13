"""RUFFS: proceso aparte que transcribe con Whisper (faster-whisper).

Lo abre services/stt/whisper_local.py con prioridad baja y un número limitado
de hilos, así la transcripción nunca se queda con toda la CPU ni congela RUFFS
(ni el resto del PC). Si este proceso falla, RUFFS sigue funcionando; cuando
lleva un rato sin trabajo, RUFFS lo cierra y se libera la memoria del modelo.

Protocolo: una línea JSON por petición en stdin, una línea JSON por respuesta
en stdout.

  {"op": "transcribe", "id": "...", "model": "small", "model_dir": "...",
   "threads": 4, "audio": "ruta" | "pcm": "ruta.s16le", "language": "es",
   "beam": 1, "timestamps": false, "eco": false}
  → {"type": "progress", "id": ..., "done": 12.3, "total": 60.0}   (varias)
  → {"type": "result", "id": ..., "text": "...", "language": "es", ...}
  → {"type": "error", "id": ..., "error": "..."}

Solo usa faster-whisper, numpy y la biblioteca estándar (sin código de RUFFS).
"""

from __future__ import annotations

import json
import os
import sys
import time

# Frases de ejemplo con signos: Whisper imita el estilo del texto anterior, y
# así escribe con tildes, comas y signos de pregunta en vez de todo seguido.
_PROMPTS = {
    "es": "Hola, ¿qué tal? Bien, gracias. Te escribo para contarte lo que pasó ayer.",
    "pt": "Olá, tudo bem? Sim, obrigado. Vou contar o que aconteceu ontem.",
    "en": "Hello, how are you? Fine, thanks. Let me tell you what happened yesterday.",
}

_model = None
_model_key = None


def _emit(obj: dict) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _eco_mode() -> None:
    """Windows 11: «modo eficiencia» (EcoQoS). El sistema prefiere los núcleos
    de bajo consumo y baja la frecuencia: más lento, pero casi no calienta."""
    if os.name != "nt":
        return
    try:
        import ctypes

        class _State(ctypes.Structure):
            _fields_ = [("Version", ctypes.c_ulong), ("ControlMask", ctypes.c_ulong),
                        ("StateMask", ctypes.c_ulong)]

        st = _State(1, 0x1, 0x1)   # PROCESS_POWER_THROTTLING_EXECUTION_SPEED
        k32 = ctypes.windll.kernel32
        k32.SetProcessInformation(k32.GetCurrentProcess(), 4, ctypes.byref(st), ctypes.sizeof(st))
    except Exception:
        pass


def _load(model: str, model_dir: str, threads: int):
    global _model, _model_key
    key = (model, model_dir, threads)
    if _model is not None and _model_key == key:
        return _model
    _model = None
    from faster_whisper import WhisperModel
    path = model_dir if model_dir and os.path.isfile(os.path.join(model_dir, "model.bin")) else model
    _model = WhisperModel(path, device="cpu", compute_type="int8",
                          cpu_threads=max(1, int(threads)), num_workers=1)
    _model_key = key
    return _model


def _audio(req: dict):
    if req.get("pcm"):
        import numpy as np
        with open(req["pcm"], "rb") as f:
            raw = f.read()
        if len(raw) % 2:
            raw = raw[:-1]
        return np.frombuffer(raw, dtype="<i2").astype("float32") / 32768.0
    return req["audio"]


def _transcribe(req: dict) -> dict:
    t0 = time.time()
    model = _load(req.get("model") or "base", req.get("model_dir") or "", req.get("threads") or 2)
    t_load = time.time() - t0
    lang = (req.get("language") or "").strip().lower()[:2] or None
    beam = max(1, int(req.get("beam") or 1))
    segments, info = model.transcribe(
        _audio(req),
        language=lang,
        task="transcribe",
        beam_size=beam,
        best_of=beam,
        # Menos reintentos con «temperatura»: cada reintento vuelve a decodificar
        # el trozo entero (picos de CPU) y casi nunca mejora el dictado.
        temperature=(0.0, 0.4, 0.8),
        # VAD: los silencios no se procesan (menos CPU y sin frases inventadas
        # en los tramos sin voz).
        vad_filter=True,
        vad_parameters={"min_silence_duration_ms": 500, "speech_pad_ms": 300},
        # Sin arrastrar el texto anterior: evita que repita frases en bucle.
        condition_on_previous_text=False,
        initial_prompt=_PROMPTS.get(lang or "", None) if req.get("punctuate", True) else None,
        without_timestamps=not req.get("timestamps"),
        no_speech_threshold=0.6,
    )
    total = float(getattr(info, "duration", 0) or 0)
    parts, segs, last = [], [], 0.0
    for s in segments:
        txt = (s.text or "").strip()
        if not txt:
            continue
        parts.append(txt)
        if req.get("timestamps"):
            segs.append({"start": round(s.start, 2), "end": round(s.end, 2), "text": txt})
        if total > 30 and time.time() - last > 1.0:
            last = time.time()
            _emit({"type": "progress", "id": req.get("id"), "done": round(s.end, 1), "total": round(total, 1)})
    return {
        "type": "result", "id": req.get("id"),
        "text": " ".join(parts).strip(),
        "segments": segs,
        "language": getattr(info, "language", lang) or lang or "",
        "duration": round(total, 2),
        "speech": round(float(getattr(info, "duration_after_vad", total) or total), 2),
        "seconds": round(time.time() - t0, 2),
        "load_seconds": round(t_load, 2),
    }


def main() -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8")   # type: ignore[attr-defined]
        sys.stdin.reconfigure(encoding="utf-8")    # type: ignore[attr-defined]
    except Exception:
        pass
    if os.name != "nt":
        try:
            os.nice(10)
        except Exception:
            pass
    if os.environ.get("RUFFS_STT_ECO") == "1":
        _eco_mode()
    _emit({"type": "ready", "pid": os.getpid()})
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except ValueError:
            continue
        op = req.get("op")
        if op == "quit":
            break
        if op == "ping":
            _emit({"type": "pong", "id": req.get("id")})
            continue
        if op == "load":
            try:
                _load(req.get("model") or "base", req.get("model_dir") or "", req.get("threads") or 2)
                _emit({"type": "loaded", "id": req.get("id")})
            except Exception as e:  # noqa: BLE001
                _emit({"type": "error", "id": req.get("id"), "error": f"{type(e).__name__}: {e}"[:500]})
            continue
        if op == "transcribe":
            try:
                _emit(_transcribe(req))
            except Exception as e:  # noqa: BLE001
                _emit({"type": "error", "id": req.get("id"), "error": f"{type(e).__name__}: {e}"[:500]})


if __name__ == "__main__":
    main()
