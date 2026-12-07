"""RUFFS.exe: el Python de RUFFS con su nombre y logo en el Administrador de tareas."""
import json
import struct
import subprocess
import sys
from pathlib import Path

import pytest

from src import app_exe

ROOT = Path(__file__).resolve().parent.parent


def test_version_resource_is_well_formed():
    blob = app_exe.version_resource("RUFFS", "1.3.2")
    length, vlen, kind = struct.unpack_from("<HHH", blob, 0)
    assert length == len(blob) and vlen == 52 and kind == 0
    assert "VS_VERSION_INFO".encode("utf-16-le") in blob
    assert "RUFFS.exe".encode("utf-16-le") in blob
    assert struct.pack("<I", 0xFEEF04BD) in blob


def test_icon_resources_from_ruffs_ico():
    group, icons = app_exe._icon_resources((ROOT / "ruffs.ico").read_bytes())
    assert struct.unpack_from("<HHH", group, 0)[2] == len(icons) > 0
    with pytest.raises(ValueError):
        app_exe._icon_resources(b"no es un icono")


def test_not_windows_or_missing_venv(tmp_path, monkeypatch):
    assert app_exe.ensure(venv=tmp_path / "nada") is None
    monkeypatch.setattr(app_exe.sys, "platform", "linux")
    assert app_exe.ensure() is None


@pytest.mark.skipif(sys.platform != "win32", reason="solo Windows")
def test_builds_named_interpreter_and_reuses_it(tmp_path):
    home = Path(sys.base_prefix)
    if not (home / "python.exe").is_file():
        pytest.skip("Python base sin python.exe")
    venv = tmp_path / "venv"
    (venv / "Scripts").mkdir(parents=True)
    (venv / "pyvenv.cfg").write_text(f"home = {home}\nversion_info = 3.11\n", encoding="utf-8")
    exe = app_exe.ensure(venv=venv, icon=ROOT / "ruffs.ico", version="9.8.7")
    assert exe == venv / "Scripts" / "RUFFS.exe"
    stamp = json.loads((venv / "Scripts" / "RUFFS.exe.json").read_text(encoding="utf-8"))
    assert stamp["version"] == "9.8.7"
    # Solo quedan el icono y la versión de RUFFS (los de Python se quitan).
    res = app_exe._existing(str(exe))
    assert res[(app_exe.RT_VERSION, 1)] == [0] and (app_exe.RT_GROUP_ICON, 1) in res
    out = subprocess.run([str(exe), "-c", "import sys; print(sys.executable); print(sys.prefix)"],
                         capture_output=True, text=True, timeout=60).stdout.splitlines()
    assert Path(out[0]) == exe and Path(out[1]) == venv
    before = exe.stat().st_mtime_ns
    assert app_exe.ensure(venv=venv, icon=ROOT / "ruffs.ico", version="9.8.7") == exe
    assert exe.stat().st_mtime_ns == before             # sin cambios: no se rehace
