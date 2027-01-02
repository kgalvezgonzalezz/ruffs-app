"""
mastil.py - RUFFS tablaturas: el video que enseña a tocar una guitarra o un bajo.

Arriba corre la tablatura y abajo la cámara sigue a la mano por el mástil: los próximos dedos se anuncian con un aro que
se cierra justo cuando hay que tocar, y la nota que suena se enciende y hace vibrar su cuerda.

El instrumento es un diseño propio, modelado y renderizado para RUFFS (recursos/*.webp); el .json que lo acompaña dice
dónde cae en la imagen cada cuerda y cada traste.
"""

from __future__ import annotations

import bisect
import json
import math
from functools import lru_cache

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFilter

from mcp_servers.tablaturas import dibujo as D
from mcp_servers.tablaturas.trastes import LETRAS

AVISO = 1.15                                               # s: con cuánta anticipación aparece el próximo dedo
SUELTA = 0.20


@lru_cache(maxsize=2)
def _instrumento(cual: str, giro: float):
    """Imagen del instrumento, su sombra y sus coordenadas; girado ``giro`` grados (antihorario) para el formato ancho."""
    im = Image.open(D.RECURSOS / (cual + ".webp")).convert("RGBA")
    m = json.loads((D.RECURSOS / (cual + ".json")).read_text(encoding="utf-8"))
    k = im.width / m["ancho"]
    P = {n: np.array(m[n], np.float64) * k for n in ("notas", "cuerda", "numeros", "ejes")}
    if giro:
        w, h = im.size
        im = im.convert("RGBa").rotate(giro, Image.BICUBIC, expand=True).convert("RGBA")
        a = math.radians(giro)
        R = np.array([[math.cos(a), math.sin(a)], [-math.sin(a), math.cos(a)]])

        def gira(p):
            return (p - (w / 2, h / 2)) @ R.T + (im.width / 2, im.height / 2)
        for n in ("notas", "cuerda", "numeros"):
            P[n] = gira(P[n])
        e = P["ejes"]
        P["ejes"] = np.concatenate([e[..., :2] @ R.T, e[..., 2:] @ R.T], -1)
        caja = im.getbbox()
        im = im.crop(caja)
        for n in ("notas", "cuerda", "numeros"):
            P[n] = P[n] - caja[:2]
    chica = im.getchannel("A").resize((im.width // 8, im.height // 8), Image.BOX)
    marco = Image.new("L", (chica.width + 60, chica.height + 60), 0)
    marco.paste(chica, (30, 30))
    sombra = marco.filter(ImageFilter.GaussianBlur(9)).point(lambda v: int(v * 0.60))
    im = im.convert("RGBa")                                 # premultiplicada: así Pillow no la convierte entera en cada cuadro
    a = np.asarray(im.getchannel("a")) > 0
    hay = a.any(1)
    lados = np.stack([np.where(hay, a.argmax(1), im.width), np.where(hay, im.width - a[:, ::-1].argmax(1), 0)])
    return (im, im.reduce(2), im.reduce(4)), sombra, P, lados


class Escena:
    """``notas``: [{ini, fin, cuerda (0 = la más grave), traste, liga?}] con tiempos de la canción."""

    def __init__(self, notas: list[dict], instrumento: str, afinacion: tuple[int, ...], nombre_afinacion: str, duracion: float,
                 titulo: str, artista: str = "", parte: str = "", compases: list[float] | None = None, formato: str = "vertical",
                 nota_pie: str = ""):
        self.receta = (__name__, (notas, instrumento, afinacion, nombre_afinacion, duracion, titulo, artista, parte, compases, formato, nota_pie))
        self.W, self.H = D.FORMATOS[formato]
        self.ancho = formato == "horizontal"
        self.titulo, self.artista, self.dur = titulo, artista, duracion
        self.nombre = "%s (%s)" % (titulo, parte or instrumento)
        prim = min((q["ini"] for q in notas), default=4.0)
        self.entrada = round(max(0.0, 4.0 - prim), 2)
        self.total = self.entrada + duracion + D.CIERRE
        self.nc = len(afinacion)
        cual = "bajo" if instrumento == "bajo" else "guitarra"
        self.texturas, self.sombra, self.P, self.lados = _instrumento(cual, 36.0 if self.ancho else 0.0)
        # un bajo de 5 cuerdas reparte sus cuerdas sobre las 4 dibujadas
        nd = self.P["notas"].shape[0]
        if self.nc != nd:
            i = np.linspace(0, nd - 1, self.nc)
            a, f = np.minimum(i.astype(int), nd - 2), (i - np.minimum(i.astype(int), nd - 2))
            self.P = dict(self.P, **{n: self.P[n][a] * (1 - f)[:, None, None] + self.P[n][a + 1] * f[:, None, None]
                                     for n in ("notas", "cuerda", "ejes")})
        self.fondo = D.degradado(self.W, self.H)
        ns = sorted((dict(q, ini=q["ini"] + self.entrada, fin=max(q["fin"], q["ini"] + 0.10) + self.entrada) for q in notas),
                    key=lambda q: q["ini"])
        self.notas, self.inis = ns, [q["ini"] for q in ns]
        self.largo = max((q["fin"] - q["ini"] for q in ns), default=1.0) + SUELTA + 0.4
        self.grupos: list[list[dict]] = []
        for q in ns:
            if self.grupos and q["ini"] - self.grupos[-1][0]["ini"] < 0.045:
                self.grupos[-1].append(q)
            else:
                self.grupos.append([q])
        self.g_ini = [g[0]["ini"] for g in self.grupos]
        sep = 0.86 if self.nc == 6 else 1.18                # cm entre cuerdas vecinas
        for g in self.grupos:                               # dedos en cuerdas vecinas: más chicos, para que se vean todos
            for q in g:
                junto = any(abs(p["cuerda"] - q["cuerda"]) == 1 and abs(p["traste"] - q["traste"]) <= 1 for p in g)
                q["radio"] = sep * (0.56 if junto else 0.74)
        self.compases = [b + self.entrada for b in compases or []]
        self._tablatura(afinacion)
        self._camara()
        afin = nombre_afinacion + (" (%s)" % " ".join(LETRAS[m % 12] for m in afinacion) if nombre_afinacion != "estándar" else "")
        det = "%s · afinación %s" % (parte or instrumento.capitalize(), afin) + (" · " + nota_pie if nota_pie else "")
        self.portada = D.titulos(titulo, artista, det, self.W * (0.5 if self.ancho else 0.84), 88 if self.ancho else 96)
        self.pie = D.letras(det, 24, (205, 198, 228), 600)
        self.cierre = D.Cierre(self.W, self.H)
        self._velo()

    # ── tablatura que corre ─────────────────────────────────────────────────
    def _tablatura(self, afin) -> None:
        W, H = self.W, self.H
        if self.ancho:
            self.tx0, self.tx1, self.ty, self.paso, self.tam = W * 0.07, W * 0.93, H * 0.085, H * 0.043, 38
            self.cur = W * 0.30
        else:
            self.tx0, self.tx1, self.ty, self.paso, self.tam = W * 0.125, W * 0.93, H * 0.135, H * 0.034, 46
            self.cur = W * 0.36
        if self.nc < 6:
            self.ty += self.paso * (6 - self.nc) / 2
        d = np.diff(self.g_ini) if len(self.g_ini) > 2 else np.array([0.4])
        d = d[d > 0.05]
        junto = float(np.percentile(d, 12)) if d.size else 0.4
        self.vel = float(np.clip(self.tam * 1.45 / junto, 190, 520 if self.ancho else 430))       # px por segundo
        x = np.arange(W)
        f = np.clip((x - self.tx0) / (W * 0.05), 0, 1) * np.clip((self.tx1 - x) / (W * 0.12), 0, 1)
        self.t_lineas = np.repeat(f[None].astype(np.float32) * 0.34, 2, 0)
        self.t_et = [D.letras(LETRAS[m % 12] if k or self.nc < 6 else "e", round(self.tam * 0.52), (190, 184, 216), 700)
                     for k, m in enumerate(reversed(afin))]
        # antes de las notas ligadas va un arco con su letra
        ult: dict[int, dict] = {}
        for q in self.notas:
            a = ult.get(q["cuerda"])
            if q.get("liga") and a:
                q["desde"] = a["ini"]
            q["tam"] = self.tam
            if a:                                           # dos números muy seguidos en la misma cuerda: más chicos, sin encimarse
                cabe = (q["ini"] - a["ini"]) * self.vel / (self.tam * 0.30 * (len(str(a["traste"])) + len(str(q["traste"]))) + 6)
                if cabe < 1:
                    q["tam"] = max(18, int(self.tam * cabe))
                    a["tam"] = min(a["tam"], q["tam"])
            ult[q["cuerda"]] = q

    def _dibujar_tab(self, img, t: float, op: float) -> None:
        if op <= 0.004:
            return
        for i in range(self.nc):
            y = int(round(self.ty + i * self.paso))
            D._poner(img, (slice(y, y + 2), slice(0, self.W)), self.t_lineas * op, (226, 220, 246))
        y1 = self.ty + self.paso * (self.nc - 1)
        for i, c in enumerate(self.t_et):
            D.centrar(img, c, self.tx0 - self.tam * 0.45, self.ty + i * self.paso + 1, 0.9 * op)
        a, b = t - (self.cur - self.tx0) / self.vel, t + (self.tx1 - self.cur) / self.vel

        def borde(x: float) -> float:
            return D.suave((x - self.tx0) / (self.W * 0.07)) * D.suave((self.tx1 - x) / (self.W * 0.12))
        for c in self.compases[bisect.bisect_left(self.compases, a):bisect.bisect_right(self.compases, b)]:
            x = self.cur + (c - t) * self.vel - self.tam * 0.62
            D.rect_suave(img, x - 1, self.ty, x + 1, y1 + 2, 0, (226, 220, 246), 0.30 * op * borde(x))
        # cursor: línea tenue con dos topes dorados
        D.rect_suave(img, self.cur - 1, self.ty - self.paso * 0.5, self.cur + 1, y1 + self.paso * 0.5, 0, D.ORO, 0.38 * op)
        for y in (self.ty - self.paso * 0.72, y1 + self.paso * 0.72):
            D.rect_suave(img, self.cur - 2.5, y - self.tam * 0.24, self.cur + 2.5, y + self.tam * 0.24, 2.5, D.ORO, op)
        i0, i1 = bisect.bisect_left(self.inis, a - 0.3), bisect.bisect_right(self.inis, b + 0.2)
        for q in self.notas[i0:i1]:
            x, y = self.cur + (q["ini"] - t) * self.vel, self.ty + (self.nc - 1 - q["cuerda"]) * self.paso + 1
            o = borde(x) * op
            if q.get("desde") is not None:
                xa = self.cur + (q["desde"] - t) * self.vel
                if x - xa < self.W * 0.4:
                    self._arco(img, xa, x, y + self.tam * 0.50, q["liga"], min(o, borde(xa) * op), t >= q["ini"] - 0.01)
            if o <= 0.01:
                continue
            v = t - q["ini"]
            txt = str(q["traste"])
            if v < 0:
                D.centrar(img, D.letras(txt, q["tam"], D.BLANCO, 800, sombra=0.95), x, y, o)
            else:
                viva = 1 - D.suave((t - q["fin"]) / 0.35)
                golpe = 1 - D.sale(v / 0.30)
                tam = q["tam"] + 2 * round(golpe * q["tam"] * 0.14)
                if viva < 1:
                    D.centrar(img, D.letras(txt, q["tam"], (150, 143, 178), 800, sombra=0.95), x, y, o * 0.85)
                D.centrar(img, D.letras(txt, tam, D.ORO, 800, sombra=0.95), x, y, o * viva)

    def _arco(self, img, xa, xb, y, letra, op, oro) -> None:
        w = max(12, int(round((xb - xa) / 2) * 2))
        c = _capa_arco(w, round(self.tam * 0.30), letra.upper(), round(self.tam * 0.36), D.ORO if oro else (214, 208, 236))
        D.pegar(img, c, xa - 6, y, op)

    # ── cámara ──────────────────────────────────────────────────────────────
    def _camara(self) -> None:
        """Centro y escala de la cámara para cada cuadro: mira un poco hacia adelante y se mueve sin tirones."""
        n = int(self.total * D.FPS) + 2
        eje = self.P["notas"].mean(0)                       # centro del mástil en cada traste
        paso = 6
        m = n // paso + 2
        obj, abre, peso = np.zeros(m), np.zeros(m), np.zeros(m)
        ult = 3.0
        for i in range(m):
            t = i * paso / D.FPS
            a, b = bisect.bisect_left(self.inis, t - 0.5), bisect.bisect_right(self.inis, t + 1.7)
            fs = [(q["traste"], 1.0 - 0.35 * max(0.0, q["ini"] - t)) for q in self.notas[a:b] if q["traste"] > 0]
            if fs:
                lo, hi = min(f for f, _ in fs), max(f for f, _ in fs)
                ult = 0.5 * (lo + hi) * 0.5 + 0.5 * sum(f * w for f, w in fs) / sum(w for _, w in fs)
                abre[i] = hi - lo
            elif i:
                abre[i] = abre[i - 1]
            obj[i], peso[i] = ult, 1
        if len(self.inis):                                   # antes de la primera nota, ya está esperando allí
            k = min(m - 1, int(max(0, self.inis[0] - 1.6) * D.FPS / paso))
            obj[:k], abre[:k] = obj[k], abre[k]
        s = 0.50 * D.FPS / paso
        g = np.exp(-0.5 * (np.arange(-int(4 * s), int(4 * s) + 1) / s) ** 2)
        g /= g.sum()

        def alisa(v):
            return np.convolve(np.pad(v, len(g) // 2, mode="edge"), g, "valid")
        f, ab = alisa(np.clip(obj, 1.5, 21)), alisa(abre)
        xs = np.stack([np.interp(f, np.arange(eje.shape[0]), eje[:, j]) for j in (0, 1)], 1)
        largo12 = float(np.hypot(*(eje[12] - eje[0])))
        base = (self.H * 0.86 if not self.ancho else self.W * 0.72) / largo12
        esc = base * np.interp(ab, (4, 7, 12, 17), (1.0, 0.94, 0.72, 0.56)) * np.interp(f, (1, 12, 20), (0.96, 1.10, 1.24))
        tt, ti = np.arange(n), np.arange(m) * paso
        self.cam = np.stack([np.interp(tt, ti, xs[:, 0]), np.interp(tt, ti, xs[:, 1]), np.interp(tt, ti, esc)], 1)
        self.ancla = (self.W * 0.52, self.H * (0.66 if self.ancho else 0.615))
        # vista completa del instrumento, para abrir y cerrar
        iw, ih = self.texturas[0].size
        e = min(self.W * 0.98 / iw, self.H * (0.94 if self.ancho else 0.72) / ih)
        self.lejos = (iw / 2, ih / 2, e)
        self.t_entra = (1.5, max(3.0, min(3.6, self.inis[0] - 0.3 if self.inis else 3.6)))
        self.t_sale = self.entrada + self.dur - 1.7

    def camara(self, t: float):
        i = min(len(self.cam) - 1, max(0, int(round(t * D.FPS))))
        x, y, e = self.cam[i]
        ax, ay = self.ancla
        k = D.suave((t - self.t_entra[0]) / (self.t_entra[1] - self.t_entra[0])) * (1 - D.suave((t - self.t_sale) / 1.6))
        k = k * k * (3 - 2 * k)
        if k < 1:
            lx, ly, le = self.lejos
            le *= 1 + 0.025 * min(1, t / 2.5)
            bx, by = self.W / 2, self.H * (0.5 if self.ancho else 0.47)
            e2 = math.exp(math.log(le) * (1 - k) + math.log(e) * k)
            w = (1 / e2 - 1 / le) / (1 / e - 1 / le) if abs(e - le) > 1e-6 else k            # el acercamiento va derecho al punto
            x, y = lx + (x - lx) * w, ly + (y - ly) * w
            ax, ay, e = bx + (ax - bx) * k, by + (ay - by) * k, e2
        return x, y, e, ax, ay, k

    def _velo(self) -> None:
        y = np.arange(self.H, dtype=np.float32)[:, None] / self.H
        # oscurece detrás de la tablatura; y detrás del título en la portada
        fin = (self.ty + self.paso * (self.nc + 0.9)) / self.H
        v = np.clip((fin + 0.07 - y) / 0.13, 0, 1)
        self.velo = Image.fromarray((np.repeat(v * v * (3 - 2 * v), self.W, 1) * 200).astype(np.uint8)[:int((fin + 0.08) * self.H)])
        b = np.clip((y - 0.60) / 0.34, 0, 1)
        self.y_bajo = int(self.H * 0.60)
        self.velo_bajo = Image.fromarray((np.repeat(b, self.W, 1) * 190).astype(np.uint8)[self.y_bajo:])

    # ── un cuadro ───────────────────────────────────────────────────────────
    def cuadro(self, t: float) -> np.ndarray:
        W, H = self.W, self.H
        cam = self.camara(t)
        x, y, e, ax, ay, k = cam
        fin = self.entrada + self.dur
        im = self.fondo.copy()
        op_i = D.suave((t + 0.05) / 0.5) * (1 - D.suave((t - fin + 0.2) / 0.35))
        if op_i > 0.01:
            self._pegar_sombra(im, x, y, e, ax + 26 * e, ay + 46 * e, op_i)
            self._pegar_instrumento(im, x, y, e, ax, ay, op_i)
        if k > 0.01 and t < fin:
            m = self.velo if k >= 0.99 else self.velo.point(lambda v: int(v * k))
            im.paste((13, 13, 32), (0, 0), m)
        port = D.suave((t - 0.25) / 0.5) * (1 - D.suave((t - self.t_entra[0] - 0.5) / 0.6))
        if port > 0.01:
            im.paste((12, 10, 28), (0, self.y_bajo), self.velo_bajo.point(lambda v: int(v * port)))
        img = np.array(im)
        if t >= fin - 0.01:
            self.cierre.dibujar(img, t - fin)
            return img
        vis = D.suave((k - 0.55) / 0.45)
        if vis > 0:
            self._numeros(img, t, cam, vis)
            self._dedos(img, t, cam, vis)
            self._dibujar_tab(img, t, vis)
            self._pausa(img, t, vis)
            D.centrar(img, self.pie, W / 2, H - 46, 0.75 * vis)
            p = (t - self.entrada) / self.dur
            D.rect_suave(img, 0, H - 6, W, H, 0, (255, 255, 255), 0.12 * vis)
            D.rect_suave(img, 0, H - 6, W * max(0.0, p), H, 0, D.ORO, 0.9 * vis)
        if port > 0.01:
            yy = H * (0.95 if self.ancho else 0.93) - sum(a for _, a in self.portada)
            for j, (c, a) in enumerate(self.portada):
                u = D.sale((t - 0.25 - 0.10 * j) / 0.8)
                D.pegar(img, c, W * 0.07 - c.shape[0] * 0.25, yy + a / 2 - c.shape[0] / 2 + (1 - u) * 46, port * min(1, u * 1.2))
                yy += a
        return img

    def _pegar_sombra(self, im, x, y, e, ax, ay, op) -> None:
        """La sombra está guardada a un octavo y con 30 px de margen."""
        tex = self.sombra
        x, y, e = x / 8 + 30, y / 8 + 30, e * 8
        x0, x1 = max(0, math.ceil(ax - x * e)), min(self.W, math.floor(ax + (tex.width - x) * e))
        y0, y1 = max(0, math.ceil(ay - y * e)), min(self.H, math.floor(ay + (tex.height - y) * e))
        if x1 - x0 < 2 or y1 - y0 < 2:
            return
        caja = (max(0, x + (x0 - ax) / e), max(0, y + (y0 - ay) / e), min(tex.width, x + (x1 - ax) / e), min(tex.height, y + (y1 - ay) / e))
        m = tex.resize((x1 - x0, y1 - y0), Image.BILINEAR, box=caja)
        im.paste((6, 4, 18), (x0, y0), m.point([int(v * op) for v in range(256)]) if op < 0.995 else m)

    def _pegar_instrumento(self, im, x, y, e, ax, ay, op) -> None:
        """Dibuja lo que se ve del instrumento, por franjas: el mástil va en diagonal y ocupa poco de cada una."""
        n = 0 if e > 0.5 else 1 if e > 0.25 else 2
        tex, red = self.texturas[n], 2 ** n
        x, y, e = x / red, y / red, e * red
        y0, y1 = max(0, math.ceil(ay - y * e)), min(self.H, math.floor(ay + (tex.height - y) * e))
        x0, x1 = max(0, math.ceil(ax - x * e)), min(self.W, math.floor(ax + (tex.width - x) * e))
        m = math.ceil(3 * max(1.0, e))                      # lo que alcanza el filtro: así las franjas calzan sin costura
        alto = 160
        for a in range(y0, y1, alto):
            b = min(y1, a + alto)
            f0, f1 = (int((y + (v - ay) / e) * red) for v in (a - m, b + m))
            izq, der = self.lados[:, max(0, f0):max(1, f1 + red)]
            c, d = max(x0, math.floor(ax + (izq.min() / red - x) * e) - 2), min(x1, math.ceil(ax + (der.max() / red - x) * e) + 2)
            if d - c < 2 or b <= a:
                continue
            a2, b2, c2, d2 = max(y0, a - m), min(y1, b + m), max(x0, c - m), min(x1, d + m)
            caja = (max(0, x + (c2 - ax) / e), max(0, y + (a2 - ay) / e), min(tex.width, x + (d2 - ax) / e), min(tex.height, y + (b2 - ay) / e))
            r = tex.resize((d2 - c2, b2 - a2), Image.BICUBIC, box=caja).crop((c - c2, a - a2, d - c2, b - a2))
            if op < 0.995:
                r = r.point([int(v * op) for v in range(256)] * 4)
            *rgb, al = r.split()
            im.paste((0, 0, 0), (c, a), al)
            im.paste(ImageChops.add(im.crop((c, a, d, b)), Image.merge("RGB", rgb)), (c, a))

    def _px(self, p, cam):
        return cam[3] + (p[0] - cam[0]) * cam[2], cam[4] + (p[1] - cam[1]) * cam[2]

    def _activas(self, t: float):
        for q in self.notas[bisect.bisect_left(self.inis, t - self.largo):bisect.bisect_right(self.inis, t)]:
            if t < q["fin"] + SUELTA + 0.15:
                yield q

    def _numeros(self, img, t, cam, op) -> None:
        brillo: dict[int, float] = {}
        for q in self._activas(t):
            v = D.sale((t - q["ini"]) / 0.12) * (1 - D.suave((t - q["fin"]) / 0.30))
            brillo[q["traste"]] = max(brillo.get(q["traste"], 0), v)
        k = (1.0 if not self.ancho else 0.82)
        for n in range(1, 23):
            x, y = self._px(self.P["numeros"][n], cam)
            if not (-40 < x < self.W + 40 and -40 < y < self.H + 40):
                continue
            b = brillo.get(n, 0.0)
            bajo_tab = D.suave((y - (self.ty + self.paso * (self.nc + 0.1))) / (self.paso * 1.3))
            if bajo_tab <= 0:
                continue
            lejos = bajo_tab * np.clip(1.25 - math.hypot(x - cam[3], y - cam[4]) / (self.H * 0.62), 0.25, 1)
            tam = int(round((40 + 20 * b) * k / 2) * 2)
            if b < 1:
                D.centrar(img, D.letras(str(n), tam, (222, 217, 240), 700, "titulo", 0.35), x, y, 0.62 * lejos * (1 - b) * op)
            if b > 0:
                D.centrar(img, D.letras(str(n), tam, D.ORO, 700, "titulo", 0.5), x, y, b * bajo_tab * op)

    def _sitio(self, q, cam):
        """Centro de la nota en pantalla y su matriz de perspectiva. Una cuerda al aire cuya cejuela quedó fuera de la
        vista se marca donde la cuerda entra en pantalla."""
        c, f = q["cuerda"], q["traste"]
        x, y = self._px(self.P["notas"][c][f], cam)
        m = self.P["ejes"][c][f] * cam[2]
        if f == 0:
            lim_x, lim_y = self.W * 0.06, self.ty + self.paso * (self.nc + 1.3)
            if x < lim_x or y < lim_y:
                bx, by = self._px(self.P["cuerda"][c][-1], cam)
                u = min(1.0, max((lim_x - x) / max(1, bx - x), (lim_y - y) / max(1, by - y), 0))
                x, y = x + (bx - x) * u, y + (by - y) * u
                m = self.P["ejes"][c][min(24, 7)] * cam[2]
        return x, y, np.array([[m[0], m[2]], [m[1], m[3]]])

    def _dedos(self, img, t, cam, op) -> None:
        vivas = list(self._activas(t))
        puente = len(self.P["cuerda"][0]) - 1
        for q in vivas:                                     # cuerdas que vibran
            v = t - q["ini"]
            br = D.sale(v / 0.05) * (1 - D.suave((t - q["fin"]) / SUELTA)) * (0.50 + 0.50 * math.exp(-v * 1.6))
            if br > 0.01:
                a = self._px(self.P["cuerda"][q["cuerda"]][q["traste"]], cam)
                b = self._px(self.P["cuerda"][q["cuerda"]][puente], cam)
                grave = 1 - q["cuerda"] / max(1, self.nc - 1)
                D.cuerda(img, a, b, (3.0 + 1.8 * grave) * cam[2] / self.cam[0][2], br * op, (5 + 5 * grave) * math.exp(-v * 2.2),
                         v * 2 * math.pi * (13 + 5 * (1 - grave)))
        ocupados = {(q["cuerda"], q["traste"]) for q in vivas if t < q["fin"] + 0.05}
        i = bisect.bisect_right(self.g_ini, t)
        for j, g in enumerate(self.grupos[i:i + 3]):        # lo que viene
            falta = g[0]["ini"] - t
            if falta > AVISO:
                break
            ap = D.suave((AVISO - falta) / 0.35) * (1.0, 0.62, 0.34)[j]
            for q in g:
                x, y, M = self._sitio(q, cam)
                r = q["radio"]
                if (q["cuerda"], q["traste"]) not in ocupados:
                    D.ficha(img, x, y, M, r * (0.94 if j == 0 else 0.84), 0.92 * ap * op, "sombra")
                    self._etiqueta(img, q["traste"], x, y, M, r, D.ORO_CLARO, ap * op)
                if j == 0:
                    D.aro(img, x, y, M, r * (1 + 1.5 * min(1.0, falta / 0.75)), 3.0, 0.85 * D.suave((0.75 - falta) / 0.25) * op)
        for q in vivas:
            v = t - q["ini"]
            o = 1 - D.suave((t - q["fin"]) / SUELTA)
            if o <= 0.01:
                continue
            x, y, M = self._sitio(q, cam)
            r = q["radio"]
            pop = 1 + 0.24 * math.exp(-v * 16)
            D.ficha(img, x, y, M, r * pop, o * op, "oro", luz=0.55 + 0.45 * math.exp(-v * 5))
            if v < 0.45:
                D.aro(img, x, y, M, r * (1 + 1.7 * D.sale(v / 0.45)), 3.4, 0.8 * (1 - v / 0.45) * op)
            self._etiqueta(img, q["traste"], x, y, M, r, D.TINTA, o * op)

    def _etiqueta(self, img, traste, x, y, M, r, color, op) -> None:
        px = math.sqrt(abs(float(np.linalg.det(M)))) * r
        tam = max(14, int(round(px * (1.15 if traste < 10 else 1.0) / 2) * 2))
        D.centrar(img, D.letras(str(traste), tam, color, 800, "texto", 0), x, y, op)

    def _pausa(self, img, t, op) -> None:
        """Si falta bastante para volver a tocar, lo dice."""
        i = bisect.bisect_right(self.g_ini, t)
        if i >= len(self.g_ini):
            return
        antes = max((q["fin"] for q in self.grupos[i - 1]), default=0) if i else self.t_entra[1]
        sig = self.g_ini[i]
        if sig - antes < 5 or t < antes + 0.6 or t > sig - 1.3:
            return
        o = min(D.suave((t - antes - 0.6) / 0.4), D.suave((sig - 1.3 - t) / 0.4)) * op
        s = int(math.ceil(sig - t))
        D.centrar(img, D.letras("Vuelve en %d s" % s, 40, D.BLANCO, 700), self.cur + (self.tx1 - self.cur) / 2,
                  self.ty + self.paso * (self.nc - 1) / 2, o)

    def liberar(self, t: float) -> None:
        pass


@lru_cache(maxsize=400)
def _capa_arco(w: int, h: int, letra: str, tam: int, color: tuple) -> np.ndarray:
    k = 4
    im = Image.new("L", ((w + 12) * k, (h + tam + 14) * k), 0)
    d = ImageDraw.Draw(im)
    d.arc((6 * k, (2 - h) * k, (w + 6) * k, (h + 2) * k), 12, 168, fill=255, width=int(2.4 * k))
    im = im.resize((w + 12, h + tam + 14), Image.BOX)
    a = np.asarray(im, np.float32)[..., None] / 255
    out = np.concatenate([a * np.array(color, np.float32), a], -1)
    t = D.letras(letra, tam, color, 800, sombra=0.6)
    y, x = h + tam // 2 + 3 - t.shape[0] // 2, (w + 12) // 2 - t.shape[1] // 2
    y0, x0 = max(0, y), max(0, x)
    q = t[y0 - y:, x0 - x:][:out.shape[0] - y0, :out.shape[1] - x0]
    z = out[y0:y0 + q.shape[0], x0:x0 + q.shape[1]]
    z *= 1 - q[..., 3:]
    z += q
    return out
