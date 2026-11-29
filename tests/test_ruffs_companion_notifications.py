"""RUFFS: avisos para la app de Android con la app cerrada.

El teléfono lee /api/companion/notifications: una copia de los avisos de tareas
que NO se consume (la página del PC sigue recibiendo los suyos) y los
recordatorios que vienen, para programar alarmas a su hora."""

from datetime import datetime, timedelta, timezone

from src.task_scheduler import TaskScheduler


def _sched():
    s = TaskScheduler.__new__(TaskScheduler)   # sin arrancar el planificador
    s._pending_notifications = []
    s._companion_feed = []
    s._companion_seq = 0
    return s


def test_feed_is_not_consumed_by_the_pc_and_is_owner_scoped():
    s = _sched()
    s.add_notification("Resumen", "success", task_id="t1", owner="ana", body="Listo")
    s.add_notification("Otro", "success", task_id="t2", owner="beto", body="x")
    s.add_notification("Correo", "error", task_id="t3", owner="ana")
    assert [n["task_id"] for n in s.pop_notifications(owner="ana")] == ["t1", "t3"]   # la página del PC
    seq, feed = s.companion_notifications(owner="ana", after=0)                         # el teléfono
    assert seq == 3 and [n["task_id"] for n in feed] == ["t1", "t3"]
    assert [n["seq"] for n in feed] == [1, 3]
    assert s.companion_notifications(owner="ana", after=3) == (3, [])                   # nada nuevo
    assert [n["task_id"] for n in s.companion_notifications(owner="beto", after=0)[1]] == ["t2"]


def test_feed_is_capped():
    s = _sched()
    for i in range(130):
        s.add_notification(f"T{i}", "success", task_id=str(i), owner="ana", body="b")
    seq, feed = s.companion_notifications(owner="ana", after=0)
    assert seq == 130 and len(feed) == 100 and feed[0]["seq"] == 31


def test_due_dates_to_epoch_ms():
    from companion.routes import due_epoch_ms
    assert due_epoch_ms("2026-11-22T15:30:00Z") == int(datetime(2026, 11, 22, 15, 30, tzinfo=timezone.utc).timestamp() * 1000)
    local = datetime(2026, 11, 22, 9, 0)                    # sin zona = hora del PC
    assert due_epoch_ms("2026-11-22T09:00:00") == int(local.astimezone().timestamp() * 1000)
    assert due_epoch_ms("") is None and due_epoch_ms("mañana") is None


def test_upcoming_reminders_window(monkeypatch):
    import companion.routes as R
    now = datetime.now().astimezone()

    class N:
        def __init__(self, id, owner, due, content="", items=None, archived=False):
            self.id, self.owner, self.due_date, self.content, self.items = id, owner, due, content, items
            self.title, self.repeat, self.archived = f"Nota {id}", "none", archived

    rows = [N("soon", "ana", (now + timedelta(minutes=30)).isoformat(), "Llamar"),
            N("later", "ana", (now + timedelta(days=5)).isoformat()),
            N("past", "ana", (now - timedelta(hours=2)).isoformat()),
            N("other", "beto", (now + timedelta(minutes=10)).isoformat()),
            N("list", None, (now + timedelta(hours=1)).isoformat(), items='[{"text":"pan","done":false},{"text":"x","done":true}]')]

    class Q:
        def filter(self, *a, **k): return self
        def all(self): return rows

    class DB:
        def query(self, *a): return Q()
        def close(self): pass

    import core.database as D
    monkeypatch.setattr(D, "SessionLocal", lambda: DB())
    out = R.upcoming_reminders("ana")
    assert [r["id"] for r in out] == ["soon", "list"]          # ni la de otro dueño, ni pasadas, ni a 5 días
    assert out[0]["body"] == "Llamar" and out[1]["body"] == "pan"


def test_watch_chat_reuses_or_creates_with_latest_model(monkeypatch):
    """Reloj (Wear OS): sus preguntas van al chat «Reloj» de la persona; si no
    existe se crea con el modelo de su chat más reciente."""
    import companion.routes as R
    import core.database as D
    import src.ai_interaction as AI
    from types import SimpleNamespace as NS

    created = []

    class SM:
        def __init__(self): self.sessions = {"old": NS(owner="ana", name="Otro", archived=False, model="m1", headers={"Authorization": "x"})}
        def get_sessions_for_user(self, owner): return {k: v for k, v in self.sessions.items() if v.owner == owner}
        def create_session(self, session_id, name, endpoint_url, model, owner=None):
            s = NS(owner=owner, name=name, archived=False, model=model, headers={}, endpoint_url=endpoint_url)
            self.sessions[session_id] = s; created.append((name, endpoint_url, model, owner)); return s

    sm = SM()
    monkeypatch.setattr(AI, "get_session_manager", lambda: sm)

    class Row: id, model, endpoint_url = "old", "deepseek/deepseek-chat", "https://openrouter.ai/api/v1/chat/completions"

    class Q:
        def filter(self, *a): return self
        def order_by(self, *a): return self
        def limit(self, n): return [Row()]

    class DB:
        def query(self, *a): return Q()
        def close(self): pass

    monkeypatch.setattr(D, "SessionLocal", lambda: DB())
    sid, model = R.watch_chat("ana")
    assert model == "deepseek/deepseek-chat" and created == [("Reloj", Row.endpoint_url, model, "ana")]
    assert sm.sessions[sid].headers == {"Authorization": "x"}          # mismas credenciales del endpoint
    assert R.watch_chat("ana") == (sid, model) and len(created) == 1    # la segunda vez lo reutiliza
