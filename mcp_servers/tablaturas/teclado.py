"""
teclado.py - RUFFS tablaturas: el video para tocar en piano, con notas que caen sobre el teclado.

Cada mano tiene su color. La barra toca la línea justo cuando hay que apretar la tecla y su largo es lo que dura la nota.
"""

from __future__ import annotations

import bisect
import math

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from mcp_servers.tablaturas import dibujo as D

NEGRAS = {1, 3, 6, 8, 10}
SOLFEO = ("Do", "Do#", "Re", "Re#", "Mi", "Fa", "Fa#", "Sol", "Sol#", "La", "La#", "Si")
COLOR = {"d": (246, 181, 62), "i": (70, 200, 214)}         # mano derecha e izquierda
CLARO = {"d": (255, 224, 146), "i": (172, 244, 246)}


def manos(notas: list[dict]) -> None:
    """Agrega «mano»: «i» o «d». Busca, para toda la pieza a la vez, el reparto en que cada mano abarca poco y se mueve
    poco; a igualdad, las graves a la izquierda."""
    g: list[list[dict]] = []
    for q in sorted(notas, key=lambda q: (q["ini"], q["midi"])):
        if g and q["ini"] - g[-1][0]["ini"] < 0.05:
            g[-1].append(q)
        else:
            g.append([q])
    if not g:
        return

    def propio(ms: list[int], mano: str) -> float:
        if not ms:
            return 0.0
        largo = ms[-1] - ms[0]
        c = 0.0 if largo <= 12 else (largo - 12) * 1.2
        c += 2.5 * max(0, len(ms) - 5)
        m = sum(ms) / len(ms)
        return c + (max(0.0, m - 62) * 0.16 if mano == "i" else max(0.0, 58 - m) * 0.16)

    haz = [(0.0, 48.0, 69.0, 60.0, -1)]                     # (costo, mano izquierda, mano derecha, frontera, de cuál viene)
    atras = []
    for k, x in enumerate(g):
        x.sort(key=lambda q: q["midi"])
        ms = [q["midi"] for q in x]
        dt = max(0.05, x[0]["ini"] - g[k - 1][0]["ini"]) if k else 1.0
        peso = min(0.5, 0.06 / dt) + 0.05
        cambio = 0.9 * max(0.15, 1 - dt / 2)                # la misma tecla no cambia de mano sin un buen motivo
        mejor: dict[tuple, tuple] = {}
        for corte in range(len(ms) + 1):
            a, b = ms[:corte], ms[corte:]
            base = propio(a, "i") + propio(b, "d")
            ia, ib = (sum(a) / len(a) if a else None), (sum(b) / len(b) if b else None)
            for j, (c, pi, pd, lim, _) in enumerate(haz):
                lim2 = max(lim, a[-1] + 0.5) if a else lim
                lim2 = min(lim2, b[0] - 0.5) if b else lim2
                c += cambio * min(4, abs(lim2 - lim))
                n = (c + base + (abs(ia - pi) * peso if a else 0) + (abs(ib - pd) * peso if b else 0),
                     pi if ia is None else ia, pd if ib is None else ib, lim2, j, corte)
                clave = (round(n[1]), round(n[2]), round(lim2), corte)
                if clave not in mejor or n[0] < mejor[clave][0]:
                    mejor[clave] = n
        top = sorted(mejor.values())[:60]                   # varias ideas a la vez: la mejor se sabe unas notas después
        haz = [n[:5] for n in top]
        atras.append([(n[4], n[5]) for n in top])
    j = 0
    for x, v in zip(reversed(g), reversed(atras)):
        j, corte = v[j]
        for i, q in enumerate(x):
            q["mano"] = "i" if i < corte else "d"


class Escena:
    def __init__(self, notas: list[dict], duracion: float, titulo: str, artista: str = "", compases: list[float] | None = None,
                 formato: str = "horizontal", nota_pie: str = "", parte: str = "Piano"):
        self.receta = (__name__, (notas, duracion, titulo, artista, compases, formato, nota_pie, parte))
        self.W, self.H = W, H = D.FORMATOS[formato]
        self.k = k = min(W, H) / 1080
        self.titulo, self.artista, self.dur, self.nombre = titulo, artista, duracion, "%s (%s)" % (titulo, parte)
        prim = min((q["ini"] for q in notas), default=4.0)
        self.entrada = round(max(0.0, 4.2 - prim), 2)
        self.total = self.entrada + duracion + D.CIERRE
        if any("mano" not in q for q in notas):
            manos(notas)
        self.notas = sorted((dict(q, ini=q["ini"] + self.entrada, fin=max(q["fin"], q["ini"] + 0.07) + self.entrada) for q in notas),
                            key=lambda q: q["ini"])
        ult: dict[int, dict] = {}                            # la misma tecla repetida: que se vea el corte
        for q in self.notas:
            a = ult.get(q["midi"])
            if a and a["fin"] > q["ini"] - 0.035:
                a["fin"] = max(a["ini"] + 0.05, q["ini"] - 0.035)
            ult[q["midi"]] = q
        self.inis = [q["ini"] for q in self.notas]
        self.largo = max((q["fin"] - q["ini"] for q in self.notas), default=1) + 1.0
        self.compases = [b + self.entrada for b in compases or []]
        self._teclas(formato)
        d = np.diff(sorted({round(t, 2) for t in self.inis})) if len(self.inis) > 3 else np.array([0.3])
        d = d[d > 0.05]
        junto = float(np.percentile(d, 15)) if d.size else 0.3
        self.vel = float(np.clip(44 * k / junto, self.linea / 4.2, self.linea / (2.2 if formato == "horizontal" else 2.9)))
        self._fondo()
        det = parte + (" · " + nota_pie if nota_pie else "")
        self.portada = D.titulos(titulo, artista, det, W * 0.84, round(96 * k))
        self.t_port = max(2.6, min(3.4, prim + self.entrada - 1.0))
        usadas = {q["mano"] for q in self.notas}
        self.leyenda = [(D.letras(t, round(25 * k), CLARO[m], 700), m) for m, t in (("i", "Mano izquierda"), ("d", "Mano derecha")) if m in usadas]
        self.cierre = D.Cierre(W, H)

    # ── teclado ─────────────────────────────────────────────────────────────
    def _teclas(self, formato: str) -> None:
        W, H = self.W, self.H
        ms = [q["midi"] for q in self.notas] or [60]
        lo, hi = min(ms), max(ms)
        lo, hi = (lo - 1) // 12 * 12, (hi + 1) // 12 * 12 + 12     # de Do a Do
        meta = 48 if formato == "horizontal" else 24
        while hi - lo < meta:
            if (60 - lo <= hi - 60 or hi >= 108) and lo > 24:
                lo -= 12
            else:
                hi += 12
        lo, hi = max(21, lo), min(108, hi)
        self.lo, self.hi = lo, hi
        blancas = [m for m in range(lo, hi + 1) if m % 12 not in NEGRAS]
        ab = W / len(blancas)
        self.ab, self.an = ab, ab * 0.60
        self.alto = min(H * (0.235 if formato == "horizontal" else 0.20), ab * 6.2)
        self.linea = H - self.alto
        self.x: dict[int, tuple[float, float]] = {}
        for i, m in enumerate(blancas):
            self.x[m] = (i * ab, (i + 1) * ab)
        corre = {1: -0.10, 3: 0.10, 6: -0.13, 8: 0.0, 10: 0.13}
        for m in range(lo, hi + 1):
            if m % 12 in NEGRAS:
                c = self.x[m - 1][1] + corre[m % 12] * self.an
                self.x[m] = (c - self.an / 2, c + self.an / 2)
        s = 3
        w, h = W * s, int(round(self.alto)) * s
        hn = int(h * 0.63)

        def dibuja(blanca: str | None, negra: str | None) -> np.ndarray:
            """Teclado completo; con ``blanca``/``negra`` = mano, todas esas teclas apretadas y encendidas."""
            im = Image.new("RGB", (w, h), (12, 10, 20))
            d = ImageDraw.Draw(im)
            baja = int(h * 0.018)
            for m in blancas:
                a, b = self.x[m]
                caja = (int(a * s + 1.1 * s), -20 * s, int(b * s - 1.1 * s), h - int(4 * s) - (0 if blanca else baja))
                d.rounded_rectangle(caja, int(ab * s * 0.13), fill=COLOR[blanca] if blanca else (244, 241, 236))
                if not blanca:
                    d.rounded_rectangle((caja[0], caja[3] - int(h * 0.045), caja[2], caja[3]), int(ab * s * 0.13), fill=(214, 208, 205))
                    d.rectangle((caja[0], caja[3] - int(h * 0.060), caja[2], caja[3] - int(h * 0.030)), fill=(244, 241, 236))
            arr = np.asarray(im, np.float32).copy()
            y = np.linspace(0, 1, h, dtype=np.float32)[:, None, None]
            if blanca:
                arr = arr * (0.62 + 0.38 * y) + np.array(CLARO[blanca], np.float32) * (0.30 * y ** 2)
            else:
                arr *= 0.80 + 0.20 * np.clip(y * 2.2, 0, 1)
            so = Image.new("L", (w, h), 0)
            ds = ImageDraw.Draw(so)
            for m in range(lo, hi + 1):
                if m % 12 in NEGRAS:
                    a, b = self.x[m]
                    ds.rectangle((a * s, 0, b * s + 5 * s, hn + 6 * s), fill=150)
            so = np.asarray(so.filter(ImageFilter.GaussianBlur(4 * s)), np.float32)[..., None] / 255
            im = Image.fromarray(np.clip(arr * (1 - so * 0.75), 0, 255).astype(np.uint8))
            d = ImageDraw.Draw(im)
            for m in range(lo, hi + 1):
                if m % 12 not in NEGRAS:
                    continue
                a, b = self.x[m]
                a, b, r = a * s, b * s, self.an * s * 0.13
                base, cima = ((26, 23, 34), (58, 53, 70)) if not negra else (tuple(int(c * 0.50) for c in COLOR[negra]), COLOR[negra])
                f = hn if not negra else hn - int(h * 0.012)
                d.rounded_rectangle((a, -20 * s, b, hn), r, fill=(8, 7, 12))
                d.rounded_rectangle((a + 0.6 * s, -20 * s, b - 0.6 * s, f - 1 * s), r, fill=base)
                lado = self.an * s * 0.14
                d.rounded_rectangle((a + lado, -20 * s, b - lado, f - (h * 0.060 if not negra else h * 0.035)), r, fill=cima)
            return np.asarray(im.resize((W, int(round(self.alto))), Image.LANCZOS), np.float32)
        self.base = dibuja(None, None)
        self.on = {(m, n): None for m in "id" for n in (0, 1)}
        for m in "id":
            self.on[m, 0], self.on[m, 1] = dibuja(m, None), dibuja(None, m)
        hh = self.base.shape[0]
        self.hn = int(round(hn / s))
        ngr = np.zeros((hh, W), np.float32)
        for m in range(lo, hi + 1):
            if m % 12 in NEGRAS:
                a, b = self.x[m]
                ngr[:self.hn, max(0, int(a)):int(math.ceil(b))] = 1
        self.libre = 1 - ngr
        f = round(min(21 * self.k, ab * 0.42))
        for m in blancas:
            if m % 12 == 0 and ab > 20:
                D.centrar_f(self.base, D.letras("Do%d" % (m // 12 - 1), f, (120, 112, 128), 700, sombra=0), sum(self.x[m]) / 2, hh * 0.86)

    def _fondo(self) -> None:
        im = np.asarray(D.degradado(self.W, self.H), np.float32) * 0.86
        for m in range(self.lo, self.hi + 1):                # guías: una por octava, y franjas bajo las teclas negras
            a, b = self.x[m]
            if m % 12 in NEGRAS:
                im[:, max(0, int(a)):int(b)] *= 0.93
            elif m % 12 == 0 and a > 2:
                im[:, int(a):int(a) + 2] += 20
        self.fondo = np.clip(im, 0, 255).astype(np.uint8)

    # ── un cuadro ───────────────────────────────────────────────────────────
    def cuadro(self, t: float) -> np.ndarray:
        W, H, k, L = self.W, self.H, self.k, self.linea
        img = self.fondo.copy()
        fin = self.entrada + self.dur
        if t >= fin + 0.35:
            self.cierre.dibujar(img, t - fin)
            return img
        vis = D.suave(t / 0.5) * (1 - D.suave((t - fin) / 0.35))
        Li = int(math.ceil(L))
        arriba = img[:Li]                                   # las barras se recortan en la línea
        b = t + L / self.vel
        for c in self.compases[bisect.bisect_left(self.compases, t):bisect.bisect_right(self.compases, b)]:
            y = L - (c - t) * self.vel
            D.rect_suave(arriba, 0, y - 1, W, y + 1, 0, (210, 200, 240), 0.16 * vis * D.suave(y / (H * 0.12)))
        i0, i1 = bisect.bisect_left(self.inis, t - self.largo), bisect.bisect_right(self.inis, b + 0.2)
        suenan: list[tuple[dict, float, float]] = []
        port = D.suave((t - 0.25) / 0.5) * (1 - D.suave((t - self.t_port) / 0.6))
        for q in sorted(self.notas[i0:i1], key=lambda q: q["midi"] % 12 in NEGRAS):
            v, s = t - q["ini"], t - q["fin"]
            if s > 0.9:
                continue
            if v >= 0:
                e = D.sale(v / 0.05) * (1 - D.suave(s / 0.16))
                if e > 0.005 or v < 0.9:
                    suenan.append((q, e, v))
            if s >= 0:
                continue
            negra, m = q["midi"] % 12 in NEGRAS, q["mano"]
            x0, x1 = self.x[q["midi"]]
            y1, y0 = L + v * self.vel, L - (q["fin"] - t) * self.vel
            if y1 < 0:
                continue
            m0 = 1.5 * k if negra else max(1.5, self.ab * 0.09)
            op = vis * (0.25 + 0.75 * D.suave(y1 / (H * 0.13)))
            viva = 1.0 if v >= 0 else 0.0
            col = COLOR[m] if not negra else tuple(c * 0.74 for c in COLOR[m])
            col = D.mezcla(col, CLARO[m], 0.45 * viva)
            r = min(9 * k, (x1 - x0) * 0.24)
            D.rect_suave(arriba, x0 + m0, y0 + 1, x1 - m0, y1 - 1 if v < 0 else L + 12, r, col, op * (0.55 if q.get("duda") and not viva else 1),
                         halo=10 * k, halo_op=0.20 + 0.45 * viva, arriba=D.mezcla(col, CLARO[m], 0.35))
            an = x1 - x0 - 2 * m0
            tx = SOLFEO[q["midi"] % 12]
            f = round(min(26 * k, an * 0.62))
            if f >= 11 and v < 0.25 and y1 - y0 > f * 1.25:
                while f > 11 and D.ancho(tx, f, 800) > an * 0.92:
                    f -= 1
                if D.ancho(tx, f, 800) <= an * 1.02:
                    D.centrar(arriba, D.letras(tx, f, (30, 20, 12) if m == "d" else (6, 32, 38), 800, sombra=0), (x0 + x1) / 2,
                              min(y1, L) - f * 0.85, op * (1 - D.suave(v / 0.25)))
        for q, e, v in suenan:                              # haz de luz y chispas al tocar
            x0, x1 = self.x[q["midi"]]
            cx, c = (x0 + x1) / 2, CLARO[q["mano"]]
            z = D._zona(arriba, cx, L, 120 * k)
            if z and e > 0.01:
                a = np.exp(-(np.abs(z[2]) / (26 * k + self.ab * 0.3)) ** 1.5) * np.exp(z[3] / (46 * k))
                D.sumar(arriba, z, a * (0.50 + 0.55 * math.exp(-v * 9)) * e * vis, c)
            self._chispas(arriba, q, v, cx, c, vis)
        self._teclado(img, suenan, vis)
        if port > 0.01:
            img[:Li] = (img[:Li] * (1 - 0.50 * port)).astype(np.uint8)
            alto = sum(a for _, a in self.portada)
            yy = L * 0.46 - alto / 2
            for j, (c, a) in enumerate(self.portada):
                u = D.sale((t - 0.25 - 0.10 * j) / 0.8)
                D.centrar(img, c, W / 2, yy + a / 2 + (1 - u) * 46 * k, port * min(1, u * 1.2))
                yy += a
        elif vis > 0 and t < self.t_port + 7:                # qué color es cada mano, al empezar
            o = D.suave((t - self.t_port - 0.6) / 0.4) * (1 - D.suave((t - self.t_port - 6) / 0.8)) * vis
            for j, (c, m) in enumerate(self.leyenda):
                y = (38 + 40 * j) * k
                D.rect_suave(img, 30 * k, y - 8 * k, 46 * k, y + 8 * k, 5 * k, COLOR[m], o)
                D.pegar(img, c, 58 * k - 13 * k, y - c.shape[0] / 2, o)
        p = (t - self.entrada) / self.dur
        D.rect_suave(img, 0, 0, W * max(0.0, min(1.0, p)), 5 * k, 0, D.ORO, 0.85 * vis)
        return img

    def _teclado(self, img, suenan, vis: float) -> None:
        y0 = self.H - self.base.shape[0]
        kb = self.base.copy()
        for negra in (False, True):
            for q, e, v in suenan:
                if (q["midi"] % 12 in NEGRAS) != negra or e <= 0.01:
                    continue
                a, b = self.x[q["midi"]]
                a, b = max(0, int(a)), min(self.W, int(math.ceil(b)))
                h = self.hn if negra else kb.shape[0]
                o = self.on[q["mano"], int(negra)][:h, a:b]
                m = e if negra else (self.libre[:h, a:b] * e)[..., None]
                kb[:h, a:b] += (o - kb[:h, a:b]) * m
        y = np.arange(14, dtype=np.float32)[:, None, None]  # sombra bajo la línea
        kb[:14] *= 0.35 + 0.65 * y / 14
        img[y0:] = np.clip(img[y0:] * (1 - vis) + kb * vis + 0.5, 0, 255).astype(np.uint8)
        D.rect_suave(img, 0, self.linea - 2 * self.k, self.W, self.linea + 1.5 * self.k, 0, (255, 236, 200), 0.75 * vis, halo=9 * self.k, halo_op=0.28)

    def _chispas(self, img, q, v: float, cx: float, c, vis: float) -> None:
        if v > 0.85 or vis < 0.5:
            return
        g = np.random.default_rng(int(q["ini"] * 1000) * 131 + q["midi"])
        n = 7 + int(6 * q.get("fuerza", 0.5))
        vx, vy, vida, tam = g.normal(0, 70, n), -g.uniform(150, 430, n), g.uniform(0.35, 0.85, n), g.uniform(1.3, 3.0, n)
        for a, b, d, r in zip(vx, vy, vida, tam):
            if v >= d:
                continue
            x, y = cx + a * v * self.k, self.linea + (b * v + 330 * v * v) * self.k
            z = D._zona(img, x, y, r * self.k * 3 + 1)
            if z:
                D.sumar(img, z, np.exp(-(z[2] ** 2 + z[3] ** 2) / (r * self.k) ** 2) * (1 - v / d) * vis, c)

    def liberar(self, t: float) -> None:
        pass
