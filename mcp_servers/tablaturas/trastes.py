"""
trastes.py - RUFFS tablaturas: en qué cuerda y traste se toca cada nota.

Una misma nota se puede pisar en varios lugares del mástil. Se prueban todas las formas posibles de cada acorde
y se elige el camino completo más cómodo (Viterbi): poco movimiento de la mano, dedos que alcanzan y, a igualdad,
las posiciones que usa la mayoría (cuerdas al aire y primeros trastes).
"""

from __future__ import annotations

import math
from functools import lru_cache
from itertools import combinations
from typing import Optional

JUNTAS = 0.045                                             # s: notas que empiezan a la vez = acorde
NOMBRES = ("Do", "Do#", "Re", "Re#", "Mi", "Fa", "Fa#", "Sol", "Sol#", "La", "La#", "Si")
LETRAS = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")

# de la cuerda más grave a la más aguda (MIDI)
AFINACIONES: dict[str, dict[str, tuple[int, ...]]] = {
    "guitarra": {
        "estándar": (40, 45, 50, 55, 59, 64), "drop D": (38, 45, 50, 55, 59, 64), "medio tono abajo": (39, 44, 49, 54, 58, 63),
        "drop C#": (37, 44, 49, 54, 58, 63), "un tono abajo": (38, 43, 48, 53, 57, 62), "drop C": (36, 43, 48, 53, 57, 62),
        "un tono y medio abajo": (37, 42, 47, 52, 56, 61), "drop B": (35, 42, 47, 52, 56, 61), "dos tonos abajo": (36, 41, 46, 51, 55, 60)},
    "bajo": {
        "estándar": (28, 33, 38, 43), "drop D": (26, 33, 38, 43), "medio tono abajo": (27, 32, 37, 42), "drop C#": (25, 32, 37, 42),
        "un tono abajo": (26, 31, 36, 41), "drop C": (24, 31, 36, 41), "5 cuerdas": (23, 28, 33, 38, 43)},
}
TRASTES = {"guitarra": 22, "bajo": 20}


def nombre_nota(m: int) -> str:
    return "%s%d" % (LETRAS[m % 12], m // 12 - 1)


def afinacion_de(texto: str, instrumento: str) -> tuple[str, tuple[int, ...]]:
    """«estándar», «drop D» o las notas de grave a aguda: «D2 A2 D3 G3 B3 E4»."""
    t = (texto or "").strip()
    for n, a in AFINACIONES[instrumento].items():
        if t.lower().replace("estandar", "estándar") == n.lower():
            return n, a
    notas = []
    for p in t.replace(",", " ").split():
        b = p[:-1].upper().replace("♯", "#")
        b = {"DB": "C#", "EB": "D#", "GB": "F#", "AB": "G#", "BB": "A#"}.get(b, b)
        if b not in LETRAS or not p[-1:].isdigit():
            raise ValueError("Afinación no válida: «%s». Usa %s, o las notas de grave a aguda: «D2 A2 D3 G3 B3 E4»."
                             % (t[:40], ", ".join(AFINACIONES[instrumento])))
        notas.append(LETRAS.index(b) + 12 * (int(p[-1]) + 1))
    if len(notas) not in ((6,) if instrumento == "guitarra" else (4, 5)) or notas != sorted(notas):
        raise ValueError("La afinación debe tener %s notas, de grave a aguda." % ("6" if instrumento == "guitarra" else "4 o 5"))
    return t, tuple(notas)


def afinacion_probable(notas: list[dict], instrumento: str) -> str:
    """La estándar, salvo que se toquen varias notas más graves de lo que permite; entonces, la más alta que alcance y
    que deje más notas en cuerdas al aire."""
    if not notas:
        return "estándar"
    peso: dict[int, float] = {}
    for q in notas:
        peso[q["midi"]] = peso.get(q["midi"], 0) + min(1.0, q["fin"] - q["ini"]) * (0.3 + q.get("seguro", 1))
    total = sum(peso.values())

    def faltan(af) -> float:
        return sum(v for m, v in peso.items() if m < af[0]) / total
    todas = AFINACIONES[instrumento]
    if faltan(todas["estándar"]) < 0.015:
        return "estándar"

    def puntos(n: str) -> float:
        af = todas[n]
        aire = sum(peso.get(m, 0) for m in af) / total
        return -12 * faltan(af) + 0.6 * aire + peso.get(af[0], 0) / total - 0.05 * (todas["estándar"][-1] - af[-1])
    return max(todas, key=puntos)


@lru_cache(maxsize=20000)
def formas(midis: tuple[int, ...], afin: tuple[int, ...], trastes: int, cejilla: int = 0) -> tuple:
    """Todas las formas de tocar esas notas a la vez: ((cuerda, traste), …), costo propio y posición de la mano."""
    out = []

    def sigue(i: int, usadas: tuple, puestas: tuple) -> None:
        if i == len(midis):
            pis = [t for _, t in puestas if t > cejilla]
            costo = 0.0
            pos: Optional[float] = None
            if pis:
                a, b = min(pis), max(pis)
                ancho = b - a
                if ancho > (4 if a < 10 else 5):
                    return
                # dedos: los que están en el traste más bajo se pueden tapar con cejilla
                dedos = len(pis) - max(0, pis.count(a) - 1)
                if dedos > 4:
                    return
                costo += 0.35 * max(0, ancho - 2) ** 1.5 + 0.12 * (len(pis) - 1) + 0.045 * a + (0.5 if a > 12 else 0)
                pos = a + (0 if ancho >= 3 else -0.0)
            cs = sorted(c for c, _ in puestas)
            costo += 0.3 * sum(y - x - 1 for x, y in zip(cs, cs[1:]))           # cuerdas saltadas en medio
            costo -= 0.10 * sum(1 for _, t in puestas if t == cejilla)
            out.append((tuple(sorted(puestas)), costo, pos))
            return
        for c, aire in enumerate(afin):
            t = midis[i] - aire
            if c not in usadas and cejilla <= t <= trastes:
                sigue(i + 1, usadas + (c,), puestas + ((c, t),))
    sigue(0, (), ())
    out.sort(key=lambda f: f[1])
    return tuple(out[:24])


def agrupar(notas: list[dict]) -> list[list[dict]]:
    g: list[list[dict]] = []
    for q in sorted(notas, key=lambda q: (q["ini"], q["midi"])):
        if g and q["ini"] - g[-1][0]["ini"] <= JUNTAS:
            if not any(p["midi"] == q["midi"] for p in g[-1]):
                g[-1].append(q)
        else:
            g.append([q])
    return g


def _tocable(g: list[dict], afin, trastes) -> tuple[list[dict], tuple]:
    """Si el acorde no se puede pisar, sobran notas (armónicos que la IA tomó por notas): se quita la menos segura."""
    g = [q for q in g if afin[0] <= q["midi"] <= afin[-1] + trastes]
    g = sorted(g, key=lambda q: -q.get("seguro", 1) * (0.4 + q.get("fuerza", 1)))[:len(afin)]
    for n in range(len(g), 0, -1):
        for elegidas in ([tuple(range(n))] if n == len(g) else
                         sorted(combinations(range(len(g)), n), key=lambda c: -sum(g[i].get("seguro", 1) for i in c))[:12]):
            q = sorted((g[i] for i in elegidas), key=lambda q: q["midi"])
            f = formas(tuple(p["midi"] for p in q), afin, trastes)
            if f:
                return q, f
    return [], ()


def digitar(notas: list[dict], afin: tuple[int, ...], trastes: int, fijas: Optional[dict[int, tuple[int, int]]] = None) -> list[dict]:
    """Agrega «cuerda» (0 = la más grave) y «traste» a cada nota. Las que no caben en la mano se descartan."""
    pasos = []
    for g in agrupar(notas):
        q, f = _tocable(g, afin, trastes)
        if q:
            fj = {p["midi"]: p["fija"] for p in q if p.get("fija")}
            if fj:                                          # el usuario dijo dónde se toca
                f2 = tuple(x for x in f if all(tuple(fj.get(afin[c] + t, (c, t))) == (c, t) for c, t in x[0]))
                if not f2:
                    f2 = tuple(x for x in formas(tuple(p["midi"] for p in q), afin, 24)
                               if all(tuple(fj.get(afin[c] + t, (c, t))) == (c, t) for c, t in x[0]))
                f = f2 or f
            pasos.append((q, f))
    if not pasos:
        return []
    # estado = (forma, posición de la mano heredada si todo es al aire)
    capa = [(f[1], f[2] if f[2] is not None else 1.0, -1) for f in pasos[0][1]]
    atras = [[-1] * len(capa)]
    for k in range(1, len(pasos)):
        q, fs = pasos[k]
        ant = pasos[k - 1]
        dt = max(0.03, q[0]["ini"] - ant[0][0]["ini"])
        apuro = min(2.2, 0.45 / dt) + 0.25                  # cambiar de posición cuesta más si hay poco tiempo
        nueva, vuelta = [], []
        for forma, costo, pos in fs:
            mejor = (math.inf, 1.0, -1)
            for j, (c0, p0, _) in enumerate(capa):
                p = p0 if pos is None else pos
                d = abs(p - p0)
                mov = 0.0 if d <= 0 else (0.10 * d if d <= 2 else 0.2 + 0.28 * (d - 2)) * apuro
                fa = ant[1][j][0]
                if pos is None and p0 > 4.5:                # cuerda al aire con la mano arriba: incómoda y suena distinta
                    mov += 0.13 * (p0 - 3)
                if len(forma) == 1 and len(fa) == 1:        # melodía: mejor no saltar cuerdas
                    mov += 0.06 * abs(forma[0][0] - fa[0][0])
                elif forma == fa:
                    mov -= 0.15
                if c0 + mov < mejor[0]:
                    mejor = (c0 + mov, p, j)
            nueva.append((mejor[0] + costo, mejor[1], mejor[2]))
            vuelta.append(mejor[2])
        capa = nueva
        atras.append(vuelta)
    j = min(range(len(capa)), key=lambda i: capa[i][0])
    out: list[dict] = []
    for k in range(len(pasos) - 1, -1, -1):
        q, fs = pasos[k]
        lugar = {afin[c] + t: (c, t) for c, t in fs[j][0]}
        ini = min(p["ini"] for p in q)
        for p in q:
            c, t = lugar[p["midi"]]
            out.append(dict(p, ini=ini if p["ini"] - ini < 0.03 else p["ini"], cuerda=c, traste=t))
        j = atras[k][j]
    out.sort(key=lambda p: (p["ini"], p["cuerda"]))
    ult: dict[int, dict] = {}
    for p in out:                                           # una cuerda da una sola nota a la vez
        a = ult.get(p["cuerda"])
        if a and a["fin"] > p["ini"]:
            a["fin"] = max(a["ini"] + 0.03, p["ini"])
        ult[p["cuerda"]] = p
    return out


def ligados(notas: list[dict]) -> None:
    """Marca «h» (hammer-on) y «p» (pull-off): misma cuerda, sin silencio en medio y con un ataque claramente más suave.
    Es una estimación a partir del sonido: solo se marca cuando es evidente."""
    por: dict[int, list[dict]] = {}
    juntas: dict[float, int] = {}
    for q in notas:
        q.pop("liga", None)
        juntas[round(q["ini"], 3)] = juntas.get(round(q["ini"], 3), 0) + 1
        por.setdefault(q["cuerda"], []).append(q)
    for fila in por.values():
        for a, b in zip(fila, fila[1:]):
            d = b["traste"] - a["traste"]
            if not d or abs(d) > 4 or min(a["traste"], b["traste"]) < 0 or juntas[round(b["ini"], 3)] > 1:
                continue
            if b["ini"] - a["ini"] > 0.28 or b["ini"] - a["fin"] > 0.03:
                continue
            if b.get("fuerza", 1) < 0.80 * a.get("fuerza", 1):
                b["liga"] = "h" if d > 0 else "p"


def sin_choques(notas: list[dict], minimo: float = 0.07) -> list[dict]:
    """Dos notas en la misma cuerda con menos de ``minimo`` segundos no se alcanzan a tocar: queda la más segura."""
    out: list[dict] = []
    ult: dict[int, int] = {}
    for q in notas:
        i = ult.get(q["cuerda"])
        if i is not None and q["ini"] - out[i]["ini"] < minimo * (1.35 if q["midi"] == out[i]["midi"] else 1):
            if q.get("seguro", 0) > out[i].get("seguro", 0):
                out[i] = q
            continue
        ult[q["cuerda"]] = len(out)
        out.append(q)
    return sorted(out, key=lambda q: (q["ini"], q["midi"]))


def limpiar(notas: list[dict], instrumento: str) -> list[dict]:
    """Quita lo que casi seguro no es una nota: fuera de rango, brevísimas y flojas, y armónicos de otra que suena a la vez."""
    lo, hi = {"guitarra": (35, 88), "bajo": (23, 67), "piano": (21, 108)}[instrumento]
    ns = [q for q in notas if lo <= q["midi"] <= hi and (q["fin"] - q["ini"] >= 0.045 or q.get("seguro", 1) > 0.6)]
    out = []
    for g in agrupar(ns):
        if instrumento == "bajo" and len(g) > 1:            # el bajo toca casi siempre una nota
            g = sorted(g, key=lambda q: -q["seguro"] * (0.5 + q["fuerza"]) * (1.25 if q["midi"] == min(p["midi"] for p in g) else 1))[:1]
        fuerte = max(q["fuerza"] for q in g)
        for q in g:
            armonico = any(q["midi"] - p["midi"] in (12, 19, 24, 28, 31) and q["fuerza"] < 0.55 * p["fuerza"]
                           and q["seguro"] < 0.75 * p["seguro"] for p in g)
            if not armonico and q["fuerza"] >= 0.25 * fuerte:
                out.append(q)
    return out


def texto(notas: list[dict], afin: tuple[int, ...], compases: list[float], duracion: float, columnas: int = 16, por_linea: int = 4) -> str:
    """Tablatura en texto, con ``columnas`` divisiones por compás."""
    if not notas:
        return "(sin notas)"
    n = len(afin)
    marcas = [b for b in compases if b < duracion] or [0.0]
    if marcas[0] > 0.3:
        marcas.insert(0, max(0.0, marcas[0] - (marcas[1] - marcas[0] if len(marcas) > 1 else 2.0)))
    marcas.append(max(duracion, marcas[-1] + 0.5))
    bloques = []
    for a, b in zip(marcas, marcas[1:]):
        cel: list[dict[int, str]] = [{} for _ in range(columnas)]
        for q in notas:
            if a - 1e-6 <= q["ini"] + 0.02 < b:
                k = min(columnas - 1, max(0, int(round((q["ini"] - a) / (b - a) * columnas))))
                while k < columnas - 1 and q["cuerda"] in cel[k]:
                    k += 1
                cel[k][q["cuerda"]] = (q.get("liga") or "") + str(q["traste"])
        filas = [""] * n
        for c in cel:
            w = max([len(v) for v in c.values()], default=1) + 1
            for s in range(n):
                filas[s] += c.get(s, "").ljust(w, "-")
        bloques.append((a, filas))
    et = [LETRAS[m % 12] for m in afin]
    et[-1] = et[-1].lower() if n == 6 else et[-1]
    out = []
    for i in range(0, len(bloques), por_linea):
        g = bloques[i:i + por_linea]
        if not any(any(ch.isdigit() for ch in f) for _, fs in g for f in fs):
            continue
        out.append("[%d:%02d] compás %d" % (g[0][0] // 60, g[0][0] % 60, i + 1))
        for s in range(n - 1, -1, -1):
            out.append(et[s].ljust(2) + "|" + "|".join(fs[s] for _, fs in g) + "|")
        out.append("")
    return "\n".join(out)

