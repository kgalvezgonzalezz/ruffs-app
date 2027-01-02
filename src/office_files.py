"""RUFFS: planillas de Excel (.xlsx) y documentos de Word (.docx) creados por el agente.

Antes, para «hazme un Excel con esta tabla» el agente tenía que escribir código
(openpyxl por Python), y el archivo quedaba en una carpeta del servidor sin forma
cómoda de descargarlo (menos aún desde el teléfono). Aquí:

* ``build_xlsx(spec)`` arma la planilla a partir de columnas tipadas (texto,
  entero, número, moneda, porcentaje, fecha): convierte «$1.707.929» o
  «1,707,929.00» en número, aplica formato, encabezado fijo con filtro, ancho
  de columnas y fila de totales opcional.
* ``build_docx(title, markdown)`` arma un Word desde Markdown sencillo
  (títulos, párrafos, listas, negrita/cursiva y tablas).
* ``save_file`` guarda el archivo en ``data/generated_files/<dueño>/`` y
  ``/api/generated-file/<id>`` lo entrega solo a su dueño.
"""
from __future__ import annotations

import datetime as _dt
import filecmp
import io
import json
import os
import re
import threading
import uuid
from typing import Any, Dict, List, Optional, Tuple

MAX_ROWS = 50_000
MAX_COLS = 100
_ID_RE = re.compile(r"^[0-9a-f]{32}$")
KINDS = {
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "pdf": "application/pdf",          # carteles (src/poster.py)
}
# Otros archivos del agente (src/artifacts.py) que se pueden ver en el navegador
# sin riesgo; el texto y el código se muestran como texto plano.
INLINE_SAFE = {"png", "jpg", "jpeg", "gif", "webp", "bmp"}
INLINE_TEXT = {"txt", "md", "log", "csv", "tsv", "json", "xml", "yaml", "yml", "py", "js", "ts",
               "css", "sql", "sh", "ps1", "bat", "ini", "toml", "java", "c", "cpp", "cs", "go",
               "rs", "php", "rb", "kt", "swift", "ipynb"}
INLINE_SAFE |= INLINE_TEXT


# ─── Archivos ────────────────────────────────────────────────────────────────

def _owner_dir(owner: Optional[str]) -> str:
    from src.constants import DATA_DIR
    safe = re.sub(r"[^\w.-]", "_", owner or "_local")[:64] or "_local"
    d = os.path.join(DATA_DIR, "generated_files", safe)
    os.makedirs(d, exist_ok=True)
    return d


def safe_filename(name: str, ext: str) -> str:
    """Nombre seguro para guardar/descargar, con la extensión correcta."""
    base = os.path.basename(str(name or "").strip()) or "archivo"
    base = re.sub(r"\.(xlsx|xls|csv|docx|doc|pdf|png)$", "", base, flags=re.I)
    base = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "", base).strip(" .") or "archivo"
    return base[:80] + "." + ext


def save_file(owner: Optional[str], filename: str, data: bytes) -> Tuple[str, str]:
    """Guarda ``data`` y devuelve (id, ruta)."""
    fid = uuid.uuid4().hex
    path = os.path.join(_owner_dir(owner), f"{fid}__{filename}")
    with open(path, "wb") as f:
        f.write(data)
    return fid, path


_ENLACES_LOCK = threading.Lock()


def _enlaces_path() -> str:
    from src.constants import DATA_DIR
    return os.path.join(DATA_DIR, "enlaces_archivos.json")


def _enlaces() -> Dict[str, Any]:
    try:
        with open(_enlaces_path(), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def enlazar(owner: Optional[str], ruta: str) -> str:
    """Id para entregar un archivo que se queda donde está (p. ej. un video en otro disco), sin copiarlo.
    Solo lo llama código de RUFFS con rutas que él mismo creó; nunca con una que diga el modelo."""
    with _ENLACES_LOCK:
        d, dueno = _enlaces(), {"owner": owner or "", "ruta": ruta}
        # Copias idénticas de una entrega anterior: su tarjeta pasa a abrir este archivo y dejan de ocupar espacio.
        viejas = []
        for entry in os.listdir(_owner_dir(owner)):
            fid, sep, nombre = entry.partition("__")
            q = os.path.join(_owner_dir(owner), entry)
            if sep and _ID_RE.match(fid) and nombre == os.path.basename(ruta) and not os.path.samefile(q, ruta) \
                    and filecmp.cmp(q, ruta, shallow=False):
                viejas.append((fid, q))
        ya = next((fid for fid, e in d.items() if e == dueno), None)
        if ya and not viejas:
            return ya
        fid = ya or (viejas[0][0] if viejas else uuid.uuid4().hex)
        d.update({f: dueno for f in [fid] + [v[0] for v in viejas]})
        t = _enlaces_path() + ".tmp"
        with open(t, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False)
        os.replace(t, _enlaces_path())
        for _, q in viejas:
            try:
                os.unlink(q)
            except OSError:
                pass                                        # abierta ahora: se queda, no estorba
        return fid


def find_file(owner: Optional[str], file_id: str) -> Optional[Tuple[str, str]]:
    """(ruta, nombre) del archivo ``file_id`` de ``owner``, o None."""
    if not _ID_RE.match(file_id or ""):
        return None
    e = _enlaces().get(file_id)
    if e:
        ok = e.get("owner") == (owner or "") and os.path.isfile(e.get("ruta") or "")
        return (e["ruta"], os.path.basename(e["ruta"])) if ok else None
    d = _owner_dir(owner)
    for entry in os.listdir(d):
        if entry.startswith(file_id + "__"):
            return os.path.join(d, entry), entry.split("__", 1)[1]
    return None


def file_url(file_id: str) -> str:
    return f"/api/generated-file/{file_id}"


# ─── Valores ─────────────────────────────────────────────────────────────────

_NUM_CLEAN_RE = re.compile(r"[^\d,.\-]")


def parse_number(value: Any) -> Optional[float]:
    """«$1.707.929» → 1707929; «1,707,929.00» → 1707929.0; «848,40» → 848.4;
    «12%» → 12. None si no es un número."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    s = str(value or "").strip()
    if not s:
        return None
    neg = s.startswith("(") and s.endswith(")")
    s = _NUM_CLEAN_RE.sub("", s)
    if not re.search(r"\d", s):
        return None
    if s.count("-") > 1 or ("-" in s and not s.startswith("-")):
        return None
    neg = neg or s.startswith("-")
    s = s.lstrip("-")
    if "," in s and "." in s:
        dec = "," if s.rfind(",") > s.rfind(".") else "."
        thou = "." if dec == "," else ","
        s = s.replace(thou, "").replace(dec, ".")
    elif "," in s or "." in s:
        sep = "," if "," in s else "."
        parts = s.split(sep)
        # Varias veces, o una vez con exactamente 3 dígitos detrás → miles
        if len(parts) > 2 or (len(parts) == 2 and len(parts[1]) == 3 and parts[0] not in ("", "0")):
            s = s.replace(sep, "")
        else:
            s = s.replace(sep, ".")
    try:
        n = float(s)
    except ValueError:
        return None
    return -n if neg else n


_DATE_FORMATS = ("%d/%m/%Y", "%d/%m/%y", "%d-%m-%Y", "%d-%m-%y", "%Y-%m-%d", "%d.%m.%Y", "%Y/%m/%d")


def parse_date(value: Any) -> Optional[_dt.date]:
    if isinstance(value, _dt.datetime):
        return value.date()
    if isinstance(value, _dt.date):
        return value
    s = str(value or "").strip()
    for fmt in _DATE_FORMATS:
        try:
            return _dt.datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


_TYPE_ALIASES = {
    "text": "text", "texto": "text", "string": "text", "str": "text",
    "integer": "integer", "int": "integer", "entero": "integer",
    "number": "number", "numero": "number", "número": "number", "float": "number", "decimal": "number",
    "currency": "currency", "moneda": "currency", "money": "currency", "dinero": "currency",
    "percent": "percent", "porcentaje": "percent", "%": "percent",
    "date": "date", "fecha": "date",
}


def _col_spec(col: Any, idx: int) -> Dict[str, Any]:
    if isinstance(col, str):
        col = {"header": col}
    col = dict(col or {})
    header = str(col.get("header") or col.get("name") or col.get("title") or f"Columna {idx + 1}")
    ctype = _TYPE_ALIASES.get(str(col.get("type") or "text").strip().lower(), "text")
    decimals = col.get("decimals")
    if decimals is None:
        decimals = {"integer": 0, "currency": 0, "number": 2, "percent": 0}.get(ctype, 0)
    try:
        decimals = max(0, min(int(decimals), 6))
    except (TypeError, ValueError):
        decimals = 0
    symbol = str(col.get("currency_symbol") or col.get("symbol") or "$")[:4]
    return {"header": header, "type": ctype, "decimals": decimals, "symbol": symbol,
            "width": col.get("width"), "total": bool(col.get("total"))}


def _number_format(spec: Dict[str, Any]) -> Optional[str]:
    d = spec["decimals"]
    frac = ("." + "0" * d) if d else ""
    t = spec["type"]
    if t == "integer":
        return "#,##0"
    if t == "number":
        return "#,##0" + frac
    if t == "currency":
        sym = spec["symbol"].replace('"', "")
        return f'"{sym}"#,##0{frac};-"{sym}"#,##0{frac}'
    if t == "percent":
        return "0" + frac + "%"
    if t == "date":
        return "dd/mm/yyyy"
    return None


def preview_value(v: Any, spec: Dict[str, Any]) -> str:
    """Texto de la vista previa en el chat, con el formato de la celda
    (miles con punto y decimales con coma, como se lee en español)."""
    if v is None:
        return ""
    if isinstance(v, _dt.date):
        return v.strftime("%d/%m/%Y")
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return str(v)
    t, d = spec["type"], spec["decimals"]
    n = v * 100 if t == "percent" else v
    s = f"{abs(n):,.{d}f}".replace(",", " ").replace(".", ",").replace(" ", ".")
    s = ("-" if n < 0 else "") + (spec["symbol"] if t == "currency" else "") + s
    return s + ("%" if t == "percent" else "")


def convert_cell(value: Any, spec: Dict[str, Any]) -> Any:
    """Valor listo para la celda según el tipo de la columna (si no se puede
    convertir, queda el texto tal cual para no perder datos)."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if isinstance(value, str) and value.strip().startswith("="):
        return value.strip()   # fórmula de Excel
    t = spec["type"]
    if t in ("integer", "number", "currency", "percent"):
        n = parse_number(value)
        if n is None:
            return str(value)
        if t == "percent":
            s = str(value)
            n = n / 100 if ("%" in s or abs(n) > 1) else n
            return round(n, spec["decimals"] + 2)
        if t == "integer" or spec["decimals"] == 0:
            return int(round(n))
        return round(n, spec["decimals"])
    if t == "date":
        d = parse_date(value)
        return d if d else str(value)
    return value if isinstance(value, (int, float)) else str(value)


# ─── Excel ───────────────────────────────────────────────────────────────────

def _sheets_from_spec(spec: Dict[str, Any]) -> List[Dict[str, Any]]:
    sheets = spec.get("sheets")
    if not sheets:
        sheets = [{"name": spec.get("sheet_name") or spec.get("title") or "Hoja1",
                   "columns": spec.get("columns") or [], "rows": spec.get("rows") or [],
                   "totals": spec.get("totals")}]
    if not isinstance(sheets, list) or not sheets:
        raise ValueError("Falta la tabla: indica 'columns' y 'rows' (o 'sheets').")
    return sheets


def build_xlsx(spec: Dict[str, Any]) -> Tuple[bytes, List[Dict[str, Any]]]:
    """Devuelve (bytes del .xlsx, resumen por hoja para la vista previa)."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    wb.remove(wb.active)
    summary: List[Dict[str, Any]] = []
    used_names: set = set()
    head_font = Font(bold=True, color="FFFFFF")
    head_fill = PatternFill("solid", fgColor="4F46E5")
    thin = Side(style="thin", color="D0D5DD")
    total_font = Font(bold=True)

    for si, sheet in enumerate(_sheets_from_spec(spec)):
        sheet = sheet or {}
        rows = sheet.get("rows") or []
        if not isinstance(rows, list):
            raise ValueError("'rows' debe ser una lista de filas.")
        if len(rows) > MAX_ROWS:
            raise ValueError(f"Demasiadas filas ({len(rows)}); el máximo es {MAX_ROWS}.")
        raw_cols = sheet.get("columns") or []
        if not raw_cols and rows and isinstance(rows[0], dict):
            raw_cols = list(rows[0].keys())
        if not raw_cols:
            width = max((len(r) for r in rows if isinstance(r, (list, tuple))), default=0)
            raw_cols = [f"Columna {i + 1}" for i in range(width)]
        if len(raw_cols) > MAX_COLS:
            raise ValueError(f"Demasiadas columnas ({len(raw_cols)}); el máximo es {MAX_COLS}.")
        cols = [_col_spec(c, i) for i, c in enumerate(raw_cols)]

        name = re.sub(r"[\[\]:*?/\\]", "", str(sheet.get("name") or f"Hoja{si + 1}"))[:31] or f"Hoja{si + 1}"
        base, n = name, 2
        while name.lower() in used_names:
            name = f"{base[:28]} {n}"
            n += 1
        used_names.add(name.lower())
        ws = wb.create_sheet(name)

        ws.append([c["header"] for c in cols])
        for cell in ws[1]:
            cell.font, cell.fill = head_font, head_fill
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            cell.border = Border(bottom=thin)

        preview: List[List[str]] = []
        for r in rows:
            if isinstance(r, dict):
                r = [r.get(c["header"]) for c in cols]
            elif not isinstance(r, (list, tuple)):
                r = [r]
            values = [convert_cell(r[i] if i < len(r) else None, c) for i, c in enumerate(cols)]
            ws.append(values)
            if len(preview) < 8:
                preview.append([preview_value(v, c) for v, c in zip(values, cols)])

        last = ws.max_row
        for ci, c in enumerate(cols, start=1):
            fmt = _number_format(c)
            if fmt:
                for row in ws.iter_rows(min_row=2, max_row=last, min_col=ci, max_col=ci):
                    for cell in row:
                        # números, fechas y fórmulas (=B2*0.9) llevan el formato de la columna
                        if not isinstance(cell.value, str) or cell.value.startswith("="):
                            cell.number_format = fmt

        totals = sheet.get("totals")
        total_cols = [i for i, c in enumerate(cols, start=1)
                      if c["total"] or (totals is True and c["type"] in ("integer", "number", "currency"))
                      or (isinstance(totals, list) and c["header"] in totals)]
        if total_cols and last >= 2:
            tr = last + 1
            label_col = 1 if 1 not in total_cols else None
            if label_col:
                ws.cell(row=tr, column=1, value="Total").font = total_font
            for ci in total_cols:
                letter = get_column_letter(ci)
                cell = ws.cell(row=tr, column=ci, value=f"=SUM({letter}2:{letter}{last})")
                cell.font = total_font
                cell.number_format = _number_format(cols[ci - 1]) or "#,##0"
                cell.border = Border(top=thin)

        for ci, c in enumerate(cols, start=1):
            letter = get_column_letter(ci)
            if c.get("width"):
                try:
                    ws.column_dimensions[letter].width = float(c["width"])
                    continue
                except (TypeError, ValueError):
                    pass
            longest = len(c["header"])
            for row in ws.iter_rows(min_row=2, max_row=min(last, 500), min_col=ci, max_col=ci):
                v = row[0].value
                if isinstance(v, (int, float)):
                    longest = max(longest, len(f"{v:,.{c['decimals']}f}") + 2)
                elif isinstance(v, _dt.date):
                    longest = max(longest, 10)
                elif v is not None:
                    longest = max(longest, len(str(v)))
            ws.column_dimensions[letter].width = min(max(longest + 2, 8), 60)
        ws.freeze_panes = "A2"
        if last >= 2:
            ws.auto_filter.ref = f"A1:{get_column_letter(len(cols))}{last}"
        summary.append({"name": name, "columns": [c["header"] for c in cols],
                        "rows": preview, "total_rows": len(rows)})

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue(), summary


# ─── Word ────────────────────────────────────────────────────────────────────

_INLINE_RE = re.compile(r"(\*\*[^*]+\*\*|__[^_]+__|\*[^*\s][^*]*\*|_[^_\s][^_]*_|`[^`]+`)")
_TABLE_SEP_RE = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")


def _add_runs(par, text: str) -> None:
    for part in _INLINE_RE.split(text):
        if not part:
            continue
        if (part.startswith("**") and part.endswith("**")) or (part.startswith("__") and part.endswith("__")):
            par.add_run(part[2:-2]).bold = True
        elif len(part) > 2 and part[0] in "*_" and part[-1] == part[0]:
            par.add_run(part[1:-1]).italic = True
        elif part.startswith("`") and part.endswith("`"):
            run = par.add_run(part[1:-1])
            run.font.name = "Consolas"
        else:
            par.add_run(part)


def _table_cells(line: str) -> List[str]:
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|"):
        s = s[:-1]
    return [c.strip() for c in s.split("|")]


def build_docx(title: str, markdown: str) -> bytes:
    from docx import Document

    doc = Document()
    if title:
        doc.add_heading(title, level=0)
    lines = (markdown or "").replace("\r\n", "\n").split("\n")
    i = 0
    para_buf: List[str] = []

    def flush():
        if para_buf:
            _add_runs(doc.add_paragraph(), " ".join(x.strip() for x in para_buf))
            para_buf.clear()

    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if not stripped:
            flush()
            i += 1
            continue
        m = re.match(r"^(#{1,6})\s+(.*)$", stripped)
        if m:
            flush()
            doc.add_heading(m.group(2).strip(), level=min(len(m.group(1)), 4))
            i += 1
            continue
        if stripped.startswith("|") and i + 1 < len(lines) and _TABLE_SEP_RE.match(lines[i + 1]):
            flush()
            header = _table_cells(stripped)
            body = []
            i += 2
            while i < len(lines) and lines[i].strip().startswith("|"):
                body.append(_table_cells(lines[i]))
                i += 1
            table = doc.add_table(rows=1, cols=len(header))
            table.style = "Table Grid"
            for ci, h in enumerate(header):
                cell = table.rows[0].cells[ci]
                cell.text = ""
                _add_runs(cell.paragraphs[0], f"**{h}**" if h else "")
            for r in body:
                cells = table.add_row().cells
                for ci in range(len(header)):
                    cells[ci].text = ""
                    _add_runs(cells[ci].paragraphs[0], r[ci] if ci < len(r) else "")
            continue
        m = re.match(r"^[-*+•]\s+(.*)$", stripped)
        if m:
            flush()
            _add_runs(doc.add_paragraph(style="List Bullet"), m.group(1))
            i += 1
            continue
        m = re.match(r"^\d+[.)]\s+(.*)$", stripped)
        if m:
            flush()
            _add_runs(doc.add_paragraph(style="List Number"), m.group(1))
            i += 1
            continue
        if re.fullmatch(r"-{3,}|\*{3,}|_{3,}", stripped):
            flush()
            doc.add_page_break()
            i += 1
            continue
        para_buf.append(stripped)
        i += 1
    flush()
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


# ─── Herramientas del agente ─────────────────────────────────────────────────

def _size_label(n: int) -> str:
    return f"{n / 1024:.0f} KB" if n < 1024 * 1024 else f"{n / 1024 / 1024:.1f} MB"


def _md_preview(sheet: Dict[str, Any]) -> str:
    cols = sheet["columns"]
    lines = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for r in sheet["rows"]:
        lines.append("| " + " | ".join(r) + " |")
    if sheet["total_rows"] > len(sheet["rows"]):
        lines.append(f"(… {sheet['total_rows'] - len(sheet['rows'])} filas más)")
    return "\n".join(lines)


def _args(content: str) -> Dict[str, Any]:
    import json
    try:
        data = json.loads(content or "{}")
    except (ValueError, TypeError):
        raise ValueError("Los argumentos deben ser JSON.")
    if not isinstance(data, dict):
        raise ValueError("Los argumentos deben ser un objeto JSON.")
    return data


def tool_create_spreadsheet(content: str, owner: Optional[str] = None) -> Dict[str, Any]:
    try:
        spec = _args(content)
        data, sheets = build_xlsx(spec)
    except ImportError:
        return {"error": "Falta la librería openpyxl en esta instalación de RUFFS.", "exit_code": 1}
    except (ValueError, TypeError) as e:
        return {"error": f"No pude armar la planilla: {e}", "exit_code": 1}
    name = safe_filename(spec.get("filename") or spec.get("title") or "planilla", "xlsx")
    fid, _ = save_file(owner, name, data)
    url = file_url(fid)
    rows = sum(s["total_rows"] for s in sheets)
    previews = "\n\n".join((f"Hoja «{s['name']}»:\n" if len(sheets) > 1 else "") + _md_preview(s) for s in sheets)
    out = (f"Planilla creada: {name} ({rows} filas, {_size_label(len(data))}). "
           f"Ya aparece en el chat con su botón de descarga; en tu respuesta incluye también este enlace: "
           f"[Descargar {name}]({url})\n\nVista previa:\n{previews}")
    return {"output": out, "exit_code": 0, "file_url": url, "file_name": name, "file_kind": "xlsx",
            "file_size": len(data), "file_preview": sheets[0] if sheets else None, "file_open": True}


def tool_create_word_document(content: str, owner: Optional[str] = None) -> Dict[str, Any]:
    try:
        spec = _args(content)
        title = str(spec.get("title") or "").strip()
        body = str(spec.get("content") or spec.get("markdown") or spec.get("text") or "")
        if not body.strip() and not title:
            raise ValueError("Falta el contenido del documento ('content').")
        data = build_docx(title, body)
    except ImportError:
        return {"error": "Falta la librería python-docx en esta instalación de RUFFS.", "exit_code": 1}
    except (ValueError, TypeError) as e:
        return {"error": f"No pude armar el documento: {e}", "exit_code": 1}
    name = safe_filename(spec.get("filename") or title or "documento", "docx")
    fid, _ = save_file(owner, name, data)
    url = file_url(fid)
    out = (f"Documento de Word creado: {name} ({_size_label(len(data))}). "
           f"Ya aparece en el chat con su botón de descarga; en tu respuesta incluye también este enlace: "
           f"[Descargar {name}]({url})")
    return {"output": out, "exit_code": 0, "file_url": url, "file_name": name, "file_kind": "docx",
            "file_size": len(data), "file_open": True}


# ─── Archivos en blanco, importar y recientes (editor de Office) ─────────────

MAX_IMPORT_BYTES = 30 * 1024 * 1024


def blank_bytes(kind: str) -> bytes:
    """Un .xlsx o .docx vacío, listo para el editor."""
    buf = io.BytesIO()
    if kind == "xlsx":
        from openpyxl import Workbook
        wb = Workbook()
        wb.active.title = "Hoja1"
        wb.save(buf)
    elif kind == "docx":
        from docx import Document
        doc = Document()
        doc.add_paragraph("")
        doc.save(buf)
    else:
        raise ValueError("Tipo no válido (xlsx o docx)")
    return buf.getvalue()


def create_blank(owner: Optional[str], kind: str, name: str = "") -> Tuple[str, str]:
    default = "Libro1" if kind == "xlsx" else "Documento1"
    fname = safe_filename(name or default, kind)
    fid, _ = save_file(owner, fname, blank_bytes(kind))
    return fid, fname


def import_bytes(owner: Optional[str], filename: str, data: bytes) -> Tuple[str, str, str]:
    """Copia un .xlsx/.docx del equipo de la persona a sus archivos (para editarlo)."""
    ext = (filename.rsplit(".", 1)[-1] if "." in filename else "").lower()
    if ext not in ("xlsx", "docx"):
        raise ValueError("Solo se pueden abrir archivos .xlsx (Excel) y .docx (Word). "
                         "Los .xls y .doc antiguos: ábrelos en Excel/Word y guárdalos como .xlsx/.docx.")
    if len(data) > MAX_IMPORT_BYTES:
        raise ValueError("El archivo supera los 30 MB.")
    if not data.startswith(b"PK"):
        raise ValueError("El archivo no es un documento de Office válido.")
    fname = safe_filename(filename, ext)
    fid, _ = save_file(owner, fname, data)
    return fid, fname, ext


def list_recent(owner: Optional[str], limit: int = 30) -> List[Dict[str, Any]]:
    d = _owner_dir(owner)
    out = []
    for entry in os.listdir(d):
        if "__" not in entry or entry.endswith((".tmp", ".json")):
            continue
        fid, name = entry.split("__", 1)
        ext = name.rsplit(".", 1)[-1].lower()
        if not _ID_RE.match(fid) or ext not in KINDS:
            continue
        try:
            st = os.stat(os.path.join(d, entry))
        except OSError:
            continue
        out.append({"id": fid, "name": name, "kind": ext, "size": st.st_size, "modified": st.st_mtime})
    out.sort(key=lambda x: x["modified"], reverse=True)
    return out[:limit]
