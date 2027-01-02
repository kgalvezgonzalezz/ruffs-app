"""RUFFS: MCP de karaoke (mcp_servers/karaoke). Sin red ni modelos: letra, sincronización, audio, video y chat."""
from __future__ import annotations

import json
import os
import time

import numpy as np
import pytest

av = pytest.importorskip("av")

from mcp_servers.karaoke import alinear, fondos, letra, modelos, proyecto, separar, server, tono, trabajo, video


@pytest.fixture(autouse=True)
def datos(tmp_path, monkeypatch):
    monkeypatch.setenv("RUFFS_KARAOKE_DIR", str(tmp_path / "karaoke"))
    return tmp_path


def _oidas(txt, paso=0.4, t0=1.0):
    return [dict(texto=w, ini=t0 + i * paso, fin=t0 + i * paso + 0.3, p=0.9, corte=False) for i, w in enumerate(txt.split())]


# ── letra ────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("nombre,esperado", [
    ("a" * 32 + "__Los Prisioneros - Tren al Sur (Video Oficial) [HD].mp3", ("Tren al Sur", "Los Prisioneros")),
    ("03 - Yesterday.mp3", ("Yesterday", "")),
    ("mi_cancion.mp3", ("mi cancion", "")),
])
def test_titulo_y_artista_salen_del_nombre(nombre, esperado):
    assert letra.titulo_de_nombre(nombre) == esperado


def test_quien_canta_y_secciones():
    v, voces = letra.interpretar("[Verso 1: Ana]\nHola mundo (x2)\n[Luis]\n[00:12.30]Adiós\nAna: ya voy\nAna: otra\n[Coro]\nTodos ♪")
    assert voces == ["Ana", "Luis"]
    assert [(x["texto"], x["voz"]) for x in v] == [("Hola mundo", 0), ("Hola mundo", 0), ("Adiós", 1), ("ya voy", 0),
                                                    ("otra", 0), ("Todos", 0)]


def test_elige_la_letra_que_se_oye_y_no_la_del_mismo_nombre():
    oye = _oidas("camino por la calle mojada pensando en ti bajo la luna de abril")
    buena = {"texto": "Camino por la calle mojada\npensando en ti\nbajo la luna de abril", "duracion": 200, "lrc": ""}
    otra = {"texto": "I walk alone\nthrough the night\nunder the april moon", "duracion": 180, "lrc": "[00:01.00]x"}
    r = letra.elegir([otra, buena], oye, 180)
    assert r[0][1]["texto"] == buena["texto"] and r[0][1]["coincide"] > 0.9 and r[1][1]["coincide"] < 0.3


def test_agrega_el_coro_que_se_repite_y_no_inventa_otros():
    v = [dict(texto=t, voz=0) for t in ("uno dos tres cuatro", "coro bonito de prueba larga", "cinco seis siete ocho")]
    r, notas = letra.completar(v, _oidas("uno dos tres cuatro coro bonito de prueba larga cinco seis siete ocho coro bonito de prueba larga"))
    assert [x["texto"] for x in r][-1] == "coro bonito de prueba larga" and len(r) == 4 and notas
    r, _ = letra.completar(v, _oidas("uno dos tres cuatro coro bonito de prueba larga cinco seis siete ocho"))
    assert len(r) == 3


def test_los_tiempos_de_otra_version_no_se_usan():
    v = [dict(texto="verso numero %s aqui" % w, voz=0) for w in "alfa beta gama delta epsilon zeta".split()]
    oye = _oidas(" ".join(x["texto"] for x in v))
    ini = [oye[i * 4]["ini"] for i in range(6)]
    bueno = "\n".join("[%02d:%05.2f]%s" % (0, t + 0.5, x["texto"]) for t, x in zip(ini, v))
    malo = "\n".join("[%02d:%05.2f]%s" % (0, 3 + 7.3 * i ** 1.2, x["texto"]) for i, x in enumerate(v))
    sin = [o for i, o in enumerate(oye) if i != 8]                  # Whisper no oyó el inicio del tercer verso
    a = letra.anclas(v, sin, bueno)
    assert a[8] == pytest.approx(ini[2], abs=0.05)
    assert letra.anclas(v, sin, malo)[8] is None


# ── sincronización ───────────────────────────────────────────────────────────

def _emisiones(palabras, T, gritos=()):
    """Emisiones CTC ficticias: cada letra con su pico en el marco indicado."""
    letras = "abcdefghijklmnopqrstuvwxyz"
    E = {c: np.full(T, -9.0, np.float32) for c in letras}
    E["_"] = np.full(T, -0.05, np.float32)
    for w, t in palabras:
        for i, c in enumerate(w):
            E[c][t + i * 4] = -0.05
            E["_"][t + i * 4] = -5
    for a, b in gritos:
        for t in range(a, b, 3):
            E["_"][t] = -6
            E["x"][t] = -0.1
    E["?"] = np.max([E[c] for c in letras], 0) - 0.7
    return E


def test_alinea_cada_letra_con_repeticiones_y_gritos():
    pal = [("hola", 50), ("mundo", 90), ("hola", 300), ("todos", 340)]
    E = _emisiones(pal, 500, gritos=[(130, 280)])
    r = alinear.alinear(E, [["Hola,", "mundo"], ["¡Hola", "todos!"]])
    assert [round(p["ini"] * 50) for p in r] == [50, 90, 300, 340]
    assert [round(t * 50) for _, t in r[1]["letras"]] == [90, 94, 98, 102, 106]
    assert r[2]["letras"][0][0] == 1                                # la posición salta el «¡»


def test_las_anclas_evitan_irse_a_otro_estribillo():
    E = _emisiones([("coro", 50), ("coro", 400)], 600)
    libre = alinear.alinear(E, [["coro"]], None, [(7.0, 9.0)])
    assert round(libre[0]["ini"] * 50) == 400


def test_ventanas_descarta_anclas_fuera_de_orden():
    v = alinear.ventanas_de([1.0, 1.5, 90.0, 2.5, 3.0], 100.0, 1.0)
    assert v[2][1] <= 3.6 and v[4][0] >= 1.9


def test_letra_mas_larga_que_la_cancion():
    with pytest.raises(ValueError):
        alinear.alinear(_emisiones([], 20), [["palabra"] * 30])


def test_pulir_sostiene_la_nota_larga():
    nivel = np.full(500, -60, np.float32)
    nivel[45:200] = -5
    p = alinear.pulir([{"ini": 1.0, "fin": 1.2, "letras": [(0, 1.0)], "seguro": 1.0}], nivel)
    assert p[0]["ini"] == pytest.approx(0.9, abs=0.05) and p[0]["fin"] == pytest.approx(4.0, abs=0.1)


# ── audio ────────────────────────────────────────────────────────────────────

def _tono(s=2.0, f=440):
    t = np.arange(int(s * 44100)) / 44100
    return np.stack([np.sin(2 * np.pi * f * t), np.sin(2 * np.pi * f * 1.5 * t)]).astype(np.float32) * 0.4


def test_fourier_ida_y_vuelta():
    x = _tono()[:, :separar.SALTO * 180]
    assert np.abs(separar.istft(separar.stft(x), x.shape[1]) - x).max() < 1e-4


@pytest.mark.parametrize("ext,tol", [("flac", 1e-3), ("mp3", 0.05), ("wav", 1e-3)])
def test_guardar_y_leer(tmp_path, ext, tol):
    x = _tono()
    f = str(tmp_path / ("a." + ext))
    separar.guardar(f, x, meta={"title": "Prueba"} if ext == "mp3" else None)
    y, meta = separar.leer(f)
    n = min(x.shape[1], y.shape[1]) - 6000
    assert abs(y.shape[1] - x.shape[1]) < 4000
    assert np.sqrt(((y[:, 3000:n] - x[:, 3000:n]) ** 2).mean()) < tol
    if ext == "mp3":
        assert meta.get("title") == "Prueba"


@pytest.mark.parametrize("n", [30000, 400000, 900001])
@pytest.mark.parametrize("clave,marcos", [("voz_maxima", 801), ("voz_rapida", 1100)])
def test_trozos_con_fundido_no_dejan_costuras(n, clave, marcos):
    s = separar.Separador.__new__(separar.Separador)
    s.clave, s.marcos, s.largo = clave, marcos, (marcos - 1) * separar.SALTO
    s.trozo = lambda q: np.stack([q * 0.5] * (2 if clave == "voz_rapida" else 1))
    x = np.random.default_rng(1).normal(0, 0.1, (2, n)).astype(np.float32)
    v = s.voz(x, 0.3)
    assert v.shape[1:] == x.shape and np.abs(v[0] - x * 0.5).max() < 1e-5


# ── video ────────────────────────────────────────────────────────────────────

def _versos():
    def v(txt, t, voz=0):
        ps = [dict(texto=w, ini=t + i * 0.4, fin=t + i * 0.4 + 0.35, letras=[]) for i, w in enumerate(txt.split())]
        return {"palabras": ps, "voz": voz}
    return [v("Hola mundo querido", 1.0), v("cantemos juntos esta canción", 2.6, 1)]


def test_mp4_termina_con_hecho_en_ruffs_tres_segundos(tmp_path):
    x = _tono(5.0)
    e = video.Escena(_versos(), 5.0, "Prueba", "RUFFS", tema="neon", tamano="720p", energia=video.energia_de(x, 44100), voces=["Ana", "Luis"])
    assert e.entrada > 0 and len(e.logo) >= 60 and len(e.p_voces) == 2
    fin = e.entrada + 5.0
    assert e.total == pytest.approx(fin + 3.0)
    a, b = e.cuadro(fin + 1.0), e.cuadro(fin + 1.8)
    texto, perro = a[60:170, 300:980], a[250:680, 420:860]
    assert (texto.min(2) > 235).sum() > 1500                         # «Hecho en RUFFS» en blanco, arriba
    assert (perro.min(2) > 170).sum() > 8000                         # y el logo debajo…
    assert np.abs(a[250:680].astype(int) - b[250:680]).mean() > 1    # …animado
    f = str(tmp_path / "k.mp4")
    e.total = 0.5
    r = video.escribir(e, x, 44100, f, 2)
    with av.open(f) as c:
        assert c.streams.video[0].codec_context.name == "h264" and c.streams.audio[0].codec_context.name == "aac"
        assert sum(1 for _ in c.decode(video=0)) == r["cuadros"] == 15


def test_la_letra_se_pinta_de_izquierda_a_derecha():
    f = video.fuente("Manrope-Variable.woff2", 60, 800)
    v = video.Verso(_versos()[0]["palabras"], 0, "#ffd23f", f, 2 / 3)
    xs = []
    for t in np.linspace(1.0, 2.15, 24):
        c = v.capa(t)
        xs.append(int(((c[..., 2] < 120) & (c[..., 0] > 200)).any(0).nonzero()[0].max(initial=0)))
    assert xs == sorted(xs) and xs[-1] - xs[2] > v.w * 0.5
    assert max(np.diff(xs[2:])) < v.w * 0.2                          # fluido: sin saltos de palabra entera


@pytest.mark.parametrize("tema", sorted(fondos.TEMAS))
def test_la_letra_contrasta_con_todos_los_fondos(tema):
    im = fondos.Fondo(tema, 640, 360, "x").cuadro(12.0, 1.0, 1.0)
    zona = im[108:325, 60:580]                                      # de la línea anterior a la última visible
    zona = zona.reshape(-1, 3).astype(float)
    claro = np.percentile(zona @ [0.2126, 0.7152, 0.0722], 98)
    fondo = zona[np.argmin(np.abs(zona @ [0.2126, 0.7152, 0.0722] - claro))]
    assert video.contraste((255, 255, 255), fondo) > 4.5
    for c in fondos.TEMAS[tema]["voces"]:
        assert video.contraste(video._rgb(c), video.BORDE) > 7       # y siempre lleva borde oscuro


def test_verso_largo_se_parte_sin_salirse():
    f = video.fuente("Manrope-Variable.woff2", 90, 800)
    ps = [dict(texto=w, ini=i * 0.3, fin=i * 0.3 + 0.2) for i, w in enumerate(("una frase larguísima que nunca termina " * 4).split())]
    r = video.partir(ps, f, 1650)
    assert sum(map(len, r)) == len(ps)
    assert all(f.getlength(" ".join(p["texto"] for p in l)) <= 1650 for l in r)


# ── proyectos y servidor ─────────────────────────────────────────────────────

@pytest.fixture
def cancion(tmp_path):
    f = tmp_path / "Ana - Prueba.mp3"
    separar.guardar(str(f), _tono(1.0))
    return str(f)


@pytest.fixture
def sin_lanzar(monkeypatch):
    lanz = []
    monkeypatch.setattr(proyecto, "lanzar", lambda pid, desde="todo": lanz.append((pid, desde)))
    return lanz


def test_crear_valida_y_no_toca_el_original(cancion, sin_lanzar):
    antes = open(cancion, "rb").read()
    assert server.crear_karaoke("C:/no/existe.mp3").startswith("Error")
    assert "Fondo no válido" in server.crear_karaoke(cancion, fondo="feo")
    d = json.loads(server.crear_karaoke(cancion, fondo="neon", voces="Ana, Luis", quien_canta="1-2: Ana; 3: Luis"))
    e = proyecto.leer(d["id"])
    assert e["opciones"]["quien_canta"] == {"1-2": "Ana", "3": "Luis"} and sin_lanzar == [(d["id"], "todo")]
    assert "confirmar=true" in server.borrar_karaoke(d["id"])
    proyecto.cambiar(d["id"], estado="listo")
    assert server.borrar_karaoke(d["id"], True) == "Borrado." and open(cancion, "rb").read() == antes


@pytest.mark.parametrize("pid", ["../../x", "", "zzzzzzzzzz", "0123456789ab"])
def test_id_no_valido(pid):
    assert server.estado_karaoke(pid).startswith("Error")


def test_trabajo_cortado_queda_interrumpido(cancion, sin_lanzar):
    pid = json.loads(server.crear_karaoke(cancion))["id"]
    proyecto.cambiar(pid, estado="trabajando", proceso=0, lanzado=time.time() - 60)
    assert json.loads(server.estado_karaoke(pid))["estado"] == "interrumpido"
    server.corregir_karaoke(pid)
    assert sin_lanzar[-1] == (pid, "todo")


def test_corregir_versos_y_solo_rehace_lo_necesario(cancion, sin_lanzar):
    pid = json.loads(server.crear_karaoke(cancion))["id"]
    s = {"voces": ["Ana", "Luis"], "origen": "x", "versos": [
        {"n": i + 1, "voz": i % 2, "duda": i == 1, "tono": 220, "palabras": [{"texto": t, "ini": i, "fin": i + 0.5}]} for i, t in enumerate("abc")]}
    (proyecto.carpeta(pid) / "sincronia.json").write_text(json.dumps(s), encoding="utf-8")
    proyecto.cambiar(pid, estado="listo", coincide=0.9)
    assert "EN DUDA" in server.ver_letra(pid)
    server.corregir_karaoke(pid, cambios_de_letra="2: nuevo\n3:\n1+: agregado")
    assert proyecto.leer(pid)["opciones"]["letra"] == "[Ana]\na\nagregado\n[Luis]\nnuevo" and sin_lanzar[-1][1] == "letra"
    server.corregir_karaoke(pid, fondo="galaxia", desfase_ms=-150)
    op = proyecto.leer(pid)["opciones"]
    assert sin_lanzar[-1][1] == "video" and op["fondo"] == "galaxia" and op["desfase"] == -0.15 and "nuevo" in op["letra"]
    assert server.corregir_karaoke(pid, cambios_de_letra="99: x").startswith("Error")


# ── cambio de tono ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("st", [-12, -4, -1, 1, 3, 12])
def test_cambia_el_tono_sin_cambiar_el_largo_ni_el_volumen(st):
    t = np.arange(separar.SR * 3) / separar.SR
    x = np.stack([0.4 * np.sin(2 * np.pi * 440 * t), 0.2 * np.sin(2 * np.pi * 440 * t)]).astype(np.float32)
    y = tono.cambiar(x, st)
    q = y[:, separar.SR:separar.SR * 2]
    F = np.abs(np.fft.rfft(q[0] * np.hanning(q.shape[1])))
    assert y.shape == x.shape and F.argmax() == pytest.approx(440 * 2 ** (st / 12), abs=1)       # ventana de 1 s: 1 Hz
    assert np.abs(q).max(1) == pytest.approx([0.4, 0.2], rel=0.05)                               # volumen y estéreo


@pytest.mark.parametrize("st", [-5, -1, 1, 5])
def test_los_golpes_siguen_en_su_sitio(st):
    x = np.zeros((2, separar.SR * 4), np.float32)
    golpes = [int(separar.SR * s) for s in (0.02, 1.0, 2.5, 3.9)]
    r = np.random.default_rng(1)
    for g in golpes:
        x[:, g:g + 800] = r.normal(0, 0.3, 800) * np.exp(-np.arange(800) / 200)
    e = np.convolve(np.abs(tono.cambiar(x, st)[0]), np.ones(400) / 400, "same")
    for g in golpes:
        a = max(0, g - 8000)
        assert abs(a + int(e[a:g + 8000].argmax()) - g - 150) < 0.02 * separar.SR


def test_tono_en_contrafase_silencio_y_audio_corto():
    t = np.arange(separar.SR) / separar.SR
    x = np.stack([np.sin(2 * np.pi * 300 * t), -np.sin(2 * np.pi * 300 * t)]).astype(np.float32) * 0.5
    y = tono.cambiar(x, 2)[:, 9000:-9000]
    assert np.abs(y).max() == pytest.approx(0.5, rel=0.05) and np.abs(y[0] + y[1]).max() < 0.02
    assert not tono.cambiar(np.zeros((2, 9000), np.float32), 3).any()
    assert tono.cambiar(np.ones((2, 10), np.float32), -3).shape == (2, 10) and tono.cambiar(x, 0) is x


def test_los_picos_nuevos_no_bajan_el_volumen_de_la_cancion():
    r = np.random.default_rng(2)
    x = np.clip(np.stack([r.normal(0, 0.21, separar.SR * 4)] * 2), -0.9, 0.9).astype(np.float32)     # pico/volumen de un disco actual
    y = tono.cambiar(x, -1)
    assert np.abs(y).max() <= 0.9 * 1.001 and y[:, 5000:-5000].std() > 0.9 * x.std()
    z = np.full((2, 20000), 0.5, np.float32)
    z[:, 9000] = 2.0
    q = tono._limitar(z, 0.6)
    assert np.abs(q).max() <= 0.6001 and np.array_equal(q[:, :7900], z[:, :7900]) and np.array_equal(q[:, 10100:], z[:, 10100:])


def test_tono_se_cancela():
    with pytest.raises(InterruptedError):
        tono.cambiar(np.zeros((2, 9000), np.float32), 1, cancelar=lambda: True)


@pytest.mark.parametrize("st,texto", [(0, ""), (1, "medio tono más alto"), (-1, "medio tono más bajo"), (2, "1 tono más alto"),
                                       (-3, "1 tono y medio más bajo"), (4, "2 tonos más alto"), (-5, "2 tonos y medio más bajo")])
def test_nombre_del_tono(st, texto):
    assert tono.nombre(st) == texto


def test_crear_y_corregir_el_tono(cancion, sin_lanzar):
    assert "medio tono = 1" in server.crear_karaoke(cancion, semitonos=0.5)
    assert server.crear_karaoke(cancion, semitonos=13).startswith("Error") and not sin_lanzar
    pid = json.loads(server.crear_karaoke(cancion, semitonos=-4))["id"]
    assert proyecto.leer(pid)["opciones"]["semitonos"] == -4
    otro = json.loads(server.crear_karaoke(cancion, semitonos=1))
    assert otro["id"] != pid and "ya_estaba_en_marcha" not in otro
    (proyecto.carpeta(pid) / "sincronia.json").write_text("{}", encoding="utf-8")
    proyecto.cambiar(pid, estado="listo")
    r = json.loads(server.corregir_karaoke(pid, semitonos=1))                 # se suma al que tiene
    assert proyecto.leer(pid)["opciones"]["semitonos"] == -3 and sin_lanzar[-1] == (pid, "video")
    assert r["tono"] == "1 tono y medio más bajo que la canción (-3 semitonos)" == json.loads(server.estado_karaoke(pid))["tono"]
    server.corregir_karaoke(pid, fondo="neon")
    assert proyecto.leer(pid)["opciones"]["semitonos"] == -3                   # otra corrección no lo cambia
    assert server.corregir_karaoke(pid, semitonos=-10).startswith("Error")
    server.corregir_karaoke(pid, semitonos=2, tono_original=True)
    assert proyecto.leer(pid)["opciones"]["semitonos"] == 2
    server.corregir_karaoke(pid, tono_original=True)
    assert proyecto.leer(pid)["opciones"]["semitonos"] == 0


def test_corregir_el_tono_de_un_karaoke_de_antes(cancion, sin_lanzar):
    pid = json.loads(server.crear_karaoke(cancion))["id"]
    op = proyecto.leer(pid)["opciones"]
    del op["semitonos"]
    proyecto.cambiar(pid, estado="listo", opciones=op)
    assert json.loads(server.estado_karaoke(pid))["tono"] == "el original" and "el original" in server.listar_karaokes()
    server.corregir_karaoke(pid, semitonos=-1)
    assert proyecto.leer(pid)["opciones"]["semitonos"] == -1


def test_la_pista_sale_en_el_tono_pedido_sin_saturar(cancion, sin_lanzar):
    pid = json.loads(server.crear_karaoke(cancion))["id"]
    x = _tono(3.0) / np.abs(_tono(3.0)).max()
    separar.guardar(str(proyecto.carpeta(pid) / "musica.flac"), x)
    y = trabajo._pista(pid, x, {"semitonos": 12})
    F = np.abs(np.fft.rfft(y[0, 22050:66150] * np.hanning(44100)))
    assert F.argmax() == pytest.approx(880, abs=1) and np.abs(y).max() <= 0.841 and y.shape == x.shape


def test_no_cantados():
    v = [dict(texto="hola que tal"), dict(texto="esto no se canta nunca aqui")]
    P = [dict(ini=1 + i * .3, fin=1.2 + i * .3, seguro=.8) for i in range(3)] + [dict(ini=2 + i * .02, fin=2.02 + i * .02, seguro=.01) for i in range(6)]
    assert trabajo._no_cantados(v, P, [0, 1, 2] + [-1] * 6, np.zeros(500)) == [1]


def test_tono_distingue_voces():
    t = np.arange(16000) / 16000
    for f in (110, 247):
        x = sum(np.sin(2 * np.pi * f * k * t) / k for k in range(1, 6)).astype(np.float32) * 0.2
        assert trabajo._tono(x, 0, 1) == pytest.approx(f, rel=0.03)


def test_modelos_fijados_y_con_licencia_libre():
    for m in modelos.MODELOS.values():
        assert len(m["rev"]) == 40 and m["licencia"] in ("MIT", "Apache-2.0")
        assert all(len(a[3]) == 64 and a[2] > 0 for a in m["archivos"])


# ── chat ─────────────────────────────────────────────────────────────────────

def test_al_terminar_avisa_y_entrega_las_tarjetas(tmp_path, monkeypatch):
    from src import bg_jobs, constants, karaoke_chat

    monkeypatch.setattr(constants, "DATA_DIR", str(tmp_path / "datos"))
    lanz = []
    monkeypatch.setattr(bg_jobs, "launch", lambda cmd, **k: lanz.append((cmd, k)))
    pid = "0123456789"
    r = karaoke_chat.despues("mcp__karaoke__crear_karaoke", {"output": json.dumps({"id": pid}), "exit_code": 0}, "ses", "ana")
    assert "--esperar " + pid in lanz[0][0] and lanz[0][1]["session_id"] == "ses" and "avisará" in r["output"]
    assert karaoke_chat.despues("mcp__karaoke__crear_karaoke", {"output": "Error: x", "exit_code": 0}, "ses", "ana")["output"] == "Error: x"
    assert len(lanz) == 1
    c = proyecto.base() / "proyectos" / pid
    c.mkdir()
    (c / "Tema (karaoke).mp4").write_bytes(b"video")
    fuera = tmp_path / "secreto.mp4"
    fuera.write_bytes(b"no")
    res = {"output": json.dumps({"id": pid, "estado": "listo", "archivos": [str(c / "Tema (karaoke).mp4"), str(fuera)]}), "exit_code": 0}
    a = karaoke_chat.despues("mcp__karaoke__estado_karaoke", res, "ses", "ana")
    b = karaoke_chat.despues("mcp__karaoke__estado_karaoke", res, "ses", "ana")
    assert a["file_name"] == "Tema (karaoke).mp4" and a["file_url"] == b["file_url"] and not a.get("extra_files")


def test_la_misma_cancion_no_se_hace_dos_veces(cancion, sin_lanzar, tmp_path):
    a = json.loads(server.crear_karaoke(cancion, titulo="Dracula", artista="Tame Impala", fondo="neon"))
    b = json.loads(server.crear_karaoke(cancion, titulo="dracula", fondo="neon"))
    assert b["id"] == a["id"] and b["ya_estaba_en_marcha"] and len(sin_lanzar) == 1
    otro = json.loads(server.crear_karaoke(cancion, fondo="galaxia"))        # otras opciones: es otro video
    assert otro["id"] != a["id"] and otro["otros_de_esta_cancion_en_marcha"] == [a["id"]]
    assert json.loads(server.separar_voz(cancion))["id"] not in (a["id"], otro["id"])
    proyecto.cancelar(a["id"])                                               # cancelado o listo: se puede pedir de nuevo
    c = json.loads(server.crear_karaoke(cancion, fondo="neon"))
    assert c["id"] != a["id"]
    proyecto.cambiar(c["id"], estado="listo")
    assert json.loads(server.crear_karaoke(cancion, fondo="neon"))["id"] != c["id"]


def test_el_mismo_video_bajado_dos_veces_es_la_misma_cancion(sin_lanzar, tmp_path):
    ids = []
    for i, n in enumerate(("Canal - Tema [HWyzKmXquJk].mp3", "Tema (Lyrics) [HWyzKmXquJk].mp3", "Tema [aaaaaaaaaaa].mp3")):
        f = tmp_path / str(i) / n
        f.parent.mkdir()
        separar.guardar(str(f), _tono(1.0 + i / 10))
        ids.append(json.loads(server.crear_karaoke(str(f)))["id"])
    assert ids[0] == ids[1] != ids[2]


@pytest.mark.parametrize("enlace", ["https://www.youtube.com/watch?v=HWyzKmXquJk", "youtu.be/HWyzKmXquJk"])
def test_un_enlace_indica_bajar_antes_el_mp3(enlace, sin_lanzar):
    r = server.crear_karaoke(enlace)
    assert r.startswith("Error") and "ytdlp_descargar" in r and not sin_lanzar


@pytest.fixture
def esperas(monkeypatch):
    from src import bg_jobs

    filas = {}

    def espera(sesion, pid):
        k = "t%d" % len(filas)
        filas[k] = {"id": k, "session_id": sesion, "status": "running", "followed_up": False,
                    "command": '"py" "C:/x/mcp_servers/karaoke/trabajo.py" --esperar ' + pid}
    monkeypatch.setattr(bg_jobs, "refresh", lambda: filas)
    monkeypatch.setattr(bg_jobs, "mark_followed_up", lambda k: filas[k].update(followed_up=True))
    monkeypatch.setattr(bg_jobs, "launch", lambda cmd, session_id, **k: espera(session_id, cmd.split()[-1]))
    return filas


def test_detente_cancela_el_karaoke_de_ese_chat(cancion, sin_lanzar, esperas):
    from src import karaoke_chat

    pid = json.loads(server.crear_karaoke(cancion, titulo="Dracula"))["id"]
    res = {"output": json.dumps({"id": pid}), "exit_code": 0}
    for _ in range(2):
        karaoke_chat.despues("mcp__karaoke__crear_karaoke", res, "a", "ana")
    assert len(esperas) == 1                                                 # un solo aviso por chat
    marca = proyecto.carpeta(pid) / "cancelar"
    assert karaoke_chat.detener("no te detengas, sigue", "a") == "" == karaoke_chat.detener("Detente", "otro")
    assert not marca.exists()
    nota = karaoke_chat.detener("Detente", "a")
    assert "ya canceló «Dracula»" in nota and marca.exists() and esperas["t0"]["followed_up"]
    assert karaoke_chat.detener("Detente", "a") == ""


def test_detente_no_corta_el_que_tambien_se_pidio_en_otro_chat(cancion, sin_lanzar, esperas):
    from src import karaoke_chat

    pid = json.loads(server.crear_karaoke(cancion))["id"]
    for s in ("a", "b"):
        karaoke_chat.despues("mcp__karaoke__crear_karaoke", {"output": json.dumps({"id": pid}), "exit_code": 0}, s, "ana")
    assert "sigue en marcha" in karaoke_chat.detener("para", "a") and not (proyecto.carpeta(pid) / "cancelar").exists()
    assert not esperas["t1"]["followed_up"]
    assert "ya canceló" in karaoke_chat.detener("cancela el karaoke por favor", "b")


@pytest.mark.parametrize("texto,si", [
    ("Detente", True), ("¡Para ya!", True), ("stop", True), ("Cancélalo", True), ("cancela ese karaoke", True), ("detén el video.", True),
    ("para mañana hazme otro", False), ("detente en la segunda estrofa", False), ("cancela mi reunión", False), ("no lo canceles", False),
    ("¿cómo va?", False),
])
def test_solo_una_orden_clara_detiene(texto, si):
    from src import karaoke_chat

    assert bool(karaoke_chat._DETENER.match(texto)) is si


@pytest.mark.parametrize("texto,categoria,usar", [
    ("hazme el mp4 karaoke de esta canción https://www.youtube.com/watch?v=HWyzKmXquJk", "karaoke", True),
    ("karaoke de https://youtu.be/HWyzKmXquJk\ncon fondo neon", "karaoke", True),
    ("bájame este video https://youtu.be/HWyzKmXquJk", "download", True),
    ("https://youtu.be/HWyzKmXquJk descárgalo en mp3", "download", True),
    ("https://youtu.be/HWyzKmXquJk", "", False),
    ("¿de qué trata este video? https://youtu.be/HWyzKmXquJk", "", False),
    ("resume https://www.youtube.com/watch?v=HWyzKmXquJk", "", False),
])
def test_un_enlace_de_youtube_se_usa_o_se_resume(texto, categoria, usar):
    from src.action_intents import classify_tool_intent, youtube_para_usar

    assert classify_tool_intent(texto).category == categoria and youtube_para_usar(texto) is usar


@pytest.mark.parametrize("sid", ["ytdlp", "ytdlp001"])
def test_karaoke_desde_un_enlace_trae_yt_dlp_y_karaoke(sid):
    from types import SimpleNamespace

    from src.tool_index import expand_mcp_selection

    m = SimpleNamespace(_tools={sid: [{"name": "ytdlp_descargar"}, {"name": "ytdlp_estado"}], "karaoke": [{"name": "crear_karaoke"}],
                                "notion": [{"name": "buscar"}]},
                        _connections={sid: {"name": "yt-dlp (descargar video y audio)"}, "karaoke": {"name": "Karaoke (quitar la voz)"}},
                        is_builtin=lambda s: False)
    for q in ("hazme el karaoke de https://youtu.be/HWyzKmXquJk", "karaoke de https://ejemplo.com/tema"):
        r = expand_mcp_selection(set(), q, m)
        assert {"mcp__%s__ytdlp_descargar" % sid, "mcp__%s__ytdlp_estado" % sid, "mcp__karaoke__crear_karaoke"} == r
    assert expand_mcp_selection(set(), "súbele medio tono al de dracula", m) == {"mcp__karaoke__crear_karaoke"}
    assert expand_mcp_selection(set(), "hola", m) == set()


def test_registrado_en_ruffs():
    from src.mcp_catalog import catalog
    from src.tool_index import _SERVER_ALIASES

    e = next(x for x in catalog() if x["key"] == "karaoke")
    raiz = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    assert e["id"] == "karaoke" and e["enabled"] is True and os.path.isfile(e["args"][0].replace("{ruffs_dir}", raiz))
    assert "karaoke" in _SERVER_ALIASES["karaoke"]


def test_el_trabajo_no_abre_la_base_de_datos_de_ruffs():
    import subprocess
    import sys

    raiz = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    codigo = ("import sys; sys.path.insert(0, %r); from mcp_servers.karaoke import trabajo, server, escuchar, proyecto; escuchar.modelo_a_usar(); "
              "assert proyecto.vivo(__import__('os').getpid()); "
              "sys.exit(any(m in sys.modules for m in ('core.database', 'sqlalchemy', 'fastapi')))" % raiz)
    assert subprocess.run([sys.executable, "-c", codigo], cwd=raiz).returncode == 0


def test_una_letra_suelta_no_adelanta_la_palabra():
    nivel = np.full(500, -5, np.float32)
    p = alinear.pulir([{"ini": 1.0, "fin": 4.3, "letras": [(0, 1.0), (1, 4.0), (2, 4.1), (3, 4.2)], "seguro": 1.0}], nivel, textos=["Teng"])
    assert p[0]["ini"] == pytest.approx(3.92, abs=0.03)
    p = alinear.pulir([{"ini": 1.0, "fin": 4.1, "letras": [(0, 1.0), (1, 4.0)], "seguro": 1.0}], nivel, textos=["ay"])
    assert p[0]["ini"] == pytest.approx(0.98, abs=0.03)              # una vocal sostenida sí se estira


def test_trabajo_cortado_se_retoma_solo_donde_iba(cancion, sin_lanzar):
    pid = json.loads(server.crear_karaoke(cancion))["id"]
    c = proyecto.carpeta(pid)

    def corte(**mas):
        proyecto.cambiar(pid, estado="interrumpido", lanzado=time.time() - 60, **mas)
    corte(desde="todo")
    assert proyecto.retomar(pid) and sin_lanzar[-1] == (pid, "todo")
    (c / "escuchado.json").write_text("{}", encoding="utf-8")
    corte(retomado=0)
    assert proyecto.retomar(pid) and sin_lanzar[-1] == (pid, "letra")
    (c / "sincronia.json").write_text("{}", encoding="utf-8")
    corte()
    assert proyecto.retomar(pid) and sin_lanzar[-1] == (pid, "video")
    corte()
    assert not proyecto.retomar(pid)                                    # dos veces y se avisa al usuario
    corte(retomado=0)
    proyecto.cambiar(pid, estado="cancelado")
    assert not proyecto.retomar(pid)


def test_adjunto_del_chat_por_id_conserva_su_nombre(cancion, sin_lanzar, tmp_path, monkeypatch):
    import shutil

    ident = "7ef7c29e0b014dc4a0cc6ed5d035d1dd" + os.path.splitext(cancion)[1]
    d = tmp_path / "datos" / "uploads" / "2026" / "12" / "28"
    d.mkdir(parents=True)
    shutil.copyfile(cancion, d / ident)
    (tmp_path / "datos" / "uploads" / "uploads.json").write_text(
        json.dumps({"ana:x": {"id": ident, "original_name": "Tame Impala - Dracula (Lyrics) [HWyzKmXquJk].mp3"}}), encoding="utf-8")
    monkeypatch.setenv("RUFFS_DATA_DIR", str(tmp_path / "datos"))
    for audio in (ident, str(d / ident)):
        e = proyecto.crear(audio, {})
        assert letra.titulo_de_nombre(e["nombre_original"]) == ("Dracula", "Tame Impala")
    with pytest.raises(ValueError):
        proyecto.crear("0" * 32 + ".mp3", {})


def test_otros_nombres_para_buscar_la_letra():
    n = letra.nombres_posibles("Pista 1", "", ("Dracula de Tame Impala", ""), ("Tren al Sur", "Los Prisioneros"))
    assert ("Dracula", "Tame Impala") in n and ("Tren al Sur", "Los Prisioneros") in n and ("Pista 1", "") not in n
    assert letra.nombres_posibles("Dracula", "Tame Impala", ("dracula", "TAME IMPALA")) == [("Dracula", "")]


@pytest.mark.parametrize("texto,si", [
    ("Crea un mp4 karaoke con esta canción, es dracula de tame impala", True),
    ("Usa las herramientas del mcp karaoke para ello", True),
    ("quítale la voz a este mp3", True),
    ("súbele medio tono al de Dracula", True),
    ("Bájalo dos tonos", True),
    ("ponlo 3 semitonos más abajo", True),
    ("baja el tono del correo, suena agresivo", False),
    ("¿cuántos semitonos tiene una octava?", False),
    ("make a karaoke video of this song", True),
    ("¿Cómo hago un karaoke en casa?", False),
    ("fuimos a un karaoke anoche", False),
    ("¿Qué es un MCP?", False),
])
def test_en_modo_chat_se_pasa_a_agente_cuando_hace_falta(texto, si):
    from src.action_intents import classify_tool_intent

    assert classify_tool_intent(texto).needs_tools is si


# ── carpeta de destino ───────────────────────────────────────────────────────

def _terminado(pid, **archivos):
    """Deja en el proyecto los archivos recién hechos y termina el trabajo."""
    for n, b in archivos.items():
        (proyecto.carpeta(pid) / n.replace("_", ".")).write_bytes(b)
    trabajo._fin(pid, [n.replace("_", ".") for n in archivos], [])
    return json.loads(server.estado_karaoke(pid))


def _nuevo(cancion, **k):
    return json.loads(server.crear_karaoke(cancion, titulo="T", **k))["id"]


def test_sin_elegir_carpeta_todo_queda_como_antes(cancion, sin_lanzar):
    pid = _nuevo(cancion)
    e = _terminado(pid, v_mp4=b"uno")
    assert e["archivos"] == [str(proyecto.carpeta(pid) / "v.mp4")] and "importante" not in e


def test_la_carpeta_elegida_vale_para_todos_y_no_deja_copia(cancion, sin_lanzar, tmp_path):
    d = tmp_path / "otro disco" / "KARAOKE"
    assert json.loads(server.carpeta_karaokes(str(d)))["carpeta"] == str(d) and d.is_dir()
    assert json.loads(server.carpeta_karaokes())["carpeta"] == str(d)
    pid = _nuevo(cancion)
    e = _terminado(pid, v_mp4=b"uno", i_mp3=b"dos")
    assert e["archivos"] == [str(d / "v.mp4"), str(d / "i.mp3")] and "NO los borres" in e["importante"]
    assert not list(proyecto.carpeta(pid).glob("*.mp4")) and sorted(p.name for p in d.iterdir()) == ["i.mp3", "v.mp4"]
    server.carpeta_karaokes("normal")
    assert server.destino.leer(proyecto.base()) == "" and json.loads(server.estado_karaoke(pid))["archivos"][0] == str(d / "v.mp4")


def test_al_corregir_reemplaza_el_suyo_y_respeta_los_ajenos(cancion, sin_lanzar, tmp_path):
    d = tmp_path / "K"
    d.mkdir()
    (d / "v.mp4").write_bytes(b"ajeno")
    pid = _nuevo(cancion, carpeta=str(d))
    assert _terminado(pid, v_mp4=b"uno")["archivos"] == [str(d / "v (2).mp4")]
    server.corregir_karaoke(pid, semitonos=1)
    assert proyecto.leer(pid)["opciones"]["carpeta"] == str(d)
    assert _terminado(pid, v_mp4=b"uno nuevo")["archivos"] == [str(d / "v (2).mp4")]
    assert (d / "v (2).mp4").read_bytes() == b"uno nuevo"
    assert _terminado(pid, w_mp4=b"otro nombre")["archivos"] == [str(d / "w.mp4")]       # el anterior, suyo, se va
    assert sorted(p.name for p in d.iterdir()) == ["v.mp4", "w.mp4"] and (d / "v.mp4").read_bytes() == b"ajeno"
    (d / "w.mp4").write_bytes(b"editado por la persona")                                  # ya no es como se dejó: no se toca
    assert _terminado(pid, w_mp4=b"tercero")["archivos"] == [str(d / "w (2).mp4")]
    assert (d / "w.mp4").read_bytes() == b"editado por la persona"


def test_si_la_carpeta_falla_el_karaoke_no_se_pierde(cancion, sin_lanzar, tmp_path):
    d = tmp_path / "K"
    pid = _nuevo(cancion, carpeta=str(d))
    d.rmdir()
    d.write_bytes(b"ahora es un archivo")
    e = _terminado(pid, v_mp4=b"uno")
    assert e["estado"] == "listo" and e["archivos"] == [str(proyecto.carpeta(pid) / "v.mp4")] and "No se pudo dejar" in e["avisos"][0]


def test_carpetas_no_validas(cancion, sin_lanzar):
    for mala in ("KARAOKE", str(proyecto.base() / "x")):
        assert server.carpeta_karaokes(mala).startswith("Error") and server.crear_karaoke(cancion, carpeta=mala).startswith("Error")
    if os.name == "nt":
        libre = next(l for l in "QRSTUVWXYZ" if not os.path.exists(l + ":\\"))
        assert "disco" in server.carpeta_karaokes(libre + ":\\KARAOKE")
    assert not sin_lanzar


def test_mover_los_hechos_sin_duplicar(cancion, sin_lanzar, tmp_path):
    pid = _nuevo(cancion)
    _terminado(pid, v_mp4=b"uno", i_mp3=b"dos")
    d = tmp_path / "K"
    d.mkdir()
    (d / "v.mp4").write_bytes(b"uno")                        # el usuario ya lo había copiado
    r = json.loads(server.carpeta_karaokes(str(d), mover_los_hechos=True))
    assert r["movidos"] == 1 and not r["avisos"] and sorted(p.name for p in d.iterdir()) == ["i.mp3", "v.mp4"]
    assert json.loads(server.estado_karaoke(pid))["archivos"] == [str(d / "v.mp4"), str(d / "i.mp3")]
    assert json.loads(server.carpeta_karaokes(str(d), mover_los_hechos=True))["movidos"] == 0


def test_se_pide_otra_vez_con_carpeta_mientras_se_hace(cancion, sin_lanzar, tmp_path):
    pid = _nuevo(cancion)
    assert json.loads(server.crear_karaoke(cancion, titulo="T", carpeta=str(tmp_path / "K")))["id"] == pid
    assert proyecto.leer(pid)["opciones"]["carpeta"] == str(tmp_path / "K") and len(sin_lanzar) == 1


def test_las_tarjetas_abren_el_archivo_en_su_carpeta_sin_copiarlo(cancion, sin_lanzar, tmp_path, monkeypatch):
    from src import constants, karaoke_chat, office_files as of

    monkeypatch.setattr(constants, "DATA_DIR", str(tmp_path / "datos"))
    d = tmp_path / "K"
    pid = _nuevo(cancion)

    def estado():
        r = {"output": json.dumps(_terminado(pid) if not proyecto.leer(pid).get("archivos") else json.loads(server.estado_karaoke(pid))), "exit_code": 0}
        return karaoke_chat.despues("mcp__karaoke__estado_karaoke", r, "s", "ana")
    _terminado(pid, v_mp4=b"uno")
    viejo = estado()["file_url"].rsplit("/", 1)[1]
    server.carpeta_karaokes(str(d), mover_los_hechos=True)
    nuevo = estado()["file_url"].rsplit("/", 1)[1]
    assert nuevo == viejo == estado()["file_url"].rsplit("/", 1)[1]                       # la tarjeta de antes sigue sirviendo
    assert of.find_file("ana", nuevo) == (str(d / "v.mp4"), "v.mp4") and not os.listdir(of._owner_dir("ana"))
    assert of.find_file("otra", nuevo) is None
    (d / "ajeno.mp4").write_bytes(b"x")                      # solo lo que el proyecto dejó ahí
    r = {"output": json.dumps({"id": pid, "estado": "listo", "archivos": [str(d / "ajeno.mp4")]}), "exit_code": 0}
    assert "file_url" not in karaoke_chat.despues("mcp__karaoke__estado_karaoke", r, "s", "ana")
