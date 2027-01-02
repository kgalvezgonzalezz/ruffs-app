"""
destino.py - RUFFS: la carpeta donde quedan los archivos terminados (karaoke y tablaturas).

Sin elegir ninguna, se quedan en la carpeta del proyecto (data/…). Si el usuario elige otra (otro disco, su
biblioteca…), al terminar se MUEVEN allí: no queda una segunda copia. El proyecto anota en «fuera» qué archivo
suyo es cada uno, {nombre: [ruta, bytes]}, para reemplazarlo al corregir y no tocar nunca uno ajeno.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import uuid
from pathlib import Path
from typing import Any

NORMAL = ("normal", "ruffs", "ninguna", "por defecto")


def _ajustes(base: Path) -> Path:
    return base / "ajustes.json"


def leer(base: Path) -> str:
    """Carpeta elegida para todos los trabajos, o "" si se quedan en la de RUFFS."""
    try:
        return str(json.loads(_ajustes(base).read_text(encoding="utf-8")).get("carpeta") or "")
    except (OSError, ValueError, AttributeError):
        return ""


def validar(ruta: str, base: Path) -> str:
    """La carpeta lista para usarse (la crea), o ValueError con el motivo."""
    p = Path(os.path.expandvars((ruta or "").strip().strip('"'))).expanduser()
    if not p.is_absolute():
        raise ValueError("la carpeta debe ir con su ruta completa, por ejemplo E:\\KARAOKE.")
    if p.anchor and not Path(p.anchor).exists():
        raise ValueError("no encuentro el disco %s. ¿Está conectado?" % p.anchor)
    p = p.resolve()
    if p == base.resolve() or base.resolve() in p.parents:
        raise ValueError("esa carpeta es la interna de RUFFS: elige otra.")
    try:
        p.mkdir(parents=True, exist_ok=True)
        t = p / (".ruffs-%s.tmp" % uuid.uuid4().hex[:8])
        t.write_bytes(b"")
        t.unlink()
    except OSError as e:
        raise ValueError("no se puede escribir en %s (%s)." % (p, e.strerror or e)) from None
    return str(p)


def fijar(ruta: str, base: Path) -> str:
    """Guarda la carpeta para los próximos trabajos. «normal» vuelve a la de RUFFS."""
    nueva = "" if (ruta or "").strip().lower() in NORMAL else validar(ruta, base)
    t = _ajustes(base).with_suffix(".tmp")
    t.write_text(json.dumps({"carpeta": nueva}, ensure_ascii=False), encoding="utf-8")
    os.replace(t, _ajustes(base))
    return nueva


def elegir(ruta: str, base: Path) -> str:
    """Carpeta de un trabajo nuevo: la que pidió el usuario o, si no dijo nada, la de siempre."""
    if (ruta or "").strip().lower() in NORMAL:
        return ""
    return validar(ruta, base) if (ruta or "").strip() else leer(base)


def _iguales(a: Path, b: Path) -> bool:
    if a.stat().st_size != b.stat().st_size:
        return False

    def h(p: Path) -> bytes:
        s = hashlib.sha256()
        with open(p, "rb") as f:
            while t := f.read(1 << 20):
                s.update(t)
        return s.digest()
    return h(a) == h(b)


def sigue(fuera: dict[str, Any], nombre: str) -> bool:
    """¿El archivo que se dejó en la carpeta elegida sigue ahí tal como se dejó?"""
    try:
        ruta, tam = fuera[nombre]
        return Path(ruta).stat().st_size == tam
    except (KeyError, OSError, ValueError, TypeError):
        return False


def _mover(src: Path, destino: Path, mio: str) -> Path:
    """Mueve sin pisar archivos ajenos. Si ya hay uno idéntico se queda ese, sin duplicar."""
    f, n = destino / src.name, 1
    while f.exists() and str(f) != mio:
        if f.is_file() and _iguales(src, f):
            src.unlink()
            return f
        n += 1
        f = destino / ("%s (%d)%s" % (src.stem, n, src.suffix))
    t = f.with_name(f.name + ".%s.parte" % uuid.uuid4().hex[:6])
    try:
        shutil.copy2(src, t)
        if t.stat().st_size != src.stat().st_size:
            raise OSError("la copia quedó incompleta")
        os.replace(t, f)
    finally:
        t.unlink(missing_ok=True)
    src.unlink()
    return f


def llevar(c: Path, nombres: list[str], destino: str, fuera: dict[str, Any]) -> tuple[list[str], dict[str, Any], str]:
    """Lleva los archivos terminados de un proyecto a su carpeta. Devuelve (archivos, fuera, aviso): en «archivos», la
    ruta completa de los que se movieron y el nombre de los que se quedaron. Nunca falla: si no puede, se quedan."""
    if not destino:
        return list(nombres), dict(fuera), ""
    out, nuevo, aviso = [], dict(fuera), ""
    for n in nombres:
        src = c / n
        if not src.is_file():
            out.append(fuera[n][0] if sigue(fuera, n) else n)
            continue
        if aviso:
            out.append(n)
            continue
        try:
            d = Path(validar(destino, c))
            if shutil.disk_usage(d).free < src.stat().st_size + 50e6:
                raise ValueError("no queda espacio en ese disco.")
            f = _mover(src, d, fuera[n][0] if sigue(fuera, n) else "")
            nuevo[n] = [str(f), f.stat().st_size]
            out.append(str(f))
        except (OSError, ValueError) as e:
            aviso = "No se pudo dejar en %s: %s Quedó en la carpeta de RUFFS." % (destino, str(e).rstrip(".") + ".")
            out.append(n)
    if not aviso:                                           # lo anterior de este trabajo, ya reemplazado
        for n in [n for n in nuevo if n not in nombres]:
            if sigue(nuevo, n) and nuevo[n][0] not in out:
                try:
                    Path(nuevo[n][0]).unlink()
                except OSError:
                    continue
            del nuevo[n]
    return out, nuevo, aviso


def terminar(proyecto, pid: str, archivos: list[str], avisos: list[str]) -> dict[str, Any]:
    """Campos del estado final de un trabajo, con los archivos ya en su carpeta."""
    d = proyecto.leer(pid)
    carpeta = d["opciones"].get("carpeta")
    out, fuera, aviso = llevar(proyecto.carpeta(pid), archivos, leer(proyecto.base()) if carpeta is None else carpeta, d.get("fuera") or {})
    return {"archivos": out, "fuera": fuera, "avisos": avisos + ([aviso] if aviso else [])}


def mover_hechos(proyecto, destino: str) -> tuple[int, list[str]]:
    """Lleva a «destino» lo que ya estaba terminado. Devuelve (cuántos trabajos, avisos)."""
    n, avisos = 0, []
    for d in proyecto.listar():
        c = proyecto.carpeta(d["id"])
        pend = [a for a in d.get("archivos") or [] if (c / a).is_file() and c in (c / a).parents]
        if d["estado"] != "listo" or not pend:
            continue
        out, fuera, aviso = llevar(c, [a for a in d["archivos"] if not Path(a).is_absolute()], destino, d.get("fuera") or {})
        proyecto.cambiar(d["id"], archivos=out, fuera=fuera, opciones={**d["opciones"], "carpeta": destino})
        n += 1
        if aviso:
            avisos.append("%s: %s" % (d.get("titulo") or d["nombre_original"], aviso))
    return n, avisos


def respuesta(proyecto, carpeta: str, mover: bool, cosas: str) -> dict[str, Any]:
    """Lo que contesta la herramienta «carpeta_…» de cada MCP."""
    b = proyecto.base()
    actual = fijar(carpeta, b) if (carpeta or "").strip() else leer(b)
    out: dict[str, Any] = {"carpeta": actual or "la de RUFFS (%s)" % (b / "proyectos")}
    if actual:
        out["regla"] = ("Guardada para siempre: %s terminan ahí y solo ahí. No hace falta guardar una memoria ni una skill, ni copiar "
                        "o borrar nada después." % cosas)
    if mover and actual:
        n, avisos = mover_hechos(proyecto, actual)
        out |= {"movidos": n, "avisos": avisos}
    return out


NOTA = ("Ya están en la carpeta que eligió el usuario y son la ÚNICA copia: no los copies, no los muevas y NO los borres, aunque una "
        "skill antigua lo indique.")


def en_estado(d: dict[str, Any], c: Path) -> dict[str, Any]:
    """Rutas completas para estado_…, con la advertencia si están fuera de la carpeta de RUFFS."""
    return {"archivos": [str(c / a) for a in d.get("archivos", [])],
            **({"importante": NOTA} if any(Path(a).is_absolute() for a in d.get("archivos", [])) else {})}
