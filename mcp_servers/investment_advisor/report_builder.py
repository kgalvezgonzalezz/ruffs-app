"""Reporte ejecutivo del plan de inversión (Markdown o HTML), guardado en
``reports/`` con fecha y hora."""

from __future__ import annotations

import html
import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

try:
    from . import database as db
    from .models import AllocationPlan, money_decimals
except ImportError:  # pragma: no cover
    import database as db  # type: ignore
    from models import AllocationPlan, money_decimals  # type: ignore

PROFILE_TEXT = {
    "conservador": "prioriza no perder: menos volatilidad, más diversificación y stop-loss cercanos",
    "moderado": "equilibra crecimiento y riesgo",
    "agresivo": "busca más crecimiento aceptando caídas grandes en el camino",
}

GENERAL_RISKS = [
    "Este reporte es educativo e informativo; no es asesoría financiera personalizada ni una recomendación "
    "de un asesor registrado. Decide según tu situación y, si es una suma importante, consulta a un profesional.",
    "Los precios usados son los del momento del cálculo (Yahoo Finance o lo leído en la web de la plataforma) y "
    "cambian durante el día: revisa el precio real antes de comprar.",
    "Rentabilidades pasadas no garantizan rentabilidades futuras. Puedes perder parte o todo lo invertido.",
    "El stop-loss limita pérdidas solo si colocas la orden en tu plataforma; en caídas bruscas (gaps) la venta "
    "puede ejecutarse a un precio peor.",
    "Invierte solo dinero que no necesitarás en el corto plazo y mantén aparte un fondo de emergencia.",
    "Considera impuestos (ganancias de capital, dividendos extranjeros) y costos de cambio de moneda.",
]


def _fmt(n: Optional[float], nd: int = 2) -> str:
    if n is None:
        return "—"
    s = f"{n:,.{nd}f}"
    return s.replace(",", "§").replace(".", ",").replace("§", ".")   # formato chileno: 1.234,56


def _units(u: float) -> str:
    return _fmt(u, 0) if float(u).is_integer() else _fmt(u, 6).rstrip("0").rstrip(",")


def _slug(s: str) -> str:
    s = re.sub(r"[^\w\s-]", "", s.lower(), flags=re.UNICODE)
    return re.sub(r"[\s_-]+", "-", s).strip("-")[:50] or "reporte"


def load_plan(allocation_plan_json: Any) -> dict[str, Any]:
    """Acepta el JSON del plan, el dict o solo su ``plan_id``."""
    if isinstance(allocation_plan_json, dict):
        data = allocation_plan_json
    else:
        s = str(allocation_plan_json or "").strip()
        if re.fullmatch(r"[0-9a-f]{6,32}", s):
            data = db.get_plan(s)
            if not data:
                raise ValueError(f"No existe un plan con id {s}.")
        else:
            try:
                data = json.loads(s)
            except ValueError as e:
                raise ValueError(f"allocation_plan_json no es JSON válido: {e}") from e
        if isinstance(data, dict) and "plan" in data and "lines" not in data:
            data = data["plan"]
    return AllocationPlan.model_validate(data).model_dump()


def _steps(plan: dict[str, Any]) -> list[str]:
    by_platform: dict[str, list[dict]] = {}
    for l in plan["lines"]:
        by_platform.setdefault(l["platform"] or "tu plataforma o broker", []).append(l)
    steps = []
    n = 1
    if any(l["asset_currency"] != plan["currency"] for l in plan["lines"]):
        steps.append(f"{n}. Si tu plataforma lo pide, convierte {plan['currency']} a la moneda de los activos "
                     "(revisa el tipo de cambio y la comisión de conversión antes de confirmar).")
        n += 1
    for plat, ls in by_platform.items():
        steps.append(f"{n}. Entra a **{plat}** con tu usuario (tú mismo: nunca compartas tu clave) y revisa que "
                     "tengas saldo suficiente.")
        n += 1
        for l in ls:
            what = f"{_units(l['units'])} {'unidades' if l['units'] != 1 else 'unidad'} de **{l['asset']}**"
            if l["asset_type"] in ("fondo_mutuo", "deposito"):
                steps.append(f"{n}. Invierte {_fmt(l['amount_asset_ccy'])} {l['asset_currency']} en **{l['asset']}** "
                             f"(≈ {what}).")
            else:
                steps.append(f"{n}. Compra {what} con orden **límite** cerca de {_fmt(l['price'], 4 if l['price'] < 10 else 2)} "
                             f"{l['asset_currency']} (si el precio subió mucho, recalcula antes).")
            n += 1
            if l.get("stop_loss") and l["asset_type"] not in ("fondo_mutuo", "deposito", "bono"):
                steps.append(f"{n}. Coloca el stop-loss de {l['asset']} en {_fmt(l['stop_loss'], 4 if l['price'] < 10 else 2)} "
                             f"y, si tu plataforma lo permite, una orden de venta límite en el objetivo "
                             f"{_fmt(l['take_profit'], 4 if l['price'] < 10 else 2)}.")
                n += 1
    steps.append(f"{n}. Registra cada compra real (cantidad y precio pagado) para que el portafolio quede al día "
                 "(manage_portfolio → upsert). Así las próximas recomendaciones no te sobreconcentran.")
    steps.append(f"{n + 1}. Revisa el plan cada 1–3 meses (review_recommendations) y rebalancea si un activo se "
                 "aleja mucho de su peso.")
    return steps


def build_markdown(title: str, goal: str, plan: dict[str, Any], thesis: dict[str, str]) -> str:
    cur = plan["currency"]
    nd = money_decimals(cur)
    now = datetime.now().strftime("%d-%m-%Y %H:%M")
    lines = plan["lines"]
    top = max(lines, key=lambda l: l["weight_pct"])
    out = [f"# {title}", "", f"*Generado el {now} · plan {plan['plan_id']} · perfil {plan['risk_profile']}*", ""]
    out += ["## Resumen ejecutivo", "",
            f"- **Objetivo:** {goal.strip() or '—'}",
            f"- **Perfil de riesgo:** {plan['risk_profile']} ({PROFILE_TEXT.get(plan['risk_profile'], '')}).",
            f"- **Presupuesto:** {_fmt(plan['total_budget'], nd)} {cur}"
            + (f" (≈ US$ {_fmt(plan['total_budget'] * plan['usd_per_local'])})" if plan.get("usd_per_local") and cur != "USD" else "") + ".",
            f"- **Se invierte:** {_fmt(plan['total_invested_local'], nd)} {cur} en {len(lines)} activo(s); "
            f"comisiones estimadas {_fmt(plan['total_fees_local'], nd)} {cur}; quedan "
            f"{_fmt(plan['cash_left_local'], nd)} {cur} sin invertir.",
            f"- **Mayor posición:** {top['asset']} ({_fmt(top['weight_pct'])} %).",
            f"- **Volatilidad esperada del conjunto:** {_fmt(plan.get('expected_volatility_pct'))} % anual "
            "(en un año normal, el valor podría moverse aproximadamente ± esa cifra).",
            f"- **Pérdida máxima planificada** si se activaran todos los stop-loss: "
            f"{_fmt(plan.get('max_loss_if_all_stops_local'), nd)} {cur}.", ""]
    has_existing = any(l.get("portfolio_weight_pct") is not None and abs(l["portfolio_weight_pct"] - l["weight_pct"]) > 0.05
                       for l in lines)
    out += ["## Tabla de asignación", "",
            f"| Activo | Plataforma | Precio actual | Cantidad | Monto ({cur}) | Monto (USD) | % de la compra"
            + (" (del portafolio total)" if has_existing else "") + " | Stop-loss | Objetivo |",
            "|---|---|---:|---:|---:|---:|---:|---:|---:|"]
    for l in lines:
        pnd = 4 if l["price"] < 10 else 2
        out.append(
            f"| {l['asset']}{' — ' + l['name'] if l.get('name') and l['name'] != l['asset'] else ''} | "
            f"{l['platform'] or '—'} | "
            f"{_fmt(l['price'], pnd)} {l['asset_currency']} | {_units(l['units'])} | {_fmt(l['amount_local'], nd)} | "
            f"{_fmt(l.get('amount_usd'))} | {_fmt(l['weight_pct'])} %"
            + (f" ({_fmt(l.get('portfolio_weight_pct'))} %)" if has_existing else "") + " | "
            f"{_fmt(l.get('stop_loss'), pnd)} ({_fmt(l.get('stop_loss_pct'))} %) | "
            f"{_fmt(l.get('take_profit'), pnd)} (+{_fmt(l.get('take_profit_pct'))} %) |")
    out += ["", f"*Método:* {plan.get('method', '')}", ""]
    if plan.get("fx_rates"):
        out += ["*Tipos de cambio usados:* " + ", ".join(f"{k} = {v}" for k, v in plan["fx_rates"].items()), ""]
    out += ["## Tesis de inversión por activo", ""]
    for l in lines:
        t = next((thesis[k] for k in (l["asset"], l["asset"].upper(), l.get("ref") or "", (l.get("ref") or "").upper(),
                                      l.get("name") or "", (l.get("name") or "").upper()) if k and k in thesis), "")
        out += [f"### {l['asset']}", "", t.strip() or "_Sin tesis del agente para este activo._", ""]
        if l.get("rationale"):
            out += ["Por qué este peso:"] + [f"- {r}" for r in l["rationale"]] + [""]
    out += ["## Advertencias de riesgo", ""]
    out += [f"- {w}" for w in plan.get("warnings") or []]
    if plan.get("excluded"):
        out += [f"- Descartado **{e['asset']}**: {e['reason']}" for e in plan["excluded"]]
    out += [f"- {r}" for r in GENERAL_RISKS] + [""]
    out += ["## Paso a paso para comprar (manualmente)", ""] + _steps(plan) + [""]
    out += ["---", f"_{plan.get('disclaimer', '')}_", ""]
    return "\n".join(out)


def build_html(title: str, md_text: str) -> str:
    try:
        import markdown  # está en RUFFS
        body = markdown.markdown(md_text, extensions=["tables"])
    except Exception:
        body = "<pre>" + html.escape(md_text) + "</pre>"
    return ("<!DOCTYPE html><html lang='es'><head><meta charset='utf-8'><title>" + html.escape(title) +
            "</title><style>body{font-family:system-ui,Segoe UI,sans-serif;max-width:980px;margin:32px auto;"
            "padding:0 16px;color:#1d2433;line-height:1.5}table{border-collapse:collapse;width:100%;font-size:14px}"
            "th,td{border:1px solid #d6dbe4;padding:6px 8px}th{background:#f2f4f8}td{text-align:right}"
            "td:first-child,td:nth-child(2){text-align:left}h1{margin-bottom:0}h2{margin-top:32px;"
            "border-bottom:2px solid #e4e8ef;padding-bottom:4px}</style></head><body>" + body + "</body></html>")


def generate(report_title: str, user_goal: str, allocation_plan_json: Any, market_thesis: Optional[dict],
             output_format: str = "markdown") -> dict[str, Any]:
    fmt = (output_format or "markdown").strip().lower()
    if fmt in ("md",):
        fmt = "markdown"
    if fmt not in ("markdown", "html"):
        raise ValueError("output_format debe ser «markdown» o «html».")
    plan = load_plan(allocation_plan_json)
    title = (report_title or "").strip() or "Plan de inversión"
    thesis = market_thesis or {}
    if isinstance(thesis, str):
        thesis = json.loads(thesis) if thesis.strip() else {}
    md_text = build_markdown(title, user_goal or "", plan, {str(k).upper(): str(v) for k, v in thesis.items()}
                             | {str(k): str(v) for k, v in thesis.items()})
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    ext = "md" if fmt == "markdown" else "html"
    path = Path(db.reports_dir()) / f"{stamp}-{_slug(title)}.{ext}"
    content = md_text if fmt == "markdown" else build_html(title, md_text)
    path.write_text(content, encoding="utf-8")
    db.save_report(plan["plan_id"], title, str(path), datetime.now().isoformat(timespec="seconds"))
    return {"path": str(path), "format": fmt, "plan_id": plan["plan_id"], "content": md_text}
