"""Modelos Pydantic: validan todo lo que entra y sale del servidor.

Los números que el agente copia de una web (vía playwright-mcp) suelen venir
como texto con formato local: «US$ 1.234,56», «12.300», «1,5 %». ``parse_number``
los convierte a float sin adivinar a ciegas (ver sus reglas).
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

RiskProfile = Literal["conservador", "moderado", "agresivo"]
AssetType = Literal["accion", "etf", "fondo_mutuo", "cripto", "bono", "deposito", "otro"]

VALID_PERIODS = ("1mo", "3mo", "6mo", "1y", "2y", "5y", "ytd", "max")

_RISK_ALIASES = {
    "conservador": "conservador", "conservadora": "conservador", "conservative": "conservador",
    "bajo": "conservador", "low": "conservador", "prudente": "conservador",
    "moderado": "moderado", "moderada": "moderado", "moderate": "moderado", "medio": "moderado",
    "balanceado": "moderado", "equilibrado": "moderado", "balanced": "moderado",
    "agresivo": "agresivo", "agresiva": "agresivo", "aggressive": "agresivo", "alto": "agresivo",
    "high": "agresivo", "arriesgado": "agresivo",
}

_TYPE_ALIASES = {
    "accion": "accion", "acción": "accion", "acciones": "accion", "stock": "accion", "equity": "accion",
    "etf": "etf", "fondo": "fondo_mutuo", "fondo mutuo": "fondo_mutuo", "fondo_mutuo": "fondo_mutuo",
    "fondos mutuos": "fondo_mutuo", "mutual fund": "fondo_mutuo", "fund": "fondo_mutuo",
    "cripto": "cripto", "crypto": "cripto", "criptomoneda": "cripto",
    "bono": "bono", "bond": "bono", "renta fija": "bono",
    "deposito": "deposito", "depósito": "deposito", "deposito a plazo": "deposito", "dap": "deposito",
}

# Decimales con que se expresa el dinero de cada moneda.
CURRENCY_DECIMALS = {"CLP": 0, "JPY": 0, "KRW": 0, "COP": 0, "PYG": 0, "ISK": 0, "VND": 0}


def money_decimals(currency: str) -> int:
    return CURRENCY_DECIMALS.get((currency or "").upper(), 2)


def normalize_risk(value: str) -> RiskProfile:
    key = (value or "").strip().lower()
    if key not in _RISK_ALIASES:
        raise ValueError(f"Perfil de riesgo no válido: «{value}». Usa conservador, moderado o agresivo.")
    return _RISK_ALIASES[key]  # type: ignore[return-value]


def normalize_currency(value: str) -> str:
    v = re.sub(r"[^A-Za-z]", "", value or "").upper()
    aliases = {"US": "USD", "USS": "USD", "DOLAR": "USD", "DOLARES": "USD", "PESO": "CLP", "PESOS": "CLP",
               "EURO": "EUR", "EUROS": "EUR"}
    v = aliases.get(v, v)
    if not re.fullmatch(r"[A-Z]{3}", v):
        raise ValueError(f"Moneda no válida: «{value}» (usa el código ISO de 3 letras, p. ej. CLP, USD, MXN, EUR).")
    return v


def parse_number(value: Any) -> Optional[float]:
    """«US$ 1.234,56» → 1234.56 · «12.300» → 12300 · «1,5 %» → 1.5 · 0.25 → 0.25.

    Reglas: si hay punto y coma, el último que aparece es el decimal. Con un
    solo tipo de separador repetido en grupos de 3 cifras («1.234.567»,
    «12.300», «1,234»), son miles. En cualquier otro caso es el decimal."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    s = str(value).strip()
    if not s or s.lower() in ("-", "—", "n/a", "na", "nd", "s/i", "none", "null"):
        return None
    neg = s.startswith("-") or s.startswith("(") or "−" in s
    s = re.sub(r"[^\d.,]", "", s)
    if not s or not re.search(r"\d", s):
        return None
    if "." in s and "," in s:
        dec = "." if s.rfind(".") > s.rfind(",") else ","
        thou = "," if dec == "." else "."
        s = s.replace(thou, "").replace(dec, ".")
    elif "," in s:
        s = s.replace(",", "") if re.fullmatch(r"\d{1,3}(,\d{3})+", s) else s.replace(",", ".")
    elif "." in s:
        if re.fullmatch(r"\d{1,3}(\.\d{3})+", s):
            s = s.replace(".", "")
    try:
        n = float(s)
    except ValueError:
        return None
    return -n if neg else n


def _num(v):
    n = parse_number(v)
    return n


# ─── Activos leídos de una web (puente con playwright-mcp) ───────────────────

class ScrapedAsset(BaseModel):
    """Un activo tal como el agente lo leyó en la web de una plataforma."""
    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    symbol: Optional[str] = Field(None, alias="ticker", description="Ticker si lo tiene (AAPL, SPY, SQM-B.SN)")
    name: Optional[str] = Field(None, description="Nombre visible (p. ej. «Risky Norris»)")
    asset_type: AssetType = "otro"
    price: Optional[float] = Field(None, description="Precio o valor cuota actual")
    currency: Optional[str] = None
    fee_pct: Optional[float] = Field(None, description="Comisión por compra, en %")
    fee_fixed: Optional[float] = Field(None, description="Comisión fija por operación, en la moneda del activo")
    management_fee_pct: Optional[float] = Field(None, description="Costo anual de administración (TAC/expense ratio) en %")
    fractional: Optional[bool] = Field(None, description="¿Se pueden comprar fracciones?")
    min_investment: Optional[float] = Field(None, description="Monto mínimo de inversión, en la moneda del activo")
    available: bool = True
    return_1y_pct: Optional[float] = None
    volatility_pct: Optional[float] = Field(None, description="Volatilidad anual en % si la plataforma la muestra")
    risk_level: Optional[int] = Field(None, description="Nivel de riesgo que muestra la plataforma (p. ej. 1 a 7)")
    url: Optional[str] = None
    notes: Optional[str] = None

    @field_validator("price", "fee_pct", "fee_fixed", "management_fee_pct", "min_investment",
                     "return_1y_pct", "volatility_pct", mode="before")
    @classmethod
    def _numbers(cls, v):
        return _num(v)

    @field_validator("risk_level", mode="before")
    @classmethod
    def _risk_level(cls, v):
        n = _num(v)
        return int(n) if n is not None else None

    @field_validator("asset_type", mode="before")
    @classmethod
    def _type(cls, v):
        if v is None:
            return "otro"
        return _TYPE_ALIASES.get(str(v).strip().lower(), str(v).strip().lower() if str(v).strip().lower()
                                 in ("accion", "etf", "fondo_mutuo", "cripto", "bono", "deposito") else "otro")

    @field_validator("currency", mode="before")
    @classmethod
    def _ccy(cls, v):
        if v in (None, ""):
            return None
        s = str(v).strip()
        if s in ("$",):
            return None
        if s.upper() in ("US$", "USD$", "U$S"):
            return "USD"
        return normalize_currency(s)

    @field_validator("fractional", "available", mode="before")
    @classmethod
    def _bool(cls, v):
        if isinstance(v, str):
            t = v.strip().lower()
            if t in ("si", "sí", "yes", "true", "1", "disponible", "y"):
                return True
            if t in ("no", "false", "0", "n", "no disponible"):
                return False
        return v

    @field_validator("symbol", mode="before")
    @classmethod
    def _sym(cls, v):
        if v in (None, ""):
            return None
        return re.sub(r"\s+", "", str(v)).upper()

    @model_validator(mode="after")
    def _need_id(self):
        if not self.symbol and not (self.name or "").strip():
            raise ValueError("cada activo necesita «symbol»/«ticker» o «name»")
        if self.price is not None and self.price <= 0:
            raise ValueError("el precio debe ser mayor que 0")
        for f in ("fee_pct", "management_fee_pct"):
            val = getattr(self, f)
            if val is not None and not (0 <= val < 50):
                raise ValueError(f"{f} fuera de rango (0–50 %)")
        return self

    @property
    def key(self) -> str:
        return self.symbol or (self.name or "").strip().lower()


# ─── Portafolio ──────────────────────────────────────────────────────────────

class Position(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    ticker: str = Field(..., alias="symbol")
    quantity: float = Field(..., ge=0, alias="cantidad")
    avg_price: float = Field(..., ge=0, alias="precio_promedio")
    platform: str = Field("", alias="plataforma")
    currency: str = Field("USD", alias="moneda")
    notes: Optional[str] = None

    @field_validator("quantity", "avg_price", mode="before")
    @classmethod
    def _numbers(cls, v):
        n = _num(v)
        if n is None:
            raise ValueError("número no válido")
        return n

    @field_validator("ticker", mode="before")
    @classmethod
    def _ticker(cls, v):
        s = re.sub(r"\s+", "", str(v or "")).upper()
        if not s:
            raise ValueError("falta el ticker")
        return s

    @field_validator("platform", mode="before")
    @classmethod
    def _platform(cls, v):
        return str(v or "").strip()

    @field_validator("currency", mode="before")
    @classmethod
    def _ccy(cls, v):
        return normalize_currency(str(v or "USD"))


# ─── Datos de mercado y plan ─────────────────────────────────────────────────

class TickerMetrics(BaseModel):
    ticker: str
    ok: bool = True
    error: Optional[str] = None
    name: Optional[str] = None
    quote_type: Optional[str] = None
    currency: Optional[str] = None
    price: Optional[float] = None
    change_pct_1d: Optional[float] = None
    high_52w: Optional[float] = None
    low_52w: Optional[float] = None
    pct_from_52w_high: Optional[float] = None
    avg_volume_20d: Optional[float] = None
    pe_ratio: Optional[float] = None
    forward_pe: Optional[float] = None
    dividend_yield_pct: Optional[float] = None
    beta: Optional[float] = None
    beta_source: Optional[str] = None
    sma_20: Optional[float] = None
    sma_50: Optional[float] = None
    sma_200: Optional[float] = None
    rsi_14: Optional[float] = None
    atr_14: Optional[float] = None
    atr_pct: Optional[float] = None
    volatility_annual_pct: Optional[float] = None
    return_period_pct: Optional[float] = None
    return_6m_pct: Optional[float] = None
    max_drawdown_1y_pct: Optional[float] = None
    trend: Optional[str] = None
    signals: list[str] = Field(default_factory=list)
    source: Optional[str] = None
    as_of: Optional[str] = None


class PlanLine(BaseModel):
    asset: str
    ref: str = ""
    name: Optional[str] = None
    platform: str = ""
    asset_type: str = "accion"
    asset_currency: str
    price: float
    units: float
    amount_asset_ccy: float
    amount_local: float
    amount_usd: Optional[float] = None
    fees_local: float = 0.0
    weight_pct: float
    target_weight_pct: float
    portfolio_weight_pct: Optional[float] = None
    stop_loss: Optional[float] = None
    stop_loss_pct: Optional[float] = None
    take_profit: Optional[float] = None
    take_profit_pct: Optional[float] = None
    risk_if_stopped_local: Optional[float] = None
    volatility_annual_pct: Optional[float] = None
    beta: Optional[float] = None
    rationale: list[str] = Field(default_factory=list)


class AllocationPlan(BaseModel):
    plan_id: str
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat(timespec="seconds"))
    total_budget: float
    currency: str
    risk_profile: RiskProfile
    allow_fractional: bool
    lines: list[PlanLine]
    total_invested_local: float
    total_fees_local: float
    cash_left_local: float
    total_invested_usd: Optional[float] = None
    usd_per_local: Optional[float] = None
    fx_rates: dict[str, float] = Field(default_factory=dict)
    expected_volatility_pct: Optional[float] = None
    max_loss_if_all_stops_local: Optional[float] = None
    excluded: list[dict[str, str]] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    method: str = ""
    disclaimer: str = ("Cálculo educativo e informativo, no es asesoría financiera personalizada. "
                       "Los precios cambian y las inversiones pueden perder valor.")
