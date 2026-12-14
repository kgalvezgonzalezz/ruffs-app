"""Alertas de precio para el portafolio y la lista de seguimiento.

Se guardan en el mismo SQLite (tabla ``alerts``). Este módulo solo evalúa:
quién avisa es RUFFS (tarea interna «Alertas de inversión», cada 15 min), con
una notificación en RUFFS y/o un correo, según el canal de cada alerta.

Tipos:
* ``precio_mayor``    el precio llega o supera ``valor``.
* ``precio_menor``    el precio llega o baja de ``valor``.
* ``baja_pct``        cae ``valor`` % desde el precio de referencia (el de cuando
                      se creó la alerta, salvo que se indique otro).
* ``sube_pct``        sube ``valor`` % desde el precio de referencia.
* ``movimiento_dia``  en el día se mueve ``valor`` % o más (hacia arriba o abajo)
                      respecto del cierre anterior.

Una alerta «de una vez» queda como ``disparada`` al avisar. Con ``repetir`` vuelve
a armarse cuando la condición deja de cumplirse (y ``movimiento_dia`` avisa como
mucho una vez por día de mercado).
"""

from __future__ import annotations

import json
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

try:
    from . import database as db
    from .models import money_decimals
except ImportError:  # pragma: no cover
    import database as db  # type: ignore
    from models import money_decimals  # type: ignore

QUOTE_TTL = 60
MAX_ALERTS = 100

_SCHEMA = """
CREATE TABLE IF NOT EXISTS alerts (
    id TEXT PRIMARY KEY, ticker TEXT NOT NULL, kind TEXT NOT NULL, value REAL NOT NULL,
    ref_price REAL, currency TEXT, channel TEXT NOT NULL DEFAULT 'auto', email TEXT,
    note TEXT, repeat INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'activa',
    armed INTEGER NOT NULL DEFAULT 1, created_at REAL NOT NULL, last_checked REAL,
    last_price REAL, last_error TEXT, triggered_at REAL, trigger_count INTEGER NOT NULL DEFAULT 0,
    last_fire_day TEXT);
"""

KINDS = ("precio_mayor", "precio_menor", "baja_pct", "sube_pct", "movimiento_dia")
_KIND_ALIASES = {
    "precio_mayor": "precio_mayor", "mayor": "precio_mayor", "sobre": "precio_mayor", "encima": "precio_mayor",
    "price_above": "precio_mayor", "above": "precio_mayor", "supera": "precio_mayor",
    "precio_menor": "precio_menor", "menor": "precio_menor", "bajo": "precio_menor", "debajo": "precio_menor",
    "price_below": "precio_menor", "below": "precio_menor",
    "baja_pct": "baja_pct", "baja": "baja_pct", "cae": "baja_pct", "caida": "baja_pct", "caída": "baja_pct",
    "drop_pct": "baja_pct", "drop": "baja_pct", "down_pct": "baja_pct",
    "sube_pct": "sube_pct", "sube": "sube_pct", "subida": "sube_pct", "rise_pct": "sube_pct", "up_pct": "sube_pct",
    "movimiento_dia": "movimiento_dia", "movimiento": "movimiento_dia", "dia": "movimiento_dia",
    "día": "movimiento_dia", "daily_move": "movimiento_dia", "daily_change": "movimiento_dia",
}
CHANNELS = ("auto", "ruffs", "correo", "ambos")
# «auto»: el canal que el usuario eligió en Ajustes de RUFFS (por defecto, notificación).
_CHANNEL_ALIASES = {"auto": "auto", "": "auto", "predeterminado": "auto", "default": "auto", "ruffs": "ruffs", "notificacion": "ruffs", "notificación": "ruffs", "app": "ruffs",
                    "notification": "ruffs", "correo": "correo", "email": "correo", "mail": "correo",
                    "ambos": "ambos", "both": "ambos", "todos": "ambos"}


class AlertError(ValueError):
    pass


def _run(fn):
    with db.connect() as con:
        con.executescript(_SCHEMA)
        return fn(con)


# ─── Cotización en vivo ──────────────────────────────────────────────────────

def get_quote(ticker: str) -> dict[str, Any]:
    """Precio actual y cierre anterior (API de gráficos de Yahoo, caché de 1 min)."""
    t = "".join(str(ticker or "").split()).upper()
    if not t:
        raise AlertError("Falta el ticker.")
    cached = db.cache_get(f"quote:{t}", QUOTE_TTL)
    if cached:
        return cached
    import httpx
    try:
        from .finance_engine import UA
    except ImportError:  # pragma: no cover
        from finance_engine import UA  # type: ignore
    r = httpx.get(f"https://query1.finance.yahoo.com/v8/finance/chart/{t}",
                  params={"range": "1d", "interval": "1d"}, headers={"User-Agent": UA}, timeout=15)
    if r.status_code == 404:
        raise AlertError(f"No encontré el ticker {t} en Yahoo Finance.")
    r.raise_for_status()
    res = ((r.json().get("chart") or {}).get("result") or [None])[0]
    meta = (res or {}).get("meta") or {}
    price = meta.get("regularMarketPrice")
    if price is None:
        raise AlertError(f"Yahoo no entregó precio para {t}.")
    q = {
        "ticker": t,
        "price": float(price),
        "previous_close": float(meta["chartPreviousClose"]) if meta.get("chartPreviousClose") else None,
        "currency": (meta.get("currency") or "").upper() or None,
        "name": meta.get("longName") or meta.get("shortName"),
        "market_time": meta.get("regularMarketTime"),
        "timezone": meta.get("exchangeTimezoneName"),
    }
    db.cache_put(f"quote:{t}", q)
    return q


# ─── Formato ─────────────────────────────────────────────────────────────────

_SYMBOLS = {"USD": "US$", "CLP": "$", "EUR": "€", "GBP": "£", "MXN": "MX$", "BRL": "R$", "ARS": "AR$",
            "PEN": "S/", "COP": "COL$", "UF": "UF"}


def fmt_money(x: Optional[float], ccy: Optional[str]) -> str:
    if x is None:
        return "—"
    ccy = (ccy or "").upper()
    nd = money_decimals(ccy) if ccy else 2
    if ccy not in ("CLP", "COP") and abs(x) < 1:
        nd = 4
    s = f"{x:,.{nd}f}".replace(",", "_").replace(".", ",").replace("_", ".")
    sym = _SYMBOLS.get(ccy)
    return f"{sym} {s}" if sym else (f"{s} {ccy}" if ccy else s)


def _pct(x: float) -> str:
    return f"{x:g}".replace(".", ",") + " %"


def target_price(a: dict[str, Any]) -> Optional[float]:
    k, v, ref = a["kind"], a["value"], a.get("ref_price")
    if k in ("precio_mayor", "precio_menor"):
        return v
    if ref and k == "baja_pct":
        return ref * (1 - v / 100)
    if ref and k == "sube_pct":
        return ref * (1 + v / 100)
    return None


def describe(a: dict[str, Any]) -> str:
    t, k, v, ccy = a["ticker"], a["kind"], a["value"], a.get("currency")
    if k == "precio_mayor":
        return f"{t} llega a {fmt_money(v, ccy)} o más"
    if k == "precio_menor":
        return f"{t} baja a {fmt_money(v, ccy)} o menos"
    if k == "baja_pct":
        return (f"{t} cae {_pct(v)} desde {fmt_money(a.get('ref_price'), ccy)} "
                f"(a {fmt_money(target_price(a), ccy)})")
    if k == "sube_pct":
        return (f"{t} sube {_pct(v)} desde {fmt_money(a.get('ref_price'), ccy)} "
                f"(a {fmt_money(target_price(a), ccy)})")
    return f"{t} se mueve {_pct(v)} o más en el día"


# ─── Evaluación ──────────────────────────────────────────────────────────────

def _day_change_pct(q: dict[str, Any]) -> Optional[float]:
    pc = q.get("previous_close")
    return (q["price"] / pc - 1) * 100 if pc else None


def condition_met(a: dict[str, Any], q: dict[str, Any]) -> bool:
    p, k, v = q["price"], a["kind"], a["value"]
    if k == "precio_mayor":
        return p >= v
    if k == "precio_menor":
        return p <= v
    if k in ("baja_pct", "sube_pct"):
        tp = target_price(a)
        if tp is None:
            return False
        return p <= tp if k == "baja_pct" else p >= tp
    if k == "movimiento_dia":
        ch = _day_change_pct(q)
        return ch is not None and abs(ch) >= v
    return False


def _market_day(q: dict[str, Any]) -> str:
    ts = q.get("market_time")
    if not ts:
        return datetime.now(timezone.utc).strftime("%Y-%m-%d")
    try:
        from zoneinfo import ZoneInfo
        return datetime.fromtimestamp(ts, ZoneInfo(q.get("timezone") or "UTC")).strftime("%Y-%m-%d")
    except Exception:
        return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d")


def message_for(a: dict[str, Any], q: dict[str, Any]) -> str:
    ccy = a.get("currency") or q.get("currency")
    p = q["price"]
    k = a["kind"]
    name = f" ({q['name']})" if q.get("name") else ""
    if k == "precio_mayor":
        head = f"{a['ticker']}{name} subió a {fmt_money(p, ccy)}: llegó a tu precio de {fmt_money(a['value'], ccy)}."
    elif k == "precio_menor":
        head = f"{a['ticker']}{name} bajó a {fmt_money(p, ccy)}: llegó a tu precio de {fmt_money(a['value'], ccy)}."
    elif k in ("baja_pct", "sube_pct"):
        ref = a.get("ref_price")
        ch = (p / ref - 1) * 100 if ref else 0
        verbo = "cayó" if k == "baja_pct" else "subió"
        head = (f"{a['ticker']}{name} {verbo} {_pct(round(abs(ch), 2))} desde {fmt_money(ref, ccy)}: "
                f"ahora está en {fmt_money(p, ccy)}.")
    else:
        ch = _day_change_pct(q) or 0
        verbo = "sube" if ch >= 0 else "cae"
        head = (f"{a['ticker']}{name} {verbo} {_pct(round(abs(ch), 2))} hoy: está en {fmt_money(p, ccy)} "
                f"(cierre anterior {fmt_money(q.get('previous_close'), ccy)}).")
    if a.get("note"):
        head += f" Nota: {a['note']}"
    return head


# ─── CRUD ────────────────────────────────────────────────────────────────────

def _row(r) -> dict[str, Any]:
    d = dict(r)
    d["repeat"] = bool(d.get("repeat"))
    d["armed"] = bool(d.get("armed"))
    d["description"] = describe(d)
    return d


def list_alerts(status: Optional[str] = None) -> list[dict[str, Any]]:
    def q(con):
        if status:
            return con.execute("SELECT * FROM alerts WHERE status = ? ORDER BY created_at", (status,)).fetchall()
        return con.execute("SELECT * FROM alerts ORDER BY status, created_at").fetchall()
    return [_row(r) for r in _run(q)]


def active_count() -> int:
    return _run(lambda con: con.execute("SELECT COUNT(*) FROM alerts WHERE status = 'activa'").fetchone()[0])


def normalize_kind(v: Any) -> str:
    k = str(v or "").strip().lower().replace(" ", "_").replace("-", "_")
    if k in _KIND_ALIASES:
        return _KIND_ALIASES[k]
    raise AlertError(f"Tipo de alerta no válido: {v!r}. Usa uno de: {', '.join(KINDS)}.")


def normalize_channel(v: Any) -> str:
    c = str(v or "").strip().lower()
    if c in _CHANNEL_ALIASES:
        return _CHANNEL_ALIASES[c]
    raise AlertError(f"Canal no válido: {v!r}. Usa ruffs, correo, ambos o auto (el de Ajustes).")


def _num(v: Any, field: str) -> float:
    try:
        from .models import parse_number
    except ImportError:  # pragma: no cover
        from models import parse_number  # type: ignore
    n = parse_number(v)
    if n is None or n <= 0:
        raise AlertError(f"«{field}» debe ser un número mayor que 0.")
    return float(n)


def add_alert(data: dict[str, Any], quote_fn=None) -> dict[str, Any]:
    data = data or {}
    quote_fn = quote_fn or get_quote
    ticker = "".join(str(data.get("ticker") or data.get("simbolo") or "").split()).upper()
    if not ticker:
        raise AlertError("Falta el ticker (por ejemplo VOO, AAPL, SQM-B.SN o BTC-USD).")
    kind = normalize_kind(data.get("tipo") or data.get("kind") or data.get("type"))
    value = _num(data.get("valor", data.get("value")), "valor")
    if kind in ("baja_pct", "movimiento_dia") and value >= 100:
        raise AlertError("El porcentaje debe ser menor que 100.")
    channel = normalize_channel(data.get("canal") or data.get("channel"))
    email = (str(data.get("correo") or data.get("email") or "").strip() or None)
    if email and ("@" not in email or " " in email):
        raise AlertError("El correo no parece válido.")
    q = quote_fn(ticker)
    ref = data.get("precio_referencia", data.get("ref_price"))
    ref_price = _num(ref, "precio_referencia") if ref not in (None, "") else q["price"]
    if active_count() >= MAX_ALERTS:
        raise AlertError(f"Ya tienes {MAX_ALERTS} alertas activas: borra alguna primero.")
    a = {
        "id": uuid.uuid4().hex[:8], "ticker": ticker, "kind": kind, "value": value, "ref_price": ref_price,
        "currency": q.get("currency"), "channel": channel, "email": email,
        "note": (str(data.get("nota") or data.get("note") or "").strip()[:200] or None),
        "repeat": 1 if str(data.get("repetir", data.get("repeat", False))).strip().lower() in
        ("1", "true", "si", "sí", "yes") else 0,
        "status": "activa", "armed": 1, "created_at": time.time(), "last_price": q["price"],
    }
    already = condition_met(a, q)
    if already and kind in ("precio_mayor", "precio_menor"):
        # Si ya se cumple al crearla, espera a que deje de cumplirse para no avisar en falso.
        a["armed"] = 0

    def ins(con):
        con.execute(
            "INSERT INTO alerts (id, ticker, kind, value, ref_price, currency, channel, email, note, repeat, status, "
            "armed, created_at, last_price) VALUES (:id,:ticker,:kind,:value,:ref_price,:currency,:channel,:email,"
            ":note,:repeat,:status,:armed,:created_at,:last_price)", a)
    _run(ins)
    out = _row(a)
    out["price_now"] = q["price"]
    if already and kind in ("precio_mayor", "precio_menor"):
        out["warning"] = (f"Ojo: {ticker} ya está en {fmt_money(q['price'], q.get('currency'))}, así que la "
                          "condición ya se cumple. La alerta avisará cuando el precio vuelva a cruzar ese valor.")
    return out


def delete_alert(alert_id: Optional[str] = None, ticker: Optional[str] = None) -> int:
    if not alert_id and not ticker:
        raise AlertError("Indica el id de la alerta (o un ticker para borrar todas las de ese ticker).")

    def d(con):
        if alert_id:
            return con.execute("DELETE FROM alerts WHERE id = ?", (str(alert_id).strip(),)).rowcount
        t = "".join(str(ticker).split()).upper()
        return con.execute("DELETE FROM alerts WHERE ticker = ?", (t,)).rowcount
    return _run(d)


def set_status(alert_id: str, status: str) -> int:
    if status not in ("activa", "pausada"):
        raise AlertError("Estado no válido.")

    def u(con):
        return con.execute("UPDATE alerts SET status = ?, armed = 1 WHERE id = ?",
                           (status, str(alert_id or "").strip())).rowcount
    n = _run(u)
    if not n:
        raise AlertError(f"No existe la alerta {alert_id!r}.")
    return n


def check_alerts(dry_run: bool = False, quote_fn=None) -> dict[str, Any]:
    """Evalúa las alertas activas. Devuelve las que se dispararon (con su mensaje).

    Con ``dry_run`` no cambia nada (para mostrar al usuario cómo van)."""
    quote_fn = quote_fn or get_quote
    active = list_alerts("activa")
    fired, status, errors = [], [], {}
    quotes: dict[str, dict] = {}
    for t in sorted({a["ticker"] for a in active}):
        try:
            quotes[t] = quote_fn(t)
        except Exception as e:  # noqa: BLE001
            errors[t] = str(e) or type(e).__name__
    now = time.time()
    updates = []
    for a in active:
        q = quotes.get(a["ticker"])
        if not q:
            updates.append(("err", a["id"], errors.get(a["ticker"])))
            status.append({**a, "error": errors.get(a["ticker"])})
            continue
        met = condition_met(a, q)
        will_fire = False
        new_armed = a["armed"]
        if a["kind"] == "movimiento_dia":
            day = _market_day(q)
            will_fire = met and a.get("last_fire_day") != day
        else:
            if met and a["armed"]:
                will_fire = True
            elif not met and not a["armed"]:
                new_armed = True  # volvió a cruzar: se rearma
        status.append({**a, "price_now": q["price"], "condition_met": met,
                       "day_change_pct": round(_day_change_pct(q), 2) if _day_change_pct(q) is not None else None})
        if will_fire:
            fired.append({**a, "price_now": q["price"], "message": message_for(a, q),
                          "title": f"Alerta de inversión: {a['ticker']}"})
        updates.append(("ok", a, q, will_fire, new_armed))
    if not dry_run and updates:
        def apply(con):
            for u in updates:
                if u[0] == "err":
                    con.execute("UPDATE alerts SET last_checked = ?, last_error = ? WHERE id = ?", (now, u[2], u[1]))
                    continue
                _, a, q, will_fire, new_armed = u
                if will_fire:
                    done = not a["repeat"]
                    con.execute(
                        "UPDATE alerts SET last_checked = ?, last_price = ?, last_error = NULL, triggered_at = ?, "
                        "trigger_count = trigger_count + 1, status = ?, armed = 0, last_fire_day = ? WHERE id = ?",
                        (now, q["price"], now, "disparada" if done else "activa", _market_day(q), a["id"]))
                else:
                    con.execute("UPDATE alerts SET last_checked = ?, last_price = ?, last_error = NULL, armed = ? "
                                "WHERE id = ?", (now, q["price"], 1 if new_armed else 0, a["id"]))
        _run(apply)
    return {"checked": len(active), "fired": fired, "status": status, "errors": errors}


def to_json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, default=str)
