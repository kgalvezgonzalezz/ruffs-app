"""
server.py - RUFFS: karaoke como servidor MCP integrado (stdio).

Herramientas:

* crear_karaoke     -> de un MP3 (u otro audio) a un video de karaoke MP4 + instrumental MP3
* separar_voz       -> solo las pistas: instrumental y voz por separado
* estado_karaoke    -> cómo va, y al terminar entrega los archivos en el chat
* ver_letra         -> la letra usada, con número de verso, minuto, quién canta y qué quedó en duda
* corregir_karaoke  -> cambia letra, voces, fondo, tiempos… sin volver a separar la voz
* buscar_letra      -> letras candidatas en línea (LRCLIB / lyrics.ovh)
* carpeta_karaokes  -> la carpeta donde quedan siempre los archivos terminados
* listar_karaokes, cancelar_karaoke, borrar_karaoke

Todo se procesa en el equipo, en la CPU. A internet solo sale el título, el artista y la
duración, para buscar la letra. Los datos quedan en data/karaoke/.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from mcp.server.fastmcp import FastMCP  # noqa: E402

from mcp_servers.karaoke import destino, letra as L, proyecto, tono  # noqa: E402
from mcp_servers.karaoke.fondos import TEMAS  # noqa: E402

mcp = FastMCP(
    "ruffs-karaoke",
    instructions=(
        "Karaoke a partir de una canción (español, inglés y otros idiomas): quita la voz, busca la letra en línea, la "
        "comprueba escuchando la voz y hace un video MP4 con la letra que se pinta al ritmo del canto. Usa la ruta del "
        "adjunto tal cual. Si el usuario da un enlace (YouTube u otro sitio), primero descarga el MP3 con el MCP yt-dlp: "
        "ytdlp_descargar(url, solo_audio=true), ytdlp_estado(job_id, esperar_segundos=30) hasta «completado», y pasa a "
        "crear_karaoke la ruta del .mp3. crear_karaoke devuelve un id al momento y el trabajo sigue solo unos 10-20 minutos: NO "
        "consultes el estado en bucle; dile al usuario que le avisarás. Al terminar, RUFFS te despierta: llama a "
        "estado_karaoke(id), que entrega los archivos en el chat, y cuenta los avisos sobre la letra. Si hay versos en duda, "
        "mira ver_letra y corrige con corregir_karaoke. Si es un dueto o cantan varios, indica quién canta cada parte "
        "(quien_canta) para que cada voz tenga su color; ver_letra da el tono de cada verso como pista. "
        "Cambio de tono: semitonos (medio tono = 1, un tono = 2; negativo = más bajo) en crear_karaoke. Si el karaoke ya está "
        "hecho, no crees otro: corregir_karaoke(id, semitonos=…), con el id de listar_karaokes, solo rehace el video. "
        "Si el usuario quiere que los karaokes queden siempre en otra carpeta o disco, llama a carpeta_karaokes una vez: RUFFS lo "
        "recuerda y los deja ahí sin otra copia; no los copies ni los borres tú. "
        "No escribas la letra completa en el chat."
    ),
)

_FONDOS = ", ".join(TEMAS)


def _json(d: Any) -> str:
    return json.dumps(d, ensure_ascii=False, indent=1, default=str)


def _voces(voces: str) -> list[str]:
    return [v.strip() for v in (voces or "").replace(";", ",").split(",") if v.strip()][:6]


def _quien(quien: str) -> dict[str, str]:
    """«1-8: Ana; 9-12: Luis» -> {"1-8": "Ana", …}"""
    out = {}
    for p in (quien or "").replace("\n", ";").split(";"):
        a, sep, b = p.partition(":")
        if sep and a.strip() and b.strip():
            for r in a.split(","):
                out[r.strip()] = b.strip()[:40]
    return out


def _lanzado(e: dict[str, Any], sigue: str, carpeta: str = "") -> str:
    """Respuesta al crear. Lanza el trabajo, salvo que ya se estuviera haciendo uno igual."""
    if e.get("repetido"):
        if carpeta.strip():                                 # lo volvió a pedir, pero en otra carpeta
            proyecto.cambiar(e["id"], opciones={**e["opciones"], "carpeta": destino.elegir(carpeta, proyecto.base())})
        return _json({"id": e["id"], "estado": e["estado"], "progreso": "%d %%" % e.get("progreso", 0), "ya_estaba_en_marcha": True,
                      "que_sigue": "Es la misma canción con las mismas opciones, así que no se creó otro: sigue con este id. "
                      "No consultes en bucle: dile al usuario que ya se está haciendo y que le avisarás."})
    proyecto.lanzar(e["id"])
    out = {"id": e["id"], "estado": "en marcha", "que_sigue": sigue}
    if e.get("tambien"):
        out["otros_de_esta_cancion_en_marcha"] = e["tambien"]
        out["nota"] = ("Se hacen de a uno. Si el usuario cambió de idea y ya no quiere el anterior, cancélalo con cancelar_karaoke.")
    return _json(out)


def _opciones(**k) -> dict[str, Any]:
    fondo = (k.get("fondo") or "auto").strip()
    imagen = ""
    if fondo.lower() not in TEMAS and fondo.lower() != "auto":
        p = Path(fondo.strip('"')).expanduser()
        if not p.is_file():
            raise ValueError("Fondo no válido: usa auto, %s o la ruta de una imagen." % _FONDOS)
        imagen, fondo = str(p), "auto"
    coros = (k.get("coros") or "quitar").lower()
    calidad = (k.get("calidad") or "maxima").lower().replace("á", "a")
    if coros not in ("quitar", "mantener"):
        raise ValueError("coros: quitar o mantener.")
    if calidad not in ("maxima", "rapida"):
        raise ValueError("calidad: maxima o rapida.")
    if k.get("resolucion", "1080p") not in ("1080p", "720p"):
        raise ValueError("resolucion: 1080p o 720p.")
    return {"titulo": (k.get("titulo") or "").strip()[:120], "artista": (k.get("artista") or "").strip()[:120],
            "letra": (k.get("letra") or "").strip()[:20000], "idioma": (k.get("idioma") or "").strip().lower()[:2],
            "fondo": fondo.lower(), "imagen": imagen, "voces": _voces(k.get("voces") or ""),
            "quien_canta": _quien(k.get("quien_canta") or ""), "coros": coros, "calidad": calidad,
            "semitonos": tono.validar(k.get("semitonos")), "voz_guia": max(0, min(100, int(k.get("voz_guia") or 0))), "tamano": k.get("resolucion") or "1080p"}


@mcp.tool()
def crear_karaoke(audio: str, titulo: str = "", artista: str = "", letra: str = "", idioma: str = "", fondo: str = "auto",
                  voces: str = "", quien_canta: str = "", coros: str = "quitar", voz_guia: int = 0, calidad: str = "maxima",
                  resolucion: str = "1080p", semitonos: float = 0, carpeta: str = "") -> str:
    """Crea un video de karaoke (MP4) y su instrumental (MP3) a partir de una canción. Devuelve un id; tarda 10-20 min.

    audio: ruta del archivo (mp3, m4a, wav, flac, video…). O el id del adjunto del chat (32 letras y números + .mp3).
    No acepta enlaces: con un link de YouTube, baja antes el MP3 con ytdlp_descargar(url, solo_audio=true) y usa su ruta.
    titulo y artista: si el usuario los dice en su mensaje («es Dracula de Tame Impala»), pásalos SIEMPRE por separado;
    si no, dalos si los sabes. Sirven para encontrar la letra correcta. letra: solo si el usuario la entrega; si no, se busca en línea y se comprueba escuchando la voz.
    Dentro de la letra, una línea «[Ana]» indica quién canta desde ahí. idioma: es, en… (vacío = automático).
    fondo: auto, aurora, atardecer, oceano, neon, galaxia, luces, o la ruta de una imagen.
    voces: nombres de los cantantes separados por coma. quien_canta: «1-8: Ana; 9-12: Luis» (números de verso).
    coros: quitar (instrumental limpio) o mantener (deja los coros de fondo). voz_guia: 0-100, volumen de la voz
    original como guía. calidad: maxima o rapida. resolucion: 1080p o 720p.
    semitonos: sube (positivo) o baja (negativo) el tono de la música sin cambiar su velocidad, de -12 a 12, en enteros:
    medio tono = 1, un tono = 2, un tono y medio = 3, dos tonos = 4. «Dos tonos más abajo» = -4.
    carpeta: dónde dejar los archivos, solo si el usuario la pide para esta vez («E:\\KARAOKE»). Vacío = la de siempre; para
    cambiar la de siempre usa carpeta_karaokes."""
    try:
        op = _opciones(**{k: v for k, v in locals().items() if k not in ("audio", "carpeta")})
        e = proyecto.crear(audio, {**op, "carpeta": destino.elegir(carpeta, proyecto.base())})
        return _lanzado(e, "Trabaja solo en segundo plano (unos 10-20 minutos; la primera vez más, porque descarga los modelos). "
                        "No consultes en bucle: avisa al usuario y espera.", carpeta)
    except (ValueError, OSError) as x:
        return "Error: %s" % x


@mcp.tool()
def separar_voz(audio: str, calidad: str = "maxima", coros: str = "quitar", carpeta: str = "") -> str:
    """Separa una canción en dos MP3: instrumental (sin voz) y voz sola. Sin video. Devuelve un id; tarda unos minutos.
    coros: quitar o mantener en el instrumental. calidad: maxima o rapida. carpeta: igual que en crear_karaoke."""
    try:
        e = proyecto.crear(audio, {**_opciones(calidad=calidad, coros=coros), "carpeta": destino.elegir(carpeta, proyecto.base())}, tipo="separar")
        return _lanzado(e, "Trabaja solo en segundo plano. No consultes en bucle.", carpeta)
    except (ValueError, OSError) as x:
        return "Error: %s" % x


def _tiempo(s: Any) -> str:
    s = int(s or 0)
    return "%d min %02d s" % (s // 60, s % 60) if s >= 60 else "%d s" % s


@mcp.tool()
def estado_karaoke(id: str) -> str:
    """Cómo va un karaoke o una separación. Si terminó, entrega los archivos al usuario en el chat."""
    try:
        d = proyecto.ver(id.strip())
    except ValueError as x:
        return "Error: %s" % x
    out: dict[str, Any] = {"id": d["id"], "titulo": d.get("titulo") or d["nombre_original"], "estado": d["estado"]}
    if d["estado"] in proyecto.ACTIVOS:
        out |= {"etapa": d.get("etapa"), "progreso": "%d %%" % d.get("progreso", 0)}
        if d.get("faltan_s"):
            out["faltan_aprox"] = _tiempo(d["faltan_s"])
    elif d["estado"] == "listo":
        c = proyecto.carpeta(d["id"])
        out |= {"tardo": _tiempo(d.get("tardo_s")), **destino.en_estado(d, c)}
        if d["tipo"] == "karaoke":
            out |= {"letra": d.get("origen_letra"), "coincide_con_la_voz": None if d.get("coincide") is None else "%d %%" % round(d["coincide"] * 100),
                    "idioma": d.get("idioma"), "fondo": d.get("fondo"), "voces": d.get("voces") or [], "tono": _tono(d["opciones"])}
        out["avisos"] = d.get("avisos") or []
    else:
        out["detalle"] = d.get("error") or ""
        out["que_sigue"] = "corregir_karaoke(id) sin más datos lo retoma aprovechando lo ya hecho."
    return _json(out)


@mcp.tool()
def ver_letra(id: str) -> str:
    """Letra usada en un karaoke: número de verso, minuto, quién canta, tono medio de la voz (Hz; ayuda a distinguir voces
    en un dueto) y los versos en duda, para corregir con corregir_karaoke."""
    try:
        d = proyecto.ver(id.strip())
        f = proyecto.carpeta(d["id"]) / "sincronia.json"
        if not f.is_file():
            return "Error: ese karaoke todavía no tiene la letra sincronizada (%s)." % d["estado"]
        s = json.loads(f.read_text(encoding="utf-8"))
    except (ValueError, OSError) as x:
        return "Error: %s" % x
    voces = s.get("voces") or []
    filas = []
    for v in s["versos"]:
        ini = v["palabras"][0]["ini"]
        t = "%d. [%s] " % (v["n"], L.reloj(ini))
        if len(voces) > 1:
            t += "(%s) " % (voces[v["voz"]] if v["voz"] < len(voces) else v["voz"] + 1)
        t += " ".join(p["texto"] for p in v["palabras"])
        if v.get("tono"):
            t += "  · %d Hz" % v["tono"]
        filas.append(t + ("  ← EN DUDA" if v.get("duda") else ""))
    return "Origen: %s. Coincide con lo que se oye: %s.\n%s" % (
        s.get("origen"), "—" if d.get("coincide") is None else "%d %%" % round(d["coincide"] * 100), "\n".join(filas))


@mcp.tool()
def corregir_karaoke(id: str, cambios_de_letra: str = "", letra: str = "", quien_canta: str = "", voces: str = "",
                     fondo: str = "", titulo: str = "", artista: str = "", coros: str = "", voz_guia: int = -1,
                     desfase_ms: int = 0, resolucion: str = "", idioma: str = "", semitonos: float = 0,
                     tono_original: bool = False) -> str:
    """Corrige un karaoke y rehace el video sin volver a separar la voz (unos minutos). Solo cambia lo que indiques.

    cambios_de_letra: por número de verso de ver_letra, «12: texto nuevo» en cada línea; «12:» sin texto lo borra y
    «12+: texto» agrega un verso después del 12. letra: reemplaza la letra completa. quien_canta: «1-8: Ana; 9-12: Luis».
    semitonos: sube o baja el tono DESDE EL QUE TIENE AHORA (medio tono = 1, un tono = 2; negativo = más bajo).
    tono_original: vuelve al tono de la canción; con semitonos, cuenta desde ahí.
    desfase_ms: adelanta (negativo) o atrasa (positivo) toda la letra. Sin cambios, retoma un trabajo interrumpido."""
    try:
        d = proyecto.ver(id.strip())
        if d["estado"] in proyecto.ACTIVOS:
            return "Error: todavía se está haciendo (%d %%)." % d.get("progreso", 0)
        op = dict(d["opciones"])
        c = proyecto.carpeta(d["id"])
        f = c / "sincronia.json"
        desde = "video" if f.is_file() else "todo"
        if cambios_de_letra.strip():
            if not f.is_file():
                return "Error: aún no hay una letra que corregir."
            letra = _editar(json.loads(f.read_text(encoding="utf-8")), cambios_de_letra)
        if letra.strip():
            op["letra"], op["quien_canta"] = letra.strip()[:20000], {}
            desde = "letra" if desde == "video" else desde
        if quien_canta.strip():
            nuevo = _quien(quien_canta)
            if not nuevo:
                return "Error: quien_canta va así: «1-8: Ana; 9-12: Luis»."
            op["quien_canta"] = {**op.get("quien_canta", {}), **nuevo}
            desde = "letra" if desde == "video" else desde
        if voces.strip():
            op["voces"] = _voces(voces)
            desde = "letra" if desde == "video" else desde
        if idioma.strip():
            op["idioma"] = idioma.strip().lower()[:2]
            desde = "todo"
            (c / "escuchado.json").unlink(missing_ok=True)
        if coros:
            desde = "todo" if coros == "mantener" and op.get("coros") != "mantener" and desde != "letra" else desde
        nuevas = _opciones(**{**op, "fondo": fondo or op.get("imagen") or op.get("fondo"), "titulo": titulo or op["titulo"],
                              "artista": artista or op["artista"], "coros": coros or op.get("coros"),
                              "resolucion": resolucion or op.get("tamano"), "voces": "", "quien_canta": "",
                              "voz_guia": op.get("voz_guia", 0) if voz_guia < 0 else voz_guia,
                              "semitonos": (0 if tono_original else op.get("semitonos") or 0) + tono.validar(semitonos)})
        nuevas |= {"voces": op.get("voces", []), "quien_canta": op.get("quien_canta", {}),
                   "desfase": round(float(op.get("desfase") or 0) + max(-10000, min(10000, desfase_ms)) / 1000, 3)}
        nuevas |= {k: op[k] for k in ("carpeta",) if k in op}
        proyecto.cambiar(d["id"], opciones=nuevas)
        proyecto.lanzar(d["id"], desde)
    except (ValueError, OSError) as x:
        return "Error: %s" % x
    return _json({"id": d["id"], "estado": "en marcha", "tono": _tono(nuevas), "que_sigue": "Rehace solo lo necesario, en segundo plano. No consultes en bucle."})


def _tono(op: dict) -> str:
    s = op.get("semitonos") or 0
    return "%s que la canción (%+d semitonos)" % (tono.nombre(s), s) if s else "el original"


def _editar(s: dict, cambios: str) -> str:
    """Aplica «12: texto», «12:» y «12+: texto» y devuelve la letra completa con las marcas de quién canta."""
    versos = {v["n"]: " ".join(p["texto"] for p in v["palabras"]) for v in s["versos"]}
    voz = {v["n"]: v["voz"] for v in s["versos"]}
    extra: dict[int, list[str]] = {}
    for l in cambios.strip().splitlines():
        a, sep, b = l.partition(":")
        a = a.strip().rstrip(".")
        n = a.rstrip("+").strip()
        if not sep or not n.isdigit() or int(n) not in ({0} | set(versos)) or (int(n) == 0 and not a.endswith("+")):
            raise ValueError("No entiendo el cambio «%s». Usa «12: texto», «12:» para borrar o «12+: texto» para agregar." % l[:60])
        if a.endswith("+"):
            extra.setdefault(int(n), []).append(b.strip())
        else:
            versos[int(n)] = b.strip()
    voces, out, actual = s.get("voces") or [], [], None
    for n in [0] + sorted(versos):
        if n and versos[n]:
            if len(voces) > 1 and voz[n] != actual:
                actual = voz[n]
                out.append("[%s]" % voces[actual])
            out.append(versos[n])
        out += extra.get(n, [])
    if not any(not l.startswith("[") for l in out):
        raise ValueError("Con esos cambios la letra queda vacía.")
    return "\n".join(out)


@mcp.tool()
def buscar_letra(titulo: str, artista: str = "") -> str:
    """Busca una canción en LRCLIB / lyrics.ovh y muestra las versiones encontradas (inicio, versos, si trae tiempos).
    crear_karaoke ya busca y elige sola: úsala solo para comprobar si la letra existe o qué versión es."""
    c = L.buscar(titulo, artista)
    if not c:
        return "No encontré esa letra en línea. crear_karaoke puede hacerla escuchando la voz, o el usuario puede pasarla."
    out = []
    for x in c[:8]:
        v, _ = L.interpretar(x["texto"])
        out.append({"origen": x["origen"], "titulo": x["titulo"], "artista": x["artista"], "album": x["album"],
                    "duracion": L.reloj(x["duracion"]), "versos": len(v), "con_tiempos": bool(x["lrc"]),
                    "empieza": v[0]["texto"][:60] if v else ""})
    return _json(out)


@mcp.tool()
def carpeta_karaokes(carpeta: str = "", mover_los_hechos: bool = False) -> str:
    """La carpeta donde quedan SIEMPRE los karaokes terminados (video e instrumental). Úsala cuando el usuario diga «guárdalos
    siempre en E:\\KARAOKE» o «que no queden en el disco C»: se recuerda para todos los chats, no queda otra copia y no hay
    que copiar ni borrar nada después. Si la carpeta no existe, la crea.
    carpeta: ruta completa; vacío = decir cuál es; «normal» = volver a la de RUFFS. mover_los_hechos: lleva también los ya terminados."""
    try:
        return _json(destino.respuesta(proyecto, carpeta, mover_los_hechos, "los karaokes"))
    except (ValueError, OSError) as x:
        return "Error: %s" % x


@mcp.tool()
def listar_karaokes() -> str:
    """Karaokes y separaciones guardados: id, título, tono, estado y tamaño."""
    out = [{"id": d["id"], "tipo": d["tipo"], "titulo": d.get("titulo") or d["nombre_original"], "artista": d.get("artista", ""),
            "tono": _tono(d["opciones"]), "estado": d["estado"], "progreso": d.get("progreso", 0), "mb": proyecto.peso_mb(d["id"])} for d in proyecto.listar()]
    return _json(out) if out else "Todavía no hay karaokes. Crea uno con crear_karaoke."


@mcp.tool()
def cancelar_karaoke(id: str) -> str:
    """Detiene un karaoke o una separación en marcha. Lo ya hecho queda guardado y se puede retomar."""
    try:
        d = proyecto.ver(id.strip())
        if d["estado"] not in proyecto.ACTIVOS:
            return "No está en marcha (estado: %s)." % d["estado"]
        proyecto.cancelar(d["id"])
    except ValueError as x:
        return "Error: %s" % x
    return "Cancelando: se detiene en unos segundos."


@mcp.tool()
def borrar_karaoke(id: str, confirmar: bool = False) -> str:
    """Borra un karaoke con todos sus archivos (no toca la canción original del usuario ni lo guardado en su carpeta). Pregunta antes de confirmar=true."""
    try:
        d = proyecto.ver(id.strip())
        if not confirmar:
            return "Se borraría «%s» (%d MB). Pregunta al usuario y repite con confirmar=true." % (
                d.get("titulo") or d["nombre_original"], proyecto.peso_mb(d["id"]))
        proyecto.borrar(d["id"])
    except (ValueError, OSError) as x:
        return "Error: %s" % x
    return "Borrado."


if __name__ == "__main__":
    mcp.run()
