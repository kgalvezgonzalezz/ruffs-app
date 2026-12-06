"""RUFFS: editar Excel y Word existentes (src/office_edit.py)."""
import io
import json
import zipfile

import pytest


@pytest.fixture()
def data_dir(tmp_path, monkeypatch):
    import src.constants as constants
    monkeypatch.setattr(constants, "DATA_DIR", str(tmp_path))
    return tmp_path


def _make_xlsx(owner="ana"):
    from src import office_files as of
    res = of.tool_create_spreadsheet(json.dumps({
        "filename": "ventas",
        "columns": [{"header": "Fecha", "type": "date"}, {"header": "Monto", "type": "currency"},
                    {"header": "Unidades", "type": "integer"}],
        "rows": [["01/12/26", "$300", 3], ["02/12/26", "$100", 1], ["03/12/26", "$200", 2]],
    }), owner=owner)
    return res["file_url"].rsplit("/", 1)[-1]


def test_xlsx_ops_columns_sort_format_and_chart(data_dir):
    from openpyxl import load_workbook
    from src import office_edit as oe, office_files as of
    fid = _make_xlsx()
    res = oe.tool_edit_spreadsheet(json.dumps({"file": fid, "operations": [
        {"op": "add_column", "header": "Precio unitario", "formula": "=B{r}/C{r}", "type": "currency"},
        {"op": "sort", "column": "B", "descending": True},
        {"op": "set", "cell": "A6", "value": "Nota"},
        {"op": "add_chart", "chart": "barras", "title": "Montos", "categories": "A2:A4", "values": ["B2:B4"]},
    ]}), owner="ana")
    assert res["exit_code"] == 0, res
    assert "Hoja1!D2" in res["file_changed"] and res["file_open"] is True
    path, _ = of.find_file("ana", fid)
    ws = load_workbook(path).active
    assert ws["D1"].value == "Precio unitario" and ws["D2"].value == "=B2/C2"
    assert [ws.cell(r, 2).value for r in (2, 3, 4)] == [300, 200, 100]     # ordenado
    assert len(ws._charts) == 1                                            # gráfico dibujado
    # Al reabrir y editar de nuevo, el gráfico sigue (se redibuja desde el archivo aparte)
    oe.apply_cell_edits(path, None, [{"cell": "C2", "value": "4"}])
    ws = load_workbook(path).active
    assert ws["C2"].value == 4 and len(ws._charts) == 1
    model = oe.xlsx_model(path, "ventas.xlsx", fid)
    s = model["sheets"][0]
    assert s["cells"]["D2"]["f"] == "=B2/C2" and s["cells"]["A2"]["t"] == "d"
    assert s["charts"][0]["type"] == "column" and s["charts"][0]["values"] == ["B2:B4"]


def test_xlsx_errors_are_clear(data_dir):
    from src import office_edit as oe
    fid = _make_xlsx()
    r = oe.tool_edit_spreadsheet(json.dumps({"file": fid, "operations": [{"op": "volar"}]}), owner="ana")
    assert r["exit_code"] == 1 and "Operación 1" in r["error"]
    r = oe.tool_edit_spreadsheet(json.dumps({"file": fid}), owner="luis")        # otro usuario
    assert r["exit_code"] == 1
    r = oe.tool_edit_spreadsheet(json.dumps({"file": fid, "operations": []}), owner="ana")
    assert r["exit_code"] == 0 and "Hoja «Hoja1»" in r["output"]                # sin ops = leer


def test_docx_ops_keep_formatting(data_dir):
    from docx import Document
    from src import office_edit as oe, office_files as of
    res = of.tool_create_word_document(json.dumps({
        "filename": "carta", "title": "Carta", "content": "# Saludo\n\nHola **Ana**, te escribo en 2025.\n\n- uno\n- dos"}),
        owner="ana")
    fid = res["file_url"].rsplit("/", 1)[-1]
    r = oe.tool_edit_word_document(json.dumps({"file": fid, "operations": [
        {"op": "replace", "find": "2025", "replace": "2026"},
        {"op": "insert_after", "find": "Saludo", "content": "Párrafo nuevo."},
        {"op": "append", "content": "## Despedida\n\nChao."},
    ]}), owner="ana")
    assert r["exit_code"] == 0, r
    path, _ = of.find_file("ana", fid)
    doc = Document(path)
    texts = [p.text for p in doc.paragraphs]
    assert "Párrafo nuevo." in texts and "Despedida" in texts and any("2026" in t for t in texts)
    hola = next(p for p in doc.paragraphs if "Hola" in p.text)
    assert any(run.bold and run.text == "Ana" for run in hola.runs)          # negrita conservada
    assert "Párrafo nuevo." in oe.docx_model(path, "carta.docx", fid)["text"]


def test_word_op_not_found(data_dir):
    from src import office_edit as oe, office_files as of
    fid = of.tool_create_word_document(json.dumps({"filename": "x", "content": "Hola"}), owner="ana")["file_url"].rsplit("/", 1)[-1]
    r = oe.tool_edit_word_document(json.dumps({"file": fid, "operations": [{"op": "delete", "find": "nada"}]}), owner="ana")
    assert r["exit_code"] == 1 and "no encontré" in r["error"]


def test_parse_range():
    from src.office_edit import parse_range
    assert parse_range("B2:D10") == (None, 2, 2, 4, 10)
    assert parse_range("'Hoja 1'!A1") == ("Hoja 1", 1, 1, 1, 1)
    with pytest.raises(ValueError):
        parse_range("hola")


def test_new_paragraph_after_heading_is_normal(data_dir):
    """Un párrafo nuevo después de un título no hereda el estilo del título."""
    from docx import Document
    from src import office_edit as oe, office_files as of
    fid, _ = of.create_blank("ana", "docx")
    path, _ = of.find_file("ana", fid)
    oe.save_docx_text(path, "# Hola\n\nPrimer párrafo.\n\n- uno\n- dos\n\nFinal.\n")
    styles = {p.text: p.style.name for p in Document(path).paragraphs if p.text}
    assert styles["Hola"].startswith("Heading") and styles["Primer párrafo."] == "Normal"
    assert "List" in styles["uno"] and styles["Final."] == "Normal"
    assert oe.docx_text(path) == "# Hola\n\nPrimer párrafo.\n\n- uno\n- dos\n\nFinal.\n"


def test_blank_files_import_and_recent(data_dir):
    from src import office_files as of
    x, xname = of.create_blank("ana", "xlsx")
    of.create_blank("ana", "docx", "Mi carta")
    assert xname == "Libro1.xlsx"
    assert [f["name"] for f in of.list_recent("ana")][:2] in (["Mi carta.docx", "Libro1.xlsx"], ["Libro1.xlsx", "Mi carta.docx"])
    with pytest.raises(ValueError):
        of.import_bytes("ana", "viejo.xls", b"PK..")
    with pytest.raises(ValueError):
        of.import_bytes("ana", "falso.xlsx", b"no es zip")
    fid, name, kind = of.import_bytes("ana", "tabla.xlsx", of.blank_bytes("xlsx"))
    assert kind == "xlsx" and of.find_file("ana", fid)[1] == "tabla.xlsx"
