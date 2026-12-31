"""RUFFS: «Olvidé mi contraseña».

Tres formas de demostrar que la cuenta es tuya, y ninguna depende de un correo:

* **este equipo**: la ventana del sistema (Windows Hello, macOS, polkit); ver
  ``core/identidad_sistema.py``. También el comando de terminal, que tras esa
  misma comprobación da un código de 15 minutos;
* **código de recuperación**: seis códigos de un solo uso que cada persona crea
  en Ajustes → Cuenta y guarda aparte;
* **código del administrador**: de un solo uso y 15 minutos, para otras cuentas.

Cualquiera de ellas da un «permiso» de 10 minutos, en memoria, con el que se
elige la contraseña nueva. La verificación en dos pasos se sigue pidiendo; solo
quien se identificó en el propio equipo puede quitarla si también la perdió.

En disco solo hay resúmenes SHA-256: los códigos tienen 100 bits al azar, así que
no se pueden adivinar ni sacar del resumen.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import secrets
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from core.atomic_io import atomic_write_json

logger = logging.getLogger(__name__)

ALFABETO = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"  # Crockford: sin I, L, O ni U
LARGO = 20            # 20 × 5 bits = 100 bits
CUANTOS = 6
VIDA_CODIGO = 15 * 60
VIDA_PERMISO = 10 * 60
MAX_FALLOS_2FA = 5
VENTANA_FALLOS_2FA = 15 * 60
ARCHIVO_TERMINAL = ".recuperacion-terminal.json"

EQUIPO, TERMINAL, CODIGO, ADMIN = "equipo", "terminal", "codigo", "admin"
#: Formas de identificarse que prueban tener el equipo: pueden quitar la 2FA perdida.
_DEL_EQUIPO = (EQUIPO, TERMINAL)


class RecoveryError(Exception):
    def __init__(self, mensaje: str, estado: int = 400, clave: str = ""):
        super().__init__(mensaje)
        self.estado, self.clave = estado, clave


def nuevo_codigo() -> str:
    c = "".join(secrets.choice(ALFABETO) for _ in range(LARGO))
    return "-".join(c[i:i + 5] for i in range(0, LARGO, 5))


def normalizar(codigo: str) -> str:
    """Acepta minúsculas, espacios y las letras que se confunden (O→0, I/L→1)."""
    t = (codigo or "").upper().translate(str.maketrans({"O": "0", "I": "1", "L": "1"}))
    return "".join(ch for ch in t if ch in ALFABETO)


def resumen(codigo: str) -> str:
    return hashlib.sha256(("ruffs-recuperacion:" + normalizar(codigo)).encode()).hexdigest()


def comprobar_contrasena_nueva(clave: str) -> None:
    if len(clave) < 8:
        raise RecoveryError("La contraseña debe tener al menos 8 caracteres")
    if len(clave.encode("utf-8")) > 72:  # límite de bcrypt
        raise RecoveryError("La contraseña es demasiado larga (máximo 72 caracteres)")


def crear_codigo_terminal(carpeta_datos: Path) -> str:
    """Lo usa ``scripts/recuperar_contrasena.py``; el servidor lo lee al canjearlo."""
    codigo = nuevo_codigo()
    destino = Path(carpeta_datos) / ARCHIVO_TERMINAL
    atomic_write_json(str(destino), {"hash": resumen(codigo), "vence": time.time() + VIDA_CODIGO})
    if os.name == "posix":
        # Con «docker exec» o sudo esto corre como root y RUFFS no: que pueda leerlo y borrarlo.
        os.chmod(destino, 0o600)
        if os.geteuid() == 0:
            d = os.stat(carpeta_datos)
            os.chown(destino, d.st_uid, d.st_gid)
    return codigo


class RecoveryManager:
    def __init__(self, auth):
        self.auth = auth
        self._cerrojo = threading.RLock()
        self._permisos: Dict[str, Dict[str, Any]] = {}
        self._fallos_2fa: Dict[str, List[float]] = {}

    @property
    def _archivo_terminal(self) -> Path:
        return Path(self.auth.auth_path).parent / ARCHIVO_TERMINAL

    # ── Crear códigos ────────────────────────────────────────────────────────

    def crear_codigos(self, usuario: str) -> List[str]:
        """Seis códigos nuevos; los anteriores dejan de servir. Se enseñan solo ahora."""
        with self._cerrojo:
            u = self.auth.users[usuario]
            codigos = [nuevo_codigo() for _ in range(CUANTOS)]
            u["recovery_codes"] = [resumen(c) for c in codigos]
            u["recovery_codes_created"] = time.time()
            self.auth._save()
        logger.info("Recovery codes created for '%s'", usuario)
        return codigos

    def crear_codigo_admin(self, usuario: str, admin: str) -> str:
        with self._cerrojo:
            codigo = nuevo_codigo()
            self.auth.users[usuario]["recovery_admin"] = {
                "hash": resumen(codigo), "vence": time.time() + VIDA_CODIGO, "de": admin}
            self.auth._save()
        logger.info("Admin '%s' created a password reset code for '%s'", admin, usuario)
        return codigo

    def estado(self, usuario: str) -> Dict[str, Any]:
        u = self.auth.users.get(usuario, {})
        return {"quedan": len(u.get("recovery_codes") or []),
                "creados": u.get("recovery_codes_created"),
                "ultimo": u.get("recovery_last")}

    # ── Demostrar quién eres → permiso ───────────────────────────────────────

    def _buscar(self, usuario: str, h: str) -> Optional[str]:
        u = self.auth.users.get(usuario)
        if u is None:
            return None
        ahora = time.time()
        # Sin salir antes de tiempo: el tiempo de respuesta no dice qué coincidió.
        encontrado = None
        for guardado in u.get("recovery_codes") or []:
            if secrets.compare_digest(guardado, h):
                encontrado = CODIGO
        a = u.get("recovery_admin") or {}
        if secrets.compare_digest(a.get("hash", ""), h) and a.get("vence", 0) > ahora:
            encontrado = ADMIN
        try:
            t = json.loads(self._archivo_terminal.read_text(encoding="utf-8"))
            if secrets.compare_digest(str(t.get("hash", "")), h) and t.get("vence", 0) > ahora:
                encontrado = TERMINAL
        except (OSError, ValueError, AttributeError, TypeError):
            pass
        return encontrado

    def canjear(self, usuario: str, codigo: str) -> Dict[str, Any]:
        """El código no se gasta aquí, sino al guardar la contraseña nueva."""
        usuario = (usuario or "").strip().lower()
        with self._cerrojo:
            h = resumen(codigo)
            forma = self._buscar(usuario, h) if len(normalizar(codigo)) == LARGO else None
            if not forma:
                logger.warning("Failed password recovery attempt")
                raise RecoveryError("El usuario o el código no son correctos, o el código ya venció", 401)
            return self._permiso(forma, usuario, h)

    def permiso_del_equipo(self) -> Dict[str, Any]:
        """Tras aprobar la ventana del sistema: se puede elegir cualquier cuenta de este RUFFS."""
        with self._cerrojo:
            return self._permiso(EQUIPO, None, None)

    def _permiso(self, forma: str, usuario: Optional[str], h: Optional[str]) -> Dict[str, Any]:
        ahora = time.monotonic()
        self._permisos = {k: v for k, v in self._permisos.items() if v["vence"] > ahora}
        token = secrets.token_urlsafe(32)
        self._permisos[token] = {"forma": forma, "usuario": usuario, "hash": h, "vence": ahora + VIDA_PERMISO}
        cuentas = [usuario] if usuario else list(self.auth.users)
        return {
            "permiso": token,
            "cuentas": [{"usuario": c, "dos_pasos": self.auth.totp_enabled(c)} for c in cuentas],
            "puede_quitar_dos_pasos": forma in _DEL_EQUIPO,
        }

    # ── Guardar la contraseña nueva ──────────────────────────────────────────

    def _bloqueado_2fa(self, usuario: str) -> bool:
        corte = time.monotonic() - VENTANA_FALLOS_2FA
        self._fallos_2fa[usuario] = [t for t in self._fallos_2fa.get(usuario, []) if t > corte]
        return len(self._fallos_2fa[usuario]) >= MAX_FALLOS_2FA

    def restablecer(self, token: str, usuario: str, clave: str, codigo_2fa: str = "",
                    quitar_2fa: bool = False) -> Dict[str, Any]:
        comprobar_contrasena_nueva(clave)
        usuario = (usuario or "").strip().lower()
        from core.auth import _hash_password
        nueva = _hash_password(clave)  # lento a propósito: fuera del cerrojo
        with self._cerrojo:
            p = self._permisos.get(token or "")
            if not p or p["vence"] <= time.monotonic():
                raise RecoveryError("Se acabó el tiempo. Vuelve a empezar.", 401, "caducado")
            if p["usuario"] is not None and p["usuario"] != usuario:
                raise RecoveryError("Se acabó el tiempo. Vuelve a empezar.", 401, "caducado")
            u = self.auth.users.get(usuario)
            if u is None:
                raise RecoveryError("Esa cuenta no existe", 404)
            forma = p["forma"]
            # El código pudo gastarse, vencer o cambiarse desde que se canjeó.
            if p["hash"] and self._buscar(usuario, p["hash"]) != forma:
                self._permisos.pop(token, None)
                raise RecoveryError("Ese código ya no sirve. Vuelve a empezar.", 401, "caducado")

            sin_2fa = False
            if self.auth.totp_enabled(usuario):
                if quitar_2fa and forma in _DEL_EQUIPO:
                    sin_2fa = True
                else:
                    if self._bloqueado_2fa(usuario):
                        raise RecoveryError("Demasiados intentos. Espera 15 minutos.", 429)
                    if not codigo_2fa:
                        raise RecoveryError("Escribe el código de la verificación en dos pasos", 400, "dos_pasos")
                    if not self.auth.totp_verify(usuario, codigo_2fa):
                        self._fallos_2fa[usuario].append(time.monotonic())
                        raise RecoveryError("El código de la verificación en dos pasos no es correcto", 401, "dos_pasos")

            de = None
            if forma == TERMINAL:
                try:
                    self._archivo_terminal.unlink()
                except OSError as e:
                    logger.error("Could not consume the terminal recovery code: %s", e)
                    raise RecoveryError("RUFFS no pudo usar ese código (permisos de la carpeta data).", 500)
            elif forma == CODIGO:
                u["recovery_codes"] = [c for c in u["recovery_codes"] if not secrets.compare_digest(c, p["hash"])]
            elif forma == ADMIN:
                de = (u.get("recovery_admin") or {}).get("de")
            u.pop("recovery_admin", None)  # con la contraseña cambiada, ya no hace falta
            if sin_2fa:
                self.auth._clear_totp(usuario)
            u["password_hash"] = nueva
            u["recovery_last"] = {"cuando": time.time(), "forma": forma, "de": de,
                                  "sin_dos_pasos": sin_2fa, "visto": False}
            self.auth._save()
            self._permisos = {k: v for k, v in self._permisos.items()
                              if k != token and v["usuario"] != usuario}
            self.auth.revoke_user_sessions(usuario)
        logger.warning("Password reset for '%s' via %s (2FA removed: %s)", usuario, forma, sin_2fa)
        return {"usuario": usuario, "quedan": len(u.get("recovery_codes") or []), "sin_dos_pasos": sin_2fa}

    def aviso_visto(self, usuario: str) -> None:
        with self._cerrojo:
            ultimo = self.auth.users.get(usuario, {}).get("recovery_last")
            if ultimo and not ultimo.get("visto"):
                ultimo["visto"] = True
                self.auth._save()
