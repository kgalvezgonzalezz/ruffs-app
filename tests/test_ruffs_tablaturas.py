"""Tablaturas (mcp_servers/tablaturas): digitación, manos, compases, MIDI, videos, correcciones y unión con el chat."""

import json
import os
import struct
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from mcp_servers.tablaturas import compas, dibujo, mastil, midi, modelos, proyecto, server, tablar, teclado, transcribir, trastes  # noqa: E402

EST = trastes.AFINACIONES["guitarra"]["estándar"]
BAJO = trastes.AFINACIONES["bajo"]["estándar"]


def nota(t, m, d=0.3, **k):
    return {"ini": t, "fin": t + d, "midi": m, "fuerza": 0.6, "seguro": 0.8, **k}


@pytest.fixture
def casa(tmp_path, monkeypatch):
    monkeypatch.setenv("RUFFS_TABLATURAS_DIR", str(tmp_path / "tab"))
    monkeypatch.setenv("RUFFS_KARAOKE_DIR", str(tmp_path / "kar"))
    return tmp_path


# ── cuerdas y trastes ────────────────────────────────────────────────────────

@pytest.mark.parametrize("acorde, postura", [
    ((40, 47, 52, 56, 59, 64), (0, 2, 2, 1, 0, 0)),         # Mi
    ((43, 47, 50, 55, 59, 67), (3, 2, 0, 0, 0, 3)),         # Sol
    ((45, 52, 57, 60, 64), (None, 0, 2, 2, 1, 0)),          # La menor
    ((48, 52, 55, 60, 64), (None, 3, 2, 0, 1, 0)),          # Do
    ((41, 48, 53, 57, 60, 65), (1, 3, 3, 2, 1, 1)),         # Fa con cejilla
])
def test_acordes_con_su_postura_de_siempre(acorde, postura):
    r = trastes.digitar([nota(0, m) for m in acorde], EST, 22)
    assert {q["cuerda"]: q["traste"] for q in r} == {i: t for i, t in enumerate(postura) if t is not None}


def test_cada_nota_digitada_suena_como_la_original():
    rng = np.random.default_rng(3)
    ns = [nota(i * 0.2, int(m)) for i, m in enumerate(rng.integers(40, 84, 120))]
    r = trastes.digitar(ns, EST, 22)
    assert len(r) == 120
    assert all(EST[q["cuerda"]] + q["traste"] == q["midi"] and 0 <= q["traste"] <= 22 for q in r)


def test_una_cuerda_no_da_dos_notas_a_la_vez():
    r = trastes.digitar([nota(i * 0.1, m, 2.0) for i, m in enumerate((64, 65, 67, 69, 71, 72))], EST, 22)
    por = {}
    for q in r:
        assert q["ini"] >= por.get(q["cuerda"], 0) - 1e-9
        por[q["cuerda"]] = q["fin"]


def test_dos_notas_pegadas_en_la_misma_cuerda():
    a = [dict(nota(t, m, seguro=s), cuerda=5, traste=m - 64) for t, m, s in ((1.0, 74, 0.4), (1.05, 64, 0.8), (1.25, 69, 0.5))]
    assert [q["midi"] for q in trastes.sin_choques(a)] == [64, 69]


def test_la_mano_no_salta_por_gusto():
    pent = [57, 60, 62, 64, 67, 69, 72, 74, 76, 79, 81, 84]
    r = trastes.digitar([nota(i * 0.15, m) for i, m in enumerate(pent + pent[::-1])], EST, 22)
    saltos = [abs(a["traste"] - b["traste"]) for a, b in zip(r, r[1:]) if a["traste"] and b["traste"]]
    assert max(saltos) <= 5


def test_acorde_imposible_pierde_la_nota_menos_segura():
    ns = [nota(0, 40, seguro=0.9), nota(0, 41, seguro=0.3), nota(0, 47, seguro=0.9)]      # 40 y 41 solo caben en la sexta
    assert sorted(q["midi"] for q in trastes.digitar(ns, EST, 22)) == [40, 47]


def test_afinacion_detectada():
    assert trastes.afinacion_probable([nota(i, m) for i, m in enumerate((40, 45, 52, 64))], "guitarra") == "estándar"
    assert trastes.afinacion_probable([nota(i, m) for i, m in enumerate((38, 45, 50, 38, 38, 55, 64))], "guitarra") == "drop D"
    assert trastes.afinacion_probable([nota(i, m) for i, m in enumerate((23, 23, 28, 33))], "bajo") == "5 cuerdas"


def test_afinacion_a_mano():
    assert trastes.afinacion_de("D2 A2 D3 G3 B3 E4", "guitarra")[1] == (38, 45, 50, 55, 59, 64)
    assert trastes.afinacion_de("estandar", "bajo") == ("estándar", BAJO)
    with pytest.raises(ValueError):
        trastes.afinacion_de("cualquier cosa", "guitarra")


def test_ligados_solo_cuando_es_evidente():
    a, b, c = ({"ini": t, "fin": t + 0.2, "midi": 60, "fuerza": f, "cuerda": 3, "traste": x} for t, f, x in
               ((0, 0.9, 5), (0.2, 0.5, 7), (0.4, 0.5, 5)))
    trastes.ligados([a, b, c])
    assert b["liga"] == "h" and "liga" not in c             # 7→5 se atacó igual de fuerte


def test_texto_de_la_tablatura():
    r = trastes.digitar([nota(0, 64), nota(1, 67), nota(2, 40)], EST, 22)
    t = trastes.texto(r, EST, [0, 2], 4).splitlines()
    assert t[1].startswith("e |0") and t[6].startswith("E |") and "3" in t[1]
    assert len({len(l) for l in t[1:7]}) == 1               # todas las líneas del mismo largo


# ── escuchar ─────────────────────────────────────────────────────────────────

def test_activaciones_a_notas():
    z = {k: np.zeros((300, 88), np.float32) for k in ("inicio", "fin", "suena", "fuerza")}
    for d, v in ((-2, 0.3), (-1, 0.6), (0, 0.9), (1, 0.6), (2, 0.3)):
        z["inicio"][100 + d, 39] = v
    z["suena"][100:180, 39], z["fuerza"][100, 39] = 0.9, 0.7
    (q,) = transcribir.notas(z)
    assert q["midi"] == 60 and abs(q["ini"] - 1.0) < 0.006 and abs(q["fin"] - 1.8) < 0.02


def test_el_segundo_voto_rescata_y_descarta():
    ns = [nota(1, 60, seguro=0.45), nota(2, 62, seguro=0.45), nota(3, 64, seguro=0.9)]
    r = transcribir.votar(ns, [[{"ini": 1.02, "midi": 60}]], 0.5)
    assert [q["midi"] for q in r] == [60, 64] and not r[0]["duda"]


def test_guitarras_a_cada_lado_se_separan():
    sr, ns = 44100, []
    y = np.zeros((2, sr * 12), np.float32)
    for i in range(48):
        t, lado, m = i * 0.24, i % 2, 52 + i % 7 + 7 * (i % 2)
        k = np.arange(int(0.22 * sr)) / sr
        s = sum(np.sin(2 * np.pi * 440 * 2 ** ((m - 69) / 12) * h * k) / h for h in (1, 2, 3)) * np.exp(-k * 4)
        y[lado, int(t * sr):int(t * sr) + len(k)] += 0.3 * s.astype(np.float32)
        ns.append(nota(t, m, 0.2))
    partes = dict(transcribir.partir_guitarras(ns, y))
    assert set(partes) == {"Guitarra izquierda", "Guitarra derecha"}
    assert all(q["midi"] < 59 for q in partes["Guitarra izquierda"]) and len(partes["Guitarra derecha"]) == 24
    assert [n for n, _ in transcribir.partir_guitarras(ns, np.stack([y.sum(0)] * 2))] == ["Guitarra"]


def test_limpiar_armonicos_y_bajo_de_a_una():
    g = trastes.limpiar([nota(0, 45, seguro=0.9), nota(0, 57, seguro=0.3, fuerza=0.2)], "guitarra")
    assert [q["midi"] for q in g] == [45]
    assert len(trastes.limpiar([nota(0, 33), nota(0.01, 40, seguro=0.5)], "bajo")) == 1


def test_grabacion_de_un_solo_instrumento():
    r = {"bateria": 0.0, "bajo": 0.1, "otros": 0.1, "voz": 0.001, "guitarra": 0.1, "piano": 0.7}
    assert tablar._solo(r, "auto") == "piano" and tablar._solo(r, "guitarra") == ""
    banda = {"bateria": 0.3, "bajo": 0.2, "otros": 0.1, "voz": 0.2, "guitarra": 0.2, "piano": 0.001}
    assert tablar._solo(banda, "auto") == ""
    assert tablar._cuales("auto", banda, "") == ["guitarra", "bajo"] and tablar._cuales("todos", banda, "") == ["guitarra", "bajo"]


# ── compases y MIDI ──────────────────────────────────────────────────────────

def test_compases_sin_huecos():
    p = [0.5 * i + 1 for i in range(40)]
    c, bpm = compas.regular(p, [1.0, 3.0, 7.0, 9.0, 11.0], 21)
    assert bpm == 120 and 5.0 in c and c[-1] >= 19 and np.allclose(np.diff(c)[1:], 2.0)
    assert compas.regular([], [], 10) == ([], 0.0)


def test_midi_bien_formado(tmp_path):
    f = tmp_path / "a.mid"
    midi.escribir(str(f), [{"nombre": "Guitarra", "instrumento": "guitarra", "notas": [nota(0.5, 64), nota(1.0, 67)]},
                           {"nombre": "Bajo", "instrumento": "bajo", "notas": [nota(0.5, 40)]}], 100)
    b = f.read_bytes()
    assert b[:4] == b"MThd" and struct.unpack(">HHH", b[8:14]) == (1, 3, 480)
    i, pistas = 14, 0
    while i < len(b):
        assert b[i:i + 4] == b"MTrk"
        i += 8 + struct.unpack(">I", b[i + 4:i + 8])[0]
        pistas += 1
    assert pistas == 3 and i == len(b) and bytes([0x90, 64]) in b


# ── piano y videos ───────────────────────────────────────────────────────────

def test_manos():
    ns = []
    for c in range(4):
        ns += [nota(c * 2 + i * 0.25, m, 0.24) for i, m in enumerate((45, 52, 57, 52, 57, 52, 57, 52))]
        ns += [nota(c * 2, m, 0.9) for m in (64, 69, 72)] + [nota(c * 2 + 1 + i * 0.25, m, 0.2) for i, m in enumerate((76, 78, 79, 76))]
    teclado.manos(ns)
    assert {q["mano"] for q in ns if q["midi"] < 60} == {"i"} and {q["mano"] for q in ns if q["midi"] > 60} == {"d"}


@pytest.mark.parametrize("formato", ["vertical", "horizontal"])
@pytest.mark.parametrize("inst, afin", [("guitarra", EST), ("bajo", BAJO), ("bajo", trastes.AFINACIONES["bajo"]["5 cuerdas"])])
def test_cuadros_del_mastil(formato, inst, afin):
    r = trastes.digitar([nota(1 + i * 0.4, afin[0] + m) for i, m in enumerate((0, 3, 5, 12, 15, 17))], afin, 20)
    e = mastil.Escena(r, inst, afin, "estándar", 8.0, "Canción", "Artista", "Parte", [0, 2, 4, 6], formato)
    assert abs(e.total - (e.entrada + 8 + dibujo.CIERRE)) < 1e-6 and e.notas[0]["ini"] >= 3.9
    for t in (0.8, 2.5, e.notas[2]["ini"] + 0.05, e.total - 4, e.total - 0.1):
        c = e.cuadro(t)
        assert c.shape == (e.H, e.W, 3) and c.dtype == np.uint8 and c.std() > 3
    q = e.notas[2]                                          # la ficha dorada está donde dice la cámara
    t = q["ini"] + 0.05
    x, y, _ = e._sitio(q, e.camara(t))
    zona = e.cuadro(t)[int(y) - 9:int(y) + 9, int(x) - 20:int(x) + 20].reshape(-1, 3).astype(int)
    assert ((zona[:, 0] > 200) & (zona[:, 2] < 170)).mean() > 0.25


@pytest.mark.parametrize("formato", ["vertical", "horizontal"])
def test_la_tecla_se_enciende_justo_a_tiempo(formato):
    e = teclado.Escena([nota(1, 60, 1.0, mano="d"), nota(2.5, 61, 0.5, mano="i")], 5.0, "Canción", formato=formato)
    q = e.notas[0]
    x0, x1 = e.x[60]
    punto = (slice(e.H - 40, e.H - 30), slice(int(x0) + 6, int(x1) - 6))
    antes, durante, despues = (e.cuadro(t)[punto].mean((0, 1)) for t in (q["ini"] - 0.05, q["ini"] + 0.3, q["fin"] + 0.5))
    assert antes[2] > 180 and durante[2] < 150 and abs(antes - despues).max() < 3
    arriba = e.cuadro(q["ini"] - 0.30)                      # 0,3 s antes la barra viene a esa distancia de la línea
    y = int(e.linea - 0.30 * e.vel)
    cx = int((x0 + x1) / 2 - (x1 - x0) * 0.36)
    assert arriba[y - 14, cx, 0] > arriba[y + 14, cx, 0] + 60


def test_se_puede_dibujar_en_cualquier_orden():
    e = teclado.Escena([nota(1, 60), nota(1.5, 64)], 4.0, "X")
    a = e.cuadro(5.0)
    e.cuadro(1.0)
    assert (a == e.cuadro(5.0)).all()


def test_video_de_punta_a_punta(tmp_path):
    av = pytest.importorskip("av")
    e = teclado.Escena([nota(0.2, 60)], 0.6, "Título", "Artista")
    e.total = 1.0
    f = tmp_path / "v.mp4"
    dibujo.escribir(e, np.zeros((2, 44100), np.float32), 44100, str(f), 2)
    with av.open(str(f)) as c:
        v = c.streams.video[0]
        assert (v.width, v.height, int(v.average_rate)) == (1920, 1080, 60) and c.streams.audio and c.metadata["artist"] == "Artista"
        assert sum(1 for _ in c.decode(video=0)) == 60


def test_en_varios_procesos_sale_igual(tmp_path, monkeypatch):
    av = pytest.importorskip("av")

    def video(nombre):
        r = trastes.digitar([nota(0.2, 64), nota(0.5, 67)], EST, 22)
        e = mastil.Escena(r, "guitarra", EST, "estándar", 1.0, "T", "A", "Guitarra")
        e.total = 0.5
        f = tmp_path / nombre
        dibujo.escribir(e, np.zeros((2, 44100), np.float32), 44100, str(f), 2)
        with av.open(str(f)) as c:
            v = c.streams.video[0].codec_context
            return [q.to_ndarray(format="rgb24") for q in c.decode(video=0)], (v.colorspace, v.color_range)
    a, ca = video("hilos.mp4")
    monkeypatch.setattr(dibujo, "PROCESOS_DESDE", 10)
    b, cb = video("procesos.mp4")
    assert len(a) == len(b) == 30 and ca == cb and all((x == y).all() for x, y in zip(a, b))


def test_las_franjas_del_mastil_no_dejan_costura():
    from PIL import Image
    r = trastes.digitar([nota(1, 64)], EST, 22)
    e = mastil.Escena(r, "guitarra", EST, "estándar", 4.0, "T")
    gris = Image.new("RGB", (e.W, e.H), (90, 90, 90))
    x, y, esc, ax, ay, _ = e.camara(5.0)
    e._pegar_instrumento(gris, x, y, esc, ax, ay, 1.0)
    entero = e.texturas[0].resize((e.W, e.H), Image.BICUBIC, box=(x - ax / esc, y - ay / esc, x + (e.W - ax) / esc, y + (e.H - ay) / esc)) \
        if x - ax / esc >= 0 and y - ay / esc >= 0 else None
    if entero is not None:
        z = np.asarray(entero).astype(float)
        esperado = z[..., :3] + 90 * (1 - z[..., 3:] / 255)
        assert np.abs(np.asarray(gris) - esperado).max() <= 3


# ── correcciones y servidor ──────────────────────────────────────────────────

def _proyecto_listo(casa, inst="guitarra"):
    a = casa / "Artista - Tema.mp3"
    a.write_bytes(b"x" * 100)
    e = proyecto.crear(str(a), server._opciones())
    ns = trastes.digitar([nota(i * 0.5, m) for i, m in enumerate((64, 67, 69, 71))], EST, 22)
    N = {"partes": [{"nombre": "Guitarra", "instrumento": "guitarra", "notas": ns, "afinacion": "estándar", "cuerdas": list(EST), "dudosas": 0}],
         "compases": [0, 2], "bpm": 120, "avisos": [], "solo": ""}
    proyecto.guardar_json(proyecto.carpeta(e["id"]) / "notas.json", N)
    proyecto.cambiar(e["id"], estado="listo", titulo="Tema", pendientes=[])
    return e["id"]


def test_corregir_notas(casa, monkeypatch):
    lanzados = []
    monkeypatch.setattr(proyecto, "lanzar", lanzados.append)
    i = _proyecto_listo(casa)
    assert "1=" in server.ver_tablatura(i) and "4 notas" in server.ver_tablatura(i)
    r = json.loads(server.corregir_tablatura(i, cambios="1: 2/5\nborrar 2-3\n+ 0:03.5 6/3 0.4"))
    assert r["estado"] == "en marcha" and lanzados == [i]
    ns = json.loads((proyecto.carpeta(i) / "notas.json").read_text(encoding="utf-8"))["partes"][0]["notas"]
    assert [(q["cuerda"], q["traste"], q["midi"]) for q in ns] == [(4, 5, 64), (ns[1]["cuerda"], ns[1]["traste"], 71), (0, 3, 43)]
    assert proyecto.leer(i)["pendientes"] == ["Guitarra"]


@pytest.mark.parametrize("cambio", ["99: 2/5", "1: 7/5", "1: 2/40", "bla", "borrar 1-4"])
def test_correcciones_invalidas_no_tocan_nada(casa, monkeypatch, cambio):
    monkeypatch.setattr(proyecto, "lanzar", lambda i: pytest.fail("no debía lanzarse"))
    i = _proyecto_listo(casa)
    antes = (proyecto.carpeta(i) / "notas.json").read_bytes()
    assert server.corregir_tablatura(i, cambios=cambio).startswith("Error")
    assert (proyecto.carpeta(i) / "notas.json").read_bytes() == antes


def test_cambiar_el_detalle_vuelve_a_elegir_las_notas(casa, monkeypatch):
    monkeypatch.setattr(proyecto, "lanzar", lambda i: None)
    i = _proyecto_listo(casa)
    server.corregir_tablatura(i, velocidad=70)
    assert (proyecto.carpeta(i) / "notas.json").is_file() and proyecto.leer(i)["pendientes"] is None
    server.corregir_tablatura(i, detalle=2)
    assert not (proyecto.carpeta(i) / "notas.json").exists()
    assert proyecto.leer(i)["opciones"]["velocidad"] == 70


def test_notas_de_piano_a_mano():
    p = {"nombre": "Piano", "instrumento": "piano", "notas": [nota(0, 60, mano="d")], "dudosas": 0}
    server._editar(p, "1: F#3 izq; + 1:02 Bb4")
    assert [(q["midi"], q["mano"]) for q in p["notas"]] == [(54, "i"), (70, "d")]


@pytest.mark.parametrize("malo", [{"instrumentos": "violin"}, {"velocidad": 20}, {"audio": "x"}, {"formato": "cuadrado"}, {"detalle": 9},
                                  {"afinacion": "zzz"}])
def test_opciones_invalidas(malo):
    with pytest.raises(ValueError):
        server._opciones(**malo)


def test_un_enlace_se_manda_a_ytdlp(casa):
    assert "ytdlp_descargar" in server.crear_tablatura("https://youtu.be/abc")


def test_la_misma_cancion_no_se_hace_dos_veces(casa, monkeypatch):
    monkeypatch.setattr(proyecto, "lanzar", lambda i: None)
    a = casa / "t.mp3"
    a.write_bytes(b"hola")
    uno = json.loads(server.crear_tablatura(str(a)))
    dos = json.loads(server.crear_tablatura(str(a), titulo="Otro título"))
    tres = json.loads(server.crear_tablatura(str(a), instrumentos="bajo"))
    assert dos["id"] == uno["id"] and dos["ya_estaba_en_marcha"] and tres["id"] != uno["id"]


def test_modelos_fijados():
    for m in modelos.MODELOS.values():
        assert len(m["rev"]) == 40 and m["licencia"] and all(len(a[3]) == 64 and a[2] > 1000 for a in m["archivos"])


def test_modelos_no_se_mezclan_con_los_del_karaoke(casa):
    from mcp_servers.karaoke import modelos as k
    assert "pistas" not in k.MODELOS and modelos.rutas("voto")[0].parent != k.carpeta()
    assert str(modelos.carpeta()).startswith(str(casa / "tab"))


# ── chat ─────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("texto", [
    "hazme la tablatura de esta canción", "créame las tablaturas de https://youtu.be/dQw4w9WgXcQ",
    "enséñame a tocar esta canción en guitarra", "quiero un video tipo synthesia de este tema", "¿cómo va la tablatura?",
    "make a guitar tab of this song", "genera los tabs de bajo"])
def test_el_chat_entiende_el_pedido(texto):
    from src.action_intents import classify_tool_intent
    assert classify_tool_intent(texto).category == "tablatura"


@pytest.mark.parametrize("texto", ["¿qué es una tablatura?", "hazme el karaoke de esta canción", "crea una tabla de gastos"])
def test_lo_que_no_es_tablatura(texto):
    from src.action_intents import classify_tool_intent
    assert classify_tool_intent(texto).category != "tablatura"


def test_entrega_los_archivos(casa, monkeypatch):
    from src import karaoke_chat, tablaturas_chat
    i = _proyecto_listo(casa)
    c = proyecto.carpeta(i)
    for n in ("a.mp4", "a.txt", "a.mid", "a.exe"):
        (c / n).write_bytes(b"1")
    destino = casa / "dueno"
    destino.mkdir()
    from src import office_files
    monkeypatch.setattr(office_files, "_owner_dir", lambda o: str(destino))
    vistos = []
    from src import artifacts
    monkeypatch.setattr(artifacts, "attach", lambda r, a: vistos.extend(a) or r)
    fuera = casa / "secreto.txt"
    fuera.write_text("x")
    d = {"id": i, "estado": "listo", "archivos": [str(c / n) for n in ("a.mp4", "a.txt", "a.mid", "a.exe")] + [str(fuera)]}
    tablaturas_chat.despues("mcp__tablaturas__estado_tablatura", {"output": json.dumps(d), "exit_code": 0}, "s", "alice")
    assert [v["file_name"] for v in vistos] == ["a.mp4", "a.txt", "a.mid"]
    assert karaoke_chat._entregar("alice", str(c / "a.mp4")) is None      # el karaoke no entrega lo que no es suyo


def test_detente_cancela_la_tablatura(casa, monkeypatch):
    from src import bg_jobs, karaoke_chat, tablaturas_chat
    i = _proyecto_listo(casa)
    import os
    proyecto.cambiar(i, estado="trabajando", proceso=os.getpid())
    reg = {"j": {"id": "j", "status": "running", "session_id": "s", "command": '"py" "x/tablar.py" --esperar %s' % i}}
    monkeypatch.setattr(bg_jobs, "refresh", lambda: reg)
    hechos = []
    monkeypatch.setattr(bg_jobs, "mark_followed_up", hechos.append)
    assert karaoke_chat.detener("detente", "s") == ""       # no es un karaoke: no se mete
    assert tablaturas_chat.detener("sigue con la tablatura", "s") == ""
    assert "canceló" in tablaturas_chat.detener("cancela la tablatura", "s")
    assert (proyecto.carpeta(i) / "cancelar").exists() and hechos == ["j"]


def test_estirar_sin_cambiar_el_tono():
    from mcp_servers.karaoke import tono
    t = np.arange(44100 * 2) / 44100
    x = np.stack([0.4 * np.sin(2 * np.pi * 440 * t)] * 2).astype(np.float32)
    y = tono.estirar(x, 100 / 70)
    assert abs(y.shape[1] - x.shape[1] / 0.7) < 3
    f = np.abs(np.fft.rfft(y[0, 20000:20000 + 65536] * np.hanning(65536)))
    assert abs(f.argmax() * 44100 / 65536 - 440) < 1.5


def test_las_herramientas_llegan_cuando_hacen_falta():
    from types import SimpleNamespace

    from src.tool_index import expand_mcp_selection
    m = SimpleNamespace(_tools={"ytdlp": [{"name": "ytdlp_descargar"}], "tablaturas": [{"name": "crear_tablatura"}],
                                "karaoke": [{"name": "crear_karaoke"}]},
                        _connections={"ytdlp": {"name": "yt-dlp"}, "tablaturas": {"name": "Tablaturas"}, "karaoke": {"name": "Karaoke"}},
                        is_builtin=lambda s: False)
    tab, yt = "mcp__tablaturas__crear_tablatura", "mcp__ytdlp__ytdlp_descargar"
    assert expand_mcp_selection(set(), "hazme la tablatura de https://ejemplo.com/tema", m) == {tab, yt}
    for q in ("enséñame a tocar esta canción", "quiero el piano estilo synthesia", "cómo va la tablatura"):
        assert expand_mcp_selection(set(), q, m) == {tab}, q
    for q in ("hola", "revisa el plano de la casa", "trabajo por la tarde", "baja el volumen", "karaoke de este tema"):
        assert tab not in expand_mcp_selection(set(), q, m), q


def test_un_enlace_para_tablatura_no_pide_el_resumen_del_video():
    from src.action_intents import youtube_para_usar
    assert youtube_para_usar("créame la tablatura de guitarra de https://youtu.be/dQw4w9WgXcQ")
    assert not youtube_para_usar("¿de qué trata https://youtu.be/dQw4w9WgXcQ?")


# ── carpeta de destino ───────────────────────────────────────────────────────

def test_carpeta_elegida_y_corregir_una_parte_no_redibuja_las_demas(casa, monkeypatch, tmp_path):
    from mcp_servers.karaoke import separar
    from mcp_servers.tablaturas import tablar

    d = tmp_path / "TABLATURAS"
    assert json.loads(server.carpeta_tablaturas(str(d)))["carpeta"] == str(d) and d.is_dir()
    hechos = []
    monkeypatch.setattr(proyecto, "lanzar", lambda i: None)
    monkeypatch.setattr(tablar.dibujo, "escribir", lambda e, y, sr, ruta, *a: (hechos.append(1), open(ruta, "wb").write(b"v%d" % len(hechos))))
    i = _proyecto_listo(casa)
    c = proyecto.carpeta(i)
    t = np.arange(separar.SR * 3) / separar.SR
    separar.guardar(str(c / "original.mp3"), np.stack([0.3 * np.sin(2 * np.pi * 220 * t)] * 2).astype(np.float32))
    N = json.loads((c / "notas.json").read_text(encoding="utf-8"))
    N["partes"].append(dict(json.loads(json.dumps(N["partes"][0])), nombre="Guitarra 2"))
    proyecto.guardar_json(c / "notas.json", N)
    tablar.hacer(i)
    e = json.loads(server.estado_tablatura(i))
    assert len(hechos) == 2 and len(e["archivos"]) == 4 and "NO los borres" in e["importante"]
    assert all(os.path.dirname(a) == str(d) and os.path.isfile(a) for a in e["archivos"])
    assert not [p for p in c.iterdir() if p.suffix in (".mp4", ".mid")]
    server.corregir_tablatura(i, cambios="borrar 1", parte="Guitarra 2")
    tablar.hacer(i)
    f = json.loads(server.estado_tablatura(i))
    assert len(hechos) == 3 and f["archivos"] == e["archivos"] and len(list(d.iterdir())) == 4
    assert open(f["archivos"][0], "rb").read() == b"v1" and open(f["archivos"][1], "rb").read() == b"v3"
    assert "sigue igual" in server.corregir_tablatura(i)
