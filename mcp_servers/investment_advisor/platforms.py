"""Plataformas de inversión: qué se puede leer de cada una y cómo.

* Fintual  — valor cuota diario y costos de todos sus fondos (datos que Fintual
             publica en «números en detalle»), sin cuenta.
* Racional — ficha pública de cada acción o ETF: si está disponible y su
             comisión, sin cuenta. El precio NO se toma de ahí: la web guarda
             copias de sus páginas y a veces entrega una de hace días.
* trii     — aquí solo van sus comisiones: su robots.txt pide que los bots no
             lean su web pública. Tiene un MCP oficial (https://mcp.trii.ws/mcp),
             que RUFFS ofrecerá cuando tenga publicada su ficha de cliente
             (RUFFS_MCP_CLIENT_METADATA_URL).
* XTB      — cerró su API el 14-03-2025; la cartera se lee en su web con el
             navegador, con la sesión que inicia el usuario.

Aquí nunca hay claves ni sesiones: solo datos públicos. Las comisiones llevan la
fecha en que se verificaron y su página oficial, porque cambian.
"""

from __future__ import annotations

import json
import math
import os
import re
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from typing import Any, Optional

import httpx

try:
    from . import database as db
except ImportError:
    import database as db  # type: ignore

HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; investment-advisor-mcp)", "Accept-Language": "es-CL,es"}
FINTUAL_URL = "https://fintual.cl/landings-cl/detailed-numbers"
RACIONAL_ASSET_URL = "https://racional.cl/assets/{slug}"
CACHE_SECONDS = {"fintual": 3 * 3600, "racional": 15 * 60}
MAX_ASSETS = 25

PLATFORMS: dict[str, dict[str, Any]] = {
    "fintual": {
        "name": "Fintual",
        "what": "Fondos mutuos propios (Risky Norris, Moderate Pitt, Conservative Clooney, Very Conservative Streep…), "
                "APV y acciones.",
        "public_data": "Automático: valor cuota diario, rentabilidad, volatilidad y costos de sus fondos.",
        "fees": ["Fondos serie A: 1,19 % anual (APV: 0,49 %), ya descontado del valor cuota.",
                 "Retirar es gratis y no hay monto mínimo en los fondos."],
        "fees_source": "https://ayuda.fintual.cl/es/articles/3207275-cual-es-la-comision-de-fintual",
        "login_url": "https://fintual.cl/f/sign-in/",
        "portfolio_via": "navegador",
    },
    "racional": {
        "name": "Racional",
        "what": "Acciones y ETF de EE. UU. (con fracciones) y portafolios de fondos indexados. No tiene acciones "
                "chilenas de la Bolsa de Santiago.",
        "public_data": "Automático: si cada acción o ETF está disponible y su comisión (precio: get_market_data).",
        "fees": ["Comprar y vender: sin comisión (plan Free: hasta 10 transacciones al mes; Pro: ilimitadas).",
                 "Tipo de cambio al depositar o retirar dólares: 0,99 % (Free) o 0,49 % (Pro).",
                 "Portafolios: 1,00 % anual con IVA, más el costo de los ETF (desde 0,20 %).",
                 "Desde CLP 5.000."],
        "fees_source": "https://racional.cl/precios",
        "login_url": "https://app.racional.cl/login",
        "portfolio_via": "navegador",
    },
    "trii": {
        "name": "trii",
        "what": "Acciones chilenas, acciones y ETF de EE. UU. (con fracciones) y fondos mutuos.",
        "public_data": "Solo las comisiones.",
        "fees": ["Acciones chilenas hasta CLP 1.115.000: CLP 1.990 con IVA por operación; sobre ese monto, 0,15 % + IVA.",
                 "Acciones de EE. UU.: sin comisión, con un spread de 0,3 %.",
                 "Depósitos y retiros gratis."],
        "fees_source": "https://trii.cl/",
        "login_url": "https://web.trii.cl/",
        "mcp_url": "https://mcp.trii.ws/mcp" if os.environ.get("RUFFS_MCP_CLIENT_METADATA_URL") else "",
        "portfolio_via": "mcp" if os.environ.get("RUFFS_MCP_CLIENT_METADATA_URL") else "navegador",
    },
    "xtb": {
        "name": "XTB",
        "what": "Acciones y ETF de EE. UU. y Europa, y derivados (CFD) con apalancamiento, que son de riesgo muy alto.",
        "public_data": "Solo las comisiones: XTB cerró su API el 14-03-2025.",
        "fees": ["Acciones y ETF: sin comisión hasta 100.000 EUR al mes; después 0,2 % (mínimo 10 EUR).",
                 "Cambio de moneda: 0,5 %.",
                 "Compra mínima de acciones: 10 EUR."],
        "fees_source": "https://www.xtb.com/cl/cuenta-y-tarifas",
        "login_url": "https://xstation5.xtb.com/",
        "portfolio_via": "navegador",
    },
}
FEES_CHECKED = "2026-12-15"


class PlatformError(Exception):
    pass


def _norm(s: Any) -> str:
    t = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]", "", t.lower())


def key_for(platform: Any) -> Optional[str]:
    n = _norm(platform)
    for k in PLATFORMS:
        if n == k or n.startswith(k):
            return k
    return None


def _portfolio_steps(k: str) -> str:
    p = PLATFORMS[k]
    if p["portfolio_via"] == "mcp":
        return (f"{p['name']} tiene un MCP oficial: si sus herramientas (mcp trii) están conectadas, lee de ahí saldos y "
                "posiciones. Si no, dile al usuario que lo conecte en Ajustes → Integraciones (transporte http, "
                f"{p['mcp_url']}) y pulse «Autorizar»: inicia sesión en la página de trii, RUFFS nunca ve su "
                "clave y solo pide permisos de lectura. Luego guarda las posiciones con manage_portfolio upsert.")
    return (f"1) Abre {p['login_url']} con el navegador (playwright). 2) Si pide iniciar sesión, detente: el usuario "
            "lo hace él mismo en el panel «Navegador» de RUFFS y te avisa; la sesión queda recordada. 3) Lee la tabla "
            "de posiciones (activo, cantidad, precio promedio, moneda). 4) Guárdalas con manage_portfolio upsert y "
            f"platform=\"{p['name']}\". No pulses comprar, vender, depositar ni retirar.")


def info(k: str) -> dict[str, Any]:
    p = PLATFORMS[k]
    out = {"platform": p["name"], "what": p["what"], "public_data": p["public_data"], "fees": p["fees"],
           "fees_checked": FEES_CHECKED, "fees_source": p["fees_source"], "login_url": p["login_url"],
           "how_to_read_portfolio": _portfolio_steps(k)}
    if p.get("mcp_url"):
        out["official_mcp"] = p["mcp_url"]
    return out


# ─── Fintual ─────────────────────────────────────────────────────────────────

def _get(url: str) -> httpx.Response:
    return httpx.get(url, headers=HEADERS, timeout=25, follow_redirects=True)


def _nav_metrics(navs: dict[str, Any]) -> dict[str, Any]:
    """Último valor cuota, rentabilidades, volatilidad y mayor caída de 1 año."""
    s = sorted((date.fromisoformat(d), float(v)) for d, v in navs.items() if v not in (None, "") and float(v) > 0)
    if not s:
        return {}
    last_d, last = s[-1]
    first_d = s[0][0]

    def back(days: int) -> Optional[float]:
        target = last_d - timedelta(days=days)
        if first_d > target:
            return None
        return next(v for d, v in reversed(s) if d <= target)

    out: dict[str, Any] = {"price": last, "nav_date": last_d.isoformat(), "since": first_d.isoformat()}
    for label, days in (("return_1m_pct", 30), ("return_1y_pct", 365)):
        p = back(days)
        out[label] = round((last / p - 1) * 100, 2) if p else None
    p5 = back(5 * 365)
    out["return_5y_annual_pct"] = round(((last / p5) ** (1 / 5) - 1) * 100, 2) if p5 else None
    # Los fines de semana el fondo solo suma intereses: sin ellos la volatilidad
    # se compara bien con la de una acción (252 días hábiles).
    year = [(d, v) for d, v in s if d >= last_d - timedelta(days=365) and d.weekday() < 5]
    rets = [math.log(b[1] / a[1]) for a, b in zip(year, year[1:])]
    if len(rets) >= 30:
        m = sum(rets) / len(rets)
        out["volatility_pct"] = round(math.sqrt(sum((r - m) ** 2 for r in rets) / (len(rets) - 1) * 252) * 100, 2)
    peak, worst = 0.0, 0.0
    for _, v in year:
        peak = max(peak, v)
        worst = min(worst, v / peak - 1)
    out["max_drawdown_1y_pct"] = round(worst * 100, 2)
    return out


def fintual_funds() -> list[dict[str, Any]]:
    cached = db.cache_get("platform:fintual", CACHE_SECONDS["fintual"])
    if cached:
        return cached
    r = _get(FINTUAL_URL)
    if r.status_code != 200:
        raise PlatformError(f"Fintual respondió {r.status_code}; lee la ficha con el navegador en "
                            "https://fintual.cl/numeros-en-detalle/")
    try:
        raw = r.json()["managed_funds_data"]
        funds = []
        for f in raw:
            m = _nav_metrics(f.get("net_asset_values") or {})
            if not m:
                continue
            name = str(f["fund_name"]).strip()
            fee = float(f.get("commission") or 0)
            under = float(f.get("underlying_costs") or 0)
            funds.append({"name": name, "asset_type": "fondo_mutuo", "currency": "CLP", "fractional": True,
                          "available": True, "management_fee_pct": fee, "underlying_costs_pct": under,
                          "is_apv": name.upper().endswith("APV"),
                          "url": "https://fintual.cl/numeros-en-detalle/", **m})
    except (ValueError, KeyError, TypeError) as e:
        raise PlatformError("Fintual cambió el formato de sus datos públicos; lee la ficha con el navegador en "
                            "https://fintual.cl/numeros-en-detalle/") from e
    if not funds:
        raise PlatformError("Fintual no devolvió fondos.")
    db.cache_put("platform:fintual", funds)
    return funds


def match_fund(funds: list[dict[str, Any]], query: str) -> Optional[dict[str, Any]]:
    """«Risky Norris» → serie A (la normal); «Risky Norris APV» → la de APV."""
    q = _norm(str(query).split(":", 1)[-1])
    if not q:
        return None
    exact = next((f for f in funds if _norm(f["name"]) in (q, q + "a")), None)
    if exact:
        return exact
    # «Norris» a secas: solo si identifica a un único fondo (sin contar la serie APV).
    hits = [f for f in funds if q in _norm(f["name"]) and (not f["is_apv"] or "apv" in q)]
    a = [f for f in hits if f["name"].upper().endswith(" A")]
    hits = a if len(a) == 1 else hits
    return hits[0] if len(hits) == 1 and len(q) >= 4 else None


def fund_quote(platform: Any, name: str) -> Optional[dict[str, Any]]:
    """Valor cuota de hoy de una posición guardada, o None."""
    if key_for(platform) != "fintual":
        return None
    try:
        f = match_fund(fintual_funds(), name)
    except (PlatformError, httpx.HTTPError):
        return None
    return {"price": f["price"], "currency": "CLP", "date": f["nav_date"], "name": f["name"]} if f else None


# ─── Racional ────────────────────────────────────────────────────────────────

def _racional_product(html: str) -> Optional[dict[str, Any]]:
    for block in re.findall(r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', html, re.S):
        try:
            data = json.loads(block)
        except ValueError:
            continue
        for d in data if isinstance(data, list) else [data]:
            if isinstance(d, dict) and d.get("@type") == "FinancialProduct":
                return d
    return None


def _racional_fetch(t: str) -> dict[str, Any]:
    """Una ficha. Corre en paralelo: no toca la base de datos (SQLite se bloquea)."""
    if re.fullmatch(r"[A-Z0-9.\-]{1,14}\.SN", t):
        return {"ticker": t, "available": False, "currency": "CLP",
                "notes": "Racional no vende acciones de la Bolsa de Santiago. Algunas empresas chilenas cotizan "
                         "también en EE. UU. (p. ej. SQM)."}
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9.\-]{0,11}", t):
        return {"ticker": t, "error": "No es un ticker válido."}
    url = RACIONAL_ASSET_URL.format(slug=t.replace("-", ".").lower())
    try:
        r = _get(url)
    except httpx.HTTPError as e:
        return {"ticker": t, "error": f"No se pudo consultar Racional ({type(e).__name__})."}
    if r.status_code == 404:
        out = {"ticker": t, "available": False, "currency": "USD", "url": url, "notes": "No aparece en Racional."}
    elif r.status_code != 200:
        return {"ticker": t, "error": f"Racional respondió {r.status_code}: disponibilidad sin verificar."}
    else:
        d = _racional_product(r.text)
        offer = (d or {}).get("offers") or {}
        if not d or not offer.get("availability"):
            return {"ticker": t, "error": f"No pude leer la ficha; ábrela con el navegador: {url}"}
        out = {"ticker": t, "name": d.get("name"), "asset_type": "etf" if d.get("category") == "ETF" else "accion",
               "currency": offer.get("priceCurrency") or "USD",
               "available": "InStock" in str(offer.get("availability") or ""),
               "fractional": True, "fee_pct": 0.99, "url": url,
               "notes": "Sin comisión por compra. El 0,99 % es el tipo de cambio al pasar pesos a dólares "
                        "(0,49 % con Pro). Desde CLP 5.000."}
    return out


def racional_assets(tickers: list[str]) -> list[dict[str, Any]]:
    wanted = list(dict.fromkeys("".join(str(t).split(":", 1)[-1].split()).upper() for t in tickers))
    key = "platform:racional:{}".format
    got = {t: db.cache_get(key(t), CACHE_SECONDS["racional"]) for t in wanted}
    missing = [t for t in wanted if not got[t]]
    if missing:
        with ThreadPoolExecutor(max_workers=4) as ex:
            for t, row in zip(missing, ex.map(_racional_fetch, missing)):
                got[t] = row
                if "error" not in row:
                    db.cache_put(key(t), row)
    return [got[t] for t in wanted]


# ─── trii y XTB: solo comisiones ─────────────────────────────────────────────

def _fees_only(k: str, ticker: str) -> dict[str, Any]:
    t = "".join(str(ticker).split(":", 1)[-1].split()).upper()
    unverified = "Disponibilidad SIN verificar: compruébala antes de recomendarlo."
    if k == "trii":
        if t.endswith(".SN"):
            return {"ticker": t, "currency": "CLP", "fee_fixed": 1990, "fractional": False,
                    "notes": f"CLP 1.990 por operación hasta CLP 1.115.000; sobre eso, 0,15 % + IVA. {unverified}"}
        return {"ticker": t, "currency": "USD", "fee_pct": 0.3, "fractional": True,
                "notes": f"Sin comisión; spread de 0,3 %. {unverified}"}
    return {"ticker": t, "fee_pct": 0.5,
            "notes": f"Sin comisión hasta 100.000 EUR al mes; 0,5 % por cambio de moneda. {unverified}"}


def check(platform: Optional[str], assets: Optional[list[str]] = None) -> dict[str, Any]:
    if not str(platform or "").strip():
        return {"platforms": [info(k) for k in PLATFORMS]}
    k = key_for(platform)
    if not k:
        raise PlatformError(f"«{platform}» no está entre las plataformas con conexión ("
                            f"{', '.join(p['name'] for p in PLATFORMS.values())}). Léela con el navegador y guarda "
                            "los datos con ingest_web_scraped_assets.")
    assets = [str(a).strip() for a in assets or [] if str(a).strip()]
    if len(assets) > MAX_ASSETS:
        raise PlatformError(f"Máximo {MAX_ASSETS} activos por consulta.")
    out = {**info(k), "assets": [], "errors": []}
    if k == "fintual":
        funds = fintual_funds()
        if not assets:
            out["assets"] = funds
        for a in assets:
            f = match_fund(funds, a)
            if f:
                out["assets"].append(f)
            else:
                out["errors"].append({"asset": a, "error": "No coincide con un único fondo. Fondos: "
                                      + ", ".join(x["name"] for x in funds)})
    elif k == "racional" and assets:
        rows = racional_assets(assets)
        out["assets"] = [r for r in rows if "error" not in r]
        out["errors"] = [{"asset": r["ticker"], "error": r["error"]} for r in rows if "error" in r]
    else:
        out["assets"] = [_fees_only(k, a) for a in assets]
    return out


def to_store(platform_key: str, assets: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Lo que se guarda para calculate_allocation_plan. Los fondos de la serie A
    se guardan también sin la letra, que es como la gente los nombra."""
    rows = []
    for a in assets:
        rows.append(a)
        if platform_key == "fintual" and a["name"].endswith(" A"):
            rows.append({**a, "name": a["name"][:-2]})
    return rows
