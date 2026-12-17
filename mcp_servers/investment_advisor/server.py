"""investment-advisor-mcp — cerebro analítico para revisar y recomendar inversiones.

Trabaja JUNTO a ``playwright-mcp``: este servidor no navega. El agente usa
playwright-mcp para abrir brokers y webs (Yahoo Finance, Investing, Racional,
Fintual, Interactive Brokers…), y le pasa a este servidor lo que leyó; aquí se
calculan los números exactos (indicadores, tipo de cambio, cantidades,
stop-loss) y se genera el reporte. Ver AGENT_WORKFLOW.md.

Uso: python server.py   (MCP por stdio)
"""

from __future__ import annotations

import json
import logging
import os
import sys
from typing import Any, Optional, Union

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from mcp.server.fastmcp import FastMCP  # noqa: E402
from pydantic import ValidationError  # noqa: E402

try:
    from . import database as db, finance_engine as fe, platforms as pf, report_builder as rb  # noqa: E402
    from .models import Position, ScrapedAsset  # noqa: E402
except ImportError:
    import database as db  # type: ignore  # noqa: E402
    import finance_engine as fe  # type: ignore  # noqa: E402
    import platforms as pf  # type: ignore  # noqa: E402
    import report_builder as rb  # type: ignore  # noqa: E402
    from models import Position, ScrapedAsset  # type: ignore  # noqa: E402

logging.basicConfig(stream=sys.stderr, level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
for _n in ("yfinance", "httpx", "httpcore", "urllib3", "peewee"):
    logging.getLogger(_n).setLevel(logging.CRITICAL)

mcp = FastMCP("investment-advisor-mcp", instructions=(
    "Cerebro analítico de inversiones (no navega: para webs usa playwright-mcp). Flujo: 1) entiende objetivo, "
    "presupuesto, moneda, plazo y perfil de riesgo; 2) manage_portfolio get; 3) get_fx_rate si la moneda del "
    "presupuesto no es la de los activos; 4) get_market_data de los candidatos; 5) si el usuario usa una plataforma "
    "concreta, check_platform (Fintual, Racional, trii, XTB); para otras, o lo que no traiga, léelo con playwright-mcp "
    "y pásalo con ingest_web_scraped_assets; 6) calculate_allocation_plan; 7) generate_investment_report. Nunca inventes "
    "cifras: usa las de estas herramientas. Nunca compres ni vendas por el usuario ni escribas sus claves: él "
    "ejecuta las órdenes. Aclara siempre que es información educativa, no asesoría financiera personalizada."))


def _err(e: Exception) -> dict[str, Any]:
    if isinstance(e, ValidationError):
        msgs = [f"{'.'.join(str(x) for x in err['loc'])}: {err['msg']}" for err in e.errors()[:8]]
        return {"ok": False, "error": "Datos no válidos — " + "; ".join(msgs)}
    return {"ok": False, "error": str(e) or type(e).__name__}


def _jsonish(v: Any) -> Any:
    if isinstance(v, str):
        s = v.strip()
        if s[:1] in "[{":
            return json.loads(s)
    return v


@mcp.tool()
def get_market_data(tickers: Union[list[str], str], period: str = "3mo") -> dict[str, Any]:
    """Datos de mercado EXACTOS de uno o varios tickers (Yahoo Finance): precio actual, variación diaria %,
    máximo/mínimo de 52 semanas, volumen promedio, PER, rentabilidad por dividendo, beta, SMA 20/50/200,
    RSI 14, ATR 14, volatilidad anual, rentabilidad del periodo y de 6 meses, caída máxima de 1 año,
    tendencia y señales en lenguaje simple.

    Cuándo usarla: SIEMPRE antes de opinar sobre un activo o de calcular un plan; nunca calcules indicadores
    de cabeza. Úsala en vez de leer precios con playwright-mcp cuando el activo cotiza en Yahoo.

    Cuándo usar playwright-mcp PRIMERO: si no conoces el ticker exacto (búscalo en finance.yahoo.com o
    investing.com) o si el activo NO cotiza en Yahoo (fondos mutuos chilenos, fondos de Fintual, depósitos):
    en ese caso lee sus datos en la web y usa ingest_web_scraped_assets.

    tickers: lista como ["AAPL", "VOO", "SQM-B.SN"]. Sufijos: .SN Chile, .MX México, .SA Brasil, .L Londres,
    BTC-USD cripto. Máximo 25. Los tickers inválidos vuelven con ok=false y el motivo (el resto sigue).
    period: 1mo, 3mo, 6mo, 1y, 2y, 5y, ytd o max (para la rentabilidad del periodo; los indicadores usan
    siempre suficiente historia)."""
    try:
        return {"ok": True, **fe.get_market_data(_jsonish(tickers), period)}
    except Exception as e:  # noqa: BLE001
        return _err(e)


@mcp.tool()
def get_fx_rate(base_currency: str = "USD", target_currency: str = "CLP") -> dict[str, Any]:
    """Tipo de cambio en tiempo real (Yahoo Finance; respaldo open.er-api.com). Para USD/CLP incluye además
    el dólar observado del Banco Central de Chile como referencia.

    Cuándo usarla: antes de convertir un presupuesto en moneda local (CLP, MXN, EUR, COP…) a la moneda de los
    activos o viceversa, y para explicar montos al usuario. calculate_allocation_plan ya la usa por dentro.
    Si el usuario pregunta por el tipo de cambio de SU plataforma (que suele cobrar un margen), léelo con
    playwright-mcp en esa web y compáralo con este.

    Devuelve rate (1 base = rate target), inverse, source y as_of."""
    try:
        return {"ok": True, **fe.get_fx_rate(base_currency, target_currency)}
    except Exception as e:  # noqa: BLE001
        return _err(e)


@mcp.tool()
def ingest_web_scraped_assets(platform_name: str, raw_assets_json: Union[str, list, dict]) -> dict[str, Any]:
    """Puente con playwright-mcp: recibe lo que el agente LEYÓ en la web de una plataforma y lo guarda
    validado para el análisis (vigente 24 h).

    Flujo: 1) con playwright-mcp abre la plataforma (el usuario inicia sesión él mismo si hace falta; tú nunca
    escribas claves), 2) lee del DOM/snapshot los datos de cada activo, 3) llama a esta herramienta con un JSON.
    Úsala para: fondos mutuos y fondos que no están en Yahoo (Fintual, fondos de bancos), comisiones de la
    plataforma, si permite acciones fraccionadas, monto mínimo, si un ticker está disponible o no.

    raw_assets_json: lista de objetos (o {"assets": [...]}) con campos:
      symbol/ticker (si tiene), name, asset_type (accion, etf, fondo_mutuo, cripto, bono, deposito, otro),
      price, currency, fee_pct (comisión por compra %), fee_fixed, management_fee_pct (costo anual %),
      fractional (true/false), min_investment, available (true/false), return_1y_pct, volatility_pct,
      risk_level, url, notes.
    Los números pueden venir como texto de la web («US$ 1.234,56», «12.300», «0,25 %»): se normalizan.
    Copia los valores tal como aparecen; no los inventes ni los estimes.

    Luego, en calculate_allocation_plan, referencia estos activos como "plataforma:nombre" (p. ej.
    "fintual:Risky Norris") o por su ticker con platform="racional"."""
    try:
        plat = (platform_name or "").strip()
        if not plat:
            raise ValueError("Falta platform_name (p. ej. «Racional», «Fintual»).")
        raw = _jsonish(raw_assets_json)
        if isinstance(raw, dict):
            raw = raw.get("assets") or raw.get("activos") or [raw]
        if not isinstance(raw, list) or not raw:
            raise ValueError("raw_assets_json debe ser una lista de activos.")
        ok, rejected = [], []
        for i, item in enumerate(raw[:200]):
            try:
                a = ScrapedAsset.model_validate(item)
                ok.append(a.model_dump(exclude_none=True))
            except ValidationError as e:
                rejected.append({"index": i, "item": str(item)[:120],
                                 "error": "; ".join(err["msg"] for err in e.errors()[:3])})
        if ok:
            db.save_scraped(plat, ok)
        db.purge_scraped()
        return {"ok": bool(ok), "platform": plat, "saved": len(ok), "rejected": rejected, "assets": ok,
                "next": "Usa estos activos en calculate_allocation_plan como "
                        f"\"{plat.lower()}:<nombre o ticker>\" o pasando platform=\"{plat}\"."}
    except Exception as e:  # noqa: BLE001
        return _err(e)


@mcp.tool()
def check_platform(platform: Optional[str] = None, assets: Optional[Union[list[str], str]] = None) -> dict[str, Any]:
    """Conexión con Fintual, Racional, trii y XTB: datos públicos, comisiones y cómo leer la cartera del usuario.

    Cuándo usarla: SIEMPRE que el usuario nombre una de esas plataformas, antes de abrir su web. Ejemplos:
      «¿está VOO en Racional?»        → platform="Racional", assets=["VOO"]
      «¿cuánto rinde Risky Norris?»   → platform="Fintual", assets=["Risky Norris"]
      «¿qué fondos tiene Fintual?»    → platform="Fintual"
      «¿dónde me conviene comprar?»   → sin platform: compara las cuatro
      «revisa mi cartera de XTB»      → platform="XTB" y sigue how_to_read_portfolio

    Trae en vivo: Fintual (valor cuota, rentabilidad 1 mes/1 año/5 años, volatilidad, costos) y Racional
    (disponible o no y comisión; el precio pídelo a get_market_data). De trii y XTB solo las comisiones: la disponibilidad NO queda
    verificada, dilo. Lo leído se guarda 24 h, así que después puedes usar calculate_allocation_plan con
    platform="Racional" o candidatos como "fintual:Risky Norris", sin ingest_web_scraped_assets.

    Las comisiones traen fees_checked (fecha de verificación) y fees_source: menciónalas al comparar costos.
    assets: tickers de Yahoo (["VOO", "BRK-B"]) o nombres de fondos. Máximo 25."""
    try:
        raw = _jsonish(assets)
        if isinstance(raw, str):
            raw = [x for x in raw.replace(";", ",").split(",")]
        res = pf.check(platform, raw)
        if res.get("assets"):
            rows = [ScrapedAsset.model_validate(a).model_dump(exclude_none=True)
                    for a in pf.to_store(pf.key_for(platform), res["assets"])]
            db.save_scraped(res["platform"], rows)
            db.purge_scraped()
        return {"ok": True, **res}
    except Exception as e:  # noqa: BLE001
        return _err(e)


@mcp.tool()
def manage_portfolio(action: str, asset_data: Optional[Union[dict, list, str]] = None) -> dict[str, Any]:
    """Portafolio actual del usuario (SQLite local), para no sobreconcentrar al recomendar compras.

    action:
      "get"    → posiciones con su valor de hoy, ganancia/pérdida y peso de cada una (y alertas de concentración).
      "upsert" → crea o actualiza. asset_data: {"ticker": "AAPL", "quantity": 3, "avg_price": 182.5,
                 "platform": "Racional", "currency": "USD"} (o una lista de esos). Para fondos sin ticker usa
                 su nombre como ticker.
      "delete" → asset_data: {"ticker": "AAPL", "platform": "Racional"} (sin platform borra en todas).

    Cuándo usar playwright-mcp primero: si el usuario quiere importar su portafolio desde su broker, llama
    antes a check_platform (trae la dirección y los pasos), ábrelo con playwright-mcp (él inicia sesión), lee posiciones (cantidad, precio promedio) y guárdalas con
    "upsert". Pide confirmación al usuario antes de borrar posiciones."""
    try:
        act = (action or "").strip().lower()
        if act in ("get", "list", "ver", "listar"):
            return {"ok": True, **_portfolio_view()}
        data = _jsonish(asset_data)
        if act in ("upsert", "add", "update", "agregar", "actualizar"):
            items = data.get("positions") if isinstance(data, dict) and "positions" in data else data
            items = items if isinstance(items, list) else [items]
            saved = []
            for it in items:
                p = Position.model_validate(it or {})
                db.upsert_position(p.model_dump())
                saved.append(p.model_dump())
            return {"ok": True, "saved": saved, **_portfolio_view()}
        if act in ("delete", "remove", "borrar", "eliminar"):
            if not isinstance(data, dict) or not data.get("ticker"):
                raise ValueError("Para borrar indica asset_data={\"ticker\": \"...\"} (y opcionalmente platform).")
            n = db.delete_position("".join(str(data["ticker"]).split()).upper(),
                                   data.get("platform") if data.get("platform") is not None else None)
            return {"ok": True, "deleted": n, **_portfolio_view()}
        raise ValueError("action debe ser get, upsert o delete.")
    except Exception as e:  # noqa: BLE001
        return _err(e)


def _portfolio_view() -> dict[str, Any]:
    pos = db.get_positions()
    if not pos:
        return {"positions": [], "note": "Portafolio vacío."}
    # Fondos de Fintual: valor cuota del día (no cotizan en Yahoo).
    funds = {(p["platform"], p["ticker"]): pf.fund_quote(p["platform"], p["ticker"]) for p in pos}
    tks = sorted({p["ticker"] for p in pos if fe._is_ticker(p["ticker"]) and not funds[(p["platform"], p["ticker"])]})
    md = {m["ticker"]: m for m in (fe.get_market_data(tks, "1mo")["results"] if tks else []) if m.get("ok")}
    rows, totals = [], {}
    for p in pos:
        fund = funds[(p["platform"], p["ticker"])]
        m = None if fund else md.get(p["ticker"])
        price = (m or fund or {}).get("price") or p["avg_price"]
        value = p["quantity"] * price
        cost = p["quantity"] * p["avg_price"]
        ccy = ((m or fund or {}).get("currency") or p["currency"]).upper()
        totals[ccy] = totals.get(ccy, 0) + value
        rows.append({**p, "price_now": price, "price_source": "mercado" if m else f"valor cuota del {fund['date']}" if fund
                     else "precio promedio (sin cotización)",
                     "value": round(value, 2), "currency_now": ccy,
                     "gain_pct": round((price / p["avg_price"] - 1) * 100, 2) if p["avg_price"] else None})
    # Pesos en USD para comparar monedas distintas.
    usd = {}
    for c in totals:
        try:
            usd[c] = fe.fx_multiplier(c, "USD")
        except Exception:
            usd[c] = None
    total_usd = sum(r["value"] * (usd.get(r["currency_now"]) or 0) for r in rows)
    alerts = []
    for r in rows:
        if total_usd and usd.get(r["currency_now"]):
            r["weight_pct"] = round(r["value"] * usd[r["currency_now"]] / total_usd * 100, 2)
            if r["weight_pct"] > 35:
                alerts.append(f"{r['ticker']} pesa {r['weight_pct']} % del portafolio: alta concentración.")
    return {"positions": rows, "totals_by_currency": {k: round(v, 2) for k, v in totals.items()},
            "total_usd": round(total_usd, 2) if total_usd else None, "alerts": alerts}


@mcp.tool()
def calculate_allocation_plan(total_budget: float, currency: str, risk_profile: str,
                              candidate_tickers: Union[list[str], str], allow_fractional: bool = True,
                              platform: Optional[str] = None,
                              max_weight_pct: Optional[float] = None) -> dict[str, Any]:
    """Calcula EXACTAMENTE cuánto dinero y cuántas unidades (o fracciones) comprar de cada candidato.

    Lógica: peso inverso a la volatilidad (perfil conservador penaliza más la volatilidad y la beta alta y
    descarta lo muy volátil; agresivo premia la tendencia de 6 meses), menos peso si el RSI indica
    sobrecompra, tope por activo contando lo que el usuario YA tiene (manage_portfolio), conversión de
    moneda, comisiones de la plataforma, montos mínimos y unidades enteras si no hay fracciones. Nunca se
    pasa de total_budget. Stop-loss = precio − k×ATR14 (con tope por perfil) y objetivo = R×riesgo.
    El plan se guarda (plan_id) para el reporte y para revisarlo después.

    total_budget y currency: el presupuesto en la moneda del usuario (p. ej. 1000000 y "CLP").
    risk_profile: "conservador", "moderado" o "agresivo" (pregúntalo si no lo sabes).
    candidate_tickers: tickers de Yahoo (["VOO", "AAPL"]) y/o activos leídos de la web como
      "plataforma:nombre" (antes, ingest_web_scraped_assets). Elige 3–10 para diversificar.
    allow_fractional: false si la plataforma no vende fracciones (verifícalo con playwright-mcp).
    platform: nombre de la plataforma donde se comprará, para usar sus comisiones/disponibilidad ingeridas.
    max_weight_pct: tope opcional por activo (por defecto 30/35/45 % según perfil).

    Antes de llamarla: si el usuario comprará en una plataforma concreta, comprueba con playwright-mcp que
    cada ticker esté disponible ahí y sus comisiones, e ingrésalo con ingest_web_scraped_assets."""
    try:
        return {"ok": True, **fe.calculate_allocation_plan(total_budget, currency, risk_profile,
                                                            _jsonish(candidate_tickers), allow_fractional,
                                                            platform, max_weight_pct)}
    except Exception as e:  # noqa: BLE001
        return _err(e)


@mcp.tool()
def generate_investment_report(report_title: str, user_goal: str, allocation_plan_json: Union[str, dict],
                               market_thesis: Optional[Union[dict[str, str], str]] = None,
                               output_format: str = "markdown") -> dict[str, Any]:
    """Genera el reporte ejecutivo final y lo guarda en la carpeta reports/ con fecha y hora; también lo
    devuelve formateado para mostrarlo al usuario.

    Incluye: resumen ejecutivo, tabla de asignación (activo, plataforma, precio actual, cantidad exacta,
    monto en moneda local y USD, % del portafolio, stop-loss, objetivo), tesis de inversión por activo,
    advertencias de riesgo y un paso a paso para ejecutar las compras MANUALMENTE en las plataformas.

    allocation_plan_json: el resultado de calculate_allocation_plan (JSON) o solo su plan_id.
    market_thesis: {"VOO": "Por qué este activo (2–4 frases con datos de get_market_data y lo leído en la
      web)", ...}. Escribe la tesis con hechos verificados; si algo es opinión, dilo.
    output_format: "markdown" (por defecto) o "html".

    No hace falta playwright-mcp aquí. Después, muestra el reporte al usuario y recuérdale que él ejecuta las
    órdenes en su plataforma."""
    try:
        return {"ok": True, **rb.generate(report_title, user_goal, _jsonish(allocation_plan_json),
                                          _jsonish(market_thesis) if market_thesis else {}, output_format)}
    except Exception as e:  # noqa: BLE001
        return _err(e)


@mcp.tool()
def review_recommendations(limit: int = 5) -> dict[str, Any]:
    """Revisa los planes calculados antes: precio de entonces vs. hoy, ganancia/pérdida, y si se habría
    tocado el stop-loss o el objetivo desde esa fecha.

    Cuándo usarla: cuando el usuario pregunte «¿cómo van mis inversiones / las recomendaciones?», antes de
    rebalancear, o para comparar un plan nuevo con los anteriores. Para ver lo que el usuario realmente
    compró, usa manage_portfolio get."""
    try:
        return {"ok": True, **fe.review_recommendations(limit)}
    except Exception as e:  # noqa: BLE001
        return _err(e)


@mcp.tool()
def manage_alerts(action: str, alert_data: Optional[Union[dict, str]] = None) -> dict[str, Any]:
    """Alertas de precio: RUFFS revisa cada 15 min y avisa con una notificación de RUFFS y/o un correo.

    action:
      "add"    → alert_data: {"ticker": "VOO", "tipo": "baja_pct", "valor": 5, "canal": "auto",
                 "correo": "opcional", "repetir": false, "nota": "opcional"}.
                 tipo: precio_mayor (llega a «valor» o más) · precio_menor (baja a «valor» o menos) ·
                 baja_pct (cae «valor» % desde el precio de hoy; o desde "precio_referencia") ·
                 sube_pct (sube «valor» %) · movimiento_dia (se mueve «valor» % o más en el día).
                 canal: "ruffs" (notificación en RUFFS), "correo", "ambos" o "auto" (el que el usuario
                 eligió en Ajustes → Avisos de inversión). Usa "auto" salvo que el usuario pida uno.
                 Si pide correo y no da dirección, deja "correo" vacío: se usa la de Ajustes.
                 Precios en la moneda del activo (VOO en USD, SQM-B.SN en CLP).
      "list"   → todas las alertas con su estado (activa, pausada, disparada).
      "check"  → cómo van ahora (precio actual y si se cumple), sin avisar ni cambiar nada.
      "delete" → alert_data: {"id": "..."} o {"ticker": "VOO"} (borra todas las de ese ticker).
      "pause" / "resume" → alert_data: {"id": "..."}.

    Ejemplos: «avísame si VOO baja 5 %» → add baja_pct 5. «avísame por correo si AAPL pasa los 250» →
    add precio_mayor 250, canal correo. Confirma al usuario la alerta creada con su descripción."""
    try:
        try:
            from . import alerts as al
        except ImportError:
            import alerts as al  # type: ignore
        act = (action or "").strip().lower()
        data = _jsonish(alert_data) or {}
        if isinstance(data, str):
            data = {"id": data}
        if act in ("add", "create", "crear", "agregar", "nueva"):
            a = al.add_alert(data)
            return {"ok": True, "alert": a, "delivery": "RUFFS revisa cada 15 minutos y avisa por el canal elegido."}
        if act in ("list", "get", "listar", "ver"):
            items = al.list_alerts()
            return {"ok": True, "alerts": items, "note": None if items else "No hay alertas."}
        if act in ("check", "revisar", "estado"):
            r = al.check_alerts(dry_run=True)
            return {"ok": True, "checked": r["checked"], "alerts": r["status"],
                    "would_fire": [f["message"] for f in r["fired"]], "errors": r["errors"]}
        if act in ("delete", "remove", "borrar", "eliminar"):
            n = al.delete_alert(data.get("id"), data.get("ticker"))
            return {"ok": True, "deleted": n}
        if act in ("pause", "pausar"):
            al.set_status(data.get("id"), "pausada")
            return {"ok": True, "paused": data.get("id")}
        if act in ("resume", "reanudar", "activar"):
            al.set_status(data.get("id"), "activa")
            return {"ok": True, "resumed": data.get("id")}
        raise ValueError("action debe ser add, list, check, delete, pause o resume.")
    except Exception as e:  # noqa: BLE001
        return _err(e)


if __name__ == "__main__":
    mcp.run()
