"""RUFFS: el servidor que nombra el usuario llega siempre, y solo se ejecuta lo ofrecido.

Visto en uso real: «analiza estos dos archivos con el rea mcp». Era el primer mensaje tras
abrir RUFFS; el índice se estaba recalculando (vacío durante ~4 s) y al modelo no le llegó
ninguna herramienta de REA. Llamó decenas de veces a «marcar correo como leído», que RUFFS
ejecutaba aunque no la había ofrecido, y lo mostraba como «listo» aunque fallaba."""
import asyncio
import json
import os
import subprocess
import sys
import threading
from types import SimpleNamespace

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from src import tool_access, tool_index as T  # noqa: E402

PEDIDO = ('analiza estos dos archivos con el rea mcp y dime si son maliciosos en alguna forma\n'
          '"D:\\Descargas\\###@K37S_v21@##.zip"\n"D:\\Descargas\\##@F2W@##.zip"')


class Coll:
    """ChromaDB mínimo en memoria."""

    def __init__(self):
        self.rows, self.min_seen = {}, None

    @staticmethod
    def _ok(meta, w):
        if not w:
            return True
        if "$and" in w:
            return all(Coll._ok(meta, x) for x in w["$and"])
        (k, v), = w.items()
        if isinstance(v, dict):
            return meta.get(k) in v["$in"] if "$in" in v else meta.get(k) != v["$ne"]
        return meta.get(k) == v

    def count(self):
        return len(self.rows)

    def get(self, where=None, include=None):
        r = [(i, d, m) for i, (d, m) in self.rows.items() if self._ok(m, where)]
        return {"ids": [x[0] for x in r], "documents": [x[1] for x in r], "metadatas": [x[2] for x in r]}

    def upsert(self, ids, documents, embeddings, metadatas):
        self.rows.update({i: (d, dict(m)) for i, d, m in zip(ids, documents, metadatas)})

    def update(self, ids, metadatas):
        for i, m in zip(ids, metadatas):
            self.rows[i] = (self.rows[i][0], dict(m))

    def delete(self, ids):
        raise AssertionError("el índice no debe vaciarse")

    def query(self, query_embeddings, n_results, where=None, include=None):
        return {"metadatas": [[m for _, m in self.rows.values() if self._ok(m, where)][:n_results]]}


class Mgr:
    def __init__(self):
        self._generation = 1
        self._tools = {"63ff5b71": [{"name": n, "description": f"rea {n}"} for n in
                                    ["inspect_artifact", "open_binary"] + [f"t{i}" for i in range(272)]],
                       "tuya1": [{"name": "tuya_turn", "description": "x\n- modo: esto es texto"}]}
        self._connections = {"63ff5b71": {"name": "rea"}, "tuya1": {"name": "tuya"}}

    def is_builtin(self, sid):
        return sid == "email"

    def get_tool_descriptions_for_prompt(self, _=None):
        return "\n".join(f"**{self._connections[s]['name']}:**\n" + "\n".join(
            f"  - mcp__{s}__{t['name']}: {t['description']}" for t in ts) for s, ts in self._tools.items())


def _index():
    idx = T.ToolIndex.__new__(T.ToolIndex)
    idx._collection, idx._mcp_generation, idx._mcp_lock = Coll(), -1, threading.Lock()
    idx.embedded = []
    idx._embed = lambda texts: (idx.embedded.extend(texts), [[0.0]] * len(texts))[1]
    return idx


def test_index_is_never_emptied_and_only_embeds_changes():
    idx, m = _index(), Mgr()
    idx.index_mcp_tools(m)
    assert len(idx.embedded) == 275                     # la viñeta de una descripción no cuenta
    idx.embedded.clear()
    m._generation, m._tools["tuya1"][0]["description"] = 2, "otra"
    idx.index_mcp_tools(m)
    assert len(idx.embedded) == 1                       # solo la que cambió
    # REA se desconecta y vuelve (como al arrancar): sale de la búsqueda, sin recalcular.
    idx.embedded.clear()
    rea = m._tools.pop("63ff5b71")
    m._generation = 3
    idx.index_mcp_tools(m)
    assert idx.retrieve_from_server("63ff5b71", "x") == []
    m._tools["63ff5b71"], m._generation = rea, 4
    idx.embedded.clear()
    idx.index_mcp_tools(m)
    assert idx.embedded == [] and len(idx.retrieve_from_server("63ff5b71", "x")) == 25


@pytest.mark.parametrize("idx", [None, "vacio", "roto"])
def test_named_server_always_arrives(idx):
    i = _index() if idx else None
    if idx == "roto":
        def boom(_):
            raise RuntimeError("sin índice")
        i._embed = boom
    got = T.expand_mcp_selection({"bash", "archive_email"}, PEDIDO, Mgr(), i)
    rea = {n for n in got if "63ff5b71" in n}
    assert {"mcp__63ff5b71__inspect_artifact", "mcp__63ff5b71__open_binary"} <= rea
    assert 25 <= len(rea) <= 40 and not any("tuya" in n for n in got)


def test_paths_are_not_search_noise():
    q = T._clean_for_search(PEDIDO)
    assert "zip file" in q and "Descargas" not in q and "K37S" not in q


def test_only_offered_tools_run():
    offered = {"bash", "mcp__63ff5b71__inspect_artifact"}
    for t in ("mcp__email__mark_email_read", "send_email", "mcp__tuya1__tuya_turn"):
        msg = tool_access.denial(t, offered, PEDIDO)
        assert msg and "mcp__63ff5b71__inspect_artifact" in msg, t
    assert tool_access.denial("mcp__63ff5b71__binary_overview", offered, PEDIDO) is None   # otra de REA
    assert tool_access.denial("manage_skills", offered, PEDIDO) is None
    assert tool_access.denial("mcp__email__read_email", {"read_email"}, "hola") is None
    for txt in ("lee mi último correo", "check my inbox", "mándale el informe a Ana"):
        assert tool_access.denial("mcp__email__list_emails", offered, txt) is None, txt
    assert tool_access.denial("send_email", offered, "sigue", email_open=True) is None
    assert tool_access.denial("send_email", None, "hola") is None


def test_email_rules_only_with_email_tools():
    from src.agent_loop import _assemble_prompt
    plain = _assemble_prompt({"bash"}, set(), compact=True)
    assert "list_emails" not in plain and "bulk_email" not in plain and "manage_calendar" in plain
    assert "list_emails" in _assemble_prompt({"bash", "read_email"}, set(), compact=True)


def test_prompt_describes_only_callable_mcp_tools():
    from src.mcp_manager import McpManager
    m = McpManager()
    m._tools = {"63ff5b71": [{"name": "inspect_artifact", "description": "d", "input_schema": {}},
                             {"name": "otra", "description": "d", "input_schema": {}}],
                "gh": [{"name": "issue", "description": "d", "input_schema": {}}]}
    m._connections = {"63ff5b71": {"name": "rea", "status": "connected"}, "gh": {"name": "github", "status": "connected"}}
    txt = m.get_tool_descriptions_for_prompt({}, only={"bash", "mcp__63ff5b71__inspect_artifact"})
    assert "mcp__63ff5b71__inspect_artifact" in txt and "__otra" not in txt and "__issue" not in txt
    assert "github" in txt.split("NOT loaded")[1] and "rea" not in txt.split("by name): ")[1]


def test_error_text_counts_as_failure():
    from src.mcp_manager import McpManager

    class S:
        async def call_tool(self, n, a):
            return SimpleNamespace(content=[SimpleNamespace(text="Error: uid is required")], isError=False)
    r = asyncio.run(McpManager()._do_call(S(), "mark_email_read", {}))
    assert r["exit_code"] == 1 and "uid" in r["stderr"]


def test_real_loop_is_cut_and_nothing_runs():
    r = subprocess.run([sys.executable, os.path.join(ROOT, "tests", "_agent_sim.py"), "unoffered_loop"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace",
                       cwd=ROOT, timeout=300, env={**os.environ, "PYTHONUTF8": "1"})
    line = next((x for x in r.stdout.splitlines() if x.startswith("RESULT ")), None)
    assert line, (r.stdout[-1500:], r.stderr[-1500:])
    d = json.loads(line[7:])
    assert d["ran"] == ["web_search"], d          # el correo no se toca nunca
    assert d["calls"] <= 6 and d["told"] and d["answer"], d
