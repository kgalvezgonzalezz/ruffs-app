"""Companion bridge — /api/companion/*.

A thin, additive layer so a LAN client (e.g. a phone) can discover what a server
offers and pair to it, without duplicating any LLM logic.

Auth is enforced globally by AuthMiddleware (app.py), so reaching a handler here
means the caller is authenticated by either a cookie session or a Bearer `ody_`
API token. The read endpoints (ping/info/models) accept either; the pairing
endpoints are admin-cookie only.

Pairing CSRF posture: minting happens ONLY on POST. The session cookie is
SameSite=Lax (routes/auth_routes.py), which a browser does not send on a
cross-site POST, so an admin's cookie can't be used by a malicious page to mint
a token -- the same protection the existing POST /api/tokens relies on. Minting
on a GET would be unsafe (Lax cookies ride top-level GET navigations), so GET
/pair only renders a form.
"""

import html

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from core.middleware import require_admin
from src.auth_helpers import get_current_user

from companion import pairing as _pairing


def token_owner(request: Request) -> str | None:
    """The real owner to attribute a request to, for read-scoping.

    Cookie sessions resolve to the logged-in username via get_current_user.
    Bearer-token callers come through as the sandboxed pseudo-user "api"; their
    real owner is stamped on request.state.api_token_owner by the auth
    middleware. Returns None when no owner can be resolved.
    """
    if getattr(request.state, "api_token", False):
        return getattr(request.state, "api_token_owner", None)
    return get_current_user(request)


def owner_can_see(row_owner, owner) -> bool:
    """Owner-scope rule for read endpoints.

    A caller sees a row when it is their own, or when it is a legacy null-owner
    ("shared") row. A caller must NEVER see another owner's row. Mirrors the
    `owner_filter` rule used elsewhere, expressed as a pure predicate so it can
    be tested directly and used as a defensive in-Python check alongside the
    SQL filter.
    """
    return row_owner is None or row_owner == owner


def mint_pairing_token(owner: str, invalidate=None) -> tuple[str, str]:
    """Mint a pairing token AND invalidate the auth middleware's in-memory token
    cache, so the new token is accepted on the very next request without a server
    restart. Returns (token_id, raw_token); the raw token is shown once.

    `invalidate` is the app's request.app.state.invalidate_token_cache callable
    (passed in so this stays a pure, testable unit).
    """
    token_id, raw_token = _pairing.mint_token(owner)
    if callable(invalidate):
        invalidate()
    return token_id, raw_token


def setup_companion_routes() -> APIRouter:
    router = APIRouter(prefix="/api/companion", tags=["companion"])

    @router.get("/ping")
    def ping(request: Request):
        """Cheap, auth-validated health check. A 200 with ok=true confirms the
        host/port and credential are valid; middleware returns 401 otherwise."""
        from core.constants import APP_VERSION
        return {
            "ok": True,
            "name": "ruffs",
            "version": APP_VERSION,
            "auth": "token" if getattr(request.state, "api_token", False) else "session",
        }

    @router.get("/info")
    def info(request: Request):
        """Server identity + coarse capability flags. `owner` is the caller's own
        identity (the token's owner for bearer callers)."""
        from core.constants import APP_VERSION
        return {
            "name": "ruffs",
            "version": APP_VERSION,
            "owner": token_owner(request),
            "capabilities": {"chat": True, "streaming": True},
        }

    @router.get("/models")
    def models(request: Request):
        """LLM model endpoints the CALLER can use.

        The stock /api/models route scopes to get_current_user, which for a
        bearer token is the sandboxed pseudo-user "api" (owns nothing). Here we
        scope to the token's real owner instead, plus legacy null-owner shared
        rows -- the same rule as owner_filter. Read-only; never returns api_key
        material.
        """
        import json as _json

        from core.database import SessionLocal, ModelEndpoint
        from src.endpoint_resolver import build_chat_url

        owner = token_owner(request)
        out = []
        db = SessionLocal()
        try:
            q = db.query(ModelEndpoint).filter(
                ModelEndpoint.is_enabled == True,  # noqa: E712
                (ModelEndpoint.model_type == "llm") | (ModelEndpoint.model_type == None),  # noqa: E711
            )
            if owner:
                q = q.filter((ModelEndpoint.owner == owner) | (ModelEndpoint.owner == None))  # noqa: E711
            for ep in q.all():
                if not owner_can_see(ep.owner, owner):
                    continue
                try:
                    model_ids = _json.loads(ep.cached_models) if ep.cached_models else []
                except (ValueError, TypeError):
                    model_ids = []
                try:
                    hidden = set(_json.loads(ep.hidden_models)) if ep.hidden_models else set()
                except (ValueError, TypeError):
                    hidden = set()
                model_ids = [m for m in model_ids if m not in hidden]
                try:
                    chat_url = build_chat_url(ep.base_url)
                except Exception:
                    chat_url = ep.base_url
                out.append({
                    "endpoint_id": ep.id,
                    "name": ep.name,
                    "endpoint_url": chat_url,
                    "models": model_ids,
                    "supports_tools": ep.supports_tools,
                })
        finally:
            db.close()
        return {"endpoints": out}

    @router.get("/pair")
    def pair_page(request: Request):
        """Admin-only pairing page. Renders a form that POSTs to mint a code.

        A GET never mints a credential: SameSite=Lax session cookies ride
        top-level GET navigations, so minting on GET would be triggerable by a
        link or <img> (CSRF). The actual mint is the POST handler below.
        """
        require_admin(request)
        page = """<!doctype html>
<html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Pair a device</title>
<style>
  body{font-family:-apple-system,system-ui,sans-serif;max-width:520px;margin:48px auto;padding:0 20px;color:#e8e8e8;background:#16161a}
  .card{background:#1f1f25;border:1px solid #2c2c35;border-radius:14px;padding:28px;text-align:center}
  button{background:#7c9cff;color:#0e0e12;border:none;border-radius:10px;padding:12px 20px;font-size:15px;font-weight:600;cursor:pointer}
</style></head>
<body><div class="card">
  <h2>Pair a device</h2>
  <p>Generate a one-time pairing code (a chat-scoped API token) for a LAN client.</p>
  <form method="POST" action="/api/companion/pair">
    <button type="submit">Generate pairing code</button>
  </form>
  <p style="color:#8a8a96;font-size:12px;margin-top:18px">Admin only. Each code mints a new token, shown once. Manage or revoke under Settings &rarr; API tokens.</p>
</div></body></html>"""
        return HTMLResponse(page)

    @router.post("/pair")
    def pair_create(request: Request):
        """Mint a pairing code. Admin-cookie only; CSRF-safe because the
        SameSite=Lax session cookie is not sent on a cross-site POST (same
        protection as POST /api/tokens). Minting invalidates the token cache so
        the code works immediately, no restart. `?format=json` returns the
        payload for an in-app pairing screen."""
        require_admin(request)
        owner = get_current_user(request)
        invalidate = getattr(request.app.state, "invalidate_token_cache", None)
        token_id, raw_token = mint_pairing_token(owner, invalidate)

        hosts = _pairing.lan_ip_candidates()
        host = hosts[0] if hosts else "127.0.0.1"
        port = request.url.port or _pairing.default_port()
        payload = _pairing.pairing_payload(host, port, raw_token, hosts)
        qr = _pairing.pairing_qr_png_data_uri(payload)
        qr_ok = bool(qr and qr.startswith("data:image/png;base64,"))

        if (request.query_params.get("format") or "").lower() == "json":
            return {
                "host": host,
                "port": port,
                "token": raw_token,
                "token_id": token_id,
                "hosts": hosts,
                "payload": payload,
                "qr": qr if qr_ok else None,
            }

        import json as _json
        payload_json = _json.dumps(payload, separators=(",", ":"))
        # Only ever emit a known PNG data-URI into the src; every other value is
        # html.escaped.
        qr_block = (
            f'<img src="{html.escape(qr)}" alt="Pairing QR" width="260" height="260">'
            if qr_ok else "<p><em>QR rendering unavailable -- enter the details manually.</em></p>"
        )
        others = [h for h in hosts if h != host]
        hosts_block = (
            '<div class="row"><strong>Also:</strong> '
            + ", ".join(
                f"<code>{html.escape(h)}</code>" + (" (Tailscale)" if _pairing.is_tailscale_ip(h) else "")
                for h in others
            )
            + "</div>"
        ) if others else ""
        if _pairing.is_tailscale_ip(host):
            host_note = " (Tailscale: works at home and away)"
        else:
            host_note = ""
        page = f"""<!doctype html>
<html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Pairing code</title>
<style>
  body{{font-family:-apple-system,system-ui,sans-serif;max-width:520px;margin:40px auto;padding:0 20px;color:#e8e8e8;background:#16161a}}
  .card{{background:#1f1f25;border:1px solid #2c2c35;border-radius:14px;padding:24px;text-align:center}}
  code{{background:#0e0e12;padding:2px 6px;border-radius:6px;word-break:break-all}}
  .row{{text-align:left;margin:10px 0;font-size:14px;color:#bdbdc7}}
  .warn{{color:#e0a85e;font-size:13px;margin-top:18px}}
</style></head>
<body><div class="card">
  <h2>Pairing code</h2>
  {qr_block}
  <div class="row"><strong>Host:</strong> <code>{html.escape(host)}</code>{host_note}</div>
  {hosts_block}
  <div class="row"><strong>Port:</strong> <code>{html.escape(str(port))}</code></div>
  <div class="row"><strong>Token:</strong> <code>{html.escape(raw_token)}</code></div>
  <div class="row"><strong>Payload:</strong> <code>{html.escape(payload_json)}</code></div>
  <p class="warn">Shown once. This grants chat access to your RUFFS; revoke it
  in Settings &rarr; API tokens (id <code>{html.escape(token_id)}</code>). The
  device must be on your Tailscale network or the same Wi-Fi, and RUFFS must
  listen beyond this PC (APP_BIND=0.0.0.0).</p>
</div></body></html>"""
        return HTMLResponse(page)

    @router.post("/watch/session")
    def watch_session(request: Request):
        """RUFFS: el chat «Reloj» de la app de Wear OS (sus preguntas llegan a
        través del teléfono). Reutiliza el que ya existe o lo crea con el mismo
        modelo que tu chat más reciente."""
        from fastapi import HTTPException
        owner = token_owner(request)
        sid, model = watch_chat(owner)
        if not sid:
            raise HTTPException(400, "Elige un modelo en RUFFS (abre un chat y envía un mensaje) antes de usar el reloj.")
        return {"session_id": sid, "model": model}

    @router.get("/notifications")
    def notifications(request: Request, after: int = 0):
        """Para la app de Android con la app cerrada: avisos de tareas (sin
        consumirlos), recordatorios de las próximas 48 h (el teléfono programa
        una alarma para cada uno) y la palabra de activación."""
        owner = token_owner(request)
        if not owner:
            return {"seq": 0, "notifications": [], "reminders": []}
        from src.event_bus import get_task_scheduler
        sched = get_task_scheduler()
        seq, feed = sched.companion_notifications(owner=owner, after=max(int(after or 0), 0)) if sched else (0, [])
        try:
            from src.settings import load_settings
            s = load_settings() or {}
            wake = {"word": s.get("tts_wake_word") or "RUFFS", "enabled": bool(s.get("tts_wake_word_enabled"))}
        except Exception:
            wake = {"word": "RUFFS", "enabled": False}
        return {
            "seq": seq,
            "notifications": [
                {"seq": n["seq"], "title": n.get("task_name") or "RUFFS", "body": n.get("body") or "",
                 "status": n.get("status"), "task_id": n.get("task_id"), "timestamp": n.get("timestamp")}
                for n in feed if n.get("body") or n.get("status") != "success"
            ],
            "reminders": upcoming_reminders(owner),
            "wake_word": wake,
        }

    return router


def due_epoch_ms(due: str | None) -> int | None:
    """due_date de una nota → milisegundos. Sin zona horaria = hora local del
    PC (igual que la interpreta la página)."""
    if not due:
        return None
    from datetime import datetime
    try:
        dt = datetime.fromisoformat(str(due).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.astimezone()
    return int(dt.timestamp() * 1000)


def upcoming_reminders(owner: str, hours: int = 48) -> list[dict]:
    """Notas con fecha (recordatorios) de los últimos 5 min a las próximas `hours`."""
    import time
    from core.database import SessionLocal, Note
    now = int(time.time() * 1000)
    lo, hi = now - 5 * 60 * 1000, now + hours * 3600 * 1000
    out = []
    db = SessionLocal()
    try:
        rows = (db.query(Note)
                .filter(Note.due_date.isnot(None), Note.due_date != "", Note.archived.is_(False))
                .filter((Note.owner == owner) | (Note.owner.is_(None)))
                .all())
        for n in rows:
            if not owner_can_see(n.owner, owner):
                continue
            ms = due_epoch_ms(n.due_date)
            if ms is None or not (lo <= ms <= hi):
                continue
            body = (n.content or "").strip()
            if not body and n.items:
                try:
                    import json
                    body = ", ".join(i.get("text", "") for i in json.loads(n.items) if not i.get("done"))
                except Exception:
                    body = ""
            out.append({"id": n.id, "title": n.title or "Recordatorio", "body": body[:300], "due": ms,
                        "repeat": n.repeat or "none"})
    finally:
        db.close()
    return sorted(out, key=lambda r: r["due"])


WATCH_CHAT_NAME = "Reloj"


def watch_chat(owner: str | None) -> tuple[str | None, str | None]:
    """→ (session_id, modelo) del chat «Reloj» de `owner`; lo crea si no existe."""
    import uuid
    from src.ai_interaction import get_session_manager
    from core.database import SessionLocal, Session as DbSession
    sm = get_session_manager()
    if sm is None:
        return None, None
    mine = sm.get_sessions_for_user(owner)
    for sid, s in mine.items():
        if s.owner == owner and (s.name or "") == WATCH_CHAT_NAME and not s.archived and s.model:
            return sid, s.model
    # Mismo modelo que el chat más reciente (con modelo) de esta persona.
    db = SessionLocal()
    try:
        q = db.query(DbSession).filter(DbSession.archived == False, DbSession.model != "")  # noqa: E712
        q = q.filter(DbSession.owner == owner) if owner else q.filter(DbSession.owner.is_(None))
        tpl = next((r for r in q.order_by(DbSession.last_accessed.desc()).limit(25)
                    if (r.model or "").strip() and (r.endpoint_url or "").strip()), None)
        if tpl is None:
            return None, None
        tpl_id, url, model = tpl.id, tpl.endpoint_url, tpl.model
    finally:
        db.close()
    sid = str(uuid.uuid4())[:8]
    sess = sm.create_session(session_id=sid, name=WATCH_CHAT_NAME, endpoint_url=url, model=model, owner=owner)
    try:
        src = sm.sessions.get(tpl_id)
        if src is not None and getattr(src, "headers", None):
            sess.headers = dict(src.headers)
    except Exception:
        pass
    return sid, model
