"""
alinear.py - RUFFS karaoke: en qué instante se canta cada letra (alineación forzada CTC).

Un reconocedor acústico (wav2vec 2.0) da, 50 veces por segundo, la probabilidad de cada
letra del alfabeto. Con la letra ya conocida se busca el camino más probable que la recorre
entera (Viterbi). Dos ayudas para el canto:

* comodines entre versos, que absorben gritos, coros y «uh, yeah» que no están escritos;
* anclas: lo que oyó Whisper (y los tiempos de LRCLIB si calzan) acotan dónde puede estar
  cada palabra, para que un estribillo repetido no se vaya al otro extremo de la canción.

Todo con numpy y onnxruntime en la CPU.
"""

from __future__ import annotations

import json
import unicodedata
from typing import Any, Callable, Optional

import numpy as np

SR = 16000
FR = 50                      # marcos por segundo del modelo
SALTO = 320
COMODIN = -1.5               # costo por marco de «aquí se canta algo que no está en la letra»
FUERA = -12.0                # castigo por marco fuera de la ventana de las anclas
SILENCIO = -5.0              # castigo de poner una letra donde no hay voz
ADELANTO = 0.02              # s; los picos CTC llegan 0-0,03 s tarde (medido con JamendoLyrics)


def modelos_para(idioma: str) -> list[str]:
    """Modelos con los que se sincroniza ese idioma (hoy, uno para todos: gana o empata a los de un solo idioma)."""
    return ["sincronia"]


class Acustico:
    def __init__(self, modelo: str, vocab: str, hilos: int = 4, normaliza: bool = False):
        import onnxruntime as ort

        o = ort.SessionOptions()
        o.intra_op_num_threads = hilos
        o.log_severity_level = 3
        self.s = ort.InferenceSession(modelo, o, providers=["CPUExecutionProvider"])
        self.entrada = self.s.get_inputs()[0].name
        with open(vocab, encoding="utf-8") as f:
            self.v = json.load(f)
        self.normaliza = normaliza

    def emisiones(self, x: np.ndarray, avance: Optional[Callable[[float], None]] = None, ventana: int = 24, ctx: int = 3,
                  extra: str = ""):
        """x: mono 16 kHz. Devuelve {letra: log-prob por marco}, con «_» = nada / espacio y «?» = cualquier letra."""
        base = "abcdefghijklmnopqrstuvwxyzáéíóúñüàèìòùâêîôûäëïöçãõ'"
        letras = [c for c in base + "".join(sorted(set(extra.lower()) - set(base))) if c in self.v and c != "|"]
        idx = [self.v[c] for c in letras]
        partes = []
        n, a = len(x), 0
        paso = ventana * SR
        while a < n:
            i, j = max(0, a - ctx * SR), min(n, a + paso + ctx * SR)
            y = x[i:j].astype(np.float32)
            if len(y) < SR:
                y = np.pad(y, (0, SR - len(y)))
            if self.normaliza:
                y = (y - y.mean()) / (y.std() + 1e-6)
            l = self.s.run(None, {self.entrada: y[None]})[0][0]
            m = l.max(-1, keepdims=True)
            l = l - m - np.log(np.exp(l - m).sum(-1, keepdims=True))
            f0 = (a - i) // SALTO
            k = max(1, (min(n, a + paso) - a) // SALTO)
            q = l[f0:f0 + k]
            if len(q) < k:
                q = np.pad(q, ((0, k - len(q)), (0, 0)), mode="edge")
            partes.append(np.column_stack([np.logaddexp(q[:, self.v["<pad>"]], q[:, self.v["|"]]), q[:, idx]]))
            a += paso
            if avance:
                avance(min(1.0, a / n))
        E = np.concatenate(partes).astype(np.float32)
        return {"_": E[:, 0], "?": E[:, 1:].max(1) - 0.7, **{c: E[:, k + 1] for k, c in enumerate(letras)}}


def mezclar(lista: list[dict]) -> dict:
    """Promedia en probabilidad las emisiones de varios modelos (letras que falten en uno: su versión sin tilde)."""
    if len(lista) == 1:
        return lista[0]
    n = min(len(e["_"]) for e in lista)
    out = {}
    for c in set().union(*lista):
        cols = []
        for e in lista:
            q = e.get(c)
            if q is None:
                q = e.get(unicodedata.normalize("NFD", c)[0])
            if q is not None:
                cols.append(q[:n])
        out[c] = np.logaddexp.reduce(np.stack(cols), 0) - np.float32(np.log(len(cols)))
    return out


_VOCAL = {"a": "áàâãä", "e": "éèêë", "i": "íìîï", "o": "óòôõö", "u": "úùûü"}


def _columna(E: dict, c: str) -> np.ndarray:
    base = unicodedata.normalize("NFD", c)[0]
    opciones = [E[k] for k in {c, base, *_VOCAL.get(base, "")} if k in E]
    return np.maximum.reduce(opciones) if opciones else E["?"]


def letras_de(palabra: str) -> list[tuple[int, str]]:
    """[(posición en la palabra, letra minúscula)] de lo que suena; números y signos raros quedan como «?»."""
    out = []
    for i, ch in enumerate(palabra):
        c = unicodedata.normalize("NFC", ch.lower())[:1]
        if c.isalpha():
            out.append((i, c))
        elif c.isdigit():
            out += [(i, "?")] * 3
    return out or [(0, "?")]


def voz_activa(v: np.ndarray, sr: int = SR, marcos: Optional[int] = None) -> np.ndarray:
    """Nivel de la voz por marco, en dB respecto de su parte fuerte."""
    n = sr // FR
    k = len(v) // n
    r = np.sqrt((v[:k * n].reshape(k, n) ** 2).mean(1) + 1e-12)
    ref = np.percentile(r, 95) + 1e-9
    db = 20 * np.log10(r / ref + 1e-6)
    if marcos is not None:
        db = np.pad(db[:marcos], (0, max(0, marcos - len(db))), constant_values=-90)
    return db.astype(np.float32)


def alinear(E: dict, versos: list[list[str]], nivel: Optional[np.ndarray] = None,
            ventanas: Optional[list[tuple[float, float]]] = None) -> list[dict[str, Any]]:
    """``versos``: listas de palabras. ``ventanas``: (desde, hasta) en segundos permitido para cada palabra.
    Devuelve por palabra {ini, fin, letras:[(posición, t)], seguro}. Lanza ValueError si no cabe."""
    T = len(E["_"])
    cols: list[np.ndarray] = []
    ids: dict[str, int] = {}

    def col(c: str) -> int:
        if c not in ids:
            cols.append(E["_"] if c == "_" else np.full(T, COMODIN, np.float32) if c == "*" else
                        E["?"] if c == "?" else _columna(E, c))
            ids[c] = len(cols) - 1
        return ids[c]

    st, dueno, pos, tipo = [], [], [], []                 # tipo: 0 nada, 1 letra, 2 comodín

    def poner(c, w, p, k):
        st.append(col(c)); dueno.append(w); pos.append(p); tipo.append(k)

    poner("_", -1, 0, 0); poner("*", -1, 0, 2); poner("_", -1, 0, 0)
    w = 0
    for verso in versos:
        for palabra in verso:
            for p, c in letras_de(palabra):
                poner(c, w, p, 1)
                poner("_", w, 0, 0)
            w += 1
        poner("*", -1, 0, 2); poner("_", -1, 0, 0)
    n_pal = w
    st, tipo, dueno_a = np.array(st), np.array(tipo), np.array(dueno)
    S = len(st)
    if (tipo == 1).sum() > T:
        raise ValueError("La letra es más larga que la canción.")
    M = np.stack(cols, 1).astype(np.float32)
    if nivel is not None:
        castigo = np.where(nivel[:T] < -38, SILENCIO, 0).astype(np.float32)
        for c, i in ids.items():
            if c not in "_*":
                M[:, i] += castigo
    es_letra = tipo == 1
    if ventanas is not None:
        v0 = np.full(S, -1, np.int64); v1 = np.full(S, T + 1, np.int64)
        for s in np.flatnonzero(es_letra):
            a, b = ventanas[dueno[s]]
            v0[s], v1[s] = int(a * FR), int(b * FR)
    # saltos permitidos: +1 siempre; +2 sobre el «nada» entre letras distintas; +2 / +3 para saltar el comodín
    s2 = np.zeros(S, bool); s4 = np.zeros(S, bool)
    s2[2:] = ((tipo[2:] != 0) & (st[2:] != st[:-2])) | ((tipo[2:] == 0) & (tipo[1:-1] == 2))
    s4[4:] = (tipo[4:] == 1) & (tipo[2:-2] == 2) & (st[4:] != st[:-4])
    NO = np.float32(-1e9)
    d = np.full(S, NO, np.float32)
    d[0], d[1], d[2] = M[0, st[0]], M[0, st[1]], M[0, st[2]]
    if S > 3:
        d[3] = M[0, st[3]]
    atras = np.zeros((T, S), np.uint8)
    saltos = np.array([0, 1, 2, 4])
    eje = np.arange(S)
    c = np.full((4, S), NO, np.float32)
    for t in range(1, T):
        c[0] = d
        c[1, 1:] = d[:-1]
        c[2, 2:] = np.where(s2[2:], d[:-2], NO)
        c[3, 4:] = np.where(s4[4:], d[:-4], NO)
        k = c.argmax(0)
        atras[t] = saltos[k]
        d = c[k, eje] + M[t, st]
        if ventanas is not None:
            d = d + np.where((t < v0) | (t > v1), np.float32(FUERA), np.float32(0))
    s = max(range(max(0, S - 4), S), key=lambda q: d[q])
    camino = np.zeros(T, np.int64)
    for t in range(T - 1, -1, -1):
        camino[t] = s
        s -= int(atras[t, s])
    out: list[Any] = [None] * n_pal
    ult = -1
    for t in range(T):
        s = int(camino[t])
        if tipo[s] != 1:
            continue
        q = dueno[s]
        r = out[q]
        if r is None:
            r = out[q] = {"t0": t, "t1": t, "letras": [], "p": []}
        r["t1"] = t
        if s != ult:
            r["letras"].append((pos[s], t / FR))
            r["p"].append(float(M[t, st[s]]))
            ult = s
        else:
            r["p"][-1] = max(r["p"][-1], float(M[t, st[s]]))
    for i, r in enumerate(out):
        if r is None:                                      # no debería pasar: todas las letras son obligatorias
            t = out[i - 1]["fin"] if i else 0.0
            out[i] = {"ini": t, "fin": t + 0.1, "letras": [], "seguro": 0.0}
        else:
            out[i] = {"ini": r["t0"] / FR, "fin": (r["t1"] + 1) / FR, "letras": r["letras"],
                      "seguro": round(float(np.exp(np.mean(np.maximum(r["p"], -8)))), 3)}
    return out


def _juntar(p: dict, texto: str, nivel: np.ndarray) -> None:
    """Una palabra partida en dos: el alineador a veces deja su primera (o última) letra lejos del resto, sobre un
    ruido o el final del verso anterior. Solo se estira de verdad una vocal, y sin silencio en medio."""
    ls = p["letras"]
    for i in range(len(ls) - 1):
        a, b = ls[i][1], ls[i + 1][1]
        if b - a < 0.6:
            continue
        c = unicodedata.normalize("NFD", texto[ls[i][0]].lower())[0] if ls[i][0] < len(texto) else ""
        tramo = nivel[int(a * FR) + 3:int(b * FR)]
        mudo = len(tramo) and float(np.mean(tramo < -26)) * (b - a) > 0.25
        if c in "aeiouy" and not mudo:
            continue
        if i + 1 <= len(ls) - i - 1:                       # lo suelto es el principio: se acerca al resto
            for k in range(i + 1):
                ls[k] = (ls[k][0], max(ls[k][1], b - 0.06 * (i + 1 - k)))
            p["ini"] = ls[0][1]
        else:                                              # lo suelto es el final
            for k in range(i + 1, len(ls)):
                ls[k] = (ls[k][0], min(ls[k][1], a + 0.06 * (k - i)))
            p["fin"] = ls[-1][1] + 0.04


def pulir(palabras: list[dict], nivel: np.ndarray, adelanto: float = ADELANTO, textos: Optional[list[str]] = None) -> list[dict]:
    """De picos CTC a tramos cantados: el inicio se ajusta a cuando entra la voz y el final sigue
    la nota sostenida hasta que la voz calla o parte la palabra siguiente."""
    n = len(nivel)
    for p, t in zip(palabras, textos or []):
        _juntar(p, t, nivel)
    for i, p in enumerate(palabras):
        prev_fin = palabras[i - 1]["fin"] if i else 0.0
        a = int(p["ini"] * FR)
        # inicio: si justo antes había silencio, la palabra parte donde entra la voz (máx. 0,24 s antes)
        b = a
        while b > 0 and a - b < 12 and nivel[min(n - 1, b - 1)] > -30 and (b - 1) / FR > prev_fin:
            b -= 1
        silencio = b > 0 and nivel[min(n - 1, b - 1)] <= -30
        ini = b / FR if silencio else p["ini"] - adelanto
        p["ini"] = round(max(prev_fin if i else 0.0, ini), 3)
        sig = palabras[i + 1]["ini"] if i + 1 < len(palabras) else n / FR
        f = int(p["fin"] * FR)
        tope = int(min(sig - adelanto, p["fin"] + 6.0) * FR)
        bajo = 0
        e = f
        while e < min(tope, n):
            bajo = bajo + 1 if nivel[e] < -26 else 0
            if bajo >= 5:
                e -= 4
                break
            e += 1
        fin = max(p["fin"], e / FR)
        p["fin"] = round(max(p["ini"] + 0.06, min(fin, max(p["ini"] + 0.06, sig - adelanto))), 3)
        p["letras"] = [(k, round(min(p["fin"], max(p["ini"], t - adelanto)), 3)) for k, t in p["letras"]]
    return palabras


def ventanas_de(anclas: list[Optional[float]], duracion: float, margen: float = 3.0) -> list[tuple[float, float]]:
    """Con las palabras que ya tienen un tiempo aproximado (anclas), dónde puede estar cada una."""
    n = len(anclas)
    con = [(i, t) for i, t in enumerate(anclas) if t is not None]
    # solo anclas en orden creciente (subsecuencia creciente más larga)
    from bisect import bisect_left
    colas: list[float] = []; idx: list[int] = []; ant = [-1] * len(con)
    for k, (_, t) in enumerate(con):
        j = bisect_left(colas, t)
        if j == len(colas):
            colas.append(t); idx.append(k)
        else:
            colas[j] = t; idx[j] = k
        ant[k] = idx[j - 1] if j else -1
    buenas = []
    k = idx[-1] if idx else -1
    while k >= 0:
        buenas.append(con[k]); k = ant[k]
    buenas.reverse()
    # un ancla aislada, sin otra cerca, no es de fiar: se exige una vecina a ≤ 4 palabras y ≤ 8 s
    fiables = [(i, t) for q, (i, t) in enumerate(buenas)
               if any(0 <= r < len(buenas) and abs(buenas[r][0] - i) <= 4 and abs(buenas[r][1] - t) <= 8 for r in (q - 1, q + 1))]
    lo, hi = [0.0] * n, [duracion] * n
    q = 0
    ult = 0.0
    for i in range(n):
        while q < len(fiables) and fiables[q][0] <= i:
            ult = fiables[q][1]; q += 1
        lo[i] = max(0.0, ult - margen)
    q, sig = len(fiables) - 1, duracion
    for i in range(n - 1, -1, -1):
        while q >= 0 and fiables[q][0] >= i:
            sig = fiables[q][1]; q -= 1
        hi[i] = min(duracion, sig + margen)
    return list(zip(lo, hi))
