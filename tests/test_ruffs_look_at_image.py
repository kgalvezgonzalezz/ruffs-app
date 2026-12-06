"""RUFFS 1.2.0: look_at_image (preguntarle a una imagen con el modelo de visión)."""
import asyncio
import json


def _run(coro):
    return asyncio.run(coro)


def test_asks_vision_model_with_the_question(monkeypatch):
    import src.ai_interaction as ai
    import src.document_processor as dp
    import src.image_gen as ig

    seen = {}
    monkeypatch.setattr(ig, "load_images", lambda refs, owner, sid=None: ([(b"img", "image/png")], []))

    def fake_vl(data, mime, prompt):
        seen.update(data=data, mime=mime, prompt=prompt)
        return {"text": "El día 5 dice $848.400", "model": "vision-x"}
    monkeypatch.setattr(dp, "vl_ask", fake_vl)

    res = _run(ai.do_look_at_image(json.dumps({"question": "¿Qué monto tiene el día 5?", "image": "abc.jpg"}),
                                   session_id="s", owner="ana"))
    assert res["exit_code"] == 0 and "848.400" in res["output"] and "vision-x" in res["output"]
    assert seen["mime"] == "image/png" and "¿Qué monto tiene el día 5?" in seen["prompt"]


def test_block_format_and_default_last(monkeypatch):
    import src.ai_interaction as ai
    import src.document_processor as dp
    import src.image_gen as ig

    got = {}

    def fake_load(refs, owner, sid=None):
        got["refs"] = refs
        return [(b"x", "image/jpeg")], []
    monkeypatch.setattr(ig, "load_images", fake_load)
    monkeypatch.setattr(dp, "vl_ask", lambda d, m, p: {"text": "rojo", "model": ""})
    res = _run(ai.do_look_at_image("¿De qué color es el auto?", session_id="s", owner=None))
    assert res["exit_code"] == 0 and got["refs"] == ["last"]


def test_missing_image_tells_not_to_search_disk(monkeypatch):
    import src.ai_interaction as ai
    import src.image_gen as ig

    monkeypatch.setattr(ig, "load_images", lambda refs, owner, sid=None: ([], refs))
    res = _run(ai.do_look_at_image(json.dumps({"question": "¿qué dice?", "image": "nope"})))
    assert res["exit_code"] == 1 and "No la busques en el disco" in res["error"]


def test_vision_unavailable_is_an_error(monkeypatch):
    import src.ai_interaction as ai
    import src.document_processor as dp
    import src.image_gen as ig

    monkeypatch.setattr(ig, "load_images", lambda refs, owner, sid=None: ([(b"x", "image/jpeg")], []))
    monkeypatch.setattr(dp, "vl_ask", lambda d, m, p: {"text": "[No vision model configured]", "model": ""})
    res = _run(ai.do_look_at_image(json.dumps({"question": "¿qué dice?"})))
    assert res["exit_code"] == 1 and "No vision model" in res["error"]


def test_tool_is_registered_everywhere():
    from src.agent_tools import TOOL_TAGS
    from src.tool_index import BUILTIN_TOOL_DESCRIPTIONS
    from src.tool_schemas import FUNCTION_TOOL_SCHEMAS
    names = {s["function"]["name"] for s in FUNCTION_TOOL_SCHEMAS}
    for tool in ("look_at_image", "create_spreadsheet", "create_word_document"):
        assert tool in TOOL_TAGS and tool in names and tool in BUILTIN_TOOL_DESCRIPTIONS
