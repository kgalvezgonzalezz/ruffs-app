"""RUFFS: comprobar que quien está delante del equipo es su dueño.

Se usa para «Olvidé mi contraseña»: RUFFS vive en el PC de cada persona, así que
la prueba más fuerte de que la cuenta es suya es la del propio sistema:

* Windows: Windows Hello (PIN, huella o cara); si no está configurado, la
  contraseña de Windows de la misma cuenta que ejecuta RUFFS.
* macOS: la ventana de contraseña de macOS (cuenta de administrador).
* Linux con escritorio: la ventana del sistema (polkit / pkexec).
* Desde una terminal en Linux o macOS: sudo o la contraseña de la cuenta.

La ventana la dibuja el sistema: RUFFS nunca ve el PIN ni la contraseña en Mac
y Linux ni con Windows Hello, y ni el agente ni una página web pueden aprobarla.

Los diálogos corren en un proceso aparte (este mismo archivo, con ``python -I``)
para poder cerrarlos si pasa el tiempo y para no arriesgar el servidor.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Dict, Optional

APROBADO, RECHAZADO, NO_DISPONIBLE = 0, 10, 11
MENSAJE = ("RUFFS: confirma que eres tú para cambiar una contraseña olvidada. "
           "Si no lo has pedido, cancela.")


# ── ¿Qué ofrece este equipo? ─────────────────────────────────────────────────

def _en_contenedor() -> bool:
    return os.path.exists("/.dockerenv") or os.path.exists("/run/.containerenv")


def _ejecutable(nombre: str, *rutas: str) -> Optional[str]:
    """Ruta absoluta; primero las del sistema, para no usar un programa colado en el PATH."""
    for r in rutas:
        if os.access(r, os.X_OK):
            return r
    return shutil.which(nombre)


def _sesion_de_escritorio_windows() -> bool:
    import ctypes
    from ctypes import wintypes
    sesion = wintypes.DWORD()
    k = ctypes.windll.kernel32
    if not k.ProcessIdToSessionId(k.GetCurrentProcessId(), ctypes.byref(sesion)):
        return False
    return sesion.value != 0  # la sesión 0 es la de los servicios: sin pantalla


def metodo() -> Optional[str]:
    """'windows' | 'macos' | 'linux', o None si este equipo no puede mostrar la ventana."""
    try:
        if sys.platform == "win32":
            return "windows" if _sesion_de_escritorio_windows() else None
        if sys.platform == "darwin":
            if os.environ.get("SSH_CONNECTION"):
                return None
            return "macos" if _ejecutable("osascript", "/usr/bin/osascript") else None
        if sys.platform.startswith("linux"):
            if _en_contenedor() or os.environ.get("SSH_CONNECTION"):
                return None
            if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
                return None
            return "linux" if _ejecutable("pkexec", "/usr/bin/pkexec") else None
    except Exception:
        return None
    return None


NOMBRES: Dict[str, str] = {
    "windows": "Windows",
    "macos": "macOS",
    "linux": "Linux",
}


# ── Lanzar la comprobación en otro proceso ───────────────────────────────────

def lanzar() -> subprocess.Popen:
    """Abre la ventana del sistema; el código de salida es el resultado."""
    extra = {}
    if sys.platform == "win32":
        extra["creationflags"] = subprocess.CREATE_NO_WINDOW
    else:
        extra["start_new_session"] = True  # para cerrar también osascript/pkexec
    return subprocess.Popen(
        [sys.executable, "-I", str(Path(__file__).resolve())],
        stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **extra)


def se_puede_reusar(proc: subprocess.Popen) -> bool:
    """Trae al frente la ventana que sigue abierta, si el sistema no deja retirarla.

    Windows no permite cerrar desde un programa una ventana de Hello ya abierta (ni con
    IAsyncInfo.Cancel): si se abriera otra cada vez, se irían amontonando.
    """
    if sys.platform != "win32" or proc.poll() is not None:
        return False
    try:
        proc.stdin.write(b"1")
        proc.stdin.flush()
        return True
    except OSError:
        return False


def cerrar(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    try:
        if sys.platform == "win32":
            proc.kill()
        else:
            import signal
            os.killpg(proc.pid, signal.SIGTERM)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


# ── macOS y Linux ────────────────────────────────────────────────────────────

def _macos() -> int:
    osa = _ejecutable("osascript", "/usr/bin/osascript")
    if not osa:
        return NO_DISPONIBLE
    texto = MENSAJE.replace("\\", "\\\\").replace('"', '\\"')
    r = subprocess.run(
        [osa, "-e", f'do shell script "/usr/bin/true" with prompt "{texto}" with administrator privileges'],
        capture_output=True, text=True)
    return APROBADO if r.returncode == 0 else RECHAZADO


def _linux() -> int:
    pk = _ejecutable("pkexec", "/usr/bin/pkexec")
    if not pk:
        return NO_DISPONIBLE
    verdad = _ejecutable("true", "/usr/bin/true", "/bin/true")
    r = subprocess.run([pk, "--disable-internal-agent", verdad], capture_output=True)
    if r.returncode == 0:
        return APROBADO
    # 126: la persona canceló; 127: no autorizado o no hay agente que muestre la ventana.
    return RECHAZADO if r.returncode == 126 else NO_DISPONIBLE


def hay_terminal() -> bool:
    """¿Escribe una persona en una consola de verdad? (En Windows, NUL también dice ser «tty».)"""
    try:
        if not sys.stdin.isatty():
            return False
        if sys.platform != "win32":
            return True
        import ctypes
        import msvcrt
        from ctypes import wintypes
        f = ctypes.WinDLL("kernel32").GetConsoleMode
        f.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        return bool(f(msvcrt.get_osfhandle(sys.stdin.fileno()), ctypes.byref(wintypes.DWORD())))
    except Exception:
        return False


def verificar_en_terminal() -> bool:
    """Para el comando de terminal. Solo sirve si hay una persona escribiendo."""
    if not hay_terminal():
        return False
    if sys.platform == "win32":
        return _windows() == APROBADO
    if os.geteuid() == 0:
        return True
    sudo = _ejecutable("sudo", "/usr/bin/sudo")
    if sudo:
        subprocess.run([sudo, "-k"])  # que pida la contraseña aunque se haya usado hace poco
        if subprocess.run([sudo, "-v", "-p", "Contraseña de tu usuario en este equipo: "]).returncode == 0:
            return True
    su = _ejecutable("su", "/bin/su", "/usr/bin/su")
    if su:
        import pwd
        cuenta = pwd.getpwuid(os.getuid()).pw_name
        print(f"Escribe la contraseña de «{cuenta}» en este equipo.")
        return subprocess.run([su, cuenta, "-c", "true"]).returncode == 0
    return False


# ── Windows ──────────────────────────────────────────────────────────────────

def _windows() -> int:
    r = _windows_hello()
    return _windows_contrasena() if r == NO_DISPONIBLE else r


_AL_FRENTE = threading.Event()  # RUFFS pide volver a enseñar la ventana


def _vigilar_entrada():
    try:
        while os.read(0, 64):
            _AL_FRENTE.set()
    except OSError:
        pass
    os._exit(RECHAZADO)  # RUFFS se cerró: ya nadie espera la respuesta


class _WinRT:
    """Lo mínimo de WinRT con ctypes, para no añadir dependencias."""

    def __init__(self):
        import ctypes
        self.c = ctypes
        self.combase = ctypes.WinDLL("combase")
        self.combase.WindowsCreateString.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p)]
        self.combase.WindowsDeleteString.argtypes = [ctypes.c_void_p]
        self.combase.RoGetActivationFactory.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
        hr = self.combase.RoInitialize(1)  # MTA
        if hr < 0:
            raise OSError(f"RoInitialize 0x{hr & 0xffffffff:08x}")

    def guid(self, texto: str):
        import uuid
        return (self.c.c_ubyte * 16).from_buffer_copy(uuid.UUID(texto).bytes_le)

    def hstring(self, texto: str):
        h = self.c.c_void_p()
        unidades = len(texto.encode("utf-16-le")) // 2
        self._ok(self.combase.WindowsCreateString(texto, unidades, self.c.byref(h)))
        return h

    @staticmethod
    def _ok(hr: int):
        if hr < 0:
            raise OSError(f"0x{hr & 0xffffffff:08x}")

    def fabrica(self, clase: str, iid: str):
        nombre, p = self.hstring(clase), self.c.c_void_p()
        g = self.guid(iid)
        try:
            self._ok(self.combase.RoGetActivationFactory(nombre, self.c.byref(g), self.c.byref(p)))
        finally:
            self.combase.WindowsDeleteString(nombre)
        return p

    def llamar(self, obj, ranura: int, tipos, *args):
        c = self.c
        tabla = c.cast(obj, c.POINTER(c.POINTER(c.c_void_p))).contents
        f = c.WINFUNCTYPE(c.c_int32, c.c_void_p, *tipos)(tabla[ranura])
        self._ok(f(obj, *args))

    def atender_mensajes(self):
        """La ventana dueña es de este hilo: tiene que responder mientras se espera."""
        from ctypes import wintypes
        u, m = self.c.windll.user32, wintypes.MSG()
        while u.PeekMessageW(self.c.byref(m), None, 0, 0, 1):
            u.TranslateMessage(self.c.byref(m))
            u.DispatchMessageW(self.c.byref(m))

    def esperar(self, op, al_esperar=None) -> int:
        """Espera una IAsyncOperation<enum> y devuelve su valor."""
        c = self.c
        info = c.c_void_p()
        g = self.guid("00000036-0000-0000-C000-000000000046")  # IAsyncInfo
        self.llamar(op, 0, [c.c_void_p, c.c_void_p], c.byref(g), c.byref(info))
        while True:
            estado = c.c_int32()
            self.llamar(info, 7, [c.c_void_p], c.byref(estado))
            if estado.value != 0:
                break
            if al_esperar and _AL_FRENTE.is_set() and al_esperar():
                _AL_FRENTE.clear()  # ya se ve delante: no volver a robar el foco
            self.atender_mensajes()
            time.sleep(0.05)
        if estado.value != 1:
            raise OSError(f"operación terminada con estado {estado.value}")
        r = c.c_int32()
        self.llamar(op, 8, [c.c_void_p], c.byref(r))
        return r.value


_CLASE_HELLO = "Windows.Security.Credentials.UI.UserConsentVerifier"


def _hello_disponible(rt: _WinRT) -> bool:
    c = rt.c
    est = rt.fabrica(_CLASE_HELLO, "AF4F3F91-564C-4DDC-B8B5-973447627C65")
    op = c.c_void_p()
    rt.llamar(est, 6, [c.c_void_p], c.byref(op))
    return rt.esperar(op) == 0


_VENTANA_HELLO = "Credential Dialog Xaml Host"


def _ventana_de_hello():
    """La ventana de Hello que pidió este proceso."""
    import ctypes
    u = ctypes.WinDLL("user32")
    u.FindWindowExW.restype = u.GetWindow.restype = ctypes.c_void_p
    u.FindWindowExW.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_wchar_p]
    u.GetWindow.argtypes = [ctypes.c_void_p, ctypes.c_uint]
    h = None
    while True:
        h = u.FindWindowExW(None, h, _VENTANA_HELLO, None)
        if not h or u.GetWindow(h, 4) == _DUENA.get("hwnd"):  # 4 = GW_OWNER
            return h


_DUENA: Dict[str, int] = {}


def _crear_duena() -> int:
    """Ventana propia, invisible y centrada, que hace de dueña de la de Hello.

    No se usa la ventana donde está la persona: quedaría bloqueada mientras no responda.
    """
    import ctypes
    u = ctypes.WinDLL("user32")
    u.CreateWindowExW.restype = ctypes.c_void_p
    u.CreateWindowExW.argtypes = [ctypes.c_uint32, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint32,
                                  ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                  ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
    u.SetLayeredWindowAttributes.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_ubyte, ctypes.c_uint32]
    ancho, alto = u.GetSystemMetrics(0), u.GetSystemMetrics(1)
    # TOPMOST | TOOLWINDOW | LAYERED (alfa 0) · POPUP | VISIBLE
    h = u.CreateWindowExW(0x8 | 0x80 | 0x80000, "STATIC", "RUFFS", 0x80000000 | 0x10000000,
                          ancho // 2 - 1, alto // 2 - 1, 2, 2, None, None, None, None)
    if h:
        u.SetLayeredWindowAttributes(h, 0, 0, 2)
        _DUENA["hwnd"] = h
    return h


def _traer_ventana_de_hello() -> bool:
    """La ventana de Hello puede quedar detrás del navegador: se trae al frente."""
    import ctypes
    u = ctypes.WinDLL("user32")
    u.GetForegroundWindow.restype = ctypes.c_void_p
    u.SetForegroundWindow.argtypes = [ctypes.c_void_p]
    h = _ventana_de_hello()
    if not h:
        return False
    if u.GetForegroundWindow() == h:
        return True
    u.SetForegroundWindow(h)
    return False


def _windows_hello() -> int:
    try:
        rt = _WinRT()
        if not _hello_disponible(rt):
            return NO_DISPONIBLE
        c = rt.c
        duena = _crear_duena()
        if not duena:
            return NO_DISPONIBLE
        _AL_FRENTE.set()
        interop = rt.fabrica(_CLASE_HELLO, "39E050C3-4E74-441A-8DC0-B81104DF949C")
        op, texto = c.c_void_p(), rt.hstring(MENSAJE)
        iid = rt.guid("FD596FFD-2318-558F-9DBE-D21DF43764A5")  # IAsyncOperation<UserConsentVerificationResult>
        rt.llamar(interop, 6, [c.c_void_p, c.c_void_p, c.c_void_p, c.c_void_p],
                  duena, texto, c.byref(iid), c.byref(op))
        r = rt.esperar(op, _traer_ventana_de_hello)
        # 0 verificado · 1-4 no se puede usar ahora · 5 demasiados intentos · 6 cancelado
        return APROBADO if r == 0 else (NO_DISPONIBLE if r in (1, 2, 3, 4) else RECHAZADO)
    except Exception:
        return NO_DISPONIBLE


def _sid_de(token) -> bytes:
    import ctypes
    from ctypes import wintypes
    adv = ctypes.windll.advapi32
    n = wintypes.DWORD()
    adv.GetTokenInformation(token, 1, None, 0, ctypes.byref(n))  # 1 = TokenUser
    if not n.value:
        return b""
    buf = ctypes.create_string_buffer(n.value)
    if not adv.GetTokenInformation(token, 1, buf, n, ctypes.byref(n)):
        return b""
    psid = ctypes.cast(buf, ctypes.POINTER(ctypes.c_void_p))[0]
    adv.GetLengthSid.argtypes = [ctypes.c_void_p]
    return ctypes.string_at(psid, adv.GetLengthSid(psid))


def _windows_contrasena() -> int:
    """Ventana de credenciales de Windows; solo vale la cuenta que ejecuta RUFFS."""
    import ctypes
    from ctypes import wintypes
    try:
        cred = ctypes.WinDLL("credui")
        adv = ctypes.WinDLL("advapi32", use_last_error=True)
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        ole = ctypes.windll.ole32
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        ctypes.windll.advapi32.GetTokenInformation.argtypes = [
            wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
        adv.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
        adv.LogonUserW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR,
                                   wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
        k32.CloseHandle.argtypes = [wintypes.HANDLE]

        yo = wintypes.HANDLE()
        if not adv.OpenProcessToken(k32.GetCurrentProcess(), 0x0008, ctypes.byref(yo)):
            return NO_DISPONIBLE
        mi_sid = _sid_de(yo)
        k32.CloseHandle(yo)
        if not mi_sid:
            return NO_DISPONIBLE

        def entra(usuario, dominio, clave) -> tuple[bool, int]:
            t = wintypes.HANDLE()
            if not adv.LogonUserW(usuario, dominio, clave, 2, 0, ctypes.byref(t)):
                return False, ctypes.get_last_error()
            igual = _sid_de(t) == mi_sid
            k32.CloseHandle(t)
            return igual, 0

        class INFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("hwnd", wintypes.HWND), ("mensaje", wintypes.LPCWSTR),
                        ("titulo", wintypes.LPCWSTR), ("banner", wintypes.HANDLE)]

        u = ctypes.windll.user32
        duena = _DUENA.get("hwnd") or _crear_duena()

        # Cuenta de Windows sin contraseña (1327: la contraseña vacía es la correcta, pero
        # Windows no deja usarla así). No hay nada que pedir: se confirma con una ventana.
        ok, err = entra(os.environ.get("USERNAME", ""), ".", "")
        if ok or err == 1327:
            r = u.MessageBoxW(None, MENSAJE + "\n\n¿Quieres continuar?", "RUFFS", 0x4 | 0x30 | 0x100 | 0x40000 | 0x10000)
            return APROBADO if r == 6 else RECHAZADO

        error = 0
        for _ in range(3):
            info = INFO(ctypes.sizeof(INFO), duena, MENSAJE, "RUFFS", None)
            paquete, salida, tam = wintypes.ULONG(0), ctypes.c_void_p(), wintypes.ULONG(0)
            # 0x200: solo la cuenta actual (CREDUIWIN_ENUMERATE_CURRENT_USER)
            r = cred.CredUIPromptForWindowsCredentialsW(
                ctypes.byref(info), error, ctypes.byref(paquete), None, 0,
                ctypes.byref(salida), ctypes.byref(tam), None, 0x200)
            if r != 0:
                return RECHAZADO if r == 1223 else NO_DISPONIBLE  # 1223: cancelado
            nu, nd, nc = (wintypes.DWORD(514) for _ in range(3))
            usuario, dominio, clave = (ctypes.create_unicode_buffer(514) for _ in range(3))
            try:
                abierto = cred.CredUnPackAuthenticationBufferW(
                    1, salida, tam, usuario, ctypes.byref(nu), dominio, ctypes.byref(nd), clave, ctypes.byref(nc))
                nombre, dom = usuario.value, dominio.value or None
                if dom is None and "\\" in nombre:
                    dom, nombre = nombre.split("\\", 1)
                if abierto and entra(nombre, dom, clave.value)[0]:
                    return APROBADO
            finally:
                ctypes.memset(clave, 0, ctypes.sizeof(clave))
                ctypes.memset(salida, 0, tam.value)
                ole.CoTaskMemFree(salida)
            error = 1326  # «usuario o contraseña incorrectos»
        return RECHAZADO
    except Exception:
        return NO_DISPONIBLE


def _verificar() -> int:
    m = metodo()
    if m == "windows":
        return _windows()
    if m == "macos":
        return _macos()
    if m == "linux":
        return _linux()
    return NO_DISPONIBLE


if __name__ == "__main__":
    if sys.platform == "win32":
        threading.Thread(target=_vigilar_entrada, daemon=True).start()
    sys.exit(_verificar())
