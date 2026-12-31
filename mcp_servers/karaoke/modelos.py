"""
modelos.py - RUFFS karaoke: modelos abiertos que se descargan una sola vez.

Quedan en data/karaoke/modelos/, con la versión fijada y comprobados por SHA-256: si el
archivo no es exactamente el esperado, no se usa.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import time
from pathlib import Path
from typing import Callable, Optional

HF = "https://huggingface.co"

# clave -> repositorio, commit, licencia y archivos (ruta en el repositorio, nombre local, bytes, sha256)
MODELOS: dict[str, dict] = {
    # Separación de voz. Kim: el mejor de los probados (ver docs/karaoke/README.md).
    "voz_maxima": {
        "repo": "phuongnse/mel-roformer-kim-onnx", "rev": "9151f81ee8e4f7dd96598dbeeb1b186b939911be",
        "nombre": "Mel-Band RoFormer (Kimberley Jensen)", "licencia": "MIT",
        "archivos": [("mel-roformer.fp16.onnx", "mel-roformer.fp16.onnx", 464050097,
                      "adcbbb826f12453fbb86652b503242d565a9c81cdef1bca2fe0e54752eba91ef")]},
    "voz_rapida": {
        "repo": "musetric/mel-band-roformer-duality-kara2-student-onnx", "rev": "48a53200678a45f88e21dc1af957f1e4b55ba5ae",
        "nombre": "Mel-Band RoFormer Duality + KARA 2 (Musetric)", "licencia": "Apache-2.0",
        "archivos": [("duality_kara2_student_core_t1100.onnx", "duality_kara2_student_core_t1100.onnx", 6230015,
                      "86a884e0225233a7d77f88e60d9a7e2febdb0d386d19ddc9476fcf51ed858228"),
                     ("duality_kara2_student_core_t1100.onnx.data", "duality_kara2_student_core_t1100.onnx.data", 235400588,
                      "176673d2446d8578976dd1a17ebca5fa0651dd23446967ff44fad5bf22c45d5c")]},
    # Sincronización de la letra: un solo modelo para español, inglés y muchos otros idiomas.
    "sincronia": {
        "repo": "SajayR/omniasr-ctc-300m-forced-aligner", "rev": "3bf7ccf2e5215a7ae70e3d64442732c6cbdde945",
        "nombre": "OmniASR CTC 300M (Meta), alineador", "licencia": "Apache-2.0",
        "archivos": [("onnx/model_quantized.onnx", "model_quantized.onnx", 366697972,
                      "d71a6b19e0a5300682653028bb20552984ca96f23a0b827a641e6b88a4468716"),
                     ("vocab.json", "vocab.json", 134444,
                      "13692bf30ce4491ff583b72b469a4ee7f6196d5c286136f7f7024dbbd9e44b7c")]},
}


class Cancelado(Exception):
    pass


def carpeta() -> Path:
    base = os.environ.get("RUFFS_KARAOKE_DIR")
    if not base:
        raiz = Path(__file__).resolve().parents[2]
        base = os.path.join(os.environ.get("RUFFS_DATA_DIR") or str(raiz / "data"), "karaoke")
    return Path(base) / "modelos"


def rutas(clave: str) -> list[Path]:
    return [carpeta() / clave / local for _, local, _, _ in MODELOS[clave]["archivos"]]


def listo(clave: str) -> bool:
    return all(p.is_file() and p.stat().st_size == a[2] for p, a in zip(rutas(clave), MODELOS[clave]["archivos"]))


def megas(clave: str) -> int:
    return round(sum(a[2] for a in MODELOS[clave]["archivos"]) / 1e6)


def asegurar(clave: str, avance: Optional[Callable[[float], None]] = None,
             cancelar: Optional[Callable[[], bool]] = None) -> list[Path]:
    """Descarga lo que falte (reanuda lo que quedó a medias) y devuelve las rutas."""
    m = MODELOS[clave]
    if listo(clave):
        return rutas(clave)
    import httpx
    total = sum(a[2] for a in m["archivos"])
    hecho = 0
    destino = carpeta() / clave
    destino.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(destino).free < total * 1.2 + 5e8:
        raise RuntimeError("No hay espacio en el disco para el modelo (%d MB)." % megas(clave))
    for remoto, local, tam, sha in m["archivos"]:
        final = destino / local
        if final.is_file() and final.stat().st_size == tam:
            hecho += tam
            continue
        parcial = destino / (local + ".parcial")
        url = "%s/%s/resolve/%s/%s" % (HF, m["repo"], m["rev"], remoto)
        for intento in range(6):
            tengo = parcial.stat().st_size if parcial.exists() else 0
            if tengo > tam:
                parcial.unlink()
                tengo = 0
            if tengo == tam:
                break
            try:
                with httpx.stream("GET", url, follow_redirects=True, timeout=httpx.Timeout(30, read=30),
                                  headers={"Range": "bytes=%d-" % tengo} if tengo else {}) as r:
                    if tengo and r.status_code != 206:
                        tengo = 0
                    r.raise_for_status()
                    with open(parcial, "ab" if tengo else "wb") as f:
                        for b in r.iter_bytes(1 << 20):
                            f.write(b)
                            tengo += len(b)
                            if avance:
                                avance(min(0.99, (hecho + tengo) / total))
                            if cancelar and cancelar():
                                raise Cancelado()
            except httpx.HTTPError as e:
                if intento == 5:
                    raise RuntimeError("No se pudo descargar «%s» (%s). Revisa la conexión y vuelve a intentarlo; "
                                       "sigue desde donde quedó." % (m["nombre"], type(e).__name__)) from e
                time.sleep(2 + 3 * intento)
        h = hashlib.sha256()
        with open(parcial, "rb") as f:
            for b in iter(lambda: f.read(1 << 22), b""):
                h.update(b)
        if h.hexdigest() != sha:
            parcial.unlink()
            raise RuntimeError("El archivo de «%s» llegó dañado o cambió: no se usa. Vuelve a intentarlo." % m["nombre"])
        os.replace(parcial, final)
        hecho += tam
    return rutas(clave)
