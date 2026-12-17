"""RUFFS: voz fija con Fish Audio (gratis por OpenRouter) y voces clonadas.

Fish Audio no publica sus voces en OpenRouter: sin una voz, cada lectura podía
salir con otra. Ahora siempre se manda una (oficial, por ID o clonada)."""

import io
import os
import sys
import wave
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src import openrouter_tts as OT  # noqa: E402
from src import voice_clones as VC  # noqa: E402


class _Resp:
    status_code, headers, text = 200, {"content-type": "audio/mpeg"}, ""
    content = b"ID3audio"


def _capture(monkeypatch):
    sent = {}
    import httpx
    monkeypatch.setattr(httpx, "post", lambda url, json=None, headers=None, timeout=None: (sent.update(p=json), _Resp())[1])
    monkeypatch.setattr(OT, "find_endpoint", lambda owner=None: ("https://openrouter.ai/api/v1", "k"))
    monkeypatch.setattr(OT, "catalog", lambda force=False: [])
    return sent


def test_fish_always_gets_a_fixed_voice(monkeypatch):
    sent = _capture(monkeypatch)
    OT.synthesize("Hola", "fish-audio/s3-pro:free", "")
    assert sent["p"]["voice"] == VC.DEFAULT_FISH_VOICE
    OT.synthesize("Hola", "fish-audio/s3-pro:free", "ec0718028a2445fb9be8e8bfb56a0150")
    assert sent["p"]["voice"] == "ec0718028a2445fb9be8e8bfb56a0150"
    OT.synthesize("Hola", "fish-audio/s2.1-pro-free:free", "alloy")      # no es de Fish → la por defecto
    assert sent["p"]["voice"] == VC.DEFAULT_FISH_VOICE


def _wav(seconds):
    t = np.arange(int(16000 * seconds)) / 16000
    a = (0.3 * np.sin(2 * np.pi * 150 * t) * 32767).astype(np.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000); w.writeframes(a.tobytes())
    return buf.getvalue()


def test_clone_lifecycle_and_references(tmp_path, monkeypatch):
    monkeypatch.setattr(VC, "_root", lambda: str(tmp_path))
    with pytest.raises(VC.CloneError):                      # sin confirmar permiso
        VC.create_clone(_wav(12), "voz.wav", "Yo", "hola", "persona", consent=False)
    with pytest.raises(VC.CloneError):                      # muy corto
        VC.create_clone(_wav(2), "voz.wav", "Yo", "hola", "persona", consent=True)
    c = VC.create_clone(_wav(12), "voz.wav", "Mi voz", "Esto es lo que digo.", "persona", consent=True)
    assert [x["id"] for x in VC.list_clones("persona")] == [c["id"]]
    assert VC.list_clones("otra") == []                     # cada persona ve las suyas
    refs = VC.references(c["id"])
    assert refs[0]["type"] == "input_audio" and refs[0]["input_audio"]["data"].startswith("data:audio/wav;base64,")
    assert refs[1] == {"type": "text", "text": "Esto es lo que digo."}
    sent = _capture(monkeypatch)
    OT.synthesize("Hola", "fish-audio/s3-pro:free", "clone:" + c["id"])
    assert "voice" not in sent["p"] and sent["p"]["input_references"] == refs
    assert VC.delete_clone(c["id"], "otra") is False and VC.delete_clone(c["id"], "persona") is True
    assert VC.references(c["id"]) is None


def test_official_voices_fallback_and_ids():
    ids = [v["id"] for v in VC.FALLBACK_FISH_VOICES]
    assert VC.DEFAULT_FISH_VOICE in ids and all(len(i) == 32 for i in ids)
    assert VC.references("../../etc") is None               # ids raros no tocan el disco


def test_settings_ui_offers_fixed_voices_and_cloning():
    js = (ROOT / "static/js/settings.js").read_text(encoding="utf-8")
    assert "fetch('/api/tts/fish-voices?lang=es'" in js and "'＋ Clonar una voz…'" in js
    assert "Es mi voz, o la persona dueña de esta voz me dio permiso" in js
    rt = (ROOT / "routes/tts_routes.py").read_text(encoding="utf-8")
    assert '@router.post("/clones")' in rt and '@router.get("/fish-voices")' in rt
