"""RUFFS: convertir un chat que salió bien en una habilidad (skill) reutilizable.

Menú de un chat → «Guardar como habilidad». Se toma lo que se pidió, lo que
hizo el agente (herramientas y en qué orden) y la respuesta final, y el modelo
de utilidad (o el de chat) lo resume como procedimiento: cuándo usarlo, pasos,
errores a evitar y cómo comprobar que quedó bien. Se guarda publicada, así el
agente la encuentra la próxima vez que pidas algo parecido.
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

MAX_TRANSCRIPT_CHARS = 14000

PROMPT = """You turn a successful chat between a user and an AI agent (RUFFS) into a reusable SKILL: a procedure the agent can follow next time the user asks for something similar.

Write it in the SAME LANGUAGE the user wrote in. Generalize: replace one-off details (specific dates, amounts, names, file ids) with what they represent, unless they are stable preferences of the user (e.g. "sin decimales", "columna Fecha y Meta"). Mention the concrete tools that worked (e.g. look_at_image, create_spreadsheet, web_search) and their important arguments. Skip dead ends, except as pitfalls.

Answer ONLY with a JSON object:
{{"name": "kebab-case-name (max 60 chars)",
 "description": "one line, max 180 chars",
 "when_to_use": "when this skill applies",
 "procedure": ["step 1", "step 2", "..."],
 "pitfalls": ["what to avoid"],
 "verification": ["how to check the result is right"],
 "tags": ["2-5 short tags"]}}

CHAT:
{transcript}"""


def _short(text: Any, n: int) -> str:
    s = text if isinstance(text, str) else json.dumps(text, ensure_ascii=False)
    s = re.sub(r"\s+", " ", s or "").strip()
    return s if len(s) <= n else s[: n - 1] + "…"


def build_transcript(messages: List[Dict[str, Any]]) -> str:
    """Texto compacto del chat: pedidos, herramientas usadas y respuestas."""
    parts: List[str] = []
    for m in messages:
        role = m.get("role")
        meta = m.get("metadata") or {}
        if isinstance(meta, str):
            try:
                meta = json.loads(meta)
            except ValueError:
                meta = {}
        if meta.get("hidden"):
            continue
        content = m.get("content") or ""
        if role == "user":
            # sin la transcripción completa de imágenes adjuntas (ya se sabe que había una)
            content = re.sub(r"(\[Image: [^\]]+\])\n[\s\S]*?(?=\n\[Image|\Z)", r"\1 (imagen adjunta)", str(content))
            parts.append("USER: " + _short(content, 1500))
        elif role == "assistant":
            for ev in (meta.get("tool_events") or [])[:20]:
                ok = "ok" if ev.get("exit_code") in (0, None) else "falló"
                parts.append(f"  TOOL {ev.get('tool')} ({ok}): {_short(ev.get('command'), 300)}"
                             f" → {_short(ev.get('output'), 200)}")
            if str(content).strip():
                parts.append("AGENT: " + _short(content, 1200))
    text = "\n".join(parts)
    if len(text) > MAX_TRANSCRIPT_CHARS:   # lo último suele ser lo que funcionó
        text = "[…]\n" + text[-MAX_TRANSCRIPT_CHARS:]
    return text


def parse_skill_json(raw: str) -> Dict[str, Any]:
    raw = re.sub(r"(?s)<think(?:ing)?>.*?</think(?:ing)?>", "", raw or "")
    m = re.search(r"\{[\s\S]*\}", raw)
    if not m:
        raise ValueError("el modelo no devolvió una habilidad")
    data = json.loads(m.group(0))
    if not isinstance(data, dict) or not data.get("procedure"):
        raise ValueError("la habilidad no trae pasos")

    def _list(v, n=12) -> List[str]:
        if isinstance(v, str):
            v = [v]
        return [_short(x, 400) for x in (v or []) if str(x).strip()][:n]

    name = re.sub(r"[^a-z0-9-]+", "-", str(data.get("name") or "habilidad").lower()).strip("-")[:60] or "habilidad"
    return {
        "name": name,
        "description": _short(data.get("description") or name, 190),
        "when_to_use": _short(data.get("when_to_use") or "", 1500),
        "procedure": _list(data.get("procedure"), 20),
        "pitfalls": _list(data.get("pitfalls")),
        "verification": _list(data.get("verification")),
        "tags": [re.sub(r"\s+", "-", _short(t, 30).lower()) for t in _list(data.get("tags"), 5)],
    }


def load_chat(session_id: str, owner: Optional[str]) -> Tuple[Optional[Any], List[Dict[str, Any]]]:
    """(sesión, mensajes) si la sesión es de ``owner``; (None, []) si no."""
    from core.database import ChatMessage, Session, SessionLocal
    db = SessionLocal()
    try:
        sess = db.query(Session).filter(Session.id == session_id).first()
        if not sess or (owner and sess.owner and sess.owner != owner):
            return None, []
        rows = (db.query(ChatMessage).filter(ChatMessage.session_id == session_id)
                .order_by(ChatMessage.timestamp).all())
        msgs = [{"role": r.role, "content": r.content, "metadata": r.meta_data} for r in rows]
        db.expunge(sess)
        return sess, msgs
    finally:
        db.close()


async def make_skill(session_id: str, owner: Optional[str]) -> Dict[str, Any]:
    """Devuelve los campos de la habilidad (sin guardarla)."""
    sess, msgs = load_chat(session_id, owner)
    if sess is None:
        raise LookupError("Chat no encontrado")
    transcript = build_transcript(msgs)
    if transcript.count("USER:") < 1 or "AGENT:" not in transcript:
        raise ValueError("Este chat todavía no tiene una respuesta del agente que guardar.")
    from src.endpoint_resolver import resolve_chat_fallback_candidates, resolve_endpoint
    from src.llm_core import llm_call_async_with_fallback
    cands = []
    for prefix in ("utility", "default"):
        url, model, headers = resolve_endpoint(prefix, owner=owner)
        if url and model:
            cands.append((url, model, headers))
    cands += resolve_chat_fallback_candidates(owner)
    raw = await llm_call_async_with_fallback(
        cands, [{"role": "user", "content": PROMPT.format(transcript=transcript)}],
        temperature=0.2, max_tokens=1800, timeout=120,
    )
    skill = parse_skill_json(raw)
    skill["session_id"] = session_id
    return skill
