"""RUFFS.exe: el Python de RUFFS con su propio nombre y logo (solo Windows).

El Administrador de tareas agrupa los procesos por el nombre del programa y
toma el nombre y el icono de su información de versión. Con el python.exe del
entorno, RUFFS salía como «python.exe (26)»: ese python.exe es solo un
lanzador que abre un segundo Python, así que cada parte de RUFFS eran dos
procesos.

Aquí se crea .venv\\Scripts\\RUFFS.exe: una copia del intérprete real (con sus
DLL al lado, como los entornos clásicos de Python) a la que se le graban el
icono ruffs.ico y el nombre «RUFFS». Lanzado con ese ejecutable, sys.executable
es RUFFS.exe, los procesos que RUFFS abre (sus MCP, la ventana) también lo son,
y todo aparece como un solo grupo «RUFFS» con el logo, con la mitad de
procesos.

Solo usa la biblioteca estándar: el lanzador lo ejecuta con «python -I» antes
de arrancar RUFFS. Sale con 0 si RUFFS.exe está listo y con 1 si no (el
lanzador usa entonces el python.exe de siempre). Se rehace solo cuando cambian
el Python base, el icono o la versión.
"""
from __future__ import annotations

import ctypes
import json
import os
import shutil
import struct
import sys
import time
from pathlib import Path

APP_NAME = "RUFFS"
_SCHEMA = 1
RT_ICON, RT_GROUP_ICON, RT_VERSION = 3, 14, 16
_ROOT = Path(__file__).resolve().parent.parent


# ── recursos del .exe (icono e información de versión) ─────────────────────
def _icon_resources(ico: bytes):
    """ICO → (RT_GROUP_ICON, [(id, RT_ICON)])."""
    reserved, kind, count = struct.unpack_from("<HHH", ico, 0)
    if reserved != 0 or kind != 1 or not 0 < count < 64:
        raise ValueError("ruffs.ico no es un icono válido")
    group = struct.pack("<HHH", 0, 1, count)
    icons = []
    for i in range(count):
        w, h, colors, res, planes, bits, size, offset = struct.unpack_from("<BBBBHHII", ico, 6 + 16 * i)
        icons.append((i + 1, ico[offset:offset + size]))
        group += struct.pack("<BBBBHHIH", w, h, colors, res, planes, bits, size, i + 1)
    return group, icons


def _pad4(b: bytes) -> bytes:
    return b + b"\0" * ((4 - len(b) % 4) % 4)


def _node(key: str, value: bytes = b"", children=(), text: bool = False) -> bytes:
    """Un bloque VS_VERSIONINFO / StringFileInfo / String / Var."""
    head = struct.pack("<HHH", 0, 0, 0) + (key + "\0").encode("utf-16-le")
    body = _pad4(head) + (_pad4(value) if children else value)
    body += b"".join(_pad4(c) for c in children)
    vlen = len(value) // 2 if text else len(value)
    return struct.pack("<HHH", len(body), vlen, 1 if text else 0) + body[6:]


def version_resource(name: str, version: str) -> bytes:
    nums = [int(x) if x.isdigit() else 0 for x in (version.split(".") + ["0"] * 4)[:4]]
    ms, ls = (nums[0] << 16) | nums[1], (nums[2] << 16) | nums[3]
    fixed = struct.pack("<13I", 0xFEEF04BD, 0x00010000, ms, ls, ms, ls, 0x3F, 0, 0x40004, 1, 0, 0, 0)
    strings = {"CompanyName": name, "FileDescription": name, "FileVersion": version,
               "InternalName": name, "OriginalFilename": name + ".exe",
               "ProductName": name, "ProductVersion": version}
    table = [_node(k, (v + "\0").encode("utf-16-le"), text=True) for k, v in strings.items()]
    sfi = _node("StringFileInfo", children=[_node("040A04B0", children=table, text=True)], text=True)
    vfi = _node("VarFileInfo", children=[_node("Translation", struct.pack("<HH", 0x040A, 0x04B0))], text=True)
    return _node("VS_VERSION_INFO", fixed, children=[sfi, vfi])


def _existing(exe: str) -> dict:
    """{(tipo, id): [idiomas]} de los iconos y la versión que ya trae el .exe."""
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.LoadLibraryExW.restype = wintypes.HMODULE
    k32.LoadLibraryExW.argtypes = [wintypes.LPCWSTR, wintypes.HANDLE, wintypes.DWORD]
    k32.FreeLibrary.argtypes = [wintypes.HMODULE]
    names_cb = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMODULE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)
    langs_cb = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMODULE, ctypes.c_void_p, ctypes.c_void_p, wintypes.WORD, ctypes.c_void_p)
    k32.EnumResourceNamesW.argtypes = [wintypes.HMODULE, ctypes.c_void_p, names_cb, ctypes.c_void_p]
    k32.EnumResourceLanguagesW.argtypes = [wintypes.HMODULE, ctypes.c_void_p, ctypes.c_void_p, langs_cb, ctypes.c_void_p]
    found: dict = {}
    h = k32.LoadLibraryExW(exe, None, 0x2)  # LOAD_LIBRARY_AS_DATAFILE
    if not h:
        return found
    try:
        for rtype in (RT_ICON, RT_GROUP_ICON, RT_VERSION):
            ids = []
            cb = names_cb(lambda _h, _t, name, _p: ids.append(name) or True)
            k32.EnumResourceNamesW(h, rtype, cb, None)
            for rid in ids:
                if rid is None or rid >> 16:      # solo ids numéricos
                    continue
                langs = []
                lcb = langs_cb(lambda _h, _t, _n, lang, _p: langs.append(lang) or True)
                k32.EnumResourceLanguagesW(h, rtype, rid, lcb, None)
                found[(rtype, rid)] = langs
    finally:
        k32.FreeLibrary(h)
    return found


def stamp(exe: str, ico_path: str, name: str = APP_NAME, version: str = "1.0") -> None:
    """Graba icono y nombre en *exe*, quitando los que traía."""
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.BeginUpdateResourceW.restype = wintypes.HANDLE
    k32.BeginUpdateResourceW.argtypes = [wintypes.LPCWSTR, wintypes.BOOL]
    k32.UpdateResourceW.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p, wintypes.WORD, ctypes.c_void_p, wintypes.DWORD]
    k32.EndUpdateResourceW.argtypes = [wintypes.HANDLE, wintypes.BOOL]

    group, icons = _icon_resources(Path(ico_path).read_bytes())
    old = _existing(exe)
    h = k32.BeginUpdateResourceW(exe, False)
    if not h:
        raise ctypes.WinError(ctypes.get_last_error())
    ok = False
    try:
        for (rtype, rid), langs in old.items():           # fuera icono y versión de Python
            for lang in langs:
                k32.UpdateResourceW(h, rtype, rid, lang, None, 0)

        def put(rtype, rid, data):
            buf = ctypes.create_string_buffer(data, len(data))
            if not k32.UpdateResourceW(h, rtype, rid, 0, buf, len(data)):
                raise ctypes.WinError(ctypes.get_last_error())

        for rid, data in icons:
            put(RT_ICON, rid, data)
        put(RT_GROUP_ICON, 1, group)
        put(RT_VERSION, 1, version_resource(name, version))
        ok = True
    finally:
        if not k32.EndUpdateResourceW(h, not ok) and ok:
            raise ctypes.WinError(ctypes.get_last_error())


# ── RUFFS.exe dentro del entorno ───────────────────────────────────────────
def _base_home(venv: Path) -> Path | None:
    try:
        for line in (venv / "pyvenv.cfg").read_text(encoding="utf-8").splitlines():
            key, _, val = line.partition("=")
            if key.strip().lower() == "home":
                return Path(val.strip())
    except OSError:
        pass
    return None


def _sig(p: Path) -> list:
    st = p.stat()
    return [p.name, st.st_size, int(st.st_mtime)]


def _retry(fn, tries: int = 6):
    """El antivirus suele abrir un .exe recién copiado unos instantes."""
    for i in range(tries):
        try:
            return fn()
        except OSError:
            if i == tries - 1:
                raise
            time.sleep(0.4 * (i + 1))


def ensure(venv: Path | str | None = None, icon: Path | str | None = None,
           version: str | None = None) -> Path | None:
    """Crea o actualiza .venv\\Scripts\\RUFFS.exe. Devuelve su ruta o None."""
    if sys.platform != "win32":
        return None
    venv = Path(venv or _ROOT / ".venv")
    icon = Path(icon or _ROOT / "ruffs.ico")
    if version is None:
        try:
            version = (_ROOT / "VERSION").read_text(encoding="utf-8").strip() or "1.0"
        except OSError:
            version = "1.0"
    home = _base_home(venv)
    scripts = venv / "Scripts"
    if not home or not (home / "python.exe").is_file() or not icon.is_file() or not scripts.is_dir():
        return None
    dlls = sorted(p for p in home.glob("*.dll") if p.name.lower().startswith(("python", "vcruntime")))
    if not any(p.name.lower().startswith("python3") for p in dlls):
        return None

    target = scripts / f"{APP_NAME}.exe"
    stamp_file = scripts / f"{APP_NAME}.exe.json"
    want = {"schema": _SCHEMA, "home": str(home), "version": version, "icon": _sig(icon),
            "base": [_sig(home / "python.exe")] + [_sig(p) for p in dlls]}
    try:
        if target.is_file() and json.loads(stamp_file.read_text(encoding="utf-8")) == want:
            return target
    except (OSError, ValueError):
        pass

    tmp = scripts / f"{APP_NAME}.exe.new"
    try:
        for dll in dlls:                       # las DLL del intérprete, junto a RUFFS.exe
            dst = scripts / dll.name
            if not dst.is_file() or _sig(dst)[1:] != _sig(dll)[1:]:
                _retry(lambda d=dll, t=dst: shutil.copy2(d, t))
        _retry(lambda: shutil.copy2(home / "python.exe", tmp))
        os.chmod(tmp, 0o666)
        _retry(lambda: stamp(str(tmp), str(icon), APP_NAME, version))
        _retry(lambda: os.replace(tmp, target), tries=3)
        stamp_file.write_text(json.dumps(want), encoding="utf-8")
        return target
    except OSError:
        # RUFFS.exe en uso (RUFFS ya abierto) o sin permiso: se queda el que haya
        # si sigue valiendo para este Python; si no, el lanzador usa python.exe.
        try:
            tmp.unlink()
        except OSError:
            pass
        try:
            old = json.loads(stamp_file.read_text(encoding="utf-8"))
            if target.is_file() and old.get("home") == want["home"] and old.get("base") == want["base"]:
                return target
        except (OSError, ValueError):
            pass
        return None


if __name__ == "__main__":
    try:
        sys.exit(0 if ensure() else 1)
    except Exception:  # nunca impide arrancar RUFFS
        sys.exit(1)
