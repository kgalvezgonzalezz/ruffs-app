"""
dibujo.py - RUFFS tablaturas: piezas de dibujo comunes (texto, discos, cuerdas que vibran, fondo) y escritura del MP4.

Todo con posiciones fraccionarias: a 60 cuadros por segundo, redondear al píxel se nota como un temblor.
"""

from __future__ import annotations

import math
import os
import time
from collections import deque
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable, Optional

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageSequence

RAIZ = Path(__file__).resolve().parents[2]
FUENTES = RAIZ / "static" / "fonts"
RECURSOS = Path(__file__).resolve().parent / "recursos"
LOGO = RAIZ / "mcp_servers" / "karaoke" / "recursos" / "ruffs_animado.webp"

FPS = 60
CIERRE = 3.0                                               # «Hecho en RUFFS»
FORMATOS = {"vertical": (1080, 1920), "horizontal": (1920, 1080)}

ORO = (246, 181, 62)
ORO_CLARO = (255, 219, 130)
BLANCO = (255, 255, 255)
GRIS = (150, 146, 178)
TINTA = (38, 24, 4)


def suave(x: float) -> float:
    x = min(1.0, max(0.0, x))
    return x * x * (3 - 2 * x)


def sale(x: float) -> float:
    """Arranca rápido y frena (exponencial)."""
    return 1.0 if x >= 1 else 0.0 if x <= 0 else 1 - 2 ** (-10 * x)


def mezcla(a, b, k: float) -> tuple[float, ...]:
    return tuple(p + (q - p) * k for p, q in zip(a, b))


@lru_cache(maxsize=64)
def fuente(nombre: str, tam: int, peso: int) -> ImageFont.FreeTypeFont:
    f = ImageFont.truetype(str(FUENTES / {"texto": "Manrope-Variable.woff2", "titulo": "SpaceGrotesk-Variable.woff2"}[nombre]), tam)
    try:
        f.set_variation_by_axes([peso])
    except Exception:  # noqa: BLE001 - fuente sin ejes: se usa tal cual
        pass
    return f


@lru_cache(maxsize=1500)
def letras(txt: str, tam: int, color: tuple = BLANCO, peso: int = 700, familia: str = "texto", sombra: float = 0.55) -> np.ndarray:
    """Texto -> float32 premultiplicado HxWx4 (alfa 0..1), centrado en su tinta, con una sombra suave para que se lea."""
    f = fuente(familia, tam, peso)
    x0, y0, x1, y1 = f.getbbox(txt)
    alto = f.getbbox("0")                                   # misma altura para todos los números: no saltan
    y0, y1 = min(y0, alto[1]), max(y1, alto[3])
    p = max(6, round(tam * 0.5))
    m = Image.new("L", (int(x1 - x0) + 2 * p, int(y1 - y0) + 2 * p), 0)
    ImageDraw.Draw(m).text((p - x0, p - y0), txt, font=f, fill=255)
    a = np.asarray(m, np.float32)[..., None] / 255
    out = np.concatenate([a * np.array(color, np.float32), a], -1)
    if sombra:
        s = np.asarray(m.filter(ImageFilter.GaussianBlur(tam * 0.16)), np.float32)[..., None] / 255
        s = np.minimum(1, s * 1.7) * sombra * (1 - a)
        out[..., 3:] += s
        out[..., :3] += s * np.array((10, 8, 28), np.float32)
    return out


def ancho(txt: str, tam: int, peso: int = 700, familia: str = "texto") -> float:
    return fuente(familia, tam, peso).getlength(txt)


def pegar(img: np.ndarray, capa: np.ndarray, x: float, y: float, op: float = 1.0) -> None:
    """Pega una capa premultiplicada con su esquina en (x, y), que pueden ser fraccionarios."""
    if op <= 0.004:
        return
    H, W = img.shape[:2]
    xi, yi = math.floor(x), math.floor(y)
    if yi >= H or xi >= W or yi + capa.shape[0] < 0 or xi + capa.shape[1] < 0:
        return
    fx, fy = x - xi, y - yi
    if fx > 0.02:
        c = np.zeros((capa.shape[0], capa.shape[1] + 1, 4), np.float32)
        c[:, :-1] = capa * (1 - fx)
        c[:, 1:] += capa * fx
        capa = c
    if fy > 0.02:
        c = np.zeros((capa.shape[0] + 1, capa.shape[1], 4), np.float32)
        c[:-1] = capa * (1 - fy)
        c[1:] += capa * fy
        capa = c
    h, w = capa.shape[:2]
    y0, y1, x0, x1 = max(0, yi), min(H, yi + h), max(0, xi), min(W, xi + w)
    if y0 >= y1 or x0 >= x1:
        return
    c = capa[y0 - yi:y1 - yi, x0 - xi:x1 - xi]
    d = img[y0:y1, x0:x1].astype(np.float32)
    d *= 1 - c[..., 3:] * op
    d += c[..., :3] * op
    img[y0:y1, x0:x1] = np.minimum(d + 0.5, 255).astype(np.uint8)


def centrar(img: np.ndarray, capa: np.ndarray, cx: float, cy: float, op: float = 1.0) -> None:
    pegar(img, capa, cx - capa.shape[1] / 2, cy - capa.shape[0] / 2, op)


def _zona(img, cx, cy, r):
    H, W = img.shape[:2]
    x0, x1, y0, y1 = max(0, int(cx - r)), min(W, int(cx + r) + 2), max(0, int(cy - r)), min(H, int(cy + r) + 2)
    if x0 >= x1 or y0 >= y1:
        return None
    yy, xx = np.ogrid[y0:y1, x0:x1]
    return slice(y0, y1), slice(x0, x1), xx.astype(np.float32) - cx, yy.astype(np.float32) - cy


def _poner(img, zona, a: np.ndarray, color) -> None:
    """Mezcla ``color`` (uno, o HxWx3) con opacidad ``a`` (HxW)."""
    d = img[zona[0], zona[1]].astype(np.float32)
    a = a[..., None]
    img[zona[0], zona[1]] = np.minimum(d * (1 - a) + np.asarray(color, np.float32) * a + 0.5, 255).astype(np.uint8)


def sumar(img, zona, a: np.ndarray, color) -> None:
    """Luz: se suma en vez de tapar."""
    d = img[zona[0], zona[1]].astype(np.float32)
    img[zona[0], zona[1]] = np.minimum(d + a[..., None] * np.asarray(color, np.float32) * (1 - d / 340) + 0.5, 255).astype(np.uint8)


def ficha(img: np.ndarray, cx: float, cy: float, M: np.ndarray, r: float, op: float = 1.0, estilo: str = "oro", luz: float = 0.0) -> None:
    """Disco apoyado sobre el mástil. ``M`` (2x2) lleva centímetros del instrumento a píxeles; ``r`` va en centímetros.
    estilo: «oro» (suena) o «sombra» (viene)."""
    if op <= 0.004:
        return
    px = math.sqrt(abs(float(np.linalg.det(M))))
    z = _zona(img, cx, cy, r * px * (2.6 if luz > 0 else 1.5) + 4)
    if z is None:
        return
    I = np.linalg.inv(M)
    dx, dy = z[2], z[3]
    d = np.sqrt((I[0, 0] * dx + I[0, 1] * dy) ** 2 + (I[1, 0] * dx + I[1, 1] * dy) ** 2) * px
    R = r * px
    if luz > 0:
        sumar(img, z, np.exp(-np.maximum(0, d - R * 0.7) / (R * 0.48)) * 0.75 * luz * op, ORO)
    somb = np.sqrt((I[0, 0] * (dx - R * 0.10) + I[0, 1] * (dy - R * 0.20)) ** 2 + (I[1, 0] * (dx - R * 0.10) + I[1, 1] * (dy - R * 0.20)) ** 2) * px
    _poner(img, z, np.clip((R * 1.18 - somb) / (R * 0.32), 0, 1) * 0.42 * op, (20, 10, 18))
    den = np.clip(R - d + 0.5, 0, 1)
    if estilo == "oro":
        g = np.clip((dy / R + 1) / 2, 0, 1)[..., None]
        col = np.array(ORO_CLARO, np.float32) * (1 - g) + np.array((236, 152, 34), np.float32) * g
        _poner(img, z, den * op, col)
        _poner(img, z, np.clip(1.5 - np.abs(d - R + R * 0.07), 0, 1) * 0.85 * op, (255, 244, 214))
    else:
        _poner(img, z, den * 0.66 * op, (58, 38, 30))
        _poner(img, z, np.clip(R * 0.055 + 0.8 - np.abs(d - R), 0, 1) * op, ORO)


def aro(img: np.ndarray, cx: float, cy: float, M: np.ndarray, r: float, grueso: float, op: float, color=ORO_CLARO) -> None:
    if op <= 0.004:
        return
    px = math.sqrt(abs(float(np.linalg.det(M))))
    z = _zona(img, cx, cy, r * px * 1.35 + grueso + 3)
    if z is None:
        return
    I = np.linalg.inv(M)
    d = np.sqrt((I[0, 0] * z[2] + I[0, 1] * z[3]) ** 2 + (I[1, 0] * z[2] + I[1, 1] * z[3]) ** 2) * px
    sumar(img, z, np.clip(grueso / 2 + 0.5 - np.abs(d - r * px), 0, 1) * op, color)


def cuerda(img: np.ndarray, a: tuple, b: tuple, grueso: float, brillo: float, amplitud: float, fase: float, color=ORO) -> None:
    """Cuerda que suena entre ``a`` y ``b``: una línea de luz con el vientre borroso de la vibración."""
    H, W = img.shape[:2]
    (ax, ay), (bx, by) = a, b
    parada = abs(by - ay) >= abs(bx - ax)
    if not parada:
        ax, ay, bx, by, H, W = ay, ax, by, bx, W, H
    if by < ay:
        ax, ay, bx, by = bx, by, ax, ay
    y = np.arange(max(0, math.ceil(ay)), min(H, math.floor(by) + 1))
    if not y.size:
        return
    u = (y - ay) / max(1e-6, by - ay)
    x = ax + (bx - ax) * u
    cos = (by - ay) / math.hypot(bx - ax, by - ay)
    vientre = amplitud * np.sin(np.pi * u)
    x = x + vientre * math.sin(fase) / cos
    R = int(grueso * 6 + amplitud + 4)
    k = np.arange(-R, R + 1)
    xi = np.round(x).astype(int)[:, None] + k
    d = np.abs((xi - x[:, None]) * cos)
    nucleo = np.clip(grueso / 2 + 0.6 - d, 0, 1) * 0.95
    halo = np.exp(-d / (grueso * 1.5)) * 0.42
    borroso = np.clip(1 - d / (np.abs(vientre)[:, None] * 1.1 + 1), 0, 1) * 0.30
    tapa = np.minimum(1, nucleo + borroso) * brillo          # el núcleo tapa (se ve sobre madera clara) y el halo ilumina
    al = halo * brillo
    ok = (xi >= 0) & (xi < W)
    yy = np.broadcast_to(y[:, None], xi.shape)[ok]
    xx, al, tapa = xi[ok], al[ok][:, None], tapa[ok][:, None]
    if not parada:
        yy, xx = xx, yy
    base = img[yy, xx].astype(np.float32)
    base += np.array(color, np.float32) * al * (1 - base / 330)
    base += (np.array((255, 214, 112), np.float32) - base) * tapa
    img[yy, xx] = np.clip(base + 0.5, 0, 255).astype(np.uint8)


def rect_suave(img: np.ndarray, x0: float, y0: float, x1: float, y1: float, r: float, color, op: float = 1.0, halo: float = 0.0,
               halo_op: float = 0.0, arriba=None) -> None:
    """Rectángulo de esquinas redondas con bordes fraccionarios. ``arriba``: color de la parte alta, para un degradado."""
    H, W = img.shape[:2]
    m = halo * 2.2 + 2
    a0, a1, b0, b1 = max(0, int(x0 - m)), min(W, int(x1 + m) + 1), max(0, int(y0 - m)), min(H, int(y1 + m) + 1)
    if a0 >= a1 or b0 >= b1 or op <= 0.004:
        return
    xs = np.arange(a0, a1, dtype=np.float32) + 0.5
    ys = np.arange(b0, b1, dtype=np.float32) + 0.5
    r = min(r, (x1 - x0) / 2, (y1 - y0) / 2)
    qx = np.abs(xs - (x0 + x1) / 2) - (x1 - x0) / 2 + r
    qy = (np.abs(ys - (y0 + y1) / 2) - (y1 - y0) / 2 + r)[:, None]
    d = np.sqrt(np.maximum(qx, 0) ** 2 + np.maximum(qy, 0) ** 2) + np.minimum(np.maximum(qx, qy), 0) - r
    z = (slice(b0, b1), slice(a0, a1))
    if halo_op > 0.004:
        sumar(img, z, np.exp(-np.maximum(0, d) / halo) * halo_op * op * (d > -2), color)
    col: Any = color
    if arriba is not None:
        g = np.clip((ys - y0) / max(1.0, y1 - y0), 0, 1)[:, None, None]
        col = np.array(arriba, np.float32) * (1 - g) + np.array(color, np.float32) * g
    _poner(img, z, np.clip(0.5 - d, 0, 1) * op, col)


def degradado(W: int, H: int) -> Image.Image:
    """Fondo: noche azul arriba, violeta y un resplandor rosado abajo, con tramado para que no haga franjas."""
    y, x = np.mgrid[0:H, 0:W].astype(np.float32)
    y, x = y / H, x / W
    pasos = np.array([0, 0.28, 0.62, 1.0])
    cols = np.array([(13, 14, 33), (27, 24, 58), (58, 47, 100), (92, 70, 126)], np.float32)
    g = np.stack([np.interp(y, pasos, cols[:, i]) for i in range(3)], -1)
    d = np.exp(-(((x - 0.72) / 0.55) ** 2 + ((y - 0.96) / 0.30) ** 2))[..., None]
    g += d * np.array((98, 66, 84), np.float32)
    d = np.exp(-(((x - 0.95) / 0.40) ** 2 + ((y - 0.50) / 0.25) ** 2))[..., None]
    g += d * np.array((22, 16, 42), np.float32)
    g *= (1 - 0.30 * np.clip(((x - 0.5) ** 2 * 1.3 + (y - 0.55) ** 2 * 0.8) * 2, 0, 1))[..., None]
    g += np.random.default_rng(7).random(g.shape, np.float32) - 0.5
    return Image.fromarray(np.clip(g + 0.5, 0, 255).astype(np.uint8))


def titulos(titulo: str, artista: str, detalle: str, ancho_max: float, tam: int = 92) -> list[tuple[np.ndarray, float]]:
    """Artista, título (hasta 3 renglones) y detalle -> [(capa, alto del renglón)]."""
    while True:
        filas, fila = [], ""
        for p in titulo.split():
            q = (fila + " " + p).strip()
            if fila and ancho(q, tam, 700, "titulo") > ancho_max:
                filas.append(fila)
                q = p
            fila = q
        filas.append(fila)
        if (len(filas) <= 3 and all(ancho(f, tam, 700, "titulo") <= ancho_max for f in filas)) or tam <= 40:
            break
        tam -= 6
    chico = round(tam * 0.46)
    out = [(letras(artista[:60], chico, (222, 217, 240), 600), chico * 1.5)] if artista else []
    out += [(letras(f, tam, BLANCO, 700, "titulo"), tam * 1.06) for f in filas if f]
    return out + [(letras(detalle, round(tam * 0.40), ORO, 700), tam * 0.75)]


class Cierre:
    """Pantalla final: «Hecho en RUFFS» y el perro animado."""

    def __init__(self, W: int, H: int):
        self.W, self.H = W, H
        self.k = k = min(W, H) / 1080
        self.txt = letras("Hecho en RUFFS", round(96 * k), BLANCO, 700, "titulo")
        alto = round(min(H * 0.60, W * 0.95))
        self.logo = []
        with Image.open(LOGO) as im:
            for c in ImageSequence.Iterator(im):
                c = c.convert("RGBA").convert("RGBa")
                c = c.resize((round(c.width * alto / c.height), alto), Image.LANCZOS)
                a = np.asarray(c).astype(np.float32)
                a[..., 3] /= 255
                self.logo.append(a)

    def dibujar(self, img: np.ndarray, u: float) -> None:
        op = suave(u / 0.35) * (1 - suave((u - CIERRE + 0.25) / 0.25))
        cy = self.H * (0.24 if self.H > self.W else 0.15)
        centrar(img, self.txt, self.W / 2, cy - (1 - sale(u / 0.7)) * 40 * self.k, op)
        c = self.logo[min(len(self.logo) - 1, int(u / CIERRE * len(self.logo)))]
        centrar(img, c, self.W / 2 - 14 * self.k, self.H * (0.56 if self.H > self.W else 0.60) + (1 - sale(u / 0.7)) * 40 * self.k, op)


PROCESOS_DESDE = 600                                       # cuadros: con menos no compensa abrir procesos
_escena = None


def _preparar(modulo: str, args: tuple) -> None:
    global _escena
    import importlib

    _escena = importlib.import_module(modulo).Escena(*args)


def _a_video(escena, i: int):
    import av

    fr = av.VideoFrame.from_ndarray(escena.cuadro(i / FPS), format="rgb24")
    return fr.reformat(format="yuv420p", dst_colorspace="ITU709", src_color_range="JPEG", dst_color_range="MPEG")


def _en_proceso(i: int) -> np.ndarray:
    return _a_video(_escena, i).to_ndarray()


def _trabajadores(escena, n: int, hilos: int):
    """Quién dibuja: varios procesos si el video es largo (los hilos de Python se estorban), o hilos si es corto."""
    if n < PROCESOS_DESDE or not hasattr(escena, "receta"):
        return ThreadPoolExecutor(hilos), lambda i: _a_video(escena, i)
    import multiprocessing as mp

    return ProcessPoolExecutor(hilos, mp_context=mp.get_context("spawn"), initializer=_preparar, initargs=escena.receta), _en_proceso


def escribir(escena, audio: np.ndarray, sr: int, salida: str, hilos: int = 4, avance: Optional[Callable[[float], None]] = None,
             cancelar: Optional[Callable[[], bool]] = None) -> dict[str, Any]:
    """MP4 (H.264 + AAC). ``escena``: W, H, total, entrada, dur, titulo, artista y cuadro(t) -> HxWx3 uint8."""
    import av

    from mcp_servers.karaoke.video import _codec

    n = int(round(escena.total * FPS))
    muestras = int(round(n / FPS * sr))
    pista = np.zeros((2, muestras), np.float32)
    a0 = int(escena.entrada * sr)
    util = max(0, min(audio.shape[1], muestras - a0, int(escena.dur * sr)))
    pista[:, a0:a0 + util] = audio[:, :util]
    f = min(util, int(0.4 * sr))
    if f:
        pista[:, a0 + util - f:a0 + util] *= np.linspace(1, 0, f, dtype=np.float32)
    tmp, t0, codec = salida + ".parcial.mp4", time.time(), _codec()
    with av.open(tmp, "w", format="mp4", options={"movflags": "+faststart"}) as c:
        c.metadata["title"] = escena.nombre
        if escena.artista:
            c.metadata["artist"] = escena.artista
        c.metadata["comment"] = "Hecho en RUFFS"
        v = c.add_stream(codec, rate=FPS)
        v.width, v.height, v.pix_fmt = escena.W, escena.H, "yuv420p"
        if codec == "libx264":
            v.options = {"preset": "veryfast", "crf": "20", "aq-mode": "3", "maxrate": "12M", "bufsize": "24M",
                         "colorprim": "bt709", "transfer": "bt709", "colormatrix": "bt709"}
        else:
            v.bit_rate = 10_000_000
        v.codec_context.thread_count = max(2, hilos)
        a = c.add_stream("aac", rate=sr, layout="stereo")
        a.bit_rate = 256_000

        ex, hacer = _trabajadores(escena, n, hilos)
        ult = sig = 0
        cola: deque = deque()
        with ex:
            for i in range(n):
                while sig < n and len(cola) < hilos * 2:
                    cola.append(ex.submit(hacer, sig))
                    sig += 1
                fr = cola.popleft().result()
                if isinstance(fr, np.ndarray):
                    fr = av.VideoFrame.from_ndarray(fr, format="yuv420p")
                    fr.colorspace, fr.color_range = 1, 1    # BT.709, rango de video
                fr.pts = i
                c.mux(v.encode(fr))
                hasta = min(muestras, int((i + 1) / FPS * sr))
                while ult + 1024 <= hasta or (i == n - 1 and ult < muestras):
                    q = pista[:, ult:ult + 1024]
                    af = av.AudioFrame.from_ndarray(np.ascontiguousarray(q), format="fltp", layout="stereo")
                    af.sample_rate, af.pts = sr, ult
                    c.mux(a.encode(af))
                    ult += q.shape[1]
                if i % 20 == 0:
                    if avance:
                        avance(i / n)
                    if cancelar and cancelar():
                        for q in cola:
                            q.cancel()
                        ex.shutdown(wait=False, cancel_futures=True)
                        raise InterruptedError("cancelado")
        c.mux(v.encode(None))
        c.mux(a.encode(None))
    os.replace(tmp, salida)
    return {"cuadros": n, "segundos": round(n / FPS, 2), "tardo": round(time.time() - t0, 1)}


def centrar_f(arr: np.ndarray, capa: np.ndarray, cx: float, cy: float) -> None:
    """Como centrar(), sobre una imagen float32."""
    y, x = int(round(cy - capa.shape[0] / 2)), int(round(cx - capa.shape[1] / 2))
    y0, x0 = max(0, y), max(0, x)
    z = arr[y0:y + capa.shape[0], x0:x + capa.shape[1]]
    c = capa[y0 - y:, x0 - x:][:z.shape[0], :z.shape[1]]
    z *= 1 - c[..., 3:]
    z += c[..., :3]
