"""RUFFS: «Olvidé mi contraseña» (core/recovery.py, routes/recovery_routes.py)."""
import json
import re
import subprocess
import sys
import time
from pathlib import Path

import pyotp
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from core import identidad_sistema as ident
from core import recovery
from core.auth import AuthManager
from routes.auth_routes import setup_auth_routes
from routes.recovery_routes import setup_recovery_routes

LOCAL = {"base_url": "http://127.0.0.1:7100", "client": ("127.0.0.1", 5000)}
REMOTO = {"base_url": "http://100.64.0.10:7100", "client": ("100.64.0.5", 5000)}
R = "/api/auth/recovery"


class Proceso:
    """Ventana del sistema de mentira: termina cuando la prueba lo dice."""
    def __init__(self): self.codigo, self.cerrado = None, False
    def poll(self): return self.codigo
    def kill(self): self.cerrado = True


@pytest.fixture
def entorno(tmp_path, monkeypatch):
    auth = AuthManager(str(tmp_path / "auth.json"))
    auth.setup("alice", "clave-de-alice")
    auth.create_user("bob", "clave-de-bob")
    app = FastAPI()
    app.include_router(setup_auth_routes(auth))
    app.include_router(setup_recovery_routes(auth))
    procesos = []

    def lanzar():
        procesos.append(Proceso())
        return procesos[-1]
    monkeypatch.setattr(ident, "metodo", lambda: "windows")
    monkeypatch.setattr(ident, "lanzar", lanzar)
    monkeypatch.setattr(ident, "cerrar", lambda p: p.kill())
    monkeypatch.setattr(ident, "se_puede_reusar", lambda p: False)

    class E: pass
    e = E()
    e.auth, e.app, e.procesos, e.carpeta = auth, app, procesos, tmp_path
    e.cliente = lambda donde=REMOTO: TestClient(app, **donde)
    return e


def _entrar(e, usuario, clave, **extra):
    c = e.cliente()
    r = c.post("/api/auth/login", json={"username": usuario, "password": clave, **extra})
    assert r.status_code == 200 and r.json()["ok"], r.text
    return c


def _codigos(e, usuario="alice", clave="clave-de-alice", **extra):
    r = _entrar(e, usuario, clave, **extra).post(f"{R}/codes", json={"password": clave, **extra})
    assert r.status_code == 200, r.text
    return r.json()["codes"]


def _activar_2fa(e, usuario):
    s = e.auth.totp_generate_secret(usuario)
    assert e.auth.totp_confirm_enable(usuario, pyotp.TOTP(s).now())
    return pyotp.TOTP(s), e.auth.pop_new_backup_codes(usuario)


def _canjear(c, usuario, codigo):
    return c.post(f"{R}/code", json={"username": usuario, "code": codigo})


def _guardar(c, permiso, usuario, clave="nueva-clave-1", **extra):
    return c.post(f"{R}/reset", json={"ticket": permiso, "username": usuario, "new_password": clave, **extra})


# ── Códigos de recuperación ──────────────────────────────────────────────────

def test_codigo_de_recuperacion_de_principio_a_fin(entorno):
    codigos = _codigos(entorno)
    assert len(set(codigos)) == 6 and all(re.fullmatch(r"([0-9A-Z]{5}-){3}[0-9A-Z]{5}", c) for c in codigos)
    abierta = _entrar(entorno, "alice", "clave-de-alice")
    c = entorno.cliente()
    r = _canjear(c, " ALICE ", codigos[0].lower().replace("-", " "))
    assert r.status_code == 200 and not r.json()["puede_quitar_dos_pasos"]
    r = _guardar(c, r.json()["permiso"], "alice")
    assert r.json()["quedan"] == 5
    assert abierta.get("/api/auth/status").json()["authenticated"] is False  # cierra las sesiones
    assert not entorno.auth.verify_password("alice", "clave-de-alice")
    nueva = _entrar(entorno, "alice", "nueva-clave-1")
    assert nueva.get(f"{R}/status").json()["ultimo"]["forma"] == "codigo"
    assert _canjear(c, "alice", codigos[0]).status_code == 401  # un solo uso
    assert _canjear(c, "alice", codigos[1]).status_code == 200


def test_nada_legible_en_disco(entorno):
    codigos = _codigos(entorno)
    admin = _entrar(entorno, "alice", "clave-de-alice").post(
        "/api/auth/users/bob/recovery-code", json={"password": "clave-de-alice"}).json()["code"]
    _, respaldo = _activar_2fa(entorno, "bob")
    disco = (entorno.carpeta / "auth.json").read_text(encoding="utf-8")
    for c in [*codigos, admin, *respaldo]:
        assert c not in disco and c.replace("-", "") not in disco


def test_crear_codigos_pide_la_contrasena_y_anula_los_anteriores(entorno):
    viejos = _codigos(entorno)
    c = _entrar(entorno, "alice", "clave-de-alice")
    assert c.post(f"{R}/codes", json={"password": "otra"}).status_code == 400
    assert entorno.cliente().post(f"{R}/codes", json={"password": "clave-de-alice"}).status_code == 401
    assert _canjear(c, "alice", viejos[0]).status_code == 200
    _codigos(entorno)
    assert _canjear(c, "alice", viejos[0]).status_code == 401


def test_la_respuesta_no_dice_si_la_cuenta_existe(entorno):
    c = entorno.cliente()
    a, b = (_canjear(c, u, recovery.nuevo_codigo()) for u in ("alice", "nadie"))
    assert (a.status_code, a.json()) == (b.status_code, b.json()) == (401, a.json())


def test_el_codigo_de_una_cuenta_no_sirve_para_otra(entorno):
    codigos = _codigos(entorno)
    c = entorno.cliente()
    assert _canjear(c, "bob", codigos[0]).status_code == 401
    permiso = _canjear(c, "alice", codigos[0]).json()["permiso"]
    assert _guardar(c, permiso, "bob").status_code == 401
    assert entorno.auth.verify_password("bob", "clave-de-bob")


def test_limite_de_intentos(entorno):
    c = entorno.cliente()
    estados = [_canjear(c, "alice", "x").status_code for _ in range(12)]
    assert estados[:10] == [401] * 10 and estados[10:] == [429, 429]


def test_un_codigo_no_se_gasta_dos_veces_con_dos_permisos(entorno):
    codigo = _codigos(entorno, "bob", "clave-de-bob")[0]
    c = entorno.cliente()
    p1, p2 = (_canjear(c, "bob", codigo).json()["permiso"] for _ in range(2))
    assert _guardar(c, p1, "bob").status_code == 200
    assert _guardar(c, p2, "bob", "la-del-ladron").status_code == 401
    assert _guardar(c, p1, "bob", "la-del-ladron").status_code == 401
    assert entorno.auth.verify_password("bob", "nueva-clave-1")


def test_contrasena_corta_o_larga_no_gasta_el_codigo(entorno):
    codigo = _codigos(entorno)[0]
    c = entorno.cliente()
    permiso = _canjear(c, "alice", codigo).json()["permiso"]
    assert _guardar(c, permiso, "alice", "corta").status_code == 400
    assert _guardar(c, permiso, "alice", "ñ" * 40).status_code == 400
    assert _guardar(c, permiso, "alice").status_code == 200


def test_el_permiso_caduca(entorno, monkeypatch):
    codigo = _codigos(entorno)[0]
    c = entorno.cliente()
    permiso = _canjear(c, "alice", codigo).json()["permiso"]
    real = time.monotonic
    monkeypatch.setattr(recovery.time, "monotonic", lambda: real() + recovery.VIDA_PERMISO + 1)
    assert _guardar(c, permiso, "alice").status_code == 401


# ── Verificación en dos pasos ────────────────────────────────────────────────

def test_con_codigo_la_2fa_se_sigue_pidiendo(entorno):
    codigo = _codigos(entorno)[0]
    totp, respaldo = _activar_2fa(entorno, "alice")
    c = entorno.cliente()
    r = _canjear(c, "alice", codigo).json()
    assert r["cuentas"] == [{"usuario": "alice", "dos_pasos": True}]
    p = r["permiso"]
    assert _guardar(c, p, "alice").json()["reason"] == "dos_pasos"
    assert _guardar(c, p, "alice", remove_totp=True).status_code == 400  # no la puede quitar
    assert _guardar(c, p, "alice", totp_code="000000").status_code == 401
    assert _guardar(c, p, "alice", totp_code=respaldo[0]).status_code == 200
    assert entorno.auth.totp_enabled("alice")


def test_adivinar_la_2fa_se_bloquea(entorno):
    codigo = _codigos(entorno)[0]
    totp, _ = _activar_2fa(entorno, "alice")
    c = entorno.cliente()
    for _ in range(5):
        p = _canjear(c, "alice", codigo).json()["permiso"]  # un permiso nuevo no reinicia la cuenta
        assert _guardar(c, p, "alice", totp_code="abc").status_code == 401
    assert _guardar(c, p, "alice", totp_code=totp.now()).status_code == 429


def test_codigos_de_respaldo_antiguos_se_protegen_y_siguen_sirviendo(tmp_path):
    ruta = tmp_path / "auth.json"
    ruta.write_text(json.dumps({"users": {"alice": {
        "password_hash": "x", "totp_enabled": True, "totp_secret": pyotp.random_base32(),
        "totp_backup_codes": ["deadbeef", "0badcafe"]}}}))
    auth = AuthManager(str(ruta))
    assert "deadbeef" not in ruta.read_text()
    assert AuthManager(str(ruta)).totp_verify("alice", "0badcafe")
    assert auth.totp_verify("alice", "deadbeef") and not auth.totp_verify("alice", "deadbeef")


# ── Este equipo ──────────────────────────────────────────────────────────────

def _ventana(e, resultado):
    c = e.cliente(LOCAL)
    i = c.post(f"{R}/device/start").json()["id"]
    assert c.post(f"{R}/device/status", json={"id": i}).json() == {"state": "waiting"}
    e.procesos[-1].codigo = resultado
    return c, i, c.post(f"{R}/device/status", json={"id": i}).json()


def test_ventana_del_sistema_aprobada_permite_quitar_la_2fa(entorno):
    _activar_2fa(entorno, "alice")
    c, i, r = _ventana(entorno, ident.APROBADO)
    assert r["state"] == "approved" and r["puede_quitar_dos_pasos"]
    assert {x["usuario"] for x in r["cuentas"]} == {"alice", "bob"}
    assert c.post(f"{R}/device/status", json={"id": i}).json() == {"state": "expired"}  # una sola entrega
    assert _guardar(c, r["permiso"], "alice").json()["reason"] == "dos_pasos"
    assert _guardar(c, r["permiso"], "alice", remove_totp=True).json()["sin_dos_pasos"] is True
    assert not entorno.auth.totp_enabled("alice")
    assert "totp_secret" not in entorno.auth.users["alice"]


@pytest.mark.parametrize("codigo,estado", [(ident.RECHAZADO, "denied"), (ident.NO_DISPONIBLE, "unavailable"), (1, "unavailable"), (-9, "unavailable")])
def test_ventana_no_aprobada_no_da_permiso(entorno, codigo, estado):
    assert _ventana(entorno, codigo)[2] == {"state": estado}


@pytest.mark.parametrize("donde,cabeceras", [
    (REMOTO, {}),
    (LOCAL, {"X-Forwarded-For": "8.8.8.8"}),
    (LOCAL, {"Tailscale-User-Login": "x"}),
    (LOCAL, {"Host": "malo.example:7100"}),
    (LOCAL, {"Origin": "https://malo.example"}),
    ({**LOCAL, "client": ("192.168.1.20", 1)}, {}),
])
def test_la_ventana_solo_se_abre_desde_este_equipo(entorno, donde, cabeceras):
    c = entorno.cliente(donde)
    assert c.get(f"{R}/options", headers=cabeceras).json() == {"device": None}
    assert c.post(f"{R}/device/start", headers=cabeceras).status_code == 403
    assert not entorno.procesos


def test_pedir_otra_ventana_cierra_la_anterior(entorno):
    c = entorno.cliente(LOCAL)
    i = c.post(f"{R}/device/start").json()["id"]
    c.post(f"{R}/device/start")
    assert entorno.procesos[0].cerrado
    assert c.post(f"{R}/device/status", json={"id": i}).json() == {"state": "expired"}


def test_en_windows_se_reusa_la_ventana_abierta(entorno, monkeypatch):
    """Windows no deja retirarla: pedirla otra vez no puede amontonar ventanas."""
    monkeypatch.setattr(ident, "se_puede_reusar", lambda p: p.poll() is None)
    c = entorno.cliente(LOCAL)
    viejo, nuevo = (c.post(f"{R}/device/start").json()["id"] for _ in range(2))
    assert len(entorno.procesos) == 1 and not entorno.procesos[0].cerrado
    entorno.procesos[0].codigo = ident.APROBADO
    assert c.post(f"{R}/device/status", json={"id": viejo}).json() == {"state": "expired"}
    assert c.post(f"{R}/device/status", json={"id": nuevo}).json()["state"] == "approved"


def test_aprobar_fuera_de_plazo_no_vale(entorno, monkeypatch):
    import routes.recovery_routes as rutas
    monkeypatch.setattr(ident, "se_puede_reusar", lambda p: p.poll() is None)
    c = entorno.cliente(LOCAL)
    i = c.post(f"{R}/device/start").json()["id"]
    real = time.monotonic
    monkeypatch.setattr(rutas.time, "monotonic", lambda: real() + rutas.ESPERA_VENTANA + 1)
    entorno.procesos[0].codigo = ident.APROBADO
    assert c.post(f"{R}/device/status", json={"id": i}).json() == {"state": "expired"}
    assert c.post(f"{R}/device/start").json()["id"] and len(entorno.procesos) == 2


# ── Ayuda del administrador ──────────────────────────────────────────────────

def test_codigo_del_administrador(entorno, monkeypatch):
    admin = _entrar(entorno, "alice", "clave-de-alice")
    ruta = "/api/auth/users/bob/recovery-code"
    assert admin.post(ruta, json={"password": "mala"}).status_code == 400
    assert _entrar(entorno, "bob", "clave-de-bob").post(
        "/api/auth/users/alice/recovery-code", json={"password": "clave-de-bob"}).status_code == 403
    assert admin.post("/api/auth/users/alice/recovery-code", json={"password": "clave-de-alice"}).status_code == 404
    codigo = admin.post(ruta, json={"password": "clave-de-alice"}).json()["code"]
    c = entorno.cliente()
    assert _guardar(c, _canjear(c, "bob", codigo).json()["permiso"], "bob").status_code == 200
    assert entorno.auth.users["bob"]["recovery_last"]["de"] == "alice"
    assert _canjear(c, "bob", codigo).status_code == 401
    otro = admin.post(ruta, json={"password": "clave-de-alice"}).json()["code"]
    real = time.time
    monkeypatch.setattr(recovery.time, "time", lambda: real() + recovery.VIDA_CODIGO + 1)
    assert _canjear(c, "bob", otro).status_code == 401


# ── Terminal ─────────────────────────────────────────────────────────────────

def test_codigo_de_terminal(entorno):
    _activar_2fa(entorno, "bob")
    codigo = recovery.crear_codigo_terminal(entorno.carpeta)
    assert codigo not in (entorno.carpeta / recovery.ARCHIVO_TERMINAL).read_text()
    c = entorno.cliente()
    r = _canjear(c, "bob", codigo).json()
    assert r["puede_quitar_dos_pasos"] and [x["usuario"] for x in r["cuentas"]] == ["bob"]
    assert _guardar(c, r["permiso"], "bob", remove_totp=True).status_code == 200
    assert not (entorno.carpeta / recovery.ARCHIVO_TERMINAL).exists()
    assert _canjear(c, "bob", codigo).status_code == 401


def test_archivo_de_terminal_estropeado_no_rompe_nada(entorno):
    for basura in ("[]", "{", '{"hash": 3, "vence": "x"}', '{"hash": null}'):
        (entorno.carpeta / recovery.ARCHIVO_TERMINAL).write_text(basura)
        assert _canjear(entorno.cliente(), "alice", recovery.nuevo_codigo()).status_code == 401


def test_el_comando_exige_una_persona_en_la_terminal():
    """Ni entrada vacía (en Windows NUL dice ser «tty») ni una tubería: nunca abre la ventana."""
    raiz = Path(__file__).resolve().parent.parent
    codigo = ("import sys; sys.path.insert(0, r'%s'); import importlib.util as u;"
              "m=u.spec_from_file_location('i', r'%s'); i=u.module_from_spec(m); m.loader.exec_module(i);"
              "i._windows=lambda: sys.exit(7); sys.exit(3 if i.verificar_en_terminal() else 0)"
              ) % (raiz, raiz / "core" / "identidad_sistema.py")
    assert subprocess.run([sys.executable, "-c", codigo], stdin=subprocess.DEVNULL, timeout=60).returncode == 0
    assert subprocess.run([sys.executable, "-c", codigo], input=b"si\n", timeout=60).returncode == 0


# ── Identificación en cada sistema ───────────────────────────────────────────

def _sistema(monkeypatch, plataforma, env, ejecutables, contenedor=False):
    monkeypatch.setattr(ident.sys, "platform", plataforma)
    for k in ("DISPLAY", "WAYLAND_DISPLAY", "SSH_CONNECTION"):
        monkeypatch.delenv(k, raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(ident, "_en_contenedor", lambda: contenedor)
    monkeypatch.setattr(ident, "_ejecutable", lambda n, *r: f"/usr/bin/{n}" if n in ejecutables else None)


@pytest.mark.parametrize("args,esperado", [
    (("darwin", {}, ["osascript"]), "macos"),
    (("darwin", {"SSH_CONNECTION": "1"}, ["osascript"]), None),
    (("linux", {"DISPLAY": ":0"}, ["pkexec"]), "linux"),
    (("linux", {"WAYLAND_DISPLAY": "wayland-0"}, ["pkexec"]), "linux"),
    (("linux", {}, ["pkexec"]), None),
    (("linux", {"DISPLAY": ":0"}, []), None),
    (("linux", {"DISPLAY": ":0"}, ["pkexec"], True), None),
    (("freebsd14", {"DISPLAY": ":0"}, ["pkexec"]), None),
])
def test_metodo_segun_el_sistema(monkeypatch, args, esperado):
    _sistema(monkeypatch, *args)
    assert ident.metodo() == esperado


@pytest.mark.parametrize("plataforma,env,programa,salidas", [
    ("darwin", {}, "osascript", {0: ident.APROBADO, 1: ident.RECHAZADO}),
    ("linux", {"DISPLAY": ":0"}, "pkexec", {0: ident.APROBADO, 126: ident.RECHAZADO, 127: ident.NO_DISPONIBLE}),
])
def test_resultado_de_la_ventana_en_mac_y_linux(monkeypatch, plataforma, env, programa, salidas):
    _sistema(monkeypatch, plataforma, env, [programa, "true"])
    for salida, esperado in salidas.items():
        ordenes = []

        def run(orden, **_):
            ordenes.append(orden)
            return subprocess.CompletedProcess(orden, salida)
        monkeypatch.setattr(ident.subprocess, "run", run)
        assert ident._verificar() == esperado
        assert ordenes[0][0] == f"/usr/bin/{programa}"
