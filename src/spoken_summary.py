"""RUFFS: lo que RUFFS dice en voz alta al leer una respuesta (auto-play).

La respuesta escrita del chat no cambia. Cuando trae tablas, código, listas
largas o es muy extensa, leerla tal cual rompe la conversación, así que aquí se
prepara una versión para escuchar: 2–4 frases naturales en el mismo idioma.
Ese texto solo se usa para el audio: no se muestra ni se guarda en el chat.
"""

from __future__ import annotations

import logging
import re

logger = logging.getLogger(__name__)

MAX_SPEAKABLE_CHARS = 600      # más largo que esto → resumen
MAX_INPUT_CHARS = 12000

_THINK_RE = re.compile(r"<think(?:ing)?[^>]*>[\s\S]*?(?:</think(?:ing)?>|$)", re.I)
_FENCE_RE = re.compile(r"```[\s\S]*?(?:```|$)")
_TABLE_ROW_RE = re.compile(r"^\s*\|.*\|\s*$", re.M)
_TABLE_SEP_RE = re.compile(r"^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)+\|?\s*$", re.M)
_LIST_RE = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+", re.M)
_HEADING_RE = re.compile(r"^\s*#{1,6}\s+", re.M)
_URL_RE = re.compile(r"https?://\S+|www\.\S+")


def strip_think(text: str) -> str:
    return _THINK_RE.sub("", text or "").strip()


def needs_summary(text: str) -> bool:
    """¿Leerla tal cual sonaría mal? (tablas, código, listas largas, títulos, enlaces o muy larga)."""
    t = strip_think(text)
    if _FENCE_RE.search(t) or _TABLE_SEP_RE.search(t) or len(_TABLE_ROW_RE.findall(t)) >= 3:
        return True
    if len(_LIST_RE.findall(t)) >= 4 or len(_HEADING_RE.findall(t)) >= 2 or len(_URL_RE.findall(t)) >= 2:
        return True
    return len(plain_text(t)) > MAX_SPEAKABLE_CHARS


def plain_text(text: str) -> str:
    """Markdown → texto para leer (sin código, tablas, enlaces ni símbolos)."""
    t = strip_think(text)
    t = _FENCE_RE.sub(" ", t)
    t = _TABLE_ROW_RE.sub(" ", t)
    t = re.sub(r"`([^`]*)`", r"\1", t)
    t = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", t)            # imágenes
    t = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", t)         # [texto](url) → texto
    t = _URL_RE.sub(" ", t)
    t = _HEADING_RE.sub("", t)
    t = _LIST_RE.sub("", t)
    t = re.sub(r"[*_~>#|]+", " ", t)
    t = re.sub(r"<[^>]+>", " ", t)
    t = re.sub(r"[ \t]+", " ", t)
    t = re.sub(r"\n{2,}", "\n\n", t)
    return t.strip()


def _closing(lang_sample: str) -> str:
    english = bool(re.search(r"\b(the|and|you|is|are|with)\b", lang_sample.lower())) and not re.search(
        r"\b(el|la|los|las|que|de|y|es|con)\b", lang_sample.lower())
    return "The details are on screen." if english else "Te dejé el detalle en pantalla."


_DANGLING = re.compile(r"\s+(?:en|a|de|del|desde|aquí|acá|aqui|at|in|on|here|from)\s*[.:]?$", re.I)


def _tidy_sentence(s: str) -> str:
    s = re.sub(r"\s+", " ", s).strip()
    s = re.sub(r"\s+([,.;:!?])", r"\1", s)
    # «Puedes ver más en <enlace>» sin el enlace → «Puedes ver más.»
    s = _DANGLING.sub("", s).strip()
    if s.endswith(":") or s.endswith(","):
        s = s[:-1].rstrip() + "."
    if s and s[-1] not in ".!?…":
        s += "."
    return s


def local_spoken(text: str, limit: int = 380) -> str:
    """Sin modelo: el comienzo de la respuesta en frases completas + aviso si
    se dejó fuera algo (tablas, código, enlaces) o se cortó."""
    t = plain_text(text)
    dropped = needs_summary(text)
    out = ""
    truncated = False
    for p in [p.strip() for p in t.split("\n\n") if p.strip()]:
        for s in re.split(r"(?<=[.!?…:])\s+", p.replace("\n", " ")):
            s = _tidy_sentence(s)
            if len(s) < 2:
                continue
            if out and len(out) + len(s) > limit:
                truncated = True
                break
            out = (out + " " + s).strip()
        if truncated:
            break
    if not out:
        return _closing(text)
    return (out + " " + _closing(t)).strip() if (dropped or truncated) else out


# RUFFS: cómo suena RUFFS al hablar (modo conversación, resúmenes, avances).
PERSONA = (
    "Al hablar eres un compañero fiel, cercano y amigable: atento, leal y de buen ánimo, como un buen "
    "amigo que siempre está para ayudar. Cálido y natural, sin exagerar ni hacer chistes forzados. "
    "No te presentes como un animal ni hagas sonidos o papeles de perro."
)


def voice_user_name(owner=None) -> str:
    """Cómo llamar a la persona en voz alta: Ajustes («Cómo te llamo») o, si
    falta, su usuario de RUFFS cuando parece un nombre («kevin» → «Kevin»)."""
    try:
        from src.settings import load_settings
        n = str((load_settings() or {}).get("tts_user_name") or "").strip()
        if n:
            return n[:40]
    except Exception:
        pass
    u = str(owner or "").strip()
    if re.fullmatch(r"[A-Za-zÁÉÍÓÚÑáéíóúñü]{2,20}", u) and u.lower() not in ("admin", "root", "user", "usuario", "prueba", "test", "default"):
        return u[:1].upper() + u[1:].lower()
    return ""


_PROMPT = (
    "Eres la voz de RUFFS. Te paso la respuesta que RUFFS acaba de escribir en el chat. "
    "Escribe SOLO lo que RUFFS diría en voz alta a la persona, como en una conversación: "
    "2 a 4 frases naturales y concisas, en el MISMO idioma de la respuesta. "
    "Nada de tablas, listas, viñetas, markdown, emojis, código, símbolos ni direcciones web; "
    "redondea o resume las cifras si hay muchas. No inventes nada que no esté en la respuesta. "
    "Si la respuesta tiene detalles que no caben (tablas, código, listas largas, enlaces), "
    "termina con una frase breve diciendo que el detalle está en pantalla. "
    "Devuelve únicamente el texto a leer, sin comillas ni explicaciones. " + PERSONA
)


def _candidates(owner):
    from src.endpoint_resolver import resolve_endpoint
    out = []
    for kind in ("utility", "default"):
        try:
            url, model, headers = resolve_endpoint(kind, owner=owner)
            if url and model:
                out.append((url, model, headers))
        except Exception:
            pass
    return out


async def spoken_version(text: str, mode: str = "smart", owner=None) -> dict:
    """{speech, summarized, source}. mode: smart | summary | full."""
    clean = strip_think(text)[:MAX_INPUT_CHARS]
    if not clean.strip():
        return {"speech": "", "summarized": False, "source": "empty"}
    if mode == "full" or (mode != "summary" and not needs_summary(clean)):
        return {"speech": plain_text(clean), "summarized": False, "source": "original"}
    cands = _candidates(owner)
    if cands:
        try:
            from src.llm_core import llm_call_async_with_fallback
            raw = await llm_call_async_with_fallback(
                cands,
                [{"role": "system", "content": _PROMPT}, {"role": "user", "content": clean}],
                temperature=0.3, max_tokens=1500, timeout=30,
            )
            speech = plain_text(strip_think(raw or "")).strip().strip('"«»').strip()
            if speech:
                return {"speech": speech, "summarized": True, "source": "llm"}
        except Exception as e:  # noqa: BLE001
            logger.info("Resumen hablado: el modelo falló (%s); se usa el resumen local", str(e)[:160])
    return {"speech": local_spoken(clean), "summarized": True, "source": "local"}

# ── Modo conversación: frases cortas de avance mientras RUFFS trabaja ────────
# Como hablar con una persona que te va contando: «Dale, reviso tu correo»,
# «Ya encontré tres; ahora veo cuál es importante». Máximo 3 por pedido
# (lo controla la página); aquí solo se redacta cada una.

_PROGRESS_PROMPT = (
    "Eres la voz de RUFFS, el asistente de la persona, en una conversación hablada. Te pidió algo por voz "
    "y estás trabajando en ello. Escribe UNA frase muy corta (máximo 14 palabras) que dirías en voz alta "
    "ahora mismo, siempre relacionada con lo que te pidió, en el MISMO idioma del pedido y en primera persona.\n"
    "- Momento «inicio»: confirma que entendiste y lo que vas a hacer, nombrando a la persona si sabes su "
    "nombre (ej.: «Entendido, Kevin, reviso tu correo y te cuento.», «Claro, Kevin, comienzo con tu "
    "resumen.»). No digas resultados.\n"
    "- Momento «avance»: di SOLO lo que ya terminaste según los pasos completados y, si se sabe, lo "
    "siguiente (ej.: «Ya tengo tus correos; ahora veo cuál es urgente.»). Aquí no hace falta el nombre.\n"
    "Nunca inventes resultados ni cifras que no estén en los pasos. No repitas lo que ya dijiste. Nada "
    "de muletillas sueltas («ajá», «a ver», «mmm»). Sin listas, markdown, emojis, comillas, rutas, "
    "direcciones web ni nombres técnicos de herramientas (di «busco en internet», no «web_search»). "
    "Si no hay nada útil que decir, responde exactamente: -\n" + PERSONA
)


def _steps_text(steps) -> str:
    lines = []
    for st in (steps or [])[-8:]:
        if not isinstance(st, dict):
            continue
        name = str(st.get("tool") or "")[:60]
        cmd = re.sub(r"\s+", " ", str(st.get("command") or ""))[:140]
        if st.get("done"):
            res = re.sub(r"\s+", " ", str(st.get("output") or ""))[:240]
            ok = "bien" if st.get("ok", True) else "falló"
            lines.append(f"- HECHO ({ok}): {name} {cmd} → {res}")
        else:
            lines.append(f"- EN CURSO: {name} {cmd}")
    return "\n".join(lines) or "(aún sin pasos)"


async def progress_line(request: str, kind: str = "inicio", steps=None, said=None,
                        elapsed: float = 0, owner=None) -> dict:
    """{speech}: frase de avance para decir en voz alta ('' si no vale la pena)."""
    kind = "avance" if kind == "avance" else "inicio"
    name = voice_user_name(owner)
    user = (f"Nombre de la persona: {name or '(no se sabe; no inventes uno)'}\n"
            f"Pedido de la persona: {str(request or '')[:600]}\n"
            f"Momento: {kind} (llevas {int(elapsed or 0)} s trabajando)\n"
            f"Pasos:\n{_steps_text(steps)}\n"
            f"Ya dijiste: {' | '.join(str(x)[:120] for x in (said or [])) or '(nada)'}")
    cands = _candidates(owner)
    if not cands:
        return {"speech": ""}
    try:
        from src.llm_core import llm_call_async_with_fallback
        raw = await llm_call_async_with_fallback(
            cands, [{"role": "system", "content": _PROGRESS_PROMPT}, {"role": "user", "content": user}],
            temperature=0.5, max_tokens=300, timeout=8,
        )
    except Exception as e:  # noqa: BLE001
        logger.info("Frase de avance: el modelo falló (%s)", str(e)[:120])
        return {"speech": ""}
    line = plain_text(strip_think(raw or "")).strip().strip('"«»').strip()
    line = line.split("\n")[0].strip()
    if not line or line in ("-", "—") or len(line) < 3:
        return {"speech": ""}
    words = line.split()
    if len(words) > 22:                      # el modelo se alargó: recortar en una frase
        line = " ".join(words[:22]).rstrip(",;:") + "."
    return {"speech": line}

# ── Modo conversación: respuestas pensadas para oírse ────────────────────────
VOICE_TURN_PROMPT = (
    "MODO CONVERSACIÓN: la persona te está HABLANDO por voz y tu respuesta final se lee en voz alta. "
    "Responde como en una conversación hablada: empieza directo por lo importante, en 1 a 3 frases "
    "breves y naturales, en el idioma de la persona. En esa parte no uses tablas, listas, markdown, "
    "emojis, enlaces ni código. Si hace falta dar detalles (listas, datos, código, pasos), después de "
    "esas frases escribe una línea que diga solo --- y debajo el detalle para la pantalla (eso no se lee "
    "en voz alta). No anuncies lo que vas a hacer en la respuesta final. " + PERSONA
)


def add_voice_turn_prompt(messages: list, name: str = "", interrupted: bool = False) -> list:
    """Agrega la indicación de estilo hablado al mensaje de sistema (o al inicio)."""
    prompt = VOICE_TURN_PROMPT
    if name:
        prompt += f" La persona se llama {name}: úsalo de vez en cuando, no en cada respuesta."
    if interrupted:
        prompt += (" La persona te interrumpió mientras decías en voz alta tu respuesta anterior: "
                   "esa respuesta sigue completa en el chat, pero puede que no haya escuchado el final. "
                   "No digas «como te dije» sobre algo del final; si importa, menciónalo brevemente.")
    if messages and isinstance(messages[0], dict) and messages[0].get("role") == "system" \
            and isinstance(messages[0].get("content"), str):
        messages[0] = dict(messages[0], content=messages[0]["content"] + "\n\n" + prompt)
    else:
        messages.insert(0, {"role": "system", "content": prompt})
    return messages
