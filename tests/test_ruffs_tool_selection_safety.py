"""RUFFS: el agente no debe tocar aparatos físicos por parecido ni quedarse sin navegador
por un error de tipeo (visto en uso real: pidió buscar en MercadoLibre «en playwirght
visible» y terminó prendiendo y apagando el comedero de la casa durante 28 rondas)."""
import json
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

PEDIDO_REAL = (
    "busca en mercadolibre fuentes de poder modular de 850w y certificadas con 80+ gold, que tengan un "
    "valor maximo de 100.000 y entrega mañana en santiago centro, usa como ejemplo esta "
    "https://www.mercadolibre.cl/fuente-de-poder-kronos-dg850-850w-80-gold-atx-full-modular/up/MLCU3936187807"
    "\n\nanda dejandome los links de las que encuentres en distintas pestañas en playwirght visible\n"
    "- tambien quiero que tenga estas dimensiones o que no se pase de ellas: 86 mm x 150 mm x 165 mm"
)


class _Mgr:
    def __init__(self):
        self._tools = {
            "623bb811": [{"name": n} for n in ("tuya_list_devices", "tuya_status", "tuya_turn",
                                               "tuya_set_dps", "tuya_scan_lan")],
            "4743a6b1": [{"name": n} for n in ("cozylife_on", "cozylife_off", "cozylife_list")],
            "playwright": [{"name": n} for n in ("browser_navigate", "browser_tabs", "browser_snapshot",
                                                 "browser_click")],
            "inversiones": [{"name": n} for n in ("get_fx_rate", "get_market_data", "manage_portfolio")],
        }
        self._connections = {"623bb811": {"name": "tuya"}, "4743a6b1": {"name": "cozylife"},
                             "playwright": {"name": "Playwright (navegador)"},
                             "inversiones": {"name": "Inversiones (analizar y recomendar inversiones)"}}

    def is_builtin(self, sid):
        return sid.startswith("builtin_")


# Lo que trajo la búsqueda por similitud en el chat real.
RETRIEVED = {"bash", "mcp__623bb811__tuya_list_devices", "mcp__623bb811__tuya_turn",
             "mcp__inversiones__get_fx_rate"}


def _expand(query, selected=RETRIEVED):
    from src.tool_index import expand_mcp_selection
    return expand_mcp_selection(set(selected), query, _Mgr())


def test_typo_tolerance():
    from src.tool_index import _osa_close, _mentions_typo
    assert _osa_close("playwirght", "playwright")       # letras cambiadas de lugar
    assert _osa_close("playwrigt", "playwright")        # falta una
    assert _osa_close("playwrighte", "playwright")      # sobra una
    assert not _osa_close("inversor", "inversion")      # «inversor solar» no es invertir
    assert _mentions_typo("playwright", ["en", "playwirght", "visible"])
    assert not _mentions_typo("rea", ["rae"])            # alias cortos: solo exactos


def test_real_request_gets_browser_and_never_the_feeder():
    got = _expand(PEDIDO_REAL)
    assert "mcp__playwright__browser_navigate" in got and "mcp__playwright__browser_tabs" in got
    assert not any(n.startswith("mcp__623bb811__") for n in got), sorted(got)
    assert not any(n.startswith("mcp__4743a6b1__") for n in got)


def test_link_alone_brings_the_browser():
    got = _expand("revisa esta https://www.falabella.com/producto/123 y dime el precio", {"bash"})
    assert "mcp__playwright__browser_navigate" in got


def test_devices_only_when_asked():
    got = _expand("apaga el comedero", {"bash"} | {"mcp__623bb811__tuya_turn"})
    assert "mcp__623bb811__tuya_turn" in got and "mcp__623bb811__tuya_status" in got
    got = _expand("usa tuya para ver mis dispositivos", {"bash"})
    assert "mcp__623bb811__tuya_list_devices" in got
    got = _expand("prende la luz del living", {"bash", "mcp__4743a6b1__cozylife_on"})
    assert "mcp__4743a6b1__cozylife_on" in got
    # Por parecido («fuentes de poder» ~ encender/apagar) no entran.
    got = _expand("compara fuentes de poder de 850w", {"bash", "mcp__623bb811__tuya_turn"})
    assert not any(n.startswith("mcp__623bb811__") for n in got)


def test_other_servers_unchanged():
    got = _expand("¿en qué ETF invierto 100.000?", {"bash"})
    assert "mcp__inversiones__get_market_data" in got
    got = _expand("hola, ¿cómo estás?", {"bash"})
    assert got == {"bash"}


def test_prefixed_queries_are_read_only():
    from src.tool_guard import is_read_only
    for t in ("mcp__x__tuya_status", "mcp__x__tuya_list_devices", "mcp__x__tuya_scan_lan",
              "mcp__x__browser_snapshot", "list_emails", "get_fx_rate"):
        assert is_read_only(t), t
    for t in ("mcp__x__tuya_turn", "mcp__x__tuya_set_dps", "mcp__x__set_status", "mcp__x__browser_click",
              "mcp__x__browser_navigate", "mcp__x__turn_status", "bash"):
        assert not is_read_only(t), t


def test_alternating_loop_is_stopped_early():
    r = subprocess.run([sys.executable, os.path.join(ROOT, "tests", "_agent_sim.py"), "alternating_loop"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace",
                       cwd=ROOT, timeout=300, env={**os.environ, "PYTHONUTF8": "1"})
    line = next((l for l in r.stdout.splitlines() if l.startswith("RESULT ")), None)
    assert line, (r.stdout[-1500:], r.stderr[-1500:])
    calls = json.loads(line[7:])["calls"]
    # Antes llegaba a 40 rondas; ahora corta en ~15 y fuerza una respuesta honesta.
    assert calls <= 18, calls
