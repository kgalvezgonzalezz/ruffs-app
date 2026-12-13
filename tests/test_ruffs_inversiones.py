"""RUFFS: MCP de inversiones (mcp_servers/investment_advisor) — sin red: los
datos de mercado y el tipo de cambio se simulan."""

import json
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from mcp_servers.investment_advisor import database as db  # noqa: E402
from mcp_servers.investment_advisor import finance_engine as fe  # noqa: E402
from mcp_servers.investment_advisor import report_builder as rb  # noqa: E402
from mcp_servers.investment_advisor import server as S  # noqa: E402
from mcp_servers.investment_advisor.models import ScrapedAsset, parse_number  # noqa: E402

# ticker → (precio final, volatilidad diaria, tendencia diaria, moneda, beta)
FAKE = {
    "VOO": (600.0, 0.011, 0.0006, "USD", 1.0),
    "QQQ": (500.0, 0.015, 0.0008, "USD", 1.2),
    "TSLA": (250.0, 0.040, 0.0010, "USD", 2.1),
    "SQM-B.SN": (50000.0, 0.020, -0.0005, "CLP", 1.1),
    "BND": (72.0, 0.003, 0.0001, "USD", 0.1),
}


def _series(t):
    price, vol, drift, _c, _b = FAKE[t]
    rng = np.random.default_rng(abs(hash(t)) % 2**32)
    r = rng.normal(drift, vol, 520)
    close = np.exp(np.cumsum(r))
    close = close / close[-1] * price
    idx = pd.bdate_range(end=pd.Timestamp("2026-12-11"), periods=520)
    df = pd.DataFrame({"Open": close * (1 - vol / 3), "High": close * (1 + vol / 2), "Low": close * (1 - vol / 2),
                       "Close": close, "Volume": rng.integers(1e5, 1e6, 520).astype(float)}, index=idx)
    return df


@pytest.fixture(autouse=True)
def fake_market(tmp_path, monkeypatch):
    monkeypatch.setenv("INVESTMENT_ADVISOR_DATA", str(tmp_path / "data"))
    monkeypatch.setattr(fe, "fetch_history", lambda tickers, period="3mo": {t: _series(t) for t in tickers if t in FAKE})
    monkeypatch.setattr(fe, "fetch_infos", lambda tickers: {t: {"currency": FAKE[t][3], "beta": FAKE[t][4],
                                                                "longName": f"{t} Inc.", "trailingPE": 20.0,
                                                                "dividendRate": 3.0} for t in tickers if t in FAKE})
    rates = {("CLP", "USD"): 0.001, ("USD", "CLP"): 1000.0}

    def fx(base="USD", target="CLP"):
        b, t = base.upper(), target.upper()
        r = 1.0 if b == t else rates[(b, t)]
        return {"base": b, "target": t, "rate": r, "inverse": 1 / r, "source": "test"}
    monkeypatch.setattr(fe, "get_fx_rate", fx)
    yield


# ─── Normalización de lo leído en la web ─────────────────────────────────────

@pytest.mark.parametrize("raw,expected", [
    ("US$ 1.234,56", 1234.56), ("12.300", 12300.0), ("1.234.567", 1234567.0), ("1,5 %", 1.5),
    ("0.25%", 0.25), ("1,234.56", 1234.56), ("$ 2.145,37", 2145.37), (42, 42.0), ("-3,2%", -3.2),
    ("n/a", None), ("", None), (None, None),
])
def test_parse_number(raw, expected):
    assert parse_number(raw) == expected


def test_scraped_asset_validation():
    a = ScrapedAsset.model_validate({"ticker": " voo ", "fee_pct": "0,5 %", "fractional": "sí", "currency": "US$"})
    assert (a.symbol, a.fee_pct, a.fractional, a.currency) == ("VOO", 0.5, True, "USD")
    f = ScrapedAsset.model_validate({"name": "Risky Norris", "asset_type": "Fondo Mutuo", "price": "$ 2.145,37"})
    assert f.asset_type == "fondo_mutuo" and f.price == 2145.37 and f.key == "risky norris"
    with pytest.raises(Exception):
        ScrapedAsset.model_validate({"price": 10})          # sin ticker ni nombre
    with pytest.raises(Exception):
        ScrapedAsset.model_validate({"name": "x", "price": "-5"})


# ─── Indicadores ─────────────────────────────────────────────────────────────

def test_indicators():
    up = pd.Series(np.linspace(100, 200, 60))
    assert fe.rsi(up) == 100.0
    df = _series("VOO")
    a = fe.atr(df)
    assert a and 0 < a < df["Close"].iloc[-1] * 0.1
    assert 0.05 < fe.annual_vol(df["Close"]) < 0.4
    assert fe.max_drawdown(pd.Series([100, 120, 60, 90])) == pytest.approx(-0.5)


def test_get_market_data_and_invalid_ticker():
    r = S.get_market_data(["voo", "NOPE1"], "3mo")
    assert r["ok"] and r["found"] == 1 and r["not_found"] == ["NOPE1"]
    m = r["results"][0]
    assert m["price"] == pytest.approx(600.0) and m["currency"] == "USD"
    assert m["dividend_yield_pct"] == 0.5 and m["pe_ratio"] == 20.0
    for k in ("sma_20", "sma_50", "rsi_14", "atr_14", "high_52w", "low_52w", "volatility_annual_pct"):
        assert m[k] is not None, k
    assert "Revisa el símbolo" in r["results"][1]["error"]
    assert S.get_market_data([], "3mo")["ok"] is False
    assert S.get_market_data(["VOO"], "7mo")["ok"] is False      # periodo no válido, sin romper


# ─── Plan de compra ──────────────────────────────────────────────────────────

def test_waterfill_caps_and_redistributes():
    alloc, left = fe.waterfill({"a": 10, "b": 1, "c": 1}, {"a": 30, "b": 100, "c": 100}, 100)
    assert alloc["a"] == pytest.approx(30) and alloc["b"] == pytest.approx(35) and left == pytest.approx(0)
    alloc, left = fe.waterfill({"a": 1, "b": 1}, {"a": 20, "b": 20}, 100)
    assert left == pytest.approx(60)


@pytest.mark.parametrize("profile", ["conservador", "moderado", "agresivo"])
@pytest.mark.parametrize("fractional", [True, False])
def test_plan_never_exceeds_budget(profile, fractional):
    r = S.calculate_allocation_plan(1_000_000, "CLP", profile, ["VOO", "QQQ", "SQM-B.SN", "BND", "TSLA"], fractional)
    assert r["ok"], r
    spent = sum(l["amount_local"] for l in r["lines"])
    assert spent == pytest.approx(r["total_invested_local"]) and spent <= 1_000_000
    assert r["cash_left_local"] == pytest.approx(1_000_000 - spent)
    for l in r["lines"]:
        assert l["amount_local"] == int(l["amount_local"])          # CLP sin decimales
        if not fractional:
            assert float(l["units"]).is_integer()
        assert l["stop_loss"] < l["price"] < l["take_profit"]
    if fractional:
        assert r["cash_left_local"] < 50
    if profile == "conservador":
        assert any(e["asset"] == "TSLA" and "Volatilidad" in e["reason"] for e in r["excluded"])
    assert db.get_plan(r["plan_id"])


def test_profiles_weight_risk_differently():
    cons = S.calculate_allocation_plan(1_000_000, "CLP", "conservador", ["VOO", "QQQ", "BND"])
    agr = S.calculate_allocation_plan(1_000_000, "CLP", "agresivo", ["VOO", "QQQ", "BND"])
    w = lambda r, a: next(l["weight_pct"] for l in r["lines"] if l["asset"] == a)  # noqa: E731
    assert w(cons, "BND") > w(agr, "BND")        # el conservador prefiere lo estable
    assert w(cons, "BND") <= 30.01 + 1e-6 or len(cons["lines"]) < 4


def test_existing_portfolio_prevents_concentration():
    S.manage_portfolio("upsert", {"ticker": "VOO", "quantity": 2, "avg_price": 500, "currency": "USD"})
    r = S.calculate_allocation_plan(1_000_000, "CLP", "moderado", ["VOO", "QQQ", "SQM-B.SN", "BND"])
    # 2 VOO = 1.200.000 CLP: ya pasa del 35 % de 2,2 M → no se compra más
    assert all(l["asset"] != "VOO" for l in r["lines"])
    assert any(e["asset"] == "VOO" and "Ya tienes" in e["reason"] for e in r["excluded"])
    assert all(l["portfolio_weight_pct"] <= 35.01 for l in r["lines"])


def test_scraped_fund_fees_and_availability():
    S.ingest_web_scraped_assets("Fintual", json.dumps([
        {"name": "Risky Norris", "asset_type": "fondo mutuo", "price": "$ 2.145,37", "currency": "CLP",
         "volatility_pct": "14"}]))
    S.ingest_web_scraped_assets("Racional", [{"ticker": "QQQ", "fee_pct": "1 %", "fixed": 0},
                                             {"ticker": "TSLA", "available": "no"}])
    r = S.calculate_allocation_plan(500_000, "CLP", "moderado", ["QQQ", "TSLA", "fintual:Risky Norris"],
                                    True, "Racional")
    assert r["ok"]
    names = {l["asset"]: l for l in r["lines"]}
    assert "Risky Norris" in names and names["Risky Norris"]["platform"] == "Fintual"
    assert names["QQQ"]["fees_local"] > 0 and r["total_fees_local"] > 0
    assert any(e["asset"] == "TSLA" and "disponible" in e["reason"] for e in r["excluded"])
    assert r["total_invested_local"] <= 500_000


def test_whole_units_warns_when_unaffordable():
    r = S.calculate_allocation_plan(300_000, "CLP", "moderado", ["VOO", "QQQ", "BND"], False)
    assert r["ok"]
    assert any("no alcanza para 1 unidad" in w for w in r["warnings"])


def test_bad_inputs_do_not_crash():
    assert S.calculate_allocation_plan(-5, "CLP", "moderado", ["VOO"])["ok"] is False
    assert "Perfil" in S.calculate_allocation_plan(1000, "CLP", "yolo", ["VOO"])["error"]
    assert S.calculate_allocation_plan(1000, "XX", "moderado", ["VOO"])["ok"] is False
    assert S.manage_portfolio("explode")["ok"] is False
    assert S.manage_portfolio("upsert", {"ticker": "VOO"})["ok"] is False
    assert S.ingest_web_scraped_assets("", "[]")["ok"] is False
    assert S.ingest_web_scraped_assets("X", "no es json")["ok"] is False


def test_portfolio_crud():
    assert S.manage_portfolio("upsert", [{"ticker": "voo", "cantidad": "2", "precio_promedio": "US$ 550,00",
                                          "plataforma": "Racional", "moneda": "usd"}])["ok"]
    g = S.manage_portfolio("get")
    p = g["positions"][0]
    assert p["ticker"] == "VOO" and p["avg_price"] == 550.0 and p["price_now"] == pytest.approx(600.0)
    assert p["gain_pct"] == pytest.approx(9.09, abs=0.01)
    assert S.manage_portfolio("delete", {"ticker": "VOO", "platform": "Racional"})["deleted"] == 1


def test_report_and_review(tmp_path):
    r = S.calculate_allocation_plan(1_000_000, "CLP", "moderado", ["VOO", "QQQ", "SQM-B.SN"])
    rep = S.generate_investment_report("Plan de prueba", "Ahorro a 5 años", r["plan_id"],
                                       {"VOO": "ETF amplio del S&P 500."}, "markdown")
    assert rep["ok"] and Path(rep["path"]).is_file()
    md = rep["content"]
    for section in ("## Resumen ejecutivo", "## Tabla de asignación", "## Tesis de inversión por activo",
                    "## Advertencias de riesgo", "## Paso a paso para comprar", "ETF amplio del S&P 500.",
                    "no es asesoría financiera"):
        assert section in md, section
    html = S.generate_investment_report("Plan", "x", json.dumps(r), None, "html")
    assert html["ok"] and html["path"].endswith(".html") and "<table>" in Path(html["path"]).read_text("utf-8")
    assert S.generate_investment_report("x", "y", "{malo", None)["ok"] is False
    rv = S.review_recommendations(3)
    assert rv["ok"] and rv["plans"][0]["plan_id"] in (r["plan_id"],) or rv["plans"]


def test_stdout_is_protected():
    """Nada de prints a stdout durante yfinance (rompería el protocolo stdio)."""
    import io
    import contextlib
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        with fe._quiet():
            print("ruido de una librería")
    assert buf.getvalue() == ""


# ─── Integración en RUFFS ────────────────────────────────────────────────────

def test_integrated_in_ruffs():
    catalog = pytest.importorskip("src.mcp_catalog").catalog
    e = next(x for x in catalog() if x["key"] == "inversiones")
    assert e["command"] == "{ruffs_python}"
    assert e["args"] == ["{ruffs_dir}/mcp_servers/investment_advisor/server.py"]
    from src.tool_index import _SERVER_ALIASES
    assert "inversiones" in _SERVER_ALIASES and "fintual" in _SERVER_ALIASES["playwright"]
    skill = (ROOT / "skills_builtin" / "finance" / "investment-advisor" / "SKILL.md").read_text("utf-8")
    assert "name: investment-advisor" in skill and "never type passwords" in skill
    req = (ROOT / "requirements.txt").read_text("utf-8")
    assert "yfinance" in req
    base = ROOT / "mcp_servers" / "investment_advisor"
    for f in ("server.py", "models.py", "finance_engine.py", "database.py", "report_builder.py",
              "requirements.txt", "AGENT_WORKFLOW.md", "README.md"):
        assert (base / f).is_file(), f
    assert '"investment-advisor-mcp"' in (base / "README.md").read_text("utf-8")


def test_builtin_investment_skill_is_relevant(tmp_path):
    from services.memory.skills import SkillsManager
    sm = SkillsManager(str(tmp_path))
    sk = sm.load(owner="ana")
    rel = lambda q: [x["name"] for x in sm.get_relevant_skills(q, skills=sk, threshold=0.25, max_items=3, min_confidence=0.6)]  # noqa: E731
    assert "investment-advisor" in rel("tengo un millón de pesos, ¿en qué acciones o ETF invierto?")
    assert "investment-advisor" not in rel("genera una imagen de un perro astronauta")
