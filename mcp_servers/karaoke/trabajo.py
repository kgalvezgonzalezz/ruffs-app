"""
trabajo.py - RUFFS karaoke: el proceso que hace el karaoke de principio a fin.

    python mcp_servers/karaoke/trabajo.py <id>             hace el trabajo
    python mcp_servers/karaoke/trabajo.py --esperar <id>   espera a que termine e imprime el resultado

Va aparte de RUFFS, con prioridad baja, y de a uno: los demás esperan su turno.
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

from mcp_servers.karaoke import alinear, destino, escuchar, letra, modelos, proyecto, separar, tono, video  # noqa: E402

MAX_MIN = 15
COROS = "Coros"


def hilos() -> int:
    n = os.cpu_count() or 4
    return max(2, n // 2)


class Avance:
    """Progreso global: cada etapa pesa según lo que suele tardar."""

    def __init__(self, pid: str, etapas: list[tuple[str, float]]):
        self.pid, self.etapas = pid, dict(etapas)
        self.total = sum(self.etapas.values())
        self.hecho, self.actual, self.ult, self.t0 = 0.0, "", 0.0, time.time()

    def etapa(self, clave: str, texto: str) -> None:
        if self.actual:
            self.hecho += self.etapas.get(self.actual, 0)
        self.actual, self.texto = clave, texto
        self.ult = 0.0
        self(0.0)
        print("[%s] %s" % (time.strftime("%H:%M:%S"), texto), flush=True)

    def __call__(self, f: float, texto: str = "") -> None:
        if time.time() - self.ult < 0.7 and f < 1:
            return
        self.ult = time.time()
        p = (self.hecho + self.etapas.get(self.actual, 0) * min(1.0, max(0.0, f))) / self.total
        van = time.time() - self.t0
        proyecto.cambiar(self.pid, progreso=min(99, int(p * 100)), etapa=texto or self.texto,
                         faltan_s=int(van / p * (1 - p)) if p > 0.04 and van > 15 else None)


def _turno(pid: str) -> None:
    """Un karaoke a la vez: espera a los que se crearon antes."""
    while True:
        if (proyecto.carpeta(pid) / "cancelar").exists():
            raise InterruptedError
        yo = proyecto.leer(pid)
        otros = [d for d in proyecto.listar() if d["id"] != pid and d["estado"] in proyecto.ACTIVOS
                 and (d["estado"] == "trabajando" or (d.get("lanzado", 0), d["id"]) < (yo.get("lanzado", 0), pid))]
        if not otros and not _tablatura_en_marcha():
            return
        time.sleep(3)


def _tablatura_en_marcha() -> bool:
    """Las tablaturas también ocupan la CPU entera: no van al mismo tiempo."""
    try:
        from mcp_servers.tablaturas import proyecto as tab

        return any(d["estado"] == "trabajando" for d in tab.listar())
    except (ImportError, OSError):
        return False


def _tono(x: np.ndarray, a: float, b: float) -> float:
    """Altura mediana (Hz) de un verso cantado, por autocorrelación. 0 si no se distingue."""
    y = x[int(a * 16000):int(b * 16000)]
    out = []
    n = 1024
    for i in range(0, len(y) - 2 * n, 800):
        q = y[i:i + 2 * n] - y[i:i + 2 * n].mean()
        e = float((q ** 2).sum())
        if e < 1e-3:
            continue
        F = np.fft.rfft(q * np.hanning(2 * n), 4 * n)
        r = np.fft.irfft(np.abs(F) ** 2)[:n]
        r = r / (r[0] + 1e-9)
        k0, k1 = 16000 // 900, 16000 // 75
        k = k0 + int(r[k0:k1].argmax())
        if r[k] > 0.45:
            out.append(16000 / k)
    return round(float(np.median(out)), 1) if len(out) >= 3 else 0.0


def _separar(pid: str, d: dict, av: Avance, parar) -> tuple[np.ndarray, np.ndarray, dict]:
    c = proyecto.carpeta(pid)
    op = d["opciones"]
    clave = "voz_rapida" if op.get("calidad") == "rapida" else "voz_maxima"
    f_voz, f_mus = c / "voz.flac", c / "musica.flac"
    coros = op.get("coros") == "mantener"
    f_cor = c / "coros.flac"
    av.etapa("leer", "Leyendo la canción")
    x, meta = separar.leer(str(proyecto.original(pid)), limite_s=MAX_MIN * 60)
    if np.abs(x).max() < 1e-4:
        raise ValueError("La grabación está en silencio.")
    pico = float(np.abs(x).max())
    if pico > 1:
        x = x / pico
    if not (f_voz.exists() and f_mus.exists() and d.get("separado_con") == clave):
        rutas = _modelo(clave, av)
        av.etapa("separar", "Separando la voz de la música")
        v = separar.Separador(clave, str(rutas[0]), hilos()).voz(x, 0.25 if clave == "voz_rapida" else 0.4, av, parar)
        separar.guardar(str(f_voz), v[0])
        separar.guardar(str(f_mus), x - v[0])
        if v.shape[0] > 1:
            separar.guardar(str(f_cor), v[1])
        proyecto.cambiar(pid, separado_con=clave)
        voz = v[0]
    else:
        voz = separar.leer(str(f_voz))[0][:, :x.shape[1]]
    if coros and not f_cor.exists():
        rutas = _modelo("voz_rapida", av)
        av.etapa("coros", "Separando los coros de la voz principal")
        v = separar.Separador("voz_rapida", str(rutas[0]), hilos()).voz(x, 0.25, av, parar)
        separar.guardar(str(f_cor), v[1])
    return x, voz, meta


def _modelo(clave: str, av: Avance):
    if modelos.listo(clave):
        return modelos.rutas(clave)
    av.etapa("modelo:" + clave, "Descargando el modelo que separa la voz (%d MB, solo esta vez)" % modelos.megas(clave))
    return modelos.asegurar(clave, av, lambda: (proyecto.carpeta(av.pid) / "cancelar").exists())


def _pista(pid: str, x: np.ndarray, op: dict, parar=None) -> np.ndarray:
    """Lo que suena en el karaoke: la música, con coros o con una guía suave de la voz si se pidió, en el tono pedido."""
    c = proyecto.carpeta(pid)
    y = separar.leer(str(c / "musica.flac"))[0]
    n = min(x.shape[1], y.shape[1])
    y = y[:, :n]
    if op.get("coros") == "mantener" and (c / "coros.flac").exists():
        q = separar.leer(str(c / "coros.flac"))[0]
        y[:, :min(n, q.shape[1])] += q[:, :n]
    g = min(1.0, max(0.0, float(op.get("voz_guia") or 0) / 100))
    if g:
        q = separar.leer(str(c / "voz.flac"))[0]
        y[:, :min(n, q.shape[1])] += q[:, :n] * g
    y = tono.cambiar(y, int(op.get("semitonos") or 0), separar.SR, parar)
    p = float(np.abs(y).max())
    return y / p * 0.84 if p > 0.84 else y                     # margen: AAC y MP3 suben los picos y saturarían


def hacer(pid: str) -> None:
    c = proyecto.carpeta(pid)

    def parar() -> bool:
        return (c / "cancelar").exists()

    d = proyecto.leer(pid)
    op, desde = d["opciones"], d.get("desde", "todo")
    solo_voz = d["tipo"] == "separar"
    clave = "voz_rapida" if op.get("calidad") == "rapida" else "voz_maxima"
    etapas = [("leer", 1)]
    if desde == "todo":
        etapas += [("modelo:" + k, 20) for k in {clave} | ({"voz_rapida"} if op.get("coros") == "mantener" else set())
                   if not modelos.listo(k)]
        etapas += [("separar", 60 if clave == "voz_maxima" else 25)]
        if op.get("coros") == "mantener" and clave == "voz_maxima":
            etapas.append(("coros", 25))
    if not solo_voz:
        if desde in ("todo", "letra"):
            etapas += [("whisper", 25)] if escuchar.modelo_a_usar()[1] else []
            etapas += [("modelo:" + k, 10) for k in alinear.modelos_para(op.get("idioma") or d.get("idioma") or "") if not modelos.listo(k)]
            etapas += [("buscar", 1), ("escuchar", 25), ("sincronizar", 12)]
        etapas.append(("video", 60))
    etapas.append(("guardar", 2))
    av = Avance(pid, etapas)
    avisos: list[str] = []

    x, voz, meta = _separar(pid, d, av, parar)
    meta = {k: html.unescape(str(v)) for k, v in meta.items()}
    dur = x.shape[1] / separar.SR
    t0, a0 = letra.titulo_de_nombre(d["nombre_original"])
    titulo = op.get("titulo") or letra.limpiar_titulo(meta.get("title") or "") or t0 or "Karaoke"
    artista = op.get("artista") or (meta.get("artist") or meta.get("album_artist") or "").strip() or a0
    d = proyecto.cambiar(pid, titulo=titulo, artista=artista, duracion=round(dur, 1), otros_nombres=[
        [op.get("titulo") or "", op.get("artista") or ""], [meta.get("title") or "", (meta.get("artist") or "").strip()], [t0, a0]])
    nombre = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "", (artista + " - " if artista else "") + titulo).strip(" .")[:90] or "Karaoke"
    etiqueta = {"title": titulo, **({"artist": artista} if artista else {})}

    if solo_voz:
        av.etapa("guardar", "Guardando las pistas")
        archivos = [("%s (instrumental).mp3" % nombre, _pista(pid, x, op)), ("%s (voz).mp3" % nombre, voz)]
        out = []
        for n, y in archivos:
            separar.guardar(str(c / n), y, meta=etiqueta)
            out.append(n)
        _fin(pid, out, avisos)
        return

    f_sinc = c / "sincronia.json"
    if desde in ("todo", "letra") or not f_sinc.exists():
        sinc = _letra_y_tiempos(pid, d, voz, dur, av, parar)
        f_sinc.write_text(json.dumps(sinc, ensure_ascii=False), encoding="utf-8")
    sinc = json.loads(f_sinc.read_text(encoding="utf-8"))
    avisos += sinc["avisos"]

    av.etapa("video", "Dibujando el video")
    pista = _pista(pid, x, op, parar)
    des = float(op.get("desfase") or 0)
    versos = []
    for v in sinc["versos"]:
        ps = [dict(p, ini=max(0.0, p["ini"] + des), fin=max(0.05, p["fin"] + des),
                   letras=[(i, t + des) for i, t in p.get("letras") or []]) for p in v["palabras"]]
        versos.append({"palabras": ps, "voz": v.get("voz", 0)})
    e = video.Escena(versos, dur, titulo, artista, tema=op.get("fondo") or "auto", imagen=op.get("imagen") or "",
                     tamano=op.get("tamano") or "1080p", energia=video.energia_de(pista, separar.SR), voces=sinc["voces"],
                     idioma=sinc.get("idioma", ""), colores=op.get("colores"))
    viejos = [p for p in c.iterdir() if p.suffix in (".mp4", ".mp3") and not p.name.startswith("original.")]
    en_tono = tono.nombre(int(op.get("semitonos") or 0))
    en_tono = ", " + en_tono if en_tono else ""
    f_mp4 = c / ("%s (karaoke%s).mp4" % (nombre, en_tono))
    r = video.escribir(e, pista, separar.SR, str(c / "nuevo.mp4"), hilos(), av, parar)
    av.etapa("guardar", "Guardando")
    for p in viejos:
        p.unlink(missing_ok=True)
    os.replace(c / "nuevo.mp4", f_mp4)
    f_mp3 = c / ("%s (instrumental%s).mp3" % (nombre, en_tono))
    separar.guardar(str(f_mp3), pista, meta=etiqueta)
    proyecto.cambiar(pid, fondo=e.tema, segundos_video=r["segundos"])
    _fin(pid, [f_mp4.name, f_mp3.name], avisos)


def _fin(pid: str, archivos: list[str], avisos: list[str]) -> None:
    d = proyecto.leer(pid)
    final = destino.terminar(proyecto, pid, archivos, avisos)
    proyecto.cambiar(pid, estado="listo", etapa="Listo", progreso=100, error="", retomado=0, faltan_s=0, **final,
                     terminado=time.time(), tardo_s=int(time.time() - (d.get("empezado") or time.time())), version=d.get("version", 0) + 1)


def _letra_y_tiempos(pid: str, d: dict, voz: np.ndarray, dur: float, av: Avance, parar) -> dict:
    c, op, avisos = proyecto.carpeta(pid), d["opciones"], []
    v16 = separar.remuestrear(voz, separar.SR, 16000)
    nivel = alinear.voz_activa(v16)
    idioma = (op.get("idioma") or "").lower()[:2]

    av.etapa("buscar", "Buscando la letra en línea")
    candidatas = []
    if not op.get("letra") and op.get("buscar", True):
        candidatas = letra.buscar(d["titulo"], d["artista"], dur)

    f_stt = c / "escuchado.json"
    if f_stt.exists():
        g = json.loads(f_stt.read_text(encoding="utf-8"))
        oidas, id_oido = g["palabras"], g["idioma"]
    else:
        if escuchar.modelo_a_usar()[1]:
            av.etapa("whisper", "Descargando Whisper para escuchar la letra (solo esta vez)")
            escuchar.asegurar(av)
        av.etapa("escuchar", "Escuchando la voz para comprobar la letra")
        oidas, id_oido, _ = escuchar.transcribir(v16, nivel, idioma, hilos(), "", av, parar)
        f_stt.write_text(json.dumps({"palabras": oidas, "idioma": id_oido}, ensure_ascii=False), encoding="utf-8")
    idioma = idioma or id_oido or "es"

    origen, coincide, lrc = "", None, ""
    if op.get("letra"):
        versos, voces = letra.interpretar(op["letra"], op.get("voces"))
        origen = "la que diste"
        if not versos:
            raise ValueError("La letra que se dio está vacía.")
        coincide = round(letra.puntaje(versos, oidas)[0], 3)
        if oidas and coincide < 0.3:
            avisos.append("La letra dada coincide poco con lo que se oye (%d %%): ¿es de esta canción?" % (coincide * 100))
    else:
        orden = letra.elegir(candidatas, oidas, dur)
        umbral = 0.38
        if op.get("buscar", True):                          # respaldo: probar con los otros nombres conocidos
            for t, a in letra.nombres_posibles(d["titulo"], d["artista"], *map(tuple, d.get("otros_nombres") or [])):
                if orden and orden[0][1]["coincide"] >= 0.6 or parar():
                    break
                ya = {x["texto"] for x in candidatas}
                candidatas += [x for x in letra.buscar(t, a, dur) if x["texto"] not in ya]
                orden = letra.elegir(candidatas, oidas, dur)
        if orden and orden[0][1]["coincide"] >= umbral:
            m = orden[0][1]
            versos, voces = letra.interpretar(m["texto"], op.get("voces"))
            origen, coincide, lrc = m["origen"], m["coincide"], m["lrc"]
            if coincide < 0.6:
                avisos.append("La letra de %s coincide solo en parte con lo que se oye (%d %%): conviene revisarla." % (origen, coincide * 100))
        else:
            if not oidas:
                raise ValueError("No se oye voz en esta canción y no encontré su letra. Si la tienes, pásala en «letra».")
            versos, voces = letra.de_transcripcion(oidas), list(op.get("voces") or [])
            origen = "transcripción (Whisper)"
            avisos.append(("Encontré letras en línea, pero ninguna coincide con esta grabación" if candidatas else
                           "No encontré la letra en línea") + ": usé lo que se oye. Puede tener palabras mal; revísala con ver_letra.")
    if origen in ("LRCLIB", "lyrics.ovh"):
        versos, notas = letra.completar(versos, oidas)
        avisos += notas

    # versos entre paréntesis = coros
    for v in versos:
        if re.fullmatch(r"\(.*\)", v["texto"]) and len(v["texto"]) > 3:
            if COROS not in voces:
                if not voces:
                    voces = [d["artista"] or "Voz"]
                voces.append(COROS)
            v["voz"] = voces.index(COROS)
    for clave, nombre in (op.get("quien_canta") or {}).items():      # «1-8»: «Ana»
        a, _, b = str(clave).partition("-")
        if a.strip().isdigit():
            if nombre not in voces:
                voces = voces or [d["artista"] or "Voz 1"]
                voces.append(nombre)
            for i in range(int(a) - 1, min(len(versos), int(b) if b.strip().isdigit() else int(a))):
                versos[i]["voz"] = voces.index(nombre)

    claves = alinear.modelos_para(idioma)
    for k in claves:
        _modelo(k, av)
    av.etapa("sincronizar", "Sincronizando cada letra con la voz")
    E = []
    for i, k in enumerate(claves):
        r = modelos.rutas(k)
        E.append(alinear.Acustico(str(r[0]), str(r[1]), hilos(), modelos.MODELOS[k].get("normaliza", False)).emisiones(
            v16, lambda f, i=i: av(0.85 * (i + f) / len(claves)), extra="".join(v["texto"] for v in versos)))
    em = alinear.mezclar(E)
    P = None
    for vuelta in range(3):
        partes = [v["texto"].split() for v in versos]
        win = alinear.ventanas_de(letra.anclas(versos, oidas, lrc), dur)
        try:
            P = alinear.alinear(em, partes, nivel, win)
        except ValueError:
            raise ValueError("La letra es demasiado larga para esta canción: ¿es la versión correcta?") from None
        sobran = _no_cantados(versos, P, letra.puntaje(versos, oidas)[1], nivel) if not op.get("letra") else []
        if not sobran or vuelta == 2 or len(sobran) > len(versos) // 2:
            break
        for i in sobran:
            avisos.append("No se canta en esta grabación y se quitó: «%s»" % versos[i]["texto"][:60])
        versos = [v for i, v in enumerate(versos) if i not in sobran]
    P = alinear.pulir(P, nivel, textos=[w for v in versos for w in v["texto"].split()])
    out, k, dudas = [], 0, []
    par = letra.puntaje(versos, oidas)[1]
    for i, v in enumerate(versos):
        ps, q = [], v["texto"].split()
        for w in q:
            ps.append(dict(P[k], texto=w, oida=par[k] >= 0))
            k += 1
        seg = float(np.mean([p["seguro"] for p in ps]))
        oida = sum(p["oida"] for p in ps) / len(ps)
        duda = seg < 0.12 and oida < 0.34
        if duda:
            dudas.append(i + 1)
        out.append({"n": i + 1, "voz": v.get("voz", 0), "palabras": ps, "seguro": round(seg, 3), "oida": round(oida, 2), "duda": duda,
                    "tono": _tono(v16, ps[0]["ini"], ps[-1]["fin"])})
    if dudas:
        avisos.append("Versos por revisar (no se pudieron confirmar escuchando): " + ", ".join(map(str, dudas[:20])))
    proyecto.cambiar(pid, origen_letra=origen, coincide=coincide, idioma=idioma, voces=voces)
    (c / "letra.txt").write_text("\n".join(v["texto"] for v in versos), encoding="utf-8")
    return {"versos": out, "voces": voces, "idioma": idioma, "avisos": avisos, "origen": origen}


def _no_cantados(versos: list[dict], P: list[dict], par: list[int], nivel: np.ndarray) -> list[int]:
    """Versos que no están en esta grabación: Whisper no oyó ni una palabra y el alineador tuvo que apretarlos."""
    out, k = [], 0
    for i, v in enumerate(versos):
        n = len(v["texto"].split())
        ps, qs = P[k:k + n], par[k:k + n]
        k += n
        if any(q >= 0 for q in qs):
            continue
        seg = float(np.mean([p["seguro"] for p in ps]))
        largo = max(0.02, ps[-1]["fin"] - ps[0]["ini"])
        rapido = sum(len(w) for w in v["texto"].split()) / largo
        a, b = int(ps[0]["ini"] * 50), int(ps[-1]["fin"] * 50) + 1
        mudo = float(np.mean(nivel[a:b] < -34)) if b > a else 1.0
        if seg < 0.05 and (rapido > 28 or mudo > 0.6):
            out.append(i)
    return out


def esperar(pid: str) -> int:
    while True:
        d = proyecto.ver(pid)
        if d["estado"] not in proyecto.ACTIVOS and not proyecto.retomar(pid):
            break
        time.sleep(2)
    if d["estado"] == "listo":
        print("El karaoke «%s» está listo (id %s). Llama ahora a estado_karaoke con ese id: entrega los archivos al "
              "usuario en el chat y trae los avisos sobre la letra." % (d.get("titulo", ""), pid))
        return 0
    print("El karaoke (id %s) no se terminó: %s %s" % (pid, d["estado"], d.get("error") or ""))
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
        proyecto.cambiar(pid, estado="error", etapa="Error", error="No alcanzó la memoria del equipo. Prueba con calidad «rapida».")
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
