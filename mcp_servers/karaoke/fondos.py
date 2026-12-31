"""
fondos.py - RUFFS karaoke: fondos animados hechos con código (sin imágenes de terceros).

Cada fondo entrega un cuadro pequeño en coma flotante (480x270) para un instante t y
una energía e (0..1, el pulso de la música). Se amplía al tamaño del video con un
tramado fino que evita las franjas de los degradados. Las estrellas, burbujas y luces
se suman a resolución completa.

Todos son oscuros o llevan un velo detrás del texto: la letra manda (video.py revisa el
contraste). Con ``fondo="ruta de una imagen"`` se usa esa foto, desenfocada y con un
movimiento lento.
"""

from __future__ import annotations

import math
import zlib
from typing import Callable

import numpy as np
from PIL import Image, ImageFilter, ImageOps

BW, BH = 480, 270

# nombre -> (descripción, color de lo cantado para cada voz)
TEMAS: dict[str, dict] = {
    "aurora": {"desc": "aurora boreal sobre montañas", "voces": ("#4DFFC3", "#FF9BE8", "#FFE066", "#7FD4FF")},
    "atardecer": {"desc": "sol cayendo sobre el mar", "voces": ("#FFD94A", "#6FF2FF", "#FFA6D8", "#B8FF7A")},
    "oceano": {"desc": "bajo el mar, con rayos de luz y burbujas", "voces": ("#5CF0FF", "#FFD25E", "#FF9FC2", "#A9FF9B")},
    "neon": {"desc": "ciudad retro de neón con horizonte de rejilla", "voces": ("#FF7DE3", "#4DF3FF", "#FFE45C", "#9DFF8A")},
    "galaxia": {"desc": "nebulosa y estrellas", "voces": ("#FFCB5C", "#7CE7FF", "#FF9DE1", "#A8FFB0")},
    "luces": {"desc": "luces cálidas desenfocadas, íntimo", "voces": ("#FFD166", "#8FE8FF", "#FFA9C6", "#B9FF9E")},
}


def semilla(texto: str) -> int:
    return zlib.crc32((texto or "ruffs").encode("utf-8")) & 0x7FFFFFFF


def elegir(texto: str, energia: float) -> str:
    """Fondo «auto»: según lo movida que es la canción y, dentro de eso, fijo para cada título."""
    grupo = ("neon", "galaxia", "atardecer") if energia > 0.55 else ("aurora", "oceano", "luces", "atardecer")
    return grupo[semilla(texto) % len(grupo)]


def _hex(c: str) -> np.ndarray:
    c = c.lstrip("#")
    return np.array([int(c[i:i + 2], 16) for i in (0, 2, 4)], np.float32)


def _ruido(rng: np.random.Generator, h: int, w: int, suavidad: float) -> np.ndarray:
    """Ruido suave que se repite sin costura (0..1)."""
    f = np.fft.rfft2(rng.standard_normal((h, w)))
    ky = np.fft.fftfreq(h)[:, None] * h
    kx = np.fft.rfftfreq(w)[None] * w
    k = np.sqrt((ky * w / h) ** 2 + kx ** 2)
    k[0, 0] = 1
    n = np.fft.irfft2(f * k ** -suavidad, s=(h, w))
    n -= n.min()
    return (n / n.max()).astype(np.float32)


def _degradado(paradas: list[tuple[float, str]]) -> np.ndarray:
    ys = np.linspace(0, 1, BH)
    cs = np.stack([_hex(c) for _, c in paradas])
    xs = [p for p, _ in paradas]
    g = np.stack([np.interp(ys, xs, cs[:, i]) for i in range(3)], 1).astype(np.float32)
    return np.repeat(g[:, None], BW, 1)


def _desplaza(tex: np.ndarray, dx: float, dy: float = 0.0) -> np.ndarray:
    """Recorta BHxBW de una textura que se repite, con desplazamiento subpíxel horizontal."""
    H, W = tex.shape
    x0 = math.floor(dx)
    f = dx - x0
    y0 = math.floor(dy)
    g = dy - y0
    yy = (np.arange(BH + 1) + y0) % H
    xx = (np.arange(BW + 1) + x0) % W
    s = tex[yy][:, xx]
    s = s[:, :-1] * (1 - f) + s[:, 1:] * f
    return s[:-1] * (1 - g) + s[1:] * g


def _mirar(tex: np.ndarray, filas: np.ndarray, x: np.ndarray) -> np.ndarray:
    """Lee la textura (que se repite) en filas y columnas fraccionarias."""
    H, W = tex.shape
    f0, x0 = np.floor(filas).astype(int), np.floor(x).astype(int)
    g, f = (filas - f0)[:, None], x - x0
    a = tex[(f0 % H)[:, None], x0 % W] * (1 - f) + tex[(f0 % H)[:, None], (x0 + 1) % W] * f
    b = tex[((f0 + 1) % H)[:, None], x0 % W] * (1 - f) + tex[((f0 + 1) % H)[:, None], (x0 + 1) % W] * f
    return a * (1 - g) + b * g


class Particulas:
    """Puntos de luz que flotan o titilan, sumados a resolución completa."""

    def __init__(self, rng, n: int, W: int, H: int, radios, colores, vel=(0.0, 0.0), y=(0.0, 1.0),
                 fuerza=(0.3, 1.0), titila: float = 1.0, aro: bool = False):
        k = H / 1080
        self.W, self.H, self.vel, self.titila = W, H, (vel[0] * k, vel[1] * k), titila
        self.items = []
        for _ in range(n):
            r = max(1.2, rng.uniform(*radios) * k)
            self.items.append((rng.uniform(0, W), rng.uniform(y[0] * H, y[1] * H), r, rng.uniform(0, 6.283),
                               rng.uniform(0.5, 1.6), rng.uniform(*fuerza), colores[rng.integers(len(colores))],
                               rng.uniform(0.5, 1.5)))
        self.aro = aro
        self._sello: dict = {}
        for it in self.items:
            self._hacer(it[2], it[6])

    def _hacer(self, r: float, color: str) -> np.ndarray:
        clave = (round(r, 1), color)
        s = self._sello.get(clave)
        if s is None:
            m = int(math.ceil(r * (1.25 if self.aro else 3))) + 1
            yy, xx = np.mgrid[-m:m + 1, -m:m + 1].astype(np.float32)
            d = np.sqrt(xx * xx + yy * yy)
            if self.aro:                                    # disco translúcido con borde (burbuja / luz desenfocada)
                a = 0.55 * np.clip(r - d, 0, 1) + 0.45 * np.exp(-((d - r * 0.94) / max(1.0, r * 0.06)) ** 2)
            else:
                a = np.exp(-(d / r) ** 2 * 1.6)
            s = self._sello[clave] = a[..., None] * _hex(color)
        return s

    def sumar(self, img: np.ndarray, t: float, ganancia: float = 1.0) -> None:
        for x, y, r, fase, ritmo, fza, color, v in self.items:
            s = self._hacer(r, color)
            m = s.shape[0] // 2
            cx = int((x + self.vel[0] * v * t + (6 * math.sin(t * 0.5 * ritmo + fase) if self.vel[1] else 0)) % (self.W + 2 * m)) - m
            cy = y + self.vel[1] * v * t
            if self.vel[1]:
                cy = cy % (self.H + 2 * m) - m
            cy = int(cy)
            b = fza * ganancia * (1 - self.titila * (0.5 + 0.5 * math.sin(t * 1.7 * ritmo + fase)))
            if b < 0.02:
                continue
            y0, y1, x0, x1 = max(0, cy - m), min(self.H, cy + m + 1), max(0, cx - m), min(self.W, cx + m + 1)
            if y0 >= y1 or x0 >= x1:
                continue
            img[y0:y1, x0:x1] += b * s[y0 - cy + m:y1 - cy + m, x0 - cx + m:x1 - cx + m]


class Fondo:
    """fondo.cuadro(t, e) -> imagen HxWx3 uint8, ya con el velo que da lugar a la letra."""

    def __init__(self, tema: str, W: int, H: int, titulo: str = "", imagen: str = ""):
        self.W, self.H = W, H
        self.tema = tema if tema in TEMAS else "aurora"
        self.rng = np.random.default_rng(semilla(titulo + tema))
        self.capas: list[tuple[Particulas, Callable[[float], float]]] = []
        self.yy = np.linspace(0, 1, BH, dtype=np.float32)[:, None]
        self.xx = np.linspace(0, 1, BW, dtype=np.float32)[None]
        if imagen:
            self._ini_imagen(imagen)
            self._base = self._f_imagen
            velo = 0.62
        else:
            getattr(self, "_ini_" + self.tema)()
            self._base = getattr(self, "_f_" + self.tema)
            velo = {"atardecer": 0.42, "neon": 0.45, "luces": 0.50}.get(self.tema, 0.42)
        # velo: más oscuro donde va la letra (centro), se desvanece hacia arriba y abajo
        v = np.exp(-((self.yy - 0.58) / 0.29) ** 4) * (1 - 0.25 * np.abs(self.xx * 2 - 1) ** 3)
        self.velo = (1 - velo * v)[..., None].astype(np.float32)
        # y un tope de luz detrás de la letra: pase lo que pase con el fondo (o con una foto clara), el blanco se lee
        z = np.clip((0.44 - np.abs(self.yy - 0.58)) / 0.22, 0, 1)
        self.tope = 235 * (92 / 235) ** (z * z * (3 - 2 * z))
        r = self.rng.random((H, W, 1), dtype=np.float32) + self.rng.random((H, W, 1), dtype=np.float32)
        self.tramado = r - 0.5                               # triangular, ±1 nivel: evita franjas en los degradados

    def cuadro(self, t: float, e: float = 0.0, brillo: float = 1.0) -> np.ndarray:
        b = np.clip(self._base(t, e), 0, 330) * self.velo
        luz = b @ np.array([0.2126, 0.7152, 0.0722], np.float32) + 1e-3
        b *= (1 + (luz / self.tope) ** 2.2)[..., None] ** (-1 / 2.2) * brillo      # curva suave: no aplana ni deja bordes
        img = np.stack([np.asarray(Image.fromarray(b[..., i]).resize((self.W, self.H), Image.BILINEAR))
                        for i in range(3)], -1)
        for p, g in self.capas:
            p.sumar(img, t, g(e) * brillo)
        img += self.tramado
        return np.clip(img, 0, 255, out=img).astype(np.uint8)

    # ── aurora ──────────────────────────────────────────────────────────────
    def _ini_aurora(self):
        r = self.rng
        self.cielo = _degradado([(0, "#050818"), (0.55, "#0B1B3A"), (0.8, "#123A4A"), (1, "#07131F")])
        self.n1, self.n2 = _ruido(r, 16, 1024, 1.1), _ruido(r, 16, 1024, 1.3)
        cr = _ruido(r, 4, BW * 2, 1.25)
        x = np.arange(BW)
        self.monte = [((0.80 + 0.13 * cr[0, x] - 0.06), _hex("#0A1A26")), ((0.88 + 0.11 * cr[2, x] - 0.05), _hex("#040B12"))]
        self.capas = [(Particulas(r, 130, self.W, self.H, (1.3, 3.0), ("#FFFFFF", "#CFE8FF"), y=(0, 0.62)), lambda e: 220.0)]
        self.capas = [(p, (lambda e, g=g: 0.85)) for p, g in self.capas]

    def _f_aurora(self, t, e):
        img = self.cielo.copy()
        x = np.arange(BW, dtype=np.float32)
        for tex, col, col2, base, vel, fza in ((self.n1, "#1DFFA0", "#1E9BFF", 0.44, 5.0, 0.62),
                                               (self.n2, "#A04BFF", "#FF5FC8", 0.33, -3.6, 0.50)):
            i = (x * 0.9 + vel * t) % 1023
            i0 = i.astype(int) % 1023
            f = i - i0
            onda = tex[2, i0] * (1 - f) + tex[2, i0 + 1] * f
            borde = base + 0.20 * (onda - 0.5) + 0.03 * np.sin(x * 0.02 + t * 0.35)
            j = (x * 2.6 - vel * 2.2 * t) % 1023
            j0 = j.astype(int) % 1023
            f = j - j0
            rayo = 0.35 + 0.65 * (tex[7, j0] * (1 - f) + tex[7, j0 + 1] * f) ** 1.5 * 1.6
            d = borde[None] - self.yy
            forma = np.where(d > 0, np.exp(-d / 0.16), np.exp(-(d / 0.025) ** 2)) * rayo[None]
            mez = np.clip(d / 0.35, 0, 1)[..., None]
            img += forma[..., None] * (_hex(col) * (1 - mez) + _hex(col2) * mez) * fza * (0.85 + 0.35 * e)
        for alto, col in self.monte:
            m = np.clip((self.yy - alto[None]) * BH, 0, 1)[..., None]
            img = img * (1 - m) + col * m
        return img

    # ── atardecer ───────────────────────────────────────────────────────────
    def _ini_atardecer(self):
        r = self.rng
        self.cielo = _degradado([(0, "#2A1458"), (0.12, "#7A2A7D"), (0.24, "#E4526F"), (0.335, "#FF7F93"),
                                 (0.34, "#8E3A63"), (0.55, "#3D1D58"), (1, "#120A2A")])
        self.nube = _ruido(r, 256, 1024, 1.45)
        self.agua = _ruido(r, 256, 1024, 0.85)
        self.capas = [(Particulas(r, 45, self.W, self.H, (1.3, 2.4), ("#FFFFFF", "#FFE9D0"), y=(0, 0.14)), lambda e: 0.6)]

    def _f_atardecer(self, t, e):
        img = self.cielo.copy()
        hor, sx = 0.337, 0.5
        dx = (self.xx - sx) * BW / BH
        d = np.sqrt(dx ** 2 + (self.yy - 0.255) ** 2)
        cielo = np.clip((hor - self.yy) * BH, 0, 1)
        img += (np.exp(-(d / 0.36) ** 2) * cielo)[..., None] * np.array([120, 40, 40], np.float32) * (0.8 + 0.4 * e)
        sol = np.clip((0.128 + 0.004 * e - d) * BH * 0.7, 0, 1) * cielo
        baja = np.clip((self.yy - 0.13) / 0.20, 0, 1)[..., None]
        color = np.array([255, 196, 120], np.float32) * (1 - baja) + np.array([255, 92, 104], np.float32) * baja
        img = img * (1 - sol[..., None]) + sol[..., None] * color * 1.12
        n = _desplaza(self.nube, 3.2 * t) * np.clip((0.31 - self.yy) / 0.14, 0, 1)
        c = np.clip((n - 0.42) * 3.0, 0, 0.6)[..., None]
        img = img * (1 - c * 0.55) + c * np.array([200, 84, 118], np.float32) * 0.62
        prof = np.clip((self.yy - hor) / (1 - hor), 0, 1)
        filas = (prof[:, 0] ** 0.55 * 235 + t * 1.6)                  # olas alargadas que se acercan
        x = np.arange(BW)[None] * (0.30 / (0.22 + prof))
        br = _mirar(self.agua, filas, x + t * 5)
        br2 = _mirar(self.agua, filas * 0.8 + 90, x * 1.3 - t * 4)
        ola = np.clip((br * 0.5 + br2 * 0.5 - 0.49) * 6, 0, 1) * (prof > 0)
        estela = np.exp(-(dx / (0.11 + 0.40 * prof)) ** 2)
        img += (ola * (0.10 + estela) * (1 - 0.50 * prof))[..., None] * np.array([255, 128, 132], np.float32) * (0.95 + 0.3 * e)
        return img

    # ── océano ──────────────────────────────────────────────────────────────
    def _ini_oceano(self):
        r = self.rng
        self.cielo = _degradado([(0, "#1592C4"), (0.22, "#0B6AA3"), (0.6, "#073A72"), (1, "#041534")])
        self.caus = _ruido(r, 256, 512, 1.2)
        self.ray = _ruido(r, 8, 1024, 1.05)
        self.capas = [(Particulas(r, 34, self.W, self.H, (5, 20), ("#BFF3FF",), vel=(0, -46), fuerza=(0.10, 0.34),
                                  titila=0.2, aro=True), lambda e: 0.9 + 0.4 * e),
                      (Particulas(r, 60, self.W, self.H, (1.5, 3.5), ("#CFFBFF",), vel=(6, -12), fuerza=(0.1, 0.5)),
                       lambda e: 0.8)]

    def _f_oceano(self, t, e):
        img = self.cielo.copy()
        ang = (self.xx - 0.42) / (self.yy + 0.32)
        for fila, vel, esc in ((1, 7.0, 260.0), (4, -5.0, 420.0)):
            i = (ang * esc + 512 + vel * t) % 1023
            i0 = i.astype(int) % 1023
            f = i - i0
            r = self.ray[fila, i0] * (1 - f) + self.ray[fila, i0 + 1] * f
            img += (np.clip((r - 0.45) * 2.4, 0, 1) * np.exp(-self.yy * 2.0))[..., None] \
                * np.array([80, 170, 180], np.float32) * (0.62 + 0.3 * e)
        a, b = _desplaza(self.caus, 7 * t, 2 * t), _desplaza(self.caus, -5 * t + 200, 3 * t)
        c = np.clip(1 - np.abs(a - b) * 9, 0, 1) ** 2 * np.exp(-self.yy * 3.2)
        img += c[..., None] * np.array([120, 220, 230], np.float32) * 0.42
        return img

    # ── neón ────────────────────────────────────────────────────────────────
    def _ini_neon(self):
        r = self.rng
        self.cielo = _degradado([(0, "#12083A"), (0.18, "#3A1070"), (0.32, "#9A2590"), (0.375, "#FF5BA8"),
                                 (0.38, "#170633"), (1, "#080218")])
        cr = _ruido(r, 4, BW, 0.9)[1]
        self.edif = 0.377 - 0.13 * np.clip(np.floor(cr[(np.arange(BW) // 9) * 9] * 9) / 9, 0, 1) \
            * (0.35 + 0.65 * np.abs(np.linspace(-1, 1, BW)) ** 0.8)
        self.vent = r.random((BH // 3 + 1, BW // 3 + 1), dtype=np.float32)
        self.capas = [(Particulas(r, 80, self.W, self.H, (1.3, 2.8), ("#FFFFFF", "#FFC6F2", "#B9F4FF"), y=(0, 0.25)),
                       lambda e: 0.8)]

    def _f_neon(self, t, e):
        img = self.cielo.copy()
        hor = 0.377
        dx = (self.xx - 0.5) * BW / BH
        d = np.sqrt(dx ** 2 + (self.yy - 0.225) ** 2)
        arriba = np.clip((hor - self.yy) * BH, 0, 1)
        img += (np.exp(-(d / 0.36) ** 2) * arriba)[..., None] * np.array([150, 30, 110], np.float32) * (0.5 + 0.45 * e)
        fr = np.clip((self.yy - 0.055) / 0.34, 0, 1)
        corte = np.clip(np.abs(((fr * 9 - t * 0.12) % 1) - 0.5) * 2 - fr * 0.62, 0, 0.25) * 4
        sol = np.clip((0.17 - d) * BH * 0.8, 0, 1) * arriba * np.where(fr > 0.35, corte, 1)
        col = np.array([255, 214, 92], np.float32) * (1 - fr[..., None]) + np.array([255, 52, 150], np.float32) * fr[..., None]
        img = img * (1 - sol[..., None]) + col * sol[..., None]
        ed = np.clip((self.yy - self.edif[None]) * BH, 0, 1) * arriba
        v = self.vent[np.arange(BH)[:, None] // 3, np.arange(BW)[None] // 3]
        luz = ((v > 0.80) & (np.arange(BH)[:, None] % 3 != 0) & (np.arange(BW)[None] % 3 != 0)) * (0.55 + 0.45 * np.sin(v * 90 + t * 0.6))
        img = img * (1 - ed[..., None]) + ed[..., None] * (np.array([16, 6, 40], np.float32)
                                                           + luz[..., None] * np.array([90, 190, 225], np.float32) * 0.8)
        p = np.clip((self.yy - hor) / (1 - hor), 1e-3, 1)
        z = 1 / p
        an = np.clip(0.006 * z, 0.02, 0.5)
        lx = np.exp(-(np.abs(((dx * z * 1.35) + 0.5) % 1 - 0.5) / (an * 0.8 + 0.012)) ** 2)
        lz = np.exp(-(np.abs(((z * 1.7 + t * 1.1) % 1) - 0.5) / (an * 1.6 + 0.02)) ** 2)
        g = np.maximum(lx, lz) * (1 - arriba) * np.clip(p * 5, 0, 1)
        img += g[..., None] * np.array([255, 60, 205], np.float32) * (0.50 + 0.5 * e)
        return img

    # ── galaxia ─────────────────────────────────────────────────────────────
    def _ini_galaxia(self):
        r = self.rng
        self.n = [_ruido(r, 512, 1024, s) for s in (1.7, 1.5, 1.6)]
        self.capas = [(Particulas(r, 230, self.W, self.H, (1.2, 2.4), ("#FFFFFF", "#CFE0FF", "#FFE3C4"), vel=(-3, 0)), lambda e: 0.8),
                      (Particulas(r, 34, self.W, self.H, (3.0, 5.5), ("#FFFFFF", "#BFD4FF", "#FFD6F2"), vel=(-7, 0)),
                       lambda e: 0.75 + 0.35 * e)]

    def _f_galaxia(self, t, e):
        a = _desplaza(self.n[0], 2.6 * t, 0.6 * t)
        b = _desplaza(self.n[1], 4.0 * t + 300, 90 - 0.5 * t)
        c = _desplaza(self.n[2], 1.6 * t + 600, 200)
        banda = np.exp(-(((self.yy - 0.5) + (self.xx - 0.5) * 0.35 + (c - 0.5) * 0.3) / 0.30) ** 2)
        img = np.zeros((BH, BW, 3), np.float32) + np.array([8, 7, 24], np.float32)
        img += (np.clip((a - 0.38) * 2.6, 0, 1) * banda)[..., None] * np.array([150, 45, 170], np.float32) * (0.85 + 0.35 * e)
        img += (np.clip((b - 0.42) * 2.8, 0, 1) * (0.25 + banda))[..., None] * np.array([28, 90, 190], np.float32) * 0.85
        img += (np.clip((a * b - 0.27) * 6, 0, 1) * banda)[..., None] * np.array([255, 150, 120], np.float32) * (0.5 + 0.4 * e)
        return img

    # ── luces ───────────────────────────────────────────────────────────────
    def _ini_luces(self):
        r = self.rng
        self.cielo = _degradado([(0, "#1B0F1E"), (0.5, "#33172B"), (1, "#140A18")])
        self.n = [_ruido(r, 256, 1024, 1.8)]
        cols = ("#FF9A3D", "#FFC46B", "#FF6A4D", "#E85D9C", "#FFB08A")
        self.capas = [(Particulas(r, 26, self.W, self.H, (60, 130), cols, vel=(5, -7), fuerza=(0.06, 0.20), titila=0.5,
                                  aro=True), lambda e: 0.95 + 0.5 * e),
                      (Particulas(r, 30, self.W, self.H, (20, 52), cols, vel=(-7, -11), fuerza=(0.10, 0.32), titila=0.6,
                                  aro=True), lambda e: 0.95 + 0.5 * e),
                      (Particulas(r, 45, self.W, self.H, (1.6, 3.4), ("#FFE7C2",), vel=(4, -14)), lambda e: 0.8)]

    def _f_luces(self, t, e):
        n = _desplaza(self.n[0], 3 * t)
        img = self.cielo + n[..., None] * np.array([95, 38, 46], np.float32) * (0.8 + 0.4 * e)
        return img

    # ── imagen del usuario ──────────────────────────────────────────────────
    def _ini_imagen(self, ruta: str):
        with Image.open(ruta) as im:
            im = ImageOps.exif_transpose(im).convert("RGB")
        im = ImageOps.fit(im, (int(BW * 2.3), int(BH * 2.3)), Image.LANCZOS)
        im = im.filter(ImageFilter.GaussianBlur(3.2))
        self.foto = im
        self.capas = [(Particulas(self.rng, 40, self.W, self.H, (1.6, 3.6), ("#FFFFFF",), vel=(5, -12), fuerza=(0.1, 0.45)),
                       lambda e: 0.6 + 0.3 * e)]

    def _f_imagen(self, t, e):
        w, h = self.foto.size
        z = 0.90 - 0.05 * math.sin(t * 0.045)
        cx = w / 2 + 0.035 * w * math.sin(t * 0.06)
        cy = h / 2 + 0.030 * h * math.cos(t * 0.05)
        caja = (cx - w * z / 2, cy - h * z / 2, cx + w * z / 2, cy + h * z / 2)
        a = np.asarray(self.foto.resize((BW, BH), Image.BILINEAR, box=caja), np.float32)
        return a * (0.80 + 0.12 * e)
