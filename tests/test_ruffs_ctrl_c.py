"""RUFFS: Ctrl+C apaga RUFFS aunque la ventana esté cerrada y haya conexiones abiertas.

Visto en uso real (y reproducido en una terminal de verdad): con la ventana cerrada y
una conexión en vivo (el teléfono, una pestaña, el panel Navegador), Ctrl+C mostraba
«RUFFS apagado.» pero el proceso seguía vivo: uvicorn esperaba sin límite a que se
cerraran las conexiones y Python esperaba hilos que no terminan. Había que cerrar la
consola con la X y quedaban procesos huérfanos (MCP, navegador).
"""
import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = (ROOT / "ruffs_desktop.py").read_text(encoding="utf-8")


def test_graceful_shutdown_has_a_limit():
    assert "timeout_graceful_shutdown=5" in SRC
    ps1 = (ROOT / "Iniciar_RUFFS.ps1").read_text(encoding="utf-8")
    assert "--timeout-graceful-shutdown 5" in ps1


def test_shutdown_forces_exit_and_stops_children():
    tree = ast.parse(SRC)
    funcs = {f.name: f for f in ast.walk(tree) if isinstance(f, ast.FunctionDef)}
    assert {"_hard_exit", "_stop_children", "_has_console"} <= set(funcs)
    main_src = ast.get_source_segment(SRC, funcs["main"])
    assert "server.force_exit = True" in main_src
    assert main_src.index("_stop_children()") < main_src.index("_hard_exit(0)")
    assert "os._exit" in ast.get_source_segment(SRC, funcs["_hard_exit"])
    stop = ast.get_source_segment(SRC, funcs["_stop_children"])
    assert "browser_live" in stop and "whisper_local" in stop and "taskkill" in stop


def test_eof_on_a_real_console_means_quit():
    main_src = ast.get_source_segment(SRC, next(f for f in ast.walk(ast.parse(SRC))
                                                if isinstance(f, ast.FunctionDef) and f.name == "main"))
    eof_block = main_src[main_src.index("except EOFError:"):]
    assert eof_block.index("_has_console()") < eof_block.index("t.join(1)")
