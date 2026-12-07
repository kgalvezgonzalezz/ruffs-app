"""RUFFS: carteles con texto exacto, tope de imágenes por mensaje y carpetas reales."""
import io
import json

import pytest


@pytest.fixture()
def data_dir(tmp_path, monkeypatch):
    import src.constants as constants
    import src.image_gen as ig
    monkeypatch.setattr(constants, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(ig, "IMG_DIR", tmp_path / "generated_images")
    return tmp_path


SPEC = {"eyebrow": "Florsheim Imperio", "title": "Próximos Cumpleaños 2027",
        "items": [{"title": "Dayanna", "value": "4 de Enero", "highlight": True},
                  "Kevin - 23 de Abril", "Waldo - 13 de Julio", "Ignacio - 13 de Noviembre"],
        "footer": "RRHH · 2027"}


@pytest.mark.parametrize("style", ["editorial", "bold", "minimal"])
def test_render_letter_pdf_and_png(style):
    from PIL import Image
    from src.poster import render
    png, pdf, size = render({**SPEC, "style": style})
    assert size == (2550, 3300)                                   # carta a 300 ppp
    assert Image.open(io.BytesIO(png)).info.get("dpi")[0] == pytest.approx(300, abs=1)
    assert pdf.startswith(b"%PDF")


def test_a4_landscape_and_long_lists():
    from src.poster import render
    many = {**SPEC, "size": "a4", "orientation": "landscape",
            "items": [{"title": f"Persona {i} con un nombre muy largo para probar", "value": f"{i} de Mayo",
                       "detail": "Sala A · 10:00"} for i in range(20)], "notes": ["Texto final"]}
    _, _, size = render(many)
    assert size == (3508, 2480)


def test_items_from_strings_and_title_required():
    from src.poster import _items, build_poster
    assert _items(["Kevin - 23 de Abril", "Solo nombre"]) == [
        {"title": "Kevin", "value": "23 de Abril", "detail": "", "highlight": False},
        {"title": "Solo nombre", "value": "", "detail": "", "highlight": False}]
    with pytest.raises(ValueError):
        build_poster({"items": ["a - b"]})


def test_tool_saves_gallery_png_and_pdf_and_edit_image_can_load_it(data_dir):
    from src import image_gen, office_files as of
    from src.poster import tool_create_poster
    res = tool_create_poster(json.dumps(SPEC), owner="ana", session_id=None)
    assert res["exit_code"] == 0 and res["file_kind"] == "pdf"
    assert res["image_url"].startswith("/api/generated-image/") and res["file_url"].startswith("/api/generated-file/")
    fid = res["file_url"].rsplit("/", 1)[-1]
    assert of.find_file("ana", fid)[1].endswith(".pdf")
    # edit_image puede tomar el cartel como imagen de partida
    images, missing = image_gen.load_images([res["image_url"]], "ana")
    assert images and images[0][1] == "image/png" and not missing


def test_tool_reports_errors(data_dir):
    from src.poster import tool_create_poster
    assert tool_create_poster("no es json")["exit_code"] == 1
    assert tool_create_poster(json.dumps({"items": []}))["exit_code"] == 1


@pytest.mark.parametrize("msg,expected", [
    ("hazme un cartel para imprimir", 2),
    ("genera 4 variantes del logo", 4),
    ("quiero tres versiones distintas", 3),
    ("dame 50 imágenes", 10),
    ("", 2),
])
def test_image_limit_per_message(msg, expected, monkeypatch):
    from src import image_budget
    monkeypatch.delenv("RUFFS_MAX_IMAGES_PER_MESSAGE", raising=False)
    assert image_budget.limit_for(msg) == expected


def test_image_limit_can_be_disabled(monkeypatch):
    from src import image_budget
    monkeypatch.setenv("RUFFS_MAX_IMAGES_PER_MESSAGE", "0")
    assert image_budget.limit_for("lo que sea") == 0
    assert "create_poster" in image_budget.blocked_message("generate_image", 2, 2)


def test_user_folders_only_existing(monkeypatch, tmp_path):
    import src.user_folders as uf
    monkeypatch.setattr(uf, "_cache", None)
    monkeypatch.setattr(uf.sys, "platform", "linux")
    monkeypatch.setattr(uf.os.path, "expanduser", lambda p: str(tmp_path) if p == "~" else p)
    (tmp_path / "Desktop").mkdir()
    monkeypatch.setattr(uf.subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(OSError()))
    f = uf.folders()
    assert f == {"Escritorio": str(tmp_path / "Desktop")}
    assert "Escritorio:" in uf.prompt_line()
