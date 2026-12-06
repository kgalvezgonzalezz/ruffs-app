"""RUFFS: editar planillas (.xlsx) y documentos de Word (.docx) — por el agente
y desde el editor de Office de RUFFS.

* Los archivos viven en ``data/generated_files/<dueño>/`` (src/office_files.py).
  Un Excel o Word que la persona adjuntó se copia ahí una vez y se edita la
  copia: el adjunto original no se toca.
* Excel: operaciones (``apply_xlsx_ops``) — escribir celdas o rangos, agregar
  filas o columnas (también con fórmula por fila), borrar, dar formato,
  ordenar, hojas y **gráficos**. openpyxl no conserva gráficos al reabrir un
  archivo, así que los de RUFFS se guardan aparte (``<id>.charts.json``) y se
  vuelven a dibujar en cada guardado.
* Word: el texto del documento como líneas (formato de src/docx_doc.py: ``#``
  títulos, ``-`` listas, ``**negrita**``, tablas Markdown) y los cambios se
  aplican SOBRE el original con ``docx_doc.export_bytes``: lo que no cambia
  conserva su formato.
* ``xlsx_model`` / ``docx_model`` dan lo que muestra el editor.
"""
from __future__ import annotations

import datetime as _dt
import json
import os
import re
import shutil
from typing import Any, Dict, List, Optional, Tuple

from src import office_files as of

MAX_VIEW_ROWS = 5000
MAX_VIEW_COLS = 80
MAX_CHANGED = 3000
_CELL_RE = re.compile(r"^\$?([A-Za-z]{1,3})\$?(\d{1,7})$")
_RANGE_RE = re.compile(r"^(?:'?([^'!]+)'?!)?\$?([A-Za-z]{1,3})\$?(\d{1,7})(?::\$?([A-Za-z]{1,3})\$?(\d{1,7}))?$")
CHART_TYPES = ("column", "bar", "line", "pie")


# ─── Archivos ────────────────────────────────────────────────────────────────

def _kind(name: str) -> Optional[str]:
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    return ext if ext in ("xlsx", "docx") else None


def resolve(ref: str, owner: Optional[str], session_id: Optional[str] = None) -> Tuple[str, str, str, str]:
    """(file_id, ruta, nombre, tipo) del archivo a editar.

    ``ref``: id de un archivo creado (o su /api/generated-file/<id>), id de un
    adjunto .xlsx/.docx (se copia), o «last» = el último archivo de este chat."""
    ref = (ref or "").strip()
    if not ref or ref.lower() in ("last", "ultimo", "último", "latest"):
        ref = _last_file_in_session(session_id, owner) or ""
        if not ref:
            raise LookupError("No hay un Excel o Word en este chat. Indica el archivo.")
    m = re.search(r"([0-9a-f]{32})", ref)
    if m and "generated-file" in ref or (m and len(ref) == 32):
        found = of.find_file(owner, m.group(1))
        if found:
            path, name = found
            kind = _kind(name)
            if kind:
                return m.group(1), path, name, kind
    # ¿Un adjunto? Se copia a los archivos creados (el original no se toca).
    try:
        from src.constants import UPLOAD_DIR
        from src.upload_handler import UploadHandler
        info = UploadHandler(os.path.dirname(os.path.abspath(UPLOAD_DIR)), UPLOAD_DIR).resolve_upload(ref, owner=owner)
    except Exception:
        info = None
    if info and info.get("path"):
        name = info.get("name") or info.get("original_name") or os.path.basename(info["path"])
        kind = _kind(name) or _kind(info["path"])
        if kind:
            return import_file(owner, info["path"], name, kind)
    raise LookupError(f"No encontré el archivo «{ref}». Usa el id del archivo creado o del adjunto.")


def import_file(owner: Optional[str], src_path: str, name: str, kind: str) -> Tuple[str, str, str, str]:
    safe = of.safe_filename(name, kind)
    with open(src_path, "rb") as f:
        data = f.read()
    fid, path = of.save_file(owner, safe, data)
    return fid, path, safe, kind


def _last_file_in_session(session_id: Optional[str], owner: Optional[str]) -> Optional[str]:
    if not session_id:
        return None
    try:
        from src.ai_interaction import get_session_manager
        sess = get_session_manager().get_session(session_id)
    except Exception:
        return None
    for msg in reversed(getattr(sess, "history", None) or []):
        meta = getattr(msg, "metadata", None) or (msg.get("metadata") if isinstance(msg, dict) else None) or {}
        for ev in reversed(meta.get("tool_events") or []):
            url = ev.get("file_url") or ""
            if "/api/generated-file/" in url:
                return url
        for a in reversed(meta.get("attachments") or []):
            if _kind(str(a.get("name") or "")):
                return a.get("id")
    return None


def _charts_path(path: str) -> str:
    d, base = os.path.split(path)
    return os.path.join(d, base.split("__", 1)[0] + ".charts.json")


def load_charts(path: str) -> List[Dict[str, Any]]:
    try:
        with open(_charts_path(path), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def save_charts(path: str, charts: List[Dict[str, Any]]) -> None:
    p = _charts_path(path)
    if charts:
        with open(p, "w", encoding="utf-8") as f:
            json.dump(charts, f, ensure_ascii=False)
    elif os.path.exists(p):
        os.remove(p)


# ─── Excel: utilidades ───────────────────────────────────────────────────────

def _col_idx(letters: str) -> int:
    from openpyxl.utils import column_index_from_string
    return column_index_from_string(letters.upper())


def _col_letter(idx: int) -> str:
    from openpyxl.utils import get_column_letter
    return get_column_letter(idx)


def parse_range(text: str) -> Tuple[Optional[str], int, int, int, int]:
    """«Hoja!A1:C5» → (hoja, col1, fila1, col2, fila2)."""
    m = _RANGE_RE.match(str(text or "").strip())
    if not m:
        raise ValueError(f"Rango no válido: «{text}»")
    sheet, c1, r1, c2, r2 = m.groups()
    c2, r2 = c2 or c1, r2 or r1
    a, b = sorted((_col_idx(c1), _col_idx(c2)))
    r_a, r_b = sorted((int(r1), int(r2)))
    return sheet, a, r_a, b, r_b


def _sheet(wb, name: Optional[str]):
    if not name:
        return wb.active
    for ws in wb.worksheets:
        if ws.title.lower() == str(name).lower():
            return ws
    raise ValueError(f"No existe la hoja «{name}». Hojas: {', '.join(ws.title for ws in wb.worksheets)}")


def _value(v: Any, ctype: Optional[str] = None, decimals: Optional[int] = None) -> Any:
    if ctype:
        spec = of._col_spec({"header": "x", "type": ctype, "decimals": decimals}, 0)
        return of.convert_cell(v, spec)
    if isinstance(v, str) and v.strip().startswith("="):
        return v.strip()
    return v


def _apply_format(cell, ctype: Optional[str], decimals: Optional[int], bold=None, fill=None, color=None, align=None):
    from openpyxl.styles import Alignment, Font, PatternFill
    if ctype:
        spec = of._col_spec({"header": "x", "type": ctype, "decimals": decimals}, 0)
        fmt = of._number_format(spec)
        if fmt:
            cell.number_format = fmt
        if isinstance(cell.value, str) and not cell.value.startswith("="):
            conv = of.convert_cell(cell.value, spec)
            if not isinstance(conv, str):
                cell.value = conv
    if bold is not None or color:
        f = cell.font
        cell.font = Font(name=f.name, size=f.size, bold=bool(bold) if bold is not None else f.bold,
                         italic=f.italic, color=(color.lstrip("#").upper() if color else f.color))
    if fill:
        cell.fill = PatternFill("solid", fgColor=str(fill).lstrip("#").upper())
    if align in ("left", "center", "right"):
        cell.alignment = Alignment(horizontal=align, vertical=cell.alignment.vertical)


def _redraw_charts(wb, charts: List[Dict[str, Any]]) -> List[str]:
    """Vuelve a dibujar los gráficos de RUFFS (openpyxl los pierde al reabrir)."""
    from openpyxl.chart import BarChart, LineChart, PieChart, Reference
    warnings = []
    for ws in wb.worksheets:
        ws._charts = []
    for i, spec in enumerate(charts):
        try:
            ws = _sheet(wb, spec.get("sheet"))
            t = spec.get("type", "column")
            if t == "line":
                ch = LineChart()
            elif t == "pie":
                ch = PieChart()
            else:
                ch = BarChart()
                ch.type = "bar" if t == "bar" else "col"
            ch.title = spec.get("title") or None
            ch.height, ch.width = 9, 16
            _, c1, r1, c2, r2 = parse_range(spec["categories"]) if spec.get("categories") else (None, 0, 0, 0, 0)
            for j, vr in enumerate(spec.get("values") or []):
                _, a, ra, b, rb = parse_range(vr)
                ref = Reference(ws, min_col=a, min_row=ra, max_col=b, max_row=rb)
                ch.add_data(ref, titles_from_data=bool(spec.get("titles_from_data")))
                titles = spec.get("series_titles") or []
                if j < len(titles) and titles[j] and ch.series:
                    from openpyxl.chart.series import SeriesLabel
                    ch.series[-1].tx = SeriesLabel(v=str(titles[j]))
            if spec.get("categories"):
                ch.set_categories(Reference(ws, min_col=c1, min_row=r1, max_col=c2, max_row=r2))
            if t != "pie":
                ch.y_axis.title = spec.get("y_title") or None
                ch.x_axis.title = spec.get("x_title") or None
                ch.legend = None if len(spec.get("values") or []) < 2 else ch.legend
            ws.add_chart(ch, spec.get("anchor") or "E2")
        except Exception as e:  # un gráfico roto no impide guardar
            warnings.append(f"Gráfico {i + 1}: {e}")
    return warnings


def _load_wb(path: str):
    from openpyxl import load_workbook
    return load_workbook(path)


def _save_wb(wb, path: str) -> List[str]:
    warnings = _redraw_charts(wb, load_charts(path))
    tmp = path + ".tmp"
    wb.save(tmp)
    os.replace(tmp, path)
    return warnings


# ─── Excel: operaciones del agente ───────────────────────────────────────────

def apply_xlsx_ops(path: str, ops: List[Dict[str, Any]], default_sheet: Optional[str] = None) -> Dict[str, Any]:
    """Aplica las operaciones y guarda. Devuelve {"changed": [...], "notes": [...]}."""
    from openpyxl.utils import get_column_letter
    wb = _load_wb(path)
    charts = load_charts(path)
    changed: List[str] = []
    notes: List[str] = []

    def mark(ws, col, row):
        if len(changed) < MAX_CHANGED:
            changed.append(f"{ws.title}!{get_column_letter(col)}{row}")

    for n, op in enumerate(ops or [], 1):
        if not isinstance(op, dict):
            raise ValueError(f"Operación {n}: debe ser un objeto")
        kind = str(op.get("op") or "").lower()
        sheet_name = op.get("sheet") or default_sheet
        ctype, dec = op.get("type"), op.get("decimals")
        try:
            if kind == "add_sheet":
                name = str(op.get("name") or f"Hoja{len(wb.worksheets) + 1}")[:31]
                wb.create_sheet(name)
                notes.append(f"Hoja «{name}» creada")
                continue
            if kind == "delete_sheet":
                ws = _sheet(wb, op.get("name") or sheet_name)
                if len(wb.worksheets) == 1:
                    raise ValueError("no se puede borrar la única hoja")
                wb.remove(ws)
                charts = [c for c in charts if (c.get("sheet") or "").lower() != ws.title.lower()]
                continue
            ws = _sheet(wb, sheet_name)
            if kind == "rename_sheet":
                old = ws.title
                ws.title = str(op.get("new_name") or op.get("name"))[:31]
                for c in charts:
                    if (c.get("sheet") or "").lower() == old.lower():
                        c["sheet"] = ws.title
                continue
            if kind == "set":
                _, c, r, _, _ = parse_range(op["cell"])
                cell = ws.cell(row=r, column=c, value=_value(op.get("value"), ctype, dec))
                if ctype:
                    _apply_format(cell, ctype, dec)
                mark(ws, c, r)
            elif kind in ("set_range", "write"):
                _, c0, r0, _, _ = parse_range(op.get("start") or op.get("cell") or "A1")
                for i, row in enumerate(op.get("rows") or []):
                    row = row if isinstance(row, list) else [row]
                    for j, v in enumerate(row):
                        ws.cell(row=r0 + i, column=c0 + j, value=_value(v))
                        mark(ws, c0 + j, r0 + i)
            elif kind in ("append_rows", "add_rows"):
                start = ws.max_row + 1 if ws.max_row > 1 or ws.cell(1, 1).value is not None else 1
                for i, row in enumerate(op.get("rows") or []):
                    row = row if isinstance(row, list) else [row]
                    for j, v in enumerate(row):
                        src = ws.cell(row=max(start - 1, 1), column=j + 1)
                        cell = ws.cell(row=start + i, column=j + 1, value=_value(v))
                        if src.number_format and start > 2:
                            cell.number_format = src.number_format
                        mark(ws, j + 1, start + i)
            elif kind in ("add_column", "insert_column"):
                header = op.get("header")
                pos = op.get("position") or op.get("column")
                last_row = op.get("to_row") or max(ws.max_row, 1)
                if pos:
                    col = _col_idx(str(pos))
                    if kind == "insert_column" or ws.cell(1, col).value is not None:
                        ws.insert_cols(col)
                else:
                    col = ws.max_column + 1 if ws.cell(1, 1).value is not None else 1
                if header is not None:
                    ws.cell(row=1, column=col, value=header)
                    hdr_src = ws.cell(row=1, column=max(col - 1, 1))
                    ws.cell(row=1, column=col)._style = hdr_src._style
                    mark(ws, col, 1)
                values, formula = op.get("values"), op.get("formula")
                first = 2 if header is not None else 1
                if values is not None:
                    for i, v in enumerate(values):
                        cell = ws.cell(row=first + i, column=col, value=_value(v, ctype, dec))
                        _apply_format(cell, ctype, dec)
                        mark(ws, col, first + i)
                elif formula:
                    for r in range(first, int(last_row) + 1):
                        if r > first and all(ws.cell(r, cc).value in (None, "") for cc in range(1, col)):
                            continue
                        cell = ws.cell(row=r, column=col, value=str(formula).replace("{r}", str(r)).replace("{row}", str(r)))
                        _apply_format(cell, ctype, dec)
                        mark(ws, col, r)
                ws.column_dimensions[get_column_letter(col)].width = max(10, len(str(header or "")) + 4)
            elif kind == "delete_rows":
                a, b = int(op.get("from") or op.get("row")), int(op.get("to") or op.get("from") or op.get("row"))
                ws.delete_rows(min(a, b), abs(b - a) + 1)
                notes.append(f"Filas {min(a, b)}–{max(a, b)} borradas")
            elif kind == "delete_columns":
                a = _col_idx(str(op.get("from") or op.get("column")))
                b = _col_idx(str(op.get("to") or op.get("from") or op.get("column")))
                ws.delete_cols(min(a, b), abs(b - a) + 1)
            elif kind == "format":
                _, c1, r1, c2, r2 = parse_range(op["range"])
                for r in range(r1, r2 + 1):
                    for c in range(c1, c2 + 1):
                        _apply_format(ws.cell(r, c), ctype, dec, op.get("bold"), op.get("fill"), op.get("color"), op.get("align"))
                        mark(ws, c, r)
                if op.get("width"):
                    for c in range(c1, c2 + 1):
                        ws.column_dimensions[get_column_letter(c)].width = float(op["width"])
            elif kind == "sort":
                col = _col_idx(str(op.get("column") or "A"))
                header = op.get("header", True)
                first = 2 if header else 1
                last = ws.max_row
                while last >= first and all(ws.cell(last, c).value in (None, "") for c in range(1, ws.max_column + 1)):
                    last -= 1
                # Una fila final con =SUM/«Total» no se ordena
                if last >= first and (str(ws.cell(last, 1).value or "").lower().startswith("total")
                                      or any(str(ws.cell(last, c).value or "").upper().startswith("=SUM") for c in range(1, ws.max_column + 1))):
                    last -= 1
                rows = []
                for r in range(first, last + 1):
                    rows.append([(ws.cell(r, c).value, ws.cell(r, c)._style) for c in range(1, ws.max_column + 1)])

                def key(row):
                    v = row[col - 1][0]
                    if v is None:
                        return (2, 0)
                    if isinstance(v, (int, float)):
                        return (0, v)
                    if isinstance(v, (_dt.date, _dt.datetime)):
                        return (0, v.toordinal() if isinstance(v, _dt.date) else v.timestamp())
                    return (1, str(v).lower())
                rows.sort(key=key, reverse=bool(op.get("descending")))
                for i, row in enumerate(rows):
                    for j, (v, st) in enumerate(row):
                        cell = ws.cell(first + i, j + 1, v)
                        cell._style = st
                        mark(ws, j + 1, first + i)
            elif kind in ("add_chart", "chart"):
                t = str(op.get("chart_type") or op.get("kind") or op.get("type_of_chart") or op.get("chart") or "column").lower()
                t = {"barras": "column", "columnas": "column", "column": "column", "col": "column", "bar": "bar",
                     "horizontal": "bar", "línea": "line", "linea": "line", "lineas": "line", "line": "line",
                     "torta": "pie", "pastel": "pie", "pie": "pie", "circular": "pie"}.get(t, "column")
                values = op.get("values") or op.get("data")
                if isinstance(values, str):
                    values = [values]
                if not values:
                    raise ValueError("faltan los datos del gráfico ('values', p. ej. \"B2:B32\")")
                for v in values:
                    parse_range(v)
                if op.get("categories"):
                    parse_range(op["categories"])
                spec = {"sheet": ws.title, "type": t, "title": op.get("title") or "", "values": values,
                        "categories": op.get("categories") or "", "series_titles": op.get("series_titles") or [],
                        "anchor": op.get("anchor") or f"{get_column_letter(ws.max_column + 2)}2",
                        "x_title": op.get("x_title") or "", "y_title": op.get("y_title") or ""}
                charts.append(spec)
                notes.append(f"Gráfico «{spec['title'] or t}» agregado en {spec['anchor']}")
            elif kind in ("remove_charts", "delete_charts"):
                charts = [c for c in charts if (c.get("sheet") or "").lower() != ws.title.lower()]
            elif kind == "freeze":
                ws.freeze_panes = op.get("cell") or "A2"
            else:
                raise ValueError(f"operación desconocida «{kind}»")
        except (KeyError, TypeError) as e:
            raise ValueError(f"Operación {n} ({kind}): falta o sobra un dato ({e})")
        except ValueError as e:
            raise ValueError(f"Operación {n} ({kind}): {e}")
    save_charts(path, charts)
    notes += _save_wb(wb, path)
    return {"changed": changed, "notes": notes}


def apply_cell_edits(path: str, sheet: Optional[str], edits: List[Dict[str, Any]]) -> List[str]:
    """Cambios hechos a mano en el editor: [{"cell": "B3", "value": "…"}]."""
    ops = []
    for e in edits or []:
        v = e.get("value")
        if isinstance(v, str) and not v.startswith("="):
            n = of.parse_number(v) if re.fullmatch(r"[\s$€%()\-\d.,]+", v or "") else None
            if n is not None and v.strip():
                v = int(n) if float(n).is_integer() and "," not in v.split(".")[-1] else n
        ops.append({"op": "set", "cell": e["cell"], "value": v if v != "" else None, "sheet": sheet})
    return apply_xlsx_ops(path, ops, sheet)["changed"]


# ─── Excel: lo que muestra el editor ─────────────────────────────────────────

def _cell_json(cell) -> Optional[Dict[str, Any]]:
    v = cell.value
    if v is None and not cell.has_style:
        return None
    out: Dict[str, Any] = {}
    if isinstance(v, (_dt.datetime, _dt.date)):
        out["v"], out["t"] = v.strftime("%Y-%m-%d"), "d"
    elif isinstance(v, str) and v.startswith("="):
        out["f"] = v
    elif isinstance(v, bool):
        out["v"] = v
    elif isinstance(v, (int, float)):
        out["v"], out["t"] = v, "n"
    elif v is not None:
        out["v"] = str(v)
    fmt = cell.number_format
    if fmt and fmt != "General":
        out["nf"] = fmt
    if cell.font is not None and cell.font.bold:
        out["b"] = 1
    if cell.font is not None and cell.font.italic:
        out["i"] = 1
    try:
        if cell.fill is not None and cell.fill.fill_type == "solid":
            rgb = cell.fill.fgColor.rgb
            if isinstance(rgb, str) and len(rgb) >= 6 and rgb[-6:] not in ("000000",):
                out["bg"] = "#" + rgb[-6:]
        if cell.font is not None and cell.font.color is not None and isinstance(cell.font.color.rgb, str):
            rgb = cell.font.color.rgb
            if len(rgb) >= 6 and rgb[-6:] not in ("000000",):
                out["fg"] = "#" + rgb[-6:]
    except Exception:
        pass
    if cell.alignment is not None and cell.alignment.horizontal in ("center", "right", "left"):
        out["al"] = cell.alignment.horizontal
    return out or None


def xlsx_model(path: str, name: str, file_id: str) -> Dict[str, Any]:
    from openpyxl.utils import get_column_letter
    wb = _load_wb(path)
    sheets = []
    truncated = False
    for ws in wb.worksheets:
        nrows, ncols = ws.max_row or 1, ws.max_column or 1
        if nrows > MAX_VIEW_ROWS or ncols > MAX_VIEW_COLS:
            truncated = True
        cells: Dict[str, Any] = {}
        for row in ws.iter_rows(min_row=1, max_row=min(nrows, MAX_VIEW_ROWS), max_col=min(ncols, MAX_VIEW_COLS)):
            for cell in row:
                j = _cell_json(cell)
                if j:
                    cells[f"{get_column_letter(cell.column)}{cell.row}"] = j
        widths = {}
        for letter, dim in ws.column_dimensions.items():
            if dim.width:
                widths[letter] = round(dim.width * 7 + 5)
        sheets.append({"name": ws.title, "rows": min(nrows, MAX_VIEW_ROWS), "cols": min(ncols, MAX_VIEW_COLS),
                       "cells": cells, "widths": widths, "freeze": ws.freeze_panes or "",
                       "charts": [c for c in load_charts(path) if (c.get("sheet") or "").lower() == ws.title.lower()]})
    return {"kind": "xlsx", "id": file_id, "name": name, "sheets": sheets,
            "active": wb.worksheets.index(wb.active) if wb.active in wb.worksheets else 0,
            "truncated": truncated, "url": of.file_url(file_id)}


def xlsx_text_preview(path: str, max_rows: int = 40) -> str:
    """Las primeras filas de cada hoja como tabla (para que el agente vea el archivo)."""
    wb = _load_wb(path)
    out = []
    for ws in wb.worksheets:
        rows = list(ws.iter_rows(min_row=1, max_row=min(ws.max_row, max_rows), values_only=True))
        out.append(f"Hoja «{ws.title}» ({ws.max_row} filas × {ws.max_column} columnas):")
        for i, r in enumerate(rows, 1):
            vals = ["" if v is None else (v.strftime("%d/%m/%Y") if isinstance(v, (_dt.date, _dt.datetime)) else str(v)) for v in r]
            out.append(f"{i}: " + " | ".join(vals))
        if ws.max_row > max_rows:
            out.append(f"(… {ws.max_row - max_rows} filas más)")
        charts = [c for c in load_charts(path) if (c.get("sheet") or "").lower() == ws.title.lower()]
        for c in charts:
            out.append(f"Gráfico: {c['type']} «{c.get('title') or ''}» datos {', '.join(c['values'])} categorías {c.get('categories') or '-'}")
    return "\n".join(out)


# ─── Word ────────────────────────────────────────────────────────────────────

_MARKER = '<!-- docx_source id="00000000000000000000000000000000" -->'


def docx_text(path: str) -> str:
    """Texto del documento, una línea por párrafo (sin la marca de origen)."""
    from src import docx_doc
    text = docx_doc.to_editor_text(path, "0" * 32)
    if not text.startswith("<!--"):
        return text
    parts = text.split("\n", 2)
    return parts[2] if len(parts) > 2 else ""      # documento vacío


def save_docx_text(path: str, text: str) -> List[str]:
    """Aplica el texto editado sobre el .docx (conserva el formato de lo que no cambió)."""
    from src import docx_doc
    data, warnings = docx_doc.export_bytes(path, _MARKER + "\n\n" + (text or ""))
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, path)
    return warnings


def docx_model(path: str, name: str, file_id: str) -> Dict[str, Any]:
    return {"kind": "docx", "id": file_id, "name": name, "text": docx_text(path), "url": of.file_url(file_id)}


def _find_line(lines: List[str], needle: str) -> int:
    n = (needle or "").strip().lower()
    if not n:
        raise ValueError("falta el texto a buscar ('find')")
    for i, line in enumerate(lines):
        if n in re.sub(r"[*_`#]", "", line).lower() or n in line.lower():
            return i
    raise ValueError(f"no encontré «{needle}» en el documento")


def apply_docx_ops(path: str, ops: List[Dict[str, Any]]) -> Dict[str, Any]:
    lines = docx_text(path).rstrip("\n").split("\n")
    changed: List[int] = []
    for n, op in enumerate(ops or [], 1):
        kind = str((op or {}).get("op") or "").lower()
        try:
            content = str(op.get("content") or op.get("text") or "")
            new = content.replace("\r\n", "\n").split("\n") if content else []
            if kind == "replace":
                find, repl = str(op.get("find") or ""), str(op.get("replace") if op.get("replace") is not None else "")
                if not find:
                    raise ValueError("falta 'find'")
                hits = 0
                for i, line in enumerate(lines):
                    if find in line:
                        lines[i] = line.replace(find, repl) if op.get("all", True) else line.replace(find, repl, 1)
                        changed.append(i)
                        hits += 1
                        if not op.get("all", True):
                            break
                if not hits:
                    raise ValueError(f"no encontré «{find}»")
            elif kind == "append":
                start = len(lines)
                if lines and lines[-1].strip():
                    lines.append("")
                    start += 1
                lines += new
                changed += list(range(start, len(lines)))
            elif kind == "prepend":
                lines[0:0] = new + [""]
                changed += list(range(len(new)))
            elif kind in ("insert_after", "insert_before"):
                i = _find_line(lines, str(op.get("find") or op.get("after") or op.get("before") or ""))
                at = i + 1 if kind == "insert_after" else i
                lines[at:at] = new
                changed += list(range(at, at + len(new)))
            elif kind == "replace_paragraph":
                i = _find_line(lines, str(op.get("find") or ""))
                lines[i:i + 1] = new
                changed += list(range(i, i + len(new)))
            elif kind == "delete":
                i = _find_line(lines, str(op.get("find") or ""))
                del lines[i]
            elif kind in ("set_text", "rewrite"):
                lines = new
                changed = list(range(len(lines)))
            else:
                raise ValueError(f"operación desconocida «{kind}»")
        except (KeyError, TypeError) as e:
            raise ValueError(f"Operación {n} ({kind}): {e}")
        except ValueError as e:
            raise ValueError(f"Operación {n} ({kind}): {e}")
    warnings = save_docx_text(path, "\n".join(lines) + "\n")
    return {"changed": sorted(set(changed)), "notes": warnings}


# ─── Herramientas del agente ─────────────────────────────────────────────────

def _args(content: str) -> Dict[str, Any]:
    try:
        data = json.loads(content or "{}")
    except (ValueError, TypeError):
        raise ValueError("Los argumentos deben ser JSON.")
    if not isinstance(data, dict):
        raise ValueError("Los argumentos deben ser un objeto JSON.")
    return data


def _result(fid: str, path: str, name: str, kind: str, text: str, changed, extra=None) -> Dict[str, Any]:
    size = os.path.getsize(path)
    res = {"output": text, "exit_code": 0, "file_url": of.file_url(fid), "file_name": name,
           "file_kind": kind, "file_size": size, "file_changed": changed[:600], "file_open": True}
    if extra:
        res.update(extra)
    return res


def tool_edit_spreadsheet(content: str, owner: Optional[str] = None, session_id: Optional[str] = None) -> Dict[str, Any]:
    try:
        args = _args(content)
        fid, path, name, kind = resolve(str(args.get("file") or args.get("file_id") or "last"), owner, session_id)
        if kind != "xlsx":
            raise ValueError(f"«{name}» no es un Excel (.xlsx)")
        ops = args.get("operations") or args.get("ops") or []
        result = apply_xlsx_ops(path, ops, args.get("sheet")) if ops else {"changed": [], "notes": []}
        preview = xlsx_text_preview(path)
    except LookupError as e:
        return {"error": str(e), "exit_code": 1}
    except ImportError:
        return {"error": "Falta openpyxl en esta instalación de RUFFS.", "exit_code": 1}
    except (ValueError, OSError) as e:
        return {"error": f"No pude editar la planilla: {e}", "exit_code": 1}
    head = (f"{len(ops)} cambios aplicados a {name}." if ops else f"Contenido de {name}:") + \
        (" " + "; ".join(result["notes"]) + "." if result["notes"] else "")
    text = (f"{head} Se ve en el editor de RUFFS; enlace: [Descargar {name}]({of.file_url(fid)})\n\n{preview}")
    sheets_summary = None
    try:
        model = xlsx_model(path, name, fid)
        s = model["sheets"][model["active"]]
        sheets_summary = {"name": s["name"], "columns": [], "rows": [], "total_rows": max(s["rows"] - 1, 0)}
    except Exception:
        pass
    return _result(fid, path, name, kind, text, result["changed"], {"file_preview": sheets_summary} if sheets_summary else None)


def tool_edit_word_document(content: str, owner: Optional[str] = None, session_id: Optional[str] = None) -> Dict[str, Any]:
    try:
        args = _args(content)
        fid, path, name, kind = resolve(str(args.get("file") or args.get("file_id") or "last"), owner, session_id)
        if kind != "docx":
            raise ValueError(f"«{name}» no es un documento de Word (.docx)")
        ops = args.get("operations") or args.get("ops") or []
        result = apply_docx_ops(path, ops) if ops else {"changed": [], "notes": []}
        text_now = docx_text(path)
    except LookupError as e:
        return {"error": str(e), "exit_code": 1}
    except ImportError:
        return {"error": "Falta python-docx en esta instalación de RUFFS.", "exit_code": 1}
    except (ValueError, OSError) as e:
        return {"error": f"No pude editar el documento: {e}", "exit_code": 1}
    shown = text_now if len(text_now) < 6000 else text_now[:6000] + "\n(…)"
    head = f"{len(ops)} cambios aplicados a {name}." if ops else f"Contenido de {name}:"
    if result["notes"]:
        head += " Avisos: " + "; ".join(result["notes"])
    return _result(fid, path, name, kind,
                   f"{head} Se ve en el editor de RUFFS; enlace: [Descargar {name}]({of.file_url(fid)})\n\n{shown}",
                   result["changed"])
