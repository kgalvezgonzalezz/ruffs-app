"""Alertas de inversión: RUFFS revisa los precios y avisa (notificación o correo).

Las alertas las crea el agente con la herramienta ``manage_alerts`` del MCP
«Inversiones» y se guardan en ``data/inversiones/portfolio.db``. Aquí corre la
tarea interna «Alertas de inversión» (cada 15 min): si no hay alertas activas no
hace nada (ni siquiera consulta precios).

Canal de cada alerta: «ruffs» (notificación en RUFFS), «correo», «ambos» o «auto»
(= el elegido en Ajustes → Recordatorios → Avisos de inversión).
"""

from __future__ import annotations

import asyncio
import logging
from email.message import EmailMessage
from typing import Any, Optional

logger = logging.getLogger(__name__)

DEFAULT_CHANNEL = "ruffs"


def alerts_module():
    from mcp_servers.investment_advisor import alerts
    return alerts


def channel_setting(settings: Optional[dict] = None) -> str:
    if settings is None:
        from src.settings import load_settings
        settings = load_settings()
    c = str(settings.get("invest_alert_channel") or DEFAULT_CHANNEL).strip().lower()
    return c if c in ("ruffs", "correo", "ambos") else DEFAULT_CHANNEL


def resolve_channel(alert_channel: Optional[str], settings: Optional[dict] = None) -> str:
    c = (alert_channel or "auto").strip().lower()
    return channel_setting(settings) if c in ("", "auto") else c


def _notify_ruffs(owner: str, title: str, body: str) -> bool:
    from src.event_bus import get_task_scheduler
    sched = get_task_scheduler()
    if not sched:
        return False
    sched.add_notification(title, "success", None, owner=owner or None, body=body)
    return True


def send_email(owner: str, to_addr: Optional[str], subject: str, body: str,
               settings: Optional[dict] = None) -> str:
    """Envía con la cuenta de correo configurada en RUFFS. Devuelve la dirección de destino."""
    if settings is None:
        from src.settings import load_settings
        settings = load_settings()
    from routes.email_routes import _resolve_send_config
    from routes.email_helpers import _send_smtp_message
    try:
        cfg = _resolve_send_config(owner=owner or "")
    except ValueError:
        raise RuntimeError("no hay una cuenta de correo con envío (SMTP) configurada en RUFFS "
                           "(Ajustes → Integraciones → Correo)")
    to = (to_addr or settings.get("invest_alert_email") or settings.get("reminder_email_to")
          or cfg.get("from_address") or cfg.get("smtp_user") or "").strip()
    if not to:
        raise RuntimeError("no sé a qué correo enviar: escríbelo en Ajustes → Recordatorios → Avisos de inversión")
    from_addr = cfg.get("from_address") or cfg.get("smtp_user") or to
    msg = EmailMessage()
    msg["From"] = from_addr
    msg["To"] = to
    msg["Subject"] = subject
    msg["X-Odysseus-Origin"] = "odysseus-ui"
    msg["X-Odysseus-Kind"] = "investment-alert"
    msg.set_content(body + "\n\n—\nAviso automático de RUFFS (alertas de inversión). Es información, no una "
                    "recomendación de compra o venta. Puedes ver o borrar tus alertas en Ajustes → Recordatorios "
                    "o pidiéndoselo a RUFFS.")
    _send_smtp_message(cfg, from_addr, [to], msg.as_string(), timeout=30)
    return to


def deliver(owner: str, fired: list[dict[str, Any]], settings: Optional[dict] = None) -> list[str]:
    """Entrega cada alerta disparada por su canal. Devuelve una línea por alerta."""
    if settings is None:
        from src.settings import load_settings
        settings = load_settings()
    lines = []
    for f in fired:
        title = f.get("title") or "Alerta de inversión"
        body = f.get("message") or ""
        ch = resolve_channel(f.get("channel"), settings)
        done = []
        if ch in ("correo", "ambos"):
            try:
                to = send_email(owner, f.get("email"), f"RUFFS · {title}", body, settings)
                done.append(f"correo a {to}")
            except Exception as e:  # noqa: BLE001
                logger.warning("Alerta %s: el correo falló: %s", f.get("id"), e)
                # Que no se pierda: si el correo falla, al menos avisa en RUFFS.
                if ch == "correo" and _notify_ruffs(owner, title, f"{body}\n(No pude enviar el correo: {e}.)"):
                    done.append(f"notificación en RUFFS (el correo falló: {e})")
                elif ch == "ambos":
                    done.append(f"correo falló: {e}")
        if ch in ("ruffs", "ambos"):
            if _notify_ruffs(owner, title, body):
                done.append("notificación en RUFFS")
        lines.append(f"- {body} → {', '.join(done) or 'sin entregar'}")
    return lines


async def action_check_investment_alerts(owner: str, **kwargs) -> tuple[str, bool]:
    from src.builtin_actions import TaskNoop
    try:
        al = alerts_module()
        if al.active_count() == 0:
            raise TaskNoop("sin alertas de inversión activas")
        result = await asyncio.to_thread(al.check_alerts)
    except TaskNoop:
        raise
    except Exception as e:  # noqa: BLE001
        logger.exception("check_investment_alerts falló")
        return f"No pude revisar las alertas de inversión: {e}", False
    if not result["fired"]:
        raise TaskNoop(f"{result['checked']} alertas revisadas, ninguna se cumplió")
    lines = await asyncio.to_thread(deliver, owner, result["fired"])
    head = f"{len(result['fired'])} de {result['checked']} alertas de inversión se cumplieron:"
    if result["errors"]:
        lines.append("Sin precio: " + ", ".join(f"{t} ({e})" for t, e in result["errors"].items()))
    return "\n".join([head, *lines]), True


def send_test(owner: str, channel: Optional[str] = None, email: Optional[str] = None) -> dict[str, Any]:
    """Aviso de prueba por el canal de Ajustes (o el indicado)."""
    from src.settings import load_settings
    settings = dict(load_settings())
    if channel:
        settings["invest_alert_channel"] = channel
    if email is not None:
        settings["invest_alert_email"] = email
    fired = [{"id": "prueba", "title": "Alerta de inversión: prueba",
              "message": "Así te llegarán los avisos cuando una acción o fondo llegue al precio que definiste.",
              "channel": "auto"}]
    line = deliver(owner, fired, settings)[0]
    ok = "sin entregar" not in line and "falló" not in line
    return {"ok": ok, "channel": channel_setting(settings), "detail": line.split("→", 1)[-1].strip()}
