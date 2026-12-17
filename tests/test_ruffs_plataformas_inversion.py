"""RUFFS: conexión del MCP de inversiones con Fintual, Racional, trii y XTB (sin red)."""
import json
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from mcp_servers.investment_advisor import platforms as pf  # noqa: E402
from mcp_servers.investment_advisor import server as S  # noqa: E402


class R:
    def __init__(self, code=200, data=None, text=""):
        self.status_code, self._d, self.text = code, data, text

    def json(self):
        return self._d


def _navs(days, growth=1.0003, start=1000.0):
    end = date(2026, 12, 14)
    return {(end - timedelta(days=days - i)).isoformat(): str(round(start * growth ** i, 4)) for i in range(days + 1)}


FUNDS = {"managed_funds_data": [
    {"fund_name": "Risky Norris A", "commission": 1.19, "underlying_costs": 0.11, "net_asset_values": _navs(2000)},
    {"fund_name": "Risky Norris APV", "commission": 0.49, "underlying_costs": 0.11, "net_asset_values": _navs(2000)},
    {"fund_name": "Risky Chuck 107 A", "commission": 1.19, "underlying_costs": 0.2, "net_asset_values": _navs(90)},
]}


def _page(**offer):
    d = [{"@type": "FinancialProduct", "name": "Vanguard S&P 500 ETF (VOO)", "category": "ETF",
          "offers": {"price": 999.0, "priceCurrency": "USD", "availability": "https://schema.org/InStock", **offer}}]
    return f'<html><script type="application/ld+json">{json.dumps(d)}</script></html>'


@pytest.fixture(autouse=True)
def _net(monkeypatch, tmp_path):
    monkeypatch.setenv("INVESTMENT_ADVISOR_DATA", str(tmp_path))
    calls = []

    def get(url):
        calls.append(url)
        if "fintual" in url:
            return R(data=FUNDS)
        if url.endswith(("/voo", "/brk.b")):
            return R(text=_page())
        if url.endswith("/caido"):
            return R(code=503)
        return R(code=404)

    monkeypatch.setattr(pf, "_get", get)
    return calls


def test_fintual_metrics_and_names(_net):
    r = S.check_platform("Fintual", ["Risky Norris", "Risky Norris APV", "chuck", "no existe"])
    assert [a["name"] for a in r["assets"]] == ["Risky Norris A", "Risky Norris APV", "Risky Chuck 107 A"]
    n = r["assets"][0]
    assert n["nav_date"] == "2026-12-14" and n["currency"] == "CLP"
    assert n["return_1y_pct"] == pytest.approx((1.0003 ** 365 - 1) * 100, abs=0.02)
    assert n["return_5y_annual_pct"] == pytest.approx((1.0003 ** 365 - 1) * 100, abs=0.05)
    # Un fondo de 90 días no tiene rentabilidad de 1 año: no se inventa.
    assert r["assets"][2]["return_1y_pct"] is None
    assert r["errors"][0]["asset"] == "no existe"
    S.check_platform("fintual")
    assert len(_net) == 1, "debe usar la caché"


def test_fund_position_uses_todays_value():
    S.manage_portfolio("upsert", {"ticker": "Risky Norris", "quantity": 10, "avg_price": 1000,
                                  "platform": "Fintual", "currency": "CLP"})
    p = S._portfolio_view()["positions"][0]
    assert p["price_now"] == pytest.approx(1000 * 1.0003 ** 2000, rel=1e-4)
    assert p["price_source"] == "valor cuota del 2026-12-14"


def test_racional_availability_without_its_price():
    """Su web entrega a veces páginas de hace días: ese precio no se usa nunca."""
    r = S.check_platform("Racional", ["VOO", "BRK-B", "NADA", "SQM-B.SN", "CAIDO", "../x"])
    a = {x["ticker"]: x for x in r["assets"]}
    assert a["VOO"]["available"] and a["VOO"]["fee_pct"] == 0.99 and "price" not in a["VOO"]
    assert a["BRK-B"]["available"]
    assert a["NADA"]["available"] is False and a["SQM-B.SN"]["available"] is False
    # Un fallo de la web no significa «no disponible».
    assert {e["asset"] for e in r["errors"]} == {"CAIDO", "../X"}


def test_trii_and_xtb_do_not_claim_availability(_net):
    for p in ("trii", "XTB"):
        r = S.check_platform(p, ["VOO"])
        assert "SIN verificar" in r["assets"][0]["notes"]
    assert _net == [], "no se lee la web de trii ni la de XTB"
    # Sin la ficha publicada no se promete el MCP de trii: se lee con el navegador.
    t = S.check_platform("trii")
    assert "official_mcp" not in t and "web.trii.cl" in t["how_to_read_portfolio"]


def test_compare_and_unknown_platform():
    r = S.check_platform()
    assert len(r["platforms"]) == 4
    assert all(p["fees"] and p["fees_source"].startswith("https://") and p["fees_checked"] for p in r["platforms"])
    assert S.check_platform("Otra")["ok"] is False


def test_changed_format_is_explained(monkeypatch):
    monkeypatch.setattr(pf, "_get", lambda u: R(data={"otra": 1}))
    assert "cambió el formato" in S.check_platform("Fintual")["error"]
