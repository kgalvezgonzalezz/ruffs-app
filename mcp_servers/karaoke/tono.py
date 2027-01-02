"""
tono.py - RUFFS karaoke: subir o bajar el tono de la música sin cambiar su duración.

Un vocoder de fase estira la canción y luego se reproduce más rápido o más lento: queda del mismo largo, así la letra
sigue sincronizada. Cada parcial arrastra la fase de sus vecinos (Laroche y Dolson, 1999) y los dos canales giran
juntos: los acordes no tiemblan, los golpes no se ablandan y el estéreo no se mueve. Solo numpy y PyAV.
"""

from __future__ import annotations

import numpy as np

MAXIMO = 12                                                # una octava
N, SALTO = 4096, 1024


def validar(semitonos) -> int:
    """Semitonos enteros de -12 a 12. Con 0,5 el modelo casi seguro quiso decir «medio tono», que es 1."""
    s = float(semitonos or 0)
    if s != round(s):
        raise ValueError("semitonos va en números enteros: medio tono = 1, un tono = 2, un tono y medio = 3 (negativo para bajar).")
    if abs(s) > MAXIMO:
        raise ValueError("El tono se puede subir o bajar hasta %d semitonos (6 tonos) respecto al original." % MAXIMO)
    return int(s)


def nombre(semitonos: int) -> str:
    """1 -> «medio tono más alto»; -3 -> «1 tono y medio más bajo»; 0 -> «» """
    if not semitonos:
        return ""
    n, medio = divmod(abs(semitonos), 2)
    t = ("%d tono%s" % (n, "s" if n > 1 else "") + (" y medio" if medio else "")) if n else "medio tono"
    return t + (" más alto" if semitonos > 0 else " más bajo")


def cambiar(x: np.ndarray, semitonos: int, sr: int = 44100, cancelar=None) -> np.ndarray:
    """``x``: float32 2xN. Devuelve lo mismo, con el mismo largo, ``semitonos`` más arriba o más abajo."""
    if not semitonos or not x.shape[1]:
        return x
    n, nueva = x.shape[1], round(sr * 2 ** (semitonos / 12))
    y = _a_velocidad(_estirar(x, nueva / sr, cancelar, sr // 4), nueva, sr)
    y = y[:, :n] if y.shape[1] >= n else np.pad(y, ((0, 0), (0, n - y.shape[1])))
    return _limitar(y, float(np.abs(x).max()))


def estirar(x: np.ndarray, r: float, cancelar=None) -> np.ndarray:
    """Más lenta (r > 1) o más rápida sin cambiar el tono: 1,25 = un 25 % más larga."""
    return _limitar(_estirar(x, r, cancelar, 0), float(np.abs(x).max()))


def _estirar(x: np.ndarray, r: float, cancelar, extra: int) -> np.ndarray:
    n = x.shape[1]
    w = np.sqrt(0.5 - 0.5 * np.cos(2 * np.pi * np.arange(N) / N)).astype(np.float32)
    z = np.pad(x, ((0, 0), (2 * N, 3 * N)))
    cuadros = int(np.ceil(n * r / SALTO)) + 5
    y = np.zeros((2, cuadros * SALTO + N), np.float32)
    k = np.arange(N // 2 + 1)
    om = 2 * np.pi * k / N
    giro, antes = np.zeros(k.size), 0
    for j in range(cuadros):
        if cancelar and j % 256 == 0 and cancelar():
            raise InterruptedError("cancelado")
        a = 2 * N - N // 2 + round(j * SALTO / r)
        q = z[:, a:a + N]
        if q.shape[1] < N:
            break
        X = np.fft.rfft(q * w, axis=1)
        if j:
            P = np.fft.rfft(z[:, a - SALTO:a - SALTO + N] * w, axis=1)      # el mismo sonido, un salto antes
            suma = np.abs(X[0] + X[1]) >= np.abs(X[0] - X[1])                # lo que va en contrafase usa la resta
            d = np.angle(np.where(suma, X[0] + X[1], X[0] - X[1])) - np.angle(np.where(suma, P[0] + P[1], P[0] - P[1])) - om * SALTO
            frec = om + (d - 2 * np.pi * np.round(d / (2 * np.pi))) / SALTO
            m = np.abs(X[0]) + np.abs(X[1])
            c = m[2:-2]
            picos = np.flatnonzero((c >= m[1:-3]) & (c > m[3:-1]) & (c > m[:-4]) & (c > m[4:])) + 2
            if picos.size:
                g = giro[picos] + frec[picos] * (SALTO - (a - antes))
                giro = g[np.searchsorted((picos[1:] + picos[:-1] + 1) // 2, k, side="right")]
        antes = a
        y[:, j * SALTO:j * SALTO + N] += np.fft.irfft(X * np.exp(1j * giro), axis=1).astype(np.float32) * w
    return y[:, N // 2:N // 2 + int(n * r) + extra] / 2    # /2: suma de las ventanas (Hann, 75 %)


def _limitar(y: np.ndarray, tope: float) -> np.ndarray:
    """Al mover las fases aparecen picos sueltos más altos que los de la canción. Se atenúan solo esos instantes (unos
    40 ms, con entrada y salida suaves): bajar la canción entera para que quepan le quitaría hasta 5 dB."""
    B, R = 64, 7                                           # bloques de 1,5 ms; se mira y se suaviza 7 a cada lado
    a = np.abs(y).max(0)
    if a.max() <= tope:
        return y
    a = np.pad(a, (0, -a.size % B)).reshape(-1, B).max(1)
    g = np.pad(np.minimum(1, tope / np.maximum(a, 1e-9)), R + 1, constant_values=1)
    g = np.lib.stride_tricks.sliding_window_view(np.pad(g, R + 1, mode="edge"), 2 * R + 3).min(1)
    v = np.hanning(2 * R + 3)
    g = np.convolve(np.pad(g, R + 1, mode="edge"), v / v.sum(), "valid")[R + 1:-R - 1]
    return y * np.interp(np.arange(y.shape[1]), np.arange(g.size) * B + B / 2, g).astype(np.float32)


def _a_velocidad(x: np.ndarray, de: int, a: int) -> np.ndarray:
    """Remuestrea 2xN: tomar ``x`` como si estuviera a ``de`` Hz es lo que cambia el tono y devuelve el largo."""
    import av

    r = av.AudioResampler(format="fltp", layout="stereo", rate=a)
    out = []
    for i in range(0, x.shape[1], de):
        f = av.AudioFrame.from_ndarray(np.ascontiguousarray(x[:, i:i + de]), format="fltp", layout="stereo")
        f.sample_rate, f.pts = de, None
        out += [q.to_ndarray() for q in r.resample(f)]
    out += [q.to_ndarray() for q in r.resample(None)]
    return np.concatenate(out, 1).astype(np.float32)
