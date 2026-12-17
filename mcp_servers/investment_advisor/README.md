# investment-advisor-mcp

Servidor MCP (Python + FastMCP) que hace de **cerebro analítico** para revisar y recomendar
inversiones. Trabaja junto a **playwright-mcp**: este servidor no navega. El agente usa
playwright-mcp para leer las webs de los brokers y plataformas, y este servidor calcula los números
exactos y arma el reporte. Las reglas de orquestación están en [AGENT_WORKFLOW.md](AGENT_WORKFLOW.md).

> Información educativa e informativa, no asesoría financiera personalizada. El servidor nunca
> ejecuta compras ni ventas.

## Estructura

```
investment_advisor/
├── server.py           # FastMCP: las herramientas y sus instrucciones (stdio)
├── models.py           # Pydantic: validación y normalización de números de la web
├── finance_engine.py   # yfinance + pandas/numpy: indicadores, tipo de cambio, plan de compra
├── platforms.py        # Fintual, Racional, trii y XTB: datos públicos y comisiones
├── database.py         # SQLite (portfolio.db): portafolio, datos web, caché, planes, reportes
├── report_builder.py   # Reporte ejecutivo Markdown/HTML
├── requirements.txt
├── AGENT_WORKFLOW.md   # Reglas para combinar playwright-mcp + investment-advisor-mcp
├── README.md
└── data/               # se crea solo (dentro de RUFFS: <RUFFS>/data/inversiones)
    ├── portfolio.db
    └── reports/        # AAAAMMDD-HHMMSS-titulo.md / .html
```

## Herramientas

| Herramienta | Qué hace |
|---|---|
| `get_market_data(tickers, period="3mo")` | Precio, variación diaria, máximo y mínimo de 52 semanas, volumen promedio, PER, rentabilidad por dividendo, beta, SMA 20/50/200, RSI 14, ATR 14, volatilidad anual, caída máxima y señales. Los tickers inválidos vuelven con `ok:false` sin afectar al resto. |
| `get_fx_rate(base_currency="USD", target_currency="CLP")` | Tipo de cambio en tiempo real (Yahoo; respaldo open.er-api.com). Para USD/CLP agrega el dólar observado del Banco Central. |
| `ingest_web_scraped_assets(platform_name, raw_assets_json)` | Puente con playwright-mcp: valida y guarda (24 h) lo leído en la web: disponibilidad, comisiones, fracciones, mínimos, valor cuota de fondos. Acepta números con formato local («US$ 1.234,56», «0,5 %»). |
| `check_platform(platform=None, assets=None)` | *(nueva)* Conexión con Fintual (valor cuota y rentabilidad de sus fondos), Racional (disponibilidad y comisión), trii y XTB (comisiones), más los pasos para leer la cartera. Sin `platform` compara las cuatro. |
| `manage_portfolio(action, asset_data=None)` | `get` (con valor de hoy, ganancia y alertas de concentración), `upsert` y `delete`. |
| `calculate_allocation_plan(total_budget, currency, risk_profile, candidate_tickers, allow_fractional=True, platform=None, max_weight_pct=None)` | Monto y unidades exactas por activo, sin pasarse del presupuesto, con stop-loss y objetivo. |
| `generate_investment_report(report_title, user_goal, allocation_plan_json, market_thesis, output_format="markdown")` | Reporte ejecutivo guardado en `reports/` y devuelto al agente. |
| `review_recommendations(limit=5)` | *(nueva)* Revisa planes anteriores contra los precios de hoy y si se tocó el stop-loss o el objetivo. |
| `manage_alerts(action, alert_data=None)` | *(nueva)* Alertas de precio: `add`, `list`, `check`, `delete`, `pause`, `resume`. Tipos `precio_mayor`, `precio_menor`, `baja_pct`, `sube_pct`, `movimiento_dia`; canal `ruffs`, `correo`, `ambos` o `auto`. Dentro de RUFFS, la tarea «Alertas de inversión» las revisa cada 15 min y avisa; fuera de RUFFS solo se guardan y se consultan con `check`. |

## Mejoras respecto de la especificación original

- **Peso por riesgo, no solo por perfil:** se parte de un peso inverso a la volatilidad (paridad de
  riesgo). El conservador la penaliza más (1/vol^1,5), descarta lo que supera 40 % de volatilidad
  anual y castiga la beta alta. El moderado usa 1/vol^0,75. El agresivo parte de pesos iguales, premia
  la tendencia de 6 meses y no se llena de instrumentos casi sin riesgo.
- **Anti-sobreconcentración real:** el tope por activo (30/35/45 %) se mide sobre el **portafolio total**
  (lo que ya tienes más la compra). Si ya tienes demasiado de algo, no se compra más y se explica por qué.
  Lo que no cabe en un activo se reparte entre los demás («water-filling»).
- **Sobrecompra:** con RSI ≥ 70 se reduce el peso, para no comprar en un pico.
- **Costos reales:** comisión porcentual y fija por plataforma, montos mínimos y unidades enteras cuando
  no hay fracciones (reparte el sobrante de a una unidad donde más falta).
- **Garantía de presupuesto:** los montos se redondean hacia abajo y los costos hacia arriba en la
  moneda del usuario (CLP sin decimales), así que la suma nunca pasa del presupuesto.
- **Riesgo del conjunto:** volatilidad esperada con la matriz de covarianzas real y la pérdida máxima si
  se activaran todos los stop-loss.
- **Stop-loss con ATR y tope por perfil** (−8 %, −12 % o −20 %) y objetivo según una relación
  ganancia/riesgo de 1,5, 2 o 3.
- **Datos robustos:** caché SQLite (15 min para precios y 10 min para tipo de cambio). Si yfinance falla,
  se usa la API pública de gráficos de Yahoo. Beta calculada contra el índice local cuando Yahoo no la
  trae. Rentabilidad por dividendo corregida (yfinance cambió de fracción a porcentaje en 2025).
  Los pares de divisas «chicos» (CLP→USD) se calculan con el par inverso, que trae más cifras.
- **Seguro para stdio:** cualquier `print` de las librerías se desvía a stderr, para no corromper el
  protocolo MCP.

## Instalación (suelto, fuera de RUFFS)

```bash
pip install -r requirements.txt
python server.py        # MCP por stdio
```

## Configuración junto a playwright-mcp (`mcp_settings.json` / `claude_desktop_config.json`)

```json
{
  "mcpServers": {
    "playwright": {
      "command": "npx",
      "args": ["-y", "@playwright/mcp@latest"]
    },
    "investment-advisor-mcp": {
      "command": "python",
      "args": ["C:/ruta/a/investment_advisor/server.py"],
      "env": {
        "PYTHONIOENCODING": "utf-8",
        "INVESTMENT_ADVISOR_DATA": "C:/ruta/a/investment_advisor/data"
      }
    }
  }
}
```

En macOS o Linux usa `python3` y rutas como `/home/usuario/investment_advisor/server.py`.
`INVESTMENT_ADVISOR_DATA` es opcional (por defecto `./data` junto al servidor);
`INVESTMENT_ADVISOR_REPORTS` cambia la carpeta de los reportes.

**En RUFFS** ya viene en **Ajustes → MCP → «Inversiones»** (actívalo con un clic). Las reglas de
AGENT_WORKFLOW.md vienen como la skill integrada «investment-advisor».
