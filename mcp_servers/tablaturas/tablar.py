"""
tablar.py - RUFFS tablaturas: el proceso que hace las tablaturas y los videos de principio a fin.

    python mcp_servers/tablaturas/tablar.py <id>             hace el trabajo
    python mcp_servers/tablaturas/tablar.py --esperar <id>   espera a que termine e imprime el resultado

Va aparte de RUFFS, con prioridad baja y de a uno. Guarda cada paso: al corregir o retomar no se repite lo ya hecho.
"""

from __future__ import annotations

import html
import json
import os
import re
import sys
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402

from mcp_servers.karaoke import destino, letra, proyecto as pk, separar as audio, tono  # noqa: E402
from mcp_servers.tablaturas import compas, mastil, midi, modelos, proyecto, teclado, transcribir as T, trastes  # noqa: E402
from mcp_servers.tablaturas import dibujo  # noqa: E402

MAX_MIN = 12
SR = audio.SR
# Fuentes que se promedian para cada instrumento: lo que el separador dejó en otra pista también cuenta.
FUENTES = {"bajo": (("bajo",),), "guitarra": (("guitarra",), ("guitarra", "otros"), ("guitarra", "otros", "piano")),
           "piano": (("piano",), ("piano", "otros"), ("piano", "otros", "guitarra"))}
UMBRAL = {"bajo": 0.30, "guitarra": 0.50, "piano": 0.60, "solo": 0.35}


def hilos() -> int:
    return max(2, (os.cpu_count() or 4) // 2)


class Avance:
    """Progreso global: cada etapa pesa según lo que suele tardar."""

    def __init__(self, pid: str, etapas: list[tuple[str, float]]):
        self.pid, self.etapas = pid, dict(etapas)
        self.hecho, self.actual, self.texto, self.ult, self.t0 = 0.0, "", "", 0.0, time.time()

    def etapa(self, clave: str, texto: str) -> None:
        self.hecho += self.etapas.get(self.actual, 0)
        self.actual, self.texto, self.ult = clave, texto, 0.0
        self(0.0)
        print("[%s] %s" % (time.strftime("%H:%M:%S"), texto), flush=True)

    def __call__(self, f: float) -> None:
        if time.time() - self.ult < 0.7 and f < 1:
            return
        self.ult = time.time()
        p = (self.hecho + self.etapas.get(self.actual, 0) * min(1.0, max(0.0, f))) / max(1e-9, sum(self.etapas.values()))
        van = time.time() - self.t0
        proyecto.cambiar(self.pid, progreso=min(99, int(p * 100)), etapa=self.texto,
                         faltan_s=int(van / p * (1 - p)) if p > 0.04 and van > 15 else None)


def _turno(pid: str) -> None:
    """De a uno: espera a las tablaturas anteriores y a que no haya un karaoke en marcha."""
    while True:
        if (proyecto.carpeta(pid) / "cancelar").exists():
            raise InterruptedError
        yo = proyecto.leer(pid)
        otros = [d for d in proyecto.listar() if d["id"] != pid and d["estado"] in proyecto.ACTIVOS
                 and (d["estado"] == "trabajando" or (d.get("lanzado", 0), d["id"]) < (yo.get("lanzado", 0), pid))]
        try:
            otros += [d for d in pk.listar() if d["estado"] in pk.ACTIVOS]
        except OSError:
            pass
        if not otros:
            return
        time.sleep(3)


def _modelo(clave: str, av: Avance, parar) -> str:
    if not modelos.listo(clave):
        av.etapa("modelo:" + clave, "Descargando %s (%d MB, solo esta vez)" % (modelos.MODELOS[clave]["nombre"], modelos.megas(clave)))
        modelos.asegurar(clave, av, parar)
    return str(modelos.rutas(clave)[0])


def _energia(x: np.ndarray) -> float:
    return float((x.astype(np.float64) ** 2).mean())


def _pistas(pid: str, x: np.ndarray, av: Avance, parar) -> dict[str, np.ndarray]:
    """bajo, guitarra, piano y otros. Se guardan: corregir no vuelve a separar."""
    c = proyecto.carpeta(pid)
    quiero = ("bajo", "guitarra", "piano", "otros")
    if proyecto.leer(pid).get("separado") and all((c / (n + ".flac")).is_file() for n in quiero):
        return {n: audio.leer(str(c / (n + ".flac")))[0][:, :x.shape[1]] for n in quiero}
    f = _modelo("pistas", av, parar)
    av.etapa("separar", "Separando los instrumentos")
    P = T.separar(x, f, hilos(), av, parar)
    total = sum(_energia(v) for v in P.values()) + 1e-12
    reparto = {n: round(_energia(v) / total, 4) for n, v in P.items()}
    for n in quiero:
        audio.guardar(str(c / (n + ".flac")), P[n])
    proyecto.cambiar(pid, separado=True, reparto=reparto)
    return {n: P[n] for n in quiero}


def _solo(reparto: dict[str, float], pedido: str) -> str:
    """¿Es una grabación de un solo instrumento? Entonces se transcribe entera, sin separar: queda mucho mejor."""
    if reparto["bateria"] + reparto["voz"] > 0.02:
        return ""
    g, p = reparto["guitarra"], reparto["piano"]
    if pedido in ("guitarra", "piano"):
        mio, otro = (g, p) if pedido == "guitarra" else (p, g)
        return pedido if mio + reparto["bajo"] + reparto["otros"] > 0.75 and mio > otro else ""
    return "" if max(g, p) < 0.45 else ("guitarra" if g > p else "piano")


def _cuales(pedido: str, reparto: dict[str, float], solo: str) -> list[str]:
    if solo:
        return [solo]
    if pedido in ("guitarra", "bajo", "piano"):
        return [pedido]
    # sin batería ni voz puede que una pista casi muda sea solo basura del separador
    hay = [n for n in ("guitarra", "bajo", "piano") if reparto[n] > (0.006 if n == "bajo" else 0.012)]
    if pedido == "todos":
        return hay or ["guitarra"]
    sin_piano = [n for n in hay if n != "piano"]
    return sin_piano or hay or ["guitarra"]


def _transcribir(pid: str, inst: str, x: np.ndarray, P: dict, solo: str, av: Avance, parar) -> list[dict]:
    """Notas candidatas con su seguridad, incluidas las dudosas: el umbral se aplica después y se puede cambiar."""
    c = proyecto.carpeta(pid)
    f = c / ("oido_%s%s.json" % (inst, "_solo" if solo else ""))
    if f.is_file():
        return json.loads(f.read_text(encoding="utf-8"))
    especialista = _modelo("piano" if inst == "piano" else "guitarra", av, parar)
    voto = _modelo("voto", av, parar) if inst != "bajo" else ""
    av.etapa("oir:" + inst, "Escuchando las notas: %s" % inst)
    mezclas = [x] if solo else [sum(P[n] for n in g) for g in FUENTES[inst]]
    suma: dict[str, np.ndarray] = {}
    votos = []
    for i, y in enumerate(mezclas):
        a = T.activaciones(audio.remuestrear(y, SR, T.SR_NOTAS), especialista, hilos(),
                           lambda v, i=i: av((i + v * 0.9) / len(mezclas)), parar)
        for k, v in a.items():
            suma[k] = suma[k] + v if k in suma else v
        if voto and i < 2:
            votos.append(T.notas_bp(audio.remuestrear(y, SR, 22050), voto, hilos()))
    ns = T.notas({k: v / len(mezclas) for k, v in suma.items()}, umbral=0.15)
    ns = T.votar(ns, votos, 0.15) if voto else ns
    proyecto.guardar_json(f, ns)
    return ns


def _partes(pid: str, d: dict, x: np.ndarray, av: Avance, parar) -> dict:
    """Transcribe y digita. Resultado en notas.json."""
    op = d["opciones"]
    P = _pistas(pid, x, av, parar)
    reparto = proyecto.leer(pid)["reparto"]
    solo = _solo(reparto, op["instrumentos"])
    avisos: list[str] = []
    f_comp = _modelo("compases", av, parar)
    av.etapa("compases", "Buscando el pulso y los compases")
    dur = x.shape[1] / SR
    pulso, comp = compas.pulsos(audio.remuestrear(x, SR, compas.SR), f_comp, hilos())
    comp, bpm = compas.regular(pulso, comp, dur)
    partes = []
    menos = float(op.get("detalle") or 0) * 0.07            # más detalle = umbral más bajo
    for inst in _cuales(op["instrumentos"], reparto, solo):
        oido = _transcribir(pid, inst, x, P, solo, av, parar)
        u = (UMBRAL["solo"] if solo else UMBRAL[inst]) - menos
        ns = []
        for q in oido:
            if q["seguro"] >= u:
                ns.append(dict(q, duda=q["seguro"] < u + 0.10))
        ns = trastes.limpiar(ns, inst)
        if len(ns) < 8:
            avisos.append("No se distinguen notas de %s en esta grabación." % inst)
            continue
        grupos = [(inst.capitalize(), ns)]
        if inst == "guitarra" and not solo:
            grupos = T.partir_guitarras(ns, P["guitarra"] + P["otros"])
        if inst != "piano":
            if op.get("afinacion"):
                nom, afin = trastes.afinacion_de(op["afinacion"], inst) if inst == "guitarra" or op["afinacion"] in trastes.AFINACIONES[inst] \
                    else ("estándar", trastes.AFINACIONES[inst]["estándar"])
            else:
                nom = trastes.afinacion_probable(ns, inst)
                afin = trastes.AFINACIONES[inst][nom]
        for nombre, g in grupos:
            parte = {"nombre": nombre, "instrumento": inst}
            if inst == "piano":
                teclado.manos(g)
                parte["notas"] = g
            else:
                g = trastes.sin_choques(trastes.digitar(g, afin, trastes.TRASTES[inst]))
                trastes.ligados(g)
                parte |= {"notas": g, "afinacion": nom, "cuerdas": list(afin)}
            dudas = sum(1 for q in g if q.get("duda"))
            parte["dudosas"] = round(100 * dudas / max(1, len(g)))
            partes.append(parte)
    if not partes:
        raise ValueError("No pude distinguir notas de %s en esta grabación. Prueba con otra versión de la canción o con «detalle» más alto."
                         % {"auto": "guitarra ni bajo", "todos": "guitarra, bajo ni piano"}.get(op["instrumentos"], op["instrumentos"]))
    return {"partes": partes, "compases": comp, "bpm": bpm, "avisos": avisos, "solo": solo}


def _sonido(modo: str, x: np.ndarray, P: dict, inst: str, solo: str) -> np.ndarray:
    """Lo que se oye en el video: la canción tal cual, con el instrumento al frente, sin él (para tocar encima) o él solo."""
    if modo == "original" or solo:
        y = x
    else:
        s = P[inst]
        resto = x[:, :s.shape[1]] - s
        y = {"resaltar": s * 1.25 + resto * 0.32, "sin_instrumento": resto, "solo": s * 1.2}[modo]
    p = float(np.abs(y).max())
    return y / p * 0.84 if p > 0.84 else y                  # margen: AAC sube los picos


def hacer(pid: str) -> None:
    c = proyecto.carpeta(pid)

    def parar() -> bool:
        return (c / "cancelar").exists()
    d = proyecto.leer(pid)
    op = d["opciones"]
    f_notas = c / "notas.json"
    etapas: list[tuple[str, float]] = [("leer", 1)]
    if not f_notas.is_file():
        etapas += [("modelo:" + k, 15) for k in modelos.MODELOS if not modelos.listo(k)]
        etapas += [("separar", 0 if d.get("separado") else 40), ("compases", 3)]
        etapas += [("oir:" + i, 12) for i in (("guitarra", "bajo") if op["instrumentos"] == "auto" else
                                              ("guitarra", "bajo", "piano") if op["instrumentos"] == "todos" else (op["instrumentos"],))]
    n_partes = len(json.loads(f_notas.read_text(encoding="utf-8"))["partes"]) if f_notas.is_file() else \
        {"auto": 2, "todos": 3}.get(op["instrumentos"], 1)
    etapas += [("video:%d" % i, 50) for i in range(n_partes)] + [("guardar", 1)]
    av = Avance(pid, etapas)
    av.etapa("leer", "Leyendo la canción")
    x, meta = audio.leer(str(proyecto.original(pid)), limite_s=MAX_MIN * 60)
    if np.abs(x).max() < 1e-4:
        raise ValueError("La grabación está en silencio.")
    pico = float(np.abs(x).max())
    x = x / pico if pico > 1 else x
    dur = x.shape[1] / SR
    meta = {k: html.unescape(str(v)) for k, v in meta.items()}
    t0, a0 = letra.titulo_de_nombre(d["nombre_original"])
    titulo = op.get("titulo") or letra.limpiar_titulo(meta.get("title") or "") or t0 or "Canción"
    artista = op.get("artista") or (meta.get("artist") or meta.get("album_artist") or "").strip() or a0
    proyecto.cambiar(pid, titulo=titulo, artista=artista, duracion=round(dur, 1))

    if not f_notas.is_file():
        proyecto.guardar_json(f_notas, _partes(pid, d, x, av, parar))
        proyecto.cambiar(pid, pendientes=None)
    N = json.loads(f_notas.read_text(encoding="utf-8"))
    d = proyecto.leer(pid)
    av.etapas = {k: v for k, v in av.etapas.items() if not k.startswith("video:") or int(k[6:]) < len(N["partes"])} | {
        "video:%d" % i: 50 for i in range(len(N["partes"]))}

    base = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "", (artista + " - " if artista else "") + titulo).strip(" .")[:80] or "Tablatura"
    vel = max(40, min(100, int(op.get("velocidad") or 100)))
    modo = op.get("audio") or "original"
    hacer_estas = d.get("pendientes")                       # al corregir una parte no se rehacen las demás
    videos = dict(d.get("videos") or {})
    P = None
    usados = set()
    for i, p in enumerate(N["partes"]):
        nombre = "%s (%s%s).mp4" % (base, p["nombre"].lower(), ", %d %%" % vel if vel < 100 else "")
        usados.add(nombre)
        if hacer_estas is not None and p["nombre"] not in hacer_estas and (
                (c / nombre).is_file() or destino.sigue(d.get("fuera") or {}, nombre)):
            videos[p["nombre"]] = nombre
            continue
        av.etapa("video:%d" % i, "Dibujando el video: %s" % p["nombre"].lower())
        if modo != "original" and not N["solo"] and P is None:
            P = {n: audio.leer(str(c / (n + ".flac")))[0][:, :x.shape[1]] for n in {q["instrumento"] for q in N["partes"]}}
        y = _sonido(modo, x, P or {}, p["instrumento"], N["solo"])
        r, des = 100 / vel, float(op.get("desfase") or 0)
        if vel < 100:
            y = tono.estirar(y, r, parar)
        ns = [dict(q, ini=max(0.0, q["ini"] + des) * r, fin=max(0.05, q["fin"] + des) * r) for q in p["notas"]]
        comp = [max(0.0, b + des) * r for b in N["compases"]]
        formato = op.get("formato") or "auto"
        if formato == "auto":
            formato = "horizontal" if p["instrumento"] == "piano" else "vertical"
        pie = "%d BPM" % round(N["bpm"]) if N["bpm"] else ""
        pie += (" · " if pie else "") + "al %d %% de velocidad" % vel if vel < 100 else ""
        if p["instrumento"] == "piano":
            e = teclado.Escena(ns, dur * r, titulo, artista, comp, formato, pie, p["nombre"])
        else:
            e = mastil.Escena(ns, p["instrumento"], tuple(p["cuerdas"]), p["afinacion"], dur * r, titulo, artista, p["nombre"], comp, formato, pie)
        dibujo.escribir(e, y, SR, str(c / "nuevo.mp4"), hilos(), av, parar)
        os.replace(c / "nuevo.mp4", c / nombre)
        videos[p["nombre"]] = nombre
        proyecto.cambiar(pid, videos=videos)
        if hacer_estas is None:                             # si se corta, retoma en la siguiente
            hacer_estas = [q["nombre"] for q in N["partes"]]
        hacer_estas = [n for n in hacer_estas if n != p["nombre"]]
        proyecto.cambiar(pid, pendientes=hacer_estas)

    av.etapa("guardar", "Guardando")
    archivos = [videos[p["nombre"]] for p in N["partes"]]
    con_tab = [p for p in N["partes"] if p["instrumento"] != "piano"]
    for viejo in c.iterdir():
        if viejo.suffix in (".mp4", ".txt", ".mid") and viejo.name != "registro.txt" and not viejo.name.startswith("original.") \
                and viejo.name not in usados:
            viejo.unlink(missing_ok=True)
    if con_tab:
        t = ["%s%s" % (titulo, " - " + artista if artista else ""), "Transcripción automática hecha en RUFFS: puede tener notas mal.",
             "h = hammer-on, p = pull-off" + (" · %d BPM" % round(N["bpm"]) if N["bpm"] else ""), ""]
        for p in con_tab:
            t += ["=== %s · afinación %s (%s, de grave a aguda) ===" % (p["nombre"], p["afinacion"],
                                                                      " ".join(trastes.nombre_nota(m) for m in p["cuerdas"])), "",
                  trastes.texto(p["notas"], tuple(p["cuerdas"]), N["compases"], dur), ""]
        f = c / ("%s (tablatura).txt" % base)
        f.write_text("\n".join(t), encoding="utf-8-sig")
        archivos.append(f.name)
    f = c / ("%s (notas).mid" % base)
    midi.escribir(str(f), N["partes"], N["bpm"])
    archivos.append(f.name)
    avisos = list(N["avisos"])
    for p in N["partes"]:
        if p["dudosas"] >= 15:
            avisos.append("%s: %d %% de las notas son dudosas; conviene revisarla." % (p["nombre"], p["dudosas"]))
    final = destino.terminar(proyecto, pid, archivos, avisos)
    d = proyecto.leer(pid)
    proyecto.cambiar(pid, estado="listo", etapa="Listo", progreso=100, error="", retomado=0, faltan_s=0, **final,
                     pendientes=[], terminado=time.time(), tardo_s=int(time.time() - (d.get("empezado") or time.time())))


def esperar(pid: str) -> int:
    while True:
        d = proyecto.ver(pid)
        if d["estado"] not in proyecto.ACTIVOS and not proyecto.retomar(pid):
            break
        time.sleep(2)
    if d["estado"] == "listo":
        print("La tablatura de «%s» está lista (id %s). Llama ahora a estado_tablatura con ese id: entrega los videos y archivos "
              "al usuario en el chat y trae los avisos." % (d.get("titulo", ""), pid))
        return 0
    print("La tablatura (id %s) no se terminó: %s %s" % (pid, d["estado"], d.get("error") or ""))
    return 0 if d["estado"] == "cancelado" else 1


def principal(pid: str) -> int:
    try:
        proyecto.cambiar(pid, proceso=os.getpid())
        _turno(pid)
        proyecto.cambiar(pid, estado="trabajando", empezado=time.time(), proceso=os.getpid())
        hacer(pid)
        return 0
    except (InterruptedError, modelos.Cancelado):
        proyecto.cambiar(pid, estado="cancelado", etapa="Cancelado", error="")
        return 0
    except (ValueError, RuntimeError) as e:
        traceback.print_exc()
        proyecto.cambiar(pid, estado="error", etapa="Error", error=str(e)[:400])
    except MemoryError:
        proyecto.cambiar(pid, estado="error", etapa="Error", error="No alcanzó la memoria del equipo.")
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        proyecto.cambiar(pid, estado="error", etapa="Error", error="%s: %s" % (type(e).__name__, str(e)[:300]))
    return 1


if __name__ == "__main__":
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass
    if sys.argv[1] == "--esperar":
        sys.exit(esperar(sys.argv[2]))
    sys.exit(principal(sys.argv[1]))
