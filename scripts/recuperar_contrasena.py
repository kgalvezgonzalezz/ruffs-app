#!/usr/bin/env python3
"""RUFFS: código para restablecer una contraseña olvidada, desde la terminal.

Para equipos donde RUFFS no puede abrir la ventana del sistema (servidores Linux
sin escritorio, Docker, SSH). En la carpeta de RUFFS:

    Linux y macOS   ./venv/bin/python scripts/recuperar_contrasena.py
    Windows         .venv\\Scripts\\python.exe scripts\\recuperar_contrasena.py
    Docker          docker compose exec odysseus python scripts/recuperar_contrasena.py

Comprueba quién eres con tu contraseña del equipo y muestra un código de un solo
uso, válido 15 minutos, para «¿Olvidaste tu contraseña?» en la pantalla de acceso.
"""

import json
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))


def main() -> int:
    for salida in (sys.stdout, sys.stderr):
        try:
            salida.reconfigure(encoding="utf-8")
        except Exception:
            pass
    from core.identidad_sistema import hay_terminal, verificar_en_terminal
    from core.recovery import crear_codigo_terminal

    datos = RAIZ / "data"
    try:
        usuarios = list(json.loads((datos / "auth.json").read_text(encoding="utf-8")).get("users", {}))
    except (OSError, ValueError):
        usuarios = []
    if not usuarios:
        print("Este RUFFS todavía no tiene cuentas: abre RUFFS y crea la primera.", file=sys.stderr)
        return 1
    if not hay_terminal():
        print("Ejecuta este comando tú mismo en una terminal.", file=sys.stderr)
        return 1
    if not verificar_en_terminal():
        print("No se pudo comprobar que eres tú; no se ha creado ningún código.", file=sys.stderr)
        return 1
    codigo = crear_codigo_terminal(datos)
    print("\nCuentas de este RUFFS: " + ", ".join(usuarios))
    print(f"\n    {codigo}\n")
    print("En la pantalla de acceso elige «¿Olvidaste tu contraseña?» → «Tengo un código».")
    print("Sirve una sola vez y durante 15 minutos. No lo compartas.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
