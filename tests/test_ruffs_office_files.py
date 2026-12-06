"""RUFFS 1.2.0: planillas y Word que crea el agente (src/office_files.py)."""
import io
import json

import pytest


@pytest.fixture()
def data_dir(tmp_path, monkeypatch):
    import src.constants as constants
    monkeypatch.setattr(constants, "DATA_DIR", str(tmp_path))
    return tmp_path


@pytest.mark.parametrize("raw,expected", [
    ("$1.707.929", 1707929), ("$1,707,929.00", 1707929), ("2.016.107", 2016107),
    ("848,40", 848.4), ("1.234,56", 1234.56), ("12", 12), ("0.125", 0.125),
    ("(1.500)", -1500), ("-3,5", -3.5), (42, 42), ("abc", None), ("", None), ("1-2", None),
])
def test_parse_number(raw, expected):
    from src.office_files import parse_number
    assert parse_number(raw) == expected


def test_parse_date():
    import datetime as dt
    from src.office_files import parse_date
    assert parse_date("01/12/26") == dt.date(2026, 12, 1)
    assert parse_date("2026-12-31") == dt.date(2026, 12, 31)
    assert parse_date("mañana") is None


def test_build_xlsx_types_formats_and_totals():
    import datetime as dt
    from openpyxl import load_workbook
    from src.office_files import build_xlsx

    data, summary = build_xlsx({
        "columns": [{"header": "Fecha", "type": "date"}, {"header": "Meta", "type": "currency"}],
        "rows": [["01/12/26", "$1.707.929"], ["02/12/26", "$2.016.107"], ["25/12/26", "0"]],
        "totals": True,
    })
    ws = load_workbook(io.BytesIO(data)).active
    assert [c.value for c in ws[1]] == ["Fecha", "Meta"]
    assert ws["A2"].value.date() == dt.date(2026, 12, 1) and ws["A2"].number_format == "dd/mm/yyyy"
    assert ws["B2"].value == 1707929 and isinstance(ws["B2"].value, int)   # sin decimales
    assert ws["B2"].number_format.startswith('"$"#,##0') and ".00" not in ws["B2"].number_format
    assert ws["A5"].value == "Total" and ws["B5"].value == "=SUM(B2:B4)"
    assert ws.freeze_panes == "A2"
    assert summary[0]["total_rows"] == 3 and summary[0]["rows"][0] == ["01/12/2026", "$1.707.929"]


def test_build_xlsx_keeps_unparseable_text_and_several_sheets():
    from openpyxl import load_workbook
    from src.office_files import build_xlsx

    data, summary = build_xlsx({"sheets": [
        {"name": "Ventas", "columns": ["Producto", {"header": "Precio", "type": "number"}],
         "rows": [["Pan", "1,5"], ["Leche", "[?]"]]},
        {"name": "Ventas", "rows": [[1, 2]]},           # nombre repetido → «Ventas 2»
    ]})
    wb = load_workbook(io.BytesIO(data))
    assert wb.sheetnames == ["Ventas", "Ventas 2"]
    assert wb["Ventas"]["B2"].value == 1.5 and wb["Ventas"]["B3"].value == "[?]"
    assert [s["name"] for s in summary] == ["Ventas", "Ventas 2"]


def test_build_docx_markdown():
    from docx import Document
    from src.office_files import build_docx

    data = build_docx("Informe", "# Resumen\n\nTexto con **negrita**.\n\n- uno\n- dos\n\n"
                                 "| A | B |\n|---|---|\n| 1 | 2 |\n")
    doc = Document(io.BytesIO(data))
    texts = [p.text for p in doc.paragraphs]
    assert "Informe" in texts and "Resumen" in texts and "Texto con negrita." in texts
    assert any(r.bold for p in doc.paragraphs for r in p.runs if r.text == "negrita")
    assert [p.text for p in doc.paragraphs if p.style.name == "List Bullet"] == ["uno", "dos"]
    assert doc.tables[0].cell(1, 1).text == "2"


def test_tool_saves_file_for_owner_only(data_dir):
    from src import office_files as of
    res = of.tool_create_spreadsheet(json.dumps({
        "filename": "ventas/../diciembre", "columns": ["Fecha", "Meta"], "rows": [["01/12", "1"]]}), owner="ana")
    assert res["exit_code"] == 0 and res["file_kind"] == "xlsx"
    assert res["file_name"] == "diciembre.xlsx"
    fid = res["file_url"].rsplit("/", 1)[-1]
    assert of.find_file("ana", fid)[1] == "diciembre.xlsx"
    assert of.find_file("luis", fid) is None                 # otro usuario no lo ve
    assert of.find_file("ana", "../../etc") is None
    assert "[Descargar diciembre.xlsx](/api/generated-file/" in res["output"]


def test_tool_errors_are_reported():
    from src import office_files as of
    assert of.tool_create_spreadsheet("no es json")["exit_code"] == 1
    assert of.tool_create_word_document(json.dumps({"filename": "x"}))["exit_code"] == 1
