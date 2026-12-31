"""
letra.py - RUFFS karaoke: conseguir la letra correcta y comprobarla.

1. Se busca en línea (LRCLIB, y lyrics.ovh si no está). Solo se envían título, artista y duración.
2. Whisper escucha la voz ya aislada (stt.py) y dice qué se canta y cuándo.
3. Se comparan: gana la letra que más coincide con lo que se oye. Así se descartan otras versiones,
   traducciones o canciones con el mismo nombre. Si ninguna coincide, se usa lo transcrito y se avisa.
"""

from __future__ import annotations

import logging
import re
import unicodedata
from difflib import SequenceMatcher
from typing import Any, Optional

log = logging.getLogger(__name__)

AGENTE = "RUFFS-karaoke/1.0"                       # identificador genérico, sin datos de nadie

SECCIONES = re.compile(
    r"^(intro\w*|outro|verso?|verse|estrofa|coro|chorus|estribillo|pre[- ]?(coro|chorus|estribillo)|post[- ]?(coro|chorus)|"
    r"puente|bridge|hook|refr[aá]in|refr[aá]n|interludio|interlude|solo|instrumental|break|final|repite|repeat|"
    r"parte|part|m[uú]sica|music|guitarra|guitar|spoken|hablado|letra|lyrics)\b", re.I)


def plegar(s: str) -> str:
    s = unicodedata.normalize("NFKD", (s or "").lower().replace("’", "'"))
    return "".join(c for c in s if c.isalnum())


def limpiar_titulo(s: str) -> str:
    """Quita lo que no es parte del título: «(Official Video)», «[Lyrics]», «HD», número de pista…"""
    s = re.sub(r"\s*\[[\w-]{11}\](?=\s*$)", "", s or "")          # id de YouTube que añade yt-dlp
    s = re.sub(r"[_]+", " ", s)
    s = re.sub(r"[\(\[][^)\]]*\b(official|oficial|video|audio|lyrics?|letra|hd|4k|hq|remaster\w*|visualizer|videoclip|"
               r"music|mp3|explicit|clean)\b[^)\]]*[\)\]]", " ", s, flags=re.I)
    s = re.sub(r"\b(official (music )?video|video oficial|lyric video|audio oficial|official audio)\b", " ", s, flags=re.I)
    s = re.sub(r"^\s*\d{1,2}\s*[-._]\s+", "", s)
    return re.sub(r"\s{2,}", " ", s).strip(" -–—|")


def titulo_de_nombre(nombre: str) -> tuple[str, str]:
    """«Artista - Título (Official Video).mp3» -> (título, artista)."""
    base = re.sub(r"\.[A-Za-z0-9]{2,5}$", "", nombre or "")
    base = re.sub(r"^[0-9a-f]{32}(__|\b)", "", base)
    base = limpiar_titulo(base)
    m = re.split(r"\s+[-–—]\s+", base, maxsplit=1)
    if len(m) == 2:
        return limpiar_titulo(m[1]), m[0].strip()
    return base, ""


def nombres_posibles(titulo: str, artista: str, *otros: tuple[str, str]) -> list[tuple[str, str]]:
    """Otras formas de buscar la canción si con el nombre principal no apareció su letra: los demás nombres
    conocidos (mensaje, datos del archivo, nombre del archivo) y «Título de Artista» / «Title by Artist» partido."""
    out: list[tuple[str, str]] = []
    vistos = {(plegar(limpiar_titulo(titulo)), plegar(artista))}

    def suma(t: str, a: str) -> None:
        t, a = limpiar_titulo(t or ""), (a or "").strip()
        k = (plegar(t), plegar(a))
        if k[0] and k not in vistos:
            vistos.add(k)
            out.append((t, a))
    for t, a in ((titulo, artista), *otros):
        suma(t, a)
        if not a:
            m = re.split(r"\s+(?:de|by|-|–|—)\s+", t or "")
            for i in range(len(m) - 1, 0, -1):
                suma(" de ".join(m[:i]), " de ".join(m[i:]))
        if a:
            suma(t, "")
    return out[:6]


# ── texto de la letra ────────────────────────────────────────────────────────

_MARCA = re.compile(r"\[(\d{1,3}):(\d{1,2}(?:[.:]\d{1,3})?)\]")


def leer_lrc(texto: str) -> list[tuple[float, str]]:
    out = []
    for l in (texto or "").splitlines():
        marcas = _MARCA.findall(l)
        cuerpo = re.sub(r"<\d+:\d+(?:\.\d+)?>", "", _MARCA.sub("", l)).strip()
        for m, s in marcas:
            out.append((int(m) * 60 + float(s.replace(":", ".")), cuerpo))
    return sorted(out, key=lambda x: x[0])


def interpretar(texto: str, voces: Optional[list[str]] = None) -> tuple[list[dict[str, Any]], list[str]]:
    """Texto -> versos [{texto, voz}] y los nombres de las voces. Quién canta se marca con una línea
    «[Ana]», con «[Coro: Ana y Luis]» o con «Ana: …» al inicio del verso."""
    texto = _MARCA.sub("", (texto or "").replace("\r", ""))
    nombres: list[str] = list(voces or [])
    lineas = [l.strip() for l in texto.split("\n")]
    prefijos: dict[str, int] = {}
    for l in lineas:
        m = re.match(r"^([A-ZÁÉÍÓÚÑ][\w .&'/+-]{0,28}?):\s+\S", l)
        if m:
            prefijos[m.group(1).strip()] = prefijos.get(m.group(1).strip(), 0) + 1
    conocidos = {plegar(n) for n in nombres}
    validos = {p for p, n in prefijos.items() if (n >= 2 or plegar(p) in conocidos) and not SECCIONES.match(p)}

    def indice(n: str) -> int:
        n = n.strip()
        for i, q in enumerate(nombres):
            if plegar(q) == plegar(n):
                return i
        nombres.append(n)
        return len(nombres) - 1

    actual, out = 0, []
    marcada = False
    for l in lineas:
        if not l:
            continue
        m = re.fullmatch(r"[\[\{]([^\]\}]{1,80})[\]\}]:?", l)
        if m:
            dentro = m.group(1).strip()
            if SECCIONES.match(dentro):
                q = dentro.split(":", 1)
                if len(q) == 2 and q[1].strip():
                    actual, marcada = indice(q[1]), True
            else:
                actual, marcada = indice(dentro), True
            continue
        voz = actual
        m = re.match(r"^([^:]{1,30}):\s+(\S.*)$", l)
        if m and m.group(1).strip() in validos:
            voz, l, marcada = indice(m.group(1)), m.group(2), True
            actual = voz
        veces = 1
        m = re.search(r"\s*[\(\[]?(?:\b[xX]\s?([2-9])\b|\b([2-9])\s?[xX]\b|\b(bis)\b)[\)\]]?\s*$", l, re.I)
        if m and plegar(l[:m.start()]):                    # «verso (x2)», «verso bis»: se canta esas veces
            veces = 2 if m.group(3) else int(m.group(1) or m.group(2))
            l = l[:m.start()].strip()
        l = re.sub(r"[♪♫🎵🎶*]+", "", l).strip()
        if plegar(l):
            out += [{"texto": re.sub(r"\s+", " ", l), "voz": voz} for _ in range(veces)]
    if marcada and out:                                    # renumerar por orden de aparición
        orden = list(dict.fromkeys(v["voz"] for v in out))
        nombres = [nombres[i] if i < len(nombres) else "Voz %d" % (i + 1) for i in orden]
        for v in out:
            v["voz"] = orden.index(v["voz"])
    else:
        for v in out:
            v["voz"] = 0
    return out, nombres


# ── buscar en línea ──────────────────────────────────────────────────────────

def _json(cliente, url: str, **params) -> Any:
    try:
        r = cliente.get(url, params=params)
        return r.json() if r.status_code == 200 else None
    except Exception as e:  # noqa: BLE001 — sin red o servicio caído: se sigue con lo transcrito
        log.info("letra en línea: %s", type(e).__name__)
        return None


def buscar(titulo: str, artista: str = "", duracion: float = 0.0, album: str = "") -> list[dict[str, Any]]:
    """Letras candidatas, sin repetir: [{origen, titulo, artista, album, duracion, texto, lrc}]."""
    import httpx

    titulo, artista = limpiar_titulo(titulo), (artista or "").strip()
    if not titulo:
        return []
    crudas: list[dict] = []
    with httpx.Client(timeout=15, follow_redirects=True, headers={"User-Agent": AGENTE}) as c:
        if artista and duracion:
            r = _json(c, "https://lrclib.net/api/get", track_name=titulo, artist_name=artista, album_name=album,
                      duration=int(round(duracion)))
            if isinstance(r, dict):
                crudas.append(r)
        r = _json(c, "https://lrclib.net/api/search", track_name=titulo, **({"artist_name": artista} if artista else {}))
        crudas += r if isinstance(r, list) else []
        if len(crudas) < 3:
            r = _json(c, "https://lrclib.net/api/search", q=("%s %s" % (artista, titulo)).strip())
            crudas += r if isinstance(r, list) else []
        out, vistos = [], set()
        for x in crudas:
            plano = x.get("plainLyrics") or "\n".join(t for _, t in leer_lrc(x.get("syncedLyrics") or ""))
            huella = plegar(plano)
            if len(huella) < 40:
                continue
            clave = (huella, bool(x.get("syncedLyrics")) and round((x.get("duration") or 0) / 3))
            if clave in vistos:
                continue
            vistos.add(clave)
            out.append({"origen": "LRCLIB", "titulo": x.get("trackName") or "", "artista": x.get("artistName") or "",
                        "album": x.get("albumName") or "", "duracion": float(x.get("duration") or 0), "texto": plano,
                        "lrc": x.get("syncedLyrics") or ""})
        if not out and artista:
            from urllib.parse import quote
            r = _json(c, "https://api.lyrics.ovh/v1/%s/%s" % (quote(artista, safe=""), quote(titulo, safe="")))
            t = (r or {}).get("lyrics") or ""
            t = re.sub(r"^Paroles de la chanson.*\n", "", t)
            if len(plegar(t)) >= 40:
                out.append({"origen": "lyrics.ovh", "titulo": titulo, "artista": artista, "album": "", "duracion": 0.0,
                            "texto": re.sub(r"\n{2,}", "\n", t), "lrc": ""})
    if duracion:
        out.sort(key=lambda x: abs((x["duracion"] or duracion + 60) - duracion))
    return out[:14]


# ── comparar con lo que se oye ───────────────────────────────────────────────

def emparejar(a: list[str], b: list[str]) -> list[int]:
    """Para cada palabra de ``a`` (ya plegada), el índice de su pareja en ``b`` o -1. Tolera errores de oído."""
    par = [-1] * len(a)
    for op, i0, i1, j0, j1 in SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if op == "equal":
            for k in range(i1 - i0):
                par[i0 + k] = j0 + k
        elif op == "replace" and (i1 - i0) * (j1 - j0) <= 4000:
            n, m = i1 - i0, j1 - j0                      # dentro del trozo distinto: la mejor pareja en orden
            D = [[0.0] * (m + 1) for _ in range(n + 1)]
            sim = [[_parecido(a[i0 + i], b[j0 + j]) for j in range(m)] for i in range(n)]
            for i in range(1, n + 1):
                for j in range(1, m + 1):
                    s = sim[i - 1][j - 1]
                    D[i][j] = max(D[i - 1][j], D[i][j - 1], D[i - 1][j - 1] + (s if s >= 0.6 else 0))
            i, j = n, m
            while i and j:
                if D[i][j] == D[i - 1][j]:
                    i -= 1
                elif D[i][j] == D[i][j - 1]:
                    j -= 1
                else:
                    par[i0 + i - 1] = j0 + j - 1
                    i, j = i - 1, j - 1
    return par


def _parecido(x: str, y: str) -> float:
    if x == y:
        return 1.0
    if min(len(x), len(y)) < 3:
        return 0.0
    return SequenceMatcher(None, x, y, autojunk=False).ratio()


def puntaje(versos: list[dict], oidas: list[dict]) -> tuple[float, list[int]]:
    """Coincidencia 0..1 (F1 de palabras) entre una letra y lo que oyó Whisper, y la pareja de cada palabra."""
    a = [plegar(p) for v in versos for p in v["texto"].split()]
    b = [plegar(p["texto"]) for p in oidas]
    if not a or not b:
        return 0.0, [-1] * len(a)
    par = emparejar(a, b)
    return 2 * sum(p >= 0 for p in par) / (len(a) + len(b)), par


def elegir(candidatas: list[dict], oidas: list[dict], duracion: float) -> list[tuple[float, dict]]:
    """Candidatas de mejor a peor: manda lo que se oye; la duración y traer tiempos solo desempatan."""
    out = []
    for c in candidatas:
        versos, _ = interpretar(c["texto"])
        p, _ = puntaje(versos, oidas)
        extra = 0.0
        if c.get("duracion") and duracion:
            extra += 0.03 * max(0.0, 1 - abs(c["duracion"] - duracion) / 6)
        extra += 0.01 if c.get("lrc") else 0.0
        out.append((p + extra, dict(c, coincide=round(p, 3))))
    out.sort(key=lambda x: -x[0])
    return out


def de_transcripcion(oidas: list[dict]) -> list[dict]:
    """Arma versos con lo que oyó Whisper: corta en pausas, signos o versos muy largos."""
    versos, cur = [], []
    for i, p in enumerate(oidas):
        cur.append(p)
        sig = oidas[i + 1] if i + 1 < len(oidas) else None
        pausa = sig["ini"] - p["fin"] if sig else 9
        largo = sum(len(q["texto"]) + 1 for q in cur)
        if pausa > 0.7 or p.get("corte") or (largo > 24 and p["texto"][-1:] in ".,;:?!") or (largo > 44 and pausa > 0.12) or largo > 60:
            t = " ".join(q["texto"] for q in cur).strip()
            t = re.sub(r"[.,;:]+$", "", t)
            if plegar(t):
                versos.append({"texto": t[:1].upper() + t[1:], "voz": 0})
            cur = []
    return versos


# ── ajustar la letra a esta grabación ────────────────────────────────────────

def completar(versos: list[dict], oidas: list[dict]) -> tuple[list[dict], list[str]]:
    """Agrega los versos repetidos que se cantan y la letra no trae (p. ej. un «coro x2» escrito una
    sola vez). Solo se agregan versos que ya existen en la letra; lo demás se avisa."""
    p, par = puntaje(versos, oidas)
    if not versos or not oidas or p < 0.35:
        return versos, []
    dueno = [i for i, v in enumerate(versos) for _ in v["texto"].split()]
    primero = {}
    for k, i in enumerate(dueno):
        primero.setdefault(i, k)
    de_stt = {j: i for i, j in enumerate(par) if j >= 0}
    planos = ["".join(plegar(w) for w in v["texto"].split()) for v in versos]
    agrega: dict[int, list[dict]] = {}
    notas: list[str] = []
    j = 0
    while j < len(oidas):
        if j in de_stt:
            j += 1
            continue
        k = j
        while k < len(oidas) and k not in de_stt:
            k += 1
        antes = de_stt.get(j - 1, -1)
        despues = de_stt.get(k, len(par))
        faltan = despues - antes - 1                        # palabras de la letra sin pareja en el mismo lugar
        if (k - j) - faltan >= 3:
            nuevos = []
            for t in de_transcripcion(oidas[j:k]):
                q = "".join(plegar(w) for w in t["texto"].split())
                s, m = max(((SequenceMatcher(None, q, r, autojunk=False).ratio(), i) for i, r in enumerate(planos)))
                if s >= 0.72 and len(q) >= 8:
                    if not nuevos or nuevos[-1]["texto"] != versos[m]["texto"] or len(q) > 0.7 * len(planos[m]):
                        nuevos.append(dict(versos[m], agregado=True))
                elif len(q) >= 14 and np_media(oidas[j:k]) > 0.6:
                    notas.append("En %s se oye algo que no está en la letra: «%s»" % (reloj(oidas[j]["ini"]), t["texto"][:70]))
            if nuevos:
                if antes < 0:
                    lugar = 0
                else:
                    v = dueno[antes]
                    lugar = v + 1 if antes - primero[v] + 1 >= len(versos[v]["texto"].split()) / 2 else v
                agrega.setdefault(lugar, []).extend(nuevos)
        j = k
    if not agrega:
        return versos, notas[:6]
    out = []
    for i in range(len(versos) + 1):
        out += agrega.get(i, [])
        if i < len(versos):
            out.append(versos[i])
    n = sum(map(len, agrega.values()))
    notas.insert(0, "Se %s %d verso%s repetido%s que se canta%s y la letra traía una sola vez." % (
        "agregó" if n == 1 else "agregaron", n, "" if n == 1 else "s", "" if n == 1 else "s", "" if n == 1 else "n"))
    return out, notas[:6]


def np_media(p: list[dict]) -> float:
    return sum(q.get("p", 1.0) for q in p) / max(1, len(p))


def reloj(s: float) -> str:
    return "%d:%02d" % (int(s) // 60, int(s) % 60)


def anclas(versos: list[dict], oidas: list[dict], lrc: str = "") -> list[Optional[float]]:
    """Segundo aproximado de cada palabra: el de Whisper y, donde no oyó nada, el del LRC si calza con esta grabación."""
    p, par = puntaje(versos, oidas)
    a: list[Optional[float]] = [oidas[j]["ini"] if j >= 0 else None for j in par] if p >= 0.25 else [None] * len(par)
    lineas = [(t, plegar(x)) for t, x in leer_lrc(lrc) if plegar(x)]
    if not lineas:
        return a
    inicio, k = [], 0
    for v in versos:
        inicio.append(k)
        k += len(v["texto"].split())
    marcas, q = {}, 0
    for i, v in enumerate(versos):                         # los versos salieron del mismo texto: van en orden
        z = plegar(v["texto"])
        for r in range(q, min(q + 4, len(lineas))):
            if lineas[r][1] == z:
                marcas[i] = lineas[r][0]
                q = r + 1
                break
    dif = sorted(a[inicio[i]] - t for i, t in marcas.items() if a[inicio[i]] is not None)
    if len(dif) < 4:
        return a
    med = dif[len(dif) // 2]
    if sum(abs(d - med) < 0.9 for d in dif) < 0.65 * len(dif):  # otra versión de la canción
        return a
    for i, t in marcas.items():
        if a[inicio[i]] is None:
            a[inicio[i]] = max(0.0, t + med)
    return a
