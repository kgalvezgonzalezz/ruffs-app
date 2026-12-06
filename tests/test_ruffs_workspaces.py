"""RUFFS: espacios de trabajo por proyecto (src/workspaces.py)."""
import pytest


@pytest.fixture()
def data_dir(tmp_path, monkeypatch):
    import src.constants as constants
    monkeypatch.setattr(constants, "DATA_DIR", str(tmp_path))
    return tmp_path


def test_crud_per_owner(data_dir):
    from src import workspaces as w
    uni = w.create("ana", "Universidad")
    w.create("ana", "Trabajo")
    assert [x["name"] for x in w.list_workspaces("ana")] == ["Universidad", "Trabajo"]
    assert w.list_workspaces("luis") == []                     # cada persona los suyos
    with pytest.raises(ValueError):
        w.create("ana", "universidad")                         # nombre repetido
    with pytest.raises(ValueError):
        w.create("ana", "   ")
    assert w.update("ana", uni["id"], name="U. de Chile")["name"] == "U. de Chile"
    with pytest.raises(LookupError):
        w.update("luis", uni["id"], name="x")


def test_from_request_only_accepts_own_workspaces(data_dir):
    from src import workspaces as w
    ws = w.create("ana", "Trabajo")

    class Req:
        def __init__(self, v):
            self.headers = {w.HEADER: v}
    assert w.from_request(Req(ws["id"]), "ana") == ws["id"]
    assert w.from_request(Req(ws["id"]), "luis") is None
    assert w.from_request(Req("../../x"), "ana") is None
    assert w.from_request(Req(""), "ana") is None


def test_memory_visibility():
    from src.workspaces import filter_memories
    mem = [{"text": "me llamo Ana"}, {"text": "ramo de cálculo", "workspace": "uni"},
           {"text": "cliente ACME", "workspace": "trab"}]
    assert [m["text"] for m in filter_memories(mem, "uni")] == ["me llamo Ana", "ramo de cálculo"]
    assert [m["text"] for m in filter_memories(mem, None)] == ["me llamo Ana"]


def test_delete_moves_chats_and_docs_to_general(data_dir, monkeypatch, tmp_path):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    import core.database as database
    from src import workspaces as w

    engine = create_engine(f"sqlite:///{tmp_path / 'app.db'}")
    database.Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    monkeypatch.setattr(database, "SessionLocal", Session)
    ws = w.create("ana", "Trabajo")
    db = Session()
    db.add(database.Session(id="s1", name="chat", endpoint_url="x", model="m", owner="ana", workspace=ws["id"]))
    db.add(database.Document(id="d1", session_id="s1", title="t", current_content="c", owner="ana", workspace=ws["id"]))
    db.commit(); db.close()
    assert w.delete("ana", ws["id"]) == 2
    db = Session()
    assert db.query(database.Session).get("s1").workspace is None
    assert db.query(database.Document).get("d1").workspace is None
    db.close()
    assert w.list_workspaces("ana") == []
