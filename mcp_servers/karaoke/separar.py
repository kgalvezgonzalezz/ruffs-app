"""
separar.py - RUFFS karaoke: aislar la voz de una canción (MP3 u otro formato) en la CPU.

Modelos Mel-Band RoFormer en ONNX, sin torch ni FFmpeg: PyAV lee el audio y la
transformada de Fourier va en numpy. La canción se procesa en trozos con traslape y
fundido. El instrumental es la canción menos la voz, así no se pierde nada de la música.
"""

from __future__ import annotations

from pathlib import Path
from typing import Callable, Optional

import numpy as np

SR = 44100
N, SALTO = 2048, 441
VENTANA = (0.5 - 0.5 * np.cos(2 * np.pi * np.arange(N) / N)).astype(np.float32)


# ── audio ────────────────────────────────────────────────────────────────────

def leer(ruta: str, sr: int = SR, canales: int = 2, limite_s: float = 0) -> tuple[np.ndarray, dict]:
    """(float32 canales x N, etiquetas) de cualquier audio o video."""
    import av

    partes = []
    with av.open(str(ruta), metadata_errors="replace") as c:
        if not c.streams.audio:
            raise ValueError("El archivo no tiene audio.")
        s = c.streams.audio[0]
        meta = {k.lower(): v for k, v in {**dict(s.metadata), **dict(c.metadata)}.items()}
        r = av.AudioResampler(format="fltp", layout="stereo" if canales == 2 else "mono", rate=sr)
        n = 0
        try:
            for f in c.decode(s):
                f.pts = None
                for q in r.resample(f):
                    a = q.to_ndarray()
                    partes.append(a)
                    n += a.shape[1]
                if limite_s and n > limite_s * sr:
                    raise ValueError("La canción dura más de %d minutos." % (limite_s // 60))
        except av.error.InvalidDataError:                  # cola dañada de un MP3: se usa lo leído
            if not partes:
                raise ValueError("No se pudo leer el audio: el archivo está dañado.")
        partes += [q.to_ndarray() for q in r.resample(None)]
    if not partes:
        raise ValueError("El archivo no tiene audio.")
    return np.concatenate(partes, 1).astype(np.float32), meta


def guardar(ruta: str, x: np.ndarray, sr: int = SR, meta: Optional[dict] = None) -> None:
    """WAV/FLAC (sin pérdida) o MP3 320k / M4A según la extensión."""
    import av

    ext = Path(ruta).suffix.lower().lstrip(".")
    codec, fmt = {"flac": ("flac", "s16"), "mp3": ("libmp3lame", "fltp"), "m4a": ("aac", "fltp"),
                  "wav": ("pcm_s16le", "s16")}[ext]
    x = np.clip(x, -1, 1)
    with av.open(str(ruta), "w", format={"m4a": "mp4"}.get(ext, ext)) as c:
        for k, v in (meta or {}).items():
            c.metadata[k] = v
        s = c.add_stream(codec, rate=sr, layout="stereo" if x.shape[0] == 2 else "mono")
        if ext in ("mp3", "m4a"):
            s.bit_rate = 320_000 if ext == "mp3" else 256_000
        paso = 1152 if ext == "mp3" else 1024 if ext == "m4a" else 4096
        for i in range(0, x.shape[1], paso):
            q = x[:, i:i + paso]
            if fmt == "s16":
                a = av.AudioFrame.from_ndarray(np.ascontiguousarray((q.T * 32767).round().astype(np.int16).reshape(1, -1)),
                                               format="s16", layout="stereo" if x.shape[0] == 2 else "mono")
            else:
                a = av.AudioFrame.from_ndarray(np.ascontiguousarray(q), format="fltp",
                                               layout="stereo" if x.shape[0] == 2 else "mono")
            a.sample_rate, a.pts = sr, i
            c.mux(s.encode(a))
        c.mux(s.encode(None))


def remuestrear(x: np.ndarray, sr0: int, sr1: int) -> np.ndarray:
    """Mono float32 a otra frecuencia."""
    import av

    x = x.mean(0, keepdims=True) if x.ndim == 2 else x[None]
    r = av.AudioResampler(format="fltp", layout="mono", rate=sr1)
    out = []
    for i in range(0, x.shape[1], sr0):
        f = av.AudioFrame.from_ndarray(np.ascontiguousarray(x[:, i:i + sr0].astype(np.float32)), format="fltp", layout="mono")
        f.sample_rate, f.pts = sr0, None
        out += [q.to_ndarray()[0] for q in r.resample(f)]
    out += [q.to_ndarray()[0] for q in r.resample(None)]
    return np.concatenate(out)


# ── Fourier ──────────────────────────────────────────────────────────────────

def stft(x: np.ndarray) -> np.ndarray:
    """2xN -> 2x1025xT complejo (centrada, con reflejo en los bordes)."""
    x = np.pad(x, ((0, 0), (N // 2, N // 2)), mode="reflect")
    t = 1 + (x.shape[1] - N) // SALTO
    m = np.lib.stride_tricks.sliding_window_view(x, N, axis=1)[:, ::SALTO][:, :t]
    return np.fft.rfft(m * VENTANA, axis=-1).transpose(0, 2, 1).astype(np.complex64)


def istft(X: np.ndarray, largo: int) -> np.ndarray:
    f = np.fft.irfft(X.transpose(0, 2, 1), n=N, axis=-1).astype(np.float32) * VENTANA
    t = f.shape[1]
    y = np.zeros((X.shape[0], N + SALTO * (t - 1)), np.float32)
    w = np.zeros(y.shape[1], np.float32)
    for k in range(t):
        a = k * SALTO
        y[:, a:a + N] += f[:, k]
        w[a:a + N] += VENTANA ** 2
    return (y / np.maximum(w, 1e-8))[:, N // 2:N // 2 + largo]


# ── separador ────────────────────────────────────────────────────────────────

class Separador:
    """clave: «voz_maxima» (mejor) o «voz_rapida» (la mitad del tiempo; además separa los coros)."""

    def __init__(self, clave: str, archivo: str, hilos: int = 4):
        import onnxruntime as ort

        o = ort.SessionOptions()
        o.intra_op_num_threads = hilos
        o.log_severity_level = 3
        self.clave = clave
        self.marcos = 801 if clave == "voz_maxima" else 1100
        self.largo = (self.marcos - 1) * SALTO
        self.s = ort.InferenceSession(str(archivo), o, providers=["CPUExecutionProvider"])
        self.entrada = self.s.get_inputs()[0].name

    def trozo(self, x: np.ndarray) -> np.ndarray:
        """2xlargo -> pistas x 2 x largo: la voz y, en «voz_rapida», también los coros."""
        X = stft(x)
        if self.clave == "voz_maxima":
            e = np.stack([X[0].real, X[0].imag, X[1].real, X[1].imag])[None].astype(np.float32)
            o = self.s.run(None, {self.entrada: e})[0][0]
            return istft(np.stack([o[0] + 1j * o[1], o[2] + 1j * o[3]]), x.shape[1])[None]
        q = X.transpose(1, 0, 2).reshape(2050, self.marcos)
        m = self.s.run(None, {self.entrada: np.stack([q.real, q.imag], -1)[None].astype(np.float32)})[0]
        voz = q * (m[0, ..., 0] + 1j * m[0, ..., 1])
        coros = voz * (m[1, ..., 0] + 1j * m[1, ..., 1])
        return np.stack([istft(v.reshape(1025, 2, self.marcos).transpose(1, 0, 2), x.shape[1]) for v in (voz, coros)])

    def voz(self, x: np.ndarray, traslape: float = 0.5, avance: Optional[Callable[[float], None]] = None,
            cancelar: Optional[Callable[[], bool]] = None) -> np.ndarray:
        """Pistas de voz de la canción entera: pistas x 2 x N."""
        n, L = x.shape[1], self.largo
        paso = int(L * (1 - traslape))
        r = L - paso                                            # con reflejo a los lados todo punto tiene contexto
        y = np.pad(x, ((0, 0), (r, L)), mode="reflect" if n > max(r, L) else "constant")
        fundido = max(SR // 2, min(r, L // 4))
        w = np.ones(L, np.float32)
        w[:fundido] = np.linspace(0, 1, fundido + 1, dtype=np.float32)[1:]
        w[-fundido:] = w[:fundido][::-1]
        out = peso = None
        puntos = list(range(0, r + n, paso))
        for k, a in enumerate(puntos):
            q = y[:, a:a + L]
            if q.shape[1] < L:
                q = np.pad(q, ((0, 0), (0, L - q.shape[1])))
            if np.abs(q).max() < 1e-4:                          # silencio digital: no hay nada que separar
                v = np.zeros((2 if self.clave == "voz_rapida" else 1, 2, L), np.float32)
            else:
                v = self.trozo(q)
            if out is None:
                out = np.zeros((v.shape[0], 2, y.shape[1] + L), np.float32)
                peso = np.zeros(y.shape[1] + L, np.float32)
            out[:, :, a:a + L] += v * w
            peso[a:a + L] += w
            if avance:
                avance((k + 1) / len(puntos))
            if cancelar and cancelar():
                raise InterruptedError("cancelado")
        return (out / np.maximum(peso, 1e-6))[:, :, r:r + n]
