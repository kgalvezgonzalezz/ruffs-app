"""Alertas de inversión: módulo del MCP «Inversiones» + tarea de RUFFS que avisa."""

import asyncio
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from mcp_servers.investment_advisor import alerts as al  # noqa: E402
from mcp_servers.investment_advisor import server as S  # noqa: E402

PRICES = {}


def fake_quote(t):
    t = t.upper()
    if t not in PRICES:
        raise al.AlertError(f"No encontré el ticker {t} en Yahoo Finance.")
    price, prev, ccy = PRICES[t]
    return {"ticker": t, "price": price, "previous_close": prev, "currency": ccy, "name": None,
            "market_time": 1797022800, "timezone": "America/New_York"}


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("INVESTMENT_ADVISOR_DATA", str(tmp_path / "data"))
    monkeypatch.setattr(al, "get_quote", fake_quote)
    PRICES.clear()
    PRICES.update({"VOO": (600.0, 600.0, "USD"), "SQM-B.SN": (48800.0, 49210.0, "CLP")})
    yield


def _check():
    return al.check_alerts(quote_fn=fake_quote)


def test_baja_pct_fires_once_and_finishes():
    a = al.add_alert({"ticker": "voo", "tipo": "baja", "valor": "5"}, quote_fn=fake_quote)
    assert a["kind"] == "baja_pct" and a["ref_price"] == 600.0 and a["channel"] == "auto"
    assert "570" in a["description"]
    PRICES["VOO"] = (580.0, 600.0, "USD")
    assert _check()["fired"] == []
    PRICES["VOO"] = (569.0, 600.0, "USD")
    r = _check()
    assert len(r["fired"]) == 1
    assert "cayó 5,17 %" in r["fired"][0]["message"]
    assert al.list_alerts()[0]["status"] == "disparada"
    assert _check()["fired"] == []  # ya no está activa


def test_repeat_rearms_only_after_crossing_back():
    al.add_alert({"ticker": "VOO", "tipo": "precio_mayor", "valor": 610, "repetir": True, "canal": "correo"},
                 quote_fn=fake_quote)
    PRICES["VOO"] = (611.0, 600.0, "USD")
    assert len(_check()["fired"]) == 1
    assert _check()["fired"] == []          # sigue arriba: no repite
    PRICES["VOO"] = (605.0, 600.0, "USD")
    assert _check()["fired"] == []          # baja: se rearma
    PRICES["VOO"] = (612.0, 600.0, "USD")
    assert len(_check()["fired"]) == 1      # vuelve a cruzar: avisa
    assert al.list_alerts()[0]["trigger_count"] == 2


def test_already_met_price_alert_waits_for_cross():
    a = al.add_alert({"ticker": "VOO", "tipo": "precio_menor", "valor": 650}, quote_fn=fake_quote)
    assert "warning" in a
    assert _check()["fired"] == []
    PRICES["VOO"] = (660.0, 600.0, "USD")
    assert _check()["fired"] == []
    PRICES["VOO"] = (640.0, 600.0, "USD")
    assert len(_check()["fired"]) == 1


def test_daily_move_once_per_day_and_clp_format():
    al.add_alert({"ticker": "SQM-B.SN", "tipo": "movimiento_dia", "valor": 0.5, "repetir": True}, quote_fn=fake_quote)
    r = _check()
    assert len(r["fired"]) == 1
    msg = r["fired"][0]["message"]
    assert "cae 0,83 % hoy" in msg and "$ 48.800" in msg and "$ 49.210" in msg
    assert _check()["fired"] == []  # mismo día de mercado


def test_dry_run_changes_nothing_and_errors_are_reported():
    al.add_alert({"ticker": "VOO", "tipo": "sube_pct", "valor": 1}, quote_fn=fake_quote)
    PRICES["VOO"] = (700.0, 600.0, "USD")
    r = al.check_alerts(dry_run=True, quote_fn=fake_quote)
    assert len(r["fired"]) == 1
    assert al.list_alerts()[0]["status"] == "activa"
    del PRICES["VOO"]
    r = _check()
    assert r["fired"] == [] and "VOO" in r["errors"]


def test_validation():
    with pytest.raises(al.AlertError):
        al.add_alert({"ticker": "VOO", "tipo": "raro", "valor": 5}, quote_fn=fake_quote)
    with pytest.raises(al.AlertError):
        al.add_alert({"ticker": "VOO", "tipo": "baja_pct", "valor": 0}, quote_fn=fake_quote)
    with pytest.raises(al.AlertError):
        al.add_alert({"ticker": "VOO", "tipo": "baja_pct", "valor": 5, "canal": "whatsapp"}, quote_fn=fake_quote)
    with pytest.raises(al.AlertError):
        al.add_alert({"ticker": "NOEXISTE", "tipo": "baja_pct", "valor": 5}, quote_fn=fake_quote)


def test_mcp_tool_roundtrip():
    r = S.manage_alerts("add", {"ticker": "VOO", "tipo": "precio_menor", "valor": 500, "canal": "ambos"})
    assert r["ok"], r
    aid = r["alert"]["id"]
    assert S.manage_alerts("list")["alerts"][0]["channel"] == "ambos"
    assert S.manage_alerts("pause", {"id": aid})["ok"]
    assert al.list_alerts()[0]["status"] == "pausada"
    assert S.manage_alerts("resume", aid)["ok"]
    assert S.manage_alerts("check")["ok"]
    assert S.manage_alerts("delete", {"id": aid})["deleted"] == 1
    assert S.manage_alerts("borrar", {})["ok"] is False


# ─── RUFFS: entrega ──────────────────────────────────────────────────────────

class FakeSched:
    def __init__(self):
        self.notes = []

    def add_notification(self, task_name, status, task_id=None, owner=None, body=None):
        self.notes.append((task_name, owner, body))


@pytest.fixture
def ruffs(monkeypatch):
    from src import investment_alerts as ia
    sched = FakeSched()
    sent = []
    monkeypatch.setattr("src.event_bus.get_task_scheduler", lambda: sched)

    def fake_email(owner, to, subject, body, settings=None):
        if settings and settings.get("_smtp_broken"):
            raise RuntimeError("no hay una cuenta de correo con envío (SMTP) configurada en RUFFS")
        dest = to or (settings or {}).get("invest_alert_email") or "cuenta@ejemplo.cl"
        sent.append((dest, subject, body))
        return dest
    monkeypatch.setattr(ia, "send_email", fake_email)
    return ia, sched, sent


def test_channel_resolution(ruffs):
    ia, _s, _e = ruffs
    assert ia.resolve_channel("auto", {"invest_alert_channel": "correo"}) == "correo"
    assert ia.resolve_channel(None, {}) == "ruffs"
    assert ia.resolve_channel("ambos", {"invest_alert_channel": "correo"}) == "ambos"
    assert ia.channel_setting({"invest_alert_channel": "telegram"}) == "ruffs"


def test_deliver_by_channel_and_email_fallback(ruffs):
    ia, sched, sent = ruffs
    fired = [{"id": "1", "title": "Alerta de inversión: VOO", "message": "VOO cayó", "channel": "auto"},
             {"id": "2", "title": "Alerta de inversión: AAPL", "message": "AAPL subió", "channel": "correo",
              "email": "yo@ejemplo.cl"}]
    lines = ia.deliver("kevin", fired, {"invest_alert_channel": "ruffs"})
    assert sched.notes == [("Alerta de inversión: VOO", "kevin", "VOO cayó")]
    assert sent[0][0] == "yo@ejemplo.cl" and "AAPL subió" in sent[0][2]
    assert "notificación en RUFFS" in lines[0] and "correo a yo@ejemplo.cl" in lines[1]
    # Sin SMTP: el aviso por correo cae a una notificación de RUFFS.
    sched.notes.clear()
    lines = ia.deliver("kevin", [fired[1]], {"_smtp_broken": True})
    assert len(sched.notes) == 1 and "No pude enviar el correo" in sched.notes[0][2]
    assert "el correo falló" in lines[0]


def test_action_noop_without_alerts_and_fires(ruffs, monkeypatch):
    ia, sched, _sent = ruffs
    from src.builtin_actions import BUILTIN_ACTIONS, TaskNoop
    monkeypatch.setattr("src.settings.load_settings", lambda: {"invest_alert_channel": "ruffs"})
    with pytest.raises(TaskNoop):
        asyncio.run(BUILTIN_ACTIONS["check_investment_alerts"](owner="kevin"))
    al.add_alert({"ticker": "VOO", "tipo": "baja_pct", "valor": 2}, quote_fn=fake_quote)
    with pytest.raises(TaskNoop):
        asyncio.run(BUILTIN_ACTIONS["check_investment_alerts"](owner="kevin"))
    PRICES["VOO"] = (580.0, 600.0, "USD")
    text, ok = asyncio.run(BUILTIN_ACTIONS["check_investment_alerts"](owner="kevin"))
    assert ok and "1 de 1" in text
    assert sched.notes and sched.notes[0][0] == "Alerta de inversión: VOO"


def test_send_test_uses_requested_channel(ruffs, monkeypatch):
    ia, sched, sent = ruffs
    monkeypatch.setattr("src.settings.load_settings", lambda: {"invest_alert_channel": "ruffs"})
    r = ia.send_test("kevin", "correo", "otro@ejemplo.cl")
    assert r["ok"] and sent[-1][0] == "otro@ejemplo.cl" and not sched.notes
    r = ia.send_test("kevin")
    assert r["ok"] and len(sched.notes) == 1


def test_registered_in_ruffs():
    from src.task_scheduler import HOUSEKEEPING_DEFAULTS
    from src.builtin_actions import BUILTIN_ACTION_INFO
    from src.settings import DEFAULT_SETTINGS
    d = HOUSEKEEPING_DEFAULTS["check_investment_alerts"]
    assert d["cron_expression"] == "*/15 * * * *" and not d.get("ship_paused")
    assert "check_investment_alerts" in BUILTIN_ACTION_INFO
    assert DEFAULT_SETTINGS["invest_alert_channel"] == "ruffs"
    html = (ROOT / "static" / "index.html").read_text(encoding="utf-8")
    assert 'id="set-invest-alert-channel"' in html
    js = (ROOT / "static" / "js" / "settings.js").read_text(encoding="utf-8")
    assert "initInvestAlertSettings" in js and "/api/tasks/investment-alerts" in js


def test_tool_index_pulls_inversiones_for_alerts():
    from src import tool_index
    assert any(tool_index._mentions(a, "ponme una alerta de precio para bitcoin")
               for a in tool_index._SERVER_ALIASES["inversiones"])
