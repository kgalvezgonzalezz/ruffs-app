"""RUFFS 1.2.0: detector de rondas sin avance (src/progress_guard.py)."""
import json

from src.progress_guard import ProgressGuard, is_fruitless, is_search_call

NOT_FOUND = {"output": "No files found", "exit_code": 0}
FOUND = {"output": "src/app.py:12: def main():\n" * 5, "exit_code": 0}


def _round(g, calls, text=""):
    for tool, content, result in calls:
        g.record(tool, content, result)
    return g.finish_round(text)


def test_classifiers():
    assert is_search_call("bash", "dir /s IMG_20261205_183339.jpg")
    assert is_search_call("python", json.dumps({"code": "import os\nfor r, d, f in os.walk('C:/')"}))
    assert is_search_call("glob", "**/*.jpg") and is_search_call("mcp__fs__list_directory", "{}")
    assert not is_search_call("bash", "npm test") and not is_search_call("web_search", "clima")
    assert is_fruitless(NOT_FOUND) and is_fruitless({"error": "boom"}) and is_fruitless({"output": ""})
    assert is_fruitless({"output": "El sistema no puede encontrar el archivo especificado.", "exit_code": 1})
    assert not is_fruitless(FOUND)


def test_photo_hunt_with_different_calls_trips():
    """El caso real: buscar la foto por el disco con llamadas distintas."""
    g = ProgressGuard()
    calls = [
        ("glob", "**/IMG_20261205_183339.jpg", NOT_FOUND),
        ("bash", "dir /s /b C:\\IMG_20261205_183339.jpg", {"output": "File Not Found", "exit_code": 1}),
        ("ls", "data/uploads", {"output": "2026\n.thumbs\n.vision\nuploads.json", "exit_code": 0}),
        ("bash", "Get-ChildItem -Recurse -Filter IMG_20261205_183339.jpg", {"output": "", "exit_code": 0}),
        ("python", "import os; print(os.path.exists('IMG_20261205_183339.jpg'))", {"output": "False", "exit_code": 0}),
        ("grep", "IMG_20261205_183339", NOT_FOUND),
    ]
    reasons = [_round(g, [c]) for c in calls]
    assert any(reasons), reasons
    assert "img_20261205_183339" in (g.tripped_reason or "").lower() or "found nothing" in g.tripped_reason


def test_failing_streak_trips():
    g = ProgressGuard()
    reasons = [_round(g, [("bash", f"comando-{i}", {"error": "no", "exit_code": 1})]) for i in range(6)]
    assert reasons[-1] and not any(reasons[:-1])


def test_code_exploration_that_finds_things_never_trips():
    g = ProgressGuard()
    for i in range(30):
        tool = ("grep", "read_file", "glob")[i % 3]
        assert _round(g, [(tool, f"patrón-{i}", FOUND)]) is None


def test_progress_resets_streaks():
    g = ProgressGuard()
    for i in range(5):
        _round(g, [("bash", f"x{i}", {"error": "no", "exit_code": 1})])
    assert _round(g, [("edit_file", "app.py", {"output": "ok", "exit_code": 0})]) is None
    for i in range(5):
        assert _round(g, [("bash", f"y{i}", {"error": "no", "exit_code": 1})]) is None


def test_long_answer_text_counts_as_progress():
    g = ProgressGuard()
    for i in range(10):
        assert _round(g, [("glob", f"*.x{i}", NOT_FOUND)], text="respuesta " * 60) is None


def test_trips_only_once():
    g = ProgressGuard()
    reasons = [_round(g, [("bash", f"c{i}", {"error": "no", "exit_code": 1})]) for i in range(12)]
    assert sum(1 for r in reasons if r) == 1
