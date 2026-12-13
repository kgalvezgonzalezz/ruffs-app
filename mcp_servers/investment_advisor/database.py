"""Persistencia local en SQLite (portfolio.db).

Tablas:
* positions       — tu portafolio actual (ticker + plataforma).
* scraped_assets  — lo que el agente leyó en la web de cada plataforma
                    (vía playwright-mcp); se considera vigente 24 h.
* market_cache    — precios y tipos de cambio recientes (evita repetir
                    consultas a Yahoo en minutos y los bloqueos por exceso).
* plans           — cada plan de compra calculado (historial de recomendaciones).
* reports         — reportes generados.
"""

from __future__ import annotations

import json
import os
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator, Optional

_HERE = Path(__file__).resolve().parent


def data_dir() -> Path:
    """Dentro de RUFFS: <RUFFS>/data/inversiones. Suelto: ./data junto al servidor.
    Se puede cambiar con INVESTMENT_ADVISOR_DATA."""
    env = os.environ.get("INVESTMENT_ADVISOR_DATA")
    if env:
        d = Path(env)
    else:
        ruffs = _HERE.parent.parent
        d = ruffs / "data" / "inversiones" if (ruffs / "app.py").exists() else _HERE / "data"
    d.mkdir(parents=True, exist_ok=True)
    return d


def reports_dir() -> Path:
    env = os.environ.get("INVESTMENT_ADVISOR_REPORTS")
    d = Path(env) if env else data_dir() / "reports"
    d.mkdir(parents=True, exist_ok=True)
    return d


SCRAPED_TTL_SECONDS = 24 * 3600

_SCHEMA = """
CREATE TABLE IF NOT EXISTS positions (
    ticker TEXT NOT NULL, platform TEXT NOT NULL DEFAULT '', quantity REAL NOT NULL,
    avg_price REAL NOT NULL, currency TEXT NOT NULL, notes TEXT, updated_at REAL NOT NULL,
    PRIMARY KEY (ticker, platform));
CREATE TABLE IF NOT EXISTS scraped_assets (
    platform TEXT NOT NULL, asset_key TEXT NOT NULL, data TEXT NOT NULL, ingested_at REAL NOT NULL,
    PRIMARY KEY (platform, asset_key));
CREATE TABLE IF NOT EXISTS market_cache (
    key TEXT PRIMARY KEY, data TEXT NOT NULL, fetched_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS plans (
    plan_id TEXT PRIMARY KEY, created_at TEXT NOT NULL, risk_profile TEXT, currency TEXT,
    total_budget REAL, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT, plan_id TEXT, title TEXT, path TEXT, created_at TEXT);
"""


def db_path() -> Path:
    return data_dir() / "portfolio.db"


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    con = sqlite3.connect(db_path(), timeout=10)
    con.row_factory = sqlite3.Row
    try:
        con.execute("PRAGMA journal_mode=WAL")
        con.executescript(_SCHEMA)
        yield con
        con.commit()
    finally:
        con.close()


# ─── Portafolio ──────────────────────────────────────────────────────────────

def get_positions() -> list[dict[str, Any]]:
    with connect() as con:
        rows = con.execute("SELECT * FROM positions ORDER BY platform, ticker").fetchall()
    return [dict(r) for r in rows]


def upsert_position(p: dict[str, Any]) -> None:
    with connect() as con:
        con.execute(
            "INSERT INTO positions (ticker, platform, quantity, avg_price, currency, notes, updated_at) "
            "VALUES (?,?,?,?,?,?,?) ON CONFLICT(ticker, platform) DO UPDATE SET quantity=excluded.quantity, "
            "avg_price=excluded.avg_price, currency=excluded.currency, notes=excluded.notes, "
            "updated_at=excluded.updated_at",
            (p["ticker"], p.get("platform") or "", p["quantity"], p["avg_price"], p["currency"],
             p.get("notes"), time.time()))


def delete_position(ticker: str, platform: Optional[str] = None) -> int:
    with connect() as con:
        if platform is None:
            cur = con.execute("DELETE FROM positions WHERE ticker = ?", (ticker,))
        else:
            cur = con.execute("DELETE FROM positions WHERE ticker = ? AND platform = ?", (ticker, platform))
        return cur.rowcount


# ─── Datos leídos de la web ──────────────────────────────────────────────────

def save_scraped(platform: str, assets: list[dict[str, Any]]) -> int:
    now = time.time()
    with connect() as con:
        for a in assets:
            key = a.get("symbol") or (a.get("name") or "").strip().lower()
            con.execute(
                "INSERT INTO scraped_assets (platform, asset_key, data, ingested_at) VALUES (?,?,?,?) "
                "ON CONFLICT(platform, asset_key) DO UPDATE SET data=excluded.data, ingested_at=excluded.ingested_at",
                (platform, key, json.dumps(a, ensure_ascii=False), now))
    return len(assets)


def get_scraped(platform: Optional[str] = None, key: Optional[str] = None,
                max_age: float = SCRAPED_TTL_SECONDS) -> list[dict[str, Any]]:
    """Activos leídos en las últimas ``max_age`` segundos (los más recientes primero)."""
    q = "SELECT platform, asset_key, data, ingested_at FROM scraped_assets WHERE ingested_at >= ?"
    args: list[Any] = [time.time() - max_age]
    if platform:
        q += " AND lower(platform) = lower(?)"
        args.append(platform)
    if key:
        q += " AND (asset_key = ? OR asset_key = lower(?))"
        args += [key.upper(), key]
    q += " ORDER BY ingested_at DESC"
    with connect() as con:
        rows = con.execute(q, args).fetchall()
    out = []
    for r in rows:
        d = json.loads(r["data"])
        d["platform"] = r["platform"]
        d["age_minutes"] = round((time.time() - r["ingested_at"]) / 60, 1)
        out.append(d)
    return out


def purge_scraped(max_age: float = 7 * 24 * 3600) -> None:
    with connect() as con:
        con.execute("DELETE FROM scraped_assets WHERE ingested_at < ?", (time.time() - max_age,))


# ─── Caché de mercado ────────────────────────────────────────────────────────

def cache_get(key: str, max_age: float) -> Optional[Any]:
    with connect() as con:
        r = con.execute("SELECT data, fetched_at FROM market_cache WHERE key = ?", (key,)).fetchone()
    if not r or time.time() - r["fetched_at"] > max_age:
        return None
    return json.loads(r["data"])


def cache_put(key: str, data: Any) -> None:
    with connect() as con:
        con.execute("INSERT INTO market_cache (key, data, fetched_at) VALUES (?,?,?) ON CONFLICT(key) "
                    "DO UPDATE SET data=excluded.data, fetched_at=excluded.fetched_at",
                    (key, json.dumps(data, ensure_ascii=False, default=str), time.time()))


# ─── Planes y reportes ───────────────────────────────────────────────────────

def save_plan(plan: dict[str, Any]) -> None:
    with connect() as con:
        con.execute("INSERT OR REPLACE INTO plans (plan_id, created_at, risk_profile, currency, total_budget, data) "
                    "VALUES (?,?,?,?,?,?)",
                    (plan["plan_id"], plan["created_at"], plan["risk_profile"], plan["currency"],
                     plan["total_budget"], json.dumps(plan, ensure_ascii=False)))


def get_plan(plan_id: str) -> Optional[dict[str, Any]]:
    with connect() as con:
        r = con.execute("SELECT data FROM plans WHERE plan_id = ?", (plan_id,)).fetchone()
    return json.loads(r["data"]) if r else None


def list_plans(limit: int = 10) -> list[dict[str, Any]]:
    with connect() as con:
        rows = con.execute("SELECT data FROM plans ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
    return [json.loads(r["data"]) for r in rows]


def save_report(plan_id: Optional[str], title: str, path: str, created_at: str) -> None:
    with connect() as con:
        con.execute("INSERT INTO reports (plan_id, title, path, created_at) VALUES (?,?,?,?)",
                    (plan_id, title, path, created_at))
