"""Lightweight routing hints for chat requests that need tools.

These patterns are intentionally conservative. They only promote plain chat
to agent mode when the user asks the assistant to take an action, not when the
user asks how a feature works.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable, Pattern


@dataclass(frozen=True)
class ToolIntent:
    """A cheap, deterministic chat-to-agent routing decision."""

    needs_tools: bool
    category: str = ""
    reason: str = ""


_ACTION_QUESTION = r"\b(?:can|could|would|will)\s+you\s+"
_ACTION_FOLLOWUP = (
    r"\b(?:you\s+should\s+be\s+able\s+to|"
    r"(?:can|could|would|will|should)\s+you|"
    r"you\s+(?:can|could|would|will|should|need\s+to|have\s+to))\s+"
)
_PLEASE = r"^\s*(?:(?:please|ok(?:ay)?|alright|right|sure|cool|great|thanks)[\s,.!-]+)*"

_CALENDAR_ACTION = (
    r"(?:add|adding|create|creating|recreate|recreating|schedule|scheduling|"
    r"reschedule|rescheduling|book|booking|put|set\s+up|make|making|"
    r"delete|deleting|remove|removing|cancel|cancelling|canceling)"
)
_CALENDAR_THING = r"(?:calendar|calendar\s+(?:entry|item)|event|meeting|appointment|entry|call)"
_EXPLANATORY_PREFIX = re.compile(
    r"^\s*(?:how\s+(?:do|can)\s+i|can\s+you\s+explain|what\s+about|tell\s+me\s+how|show\s+me\s+how)\b",
    re.I,
)

_PANEL = (
    r"(?:calendar|notes?|inbox|email|mail|documents?|docs|library|gallery|"
    r"settings|cookbook|sessions?|chats?|skills|memories|memory|brain)"
)

# RUFFS: «¿cómo hago un karaoke?» o «¿qué es…?» se contestan; no hacen falta herramientas.
_NO_PREGUNTA = r"^(?!\s*[¿?]?\s*(?:c[oó]mo|qu[eé]|por\s+qu[eé]|cu[aá]l(?:es)?|what|why|how)\b)"
_HACER = (r"(?:crea(?:r|me|lo)?|haz(?:me|le|lo)?|hacer(?:me|le|lo)?|hagas|gen[eé]ra(?:r|me)?|quiero|necesito|convi[eé]rte(?:lo|la)?|"
          r"convertir(?:lo|la)?|prepara(?:r|me)?|arma(?:r|me)?|make|create|generate|turn|build)")

# RUFFS: «bájame este video https://youtu.be/…» o «hazme el karaoke de https://…» no piden un resumen del video.
_ENLACE_YT = r"https?://(?:[\w-]+\.)?(?:youtube\.com|youtu\.be)/"
# RUFFS: tablaturas y videos para aprender una canción (mcp_servers/tablaturas).
_TABLATURA = (r"(?:tablaturas?|synthesia|(?:tabs?|tutorial\w*|video\s+tutorial)\s+(?:de\s+|para\s+)?(?:la\s+|el\s+)?(?:guitarras?|bajos?|piano)|"
              r"(?:guitar|bass|piano)\s+(?:tabs?|tutorial))")
_DESCARGA_ENLACE = (rf"{_NO_PREGUNTA}(?=[\s\S]*\b(?:desc[aá]rg\w+|b[aá]ja(?:r|me|lo|la|melo|mela|rlo|rme)|download|convi[eé]rt\w+|"
                    rf"convertir\w*|mp3|mp4)\b)[\s\S]*{_ENLACE_YT}")


def youtube_para_usar(text: str) -> bool:
    """¿El enlace de YouTube es para descargarlo o hacer un karaoke (y no para resumirlo)?"""
    t = text or ""
    return bool(re.search(_ENLACE_YT, t, re.I)) and classify_tool_intent(t).category in ("karaoke", "tablatura", "download")


_ROUTING_PATTERNS: tuple[tuple[str, str, Pattern[str]], ...] = tuple(
    (category, reason, re.compile(pattern, re.I))
    for category, reason, pattern in (
        # Calendar/event creation. Covers "Can you add an entry to my
        # calendar?", imperatives like "add lunch to my calendar", and
        # follow-ups such as "you should be able to create that event now".
        ("calendar", "assistant calendar action request", rf"{_ACTION_QUESTION}{_CALENDAR_ACTION}\b.{{0,120}}\b{_CALENDAR_THING}\b"),
        ("calendar", "calendar follow-up action request", rf"{_ACTION_FOLLOWUP}{_CALENDAR_ACTION}\b.{{0,120}}\b{_CALENDAR_THING}\b"),
        ("calendar", "calendar imperative action request", rf"{_PLEASE}{_CALENDAR_ACTION}\b.{{0,120}}\b{_CALENDAR_THING}\b"),
        ("calendar", "calendar target action request", rf"{_PLEASE}{_CALENDAR_ACTION}\b.{{0,120}}\b(?:to|on|in|into|for)\s+(?:my\s+|the\s+|this\s+)?calendar\b"),
        ("calendar", "calendar item action request", rf"{_PLEASE}{_CALENDAR_ACTION}\s+(?:it\s+)?(?:a\s+|an\s+)?(?:calendar\s+)?(?:event|meeting|appointment|entry|item|call)\b"),
        ("calendar", "calendar target action request", rf"\b{_CALENDAR_ACTION}\b.{{0,120}}\b(?:to|on|in|into|for)\s+(?:my\s+|the\s+|this\s+)?calendar\b"),
        ("calendar", "put item on calendar request", r"\bput\s+.+\bon\s+(?:my\s+)?calendar\b"),

        # Notes, todos, checklists, and reminders.
        ("notes", "reminder request", r"\bremind\s+me\b"),
        ("notes", "assistant note/todo action request", rf"{_ACTION_QUESTION}(?:add|create|make|take|jot|write\s+down|set)\b.{{0,120}}\b(?:note|todo|task|checklist|reminder)\b"),
        ("notes", "note/todo imperative request", rf"{_PLEASE}(?:add|create|make)\s+(?:a\s+|an\s+)?(?:todo|task|reminder|note|checklist)\b"),
        ("notes", "take note request", rf"{_PLEASE}(?:take|jot|write\s+down)\s+(?:a\s+|an\s+)?note\b"),
        ("notes", "add item to notes/todo request", rf"{_PLEASE}(?:add|jot|write\s+down)\b.{{0,120}}\b(?:to|in|into)\s+(?:my\s+|the\s+)?(?:todo(?:\s+list)?|task\s+list|notes?|checklist)\b"),
        ("notes", "set reminder request", rf"{_PLEASE}set\s+(?:a\s+)?reminder\b"),
        ("notes", "assistant reminder request", rf"{_ACTION_QUESTION}set\s+(?:a\s+)?reminder\b"),

        # Email actions.
        ("email", "assistant email action request", rf"{_ACTION_QUESTION}(?:send|write|reply|email|message|archive|delete|mark)\b.{{0,120}}\b(?:emails?|mail|messages?|inbox|unread|read)\b"),
        ("email", "send/write/reply email request", rf"{_PLEASE}(?:send|write|reply)\b.{{0,120}}\b(?:emails?|mail|messages?)\b"),
        ("email", "archive/delete/mark email request", rf"{_PLEASE}(?:archive|delete|mark)\b.{{0,120}}\b(?:emails?|mail|messages?|inbox)\b"),
        ("email", "email composition request", r"\b(?:send|write|reply)\s+(?:an?\s+)?(?:email|message|mail)\b"),
        ("email", "email contact request", r"\bemail\s+\w+\b"),
        ("email", "check inbox request", r"\bcheck\s+(?:my\s+)?(?:email|inbox|mail)\b"),
        ("email", "unread email request", r"\bunread\s+(?:email|mail)s?\b"),

        # RUFFS: karaoke y separar la voz (mcp_servers/karaoke), y pedir expresamente un MCP o
        # sus herramientas. Sin ellas el modelo solo puede adivinar nombres de herramientas.
        ("karaoke", "karaoke request", rf"{_NO_PREGUNTA}.*?\b{_HACER}\b.{{0,160}}\bkaraokes?\b"),
        ("karaoke", "karaoke from link request", rf"{_NO_PREGUNTA}(?=[\s\S]*\bkaraokes?\b)[\s\S]*https?://"),
        ("tablatura", "tablature request", rf"{_NO_PREGUNTA}.*?\b{_HACER}\b.{{0,160}}\b{_TABLATURA}\b"),
        ("tablatura", "tablature from link request", rf"{_NO_PREGUNTA}(?=[\s\S]*\b{_TABLATURA}\b)[\s\S]*https?://"),
        ("tablatura", "learn to play request", rf"{_NO_PREGUNTA}.*?\b(?:ens[eé][ñn]\w*|aprend\w+|teach|learn)\b.{{0,60}}\b(?:tocar|play)\b.{{0,120}}(?:https?://|\b(?:canci[oó]n|tema|song|guitarra|bajo|piano|guitar|bass)\b)"),
        ("tablatura", "tablature status request", rf"\b(?:c[oó]mo\s+va|ya\s+est[aá]|estado\s+del?|cancela(?:r)?|borra(?:r)?|corr[ei][gj]\w*|cambia(?:r|le)?)\b.{{0,60}}\b{_TABLATURA}\b"),
        ("download", "download from link request", _DESCARGA_ENLACE),
        ("karaoke", "karaoke status request", r"\b(?:c[oó]mo\s+va|ya\s+est[aá]|estado\s+del?|cancela(?:r)?|borra(?:r)?|corr[ei][gj]\w*|cambia(?:r|le)?)\b.{0,60}\bkaraoke\b"),
        ("karaoke", "karaoke pitch request", rf"{_NO_PREGUNTA}.*?\b(?:s[uú]b\w*|b[aá]j\w*|cambi\w+|pon\w*|d[eé]ja\w*|transp\w+|raise|lower)\b.{{0,60}}\b(?:medios?\s+tonos?|semiton\w+|tono\s+y\s+medio|(?:dos|tres|cuatro|cinco|seis|[2-6])\s+tonos)\b"),
        ("karaoke", "vocal removal request", rf"{_NO_PREGUNTA}.*?\b(?:qu[ií]ta(?:r|le)?|separa(?:r|le)?|a[ií]sla(?:r)?|extrae(?:r)?|elimina(?:r)?|suprim\w+|remove|isolate|extract|separate)\s+(?:solo\s+|just\s+)?(?:la\s+|las\s+|the\s+)?(?:voz|voces|vocals?|voice)\b"),
        ("mcp", "explicit mcp request", rf"{_NO_PREGUNTA}.*?\b(?:usa(?:r|ndo)?|utiliza(?:r|ndo)?|use|using)\b.{{0,60}}\bmcp\b"),
        ("mcp", "explicit tools request", rf"{_PLEASE}(?:por\s+favor[\s,]+)?(?:usa|utiliza|use)\s+(?:tus\s+|las\s+|la\s+|your\s+|the\s+)?(?:herramientas?|tools?)\b"),

        # UI/control-plane actions that should open panels or flip toggles.
        ("ui", "open/show panel request", rf"{_PLEASE}(?:open|show|bring\s+up)\s+(?:me\s+)?(?:my\s+|the\s+)?{_PANEL}\b"),
        ("ui", "tool or feature toggle request", r"\b(?:disable|enable|turn\s+(?:on|off))\s+(?:the\s+)?(?:shell|search|web|browser|documents?|memory|skills|images?|calendar|email|mail|research|incognito)\b"),

        # Deep research jobs, not quick conceptual mentions of research.
        ("research", "deep research imperative request", rf"{_PLEASE}(?:research|deep\s+dive|look\s+into|investigate)\s+.+"),
        ("research", "assistant deep research request", rf"{_ACTION_QUESTION}(?:research|do\s+research|deep\s+dive|look\s+into|investigate)\s+.+"),

        # Shell / remote-host intent.
        ("shell", "ssh request", r"\bssh\s+(?:in)?to\b"),
        ("shell", "ssh target request", r"\bssh\s+\w+"),
        ("shell", "remote command request", r"\b(run|execute)\s+.{1,40}\bon\s+\w+"),
        ("shell", "assistant command execution request", r"\b(can|could|please|would)\s+you\s+(run|execute|exec)\b"),
        # Shell verbs only count in imperative position (start of message,
        # optionally after "please") or as a "can you ..." request. A bare
        # word match promoted informational questions ("What does the grep
        # command do?") and incidental uses ("My cat ate my homework").
        ("shell", "imperative shell command request", rf"{_PLEASE}(deploy|build|install|restart|reboot|kill|tail|grep|cat|ls|cd|cp|mv|rm)\b\s+\S+"),
        ("shell", "assistant shell command request", rf"{_ACTION_QUESTION}(deploy|build|install|restart|reboot|kill|tail|grep|cat|ls|cd|cp|mv|rm)\b\s+\S+"),
        ("shell", "system/file check request", r"\b(check|see)\s+(if|whether|what)\s+.{1,40}\b(running|process|service|port|file|exists?)\b"),
    )
)

_TOOL_INTENT_PATTERNS: tuple[Pattern[str], ...] = tuple(
    pattern for _, _, pattern in _ROUTING_PATTERNS
)


def classify_tool_intent(text: str) -> ToolIntent:
    """Classify whether a chat message should be promoted to agent mode."""
    if not text:
        return ToolIntent(False, reason="empty message")
    if _EXPLANATORY_PREFIX.search(text):
        return ToolIntent(False, reason="explanatory feature question")
    for category, reason, pattern in _ROUTING_PATTERNS:
        if pattern.search(text):
            return ToolIntent(True, category=category, reason=reason)
    return ToolIntent(False, reason="no tool-action pattern matched")


def message_needs_tools(text: str, patterns: Iterable[Pattern[str]] = _TOOL_INTENT_PATTERNS) -> bool:
    """Return True when a plain chat message should be promoted to agent mode."""
    if not text:
        return False
    if _EXPLANATORY_PREFIX.search(text):
        return False
    if patterns is _TOOL_INTENT_PATTERNS:
        return classify_tool_intent(text).needs_tools
    return any(pattern.search(text) for pattern in patterns)
