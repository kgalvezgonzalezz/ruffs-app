"""RUFFS: etiquetas de capacidades del selector de modelos (src/model_capabilities.py)."""
import time

import pytest


@pytest.fixture()
def catalog(monkeypatch):
    import src.openrouter_catalog as cat
    payload = {"data": [
        {"id": "openai/gpt-4o", "context_length": 128000,
         "pricing": {"prompt": "0.0000025", "completion": "0.00001"},
         "architecture": {"input_modalities": ["text", "image"]},
         "supported_parameters": ["tools", "temperature"]},
        {"id": "deepseek/deepseek-v4.1-flash", "context_length": 163840,
         "pricing": {"prompt": "0.0000002", "completion": "0.0000008"},
         "architecture": {"input_modalities": ["text"]},
         "supported_parameters": ["tools"]},
        {"id": "meta/llama-free", "context_length": 8192,
         "pricing": {"prompt": "0", "completion": "0"},
         "architecture": {"input_modalities": ["text"]},
         "supported_parameters": ["temperature"]},
    ]}
    monkeypatch.setattr(cat, "_models", cat._index(payload))
    monkeypatch.setattr(cat, "_loaded_at", time.time())
    import src.model_capabilities as mc
    monkeypatch.setattr(mc, "_is_local", lambda url: "localhost" in (url or ""))
    return cat


def test_openrouter_model(catalog):
    from src.model_capabilities import capabilities
    c = capabilities("openai/gpt-4o", "https://openrouter.ai/api/v1")
    assert c == {"vision": True, "tools": True, "context": 128000,
                 "price_in": 2.5, "price_out": 10.0, "local": False}


def test_text_only_model_says_it_does_not_see_images(catalog):
    from src.model_capabilities import capabilities
    c = capabilities("deepseek/deepseek-v4.1-flash", "https://openrouter.ai/api/v1")
    assert c["vision"] is False and c["tools"] is True and c["price_in"] == 0.2


def test_free_model_without_tools(catalog):
    from src.model_capabilities import capabilities
    c = capabilities("meta/llama-free:free", "https://openrouter.ai/api/v1")
    assert c["tools"] is False and c["price_in"] == 0 and c["price_out"] == 0


def test_direct_provider_uses_catalog_prefix(catalog):
    from src.model_capabilities import capabilities
    c = capabilities("gpt-4o", "https://api.openai.com/v1")
    assert c["vision"] is True and c["context"] == 128000


def test_local_model_is_free_and_unknown_vision_stays_unknown(catalog):
    from src.model_capabilities import capabilities
    c = capabilities("mi-modelo-casero", "http://localhost:1234/v1")
    assert c["local"] is True and c["vision"] is None and c["price_in"] is None


def test_capabilities_for_dedupes_and_skips_bad_items(catalog):
    from src.model_capabilities import capabilities_for
    out = capabilities_for([{"id": "openai/gpt-4o"}, {"id": "openai/gpt-4o", "url": "x"}, "raro", {"id": ""}])
    assert list(out) == ["openai/gpt-4o"]


def test_vision_detection_trusts_catalog_over_name(catalog):
    from src.chat_helpers import model_supports_vision
    # el nombre no dice «vision», pero el catálogo sí acepta imágenes
    assert model_supports_vision("openai/gpt-4o", "https://openrouter.ai/api/v1") is True
    # y al revés: el catálogo dice solo texto
    assert model_supports_vision("deepseek/deepseek-v4.1-flash", "https://openrouter.ai/api/v1") is False
    # local: no se consulta el catálogo
    assert model_supports_vision("llava-1.6", "http://localhost:1234/v1") is True
