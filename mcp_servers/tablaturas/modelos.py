"""
modelos.py - RUFFS tablaturas: modelos abiertos que se descargan una sola vez, con la versión fijada y su SHA-256.

La descarga (reanudable y comprobada) es la misma del karaoke, con otra lista y otra carpeta: data/tablaturas/modelos.
"""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path

_f = Path(__file__).resolve().parents[1] / "karaoke" / "modelos.py"
_e = importlib.util.spec_from_file_location("mcp_servers.tablaturas._descarga", _f)
_m = importlib.util.module_from_spec(_e)
_e.loader.exec_module(_m)

_NOTAS = {"repo": "baroned/musicnote-ondevice-models", "rev": "fb6a270d0492862389958c898d7def780ad6ccff"}

MODELOS: dict[str, dict] = {
    "pistas": {
        "repo": "StemSplitio/htdemucs-6s-onnx", "rev": "49df9b6989cf2150840ea65b0bef77a2e471b678",
        "nombre": "HT-Demucs de 6 pistas (Meta)", "licencia": "MIT",
        "archivos": [("htdemucs_6s_fp16weights.onnx", "htdemucs_6s_fp16weights.onnx", 136428532,
                      "7ce55792e2231c93fbf92de95f5fd5b3a5e6c89f7db690dfd693e8f1dce56869")]},
    "guitarra": {
        **_NOTAS, "nombre": "Transcripción de guitarra (Riley, Edwards y Dixon, 2024)", "licencia": "MIT",
        "archivos": [("guitar_crnn.onnx", "guitar_crnn.onnx", 980468, "8c3d54228e834e7ee72ea04c43babb106cc0bd9f1ca7315a1e6c46b67d43ae14"),
                     ("guitar_crnn.onnx.data", "guitar_crnn.onnx.data", 98705408,
                      "a9eb1e2b466230102b1ada67ea7b13da5644d4aec213475899ecc9deac8ce484")]},
    "piano": {
        **_NOTAS, "nombre": "Transcripción de piano (Kong et al., 2020)", "licencia": "CC BY 4.0",
        "archivos": [("piano_kong.onnx", "piano_kong.onnx", 980322, "ad4b7b49ac0e34e1b429d44fde4b95907eb817830c52a6829b7db67594dd0140"),
                     ("piano_kong.onnx.data", "piano_kong.onnx.data", 98705408,
                      "c24719fae0be35ec135182d1cd39662815ae754a1a6f43ffe6116fef65314812")]},
    "voto": {
        **_NOTAS, "nombre": "Basic Pitch (Spotify, 2022)", "licencia": "Apache-2.0",
        "archivos": [("basic_pitch_nmp.onnx", "basic_pitch_nmp.onnx", 230444,
                      "2c3c1d144bfa61ad236e92e169c13535c880469a12a047d4e73451f2c059a0ec")]},
    "compases": {
        **_NOTAS, "nombre": "Beat This! (Foscarin et al., 2024)", "licencia": "MIT",
        "archivos": [("beat_this.onnx", "beat_this.onnx", 83106043,
                      "66f856129d70b3540aeef9b9cdf0fd7f96d24fd676810f110a7547ec332a511a")]},
}


def carpeta() -> Path:
    b = os.environ.get("RUFFS_TABLATURAS_DIR")
    if not b:
        b = os.path.join(os.environ.get("RUFFS_DATA_DIR") or str(Path(__file__).resolve().parents[2] / "data"), "tablaturas")
    return Path(b) / "modelos"


_m.MODELOS, _m.carpeta = MODELOS, carpeta
Cancelado, rutas, listo, megas, asegurar = _m.Cancelado, _m.rutas, _m.listo, _m.megas, _m.asegurar
