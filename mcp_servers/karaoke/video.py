"""
video.py - RUFFS karaoke: dibuja la letra sobre el fondo animado y escribe el MP4.

Sin FFmpeg instalado: PyAV (ya viene con RUFFS) codifica H.264 + AAC. Cada verso se
prepara una sola vez en dos versiones, «por cantar» y «cantado», y en cada cuadro se
mezclan con un borde suave que avanza según el tiempo de cada letra.

Línea de tiempo:  [entrada en silencio si la voz parte muy pronto]  canción  [3 s «Hecho en RUFFS»]
"""

from __future__ import annotations

import math
import os
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable, Optional

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageSequence

from mcp_servers.karaoke import fondos

ROOT = Path(__file__).resolve().parents[2]
FUENTES = ROOT / "static" / "fonts"
LOGO = Path(__file__).resolve().parent / "recursos" / "ruffs_animado.webp"

FPS = 30
CIERRE = 3.0                 # pantalla final «Hecho en RUFFS», siempre
PAUSA = 6.0                  # más que esto sin voz: se esconde la letra y se avisa «Instrumental»
ANTES = 4.0                  # la letra reaparece estos segundos antes de cantar
MIN_ENTRADA = 5.2            # tiempo mínimo antes del primer verso (portada + cuenta regresiva)
BORDE = (8, 4, 20)
TAMANOS = {"1080p": (1920, 1080), "720p": (1280, 720)}


# ── texto ────────────────────────────────────────────────────────────────────

def fuente(nombre: str, tam: int, peso: int) -> ImageFont.FreeTypeFont:
    f = ImageFont.truetype(str(FUENTES / nombre), tam)
    try:
        f.set_variation_by_axes([peso])
    except Exception:                                 # fuente sin ejes: se usa tal cual
        pass
    return f


def _rgb(c: str) -> tuple[int, int, int]:
    return tuple(int(v) for v in fondos._hex(c))


def _claro(c: tuple[int, int, int], k: float) -> tuple[int, int, int]:
    return tuple(int(255 * (1 - k) + v * k) for v in c)


def luminancia(rgb) -> float:
    v = [(c / 255) / 12.92 if c / 255 <= 0.03928 else ((c / 255 + 0.055) / 1.055) ** 2.4 for c in rgb]
    return 0.2126 * v[0] + 0.7152 * v[1] + 0.0722 * v[2]


def contraste(a, b) -> float:
    x, y = sorted((luminancia(a), luminancia(b)), reverse=True)
    return (x + 0.05) / (y + 0.05)


def _capa(tam: tuple[int, int], pinta: Callable[[ImageDraw.ImageDraw], None]) -> Image.Image:
    m = Image.new("L", tam, 0)
    pinta(ImageDraw.Draw(m))
    return m


def _apilar(tam, capas) -> np.ndarray:
    """Capas (máscara L, color, opacidad) de abajo hacia arriba -> float32 premultiplicado HxWx4 (alfa 0..1)."""
    out = np.zeros((tam[1], tam[0], 4), np.float32)
    for m, color, op in capas:
        a = np.asarray(m, np.float32)[..., None] / 255 * op
        out *= 1 - a
        out[..., :3] += a * np.array(color, np.float32)
        out[..., 3:] += a
    return out


def texto_capa(txt: str, f, color, k: float, sombra=0.8, halo=None) -> np.ndarray:
    """Texto suelto con borde oscuro y sombra."""
    b = max(2, round(6 * k))
    pad = round(44 * k)
    asc, desc = f.getmetrics()
    tam = (int(f.getlength(txt)) + 2 * pad, asc + desc + 2 * pad)
    borde = _capa(tam, lambda d: d.text((pad, pad), txt, font=f, fill=255, stroke_width=b))
    letra = _capa(tam, lambda d: d.text((pad, pad), txt, font=f, fill=255))
    capas = [(borde.filter(ImageFilter.GaussianBlur(14 * k)), (0, 0, 0), sombra)]
    if halo:
        capas.append((borde.filter(ImageFilter.GaussianBlur(12 * k)), halo, 0.55))
    return _apilar(tam, capas + [(borde, BORDE, 0.96), (letra, color, 1.0)])


def pegar(img: np.ndarray, capa: np.ndarray, x: int, y: int, op: float) -> None:
    """img (uint8 HxWx3) <- capa premultiplicada con su esquina en (x, y)."""
    if op <= 0.004:
        return
    H, W = img.shape[:2]
    h, w = capa.shape[:2]
    y0, y1, x0, x1 = max(0, y), min(H, y + h), max(0, x), min(W, x + w)
    if y0 >= y1 or x0 >= x1:
        return
    c = capa[y0 - y:y1 - y, x0 - x:x1 - x]
    d = img[y0:y1, x0:x1].astype(np.float32)
    d *= 1 - c[..., 3:] * op
    d += c[..., :3] * op
    img[y0:y1, x0:x1] = np.minimum(d + 0.5, 255).astype(np.uint8)


def suave(x: float) -> float:
    x = min(1.0, max(0.0, x))
    return x * x * (3 - 2 * x)


# ── versos ───────────────────────────────────────────────────────────────────

def partir(palabras: list[dict], f, ancho: float) -> list[list[dict]]:
    """Divide un verso largo en renglones parejos, cortando de preferencia en una pausa o una coma."""
    esp = f.getlength(" ")
    w = [f.getlength(p["texto"]) for p in palabras]
    total = sum(w) + esp * (len(w) - 1)
    n = len(palabras)
    k = max(1, math.ceil(total / ancho))
    while k <= n:
        meta = total / k
        INF = float("inf")
        mejor = [[(INF, 0)] * (n + 1) for _ in range(k + 1)]
        mejor[0][0] = (0.0, 0)
        for r in range(1, k + 1):
            for j in range(1, n + 1):
                largo = -esp
                for i in range(j - 1, -1, -1):
                    largo += w[i] + esp
                    if largo > ancho and j - i > 1:
                        break
                    if mejor[r - 1][i][0] == INF:
                        continue
                    c = mejor[r - 1][i][0] + ((largo - meta) / ancho) ** 2 * 4
                    if j < n:
                        pausa = palabras[j]["ini"] - palabras[j - 1]["fin"]
                        c -= min(0.5, max(0.0, pausa)) * 0.9
                        c -= 0.35 if palabras[j - 1]["texto"][-1:] in ",.;:?!)" else 0
                        c += 0.25 if len(palabras[j - 1]["texto"]) <= 2 else 0        # no dejar «de», «y» colgando
                    if c < mejor[r][j][0]:
                        mejor[r][j] = (c, i)
        if mejor[k][n][0] < INF:
            cortes, j = [], n
            for r in range(k, 0, -1):
                i = mejor[r][j][1]
                cortes.append(palabras[i:j])
                j = i
            return cortes[::-1]
        k += 1
    return [[p] for p in palabras]


class Verso:
    def __init__(self, palabras: list[dict], voz: int, color: str, f, k: float, tenue: bool = False):
        self.ini, self.fin = palabras[0]["ini"], max(p["fin"] for p in palabras)
        self.palabras, self.voz = palabras, voz
        self.txt = " ".join(p["texto"] for p in palabras)
        self.f, self.k, self.color, self.tenue = f, k, _rgb(color), tenue
        self.pad = pad = round(48 * k)
        self.w = int(math.ceil(f.getlength(self.txt))) + 2 * pad
        self.eje = np.arange(self.w, dtype=np.float32)
        self.borde_suave = 16 * k
        self.a = self.b = self.dif = None                 # las capas pesan ~20 MB: se arman al usarlas
        self._cerrojo = threading.Lock()
        # recorrido del pintado: (tiempo, x) por letra
        ts, xs, prev = [], [], ""
        for p in palabras:
            x0 = pad + f.getlength(prev)
            anc = f.getlength(p["texto"])
            dur = max(0.05, p["fin"] - p["ini"])
            ts.append(p["ini"]); xs.append(x0)
            for i, t in p.get("letras") or []:
                if i <= 0 or i >= len(p["texto"]):
                    continue
                x = f.getlength(p["texto"][:i])
                lineal = p["ini"] + dur * x / max(1.0, anc)
                ts.append(0.75 * min(p["fin"], max(p["ini"], t)) + 0.25 * lineal); xs.append(x0 + x)
            ts.append(p["fin"]); xs.append(x0 + anc)
            prev += p["texto"] + " "
        self.ts = np.maximum.accumulate(np.array(ts) + np.arange(len(ts)) * 1e-5)
        self.xs = np.array(xs)

    def preparar(self) -> None:
        with self._cerrojo:
            if self.dif is not None:
                return
            f, k, c, pad = self.f, self.k, self.color, self.pad
            b = max(2, round(6.5 * k))
            asc, desc = f.getmetrics()
            tam = (self.w, asc + desc + 2 * pad)
            borde = _capa(tam, lambda d: d.text((pad, pad), self.txt, font=f, fill=255, stroke_width=b))
            letra = _capa(tam, lambda d: d.text((pad, pad), self.txt, font=f, fill=255))
            sombra = borde.filter(ImageFilter.GaussianBlur(15 * k))
            halo = borde.filter(ImageFilter.GaussianBlur(13 * k))
            por_cantar = _claro(c, 0.30) if self.voz else (255, 255, 255)
            self.a = _apilar(tam, [(sombra, (0, 0, 0), 0.85), (borde, BORDE, 0.96),
                                   (letra, por_cantar, 0.80 if self.tenue else 1.0)])
            self.b = _apilar(tam, [(sombra, (0, 0, 0), 0.85), (halo, c, 0.50), (borde, BORDE, 0.96), (letra, c, 1.0)])
            self.dif = self.b - self.a

    def soltar(self) -> None:
        with self._cerrojo:
            self.a = self.b = self.dif = None

    def capa(self, t: float) -> np.ndarray:
        a, b, dif = self.a, self.b, self.dif
        while dif is None or a is None or b is None:       # otro hilo pudo soltarlas recién
            self.preparar()
            a, b, dif = self.a, self.b, self.dif
        if t <= self.ini - 0.02:
            return a
        if t >= self.fin + 0.06:
            return b
        x = float(np.interp(t, self.ts, self.xs))
        s = self.borde_suave
        if x >= self.xs[-1] - 0.5:                      # al terminar, que también se pinte el halo del final
            x += s + self.pad * min(1.0, (t - self.ts[-1]) / 0.06 if t > self.ts[-1] else 0)
        m = np.clip((x - self.eje) / s + 0.5, 0, 1)[None, :, None]
        return a + dif * m


# ── escena ───────────────────────────────────────────────────────────────────

class Escena:
    """Todo lo que hay que dibujar. ``versos``: [{palabras:[{texto,ini,fin,letras}], voz:int, tenue:bool}]
    con tiempos de la canción; ``duracion``: de la canción; ``energia``: 0..1 a FPS cuadros por segundo."""

    def __init__(self, versos: list[dict], duracion: float, titulo: str, artista: str = "", tema: str = "auto",
                 imagen: str = "", tamano: str = "1080p", energia: Optional[np.ndarray] = None,
                 voces: Optional[list[str]] = None, idioma: str = "es", colores: Optional[list[str]] = None):
        self.W, self.H = TAMANOS.get(tamano, TAMANOS["1080p"])
        self.k = k = self.H / 1080
        self.energia = energia if energia is not None and len(energia) else np.full(1, 0.4, np.float32)
        media = float(np.mean(self.energia))
        if tema not in fondos.TEMAS:
            tema = fondos.elegir(titulo + artista, media)
        self.tema = tema
        self.fondo = fondos.Fondo(tema, self.W, self.H, titulo, imagen)
        self.colores = [c for c in (colores or []) if c] or list(fondos.TEMAS[tema]["voces"])
        self.titulo, self.artista, self.voces, self.idioma = titulo, artista, voces or [], idioma

        prim = min((p["ini"] for v in versos for p in v["palabras"]), default=MIN_ENTRADA)
        self.entrada = max(0.0, round(MIN_ENTRADA - prim, 2)) if versos else 0.0
        self.dur_cancion = duracion
        self.total = self.entrada + duracion + CIERRE

        f = fuente("Manrope-Variable.woff2", round(90 * k), 800)
        self.versos: list[Verso] = []
        for v in versos:
            ps = [dict(p, ini=p["ini"] + self.entrada, fin=p["fin"] + self.entrada,
                       letras=[(i, t + self.entrada) for i, t in p.get("letras") or []]) for p in v["palabras"] if p["texto"]]
            if not ps:
                continue
            for trozo in partir(ps, f, self.W * 0.86):
                self.versos.append(Verso(trozo, v.get("voz", 0), self.colores[v.get("voz", 0) % len(self.colores)], f, k,
                                         v.get("tenue", False)))
        self.versos.sort(key=lambda v: v.ini)
        self.alto = round(158 * k)
        self._bloques()
        self._portada()
        self._cierre()
        fi = fuente("Manrope-Variable.woff2", round(40 * k), 700)
        self.c_instr = texto_capa("Instrumental", fi, (255, 255, 255), k)

    # Bloques de versos separados por pausas largas: en cada uno la letra aparece y desaparece junta.
    def _bloques(self) -> None:
        self.cambio, self.bloques = [], []
        for i, v in enumerate(self.versos):
            fin_prev = max((u.fin for u in self.versos[:i]), default=None)
            if i == 0 or v.ini - fin_prev > PAUSA:
                aparece = max(v.ini - ANTES, (fin_prev + 1.4) if fin_prev is not None else 0.0)
                self.bloques.append({"ini": v.ini, "aparece": aparece, "primero": i, "fin": v.fin})
                self.cambio.append((aparece - 0.05, 0.01))
            else:
                d = 0.45
                self.cambio.append((max(v.ini - 0.52, self.versos[i - 1].ini + 0.15), d))
            self.bloques[-1]["fin"] = max(self.bloques[-1]["fin"], v.fin)

    def _pos(self, t: float) -> float:
        p = -1.0
        for t0, d in self.cambio:
            if t < t0:
                break
            p += suave((t - t0) / d)
        return p

    def _portada(self) -> None:
        k = self.k
        tam = 128
        while tam > 56 and fuente("SpaceGrotesk-Variable.woff2", round(tam * k), 700).getlength(self.titulo) > self.W * 0.84:
            tam -= 6
        ft = fuente("SpaceGrotesk-Variable.woff2", round(tam * k), 700)
        self.p_tit = texto_capa(self.titulo, ft, (255, 255, 255), k, halo=_rgb(self.colores[0]))
        self.p_art = texto_capa(self.artista, fuente("Manrope-Variable.woff2", round(54 * k), 600), (235, 232, 250), k) \
            if self.artista else None
        self.p_kar = texto_capa("K A R A O K E", fuente("Manrope-Variable.woff2", round(32 * k), 800), _rgb(self.colores[0]), k)
        usadas = sorted({v.voz for v in self.versos})
        self.p_voces = []
        if len(usadas) > 1:
            fv = fuente("Manrope-Variable.woff2", round(42 * k), 700)
            self.p_voces = [texto_capa(self.voces[u] if u < len(self.voces) else "Voz %d" % (u + 1), fv,
                                       _rgb(self.colores[u % len(self.colores)]), k) for u in usadas]
        self.t_portada = (self.bloques[0]["aparece"] - 0.35) if self.bloques else min(8.0, self.dur_cancion)
        self.t_portada = min(self.t_portada, 9.0)

    def _cierre(self) -> None:
        k = self.k
        f = fuente("SpaceGrotesk-Variable.woff2", round(104 * k), 700)
        self.c_hecho = texto_capa("Hecho en RUFFS", f, (255, 255, 255), k, halo=(124, 92, 255))
        self.logo: list[np.ndarray] = []
        alto = round(self.H * 0.60)
        with Image.open(LOGO) as im:
            for c in ImageSequence.Iterator(im):
                c = c.convert("RGBA").convert("RGBa")                      # premultiplicado: bordes limpios al ampliar
                c = c.resize((round(c.width * alto / c.height), alto), Image.LANCZOS)
                a = np.asarray(c).astype(np.float32)
                a[..., 3] /= 255
                self.logo.append(a)
        h, w = self.logo[0].shape[:2]
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        d = ((xx - w / 2) / (w * 0.5)) ** 2 + ((yy - h * 0.5) / (h * 0.5)) ** 2
        g = np.clip(1 - d, 0, 1)[..., None] ** 1.5 * 0.34
        self.c_halo = np.concatenate([g * np.array([132, 100, 255], np.float32), g], -1).astype(np.float32)

    # ── un cuadro ───────────────────────────────────────────────────────────
    def _centrar(self, img, capa, cy: float, op: float, dx: float = 0) -> None:
        pegar(img, capa, int(round((self.W - capa.shape[1]) / 2 + dx)), int(round(cy - capa.shape[0] / 2)), op)

    def _energia(self, t: float) -> float:
        i = int((t - self.entrada) * FPS)
        return float(self.energia[i]) if 0 <= i < len(self.energia) else 0.0

    def cuadro(self, t: float) -> np.ndarray:
        fin_cancion = self.entrada + self.dur_cancion
        if t >= fin_cancion:
            return self._cuadro_cierre(t - fin_cancion, t)
        img = self.fondo.cuadro(t, self._energia(t), brillo=suave(t / 0.6))
        k, H = self.k, self.H

        # portada
        if t < self.t_portada + 0.4:
            op = suave((t - 0.15) / 0.5) * (1 - suave((t - self.t_portada) / 0.35))
            sube = (1 - suave((t - 0.15) / 0.7)) * 26 * k
            self._centrar(img, self.p_kar, H * 0.345 + sube, op)
            self._centrar(img, self.p_tit, H * 0.465 + sube, op)
            if self.p_art is not None:
                self._centrar(img, self.p_art, H * 0.585 + sube, op)
            if self.p_voces:
                sep = 6 * k
                tot = sum(c.shape[1] for c in self.p_voces) + sep * (len(self.p_voces) - 1)
                x = (self.W - tot) / 2
                for c in self.p_voces:
                    pegar(img, c, int(x), int(H * 0.72 - c.shape[0] / 2 + sube), op)
                    x += c.shape[1] + sep

        if not self.versos:
            return img
        # letra
        b = None
        for q in self.bloques:
            if t >= q["aparece"]:
                b = q
        sig = next((q for q in self.bloques if q["aparece"] > t), None)
        base = H * 0.50
        if b is not None:
            ultimo = b is self.bloques[-1]
            g = suave((t - b["aparece"]) / 0.45) * (1 - suave((t - b["fin"] - (1.2 if ultimo else 0.7)) / 0.5))
            if g > 0:
                pos = self._pos(t)
                n = b["primero"]
                hasta = next((q["primero"] for q in self.bloques if q["primero"] > n), len(self.versos))
                for i in range(max(n, int(pos) - 2), min(hasta, int(pos) + 5)):
                    v, d = self.versos[i], i - pos
                    op = float(np.interp(d, (-1.75, -1.0, -0.15, 0.0, 1.0, 2.0, 2.7), (0, 0.34, 1.0, 1.0, 0.86, 0.50, 0)))
                    if v.ini - 0.1 <= t <= v.fin + 0.1:
                        op = max(op, 0.96)
                    self._centrar(img, v.capa(t), base + d * self.alto, op * g)
                falta = b["ini"] - t                                   # cuenta regresiva: tres luces que se apagan
                if 0 < falta < 3.4:
                    c = self.colores[self.versos[n].voz % len(self.colores)]
                    for j in range(3):
                        r = min(1.0, max(0.0, falta - j))
                        self._punto(img, self.W / 2 + (j - 1) * 64 * k, base - self.alto * 0.92, 15 * k, c,
                                    g * (0.20 + 0.80 * suave(r / 0.35)))
        # pausa instrumental
        if b is not None and sig is not None:
            t0, t1 = b["fin"] + 1.3, sig["aparece"] - 0.2
            if t1 - t0 > 2.5 and t0 < t < t1:
                op = min(suave((t - t0) / 0.5), suave((t1 - t) / 0.5)) * 0.92
                self._centrar(img, self.c_instr, H * 0.485, op)
                self._barra(img, H * 0.548, (t - t0) / (t1 - t0), op)
        return img

    def liberar(self, t: float) -> None:
        """Suelta las capas de los versos que ya pasaron."""
        for v in self.versos:
            if v.fin < t - 25 and v.dif is not None:
                v.soltar()

    def _punto(self, img, cx, cy, r, color, op) -> None:
        m = int(r * 2.2)
        yy, xx = np.mgrid[-m:m + 1, -m:m + 1].astype(np.float32)
        d = np.sqrt(xx * xx + yy * yy)
        disco = np.clip(r - d, 0, 1)[..., None]
        halo = np.clip(r * 1.5 - d, 0, r * 0.5)[..., None] / (r * 0.5) * 0.75
        c = np.concatenate([disco * np.array(_rgb(color), np.float32) + (1 - disco) * halo * np.array(BORDE, np.float32),
                            disco + (1 - disco) * halo], -1)
        pegar(img, c, int(cx) - m, int(cy) - m, op)

    def _barra(self, img, cy, p, op) -> None:
        w, h = int(self.W * 0.26), max(3, int(7 * self.k))
        x, y = (self.W - w) // 2, int(cy)
        z = img[y:y + h, x:x + w].astype(np.float32)
        lleno = np.clip(np.arange(w) - p * w, -1, 0)[None, :, None] * -1
        col = lleno * np.array(_rgb(self.colores[0]), np.float32) + (1 - lleno) * np.array([255, 255, 255], np.float32)
        a = (0.28 + 0.72 * lleno) * op
        img[y:y + h, x:x + w] = (z * (1 - a) + col * a).astype(np.uint8)

    def _cuadro_cierre(self, u: float, t: float) -> np.ndarray:
        """Pantalla final de 3 s: «Hecho en RUFFS» y debajo el perro de RUFFS animado."""
        op = suave(u / 0.35) * (1 - suave((u - (CIERRE - 0.25)) / 0.25))
        img = self.fondo.cuadro(t, 0.25, brillo=1 - 0.55 * suave(u / 0.4) - 0.45 * suave((u - (CIERRE - 0.25)) / 0.25))
        H, k = self.H, self.k
        self._centrar(img, self.c_hecho, H * 0.165 + (1 - suave(u / 0.5)) * -24 * k, op)
        logo = self.logo[min(len(self.logo) - 1, int(u / CIERRE * len(self.logo)))]
        cy = H * 0.605 + (1 - suave(u / 0.5)) * 30 * k
        self._centrar(img, self.c_halo, cy, op)
        self._centrar(img, logo, cy, op, dx=-14 * k)
        return img


# ── archivo ──────────────────────────────────────────────────────────────────

def energia_de(x: np.ndarray, sr: int) -> np.ndarray:
    """Pulso de la música (0..1) a FPS cuadros por segundo: sube rápido con el golpe y baja lento."""
    m = x.mean(0) if x.ndim == 2 else x
    n = sr // FPS
    if len(m) < n * 4:
        return np.zeros(1, np.float32)
    r = np.sqrt((m[:len(m) // n * n].reshape(-1, n) ** 2).mean(1) + 1e-12)
    r = np.clip(r / (np.percentile(r, 95) + 1e-9), 0, 1)
    out = np.empty_like(r)
    v = 0.0
    for i, q in enumerate(r):
        v += (q - v) * (0.45 if q > v else 0.10)
        out[i] = v
    return out.astype(np.float32)


def _codec():
    import av
    for c in ("libx264", "h264_videotoolbox", "h264_mf", "libopenh264"):
        if c in av.codecs_available:
            return c
    raise RuntimeError("Este equipo no tiene un codificador H.264 disponible.")


def escribir(escena: Escena, audio: np.ndarray, sr: int, salida: str, hilos: int = 4,
             avance: Optional[Callable[[float], None]] = None, cancelar: Optional[Callable[[], bool]] = None) -> dict[str, Any]:
    """Escribe el MP4 (H.264 + AAC). ``audio``: float32 2xN de la canción, sin la entrada ni el cierre."""
    import av

    n = int(round(escena.total * FPS))
    muestras = int(round(n / FPS * sr))
    pista = np.zeros((2, muestras), np.float32)
    a0 = int(escena.entrada * sr)
    util = max(0, min(audio.shape[1], muestras - a0, int(escena.dur_cancion * sr)))
    if util:
        pista[:, a0:a0 + util] = audio[:, :util]
    fade = min(util, int(0.25 * sr))                                   # que no se corte en seco antes del cierre
    if fade:
        pista[:, a0 + util - fade:a0 + util] *= np.linspace(1, 0, fade, dtype=np.float32)

    tmp = salida + ".parcial.mp4"
    t0 = time.time()
    codec = _codec()
    with av.open(tmp, "w", format="mp4", options={"movflags": "+faststart"}) as c:
        c.metadata["title"] = escena.titulo + " (karaoke)"
        if escena.artista:
            c.metadata["artist"] = escena.artista
        c.metadata["comment"] = "Hecho en RUFFS"
        v = c.add_stream(codec, rate=FPS)
        v.width, v.height, v.pix_fmt = escena.W, escena.H, "yuv420p"
        if codec == "libx264":
            v.options = {"preset": "veryfast", "crf": "20", "aq-mode": "3", "maxrate": "9M", "bufsize": "18M",
                         "colorprim": "bt709", "transfer": "bt709", "colormatrix": "bt709"}
        else:
            v.bit_rate = 8_000_000
        v.codec_context.thread_count = max(2, hilos)
        a = c.add_stream("aac", rate=sr, layout="stereo")
        a.bit_rate = 256_000

        def hacer(i: int):
            fr = av.VideoFrame.from_ndarray(escena.cuadro(i / FPS), format="rgb24")
            fr = fr.reformat(format="yuv420p", dst_colorspace="ITU709", src_color_range="JPEG", dst_color_range="MPEG")
            return fr

        ult = 0
        with ThreadPoolExecutor(hilos) as ex:
            cola: deque = deque()
            sig = 0
            for i in range(n):
                while sig < n and len(cola) < hilos * 2:
                    cola.append(ex.submit(hacer, sig))
                    sig += 1
                fr = cola.popleft().result()
                fr.pts = i
                if i % (FPS * 5) == 0:
                    escena.liberar(i / FPS)
                c.mux(v.encode(fr))
                hasta = min(muestras, int((i + 1) / FPS * sr))         # el audio se intercala con el video
                while ult + 1024 <= hasta or (i == n - 1 and ult < muestras):
                    q = pista[:, ult:ult + 1024]
                    af = av.AudioFrame.from_ndarray(np.ascontiguousarray(q), format="fltp", layout="stereo")
                    af.sample_rate, af.pts = sr, ult
                    c.mux(a.encode(af))
                    ult += q.shape[1]
                if i % 15 == 0:
                    if avance:
                        avance(i / n)
                    if cancelar and cancelar():
                        for q in cola:
                            q.cancel()
                        raise InterruptedError("cancelado")
        c.mux(v.encode(None))
        c.mux(a.encode(None))
    os.replace(tmp, salida)
    return {"cuadros": n, "segundos": round(n / FPS, 2), "tardo": round(time.time() - t0, 1), "bytes": os.path.getsize(salida)}
