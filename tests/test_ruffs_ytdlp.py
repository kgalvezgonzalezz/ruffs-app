"""RUFFS: MCP yt-dlp (mcp_servers/ytdlp_server.py). Sin red: yt-dlp simulado; la conversión sin FFmpeg es real."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import numpy as np
import pytest

av = pytest.importorskip("av")
pytest.importorskip("yt_dlp")

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def y(tmp_path, monkeypatch):
    monkeypatch.setenv("RUFFS_YTDLP_DIR", str(tmp_path / "ytdlp"))
    e = importlib.util.spec_from_file_location("ytdlp_server_prueba", ROOT / "mcp_servers" / "ytdlp_server.py")
    m = importlib.util.module_from_spec(e)
    e.loader.exec_module(m)
    monkeypatch.setattr(m, "_ffmpeg_dir", lambda: "")
    return m


def _audio(ruta, seg=2.0):
    from mcp_servers.karaoke import separar
    t = np.arange(int(44100 * seg)) / 44100
    separar.guardar(str(ruta), np.stack([np.sin(2 * np.pi * 440 * t) * 0.3] * 2).astype(np.float32))


def _video(ruta, n=30):
    with av.open(str(ruta), "w") as c:
        s = c.add_stream("libx264", rate=15, width=64, height=48, pix_fmt="yuv420p")
        for i in range(n):
            c.mux(s.encode(av.VideoFrame.from_ndarray(np.full((48, 64, 3), i * 8, np.uint8), format="rgb24")))
        c.mux(s.encode(None))


def _simula(y, monkeypatch, crea):
    vistos = {}

    class Falso:
        def __init__(self, opts):
            vistos.update(opts)

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def extract_info(self, url, download):
            return crea(Path(vistos["outtmpl"]).parent)
    monkeypatch.setattr(y.yt_dlp, "YoutubeDL", Falso)
    return vistos


def _espera(y, **k):
    j = json.loads(y.ytdlp_descargar("https://youtu.be/HWyzKmXquJk", **k))["job_id"]
    return json.loads(y.ytdlp_estado(j, esperar_segundos=20))


def test_mp3_sin_ffmpeg(y, monkeypatch):
    def crea(d):
        _audio(d / "Tema [HWyzKmXquJk].m4a")
        return {"title": "Tema", "uploader": "Canal", "track": "Dracula", "artist": "Tame Impala", "duration": 2,
                "requested_downloads": [{"filepath": str(d / "Tema [HWyzKmXquJk].m4a"), "vcodec": "none", "acodec": "mp4a"}]}
    vistos = _simula(y, monkeypatch, crea)
    e = _espera(y, solo_audio=True)
    assert e["estado"] == "completado" and e["error"] is None and "postprocessors" not in vistos
    assert [Path(a).name for a in e["archivos"]] == ["Tema [HWyzKmXquJk].mp3"]
    assert (e["cancion"], e["artista"], e["canal"], e["duracion"]) == ("Dracula", "Tame Impala", "Canal", "00:02")
    with av.open(e["archivos"][0]) as c:
        assert c.metadata["artist"] == "Tame Impala" and c.duration / 1e6 == pytest.approx(2, abs=0.1)
    assert not list(Path(e["carpeta"]).glob("*.m4a"))


def test_video_sin_ffmpeg_une_las_dos_partes(y, monkeypatch):
    def crea(d):
        _video(d / "Tema.f1.mp4"), _audio(d / "Tema.f2.m4a")
        return {"title": "Tema", "requested_downloads": [
            {"filepath": str(d / "Tema.f1.mp4"), "vcodec": "avc1", "acodec": "none", "format_id": "1"},
            {"filepath": str(d / "Tema.f2.m4a"), "vcodec": "none", "acodec": "mp4a", "format_id": "2"}]}
    vistos = _simula(y, monkeypatch, crea)
    e = _espera(y, calidad="720")
    assert e["error"] is None and [Path(a).name for a in e["archivos"]] == ["Tema.mp4"] and "+" not in vistos["format"]
    with av.open(e["archivos"][0]) as c:
        assert {s.type for s in c.streams} == {"video", "audio"} and sum(1 for _ in c.decode(video=0)) == 30
    assert len(list(Path(e["carpeta"]).iterdir())) == 1


def test_con_ffmpeg_usa_el_conversor_de_yt_dlp(y, monkeypatch, tmp_path):
    monkeypatch.setattr(y, "_ffmpeg_dir", lambda: str(tmp_path))

    def crea(d):
        (d / "Tema.mp3").write_bytes(b"x")
        return {"title": "Tema", "requested_downloads": [{"filepath": str(d / "Tema.mp3")}, {"filepath": str(d / "Tema.webm")}]}
    vistos = _simula(y, monkeypatch, crea)
    e = _espera(y, solo_audio=True)
    assert [Path(a).name for a in e["archivos"]] == ["Tema.mp3"]              # el intermedio borrado no se lista
    assert vistos["postprocessors"][0]["preferredcodec"] == "mp3"


def test_youtube_usa_el_motor_de_javascript_que_haya(y, monkeypatch):
    monkeypatch.setattr(y.shutil, "which", lambda n: "/x/node" if n == "node" else None)
    r = y._base_opts()["js_runtimes"]
    assert r["node"] == {"path": "/x/node"} and "deno" in r and "bun" not in r


def test_un_fallo_se_explica(y, monkeypatch):
    def crea(d):
        raise RuntimeError("Video unavailable")
    _simula(y, monkeypatch, crea)
    e = _espera(y, solo_audio=True)
    assert e["estado"] == "error" and "Video unavailable" in e["error"]
