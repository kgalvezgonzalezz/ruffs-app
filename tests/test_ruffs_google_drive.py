"""RUFFS: Google Drive (buscar, leer, descargar, subir) con la conexión de Google."""

import json
import os
import time

import pytest

from src import google_drive as gd
from src import google_oauth as go
from tests.test_ruffs_google import CLIENT, env, fake_http, _connect  # noqa: F401


class _R:
    def __init__(self, code=200, data=None, content=b"", headers=None):
        self.status_code = code
        self._d = data if data is not None else {}
        self.content = content or json.dumps(self._d).encode()
        self.text = self.content.decode("utf-8", "replace")
        self.headers = headers or {}

    def json(self):
        return self._d


class FakeDrive:
    calls = []
    routes = {}

    def __init__(self, *a, **k):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def request(self, method, url, headers=None, params=None, json=None, content=None, **k):
        FakeDrive.calls.append({"method": method, "url": url, "headers": headers or {}, "params": params or {},
                                "json": json, "content": content})
        for (m, frag), resp in FakeDrive.routes.items():
            if m == method and frag in url:
                return resp(params or {}) if callable(resp) else resp
        return _R(404, {"error": {"message": "no"}})


@pytest.fixture()
def drive(env, fake_http, monkeypatch):  # noqa: F811
    import httpx
    FakeDrive.calls, FakeDrive.routes = [], {}
    monkeypatch.setattr(httpx, "Client", FakeDrive)
    _connect("kevin")
    return FakeDrive


def test_status_and_enable_link(drive):
    st = go.status("kevin")
    assert st["connected"] and st["drive"]
    assert "drive.googleapis.com" in st["enable_apis_url"] and "project=123" in st["enable_apis_url"]
    assert gd.has_scope("kevin")


def test_file_id_from_links():
    assert gd.file_id_from("https://docs.google.com/document/d/1AbCdEfGhIjKlMnOpQrStUv/edit") == "1AbCdEfGhIjKlMnOpQrStUv"
    assert gd.file_id_from("https://drive.google.com/open?id=1AbCdEfGhIjKlMnOpQ") == "1AbCdEfGhIjKlMnOpQ"
    assert gd.file_id_from("1AbCdEfGhIjKlMnOpQrStUvWx") == "1AbCdEfGhIjKlMnOpQrStUvWx"
    assert gd.file_id_from("presupuesto") == ""


def test_search_escapes_and_lists(drive):
    drive.routes[("GET", "/drive/v3/files")] = _R(200, {"files": [
        {"id": "f1", "name": "Presupuesto 2026", "mimeType": "application/vnd.google-apps.spreadsheet",
         "modifiedTime": "2026-12-01T10:00:00Z", "webViewLink": "https://docs.google.com/spreadsheets/d/f1"}]})
    res = gd.tool_google_drive(json.dumps({"action": "search", "query": "Kevin's presupuesto"}), "kevin")
    assert res["exit_code"] == 0 and "Presupuesto 2026" in res["output"] and "Hoja de cálculo de Google" in res["output"]
    q = drive.calls[-1]["params"]["q"]
    assert "Kevin\\'s presupuesto" in q and "trashed = false" in q
    assert drive.calls[-1]["headers"]["Authorization"].startswith("Bearer ")


def test_read_google_doc(drive):
    fid = "1DocIdAbcdefghijklmnopqr"
    drive.routes[("GET", f"/files/{fid}/export")] = _R(200, content="Hola, este es el acta.".encode())
    drive.routes[("GET", f"/files/{fid}")] = _R(200, {"id": fid, "name": "Acta", "mimeType": "application/vnd.google-apps.document",
                                                       "webViewLink": f"https://docs.google.com/document/d/{fid}"})
    res = gd.tool_google_drive(json.dumps({"action": "read", "file": f"https://docs.google.com/document/d/{fid}/edit"}), "kevin")
    assert res["exit_code"] == 0, res
    assert "Hola, este es el acta." in res["output"]
    exp = [c for c in drive.calls if "/export" in c["url"]][0]
    assert exp["params"]["mimeType"] == "text/plain"


def test_download_exports_and_shows_card(drive):
    fid = "1PdfFileIdAbcdefghijklmn"
    drive.routes[("GET", f"/files/{fid}/export")] = _R(200, content=b"PK\x03\x04docx")
    drive.routes[("GET", f"/files/{fid}")] = _R(200, {"id": fid, "name": "Informe", "mimeType": "application/vnd.google-apps.document"})
    res = gd.tool_google_drive(json.dumps({"action": "download", "file": fid}), "kevin")
    assert res["exit_code"] == 0, res
    assert res["file_name"] == "Informe.docx" and res["file_url"].startswith("/api/generated-file/")
    export_call = [c for c in drive.calls if "/export" in c["url"]][0]
    assert export_call["params"]["mimeType"].endswith("wordprocessingml.document")


def test_upload_last_file_resumable_into_folder(drive):
    from src import office_files as of
    of.save_file("kevin", "viejo.xlsx", b"PK old")
    time.sleep(0.02)
    fid, path = of.save_file("kevin", "nuevo.docx", b"PK nuevo")
    os.utime(path, (time.time() + 5, time.time() + 5))
    drive.routes[("POST", "/upload/drive/v3/files")] = _R(200, {}, headers={"Location": "https://upload.example/sess"})
    drive.routes[("GET", "/drive/v3/files")] = _R(200, {"files": []})       # carpeta no existe
    drive.routes[("POST", "/drive/v3/files")] = _R(200, {"id": "folder9"})   # se crea
    drive.routes[("PUT", "upload.example/sess")] = _R(200, {"id": "up1", "name": "nuevo", "webViewLink": "https://docs.google.com/document/d/up1"})
    res = gd.tool_google_drive(json.dumps({"action": "upload", "file": "last", "folder": "RUFFS", "convert": True}), "kevin")
    assert res["exit_code"] == 0, res
    assert "https://docs.google.com/document/d/up1" in res["output"]
    start = [c for c in drive.calls if c["method"] == "POST" and "/upload/" in c["url"]][0]
    meta = json.loads(start["content"])
    assert meta["parents"] == ["folder9"] and meta["mimeType"] == "application/vnd.google-apps.document"
    assert meta["name"] == "nuevo"
    put = [c for c in drive.calls if c["method"] == "PUT"][0]
    assert put["content"] == b"PK nuevo"


def test_upload_refuses_paths_outside(drive, tmp_path):
    res = gd.tool_google_drive(json.dumps({"action": "upload", "file": "C:/Windows/System32/drivers/etc/hosts"}), "kevin")
    assert res["exit_code"] == 1


def test_api_disabled_gives_enable_link(drive):
    drive.routes[("GET", "/drive/v3/files")] = _R(403, {"error": {"message": "Google Drive API has not been used in project 123 before or it is disabled.",
                                                                    "status": "PERMISSION_DENIED", "details": [{"reason": "SERVICE_DISABLED"}]}})
    res = gd.tool_google_drive('{"action": "search", "query": "x"}', "kevin")
    assert res["exit_code"] == 1 and "flows/enableapi" in res["error"]


def test_not_connected_and_missing_scope(env, fake_http, monkeypatch):  # noqa: F811
    res = gd.tool_google_drive('{"action": "search"}', "ana")
    assert res["exit_code"] == 1 and "no está conectado" in res["error"]
    # conectado sin el permiso de Drive (conexión antigua)
    fake_http.token_response = None
    go.save_client(json.dumps(CLIENT))
    go._save_tokens("ana", {"email": "usuario@gmail.com", "refresh_token": "r", "access_token": "a",
                            "expires_at": time.time() + 3000, "scope": f"openid email {go.SCOPE_MAIL} {go.SCOPE_CALENDAR}"})
    assert go.status("ana")["drive"] is False
    res = gd.tool_google_drive('{"action": "search"}', "ana")
    assert "Añadir Google Drive" in res["error"]


def test_desktop_folder_detection(tmp_path, monkeypatch):
    monkeypatch.setattr(gd.sys, "platform", "linux")
    monkeypatch.setattr(gd.os.path, "expanduser", lambda p: str(tmp_path) if p == "~" else p)
    assert gd.desktop_folder() == ""
    (tmp_path / "Google Drive").mkdir()
    assert gd.desktop_folder() == os.path.join(str(tmp_path), "Google Drive")


def test_tool_registered_everywhere():
    from src.agent_tools import TOOL_TAGS
    from src.tool_schemas import FUNCTION_TOOL_SCHEMAS, function_call_to_tool_block
    assert "google_drive" in TOOL_TAGS
    names = {t["function"]["name"] for t in FUNCTION_TOOL_SCHEMAS}
    assert "google_drive" in names
    blk = function_call_to_tool_block("google_drive", '{"action": "search", "query": "acta"}')
    assert blk.tool_type == "google_drive" and json.loads(blk.content)["query"] == "acta"
