"""RUFFS: «Guardar como habilidad» (src/chat_to_skill.py)."""
import json

import pytest

from src.chat_to_skill import build_transcript, parse_skill_json

MSGS = [
    {"role": "user", "content": "Hazme un Excel con esta tabla\n\n[Image: ventas.jpg (id: abc)]\n| Día | Monto |\n|---|---|\n| 1 | 100 |",
     "metadata": None},
    {"role": "assistant", "content": "Listo, aquí está tu planilla.",
     "metadata": json.dumps({"tool_events": [
         {"tool": "look_at_image", "command": "{\"question\": \"monto día 5\"}", "output": "848.400", "exit_code": 0},
         {"tool": "create_spreadsheet", "command": "{\"filename\": \"ventas\"}", "output": "Planilla creada", "exit_code": 0}]})},
    {"role": "user", "content": "oculto", "metadata": json.dumps({"hidden": True})},
]


def test_transcript_keeps_requests_tools_and_answers():
    t = build_transcript(MSGS)
    assert "USER: Hazme un Excel" in t and "(imagen adjunta)" in t and "| 1 | 100 |" not in t
    assert "TOOL look_at_image (ok)" in t and "TOOL create_spreadsheet (ok)" in t
    assert "AGENT: Listo" in t and "oculto" not in t


def test_parse_skill_json_normalizes():
    raw = ('<think>pensando</think>Aquí va:\n{"name": "Planilla desde FOTO!", "description": "x", '
           '"when_to_use": "fotos de tablas", "procedure": ["leer", "crear"], "pitfalls": "no inventar", '
           '"verification": [], "tags": ["Excel", "fotos de tablas"]}')
    s = parse_skill_json(raw)
    assert s["name"] == "planilla-desde-foto" and s["procedure"] == ["leer", "crear"]
    assert s["pitfalls"] == ["no inventar"] and s["tags"] == ["excel", "fotos-de-tablas"]


def test_parse_skill_json_rejects_empty():
    with pytest.raises(ValueError):
        parse_skill_json("no sé")
    with pytest.raises(ValueError):
        parse_skill_json('{"name": "x", "procedure": []}')


def test_make_skill_uses_model_and_checks_owner(monkeypatch):
    import asyncio
    import src.chat_to_skill as cts
    import src.endpoint_resolver as er
    import src.llm_core as llm

    monkeypatch.setattr(cts, "load_chat", lambda sid, owner: (object(), MSGS) if owner == "ana" else (None, []))
    monkeypatch.setattr(er, "resolve_endpoint", lambda prefix, owner=None: ("http://x/chat", "m", {}))
    monkeypatch.setattr(er, "resolve_chat_fallback_candidates", lambda owner=None: [])
    seen = {}

    async def fake_llm(cands, messages, **kw):
        seen["prompt"] = messages[0]["content"]
        return '{"name": "planilla", "description": "d", "procedure": ["a"]}'
    monkeypatch.setattr(llm, "llm_call_async_with_fallback", fake_llm)

    s = asyncio.run(cts.make_skill("s1", "ana"))
    assert s["name"] == "planilla" and s["session_id"] == "s1" and "create_spreadsheet" in seen["prompt"]
    with pytest.raises(LookupError):
        asyncio.run(cts.make_skill("s1", "luis"))
