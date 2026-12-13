"""Motor cuantitativo: datos de mercado, indicadores, tipo de cambio y plan de compra.

Todo número que sale de aquí se calcula con pandas/numpy (nada de «cuentas de
cabeza» del modelo de lenguaje). Fuentes:

* Yahoo Finance vía ``yfinance`` (históricos OHLCV y fundamentales). Si falla
  (bloqueo temporal, librería rota tras un cambio de Yahoo), se usa la API
  pública de gráficos de Yahoo directamente: precio e indicadores siguen
  funcionando, solo faltan los fundamentales (PER, dividendos).
* Tipo de cambio: Yahoo («USDCLP=X»); respaldo open.er-api.com. Para CLP se
  añade el dólar observado del Banco Central (mindicador.cl) como referencia.

Todo se guarda en caché (SQLite) unos minutos para no repetir consultas.
"""

from __future__ import annotations

import concurrent.futures as cf
import contextlib
import logging
import math
import sys
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

import numpy as np
import pandas as pd

try:  # paquete (tests, RUFFS) o script suelto (python server.py)
    from . import database as db
    from .models import (AllocationPlan, PlanLine, TickerMetrics, VALID_PERIODS, money_decimals,
                         normalize_currency, normalize_risk)
except ImportError:  # pragma: no cover
    import database as db  # type: ignore
    from models import (AllocationPlan, PlanLine, TickerMetrics, VALID_PERIODS, money_decimals,  # type: ignore
                        normalize_currency, normalize_risk)

logger = logging.getLogger("investment_advisor")

HISTORY_TTL = 15 * 60
INFO_TTL = 6 * 3600
FX_TTL = 10 * 60
MAX_TICKERS = 25
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/146.0 Safari/537.36")
_PERIOD_DAYS = {"1mo": 21, "3mo": 63, "6mo": 126, "1y": 252, "2y": 504, "5y": 1260}

# Volatilidad anual supuesta cuando un activo leído de la web no la trae.
DEFAULT_VOL = {"deposito": 0.01, "bono": 0.06, "fondo_mutuo": 0.12, "etf": 0.18, "accion": 0.30,
               "cripto": 0.70, "otro": 0.25}

# Cómo pondera cada perfil (ver calculate_allocation_plan).
PROFILES: dict[str, dict[str, Any]] = {
    "conservador": {"vol_exp": 1.5, "low_vol_pen": 1.0, "max_weight": 0.30, "max_vol": 0.40, "beta_cap": 1.2, "beta_pen": 0.6,
                    "rsi_pen": 0.8, "momentum": 0.0, "sl_atr": 2.0, "sl_max": 0.08, "rr": 1.5},
    "moderado": {"vol_exp": 0.75, "low_vol_pen": 1.0, "max_weight": 0.35, "max_vol": 0.65, "beta_cap": 1.5, "beta_pen": 0.8,
                 "rsi_pen": 0.85, "momentum": 0.25, "sl_atr": 2.5, "sl_max": 0.12, "rr": 2.0},
    "agresivo": {"vol_exp": 0.0, "low_vol_pen": 0.4, "max_weight": 0.45, "max_vol": None, "beta_cap": None, "beta_pen": 1.0,
                 "rsi_pen": 0.95, "momentum": 0.5, "sl_atr": 3.0, "sl_max": 0.20, "rr": 3.0},
}


class EngineError(Exception):
    pass


@contextlib.contextmanager
def _quiet():
    """Por stdio, stdout es el canal del protocolo MCP: cualquier print de una
    librería lo rompería. Mientras se usa yfinance, stdout va a stderr."""
    with contextlib.redirect_stdout(sys.stderr):
        yield


def _f(x) -> Optional[float]:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def _r(x, nd=2) -> Optional[float]:
    v = _f(x)
    return round(v, nd) if v is not None else None


def clean_tickers(tickers) -> list[str]:
    if isinstance(tickers, str):
        tickers = [t for t in tickers.replace(";", ",").replace(" ", ",").split(",")]
    out, seen = [], set()
    for t in tickers or []:
        s = "".join(str(t).split()).upper()
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    if len(out) > MAX_TICKERS:
        raise EngineError(f"Máximo {MAX_TICKERS} tickers por consulta.")
    return out


def _is_ticker(s: str) -> bool:
    """¿Parece un símbolo de Yahoo (AAPL, SQM-B.SN, BTC-USD, ^IPSA)? Los activos
    leídos de una web («fintual:Risky Norris») no lo son."""
    import re
    return bool(re.fullmatch(r"\^?[A-Z0-9][A-Z0-9.\-=]{0,19}", s or ""))


# ─── Históricos ──────────────────────────────────────────────────────────────

def _fetch_period(period: str) -> str:
    return "2y" if period in ("1mo", "3mo", "6mo", "1y", "ytd") else period


def _df_to_records(df: pd.DataFrame) -> list[list]:
    out = []
    for ts, row in df.iterrows():
        out.append([pd.Timestamp(ts).strftime("%Y-%m-%d"), _f(row.get("Open")), _f(row.get("High")),
                    _f(row.get("Low")), _f(row.get("Close")), _f(row.get("Volume"))])
    return out


def _records_to_df(rec: list[list]) -> pd.DataFrame:
    df = pd.DataFrame(rec, columns=["Date", "Open", "High", "Low", "Close", "Volume"])
    df["Date"] = pd.to_datetime(df["Date"])
    return df.set_index("Date").astype(float)


_yf_ready = False


def _yf():
    """yfinance con su caché de zonas horarias en nuestra carpeta de datos."""
    global _yf_ready
    import yfinance as yf
    if not _yf_ready:
        _yf_ready = True
        try:
            d = db.data_dir() / "yfinance-cache"
            d.mkdir(parents=True, exist_ok=True)
            yf.set_tz_cache_location(str(d))
        except Exception:
            pass
    return yf


def _yf_history(tickers: list[str], fp: str) -> dict[str, pd.DataFrame]:
    yf = _yf()
    with _quiet():
        # Sin hilos: con varios a la vez, la caché SQLite de yfinance se bloquea
        # («database is locked») y fallan tickers al azar.
        df = yf.download(tickers, period=fp, interval="1d", auto_adjust=True, progress=False,
                         group_by="ticker", threads=False)
    out = {}
    if df is None or df.empty:
        return out
    for t in tickers:
        try:
            if isinstance(df.columns, pd.MultiIndex):
                if t not in df.columns.get_level_values(0):
                    continue
                sub = df[t]
            else:
                sub = df
            sub = sub[[c for c in ("Open", "High", "Low", "Close", "Volume") if c in sub.columns]]
            sub = sub.dropna(subset=["Close"])
            if len(sub) >= 2:
                out[t] = sub
        except Exception:
            continue
    return out


def _chart_api(ticker: str, rng: str = "2y") -> tuple[Optional[pd.DataFrame], dict]:
    import httpx
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{ticker}"
    r = httpx.get(url, params={"range": rng, "interval": "1d"}, headers={"User-Agent": UA}, timeout=15)
    if r.status_code == 404:
        return None, {}
    r.raise_for_status()
    res = (r.json().get("chart") or {}).get("result") or []
    if not res:
        return None, {}
    res = res[0]
    meta = res.get("meta") or {}
    ts = res.get("timestamp") or []
    q = ((res.get("indicators") or {}).get("quote") or [{}])[0]
    if not ts:
        return None, meta
    df = pd.DataFrame({"Open": q.get("open"), "High": q.get("high"), "Low": q.get("low"),
                       "Close": q.get("close"), "Volume": q.get("volume")},
                      index=pd.to_datetime(ts, unit="s").normalize())
    df = df.dropna(subset=["Close"]).astype(float)
    return (df if len(df) >= 2 else None), meta


def fetch_history(tickers: list[str], period: str = "3mo") -> dict[str, pd.DataFrame]:
    fp = _fetch_period(period)
    out: dict[str, pd.DataFrame] = {}
    missing = []
    for t in tickers:
        rec = db.cache_get(f"hist:{t}:{fp}", HISTORY_TTL)
        if rec:
            out[t] = _records_to_df(rec)
        else:
            missing.append(t)
    if missing:
        got: dict[str, pd.DataFrame] = {}
        try:
            got = _yf_history(missing, fp)
        except Exception as e:  # noqa: BLE001
            logger.warning("yfinance download falló: %s", e)
        for t in missing:
            if t not in got:
                try:
                    df, meta = _chart_api(t, fp)
                    if df is not None:
                        got[t] = df
                        if meta:
                            db.cache_put(f"meta:{t}", meta)
                except Exception as e:  # noqa: BLE001
                    logger.info("chart API %s: %s", t, e)
            if t in got:
                db.cache_put(f"hist:{t}:{fp}", _df_to_records(got[t]))
                out[t] = got[t]
    return out


def fetch_info(ticker: str) -> dict[str, Any]:
    cached = db.cache_get(f"info:{ticker}", INFO_TTL)
    if cached is not None:
        return cached
    info: dict[str, Any] = {}
    try:
        yf = _yf()
        with _quiet():
            raw = yf.Ticker(ticker).info or {}
        keys = ("longName", "shortName", "currency", "quoteType", "exchange", "trailingPE", "forwardPE",
                "dividendRate", "dividendYield", "trailingAnnualDividendYield", "beta", "averageVolume",
                "marketCap", "sector", "industry", "regularMarketPrice", "previousClose")
        info = {k: raw.get(k) for k in keys if raw.get(k) is not None}
    except Exception as e:  # noqa: BLE001
        logger.info("info %s: %s", ticker, e)
    if not info.get("currency"):
        meta = db.cache_get(f"meta:{ticker}", 7 * 24 * 3600) or {}
        if not meta:
            try:
                _df, meta = _chart_api(ticker, "5d")
            except Exception:
                meta = {}
        if meta:
            info.setdefault("currency", meta.get("currency"))
            info.setdefault("longName", meta.get("longName") or meta.get("shortName"))
            info.setdefault("quoteType", meta.get("instrumentType"))
    db.cache_put(f"info:{ticker}", info)
    return info


def fetch_infos(tickers: list[str]) -> dict[str, dict]:
    out: dict[str, dict] = {}
    with cf.ThreadPoolExecutor(max_workers=4) as ex:
        futs = {ex.submit(fetch_info, t): t for t in tickers}
        for fut in cf.as_completed(futs):
            t = futs[fut]
            try:
                out[t] = fut.result(timeout=30)
            except Exception:
                out[t] = {}
    return out


# ─── Indicadores ─────────────────────────────────────────────────────────────

def rsi(close: pd.Series, n: int = 14) -> Optional[float]:
    if len(close) <= n:
        return None
    d = close.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    last_up, last_dn = up.iloc[-1], dn.iloc[-1]
    if last_dn == 0:
        return 100.0 if last_up > 0 else 50.0
    return float(100 - 100 / (1 + last_up / last_dn))


def atr(df: pd.DataFrame, n: int = 14) -> Optional[float]:
    if len(df) <= n or not {"High", "Low", "Close"} <= set(df.columns):
        return None
    prev = df["Close"].shift(1)
    tr = pd.concat([df["High"] - df["Low"], (df["High"] - prev).abs(), (df["Low"] - prev).abs()], axis=1).max(axis=1)
    return _f(tr.ewm(alpha=1 / n, adjust=False, min_periods=n).mean().iloc[-1])


def annual_vol(close: pd.Series, n: int = 60) -> Optional[float]:
    r = np.log(close / close.shift(1)).dropna().tail(n)
    if len(r) < 10:
        return None
    return float(r.std(ddof=1) * math.sqrt(252))


def max_drawdown(close: pd.Series) -> Optional[float]:
    if close.empty:
        return None
    peak = close.cummax()
    return float(((close / peak) - 1).min())


def _benchmark(ticker: str) -> str:
    t = ticker.upper()
    for suf, b in ((".SN", "^IPSA"), (".MX", "^MXX"), (".SA", "^BVSP"), (".L", "^FTSE"), (".TO", "^GSPTSE"),
                   (".MC", "^IBEX"), (".PA", "^FCHI"), (".DE", "^GDAXI")):
        if t.endswith(suf):
            return b
    return "SPY"


def calc_beta(close: pd.Series, bench: pd.Series) -> Optional[float]:
    a = pd.concat([close.pct_change(), bench.pct_change()], axis=1, join="inner").dropna().tail(252)
    if len(a) < 60 or a.iloc[:, 1].var() == 0:
        return None
    return float(a.iloc[:, 0].cov(a.iloc[:, 1]) / a.iloc[:, 1].var())


def _period_slice(df: pd.DataFrame, period: str) -> pd.DataFrame:
    if period == "ytd":
        return df[df.index >= pd.Timestamp(datetime.now().year, 1, 1)]
    if period == "max":
        return df
    n = _PERIOD_DAYS.get(period, 63)
    return df.tail(n + 1)


def _dividend_pct(info: dict, price: Optional[float]) -> Optional[float]:
    rate = _f(info.get("dividendRate"))
    if rate and price:
        return round(rate / price * 100, 2)
    tay = _f(info.get("trailingAnnualDividendYield"))
    if tay:
        return round(tay * 100, 2)
    dy = _f(info.get("dividendYield"))
    if dy is None:
        return None
    # yfinance cambió de fracción (0.005) a porcentaje (0.5) en 2025.
    return round(dy * 100 if dy < 0.2 else dy, 2)


def compute_metrics(ticker: str, df: pd.DataFrame, info: dict, period: str,
                    bench: Optional[pd.Series] = None) -> TickerMetrics:
    close = df["Close"]
    price = _f(close.iloc[-1])
    prev = _f(close.iloc[-2]) if len(close) >= 2 else None
    year = df.tail(252)
    hi = _f(year["High"].max()) if "High" in year else _f(year["Close"].max())
    lo = _f(year["Low"].min()) if "Low" in year else _f(year["Close"].min())
    sma = lambda n: _f(close.tail(n).mean()) if len(close) >= n else None  # noqa: E731
    s20, s50, s200 = sma(20), sma(50), sma(200)
    r14 = rsi(close)
    a14 = atr(df)
    vol = annual_vol(close)
    per = _period_slice(df, period)["Close"]
    ret_p = (price / _f(per.iloc[0]) - 1) * 100 if len(per) >= 2 and price else None
    ret_6m = (price / _f(close.iloc[-127]) - 1) * 100 if len(close) > 127 and price else None
    beta, beta_src = _f(info.get("beta")), "yahoo"
    if beta is None and bench is not None:
        beta, beta_src = calc_beta(close, bench), "calculada (1 año)"
    trend = None
    if price and s50:
        if s200:
            trend = "alcista" if price > s50 > s200 else "bajista" if price < s50 < s200 else "lateral"
        else:
            trend = "alcista" if price > s50 else "bajista"
    signals = []
    if r14 is not None:
        if r14 >= 70:
            signals.append(f"RSI {r14:.0f}: sobrecompra (comprar ahora es más caro; conviene esperar o comprar por partes)")
        elif r14 <= 30:
            signals.append(f"RSI {r14:.0f}: sobreventa (cayó fuerte; puede rebotar o seguir cayendo)")
    if s50 and s200 and len(close) > 205:
        prev50, prev200 = _f(close.iloc[-6:-56:-1].mean()), _f(close.iloc[-6:-206:-1].mean())
        if prev50 and prev200:
            if s50 > s200 and prev50 <= prev200:
                signals.append("Cruce dorado reciente (SMA50 cruzó sobre SMA200)")
            elif s50 < s200 and prev50 >= prev200:
                signals.append("Cruce de la muerte reciente (SMA50 cruzó bajo SMA200)")
    if price and hi and price >= hi * 0.97:
        signals.append("Cerca de su máximo de 52 semanas")
    if price and lo and price <= lo * 1.05:
        signals.append("Cerca de su mínimo de 52 semanas")
    if vol is not None and vol >= 0.5:
        signals.append(f"Volatilidad alta: {vol * 100:.0f} % anual")
    if len(close) < 60:
        signals.append("Poco historial (< 60 días): indicadores menos fiables")
    return TickerMetrics(
        ticker=ticker, name=info.get("longName") or info.get("shortName"), quote_type=info.get("quoteType"),
        currency=(info.get("currency") or "").upper() or None, price=_r(price, 4),
        change_pct_1d=_r((price / prev - 1) * 100) if price and prev else None,
        high_52w=_r(hi, 4), low_52w=_r(lo, 4),
        pct_from_52w_high=_r((price / hi - 1) * 100) if price and hi else None,
        avg_volume_20d=_r(df["Volume"].tail(20).mean(), 0) if "Volume" in df else None,
        pe_ratio=_r(info.get("trailingPE")), forward_pe=_r(info.get("forwardPE")),
        dividend_yield_pct=_dividend_pct(info, price), beta=_r(beta), beta_source=beta_src if beta is not None else None,
        sma_20=_r(s20, 4), sma_50=_r(s50, 4), sma_200=_r(s200, 4), rsi_14=_r(r14, 1), atr_14=_r(a14, 4),
        atr_pct=_r(a14 / price * 100) if a14 and price else None,
        volatility_annual_pct=_r(vol * 100) if vol is not None else None,
        return_period_pct=_r(ret_p), return_6m_pct=_r(ret_6m),
        max_drawdown_1y_pct=_r((max_drawdown(year["Close"]) or 0) * 100),
        trend=trend, signals=signals, source="yahoo",
        as_of=pd.Timestamp(df.index[-1]).strftime("%Y-%m-%d"),
    )


def get_market_data(tickers, period: str = "3mo") -> dict[str, Any]:
    period = (period or "3mo").strip().lower()
    if period not in VALID_PERIODS:
        raise EngineError(f"Periodo no válido: «{period}». Usa uno de: {', '.join(VALID_PERIODS)}.")
    tks = clean_tickers(tickers)
    if not tks:
        raise EngineError("Indica al menos un ticker.")
    hist = fetch_history(tks, period)
    infos = fetch_infos([t for t in tks if t in hist])
    need_bench = {_benchmark(t) for t in hist if _f(infos.get(t, {}).get("beta")) is None}
    bench_hist = fetch_history(sorted(need_bench), "1y") if need_bench else {}
    results = []
    for t in tks:
        if t not in hist:
            results.append(TickerMetrics(
                ticker=t, ok=False,
                error="No encontré datos en Yahoo Finance para este ticker. Revisa el símbolo y el sufijo de "
                      "la bolsa (.SN Chile, .MX México, .SA Brasil, .L Londres; acciones de EE. UU. sin sufijo)."))
            continue
        try:
            b = bench_hist.get(_benchmark(t))
            results.append(compute_metrics(t, hist[t], infos.get(t, {}), period,
                                           b["Close"] if b is not None else None))
        except Exception as e:  # noqa: BLE001
            results.append(TickerMetrics(ticker=t, ok=False, error=f"No se pudieron calcular los indicadores: {e}"))
    return {"period": period, "results": [m.model_dump(exclude_none=True) for m in results],
            "found": sum(1 for m in results if m.ok), "not_found": [m.ticker for m in results if not m.ok]}


# ─── Tipo de cambio ──────────────────────────────────────────────────────────

def get_fx_rate(base: str = "USD", target: str = "CLP") -> dict[str, Any]:
    b, t = normalize_currency(base), normalize_currency(target)
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    if b == t:
        return {"base": b, "target": t, "rate": 1.0, "inverse": 1.0, "source": "misma moneda", "as_of": now}
    key = f"fx:{b}:{t}"
    cached = db.cache_get(key, FX_TTL)
    if cached:
        return dict(cached, cached=True)
    rate, source, as_of = None, None, now

    def yahoo(pair: str):
        try:
            df, meta = _chart_api(pair, "5d")
            r = _f(meta.get("regularMarketPrice")) or (_f(df["Close"].iloc[-1]) if df is not None else None)
            ts = meta.get("regularMarketTime")
            when = datetime.fromtimestamp(ts, timezone.utc).isoformat(timespec="seconds") if ts else now
            return (r, when) if r and r > 0 else (None, None)
        except Exception as e:  # noqa: BLE001
            logger.info("fx yahoo %s: %s", pair, e)
            return None, None

    rate, as_of = yahoo(f"{b}{t}=X")
    # Yahoo redondea los pares «chicos» (CLPUSD=X = 0.001): se usa el par
    # inverso (USDCLP=X = 1022.58), que trae todas las cifras.
    if not rate or rate < 0.05:
        inv, inv_when = yahoo(f"{t}{b}=X")
        if inv:
            rate, as_of = 1 / inv, inv_when
    if rate:
        source = "Yahoo Finance"
    as_of = as_of or now
    if not rate:
        try:
            import httpx
            j = httpx.get(f"https://open.er-api.com/v6/latest/{b}", timeout=12).json()
            rate = _f((j.get("rates") or {}).get(t))
            if rate:
                source = "open.er-api.com"
                as_of = j.get("time_last_update_utc") or now
        except Exception as e:  # noqa: BLE001
            logger.info("fx er-api %s%s: %s", b, t, e)
    if not rate:
        raise EngineError(f"No pude obtener el tipo de cambio {b}/{t} ahora. Prueba de nuevo en un momento.")
    sig = lambda x: float(f"{x:.10g}")  # noqa: E731  (cifras significativas: 1 CLP = 0.000925 EUR)
    out = {"base": b, "target": t, "rate": sig(rate), "inverse": sig(1 / rate),
           "source": source, "as_of": as_of,
           "example": f"1 {b} = {rate:,.6g} {t} · 1 {t} = {1 / rate:,.6g} {b}"}
    if {b, t} == {"USD", "CLP"}:
        try:
            import httpx
            j = httpx.get("https://mindicador.cl/api/dolar", timeout=5).json()
            serie = (j.get("serie") or [{}])[0]
            if serie.get("valor"):
                out["dolar_observado_bcch"] = {"valor": serie["valor"], "fecha": serie.get("fecha", "")[:10],
                                               "nota": "Dólar observado del Banco Central (referencia oficial, "
                                                       "un día hábil de desfase)"}
        except Exception:
            pass
    db.cache_put(key, out)
    return out


def fx_multiplier(base: str, target: str) -> float:
    """Cuántas unidades de ``target`` da 1 ``base``."""
    if base == target:
        return 1.0
    return float(get_fx_rate(base, target)["rate"])


# ─── Plan de compra ──────────────────────────────────────────────────────────

def _floor(x: float, nd: int) -> float:
    q = 10 ** nd
    return math.floor(x * q + 1e-9) / q


def _ceil(x: float, nd: int) -> float:
    q = 10 ** nd
    return math.ceil(x * q - 1e-9) / q


def waterfill(scores: dict[str, float], caps: dict[str, float], total: float) -> tuple[dict[str, float], float]:
    """Reparte ``total`` en proporción a ``scores`` sin pasar ningún tope; lo que
    no cabe en un activo se reparte entre los demás. Devuelve (montos, sobrante)."""
    alloc = {k: 0.0 for k in scores}
    active = {k for k, s in scores.items() if s > 0 and caps.get(k, 0) > 1e-9}
    remaining = total
    while active and remaining > 1e-9:
        s = sum(scores[k] for k in active)
        give = {k: remaining * scores[k] / s for k in active}
        over = [k for k in active if alloc[k] + give[k] > caps[k] + 1e-9]
        if not over:
            for k in active:
                alloc[k] += give[k]
            remaining = 0.0
            break
        for k in over:
            remaining -= caps[k] - alloc[k]
            alloc[k] = caps[k]
            active.discard(k)
    return alloc, max(0.0, remaining)


def _resolve_candidate(ref: str, platform: Optional[str]) -> dict[str, Any]:
    """«AAPL» → acción de Yahoo; «fintual:Risky Norris» o un nombre leído de la
    web → activo de ``ingest_web_scraped_assets``."""
    ref = (ref or "").strip()
    plat = platform
    name = ref
    if ":" in ref and not ref.upper().endswith("=X"):
        plat, name = [x.strip() for x in ref.split(":", 1)]
    scraped = db.get_scraped(plat, name) if plat else []
    if not scraped and not plat:
        scraped = db.get_scraped(None, name)
    sym = "".join(name.split()).upper()
    if scraped:
        a = scraped[0]
        return {"ref": ref, "yahoo": a.get("symbol") or (sym if " " not in name else None), "scraped": a,
                "platform": a.get("platform") or plat or ""}
    if " " in name:
        return {"ref": ref, "yahoo": None, "scraped": None, "platform": plat or "",
                "error": "No es un ticker y no hay datos leídos de la web con ese nombre (usa "
                         "ingest_web_scraped_assets primero)."}
    return {"ref": ref, "yahoo": sym, "scraped": None, "platform": plat or platform or ""}


def calculate_allocation_plan(total_budget: float, currency: str, risk_profile: str, candidate_tickers,
                              allow_fractional: bool = True, platform: Optional[str] = None,
                              max_weight_pct: Optional[float] = None) -> dict[str, Any]:
    budget = float(total_budget)
    if not math.isfinite(budget) or budget <= 0:
        raise EngineError("El presupuesto debe ser mayor que 0.")
    local = normalize_currency(currency)
    nd_local = money_decimals(local)
    profile = normalize_risk(risk_profile)
    P = dict(PROFILES[profile])
    if max_weight_pct:
        P["max_weight"] = max(0.05, min(1.0, float(max_weight_pct) / 100))
    refs = candidate_tickers
    if isinstance(refs, str):
        refs = [x for x in refs.replace(";", ",").split(",")]
    refs = [r.strip() for r in refs or [] if str(r).strip()]
    if not refs:
        raise EngineError("Indica al menos un activo candidato.")
    if len(refs) > MAX_TICKERS:
        raise EngineError(f"Máximo {MAX_TICKERS} activos por plan.")

    cands = [_resolve_candidate(r, platform) for r in refs]
    excluded: list[dict[str, str]] = []
    warnings: list[str] = []
    yahoo = sorted({c["yahoo"] for c in cands if c.get("yahoo")})
    md = get_market_data(yahoo, "1y")["results"] if yahoo else []
    metrics = {m["ticker"]: m for m in md if m.get("ok")}
    hist = fetch_history([t for t in yahoo if t in metrics], "1y") if yahoo else {}

    assets: list[dict[str, Any]] = []
    for c in cands:
        if c.get("error"):
            excluded.append({"asset": c["ref"], "reason": c["error"]})
            continue
        s = c.get("scraped") or {}
        m = metrics.get(c.get("yahoo") or "") if c.get("yahoo") else None
        if s and s.get("available") is False:
            excluded.append({"asset": c["ref"], "reason": f"No está disponible en {c['platform'] or 'la plataforma'}."})
            continue
        price = _f(s.get("price")) or (_f(m.get("price")) if m else None)
        ccy = (s.get("currency") or (m or {}).get("currency") or "").upper() or None
        if not price:
            reason = (m or {}).get("error") or "Sin precio (ni en Yahoo ni en los datos leídos de la web)."
            if c.get("yahoo") and not m:
                reason = "Ticker no encontrado en Yahoo Finance."
            excluded.append({"asset": c["ref"], "reason": reason})
            continue
        if not ccy:
            ccy = local
            warnings.append(f"{c['ref']}: la moneda no venía en los datos; asumí {local}.")
        atype = s.get("asset_type") or ("etf" if (m or {}).get("quote_type") == "ETF" else
                                        "cripto" if (m or {}).get("quote_type") == "CRYPTOCURRENCY" else "accion")
        vol = (_f((m or {}).get("volatility_annual_pct")) or _f(s.get("volatility_pct")))
        vol = vol / 100 if vol is not None else DEFAULT_VOL.get(atype, 0.25)
        vol_assumed = (m or {}).get("volatility_annual_pct") is None and s.get("volatility_pct") is None
        a_atr = _f((m or {}).get("atr_14")) or price * vol / math.sqrt(252) * 1.4
        assets.append({
            "key": c.get("yahoo") or c["ref"], "ref": c["ref"], "yahoo": c.get("yahoo") if m else None,
            "name": (m or {}).get("name") or s.get("name"), "platform": c.get("platform") or platform or "",
            "type": atype, "price": price, "ccy": ccy, "vol": max(vol, 0.005), "vol_assumed": vol_assumed,
            "beta": _f((m or {}).get("beta")), "rsi": _f((m or {}).get("rsi_14")), "atr": a_atr,
            "ret6m": _f((m or {}).get("return_6m_pct")),
            "fee_pct": _f(s.get("fee_pct")) or 0.0, "fee_fixed": _f(s.get("fee_fixed")) or 0.0,
            "fractional": allow_fractional and s.get("fractional") is not False,
            "min_inv": _f(s.get("min_investment")) or 0.0, "rationale": [],
        })

    # Filtro por perfil: volatilidad máxima.
    if P["max_vol"] is not None:
        keep = [a for a in assets if a["vol"] <= P["max_vol"]]
        if keep:
            for a in assets:
                if a not in keep:
                    excluded.append({"asset": a["ref"], "reason": f"Volatilidad {a['vol'] * 100:.0f} % anual: demasiado "
                                     f"alta para un perfil {profile} (máx. {P['max_vol'] * 100:.0f} %)."})
            assets = keep
        elif assets:
            warnings.append(f"Todos los candidatos superan la volatilidad recomendada para un perfil {profile}; "
                            "se calculó igual, pero considera activos más estables.")
    if not assets:
        raise EngineError("Ningún candidato es utilizable. Motivos: " +
                          "; ".join(f"{e['asset']}: {e['reason']}" for e in excluded))

    # Tipo de cambio: unidades de la moneda del activo por 1 unidad local.
    fx: dict[str, float] = {}
    for a in assets:
        if a["ccy"] not in fx:
            fx[a["ccy"]] = fx_multiplier(local, a["ccy"])
    try:
        usd_per_local = fx_multiplier(local, "USD")
    except Exception:
        usd_per_local = None

    # Puntaje: inverso de la volatilidad (más volátil → menos peso), según perfil.
    for a in assets:
        sc = 1.0 / (a["vol"] ** P["vol_exp"])
        a["rationale"].append(f"Volatilidad {a['vol'] * 100:.0f} % anual" + (" (estimada por tipo de activo)" if a["vol_assumed"] else "")
                              + (f" → peso base ∝ 1/vol^{P['vol_exp']:g}" if P["vol_exp"] else " → peso base igual para todos"))
        if a["vol"] < 0.08 and P["low_vol_pen"] < 1:
            sc *= P["low_vol_pen"]
            a["rationale"].append(f"Muy estable (tipo renta fija o caja): peso ×{P['low_vol_pen']} — "
                                  "no ayuda al objetivo de crecimiento del perfil agresivo")
        if P["beta_cap"] and a["beta"] is not None and a["beta"] > P["beta_cap"]:
            sc *= P["beta_pen"]
            a["rationale"].append(f"Beta {a['beta']:.2f} > {P['beta_cap']}: peso ×{P['beta_pen']} (perfil {profile})")
        if a["rsi"] is not None and a["rsi"] >= 70 and P["rsi_pen"] < 1:
            sc *= P["rsi_pen"]
            a["rationale"].append(f"RSI {a['rsi']:.0f} (sobrecompra): peso ×{P['rsi_pen']}")
        if P["momentum"] and a["ret6m"] is not None:
            tilt = 1 + P["momentum"] * max(-0.3, min(0.6, a["ret6m"] / 100))
            sc *= tilt
            a["rationale"].append(f"Tendencia 6 meses {a['ret6m']:+.0f} %: peso ×{tilt:.2f}")
        if a["fee_pct"]:
            a["rationale"].append(f"Comisión {a['fee_pct']:g} % incluida en el costo")
        a["score"] = sc

    # Lo que ya tienes: no pasar el máximo por activo contando tu portafolio.
    positions = db.get_positions()
    existing: dict[str, float] = {}
    existing_total = 0.0
    if positions:
        ptk = sorted({p["ticker"] for p in positions if p["ticker"] not in metrics and _is_ticker(p["ticker"])})
        extra = {m["ticker"]: m for m in (get_market_data(ptk, "1mo")["results"] if ptk else []) if m.get("ok")}
        for p in positions:
            m = metrics.get(p["ticker"]) or extra.get(p["ticker"])
            px = _f((m or {}).get("price")) or p["avg_price"]
            pccy = ((m or {}).get("currency") or p["currency"] or local).upper()
            try:
                val_local = p["quantity"] * px / fx_multiplier(local, pccy)
            except Exception:
                continue
            existing_total += val_local
            existing[p["ticker"]] = existing.get(p["ticker"], 0.0) + val_local
    n = len(assets)
    max_w = P["max_weight"]
    if n * max_w < 1:
        # Pocos activos: se sube el tope lo justo para invertir todo, dejando
        # margen para que el perfil siga decidiendo el reparto.
        max_w = min(1.0, 1.0 / n + 0.15)
        warnings.append(f"Con solo {n} activo(s) la diversificación es baja: cada uno puede llegar al "
                        f"{max_w * 100:.0f} % del total. Considera agregar más.")
    grand = existing_total + budget
    caps = {}
    for a in assets:
        have = existing.get(a["yahoo"] or a["key"], 0.0)
        caps[a["key"]] = max(0.0, min(budget, max_w * grand - have))
        if have and caps[a["key"]] <= 0:
            excluded.append({"asset": a["ref"], "reason": f"Ya tienes {have / grand * 100:.0f} % de tu portafolio "
                             f"(contando esta compra) en este activo; el máximo para tu perfil es "
                             f"{max_w * 100:.0f} %. No se compra más para no concentrar."})
        elif have:
            pct = have / grand * 100
            a["rationale"].append(f"Ya tienes {pct:.1f} % del total en este activo: la compra se limita para no "
                                  f"pasar el {max_w * 100:.0f} %")
    targets, unplaced = waterfill({a["key"]: a["score"] for a in assets}, caps, budget)
    if unplaced > 0.01 * budget:
        warnings.append(f"{unplaced:,.{nd_local}f} {local} quedan sin asignar porque los candidatos ya llegaron "
                        f"al máximo por activo ({max_w * 100:.0f} %). Agrega más activos para diversificar.")

    # Unidades exactas (con comisiones) sin pasarse del presupuesto.
    def unit_cost_local(a, units: float, first: bool) -> float:
        cost_asset = units * a["price"] * (1 + a["fee_pct"] / 100) + (a["fee_fixed"] if first else 0.0)
        return cost_asset / fx[a["ccy"]]

    state: dict[str, dict[str, float]] = {}
    remaining = budget
    for a in assets:
        # Tope en dinero «redondo» hacia abajo: así la suma de costos (redondeados
        # hacia arriba) nunca pasa del presupuesto.
        tgt = _floor(min(targets.get(a["key"], 0.0), remaining), nd_local)
        u, cost = 0.0, 0.0
        if tgt > 0:
            per = a["price"] * (1 + a["fee_pct"] / 100)
            raw = max(0.0, (tgt * fx[a["ccy"]] - a["fee_fixed"]) / per) * (1 - 1e-12)
            step = 10 ** -6 if a["fractional"] else 1.0
            u = _floor(raw, 6) if a["fractional"] else float(math.floor(raw))
            cost = _ceil(unit_cost_local(a, u, True), nd_local) if u > 0 else 0.0
            for _ in range(50):
                if u <= 0 or cost <= tgt + 1e-9:
                    break
                u = max(0.0, round(u - step, 6))
                cost = _ceil(unit_cost_local(a, u, True), nd_local) if u > 0 else 0.0
            if u > 0 and a["min_inv"] and u * a["price"] < a["min_inv"]:
                warnings.append(f"{a['ref']}: el monto ({tgt:,.{nd_local}f} {local}) no llega al mínimo de "
                                f"{a['min_inv']:,.2f} {a['ccy']}.")
                u, cost = 0.0, 0.0
        state[a["key"]] = {"units": u, "cost": cost}
        remaining -= cost

    # Sin fracciones sobra plata: se compra de a una unidad donde más falta, sin pasar topes.
    if any(not a["fractional"] for a in assets):
        while True:
            best, best_gap = None, 0.0
            for a in assets:
                if a["fractional"]:
                    continue
                st = state[a["key"]]
                add = _ceil(unit_cost_local(a, st["units"] + 1, True), nd_local) - st["cost"]
                if add > remaining + 1e-9 or st["cost"] + add > caps[a["key"]] * 1.0001 + 1e-9:
                    continue
                if a["min_inv"] and (st["units"] + 1) * a["price"] < a["min_inv"]:
                    continue
                gap = targets.get(a["key"], 0.0) - st["cost"]
                if best is None or gap > best_gap:
                    best, best_gap = a, gap
            if best is None:
                break
            st = state[best["key"]]
            new_cost = _ceil(unit_cost_local(best, st["units"] + 1, True), nd_local)
            remaining -= new_cost - st["cost"]
            st["units"] += 1
            st["cost"] = new_cost
        for a in assets:
            if not a["fractional"] and state[a["key"]]["units"] == 0 and targets.get(a["key"], 0) > 0:
                warnings.append(f"{a['ref']}: no alcanza para 1 unidad ({a['price']:,.2f} {a['ccy']}) dentro del "
                                f"límite por activo. Activa las fracciones o sube el presupuesto.")

    # Líneas, stop-loss y objetivo.
    lines: list[PlanLine] = []
    invested = sum(s["cost"] for s in state.values())
    for a in assets:
        st = state[a["key"]]
        if st["units"] <= 0:
            continue
        price = a["price"]
        sl = max(price - P["sl_atr"] * a["atr"], price * (1 - P["sl_max"]))
        tp = price + P["rr"] * (price - sl)
        fees_asset = st["units"] * price * a["fee_pct"] / 100 + a["fee_fixed"]
        nd_asset = 4 if price < 10 else 2
        if a["type"] in ("fondo_mutuo", "deposito", "bono"):
            a["rationale"].append("Stop-loss y objetivo son referencias: en fondos y renta fija se evalúa por "
                                  "plazo, no con órdenes automáticas")
        have = existing.get(a["yahoo"] or a["key"], 0.0)
        tw = targets.get(a["key"], 0.0)
        if tw and st["cost"] > tw * 1.5 and st["cost"] > budget * 0.1:
            warnings.append(f"{a['ref']} recibió más de lo previsto ({st['cost'] / budget * 100:.0f} % en vez de "
                            f"{tw / budget * 100:.0f} %) porque otros activos no alcanzaban en unidades enteras.")
        lines.append(PlanLine(
            asset=a["yahoo"] or a["name"] or a["ref"], ref=a["ref"], name=a["name"], platform=a["platform"], asset_type=a["type"], asset_currency=a["ccy"],
            price=round(price, nd_asset), units=round(st["units"], 6),
            amount_asset_ccy=round(st["units"] * price, 2), amount_local=st["cost"],
            amount_usd=round(st["cost"] * usd_per_local, 2) if usd_per_local else None,
            fees_local=_ceil(fees_asset / fx[a["ccy"]], nd_local) if fees_asset else 0.0,
            weight_pct=round(st["cost"] / invested * 100, 2) if invested else 0.0,
            target_weight_pct=round(targets.get(a["key"], 0) / budget * 100, 2),
            portfolio_weight_pct=round((have + st["cost"]) / (existing_total + invested) * 100, 2)
            if existing_total + invested else None,
            stop_loss=round(sl, nd_asset), stop_loss_pct=round((sl / price - 1) * 100, 2),
            take_profit=round(tp, nd_asset), take_profit_pct=round((tp / price - 1) * 100, 2),
            risk_if_stopped_local=round(st["units"] * (price - sl) / fx[a["ccy"]], nd_local),
            volatility_annual_pct=round(a["vol"] * 100, 2), beta=_r(a["beta"]), rationale=a["rationale"],
        ))
    if not lines:
        raise EngineError("Con este presupuesto no alcanza para comprar ninguno de los candidatos. " +
                          " ".join(warnings))

    # Volatilidad esperada del conjunto (con correlaciones reales cuando hay históricos).
    w = {l.asset: l.amount_local / invested for l in lines}
    ytk = [l.asset for l in lines if l.asset in hist]
    var = 0.0
    if ytk:
        rets = pd.concat({t: hist[t]["Close"].pct_change() for t in ytk}, axis=1).dropna().tail(252)
        if len(rets) >= 30:
            cov = rets.cov().values * 252
            wv = np.array([w[t] for t in ytk])
            var += float(wv @ cov @ wv)
        else:
            var += sum((w[t] * next(a["vol"] for a in assets if a["key"] == t)) ** 2 for t in ytk)
    for l in lines:
        if l.asset not in ytk:
            var += (w[l.asset] * (l.volatility_annual_pct or 0) / 100) ** 2
    if len({l.asset_currency for l in lines} | {local}) > 1:
        warnings.append("Parte del plan está en otra moneda: el tipo de cambio también sube o baja su valor "
                        f"en {local}.")
    if any(a["vol_assumed"] for a in assets):
        warnings.append("Algunas volatilidades son estimadas por tipo de activo (la web no las mostraba).")

    plan = AllocationPlan(
        plan_id=uuid.uuid4().hex[:10], total_budget=round(budget, nd_local), currency=local,
        risk_profile=profile, allow_fractional=allow_fractional, lines=lines,
        total_invested_local=round(invested, nd_local),
        total_fees_local=round(sum(l.fees_local for l in lines), nd_local),
        cash_left_local=round(budget - invested, nd_local),
        total_invested_usd=round(invested * usd_per_local, 2) if usd_per_local else None,
        usd_per_local=float(f"{usd_per_local:.10g}") if usd_per_local else None,
        fx_rates={f"{local}->{k}": float(f"{v:.10g}") for k, v in fx.items() if k != local},
        expected_volatility_pct=round(math.sqrt(max(var, 0)) * 100, 2),
        max_loss_if_all_stops_local=round(sum(l.risk_if_stopped_local or 0 for l in lines), nd_local),
        excluded=excluded, warnings=warnings,
        method=(f"Perfil {profile}: peso ∝ 1/volatilidad^{P['vol_exp']:g}, ajustado por beta, RSI y tendencia; "
                f"máximo {max_w * 100:.0f} % por activo contando tu portafolio actual; unidades "
                f"{'fraccionadas' if allow_fractional else 'enteras'} con comisiones incluidas; stop-loss = "
                f"precio − {P['sl_atr']:g}×ATR14 (máx. −{P['sl_max'] * 100:.0f} %), objetivo = "
                f"{P['rr']:g}× el riesgo."),
    )
    assert plan.total_invested_local <= plan.total_budget + 10 ** -nd_local, "el plan se pasó del presupuesto"
    data = plan.model_dump()
    db.save_plan(data)
    return data


# ─── Revisión de recomendaciones anteriores ──────────────────────────────────

def review_recommendations(limit: int = 5) -> dict[str, Any]:
    plans = db.list_plans(max(1, min(20, int(limit or 5))))
    if not plans:
        return {"plans": [], "note": "Todavía no hay planes guardados."}
    tks = sorted({l["asset"] for p in plans for l in p["lines"] if _is_ticker(l["asset"])})
    hist = fetch_history(tks, "1y") if tks else {}
    out = []
    for p in plans:
        since = pd.Timestamp(p["created_at"][:10])
        rows, pl_local = [], 0.0
        for l in p["lines"]:
            df = hist.get(l["asset"])
            if df is None or df.empty:
                rows.append({"asset": l["asset"], "status": "sin datos de mercado (activo leído de la web)"})
                continue
            after = df[df.index >= since]
            cur = _f(df["Close"].iloc[-1])
            ch = (cur / l["price"] - 1) * 100
            hit_sl = bool(l.get("stop_loss") and not after.empty and _f(after["Low"].min()) <= l["stop_loss"])
            hit_tp = bool(l.get("take_profit") and not after.empty and _f(after["High"].max()) >= l["take_profit"])
            fxm = l["amount_asset_ccy"] / l["amount_local"] if l["amount_local"] else 1
            gain = l["units"] * (cur - l["price"]) / fxm if fxm else 0
            pl_local += gain
            rows.append({"asset": l["asset"], "price_then": l["price"], "price_now": round(cur, 4),
                         "change_pct": round(ch, 2), "gain_local": round(gain, money_decimals(p["currency"])),
                         "hit_stop_loss": hit_sl, "hit_take_profit": hit_tp})
        out.append({"plan_id": p["plan_id"], "created_at": p["created_at"], "risk_profile": p["risk_profile"],
                    "invested_local": p["total_invested_local"], "currency": p["currency"],
                    "result_local": round(pl_local, money_decimals(p["currency"])),
                    "result_pct": round(pl_local / p["total_invested_local"] * 100, 2) if p["total_invested_local"] else None,
                    "lines": rows})
    return {"plans": out, "note": "Resultados con precios de hoy, sin contar comisiones de venta ni cambios de "
                                  "tipo de cambio posteriores. Si se tocó un stop-loss, la posición podría haberse "
                                  "vendido ese día."}
