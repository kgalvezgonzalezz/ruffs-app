"""
transcribir.py - RUFFS tablaturas: de una canción a las notas de cada instrumento, en la CPU y sin torch.

1. HT-Demucs de 6 pistas separa batería, bajo, otros, voz, guitarra y piano.
2. Una red por familia (Kong et al. para piano; la misma arquitectura reentrenada por Riley et al. para guitarra)
   da, cada 10 ms y para cada una de 88 notas, cuándo empieza, cuándo termina y si suena.
"""

from __future__ import annotations

from typing import Callable, Optional

import numpy as np

SR = 44100
SR_NOTAS = 16000
PISTAS = ("bateria", "bajo", "otros", "voz", "guitarra", "piano")
TROZO = 343980                                             # 7,8 s: el largo fijo de HT-Demucs
SEG = SR_NOTAS * 10
GRAVE = 21                                                 # MIDI de la primera de las 88 notas


def sesion(archivo: str, hilos: int):
    import onnxruntime as ort

    o = ort.SessionOptions()
    o.intra_op_num_threads = hilos
    o.log_severity_level = 3
    return ort.InferenceSession(str(archivo), o, providers=["CPUExecutionProvider"])


def separar(x: np.ndarray, archivo: str, hilos: int = 4, avance: Optional[Callable[[float], None]] = None,
            cancelar: Optional[Callable[[], bool]] = None, traslape: float = 0.25) -> dict[str, np.ndarray]:
    """2xN a 44,1 kHz -> {pista: 2xN}. El volumen se normaliza como al entrenar el modelo."""
    s = sesion(archivo, hilos)
    n = x.shape[1]
    ref = x.mean(0)
    med, esc = float(ref.mean()), float(ref.std()) + 1e-8
    y = (x - med) / esc
    paso = int(TROZO * (1 - traslape))
    w = np.minimum(np.arange(1, TROZO + 1), np.arange(TROZO, 0, -1)).astype(np.float32)
    w /= w.max()
    out, peso = np.zeros((6, 2, n), np.float32), np.zeros(n, np.float32)
    puntos = list(range(0, max(1, n - (TROZO - paso)), paso))
    for k, a in enumerate(puntos):
        if cancelar and cancelar():
            raise InterruptedError("cancelado")
        q = y[:, a:a + TROZO]
        m = q.shape[1]
        if m < TROZO:
            q = np.pad(q, ((0, 0), (0, TROZO - m)))
        o = s.run(None, {"mix": q[None].astype(np.float32)})[0][0]
        out[:, :, a:a + m] += o[:, :, :m] * w[:m]
        peso[a:a + m] += w[:m]
        if avance:
            avance((k + 1) / len(puntos))
    out = out / np.maximum(peso, 1e-8) * esc
    return dict(zip(PISTAS, out))


def activaciones(x16: np.ndarray, archivo: str, hilos: int = 4, avance: Optional[Callable[[float], None]] = None,
                 cancelar: Optional[Callable[[], bool]] = None) -> dict[str, np.ndarray]:
    """Mono a 16 kHz -> inicio, fin, suena, fuerza: cada una cuadros (10 ms) x 88. Ventanas de 10 s a medio paso;
    de cada una se usa el centro, donde la red tiene contexto a ambos lados."""
    s = sesion(archivo, hilos)
    n = x16.size
    total = n // 160 + 1
    x = np.concatenate([x16, np.zeros(SEG + -n % (SEG // 2), np.float32)])
    out = [np.zeros((x.size // 160 + 1, 88), np.float32) for _ in range(4)]
    puntos = list(range(0, max(1, n), SEG // 2))
    for k, a in enumerate(puntos):
        if cancelar and cancelar():
            raise InterruptedError("cancelado")
        r = s.run(None, {"waveform": x[None, a:a + SEG].astype(np.float32)})
        i = 0 if a == 0 else 250
        for d, q in zip(out, r):
            d[a // 160 + i:a // 160 + 1000] = q[0, i:1000]
        if avance:
            avance((k + 1) / len(puntos))
    return dict(zip(("inicio", "fin", "suena", "fuerza"), (d[:total] for d in out)))


def _picos(x: np.ndarray, umbral: float, v: int) -> tuple[np.ndarray, np.ndarray]:
    """Máximos locales que suben y bajan sin rebotes ``v`` cuadros a cada lado, y su corrimiento exacto (-0,5..0,5)."""
    d = np.diff(x, axis=0)
    ok = np.zeros(x.shape, bool)
    n = x.shape[0]
    c = x[v:n - v] > umbral
    for i in range(v):
        c &= d[v - 1 - i:n - v - 1 - i] >= 0
        c &= d[v + i:n - v + i] <= 0
    ok[v:n - v] = c
    a, b = np.zeros_like(x), np.zeros_like(x)
    a[1:], b[:-1] = x[:-1], x[1:]
    den = np.maximum(x - np.minimum(a, b), 1e-6)
    return ok, np.clip((b - a) / den / 2, -0.5, 0.5)


def notas(act: dict[str, np.ndarray], umbral: float = 0.3, suena: float = 0.1, umbral_fin: float = 0.3,
          minimo: float = 0.03) -> list[dict]:
    """Activaciones -> [{ini, fin, midi, fuerza, seguro}] en orden (posproceso de Kong et al., 2020)."""
    on, corr = _picos(act["inicio"], umbral, 2)
    off, corr2 = _picos(act["fin"], umbral_fin, 4)
    F, out, T = act["suena"], [], on.shape[0]
    for p in range(88):
        ini = np.flatnonzero(on[:, p])
        if not ini.size:
            continue
        calla = np.flatnonzero(F[:, p] < suena)
        fines = np.flatnonzero(off[:, p])
        for j, i in enumerate(ini):
            sig = ini[j + 1] if j + 1 < ini.size else T
            k = calla[np.searchsorted(calla, i + 2)] if calla.size and calla[-1] >= i + 2 else T - 1
            f = np.searchsorted(fines, i + 2)
            fin = float(k)
            if f < fines.size and fines[f] <= k + 3:       # el fin que dice la red, si llega antes del silencio
                fin = fines[f] + float(corr2[fines[f], p])
            fin = min(fin, sig, i + 2000)
            t0 = (i + float(corr[i, p])) / 100
            if fin / 100 - t0 >= minimo:
                out.append({"ini": round(max(0.0, t0), 4), "fin": round(fin / 100, 4), "midi": p + GRAVE,
                            "fuerza": round(float(act["fuerza"][i, p]), 3), "seguro": round(float(act["inicio"][i, p]), 3)})
    return sorted(out, key=lambda q: (q["ini"], q["midi"]))


# ── segundo voto: Basic Pitch ────────────────────────────────────────────────

def notas_bp(x22: np.ndarray, archivo: str, hilos: int = 4, umbral: float = 0.4, minimo: int = 11) -> list[dict]:
    """Notas según Basic Pitch (Spotify): más torpe que los especialistas, pero se equivoca en cosas distintas."""
    s = sesion(archivo, hilos)
    largo, borde = 43844, 15                               # 2 s; de cada ventana sobran 15 cuadros por lado
    paso = largo - 2 * borde * 256
    x = np.concatenate([np.zeros(borde * 256, np.float32), x22])
    N, O = [], []
    for a in range(0, x.size, paso * 8):
        v = [x[b:b + largo] for b in range(a, min(x.size, a + paso * 8), paso)]
        v = np.stack([np.pad(q, (0, largo - q.size)) for q in v])[..., None].astype(np.float32)
        n, o = s.run(["StatefulPartitionedCall:1", "StatefulPartitionedCall:2"], {s.get_inputs()[0].name: v})
        N.append(n[:, borde:-borde].reshape(-1, 88))
        O.append(o[:, borde:-borde].reshape(-1, 88))
    k = x22.size // 256
    n, o = np.concatenate(N)[:k], np.concatenate(O)[:k]
    if len(n) < 20:
        return []
    dif = np.zeros_like(n)
    dif[2:] = np.maximum(0, np.minimum(n[2:] - n[1:-1], n[2:] - n[:-2]))
    o = np.maximum(o, o.max() * dif / (dif.max() + 1e-9))
    pico = np.zeros(o.shape, bool)
    pico[1:-1] = (o[1:-1] > o[:-2]) & (o[1:-1] > o[2:]) & (o[1:-1] >= umbral)
    resto, T = n.copy(), len(n)

    def seg(f: int) -> float:                              # las ventanas avanzan un poco menos que los cuadros que dejan
        return (f * 256 - (f // 142) * (142 * 256 - paso)) / 22050
    out = []
    for a, f in sorted(zip(*np.nonzero(pico)), reverse=True):
        i, mudo = a + 1, 0
        while i < T - 1 and mudo < 11:
            mudo = mudo + 1 if resto[i, f] < 0.3 else 0
            i += 1
        i -= mudo
        if i - a <= minimo:
            continue
        resto[a:i, max(0, f - 1):f + 2] = 0
        out.append({"ini": seg(int(a)), "fin": seg(int(i)), "midi": int(f) + GRAVE})
    return out


def votar(notas_: list[dict], votos: list[list[dict]], umbral: float, peso: float = 0.15) -> list[dict]:
    """Suma a la seguridad de cada nota el apoyo del segundo modelo y deja las que pasan el umbral."""
    por: dict[int, list[float]] = {}
    for v in votos:
        for q in v:
            por.setdefault(q["midi"], []).append(q["ini"])
    por = {m: np.array(sorted(t)) for m, t in por.items()}
    out = []
    for q in notas_:
        t = por.get(q["midi"])
        apoyo = t is not None and np.abs(t - q["ini"]).min() < 0.06
        s = q["seguro"] + (peso if apoyo else 0)
        if s >= umbral:
            out.append(dict(q, seguro=round(s, 3), duda=bool(s < umbral + 0.12 and not apoyo)))
    return out


# ── varias guitarras ─────────────────────────────────────────────────────────

def paneo(notas_: list[dict], y: np.ndarray, sr: int = SR) -> np.ndarray:
    """De qué lado suena cada nota: -1 izquierda, 0 centro, 1 derecha. Mide la energía de sus armónicos en cada canal."""
    n = 8192
    w = np.hanning(n).astype(np.float32)
    out = np.zeros(len(notas_), np.float32)
    for i, q in enumerate(notas_):
        a = int((q["ini"] + 0.015) * sr)
        z = y[:, a:a + n]
        if z.shape[1] < n:
            z = np.pad(z, ((0, 0), (0, n - z.shape[1])))
        X = np.abs(np.fft.rfft(z * w, axis=1)) ** 2
        f = 440 * 2 ** ((q["midi"] - 69) / 12)
        e = np.zeros(2)
        for h in range(1, 6):
            b = int(round(f * h * n / sr))
            if b + 2 < X.shape[1]:
                e += X[:, b - 1:b + 2].sum(1)
        out[i] = (e[1] - e[0]) / (e.sum() + 1e-9)
    return out


def partir_guitarras(notas_: list[dict], y: np.ndarray) -> list[tuple[str, list[dict]]]:
    """Cuando la mezcla pone una guitarra a cada lado, las separa. Lo que suena al centro va a las dos si es poco (ambas lo
    tocan) o es una tercera guitarra si es mucho. Si todo viene del mismo lugar no se puede saber: queda una parte."""
    if len(notas_) < 40:
        return [("Guitarra", notas_)]
    p = paneo(notas_, y)
    izq, der = p < -0.38, p > 0.38
    cen = ~izq & ~der
    n = len(notas_)

    def saca(m) -> list[dict]:
        return [dict(q) for q, v in zip(notas_, m) if v]
    if min(izq.sum(), der.sum()) >= 0.15 * n:
        if cen.sum() >= 0.30 * n:
            return [("Guitarra central", saca(cen)), ("Guitarra izquierda", saca(izq)), ("Guitarra derecha", saca(der))]
        return [("Guitarra izquierda", saca(izq | cen)), ("Guitarra derecha", saca(der | cen))]
    lado, otro, nom = (izq, ~izq, "izquierda") if izq.sum() > der.sum() else (der, ~der, "derecha")
    if lado.sum() >= 0.22 * n and otro.sum() >= 0.22 * n and cen.sum() >= 0.22 * n:
        return [("Guitarra central", saca(otro)), ("Guitarra " + nom, saca(lado))]
    return [("Guitarra", notas_)]
