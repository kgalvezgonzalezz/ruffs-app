"""Caché entre mensajes, gasto real por chat, moneda e integraciones por chat."""
import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
JS = ROOT / "static" / "js"


def _read(p):
    return Path(p).read_text(encoding="utf-8")


# ── caché entre mensajes ──────────────────────────────────────────────

def test_tope_de_herramientas_estables_alcanza_para_varios_mcp():
    import src.agent_loop as A
    # Con 45, Playwright (~20) + las básicas lo pasaban siempre y la lista se
    # reiniciaba en cada mensaje: nada se servía desde la caché.
    assert A.STICKY_TOOLS_MAX >= 100
    A._STICKY_TOOLS = None
    base = {f"t{i}" for i in range(56)}
    assert A.sticky_tools("chat-x", base) == base
    otra = {f"t{i}" for i in range(50, 58)}          # el mensaje siguiente pide otras
    assert A.sticky_tools("chat-x", otra) == base | otra   # se suman, no se reinicia


def _msg(role, n, tag=""):
    return {"role": role, "content": f"{tag}{role} {n} " + "palabra " * 120}


def test_recorte_deja_la_hora_junto_al_ultimo_mensaje():
    from src.context_compactor import trim_for_context
    hora = {"role": "user", "content": "[hora] 16:30", "_protected": True}
    msgs = [{"role": "system", "content": "sistema"}]
    for i in range(30):
        msgs.append(_msg("user", i))
        msgs.append(_msg("assistant", i))
    msgs.append(hora)
    msgs.append({"role": "user", "content": "pregunta final"})
    out = trim_for_context(msgs, 3000, reserve_tokens=200)
    assert out[0]["role"] == "system"
    i = next(k for k, m in enumerate(out) if m.get("content") == "[hora] 16:30")
    assert out[i + 1]["content"] == "pregunta final"       # sigue junto al último mensaje
    assert i > 1                                           # y no subió al comienzo


def test_recorte_por_bloques_mantiene_el_comienzo_varios_mensajes():
    from src.context_compactor import trim_for_context
    def primer_mensaje(n_turnos):
        msgs = [{"role": "system", "content": "sistema"}]
        for i in range(n_turnos):
            msgs.append(_msg("user", i))
            msgs.append(_msg("assistant", i))
        msgs.append({"role": "user", "content": "nuevo"})
        out = trim_for_context(msgs, 9000, reserve_tokens=200)
        assert len(out) < len(msgs)                      # sí hubo recorte
        return out[1]["content"][:20]
    comienzos = [primer_mensaje(n) for n in range(30, 36)]
    # De a uno, el comienzo cambiaba en cada mensaje; en bloques se repite.
    assert len(set(comienzos)) < len(comienzos)


# ── gasto real por chat ───────────────────────────────────────────────

def test_agente_informa_el_gasto_acumulado_y_se_guarda_al_detener():
    agent = _read(ROOT / "src" / "agent_loop.py")
    assert '"type": "cost_progress"' in agent
    routes = _read(ROOT / "routes" / "chat_routes.py")
    assert 'data.get("type") == "cost_progress"' in routes
    stop = routes[routes.index("Client disconnected mid-stream for session %s, saving partial response"):][:200]
    tramo = routes[routes.index("_stop_meta = {\"stopped\": True"):][:900]
    assert "_cost_so_far" in tramo and "cost_usd" in tramo
    assert stop


def test_total_del_chat_sale_del_historial_y_no_del_navegador():
    cr = _read(JS / "chatRenderer.js")
    assert "export function getChatCost()" in cr
    assert "const sc = getChatCost();" in cr                 # «Chat» en la ventanita de estadísticas
    assert "const cost = getChatCost();" in cr               # indicador de la barra
    pc = _read(JS / "prismaChrome.js")
    assert "Math.max(sum, live)" not in pc
    assert "out.cost = sum > 0 ? sum : live;" in pc


# ── moneda ────────────────────────────────────────────────────────────

def test_moneda_por_defecto_pesos_chilenos():
    from src.settings import DEFAULT_SETTINGS
    assert DEFAULT_SETTINGS["cost_currency"] == "CLP"
    html = _read(ROOT / "static" / "index.html")
    assert 'id="set-cost-currency"' in html and 'value="USD"' in html
    cur = _read(JS / "currency.js")
    assert "let _currency = 'CLP';" in cur and "' CLP'" in cur
    assert "currencyModule.setCurrency(s.cost_currency || 'CLP')" in _read(ROOT / "static" / "app.js")


def test_valor_del_dolar_sin_internet_usa_respaldo(tmp_path, monkeypatch):
    import src.fx_rate as fx
    monkeypatch.setattr(fx, "_cache_path", lambda: str(tmp_path / "fx.json"))
    fx._mem.clear()
    def _falla():
        raise OSError("sin red")
    monkeypatch.setattr(fx, "_fetch", _falla)
    d = fx.usd_clp()
    assert d["usd_clp"] == fx.FALLBACK_USD_CLP and d["estimated"]
    fx._mem.clear()
    monkeypatch.setattr(fx, "_fetch", lambda: (1014.85, "prueba"))
    d = fx.usd_clp()
    assert d["usd_clp"] == 1014.85 and json.loads((tmp_path / "fx.json").read_text())["usd_clp"] == 1014.85
    fx._mem.clear()


# ── integraciones por chat ────────────────────────────────────────────

def test_integraciones_por_chat_se_guardan(tmp_path, monkeypatch):
    import src.chat_integrations as ci
    monkeypatch.setattr(ci, "_path", lambda: str(tmp_path / "ci.json"))
    monkeypatch.setattr(ci, "_cache", None)
    assert ci.disabled_servers("chat1") == set()
    assert ci.set_enabled("chat1", "catalog_playwright", False) == {"catalog_playwright"}
    assert ci.disabled_servers("chat1") == {"catalog_playwright"}
    assert ci.disabled_servers("chat2") == set()             # otros chats no cambian
    monkeypatch.setattr(ci, "_cache", None)                  # se relee del archivo
    assert ci.disabled_servers("chat1") == {"catalog_playwright"}
    assert ci.set_enabled("chat1", "catalog_playwright", True) == set()


def test_agente_quita_las_integraciones_apagadas_del_chat():
    agent = _read(ROOT / "src" / "agent_loop.py")
    assert "from src.chat_integrations import disabled_servers" in agent
    assert "Lo apagado (en este chat o en Ajustes) no se nombra en el prompt" in agent
    routes = _read(ROOT / "routes" / "mcp_routes.py")
    assert '@router.get("/chat/{session_id}")' in routes and '@router.post("/chat/{session_id}")' in routes


def test_menu_integraciones_no_cierra_el_menu_y_va_fuera_del_menu():
    html = _read(ROOT / "static" / "index.html")
    assert 'id="overflow-integrations-btn"' in html and "overflow-submenu-trigger" in html
    app = _read(ROOT / "static" / "app.js")
    assert ".overflow-menu-item:not(.overflow-submenu-trigger)" in app
    assert "initChatIntegrations()" in app
    ci = _read(JS / "chatIntegrations.js")
    assert "document.body.appendChild(_panel)" in ci
    assert "Administrar integraciones" in ci
