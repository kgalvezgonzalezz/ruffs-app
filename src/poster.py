"""RUFFS: carteles, afiches y hojas imprimibles con el TEXTO EXACTO.

Los modelos de imagen (generate_image) inventan o cambian el texto: con
«Próximos Cumpleaños 2027» devolvían «HR EXCELLENCE» o listas de nombres
falsos, y el agente gastaba saldo generando una imagen tras otra. Aquí el
diseño se arma con código: el texto sale tal cual, en una sola llamada, a
300 ppp, tamaño carta o A4, y en PNG (se ve en el chat y en la Galería, y se
puede modificar con edit_image) y PDF listo para imprimir.

Contenido (JSON):
  title        título principal (obligatorio)
  eyebrow      línea pequeña sobre el título (empresa, área…)
  subtitle     línea bajo el título (fecha, lugar…)
  items        filas: [{"title": "Dayanna", "value": "4 de Enero",
                        "detail": "…", "highlight": true}] o "Dayanna - 4 de Enero"
  notes        párrafos o líneas al final (texto libre)
  footer       pie (texto); footer_right = texto a la derecha del pie
  style        "editorial" (sobrio, por defecto) · "bold" (llamativo) · "minimal"
  color/accent colores en hex (opcional)
  size         "letter" (carta, por defecto) · "a4";  orientation "portrait" · "landscape"
"""
from __future__ import annotations

import io
import json
import os
import re
import sys
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

DPI = 300
SIZES = {"letter": (2550, 3300), "carta": (2550, 3300), "a4": (2480, 3508)}
STYLES = ("editorial", "bold", "minimal")

# ─── Fuentes del sistema (sin descargar nada) ─────────────────────────────────

_FONT_CANDIDATES = {
    "light": ["segoeuil.ttf", "calibril.ttf", "HelveticaNeue.ttc", "Arial.ttf", "DejaVuSans-ExtraLight.ttf", "DejaVuSans.ttf"],
    "regular": ["segoeui.ttf", "calibri.ttf", "Helvetica.ttc", "Arial.ttf", "arial.ttf", "DejaVuSans.ttf"],
    "semibold": ["segoeuisl.ttf", "calibri.ttf", "HelveticaNeue.ttc", "Arial.ttf", "arial.ttf", "DejaVuSans.ttf"],
    "bold": ["segoeuib.ttf", "calibrib.ttf", "Arial Bold.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf"],
    "black": ["seguibl.ttf", "segoeuib.ttf", "ariblk.ttf", "Arial Black.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf"],
}
_FONT_DIRS = [
    os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"),
    "/System/Library/Fonts", "/System/Library/Fonts/Supplemental", "/Library/Fonts",
    os.path.expanduser("~/Library/Fonts"),
    "/usr/share/fonts/truetype/dejavu", "/usr/share/fonts/TTF", "/usr/share/fonts/dejavu",
    "/usr/share/fonts/truetype/liberation",
]
_font_path_cache: Dict[str, Optional[str]] = {}


def _font_path(weight: str) -> Optional[str]:
    if weight in _font_path_cache:
        return _font_path_cache[weight]
    found = None
    for name in _FONT_CANDIDATES.get(weight, _FONT_CANDIDATES["regular"]):
        for d in _FONT_DIRS:
            p = os.path.join(d, name)
            if os.path.isfile(p):
                found = p
                break
        if found:
            break
    _font_path_cache[weight] = found
    return found


def font(weight: str, size: int):
    from PIL import ImageFont
    p = _font_path(weight) or _font_path("regular")
    if p:
        try:
            return ImageFont.truetype(p, max(8, int(size)))
        except OSError:
            pass
    return ImageFont.load_default(size=max(8, int(size)))


# ─── Utilidades de texto ─────────────────────────────────────────────────────

def _hex(c: Any, default: Tuple[int, int, int]) -> Tuple[int, int, int]:
    m = re.fullmatch(r"#?([0-9a-fA-F]{6})", str(c or "").strip())
    if not m:
        return default
    v = m.group(1)
    return int(v[0:2], 16), int(v[2:4], 16), int(v[4:6], 16)


def _mix(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def _tw(draw, text, f, tracking=0):
    if not tracking:
        return draw.textlength(text, font=f)
    return sum(draw.textlength(ch, font=f) for ch in text) + tracking * max(len(text) - 1, 0)


def _draw_tracked(draw, xy, text, f, fill, tracking=0):
    if not tracking:
        draw.text(xy, text, font=f, fill=fill)
        return
    x, y = xy
    for ch in text:
        draw.text((x, y), ch, font=f, fill=fill)
        x += draw.textlength(ch, font=f) + tracking


def _fit(draw, text, weight, size, max_w, min_size=24, tracking=0):
    """Fuente que hace caber `text` en `max_w` (achica si hace falta)."""
    s = int(size)
    f = font(weight, s)
    while s > min_size and _tw(draw, text, f, tracking) > max_w:
        s = int(s * 0.94)
        f = font(weight, s)
    return f, s


def _wrap(draw, text, f, max_w) -> List[str]:
    lines: List[str] = []
    for para in str(text).split("\n"):
        words, cur = para.split(), ""
        for w in words:
            test = (cur + " " + w).strip()
            if draw.textlength(test, font=f) <= max_w or not cur:
                cur = test
            else:
                lines.append(cur)
                cur = w
        lines.append(cur)
    return lines


def _items(raw) -> List[Dict[str, Any]]:
    out = []
    for it in raw or []:
        if isinstance(it, str):
            parts = re.split(r"\s+[—–\-:|]\s+", it, maxsplit=1)
            out.append({"title": parts[0].strip(), "value": parts[1].strip() if len(parts) > 1 else "", "detail": "", "highlight": False})
        elif isinstance(it, dict):
            out.append({
                "title": str(it.get("title") or it.get("name") or it.get("label") or "").strip(),
                "value": str(it.get("value") or it.get("date") or it.get("right") or "").strip(),
                "detail": str(it.get("detail") or it.get("description") or "").strip(),
                "highlight": bool(it.get("highlight") or it.get("destacado")),
            })
    return [i for i in out if i["title"] or i["value"]][:24]


# ─── Diseño ──────────────────────────────────────────────────────────────────

def build_poster(spec: Dict[str, Any]):
    """Devuelve la imagen (PIL) del cartel."""
    from PIL import Image, ImageDraw

    title = str(spec.get("title") or "").strip()
    if not title:
        raise ValueError("Falta el título del cartel ('title').")
    style = str(spec.get("style") or "editorial").lower()
    style = style if style in STYLES else "editorial"
    W, H = SIZES.get(str(spec.get("size") or "letter").lower(), SIZES["letter"])
    if str(spec.get("orientation") or "").lower() in ("landscape", "horizontal", "apaisado"):
        W, H = H, W
    landscape = W > H

    PRIMARY = _hex(spec.get("color"), (21, 52, 96) if style != "bold" else (220, 53, 69))
    ACCENT = _hex(spec.get("accent"), (198, 152, 79) if style != "bold" else (31, 98, 145))
    INK, MUTED, LINE = (24, 28, 38), (120, 126, 138), (226, 229, 234)
    BG = (253, 253, 251) if style != "bold" else (255, 255, 255)
    SOFT = _mix(PRIMARY, (255, 255, 255), 0.9)

    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    M = int(W * 0.11)
    maxw = W - 2 * M

    # Franja superior
    d.rectangle([0, 0, W, 16], fill=PRIMARY)
    d.rectangle([0, 16, W, 22], fill=ACCENT)

    y = int(H * (0.085 if not landscape else 0.08))
    eyebrow = str(spec.get("eyebrow") or "").strip()
    if eyebrow:
        fe, _ = _fit(d, eyebrow.upper(), "semibold", 40, maxw - 70, 24, 14)
        d.rectangle([M, y + 8, M + 30, y + 40], fill=ACCENT if style == "bold" else PRIMARY)
        _draw_tracked(d, (M + 66, y), eyebrow.upper(), fe, PRIMARY if style != "bold" else ACCENT, 14)
        y += 120

    # Título: hasta 3 líneas, lo más grande que quepa
    tsize = int(W * (0.085 if style == "editorial" else 0.075))
    weight = "black" if style == "bold" else "bold"
    ttext = title.upper() if style == "bold" else title
    while True:
        ft = font(weight, tsize)
        tlines = _wrap(d, ttext, ft, maxw)
        if (len(tlines) <= 3 and all(d.textlength(l, font=ft) <= maxw for l in tlines)) or tsize < 70:
            break
        tsize = int(tsize * 0.92)
    for line in tlines:
        d.text((M, y), line, font=ft, fill=INK)
        y += int(tsize * 1.12)

    subtitle = str(spec.get("subtitle") or "").strip()
    if subtitle:
        fs, ss = _fit(d, subtitle, "light", int(tsize * 0.42), maxw, 30)
        y += 6
        d.text((M, y), subtitle, font=fs, fill=MUTED if style != "editorial" else ACCENT)
        y += int(ss * 1.35)
    y += int(tsize * 0.32)      # aire para las letras que bajan (p, g, ñ…)
    d.rectangle([M, y, W - M, y + (6 if style == "editorial" else 3)], fill=PRIMARY if style == "editorial" else LINE)
    y += 90

    # Pie
    footer = str(spec.get("footer") or "").strip()
    footer_r = str(spec.get("footer_right") or "").strip()
    footer_h = 170 if (footer or footer_r) else 60
    bottom = H - int(H * 0.06) - footer_h

    # Notas (texto libre al final)
    notes = spec.get("notes") or []
    if isinstance(notes, str):
        notes = [notes]
    notes = [str(n).strip() for n in notes if str(n).strip()][:12]
    fn_notes = font("regular", 46)
    note_lines = []
    for n in notes:
        note_lines += _wrap(d, n, fn_notes, maxw) + [""]
    notes_h = int(len(note_lines) * 46 * 1.35) if note_lines else 0
    items_bottom = bottom - notes_h - (40 if notes_h else 0)

    items = _items(spec.get("items"))
    if items:
        weights = [1.35 if it["highlight"] else 1.0 for it in items]
        avail = max(items_bottom - y, 200)
        unit = avail / sum(weights)
        unit = min(unit, H * 0.11)                 # pocas filas: no exagerar el alto
        base = max(46, min(int(unit * 0.36), 118))  # tamaño de letra de una fila normal
        # Estilo minimal: todas las fechas/valores del mismo tamaño
        min_vsize = None
        if style == "minimal":
            min_vsize = min(_fit(d, it["value"] or " ", "light", int(base * 1.45), maxw * 0.42, 30)[1] for it in items)
        yy = y
        for it, wt in zip(items, weights):
            h = int(unit * wt)
            hero = it["highlight"]
            name_size = int(base * (1.4 if hero else 1.0))
            val_size = int(base * (0.86 if not hero else 1.0))
            if style == "minimal":
                # Valor grande y fino a la izquierda; título a la derecha
                fv = font("regular" if hero else "light", min_vsize)
                fn2, _ = _fit(d, it["title"], "bold" if hero else "semibold", name_size, maxw * 0.55, 30)
                cy = yy + h * 0.5
                d.text((M, cy), it["value"], font=fv, fill=ACCENT, anchor="lm")
                if it["detail"]:
                    ns = fn2.size
                    fdt, ds = _fit(d, it["detail"], "regular", max(int(ns * 0.6), 30), maxw * 0.55, 24)
                    top = cy - (ns * 1.2 + ds) / 2
                    d.text((M + maxw * 0.45, top), it["title"], font=fn2, fill=INK, anchor="lt")
                    d.text((M + maxw * 0.45, top + ns * 1.25), it["detail"], font=fdt, fill=MUTED, anchor="lt")
                else:
                    d.text((M + maxw * 0.45, cy), it["title"], font=fn2, fill=INK, anchor="lm")
                d.rectangle([M, yy + h - 3, W - M, yy + h], fill=LINE)
            else:
                pad = 30 if hero else 0
                if hero:
                    if style == "bold":
                        d.rounded_rectangle([M - 40, yy + 8, W - M + 40, yy + h - 16], radius=26, fill=PRIMARY)
                    else:
                        d.rounded_rectangle([M - 52, yy + 8, W - M + 52, yy + h - 16], radius=30, fill=SOFT)
                        d.rounded_rectangle([M - 52, yy + 8, M - 30, yy + h - 16], radius=12, fill=PRIMARY)
                name_col = (255, 255, 255) if (hero and style == "bold") else (PRIMARY if hero else INK)
                val_col = (255, 255, 255) if (hero and style == "bold") else (PRIMARY if hero else _mix(PRIMARY, INK, 0.25))
                vw_max = maxw * 0.45
                fv, _ = _fit(d, it["value"] or " ", "semibold" if hero else "regular", val_size, vw_max, 26)
                vw = d.textlength(it["value"], font=fv) if it["value"] else 0
                fn2, _ = _fit(d, it["title"], "bold" if hero else "semibold", name_size, maxw - vw - 60 - pad, 26)
                cy = yy + (h - 8) * 0.5
                if it["detail"]:
                    # Título arriba y detalle abajo, como un bloque centrado en la fila
                    ns = fn2.size
                    fdt, ds = _fit(d, it["detail"], "regular", max(int(ns * 0.6), 30), maxw - 2 * pad, 24)
                    top = cy - (ns * 1.2 + ds) / 2
                    d.text((M + pad, top), it["title"], font=fn2, fill=name_col, anchor="lt")
                    d.text((M + pad, top + ns * 1.25), it["detail"], font=fdt,
                           fill=(235, 235, 235) if (hero and style == "bold") else MUTED, anchor="lt")
                else:
                    d.text((M + pad, cy), it["title"], font=fn2, fill=name_col, anchor="lm")
                if it["value"]:
                    d.text((W - M - pad, cy), it["value"], font=fv, fill=val_col, anchor="rm")
                if not hero:
                    d.rectangle([M, yy + h - 4, W - M, yy + h - 1], fill=LINE)
            yy += h
        y = yy + 40

    if note_lines:
        ny = max(y, items_bottom + 40) if items else y
        for line in note_lines:
            if line:
                d.text((M, ny), line, font=fn_notes, fill=_mix(INK, (255, 255, 255), 0.2))
            ny += int(46 * 1.35)

    if footer or footer_r:
        fy = H - int(H * 0.06) - 60
        d.rectangle([M, fy - 50, W - M, fy - 46], fill=LINE)
        if footer:
            ff, _ = _fit(d, footer.upper(), "semibold", 36, maxw * 0.6, 22, 11)
            _draw_tracked(d, (M, fy), footer.upper(), ff, MUTED, 11)
        if footer_r:
            fr, _ = _fit(d, footer_r, "regular", 38, maxw * 0.38, 22)
            d.text((W - M - d.textlength(footer_r, font=fr), fy), footer_r, font=fr, fill=MUTED)
    return img


def render(spec: Dict[str, Any]) -> Tuple[bytes, bytes, Tuple[int, int]]:
    """(PNG, PDF, tamaño) del cartel."""
    img = build_poster(spec)
    png, pdf = io.BytesIO(), io.BytesIO()
    img.save(png, "PNG", dpi=(DPI, DPI), optimize=True)
    img.save(pdf, "PDF", resolution=float(DPI))
    return png.getvalue(), pdf.getvalue(), img.size


# ─── Herramienta del agente ──────────────────────────────────────────────────

def _save_gallery_png(data: bytes, prompt: str, session_id: Optional[str], owner: Optional[str]) -> Tuple[str, str]:
    """Guarda el PNG donde viven las imágenes generadas (Galería), así se ve en
    el chat y edit_image («last») lo puede modificar."""
    from src.image_gen import IMG_DIR
    IMG_DIR.mkdir(parents=True, exist_ok=True)
    filename = f"{uuid.uuid4().hex[:12]}.png"
    (IMG_DIR / filename).write_bytes(data)
    image_id = ""
    try:
        from core.database import GalleryImage, SessionLocal
        image_id = str(uuid.uuid4())
        db = SessionLocal()
        try:
            db.add(GalleryImage(id=image_id, filename=filename, prompt=prompt[:2000], model="RUFFS (texto exacto)",
                                size="", quality="", session_id=session_id, owner=owner))
            db.commit()
        finally:
            db.close()
    except Exception:
        image_id = ""
    return f"/api/generated-image/{filename}", image_id


def tool_create_poster(content: str, owner: Optional[str] = None, session_id: Optional[str] = None) -> Dict[str, Any]:
    from src import office_files as of
    try:
        spec = json.loads(content or "{}")
        if not isinstance(spec, dict):
            raise ValueError("los datos deben ser un objeto JSON")
        png, pdf, (w, h) = render(spec)
    except (ValueError, TypeError) as e:
        return {"error": f"No pude armar el cartel: {e}", "exit_code": 1}
    except ImportError:
        return {"error": "Falta Pillow en esta instalación de RUFFS.", "exit_code": 1}
    title = str(spec.get("title") or "cartel")
    base = spec.get("filename") or title
    pdf_name = of.safe_filename(base, "pdf")
    fid, _ = of.save_file(owner, pdf_name, pdf)
    pdf_url = of.file_url(fid)
    img_url, img_id = _save_gallery_png(png, title, session_id, owner)
    paper = "A4" if str(spec.get("size") or "").lower() == "a4" else "carta"
    out = (f"Cartel listo ({paper}, {w}×{h} px a 300 ppp). Ya se ve en el chat. "
           f"El texto sale exacto (lo dibuja RUFFS, no un modelo de imagen): no hace falta revisarlo con "
           f"look_at_image ni volver a generarlo. Descargas: [PDF para imprimir]({pdf_url}) · [Imagen PNG]({img_url})")
    return {"output": out, "exit_code": 0,
            "image_url": img_url, "image_prompt": title, "image_model": "RUFFS (texto exacto)", "image_id": img_id,
            "file_url": pdf_url, "file_name": pdf_name, "file_kind": "pdf", "file_size": len(pdf)}
