"""
server.py - RUFFS: tablaturas de guitarra y bajo, y piano con notas que caen, como servidor MCP integrado (stdio).

Herramientas:

* crear_tablatura     -> de una canción a un video MP4 por instrumento que enseña a tocarla, más la tablatura en texto y un MIDI
* estado_tablatura    -> cómo va, y al terminar entrega los archivos en el chat
* ver_tablatura       -> las notas de una parte, numeradas
* corregir_tablatura  -> notas, afinación, velocidad, sonido, formato… sin volver a separar los instrumentos
* listar_tablaturas, cancelar_tablatura, borrar_tablatura

Todo se procesa en el equipo, en la CPU; a internet solo se sale para descargar los modelos la primera vez.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from mcp.server.fastmcp import FastMCP  # noqa: E402

from mcp_servers.karaoke import destino  # noqa: E402
from mcp_servers.tablaturas import proyecto, trastes  # noqa: E402

mcp = FastMCP(
    "ruffs-tablaturas",
    instructions=(
        "Enseña a tocar una canción: separa sus instrumentos, transcribe las guitarras, el bajo o el piano y hace un video MP4 por "
        "cada uno (mástil con los dedos y la tablatura corriendo; en piano, notas que caen sobre el teclado), más la tablatura en "
        "texto y un MIDI. Usa la ruta del adjunto tal cual. Si el usuario da un enlace (YouTube u otro sitio), primero descarga el "
        "MP3 con el MCP yt-dlp: ytdlp_descargar(url, solo_audio=true), ytdlp_estado(job_id, esperar_segundos=30) hasta "
        "«completado», y pasa a crear_tablatura la ruta del .mp3. crear_tablatura devuelve un id al momento y el trabajo sigue solo "
        "unos 10-20 minutos: NO consultes el estado en bucle; dile al usuario que le avisarás. Al terminar, RUFFS te despierta: llama a "
        "estado_tablatura(id), que entrega los archivos en el chat, y cuenta los avisos. Es una transcripción automática: el bajo "
        "suele salir muy bien; en guitarras con distorsión o varias a la vez habrá notas mal. Dilo con franqueza y ofrece corregir: "
        "si faltan notas, corregir_tablatura(detalle=1 o 2); si sobran, detalle=-1 o -2; una nota puntual, con ver_tablatura y cambios. "
        "Para practicar: velocidad=70 (más lento, mismo tono), audio=resaltar (se oye más el instrumento) o sin_instrumento. "
        "Si la canción ya está hecha no crees otra: usa corregir_tablatura con el id de listar_tablaturas. Si el usuario quiere que "
        "queden siempre en otra carpeta o disco, llama a carpeta_tablaturas una vez: RUFFS lo recuerda; no las copies ni las borres tú."
    ),
)

INSTRUMENTOS = ("auto", "guitarra", "bajo", "piano", "todos")
AUDIOS = ("original", "resaltar", "sin_instrumento", "solo")


def _json(d: Any) -> str:
    return json.dumps(d, ensure_ascii=False, indent=1, default=str)


def _norma(v: str) -> str:
    return (v or "").strip().lower().translate(str.maketrans("áéíóú", "aeiou")).replace(" ", "_")


def _opciones(**k) -> dict[str, Any]:
    inst = {"guitarras": "guitarra", "bajos": "bajo", "teclado": "piano", "todo": "todos", "": "auto"}.get(
        _norma(k.get("instrumentos")), _norma(k.get("instrumentos")))
    if inst not in INSTRUMENTOS:
        raise ValueError("instrumentos: %s." % ", ".join(INSTRUMENTOS))
    modo = {"": "original", "sin": "sin_instrumento"}.get(_norma(k.get("audio")), _norma(k.get("audio")))
    if modo not in AUDIOS:
        raise ValueError("audio: %s." % ", ".join(AUDIOS))
    formato = _norma(k.get("formato")) or "auto"
    if formato not in ("auto", "vertical", "horizontal"):
        raise ValueError("formato: auto, vertical u horizontal.")
    vel, det = int(k.get("velocidad") or 100), int(k.get("detalle") or 0)
    if not 40 <= vel <= 100:
        raise ValueError("velocidad va de 40 a 100 (% de la original).")
    if not -3 <= det <= 3:
        raise ValueError("detalle va de -3 (menos notas) a 3 (más notas).")
    afin = (k.get("afinacion") or "").strip()
    if _norma(afin) == "auto":
        afin = ""
    if afin:
        try:
            trastes.afinacion_de(afin, "guitarra")
        except ValueError:
            trastes.afinacion_de(afin, "bajo")
    return {"titulo": (k.get("titulo") or "").strip()[:120], "artista": (k.get("artista") or "").strip()[:120], "instrumentos": inst,
            "audio": modo, "formato": formato, "velocidad": vel, "detalle": det, "afinacion": afin,
            "desfase": round(float(k.get("desfase") or 0), 3)}


@mcp.tool()
def crear_tablatura(audio: str, instrumentos: str = "auto", titulo: str = "", artista: str = "", afinacion: str = "",
                    velocidad: int = 100, audio_del_video: str = "original", formato: str = "auto", detalle: int = 0,
                    carpeta: str = "") -> str:
    """Crea videos MP4 que enseñan a tocar una canción (uno por instrumento), la tablatura en texto y un MIDI. Devuelve un id;
    tarda unos 10-20 min.

    audio: ruta del archivo (mp3, m4a, wav, flac, video…) o el id del adjunto del chat (32 letras y números + .mp3).
    No acepta enlaces: con un link de YouTube, baja antes el MP3 con ytdlp_descargar(url, solo_audio=true) y usa su ruta.
    instrumentos: auto (guitarras y bajo), guitarra, bajo, piano (notas que caen sobre el teclado) o todos.
    titulo y artista: si el usuario los dice, pásalos por separado. afinacion: vacío = la detecta; o estándar, drop D, medio tono
    abajo, un tono abajo, drop C…, o las notas de grave a aguda («D2 A2 D3 G3 B3 E4»).
    velocidad: 40-100, para practicar más lento sin cambiar el tono. audio_del_video: original, resaltar (el instrumento al
    frente), sin_instrumento (para tocar encima) o solo. formato: auto (guitarra y bajo verticales, piano horizontal), vertical
    u horizontal. detalle: de -3 (solo las notas más seguras) a 3 (también las dudosas).
    carpeta: dónde dejar los archivos, solo si el usuario la pide para esta vez («E:\\TABLATURAS»). Vacío = la de siempre; para
    cambiar la de siempre usa carpeta_tablaturas."""
    try:
        op = _opciones(titulo=titulo, artista=artista, instrumentos=instrumentos, afinacion=afinacion,
                       velocidad=velocidad, audio=audio_del_video, formato=formato, detalle=detalle)
        op["carpeta"] = destino.elegir(carpeta, proyecto.base())
        e = proyecto.crear(audio, op)
        if e.get("repetido"):
            if carpeta.strip():                             # la volvió a pedir, pero en otra carpeta
                proyecto.cambiar(e["id"], opciones={**e["opciones"], "carpeta": op["carpeta"]})
            return _json({"id": e["id"], "estado": e["estado"], "progreso": "%d %%" % e.get("progreso", 0), "ya_estaba_en_marcha": True,
                          "que_sigue": "Es la misma canción con las mismas opciones: sigue con este id. No consultes en bucle."})
        proyecto.lanzar(e["id"])
    except (ValueError, OSError) as x:
        return "Error: %s" % x
    return _json({"id": e["id"], "estado": "en marcha", "que_sigue": "Trabaja solo en segundo plano (unos 10-20 minutos; la primera vez "
                  "más, porque descarga los modelos, unos 420 MB). No consultes en bucle: avisa al usuario y espera."})


def _tiempo(s: Any) -> str:
    s = int(s or 0)
    return "%d min %02d s" % (s // 60, s % 60) if s >= 60 else "%d s" % s


def _notas(d: dict) -> dict:
    f = proyecto.carpeta(d["id"]) / "notas.json"
    if not f.is_file():
        raise ValueError("esa canción todavía no está transcrita (%s)." % d["estado"])
    return json.loads(f.read_text(encoding="utf-8"))


@mcp.tool()
def estado_tablatura(id: str) -> str:
    """Cómo va una tablatura. Si terminó, entrega los videos, la tablatura en texto y el MIDI al usuario en el chat."""
    try:
        d = proyecto.ver(id.strip())
        out: dict[str, Any] = {"id": d["id"], "titulo": d.get("titulo") or d["nombre_original"], "estado": d["estado"]}
        if d["estado"] in proyecto.ACTIVOS:
            out |= {"etapa": d.get("etapa"), "progreso": "%d %%" % d.get("progreso", 0)}
            if d.get("faltan_s"):
                out["faltan_aprox"] = _tiempo(d["faltan_s"])
        elif d["estado"] == "listo":
            c, N = proyecto.carpeta(d["id"]), _notas(d)
            out |= {"tardo": _tiempo(d.get("tardo_s")), "tempo": "%d BPM" % round(N["bpm"]) if N["bpm"] else "sin pulso claro",
                    "partes": [{"parte": p["nombre"], "notas": len(p["notas"]), "dudosas": "%d %%" % p["dudosas"],
                                **({"afinacion": p["afinacion"]} if p.get("afinacion") else {})} for p in N["partes"]],
                    **destino.en_estado(d, c), "avisos": d.get("avisos") or [],
                    "recuerda": "Di que es una transcripción automática y puede tener notas mal; se corrige con corregir_tablatura."}
        else:
            out |= {"detalle": d.get("error") or "", "que_sigue": "corregir_tablatura(id) sin más datos la retoma aprovechando lo ya hecho."}
    except (ValueError, OSError) as x:
        return "Error: %s" % x
    return _json(out)


def _reloj(s: float) -> str:
    return "%d:%05.2f" % (int(s) // 60, s % 60)


def _segundos(t: str) -> float:
    m = re.fullmatch(r"(?:(\d+):)?(\d+(?:[.,]\d+)?)", t.strip())
    if not m:
        raise ValueError("Tiempo no válido: «%s». Va como 1:23.4 o 83.4." % t[:20])
    return int(m.group(1) or 0) * 60 + float(m.group(2).replace(",", "."))


def _parte(N: dict, nombre: str) -> dict:
    if not nombre.strip():
        return N["partes"][0]
    q = _norma(nombre)
    for p in N["partes"]:
        if _norma(p["nombre"]) == q:
            return p
    for p in N["partes"]:
        if q in _norma(p["nombre"]):
            return p
    raise ValueError("No hay una parte «%s». Hay: %s." % (nombre[:40], ", ".join(p["nombre"] for p in N["partes"])))


def _donde(p: dict, q: dict) -> str:
    if p["instrumento"] == "piano":
        return trastes.nombre_nota(q["midi"]) + (" izq" if q.get("mano") == "i" else " der")
    return "%d/%d" % (len(p["cuerdas"]) - q["cuerda"], q["traste"])


@mcp.tool()
def ver_tablatura(id: str, parte: str = "", desde: str = "0:00", hasta: str = "") -> str:
    """Notas de una parte entre dos momentos, numeradas, para corregirlas. Guitarra y bajo: cuerda/traste, con la cuerda 1 = la más
    aguda. Piano: nota y mano. «?» = dudosa. parte: nombre como sale en estado_tablatura (vacío = la primera)."""
    try:
        d = proyecto.ver(id.strip())
        N = _notas(d)
        p = _parte(N, parte)
        a = _segundos(desde)
        b = _segundos(hasta) if hasta.strip() else a + 30
    except (ValueError, OSError) as x:
        return "Error: %s" % x
    filas, ult = [], None
    total = 0
    for n, q in enumerate(p["notas"], 1):
        if not a <= q["ini"] < b:
            continue
        total += 1
        if total > 300:
            filas.append("… (acorta el tramo para ver el resto)")
            break
        t = "%d=%s%s%s" % (n, {"h": "h", "p": "p"}.get(q.get("liga"), ""), _donde(p, q), "?" if q.get("duda") else "")
        if ult is not None and q["ini"] - ult < 0.03:
            filas[-1] += "  " + t
        else:
            filas.append("%s  %s" % (_reloj(q["ini"]), t))
        ult = q["ini"]
    cab = "%s%s · %d notas en total. Tramo %s a %s:" % (p["nombre"], " · afinación " + p["afinacion"] if p.get("afinacion") else "",
                                                       len(p["notas"]), _reloj(a), _reloj(b))
    return cab + "\n" + ("\n".join(filas) or "(sin notas en ese tramo)")


def _editar(p: dict, cambios: str) -> int:
    """Aplica los cambios a una parte. Devuelve cuántos."""
    piano = p["instrumento"] == "piano"
    nc = len(p.get("cuerdas") or [])
    ns: list = list(p["notas"])

    def lugar(t: str) -> dict:
        t = t.strip()
        if piano:
            m = re.fullmatch(r"([A-Ga-g])(#|b)?(\d)(?:\s*(izq|der)\w*)?", t)
            if not m:
                raise ValueError("En piano la nota va así: C4, F#3 izq, Bb5 der. No entiendo «%s»." % t[:30])
            v = trastes.LETRAS.index(m.group(1).upper()) + {"#": 1, "b": -1}.get(m.group(2), 0) + 12 * (int(m.group(3)) + 1)
            if not 21 <= v <= 108:
                raise ValueError("«%s» no está en el piano." % t)
            return {"midi": v, **({"mano": m.group(4)[0]} if m.group(4) else {})}
        m = re.fullmatch(r"(\d)\s*/\s*(\d{1,2})", t)
        if not m or not 1 <= int(m.group(1)) <= nc or int(m.group(2)) > 24:
            raise ValueError("Va como cuerda/traste, con la cuerda 1 = la más aguda: «2/5». No entiendo «%s»." % t[:30])
        c = nc - int(m.group(1))
        return {"cuerda": c, "traste": int(m.group(2)), "midi": p["cuerdas"][c] + int(m.group(2))}
    nuevas, n = [], 0
    for l in cambios.replace(";", "\n").splitlines():
        l = l.strip()
        if not l:
            continue
        n += 1
        if m := re.fullmatch(r"(?:borrar|quitar|-)\s*(\d+)(?:\s*-\s*(\d+))?", l, re.I):
            a, b = int(m.group(1)), int(m.group(2) or m.group(1))
            if not 1 <= a <= b <= len(ns):
                raise ValueError("No existe la nota %s (hay %d)." % (m.group(0), len(ns)))
            for i in range(a - 1, b):
                ns[i] = None
        elif m := re.fullmatch(r"\+\s*([\d:.,]+)\s+([^\s]+(?:\s+(?:izq|der)\w*)?)(?:\s+([\d.,]+)\s*s?)?", l, re.I):
            t, dur = _segundos(m.group(1)), float((m.group(3) or "0.3").replace(",", "."))
            nuevas.append({"ini": round(t, 3), "fin": round(t + max(0.05, min(20.0, dur)), 3), "fuerza": 0.6, "seguro": 1.0, **lugar(m.group(2))})
        elif m := re.fullmatch(r"(\d+)\s*[:=]\s*(.+)", l):
            i = int(m.group(1)) - 1
            if not 0 <= i < len(ns) or ns[i] is None:
                raise ValueError("No existe la nota %d (hay %d)." % (i + 1, len(ns)))
            ns[i] = {k: v for k, v in ns[i].items() if k not in ("duda", "liga")} | lugar(m.group(2)) | {"seguro": 1.0}
        else:
            raise ValueError("No entiendo «%s». Usa «12: 2/5» (mover), «borrar 12» o «borrar 12-20», y «+ 1:23.4 2/5 0.3» (agregar; "
                             "el último número es cuánto dura)." % l[:60])
    ns = sorted([q for q in ns if q] + nuevas, key=lambda q: (q["ini"], q["midi"]))
    if not ns:
        raise ValueError("Con esos cambios la parte queda sin notas.")
    if piano and any("mano" not in q for q in ns):
        for q in ns:
            q.setdefault("mano", "i" if q["midi"] < 60 else "d")
    p["notas"] = ns
    p["dudosas"] = round(100 * sum(1 for q in ns if q.get("duda")) / len(ns))
    return n


@mcp.tool()
def corregir_tablatura(id: str, cambios: str = "", parte: str = "", detalle: int = -99, afinacion: str = "", instrumentos: str = "",
                       velocidad: int = 0, audio_del_video: str = "", formato: str = "", desfase_ms: int = 0, titulo: str = "",
                       artista: str = "") -> str:
    """Corrige o cambia una tablatura y rehace los videos sin volver a separar los instrumentos. Solo cambia lo que indiques.

    cambios: por número de nota de ver_tablatura, uno por línea: «12: 2/5» la mueve a la cuerda 2 traste 5 (piano: «12: F#4»),
    «borrar 12» o «borrar 12-20», «+ 1:23.4 2/5 0.3» agrega una de 0,3 s. parte: a cuál se aplican.
    detalle: 1 a 3 si FALTAN notas, -1 a -3 si SOBRAN. Cambiar detalle, afinacion o instrumentos vuelve a elegir las notas y
    descarta las correcciones hechas a mano. velocidad: 40-100. audio_del_video: original, resaltar, sin_instrumento, solo.
    formato: auto, vertical, horizontal. desfase_ms: adelanta (negativo) o atrasa las notas. Sin cambios, retoma un trabajo cortado."""
    try:
        d = proyecto.ver(id.strip())
        if d["estado"] in proyecto.ACTIVOS:
            return "Error: todavía se está haciendo (%d %%)." % d.get("progreso", 0)
        op = d["opciones"]
        c = proyecto.carpeta(d["id"])
        nuevas = _opciones(titulo=titulo or op["titulo"], artista=artista or op["artista"], instrumentos=instrumentos or op["instrumentos"],
                           audio=audio_del_video or op["audio"], formato=formato or op["formato"], velocidad=velocidad or op["velocidad"],
                           detalle=op["detalle"] if detalle == -99 else detalle, afinacion=afinacion or op["afinacion"],
                           desfase=op.get("desfase", 0) + max(-10000, min(10000, desfase_ms)) / 1000)
        nuevas |= {k: op[k] for k in ("carpeta",) if k in op}
        otra_vez = any(nuevas[k] != op[k] for k in ("detalle", "afinacion", "instrumentos"))
        if otra_vez and cambios.strip():
            return "Error: cambia primero detalle, afinacion o instrumentos, y cuando termine corrige las notas (los números cambian)."
        pend = d.get("pendientes") if d["estado"] != "listo" else []
        if cambios.strip():
            N = _notas(d)
            p = _parte(N, parte)
            _editar(p, cambios)
            proyecto.guardar_json(c / "notas.json", N)
            pend = None if pend is None else sorted({*pend, p["nombre"]})
        if otra_vez:
            (c / "notas.json").unlink(missing_ok=True)
            pend = None
        elif nuevas != op:
            pend = None
        if d["estado"] == "listo" and nuevas == op and not cambios.strip():
            return "No indicaste ningún cambio: la tablatura sigue igual."
        proyecto.cambiar(d["id"], opciones=nuevas, pendientes=pend)
        proyecto.lanzar(d["id"])
    except (ValueError, OSError) as x:
        return "Error: %s" % x
    return _json({"id": d["id"], "estado": "en marcha", "que_sigue": "Rehace solo lo necesario, en segundo plano. No consultes en bucle."})


@mcp.tool()
def carpeta_tablaturas(carpeta: str = "", mover_las_hechas: bool = False) -> str:
    """La carpeta donde quedan SIEMPRE las tablaturas terminadas (videos, texto y MIDI). Úsala cuando el usuario diga «guárdalas
    siempre en E:\\TABLATURAS» o «que no queden en el disco C»: se recuerda para todos los chats, no queda otra copia y no hay
    que copiar ni borrar nada después. Si la carpeta no existe, la crea.
    carpeta: ruta completa; vacío = decir cuál es; «normal» = volver a la de RUFFS. mover_las_hechas: lleva también las ya terminadas."""
    try:
        return _json(destino.respuesta(proyecto, carpeta, mover_las_hechas, "las tablaturas"))
    except (ValueError, OSError) as x:
        return "Error: %s" % x


@mcp.tool()
def listar_tablaturas() -> str:
    """Tablaturas guardadas: id, título, instrumentos, velocidad, estado y tamaño."""
    out = [{"id": d["id"], "titulo": d.get("titulo") or d["nombre_original"], "artista": d.get("artista", ""),
            "partes": list((d.get("videos") or {}).keys()) or d["opciones"]["instrumentos"], "velocidad": "%d %%" % d["opciones"]["velocidad"],
            "estado": d["estado"], "progreso": d.get("progreso", 0), "mb": proyecto.peso_mb(d["id"])} for d in proyecto.listar()]
    return _json(out) if out else "Todavía no hay tablaturas. Crea una con crear_tablatura."


@mcp.tool()
def cancelar_tablatura(id: str) -> str:
    """Detiene una tablatura en marcha. Lo ya hecho queda guardado y se puede retomar."""
    try:
        d = proyecto.ver(id.strip())
        if d["estado"] not in proyecto.ACTIVOS:
            return "No está en marcha (estado: %s)." % d["estado"]
        proyecto.cancelar(d["id"])
    except ValueError as x:
        return "Error: %s" % x
    return "Cancelando: se detiene en unos segundos."


@mcp.tool()
def borrar_tablatura(id: str, confirmar: bool = False) -> str:
    """Borra una tablatura con todos sus archivos (no toca la canción original del usuario ni lo guardado en su carpeta). Pregunta antes de confirmar=true."""
    try:
        d = proyecto.ver(id.strip())
        if not confirmar:
            return "Se borraría «%s» (%d MB). Pregunta al usuario y repite con confirmar=true." % (
                d.get("titulo") or d["nombre_original"], proyecto.peso_mb(d["id"]))
        proyecto.borrar(d["id"])
    except (ValueError, OSError) as x:
        return "Error: %s" % x
    return "Borrada."


if __name__ == "__main__":
    mcp.run()
