"""
compas.py - RUFFS tablaturas: dónde cae cada pulso y cada compás (Beat This!, Foscarin et al., 2024), sin torch.
"""

from __future__ import annotations

from functools import lru_cache

import numpy as np

SR, N, SALTO, MELS = 22050, 1024, 441, 128                 # 50 cuadros por segundo


@lru_cache(maxsize=1)
def _filtros() -> np.ndarray:
    """Banco mel «slaney» de 30 a 11000 Hz, sin normalizar."""
    def a_mel(f):
        f = np.asarray(f, np.float64)
        return np.where(f < 1000, f * 3 / 200, 15 + np.log(np.maximum(f, 1e-9) / 1000) / (np.log(6.4) / 27))

    def a_hz(m):
        return np.where(m < 15, m * 200 / 3, 1000 * np.exp((m - 15) * np.log(6.4) / 27))
    p = a_hz(np.linspace(a_mel(30.0), a_mel(11000.0), MELS + 2))
    f = np.linspace(0, SR // 2, N // 2 + 1)[:, None]
    d = np.diff(p)
    return np.maximum(0, np.minimum((f - p[:-2]) / d[:-1], (p[2:] - f) / d[1:])).astype(np.float32)


def espectro(x: np.ndarray) -> np.ndarray:
    x = np.pad(x, N // 2, mode="reflect")
    w = (0.5 - 0.5 * np.cos(2 * np.pi * np.arange(N) / N)).astype(np.float32)
    out = []
    m = np.lib.stride_tricks.sliding_window_view(x, N)[::SALTO]
    for i in range(0, len(m), 4000):
        out.append(np.abs(np.fft.rfft(m[i:i + 4000] * w, axis=1)).astype(np.float32) / np.sqrt(N) @ _filtros())
    return np.log1p(1000 * np.concatenate(out))


def pulsos(x22: np.ndarray, archivo: str, hilos: int = 4) -> tuple[list[float], list[float]]:
    """Mono a 22,05 kHz -> (pulsos, comienzos de compás) en segundos."""
    from mcp_servers.tablaturas.transcribir import sesion

    s = sesion(archivo, hilos)
    S = espectro(x22)
    n, L, B = len(S), 1500, 6
    A, D = np.full(n, -1000.0), np.full(n, -1000.0)
    a = -B
    while a < n - B:
        q = S[max(0, a):a + L]
        izq = max(0, -a)
        q = np.pad(q, ((izq, max(0, L - izq - len(q))), (0, 0)))
        b, d = (v[0].reshape(-1) for v in s.run(None, {"spect": q[None].astype(np.float32)}))
        i0, i1 = a + B, min(n, a + L - B)
        A[i0:i1], D[i0:i1] = b[B:B + i1 - i0], d[B:B + i1 - i0]
        a += L - 2 * B

    def picos(v: np.ndarray) -> np.ndarray:
        m = np.lib.stride_tricks.sliding_window_view(np.pad(v, 3, constant_values=-1e9), 7).max(1)
        k = np.flatnonzero((v == m) & (v > 0))
        return k[np.insert(np.diff(k) > 1, 0, True)] if k.size else k
    b, d = picos(A) / 50.0, picos(D) / 50.0
    if b.size:
        d = np.unique(b[np.abs(b[None] - d[:, None]).argmin(1)]) if d.size else d
    return [round(float(v), 3) for v in b], [round(float(v), 3) for v in d]


def regular(pulso: list[float], compas: list[float], duracion: float) -> tuple[list[float], float]:
    """Compases sin huecos y el tempo. Si no se reconocieron, cada 4 pulsos."""
    bpm = 60 / float(np.median(np.diff(pulso))) if len(pulso) > 4 else 0.0
    if len(compas) < 3:
        compas = pulso[::4]
    if len(compas) < 2:
        return [], round(bpm, 1)
    m = float(np.median(np.diff(compas)))
    out = [compas[0]]
    for c in compas[1:]:
        h = c - out[-1]
        if h < 0.6 * m:
            continue
        for _ in range(int(round(h / m)) - 1):
            out.append(out[-1] + h / round(h / m))
        out.append(c)
    while out[0] - m > -0.05:
        out.insert(0, max(0.0, out[0] - m))
    while out[-1] + m < duracion:
        out.append(out[-1] + m)
    return [round(v, 3) for v in out], round(bpm, 1)
