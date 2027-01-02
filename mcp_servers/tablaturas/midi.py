"""
midi.py - RUFFS tablaturas: escribe un archivo MIDI con las partes, para abrirlas en MuseScore, Guitar Pro, un DAW…
"""

from __future__ import annotations

import struct

PROGRAMA = {"guitarra": 27, "bajo": 33, "piano": 0}


def _var(n: int) -> bytes:
    out = bytes([n & 127])
    while n := n >> 7:
        out = bytes([n & 127 | 128]) + out
    return out


def escribir(ruta: str, partes: list[dict], bpm: float = 120.0) -> None:
    """``partes``: [{nombre, instrumento, notas}]. Los tiempos quedan exactos a la grabación (no se cuantiza)."""
    bpm = bpm if 30 <= bpm <= 300 else 120.0
    div = 480
    tps = div * bpm / 60
    pistas = [b"\x00\xff\x51\x03" + struct.pack(">I", int(60e6 / bpm))[1:] + b"\x00\xff\x2f\x00"]
    for i, p in enumerate(partes):
        c = i if i < 9 else i + 1                           # el canal 10 es de batería
        ev = []
        for q in p["notas"]:
            a = max(0, round(q["ini"] * tps))
            b = max(a + 1, round(q["fin"] * tps))
            v = max(20, min(120, int(30 + 90 * q.get("fuerza", 0.6))))
            ev += [(a, 1, bytes([0x90 | c, q["midi"], v])), (b, 0, bytes([0x80 | c, q["midi"], 0]))]
        ev.sort(key=lambda e: e[:2])
        nom = p["nombre"].encode("utf-8")
        d, t = b"\x00\xff\x03" + _var(len(nom)) + nom + b"\x00" + bytes([0xC0 | c, PROGRAMA[p["instrumento"]]]), 0
        for a, _, m in ev:
            d += _var(a - t) + m
            t = a
        pistas.append(d + b"\x00\xff\x2f\x00")
    with open(ruta, "wb") as f:
        f.write(b"MThd" + struct.pack(">IHHH", 6, 1, len(pistas), div))
        for d in pistas:
            f.write(b"MTrk" + struct.pack(">I", len(d)) + d)
