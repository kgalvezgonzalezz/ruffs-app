"""RUFFS: las carpetas reales de la persona (Escritorio, Documentos, Descargas,
Imágenes) para decírselas al agente.

Visto en uso real: el Escritorio estaba en ``OneDrive\\Escritorio`` (Windows
con OneDrive), el agente guardó en ``C:\\Users\\<usuario>\\Desktop`` (que no
se ve), y perdió varias rondas buscando dónde quedaba. En Windows las rutas se
leen del registro (User Shell Folders), igual que el Explorador; en macOS y
Linux, las de siempre (o xdg-user-dir). Se calcula una vez por proceso.
"""
from __future__ import annotations

import os
import subprocess
import sys
from typing import Dict, Optional

_cache: Optional[Dict[str, str]] = None

_WIN_KEYS = {
    "Escritorio": "Desktop",
    "Documentos": "Personal",
    "Descargas": "{374DE290-123F-4565-9164-39C4925E467B}",
    "Imágenes": "My Pictures",
}
_XDG = {"Escritorio": "DESKTOP", "Documentos": "DOCUMENTS", "Descargas": "DOWNLOAD", "Imágenes": "PICTURES"}
_FALLBACK = {"Escritorio": "Desktop", "Documentos": "Documents", "Descargas": "Downloads", "Imágenes": "Pictures"}


def _windows() -> Dict[str, str]:
    import winreg
    out: Dict[str, str] = {}
    key_path = r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders"
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as k:
        for label, name in _WIN_KEYS.items():
            try:
                val, _ = winreg.QueryValueEx(k, name)
                out[label] = os.path.expandvars(str(val))
            except OSError:
                continue
    return out


def _unix() -> Dict[str, str]:
    out: Dict[str, str] = {}
    home = os.path.expanduser("~")
    for label, xdg in _XDG.items():
        path = ""
        if sys.platform != "darwin":
            try:
                path = subprocess.run(["xdg-user-dir", xdg], capture_output=True, text=True, timeout=2).stdout.strip()
            except (OSError, subprocess.SubprocessError):
                path = ""
        out[label] = path if path and path != home else os.path.join(home, _FALLBACK[label])
    return out


def folders() -> Dict[str, str]:
    """{«Escritorio»: ruta, …} solo con las carpetas que existen."""
    global _cache
    if _cache is not None:
        return dict(_cache)
    try:
        found = _windows() if sys.platform == "win32" else _unix()
    except Exception:
        found = {}
    home = os.path.expanduser("~")
    for label, name in _FALLBACK.items():
        found.setdefault(label, os.path.join(home, name))
    _cache = {k: v for k, v in found.items() if v and os.path.isdir(v)}
    # RUFFS: Google Drive para escritorio («Mi unidad» sincronizada en el equipo).
    try:
        from src.google_drive import desktop_folder
        gd = desktop_folder()
        if gd:
            _cache["Google Drive"] = gd
    except Exception:
        pass
    return dict(_cache)


def prompt_line() -> str:
    f = folders()
    if not f:
        return ""
    parts = "; ".join(f"{k}: {v}" for k, v in f.items())
    note = " (the Desktop is inside OneDrive)" if "onedrive" in f.get("Escritorio", "").lower() else ""
    return (f"The user's folders on this computer{note} — use these exact paths when saving or looking for "
            f"their files, don't guess: {parts}.")
