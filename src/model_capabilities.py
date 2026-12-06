"""RUFFS: qué puede hacer cada modelo, para mostrarlo en el selector de modelos.

Para cada modelo se calcula (lo que se sepa; lo demás queda en ``None``):

* ``vision``  — si acepta imágenes (lee tus fotos sin pasar por el modelo de
  visión). Del catálogo de OpenRouter (``architecture.input_modalities``) o,
  si no está ahí, de LM Studio / del nombre (src/chat_helpers.py). Del nombre
  solo se toma el «sí»: que un nombre no lo diga no prueba que no vea.
* ``tools``   — si usa herramientas (``supported_parameters`` incluye
  ``tools``). Sin eso, el agente solo puede contestar texto.
* ``context`` — tamaño de contexto en tokens.
* ``price_in`` / ``price_out`` — US$ por millón de tokens de entrada / salida
  (OpenRouter). ``local`` = corre en tu equipo o tu red: no cuesta por uso.

Los modelos de OpenAI, Anthropic, Google… conectados directo (sin el prefijo
«proveedor/») se buscan en el catálogo con el prefijo que corresponde a su
dirección, así también se ven sus datos.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Iterable, Optional
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

# Dirección de la API → prefijo del proveedor en el catálogo de OpenRouter.
_HOST_PREFIX = (
    ("openai.com", "openai"), ("anthropic.com", "anthropic"),
    ("generativelanguage.googleapis.com", "google"), ("deepseek.com", "deepseek"),
    ("x.ai", "x-ai"), ("mistral.ai", "mistralai"), ("moonshot", "moonshotai"),
    ("dashscope", "qwen"), ("z.ai", "z-ai"), ("bigmodel.cn", "z-ai"), ("minimax", "minimax"),
    ("groq.com", None), ("together", None),
)


def _catalog_info(model: str, url: str, fetch: bool = True) -> Optional[dict]:
    """Ficha del catálogo. ``fetch=False``: sin red (solo memoria / disco)."""
    try:
        from src import openrouter_catalog as cat
    except Exception:
        return None
    if not model:
        return None
    lookup = cat.get_model_info if fetch else cat.peek_model_info
    info = lookup(model)
    if info:
        return info
    if "/" not in model:
        host = (urlparse(url or "").hostname or "").lower()
        for frag, prefix in _HOST_PREFIX:
            if prefix and frag in host:
                info = lookup(f"{prefix}/{model}")
                if info:
                    return info
    return None


def _is_local(url: str) -> bool:
    if not url:
        return False
    try:
        from src.model_context import _is_local_endpoint
        return bool(_is_local_endpoint(url))
    except Exception:
        return False


def capabilities(model: str, url: str = "") -> Dict[str, Any]:
    out: Dict[str, Any] = {"vision": None, "tools": None, "context": 0,
                           "price_in": None, "price_out": None, "local": False}
    local = _is_local(url)
    info = None if local else _catalog_info(model, url)
    if info:
        mods = info.get("input_modalities") or []
        if mods:
            out["vision"] = "image" in mods
        params = info.get("supported_parameters") or []
        if params:
            out["tools"] = "tools" in params
        out["context"] = int(info.get("context_length") or 0)
        pin, pout = info.get("prompt_price"), info.get("completion_price")
        # Precios por token → por millón. Los negativos (-1) son «variable».
        if pin is not None and pin >= 0:
            out["price_in"] = round(pin * 1_000_000, 4)
        if pout is not None and pout >= 0:
            out["price_out"] = round(pout * 1_000_000, 4)
    if out["vision"] is None:
        try:
            from src.chat_helpers import model_supports_vision
            if model_supports_vision(model or "", url or ""):
                out["vision"] = True
        except Exception:
            pass
    if not out["context"]:
        try:
            from src.model_context import _lookup_known
            out["context"] = int(_lookup_known(model or "") or 0)
        except Exception:
            pass
    if local:
        out["local"] = True
    return out


def capabilities_for(models: Iterable[Dict[str, str]], limit: int = 1500) -> Dict[str, Dict[str, Any]]:
    """{id: capacidades} para [{"id", "url"}, …] (el primero de cada id gana)."""
    result: Dict[str, Dict[str, Any]] = {}
    for i, m in enumerate(models or []):
        if i >= limit:
            break
        if not isinstance(m, dict):
            continue
        mid = str(m.get("id") or "").strip()
        if not mid or mid in result:
            continue
        try:
            result[mid] = capabilities(mid, str(m.get("url") or ""))
        except Exception as e:  # un modelo raro no debe dejar sin datos al resto
            logger.debug(f"[capacidades] {mid}: {e}")
    return result
