"""RUFFS: armario virtual — almacén, API de /armario y herramientas MCP. Sin red:
el probador (Hugging Face) se simula y no se quita el fondo con rembg."""

import importlib
import json
import sqlite3
import io
import sys
from pathlib import Path

import pytest
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]


def _png(color=(200, 30, 60), size=(60, 80), alpha=False) -> bytes:
    im = Image.new("RGBA" if alpha else "RGB", size, color + ((0,) if alpha else ()))
    if alpha:
        for x in range(10, 50):
            for y in range(10, 70):
                im.putpixel((x, y), color + (255,))
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


@pytest.fixture()
def A(tmp_path, monkeypatch):
    monkeypatch.setenv("RUFFS_ARMARIO_DIR", str(tmp_path / "armario"))
    monkeypatch.syspath_prepend(str(ROOT))
    for m in ("mcp_servers.armario.server", "mcp_servers.armario.tryon", "mcp_servers.armario.generador",
              "mcp_servers.armario.store"):
        sys.modules.pop(m, None)
    store = importlib.import_module("mcp_servers.armario.store")
    tryon = importlib.import_module("mcp_servers.armario.tryon")
    # sin API key de imágenes en las pruebas: el motor «auto» usa Hugging Face (falso, abajo)
    monkeypatch.setattr(tryon.generador, "disponible", lambda modelo: (False, "sin API key en las pruebas"))
    monkeypatch.setattr(store, "rembg_disponible", lambda: False)
    llamadas = []

    def falso_leffa(persona, prenda, tipo, seed):
        llamadas.append(tipo)
        salida = tmp_path / ("leffa_%d.png" % len(llamadas))
        Image.new("RGB", (30, 40), (10, 200, 10)).save(salida)
        return str(salida)

    monkeypatch.setattr(tryon, "_leffa", falso_leffa)
    monkeypatch.setattr(tryon, "disponible", lambda: True)

    def sin_red(space):
        raise RuntimeError("sin red en las pruebas: %s" % space)

    monkeypatch.setattr(tryon, "_cliente", sin_red)
    return store, tryon, llamadas


def test_categorias_y_sinonimos(A):
    store, _, _ = A
    assert store.normalizar_categoria("Camisa") == "superior"
    assert store.normalizar_categoria("Polerón") == "abrigo"
    assert store.normalizar_categoria("jeans") == "inferior"
    assert store.normalizar_categoria("chaqueta de cuero") == "abrigo"
    assert store.normalizar_categoria("VESTIDO") == "vestido"
    assert store.normalizar_categoria("zapatillas") == "calzado"
    for texto, cat in [("reloj inteligente", "reloj"), ("jockey", "sombrero"), ("lentes de sol", "lentes"),
                       ("cadena", "collar"), ("cinturón", "cinturon"), ("aros", "aros"), ("mochila", "bolso"),
                       ("pulsera", "pulsera"), ("bufanda", "bufanda"), ("corbata", "corbata"),
                       ("pajarita", "corbata"), ("guantes", "accesorio")]:
        assert store.normalizar_categoria(texto) == cat, texto
    assert store.normalizar_lado("reloj") == "izquierda"
    assert store.normalizar_lado("reloj", "Derecha") == "derecha"
    assert store.normalizar_lado("collar", "derecha") == ""
    with pytest.raises(ValueError):
        store.normalizar_lado("reloj", "arriba")
    with pytest.raises(ValueError):
        store.normalizar_categoria("nave espacial")


def test_guardar_editar_y_borrar_prenda(A):
    store, _, _ = A
    p = store.guardar_prenda(_png(), "Polera roja", "polera", "rojo")
    assert p["categoria"] == "superior" and p["probable"] and not p["recorte"]
    assert store.ruta_archivo("prendas", p["original"])
    # un PNG que ya viene sin fondo se usa tal cual, recortado a la prenda
    q = store.guardar_prenda(_png(alpha=True), "Jeans", "jeans")
    assert q["recorte"]
    with Image.open(store.ruta_archivo("prendas", q["recorte"])) as im:
        assert im.size == (40, 60)
    store.actualizar_prenda(p["id"], ajuste={"x": 2, "y": -1.5, "escala": 1.2, "basura": 9})
    assert store.obtener_prenda(p["id"])["ajuste"] == {"x": 2.0, "y": -1.5, "escala": 1.2}
    assert [x["id"] for x in store.listar_prendas("inferior")] == [q["id"]]
    store.borrar_prenda(p["id"])
    assert not store.ruta_archivo("prendas", p["original"])
    with pytest.raises(KeyError):
        store.obtener_prenda(p["id"])


def test_ranuras_y_medidas(A):
    store, _, _ = A
    # silueta simple: cabeza, tronco con brazos separados y piernas
    im = Image.new("RGBA", (200, 600), (0, 0, 0, 0))
    from PIL import ImageDraw
    d = ImageDraw.Draw(im)
    d.ellipse((80, 0, 120, 55), fill=(200, 150, 120, 255))         # cabeza
    d.rectangle((92, 55, 108, 75), fill=(200, 150, 120, 255))      # cuello
    d.rectangle((60, 75, 140, 300), fill=(50, 80, 200, 255))       # tronco
    d.rectangle((40, 80, 52, 300), fill=(200, 150, 120, 255))      # brazo (derecha del avatar)
    d.rectangle((148, 80, 160, 300), fill=(200, 150, 120, 255))    # brazo (izquierda del avatar)
    d.rectangle((70, 300, 130, 590), fill=(20, 20, 20, 255))       # piernas
    m = store.medir_cuerpo(im)
    assert 10 < m["hombros"]["y"] < 16 and abs(m["hombros"]["x"] - 50) < 3
    assert m["munecas"]["derecha"]["x"] < 30 < 70 < m["munecas"]["izquierda"]["x"]
    t = store.ranuras(m)
    for clave in ("sombrero", "lentes", "aros", "collar", "bufanda", "corbata", "cinturon", "reloj@izquierda",
                  "reloj@derecha", "pulsera@derecha", "bolso@izquierda", "calzado", "superior", "abrigo"):
        assert clave in t, clave
    assert t["sombrero"]["y"] < t["lentes"]["y"] < t["collar"]["y"] < t["cinturon"]["y"] < t["calzado"]["y"]
    assert store.ranura_de({"categoria": "reloj", "lado": "derecha"}, t) == t["reloj@derecha"]
    assert "reloj@izquierda" in store.ranuras(None)


def test_rutas_de_archivo_seguras(A):
    store, _, _ = A
    assert store.ruta_archivo("prendas", "../armario.db") is None
    assert store.ruta_archivo("otra", "x.jpg") is None
    with pytest.raises(ValueError):
        store.guardar_prenda(b"no soy una imagen", "x", "polera")


def test_probar_por_capas_y_cache(A):
    store, tryon, llamadas = A
    with pytest.raises(tryon.ErrorProbador):
        tryon.probar([])
    store.definir_avatar(_png((220, 200, 180), (90, 240)))
    arriba = store.guardar_prenda(_png(), "Polera", "superior")
    abajo = store.guardar_prenda(_png((20, 20, 90)), "Short azul", "inferior")   # corto: sin retoque
    zapas = store.guardar_prenda(_png((250, 250, 250)), "Zapatillas", "calzado")
    reloj = store.guardar_prenda(_png((30, 30, 30), alpha=True), "Reloj negro", "reloj", lado="derecha")
    assert reloj["lado"] == "derecha"
    r = tryon.probar([arriba["id"], zapas["id"], abajo["id"], reloj["id"]])
    assert llamadas == ["lower_body", "upper_body"]          # abajo primero, luego arriba
    assert r["agregados"] == ["Zapatillas", "Reloj negro"] and not r["desde_cache"]
    assert Path(r["ruta"]).is_file() and r["url"].startswith("/api/armario/archivo/resultados/")
    r2 = tryon.probar([abajo["id"], arriba["id"]])           # la ropa sola ya estaba hecha
    assert r2["desde_cache"] and len(llamadas) == 2 and r2["ruta"] != r["ruta"]
    # cambiar de mano rehace solo la composición, sin volver a llamar a la IA
    store.actualizar_prenda(reloj["id"], lado="izquierda")
    r3 = tryon.probar([arriba["id"], abajo["id"], reloj["id"]])
    assert len(llamadas) == 2 and r3["ruta"] != r["ruta"]
    # la corbata va con camisa
    corbata = store.guardar_prenda(_png((120, 20, 40), alpha=True), "Corbata burdeo", "humita")
    assert corbata["categoria"] == "corbata"
    with pytest.raises(tryon.ErrorProbador):
        tryon.probar([corbata["id"], abajo["id"]])
    assert tryon.probar([arriba["id"], abajo["id"], corbata["id"]])["agregados"] == ["Corbata burdeo"]
    # accesorios con IA (FLUX.1 Kontext simulado): si falla, se pegan con un aviso
    def kontext_ok(base, agregados, destino, seed, progreso=None, **k):
        Image.new("RGB", (30, 40), (1, 2, 3)).save(destino, "JPEG")
        return destino
    tryon._integrar_con_ia, original = kontext_ok, tryon._integrar_con_ia
    ia = tryon.probar([arriba["id"], abajo["id"], reloj["id"]], accesorios_ia=True)
    assert "Kontext" in ia["modelo"] and not ia["aviso"] and ia["ruta"] != r3["ruta"]
    def kontext_mal(*a, **k):
        raise RuntimeError("You have exceeded your GPU quota")
    tryon._integrar_con_ia = kontext_mal
    caida = tryon.probar([arriba["id"], abajo["id"], zapas["id"]], accesorios_ia=True)
    assert "cuota" in caida["aviso"] and "Kontext" not in caida["modelo"]
    tryon._integrar_con_ia = original
    # solo accesorios: van sobre la foto del avatar, sin IA
    r4 = tryon.probar([reloj["id"]])
    assert r4["agregados"] == ["Reloj negro"] and len(llamadas) == 2
    with Image.open(r4["ruta"]) as im:
        assert im.size == (90, 240)


def test_api_del_armario(A):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    sys.modules.pop("routes.armario_routes", None)
    rutas = importlib.import_module("routes.armario_routes")
    app = FastAPI()
    app.include_router(rutas.setup_armario_routes())
    c = TestClient(app)
    assert c.get("/api/armario/estado").json()["avatar"] is None
    r = c.post("/api/armario/avatar", files={"archivo": ("yo.png", _png((220, 200, 180), (90, 240)), "image/png")})
    assert r.status_code == 200, r.text
    r = c.post("/api/armario/prendas", data={"nombre": "Falda", "categoria": "falda"},
               files={"archivo": ("falda.png", _png(), "image/png")})
    assert r.status_code == 200, r.text
    pid = r.json()["id"]
    assert c.patch("/api/armario/prendas/" + pid, json={"ajuste": {"escala": 0.9}}).json()["ajuste"] == {"escala": 0.9}
    assert c.post("/api/armario/prendas", data={"categoria": "nave"},
                  files={"archivo": ("x.png", _png(), "image/png")}).status_code == 400
    prueba = c.post("/api/armario/probar", json={"prendas": [pid]}).json()
    assert "ruta" not in prueba and c.get(prueba["url"]).status_code == 200
    # «Descargar»: el mismo archivo, como adjunto (así lo guardan también las apps de Android y de escritorio)
    bajada = c.get(prueba["url"] + "?descargar=1")
    assert bajada.status_code == 200 and bajada.headers["content-type"].startswith("image/")
    assert bajada.headers["content-disposition"].startswith("attachment") and "RUFFS-armario-" in bajada.headers["content-disposition"]
    assert "content-disposition" not in c.get(prueba["url"]).headers
    o = c.post("/api/armario/outfits", json={"nombre": "Domingo", "prendas": [pid],
                                            "resultado": prueba["url"].split("/")[-1]}).json()
    assert c.get("/api/armario/outfits").json()[0]["url"] == prueba["url"]
    assert c.delete("/api/armario/outfits/" + o["id"]).status_code == 200
    assert c.get("/api/armario/archivo/prendas/..%2Farmario.db").status_code == 404
    assert c.delete("/api/armario/prendas/" + pid).status_code == 200
    assert c.delete("/api/armario/prendas/" + pid).status_code == 404


def test_herramientas_mcp(A, tmp_path):
    store, _, _ = A
    srv = importlib.import_module("mcp_servers.armario.server")
    foto = tmp_path / "polera.png"
    foto.write_bytes(_png())
    assert "Prenda guardada" in srv.guardar_prenda(str(foto), "Polera", "polera")
    assert srv.guardar_prenda(str(tmp_path / "no.png"), "x", "polera").startswith("Error")
    pid = store.listar_prendas()[0]["id"]
    assert "Primero define tu avatar" in srv.probar_outfit([pid])[0]
    yo = tmp_path / "yo.png"
    yo.write_bytes(_png((220, 200, 180), (90, 240)))
    assert "Avatar listo" in srv.definir_avatar(str(yo))
    texto, imagen = srv.probar_outfit([pid])
    assert texto.startswith("Listo") and imagen.path
    assert "Outfit guardado" in srv.guardar_outfit("Polera sola", [pid])
    assert store.listar_outfits()[0]["resultado"].startswith("prueba_")
    assert "confirmar=true" in srv.borrar_prenda(pid)
    assert "borrada" in srv.borrar_prenda(pid, confirmar=True)
    assert '"total": 0' in srv.ver_armario()


def test_estilistas_y_outfit(A):
    store, _, _ = A
    est = importlib.import_module("mcp_servers.armario.estilistas")
    lista = est.listar()
    assert len(lista) == 10 and len({e["id"] for e in lista}) == 10
    assert {"old_money_hombre", "casual_hombre", "semi_formal", "formal"} <= {e["id"] for e in lista}
    assert all(e["saludo"] and len(e["sugerencias"]) == 3 and e["color"].startswith("#") for e in lista)
    camisa = store.guardar_prenda(_png(), "Camisa Oxford", "camisa")
    chino = store.guardar_prenda(_png((200, 180, 140)), "Chino beige", "pantalón")
    otro = store.guardar_prenda(_png((20, 20, 20)), "Jeans negros", "jeans")
    corbata = store.guardar_prenda(_png((120, 20, 40), alpha=True), "Corbata", "corbata")
    prendas = store.listar_prendas()
    sistema = est.instrucciones("old_money_hombre", prendas, [camisa["id"]], True)
    assert camisa["id"] in sistema and "Camisa Oxford" in sistema and "OUTFIT:" in sistema
    assert "LLEVA PUESTO AHORA EN SU AVATAR: " + camisa["id"] in sistema
    msgs = est.mensajes("formal", [{"rol": "usuario", "texto": "hola"}, {"rol": "estilista", "texto": "¿ocasión?"}],
                        prendas, [], False)
    assert [m["role"] for m in msgs] == ["system", "user", "assistant"]
    texto, ids = est.separar_outfit(
        "Te propongo la camisa con el chino.\n**OUTFIT:** %s, %s, %s, inventado, %s" % (
            camisa["id"], chino["id"], otro["id"], corbata["id"]), prendas)
    assert texto == "Te propongo la camisa con el chino." and ids == [camisa["id"], chino["id"], corbata["id"]]
    _, ids = est.separar_outfit("OUTFIT: %s, %s" % (corbata["id"], chino["id"]), prendas)
    assert ids == [chino["id"]]                                        # corbata sin camisa: fuera
    assert est.separar_outfit("Solo un consejo.", prendas) == ("Solo un consejo.", [])
    # El estilista decide cuántas piezas: sin un tope fijo, hasta una por cada uno de los 16 casilleros
    assert "17 casilleros" in sistema and "por llenar casilleros" in sistema
    extra = [store.guardar_prenda(_png((10 * i, 90, 60)), n, c)["id"] for i, (n, c) in enumerate(
        [("Blazer", "abrigo"), ("Mocasines", "calzado"), ("Cinturón café", "cinturon"), ("Reloj", "reloj"),
         ("Lentes", "lentes"), ("Bufanda", "bufanda"), ("Gorro", "sombrero")])]
    prendas = store.listar_prendas()
    _, ids = est.separar_outfit("OUTFIT: " + ", ".join([camisa["id"], chino["id"], corbata["id"], *extra]), prendas)
    assert ids == [camisa["id"], chino["id"], corbata["id"], *extra]   # 10 piezas, todas se ponen
    with pytest.raises(KeyError):
        est.obtener("nadie")


def test_api_chat_estilista(A, monkeypatch):
    import asyncio
    store, _, _ = A
    sys.modules.pop("routes.armario_routes", None)
    rutas = importlib.import_module("routes.armario_routes")
    camisa = store.guardar_prenda(_png(), "Camisa blanca", "camisa")
    visto = {}

    async def falso_llm(url, model, messages, **kw):
        visto["msgs"] = messages
        return "<think>pensando</think>Ponte la camisa blanca.\nOUTFIT: %s" % camisa["id"]

    import src.endpoint_resolver as er
    import src.llm_core as lc
    monkeypatch.setattr(er, "resolve_endpoint", lambda *a, **k: ("http://x/v1/chat/completions", "modelo-x", {}))
    monkeypatch.setattr(lc, "llm_call_async", falso_llm)
    req = rutas.Chat(estilista="formal", mensajes=[{"rol": "usuario", "texto": "¿Qué me pongo?"}])
    r = asyncio.run(rutas.conversar("usuario", req))
    assert r == {"texto": "Ponte la camisa blanca.", "outfit": [camisa["id"]], "por_dentro": None, "abrochado": None,
                 "paletas": [], "modelo": "modelo-x"}
    assert "Alejandro" in visto["msgs"][0]["content"] and visto["msgs"][-1]["content"] == "¿Qué me pongo?"
    from fastapi import HTTPException
    with pytest.raises(HTTPException):
        asyncio.run(rutas.conversar("usuario", rutas.Chat(estilista="nadie", mensajes=[{"rol": "usuario", "texto": "x"}])))
    monkeypatch.setattr(er, "resolve_endpoint", lambda *a, **k: (None, None, None))
    with pytest.raises(HTTPException) as e:
        asyncio.run(rutas.conversar("usuario", req))
    assert e.value.status_code == 503

    # un modelo que «piensa» y gasta los tokens razonando: en OpenRouter se pide razonamiento corto, y si
    # la respuesta llega vacía se reintenta con más espacio antes de rendirse
    llamadas = []

    async def piensa_mucho(url, model, messages, **kw):
        llamadas.append(kw)
        return "" if len(llamadas) == 1 else "Ponte la camisa blanca."

    monkeypatch.setattr(er, "resolve_endpoint", lambda *a, **k: ("https://openrouter.ai/api/v1/chat/completions", "deepseek/x", {}))
    monkeypatch.setattr(lc, "llm_call_async", piensa_mucho)
    r = asyncio.run(rutas.conversar("usuario", req))
    assert r["texto"] == "Ponte la camisa blanca." and len(llamadas) == 2
    assert llamadas[0]["extra_body"] == {"reasoning": {"effort": "low", "exclude": True}}
    assert llamadas[0]["max_tokens"] >= 2000 and llamadas[1]["max_tokens"] > llamadas[0]["max_tokens"]

    async def siempre_vacio(url, model, messages, **kw):
        return "<think>solo pienso</think>"
    monkeypatch.setattr(lc, "llm_call_async", siempre_vacio)
    with pytest.raises(HTTPException) as e:
        asyncio.run(rutas.conversar("usuario", req))
    assert "vacío" in e.value.detail


def test_ocultar_avatar(A):
    """La foto del avatar se puede tapar en la app; se recuerda y la foto sigue disponible para la vista realista."""
    store, _, _ = A
    assert store.estado()["avatar_oculto"] is False
    assert store.poner_avatar_oculto(True) is True and store.estado()["avatar_oculto"] is True
    assert store.poner_avatar_oculto(False) is False and store.estado()["avatar_oculto"] is False


def test_paleta_de_los_estilistas(A, monkeypatch):
    """La paleta sale de una línea de texto (sin generar imágenes con IA) y solo cuando se habla de colores."""
    import asyncio
    from mcp_servers.armario import estilistas as est
    linea = "PALETA: Verano | azul marino #1F2A44 (base), crema #efe6d2 (base), `rojo` #f00 (acento)"
    texto, paletas = est.separar_paletas("Va sobria.\n\n%s\nOUTFIT: a1" % linea)
    assert texto == "Va sobria.\n\nOUTFIT: a1" and len(paletas) == 1 and paletas[0]["titulo"] == "Verano"
    assert paletas[0]["colores"] == [{"nombre": "azul marino", "hex": "#1f2a44", "rol": "base"},
                                     {"nombre": "crema", "hex": "#efe6d2", "rol": "base"},
                                     {"nombre": "rojo", "hex": "#ff0000", "rol": "acento"}]
    assert len(est.separar_paletas("\n".join([linea] * 5))[1]) == 3
    assert est.separar_paletas("Paleta: azul marino y crema") == ("Paleta: azul marino y crema", [])
    assert est.REGLA_PALETA in est.instrucciones("formal", [], [], True)

    sys.modules.pop("routes.armario_routes", None)
    rutas = importlib.import_module("routes.armario_routes")

    async def falso_llm(url, model, messages, **kw):
        return linea
    import src.endpoint_resolver as er
    import src.llm_core as lc
    monkeypatch.setattr(er, "resolve_endpoint", lambda *a, **k: ("http://x/v1/chat/completions", "m", {}))
    monkeypatch.setattr(lc, "llm_call_async", falso_llm)

    def pedir(*textos):
        roles = ["usuario", "estilista"] * 3
        msgs = [{"rol": roles[i], "texto": t} for i, t in enumerate(textos)]
        return asyncio.run(rutas.conversar("usuario", rutas.Chat(estilista="formal", mensajes=msgs)))
    r = pedir("Muéstrame la paleta de colores")
    assert len(r["paletas"]) == 1 and r["texto"]
    assert len(pedir("¿Qué uso?", "Tonos sobrios. ¿Te la muestro?", "Sí")["paletas"]) == 1
    monkeypatch.setattr(lc, "llm_call_async", lambda *a, **k: _responder("Ponte algo.\n" + linea))
    r = pedir("¿Qué me pongo?")                       # no la pidió: ni imagen ni la línea suelta en el texto
    assert r["paletas"] == [] and r["texto"] == "Ponte algo."


async def _responder(texto):
    return texto


def test_siempre_considerar(A, monkeypatch):
    """«Siempre considerar»: lo marcado (p. ej. el reloj) llega a todos los estilistas y, si el modelo se
    olvida, se agrega al outfit propuesto; la nota también viaja en sus instrucciones."""
    import asyncio
    store, _, _ = A
    from mcp_servers.armario import estilistas as est
    assert store.preferencias_estilistas() == {"siempre": [], "nota": ""}
    assert store.estado()["preferencias"] == {"siempre": [], "nota": ""}
    with pytest.raises(ValueError):
        store.poner_preferencias_estilistas(["inventado"])
    camisa = store.guardar_prenda(_png(), "Camisa blanca", "camisa")
    chino = store.guardar_prenda(_png((200, 180, 140)), "Chino beige", "pantalón")
    reloj = store.guardar_prenda(_png((90, 60, 30)), "Reloj café", "reloj")
    reloj2 = store.guardar_prenda(_png((190, 190, 190)), "Reloj plateado", "reloj")
    pref = store.poner_preferencias_estilistas(["reloj", "lentes", "reloj"], "  Prefiero   colores sobrios ")
    assert pref == {"siempre": ["reloj", "lentes"], "nota": "Prefiero colores sobrios"}
    assert store.poner_preferencias_estilistas(nota="x" * 900)["siempre"] == ["reloj", "lentes"]   # solo cambia la nota
    assert len(store.preferencias_estilistas()["nota"]) == store.NOTA_MAX
    store.poner_preferencias_estilistas(nota="Prefiero colores sobrios")
    prendas = store.listar_prendas()
    sistema = est.instrucciones("formal", prendas, [], True, store.preferencias_estilistas())
    assert "SIEMPRE una pieza de: reloj" in sistema and "lentes, pero aún no tiene" in sistema
    assert "Prefiero colores sobrios" in sistema
    assert "SIEMPRE CONSIDERES" not in est.instrucciones("formal", prendas, [], True)
    # el modelo se olvidó del reloj: va el que lleva puesto (o el primero del closet)
    _, ids = est.separar_outfit("OUTFIT: %s, %s" % (camisa["id"], chino["id"]), prendas, ["reloj"], [reloj2["id"]])
    assert ids == [camisa["id"], chino["id"], reloj2["id"]]
    _, ids = est.separar_outfit("OUTFIT: %s, %s" % (camisa["id"], reloj["id"]), prendas, ["reloj"])
    assert ids == [camisa["id"], reloj["id"]]                         # ya lo puso: no se duplica
    assert est.separar_outfit("Solo un consejo.", prendas, ["reloj"]) == ("Solo un consejo.", [])

    sys.modules.pop("routes.armario_routes", None)
    rutas = importlib.import_module("routes.armario_routes")
    visto = {}

    async def falso_llm(url, model, messages, **kw):
        visto["sistema"] = messages[0]["content"]
        return "Camisa con chino.\nOUTFIT: %s, %s" % (camisa["id"], chino["id"])

    import src.endpoint_resolver as er
    import src.llm_core as lc
    monkeypatch.setattr(er, "resolve_endpoint", lambda *a, **k: ("http://x/v1/chat/completions", "modelo-x", {}))
    monkeypatch.setattr(lc, "llm_call_async", falso_llm)
    r = asyncio.run(rutas.conversar("usuario", rutas.Chat(estilista="casual_hombre", puestas=[],
                                                           mensajes=[{"rol": "usuario", "texto": "¿Qué me pongo?"}])))
    assert "SIEMPRE una pieza de: reloj" in visto["sistema"]
    assert r["outfit"] == [camisa["id"], chino["id"], reloj["id"]] or r["outfit"] == [camisa["id"], chino["id"], reloj2["id"]]


def test_polera_por_dentro_o_por_fuera(A, monkeypatch):
    """Con la polera por dentro, la IA viste primero la polera y después el pantalón (que la tapa en la
    cintura); se guarda en el outfit, va en la caché aparte y los estilistas lo pueden indicar."""
    store, tryon, vistos = A
    from mcp_servers.armario import estilistas as est
    camisa = store.guardar_prenda(_png(), "Camisa blanca", "camisa")
    chino = store.guardar_prenda(_png(), "Falda beige", "falda")
    chaqueta = store.guardar_prenda(_png(), "Blazer azul", "blazer")
    prendas = [chaqueta, chino, camisa]
    cat = lambda orden: [p["categoria"] for p in orden]
    assert cat(store.orden_prueba(prendas)) == ["inferior", "superior", "abrigo"]
    assert cat(store.orden_prueba(prendas, por_dentro=True)) == ["superior", "inferior", "abrigo"]
    vestido = store.guardar_prenda(_png(), "Vestido negro", "vestido")
    assert not store.puede_ir_por_dentro([camisa, vestido]) and not store.puede_ir_por_dentro([camisa])
    assert cat(store.orden_prueba([camisa], por_dentro=True)) == ["superior"]

    store.definir_avatar(_png((220, 200, 180), (90, 240)))
    vistos.clear()
    pedidos = []

    class FalsoKontext:
        def predict(self, imagen, prompt, *a, **k):
            pedidos.append(prompt)
            if len(pedidos) > 1:
                raise RuntimeError("You have exceeded your free GPU quota")
            salida = store.base_dir() / "kontext.png"
            Image.new("RGB", (30, 40), (0, 0, 200)).save(salida)
            return str(salida)

    import sys, types
    monkeypatch.setitem(sys.modules, "gradio_client", types.SimpleNamespace(handle_file=lambda x: x))
    monkeypatch.setattr(tryon, "_cliente", lambda space: FalsoKontext())
    fuera = tryon.probar([camisa["id"], chino["id"]], fondo_limpio=False)
    assert vistos == ["lower_body", "upper_body"] and fuera["por_dentro"] is False and not pedidos
    vistos.clear()
    dentro = tryon.probar([camisa["id"], chino["id"]], fondo_limpio=False, por_dentro=True)
    assert vistos == ["upper_body", "lower_body"] and dentro["por_dentro"] is True
    assert len(pedidos) == 1 and "tuck" in pedidos[0].lower() and "Kontext" in dentro["modelo"]
    assert "too short" not in pedidos[0]                     # una falda no se alarga
    assert dentro["clave"] != fuera["clave"] and not dentro["aviso"]
    vistos.clear()
    assert tryon.probar([camisa["id"], chino["id"]], fondo_limpio=False, por_dentro=True)["desde_cache"]
    assert vistos == [] and len(pedidos) == 1
    # sin cuota para Kontext: queda la foto del probador, con aviso
    sin = tryon.probar([camisa["id"], chino["id"]], usar_cache=False, fondo_limpio=False, por_dentro=True)
    assert "No se pudo meter la polera" in sin["aviso"] and "Kontext" not in sin["modelo"]

    o = store.guardar_outfit("Oficina", [camisa["id"], chino["id"]], por_dentro=True)
    assert store.obtener_outfit(o["id"])["por_dentro"] is True
    assert store.guardar_outfit("Sin abajo", [camisa["id"]], por_dentro=True)["por_dentro"] is False
    assert store.guardar_outfit("Casual", [camisa["id"], chino["id"]])["por_dentro"] is False

    linea = "Mete la camisa.\nOUTFIT: %s, %s | por dentro" % (camisa["id"], chino["id"])
    assert est.separar_outfit(linea, prendas) == ("Mete la camisa.", [camisa["id"], chino["id"]])
    assert est.por_dentro_de(linea) is True
    assert est.por_dentro_de("OUTFIT: %s | por fuera" % camisa["id"]) is False
    assert est.por_dentro_de("OUTFIT: %s" % camisa["id"]) is None
    assert est.por_dentro_de("Va por dentro, pero sin outfit.") is None


def test_armario_en_android(A):
    """La app Android carga RUFFS en un WebView sin barra de direcciones: al armario se llega desde la
    barra lateral o con un enlace relativo; las fotos del teléfono se achican antes de subir y el
    diseño cabe en una pantalla de 375 px."""
    store, tryon, _ = A
    sys.modules.pop("mcp_servers.armario.server", None)
    srv = importlib.import_module("mcp_servers.armario.server")
    assert srv._url_app() == "/armario" and "127.0.0.1" not in srv.abrir_armario()
    assert "](/armario)" in srv.abrir_armario()
    heic = b"\x00\x00\x00\x18ftypheic" + b"\x00" * 64
    if not store._heic_soportado():
        with pytest.raises(ValueError, match="HEIC"):
            store.guardar_prenda(heic, "Polera", "polera")
    indice = (ROOT / "static" / "index.html").read_text(encoding="utf-8")
    assert 'id="sidebar-armario-btn" href="/armario"' in indice
    js = (ROOT / "static" / "js" / "armario.js").read_text(encoding="utf-8")
    assert "createImageBitmap(archivo, { imageOrientation: 'from-image' })" in js and "LADO_MAX = 1600" in js
    assert "x.upload.onprogress" in js and "Subiendo…" in js
    css = (ROOT / "static" / "css" / "armario.css").read_text(encoding="utf-8")
    final = css[css.index("Teléfono y tablet"):]          # al final, para mandar sobre lo de arriba
    # con muchos deseos y outfits el closet no se encoge: cada bloque ocupa lo suyo y la página se desplaza
    assert ".closet > * { flex: none; }" in final and ".rejilla { min-height: 0; max-height: none; overflow: visible; }" in final
    assert "@media (max-height: 560px) and (min-width: 600px)" in final      # teléfono acostado
    assert "@media (max-width: 560px)" in final and ".barra-acciones .boton" in final
    assert "grid-template-columns: minmax(0, 1fr)" in css and "repeat(2, minmax(0, 1fr))" in css


def test_cuenta_hugging_face_desde_ruffs(A, monkeypatch):
    """Cualquier usuario conecta su cuenta gratis de Hugging Face desde el armario o Ajustes: el token se
    comprueba, se guarda cifrado (nunca vuelve al navegador) y el probador lo usa; .env sigue mandando."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    store, tryon, _ = A
    monkeypatch.delenv("HF_TOKEN", raising=False)
    monkeypatch.delenv("HUGGINGFACE_TOKEN", raising=False)
    monkeypatch.setenv("AUTH_ENABLED", "false")
    sys.modules.pop("routes.armario_routes", None)
    rutas = importlib.import_module("routes.armario_routes")
    vistos = []

    def falso_whoami(token):
        vistos.append(token)
        if token.endswith("malo"):
            raise rutas.HTTPException(400, "Hugging Face no aceptó ese token.")
        return "kev-prueba"

    monkeypatch.setattr(rutas, "_cuenta_hf", falso_whoami)
    app = FastAPI()
    app.include_router(rutas.setup_armario_routes())
    c = TestClient(app)
    token = "hf_" + "A1b2C3d4" * 4
    base = lambda d: {k: d[k] for k in ("conectado", "origen", "cuenta")}
    assert base(c.get("/api/armario/hf").json()) == {"conectado": False, "origen": "", "cuenta": ""}
    assert c.post("/api/armario/hf", json={"token": "hola"}).status_code == 400 and not vistos
    assert c.post("/api/armario/hf", json={"token": "hf_" + "x" * 30 + "malo"}).status_code == 400
    r = c.post("/api/armario/hf", json={"token": "  " + token + " "})
    assert r.status_code == 200 and base(r.json()) == {"conectado": True, "origen": "ruffs", "cuenta": "kev-prueba"}
    assert token not in json.dumps(c.get("/api/armario/estado").json())       # el token no vuelve al navegador
    crudo = sqlite3.connect(store.base_dir() / "armario.db").execute(
        "SELECT valor FROM config WHERE clave = 'hf_token'").fetchone()[0]
    assert crudo != token and store.hf_token() == token                       # cifrado en la base
    assert tryon._token() == token
    monkeypatch.setenv("HF_TOKEN", "hf_delentorno" + "z" * 20)
    assert tryon._token().startswith("hf_delentorno") and store.estado_hf()["origen"] == "env"
    monkeypatch.delenv("HF_TOKEN")
    assert c.delete("/api/armario/hf").json()["conectado"] is False and tryon._token() is None
    assert "Conecta tu cuenta" in tryon._mensaje(RuntimeError("You have exceeded your free GPU quota"))
    html = (ROOT / "static" / "armario.html").read_text(encoding="utf-8")
    assert 'id="modal-hf"' in html and "huggingface.co/settings/tokens/new?tokenType=read" in html
    assert 'id="set-hf-card"' in (ROOT / "static" / "index.html").read_text(encoding="utf-8")


def test_sandalias_traje_y_camisa(A, monkeypatch):
    """Sandalias (tipo de calzado), traje por pieza (saco y pantalón de traje) o en conjunto (su propio
    casillero, reemplaza chaqueta y pantalón), y la camisa: abierta o cerrada, o abierta encima de una polera."""
    store, _, _ = A
    from mcp_servers.armario import estilistas as est, generador as gen
    g = lambda nombre, cat, **k: store.guardar_prenda(_png(), nombre, cat, **k)
    chalas = g("Chalas de cuero", "calzado")
    sand = g("", "sandalias")
    zap = g("Zapatillas blancas", "calzado")
    assert (chalas["tipo"], sand["tipo"], zap["tipo"]) == ("sandalias", "sandalias", "zapatos")
    assert sand["categoria"] == "calzado" and sand["nombre"] == "Sandalias"
    traje = g("Traje gris", "traje")
    terno = g("Terno azul", "terno")
    saco = g("Saco de traje gris", "saco")
    blazer = g("Blazer azul", "abrigo")
    pant = g("Pantalón de traje gris", "inferior")
    parka = g("Parka negra", "abrigo")
    assert traje["categoria"] == terno["categoria"] == "traje" and traje["grupo"] == "trajes"
    assert (saco["categoria"], saco["tipo"], blazer["tipo"], parka["tipo"]) == ("abrigo", "saco", "saco", "chaqueta")
    assert (pant["categoria"], pant["tipo"]) == ("inferior", "pantalon_traje") and store.es_largo(pant)
    camisa = g("Camisa de lino", "superior")
    camisa2 = g("Prenda", "camisa")
    polera = g("Polera blanca", "superior")
    polera2 = g("Polera negra", "polera")
    assert (camisa["tipo"], camisa2["tipo"], polera["tipo"]) == ("camisa", "camisa", "polera")
    assert store.actualizar_prenda(polera2["id"], tipo="camisa")["nombre_categoria"] == "Camisa casual"
    formal = g("Camisa de vestir blanca", "superior")
    assert formal["tipo"] == "camisa_formal" and formal["nombre_categoria"] == "Camisa formal / de vestir"
    assert store.que_se_abrocha([formal, pant]) == "camisa"               # también se abre o se cierra
    assert store.sobrecamisa([polera, formal, camisa])["id"] == camisa["id"]   # encima va la casual
    store.actualizar_prenda(polera2["id"], tipo="polera")
    e = store.estado()
    assert e["tipos"]["calzado"]["sandalias"]["nombre"] == "Sandalias" and e["excluye"]["traje"] == ["abrigo", "inferior", "vestido"]
    # el tipo de siempre no cambia las claves de caché viejas
    assert store.tipo_clave(polera) == "" and store.tipo_clave(camisa) == "camisa" and store.tipo_clave(pant) == "pantalon_traje"
    # qué se abrocha
    assert store.que_se_abrocha([camisa, pant]) == "camisa"
    assert store.que_se_abrocha([polera, camisa, pant]) == ""              # la camisa encima va abierta
    assert store.sobrecamisa([polera, camisa])["id"] == camisa["id"] and store.sobrecamisa([camisa]) is None
    assert store.que_se_abrocha([camisa, traje]) == store.que_se_abrocha([polera, parka]) == "chaqueta"
    assert store.puede_ir_por_dentro([camisa, traje]) and store.puede_abrochar([camisa])
    # la vista realista lo pide así
    txt = gen.instrucciones([polera, camisa, pant, sand], False, None, gen.POSES[0])
    assert "overshirt over the other top" in txt and "one sandal on each foot" in txt and "suit trousers" in txt
    assert "shirt is worn open" in gen.instrucciones([camisa, pant], False, False, gen.POSES[0])
    assert "buttoned up" in gen.instrucciones([camisa, pant], False, True, gen.POSES[0])
    assert "matching suit" in gen.instrucciones([camisa, traje], True, True, gen.POSES[0])
    # los estilistas
    prendas = store.listar_prendas()
    sistema = est.instrucciones("casual_hombre", prendas, [], True)
    assert "SOBRECAMISA" in sistema and "superior (camisa)" in sistema and "calzado (sandalias)" in sistema
    _, ids = est.separar_outfit("OUTFIT: %s, %s, %s" % (polera["id"], camisa["id"], pant["id"]), prendas)
    assert ids == [polera["id"], camisa["id"], pant["id"]]                # camisa abierta sobre la polera
    _, ids = est.separar_outfit("OUTFIT: %s, %s" % (polera["id"], polera2["id"]), prendas)
    assert ids == [polera["id"]]                                       # dos poleras: no
    _, ids = est.separar_outfit("OUTFIT: %s, %s" % (polera["id"], formal["id"]), store.listar_prendas())
    assert ids == [polera["id"]]                                       # la camisa formal no va abierta encima
    assert "camisa_formal" in sistema and "CASUAL" in sistema
    _, ids = est.separar_outfit("OUTFIT: %s, %s, %s" % (polera["id"], camisa["id"], parka["id"]), prendas)
    assert ids == [polera["id"], camisa["id"]]                         # la sobrecamisa ocupa el lugar de la chaqueta
    _, ids = est.separar_outfit("OUTFIT: %s, %s, %s, %s" % (camisa["id"], traje["id"], pant["id"], saco["id"]), prendas)
    assert ids == [camisa["id"], traje["id"]]                          # el traje reemplaza pantalón y chaqueta
    assert est.abrochado_de("x\nOUTFIT: a, b | por fuera | camisa abierta") is False
    assert est.abrochado_de("x\nOUTFIT: a, b | abrochada") is True and est.abrochado_de("OUTFIT: a | por dentro") is None
    html = (ROOT / "static" / "armario.html").read_text(encoding="utf-8")
    js = (ROOT / "static" / "js" / "armario.js").read_text(encoding="utf-8")
    css = (ROOT / "static" / "css" / "armario.css").read_text(encoding="utf-8")
    assert "['traje', '🤵']" in js and "'conjunto-cinta'" in js and "casillerosDe" in js and "Abierta, encima de" in js
    assert "esCamisaCasual(p) && debajo" in js and "'camisa_formal'" in js
    assert ".tarjeta.conjunto" in css and 'data-chaqueta="cerrada"' in html


def test_precio_en_la_lista_de_deseos(A):
    """Las prendas de la lista de deseos pueden llevar precio (opcional) en CLP o USD: se ve en la tarjeta,
    se suma en «Comprar todo» y los estilistas lo consideran al aconsejar qué comprar."""
    store, _, _ = A
    from mcp_servers.armario import estilistas as est
    assert store.normalizar_precio("$29.990", "CLP") == 29990 and store.normalizar_precio("45,5", "USD") == 45.5
    assert store.normalizar_precio("1,234.50", "USD") == 1234.5 and store.normalizar_precio("", "CLP") is None
    assert store.normalizar_precio(0, "USD") is None
    with pytest.raises(ValueError):
        store.normalizar_precio("caro", "CLP")
    with pytest.raises(ValueError):
        store.normalizar_moneda("EUR")
    zap = store.guardar_prenda(_png(), "Zapatillas nuevas", "zapatos", deseo=True, precio="59.990", moneda="clp")
    assert (zap["precio"], zap["moneda"]) == (59990, "CLP")
    chaq = store.guardar_prenda(_png(), "Chaqueta de lino", "chaqueta", deseo=True, precio="85", moneda="USD")
    assert (chaq["precio"], chaq["moneda"]) == (85, "USD")
    sin = store.guardar_prenda(_png(), "Polera", "polera", deseo=True)
    assert sin["precio"] is None and sin["moneda"] == ""
    # cambiar y quitar el precio
    assert store.actualizar_prenda(sin["id"], precio="12.500")["precio"] == 12500
    assert store.actualizar_prenda(sin["id"], moneda="USD")["moneda"] == "USD"      # solo la moneda
    assert store.actualizar_prenda(sin["id"], precio=0)["precio"] is None
    sistema = est.instrucciones("casual_hombre", store.listar_prendas(), [], True)
    assert "precio $59.990 CLP" in sistema and "precio US$85" in sistema and "presupuesto" in sistema
    html = (ROOT / "static" / "armario.html").read_text(encoding="utf-8")
    js = (ROOT / "static" / "js" / "armario.js").read_text(encoding="utf-8")
    assert 'id="modal-precio"' in html and 'id="deseos-total"' in html and 'name="precio"' in html
    assert "function pintarTotalDeseos" in js and "Ponerle precio" in js and "'tarjeta-precio'" in js


def test_tonos_medidos_de_la_foto(A):
    """Los tonos reales de cada prenda se miden de su recorte (sin fondo, en el equipo) y van a los
    estilistas con la parte que ocupa cada uno; las prendas guardadas antes se miden la primera vez."""
    store, _, _ = A
    from mcp_servers.armario import estilistas as est
    im = Image.new("RGBA", (100, 100), (0, 0, 0, 0))
    for x in range(10, 90):
        for y in range(10, 90):
            im.putpixel((x, y), (25, 35, 70, 255) if y < 66 else (245, 245, 242, 255))   # azul marino con franja blanca
    buf = io.BytesIO(); im.save(buf, "PNG")
    p = store.guardar_prenda(buf.getvalue(), "Polera rayada", "polera", color="azul")
    tonos = p["paleta"]
    assert [t["nombre"] for t in tonos] == ["azul marino", "blanco"] and 65 <= tonos[0]["pct"] <= 75
    assert tonos[0]["hex"].startswith("#") and sum(t["pct"] for t in tonos) >= 95
    assert store.nombre_color((119, 114, 88)) in ("caqui", "verde militar")       # un verde apagado no es «gris»
    assert store.nombre_color((63, 31, 36)) == "vino"
    # una prenda de antes, sin tonos: se miden al listar
    with store._conn() as c:
        c.execute("UPDATE prendas SET paleta = '' WHERE id = ?", (p["id"],))
    assert store.listar_prendas()[0]["paleta"] == tonos
    linea = est.instrucciones("casual_hombre", store.listar_prendas(), [], True)
    assert "tonos: azul marino" in linea and "blanco" in linea and "COLORES:" in linea
    lisa = store.guardar_prenda(_png((20, 20, 22), alpha=True), "Polera negra", "polera")
    assert [t["nombre"] for t in lisa["paleta"]] == ["negro"]


def test_pantalon_bermuda_falda_y_calza(A, monkeypatch):
    """«Parte de abajo» se divide en pantalón, bermuda/short, falda y calza. Los largos (pantalón, calza)
    los termina FLUX.1 Kontext con la prenda de referencia, porque Leffa los deja a la altura de la rodilla."""
    store, tryon, llamadas = A
    cases = {
        ("Pantalón marrón", "inferior"): "pantalon", ("Bermuda de lino", "inferior"): "bermuda",
        ("Lo que sea", "bermuda"): "bermuda", ("Jeans", "parte de abajo"): "pantalon",
        ("Pollera plisada", "inferior"): "falda", ("Calzas negras", "inferior"): "calza",
        ("Short deportivo", "pantalon corto"): "bermuda", ("Prenda", "falda"): "falda",
    }
    for (nombre, cat), tipo in cases.items():
        p = store.guardar_prenda(_png(), nombre, cat)
        assert p["categoria"] == "inferior" and p["tipo"] == tipo, (nombre, cat, p["tipo"])
    sin_nombre = store.guardar_prenda(_png(), "", "calza")
    assert sin_nombre["nombre"] == "Calza / leggings" and sin_nombre["nombre_categoria"] == "Calza / leggings"
    polera = store.guardar_prenda(_png(), "Polera", "polera")
    assert polera["tipo"] == "polera" and polera["nombre_categoria"] == "Polera / top"
    # bases de antes: sin tipo guardado, se adivina por el nombre
    vieja = store.guardar_prenda(_png(), "Bermuda vieja", "inferior")
    with store._conn() as c:
        c.execute("UPDATE prendas SET tipo = '' WHERE id = ?", (vieja["id"],))
    assert store.obtener_prenda(vieja["id"])["tipo"] == "bermuda"
    # cambiar el tipo
    pant = store.guardar_prenda(_png(), "Pantalón marrón", "inferior")
    assert store.actualizar_prenda(pant["id"], tipo="bermuda")["tipo"] == "bermuda"
    assert store.actualizar_prenda(pant["id"], categoria="calza")["tipo"] == "calza"
    assert store.actualizar_prenda(pant["id"], tipo="pantalon")["tipo"] == "pantalon"
    with pytest.raises(ValueError):                                  # una falda no es un tipo de polera
        store.actualizar_prenda(polera["id"], tipo="falda")
    with pytest.raises(ValueError):
        store.actualizar_prenda(pant["id"], tipo="capa")
    assert store.estado()["tipos_abajo"]["pantalon"]["largo"] is True
    assert store.estado()["tipos_abajo"]["bermuda"]["largo"] is False

    store.definir_avatar(_png((220, 200, 180), (90, 240)))
    pedidos = []

    class FalsoKontext:
        def predict(self, imagen, prompt, *a, **k):
            pedidos.append((imagen, prompt))
            with Image.open(imagen) as im:
                ancho = im.size
            salida = store.base_dir() / ("kontext_%d.png" % len(pedidos))
            Image.new("RGB", ancho, (0, 0, 200)).save(salida)
            return str(salida)

    import types
    monkeypatch.setitem(sys.modules, "gradio_client", types.SimpleNamespace(handle_file=lambda x: x))
    monkeypatch.setattr(tryon, "_cliente", lambda space: FalsoKontext())
    corto = tryon.probar([polera["id"], vieja["id"]], fondo_limpio=False)
    assert not pedidos and "Kontext" not in corto["modelo"]           # la bermuda queda como la viste Leffa
    largo = tryon.probar([polera["id"], pant["id"]], fondo_limpio=False)
    assert len(pedidos) == 1 and "Kontext" in largo["modelo"] and not largo["aviso"]
    entrada, prompt = pedidos[0]
    assert "full-length trousers" in prompt and "ankles" in prompt and "tucked" not in prompt
    with Image.open(largo["ruta"]) as im:
        alto_w, alto_h = im.size
    assert alto_w < alto_h                                            # se recortó el panel de referencia
    assert tryon.probar([polera["id"], pant["id"]], fondo_limpio=False)["desde_cache"] and len(pedidos) == 1
    dentro = tryon.probar([polera["id"], pant["id"]], fondo_limpio=False, por_dentro=True)
    assert len(pedidos) == 2 and "tucked into the waistband" in pedidos[1][1]   # una sola pasada para ambas
    store.actualizar_prenda(pant["id"], tipo="bermuda")
    tryon.probar([polera["id"], pant["id"]], fondo_limpio=False)
    assert len(pedidos) == 2                                          # ahora es corto: sin alargar
    js = (ROOT / "static" / "js" / "armario.js").read_text(encoding="utf-8")
    assert "ORDEN_TIPOS = ['pantalon', 'bermuda', 'falda', 'calza']" in js and "cambiarTipo" in js
    assert 'id="btn-tipo"' in (ROOT / "static" / "armario.html").read_text(encoding="utf-8")


def test_tus_propios_spaces(A, monkeypatch):
    """Con tus Spaces (duplicados privados) las fotos no van a Spaces de terceros; RUFFS revisa que el
    Space sea tuyo, privado y con GPU, y con «solo mis Spaces» nunca usa uno público."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    store, tryon, _ = A
    for v in ("HF_TOKEN", "HUGGINGFACE_TOKEN", "RUFFS_ARMARIO_LEFFA", "RUFFS_ARMARIO_KONTEXT", "RUFFS_ARMARIO_IDM"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("AUTH_ENABLED", "false")
    assert store.normalizar_space("https://huggingface.co/spaces/kev/Leffa/") == "kev/Leffa"
    assert store.normalizar_space("https://kev-leffa.hf.space") == "kev/leffa"
    with pytest.raises(ValueError):
        store.normalizar_space("Leffa")
    assert store.space_de("leffa") == ("franciszzj/Leffa", False) and store.solo_mis_spaces() is False

    sys.modules.pop("routes.armario_routes", None)
    rutas = importlib.import_module("routes.armario_routes")
    app = FastAPI()
    app.include_router(rutas.setup_armario_routes())
    c = TestClient(app)
    assert c.post("/api/armario/spaces", json={"rol": "leffa", "space": "kev/Leffa"}).status_code == 400   # sin cuenta
    store.guardar_hf("hf_" + "A1b2C3d4" * 4, "kev")
    respuestas = {
        "kev/Leffa": {"author": "kev", "private": True, "runtime": {"stage": "RUNNING", "hardware": {"current": "zero-a10g"}}},
        "kev/Kontext": {"author": "kev", "private": False, "runtime": {"stage": "RUNNING", "hardware": {"current": "cpu-basic"}}},
    }

    class Resp:
        def __init__(self, d):
            self.status_code, self._d, self.content = (200, d, b"x") if d else (404, {}, b"")

        def json(self):
            return self._d

    import httpx
    monkeypatch.setattr(httpx, "get", lambda url, **k: Resp(respuestas.get(url.rsplit("/spaces/", 1)[1])))
    ok = c.post("/api/armario/spaces", json={"rol": "leffa", "space": "https://huggingface.co/spaces/kev/Leffa"}).json()
    assert ok["revision"]["avisos"] == [] and ok["spaces"] == {"leffa": "kev/Leffa"} and ok["solo_mis_spaces"] is True
    mal = c.post("/api/armario/spaces", json={"rol": "kontext", "space": "kev/Kontext"}).json()
    assert any("público" in a for a in mal["revision"]["avisos"]) and any("sin GPU" in a for a in mal["revision"]["avisos"])
    assert c.post("/api/armario/spaces", json={"rol": "kontext", "space": "otro/NoExiste"}).status_code == 400
    respuestas["ajeno/Leffa"] = {"author": "ajeno", "private": False, "runtime": {"hardware": {"current": "zero-a10g"}}}
    r = c.post("/api/armario/spaces", json={"rol": "leffa", "space": "ajeno/Leffa"})
    assert r.status_code == 400 and "no de tu cuenta" in r.json()["detail"]      # de otro: no se guarda
    assert store.space_de("leffa") == ("kev/Leffa", True)

    usados = []

    class Falso:
        def __init__(self, space):
            self.space = space

        def predict(self, *a, **k):
            usados.append(self.space)
            if self.space == "kev/Leffa" and k.get("api_name") == "/romper":
                raise RuntimeError("dormido")
            return "ok"

    monkeypatch.setattr(tryon, "_cliente", lambda space: Falso(space))
    assert tryon._predict("leffa", 1, api_name="/x") == "ok" and usados == ["kev/Leffa"]
    with pytest.raises(tryon.ErrorProbador, match="no tienes tu propio Space de IDM"):
        tryon._predict("idm", 1, api_name="/x")                      # solo mis Spaces: el público no se toca
    with pytest.raises(RuntimeError):
        tryon._predict("leffa", api_name="/romper")                   # tu Space falló y no hay respaldo
    assert usados.count("franciszzj/Leffa") == 0
    assert c.post("/api/armario/spaces/solo", json={"solo": False}).json()["solo_mis_spaces"] is False
    assert tryon._predict("leffa", api_name="/romper") == "ok" and usados[-1] == "franciszzj/Leffa"   # respaldo permitido
    assert tryon._predict("idm", 1, api_name="/x") == "ok" and usados[-1] == "yisol/IDM-VTON"
    assert c.post("/api/armario/spaces", json={"rol": "leffa", "space": ""}).json()["spaces"] == {"kontext": "kev/Kontext"}
    html = (ROOT / "static" / "armario.html").read_text(encoding="utf-8")
    assert 'id="hf-spaces"' in html and "?duplicate=true" in html


def test_vista_realista_sin_limite_de_45_s():
    """La vista realista tarda minutos: el límite general de 45 s la cortaba la primera vez."""
    import re
    texto = (Path(__file__).resolve().parents[1] / "app.py").read_text(encoding="utf-8")
    bloque = re.search(r"_TIMEOUT_EXEMPT_PREFIXES = \((.*?)\n\)", texto, re.S).group(1)
    for ruta in ("/api/armario/probar", "/api/armario/prendas", "/api/armario/avatar", "/api/armario/chat"):
        assert '"%s"' % ruta in bloque


def test_chaqueta_abierta_o_abrochada(A, monkeypatch):
    """Con chaqueta, abrigo o polerón, la vista realista la puede dejar abierta o abrochada (una pasada de
    FLUX.1 Kontext); sin elegir queda como la viste el probador. Se guarda en el outfit y va en caché aparte.
    Al poner accesorios con IA se le recuerda cómo va la polera y la chaqueta, para que no las cambie."""
    store, tryon, vistos = A
    polera = store.guardar_prenda(_png(), "Polera blanca", "polera")
    bermuda = store.guardar_prenda(_png(), "Bermuda beige", "bermuda")
    pantalon = store.guardar_prenda(_png(), "Pantalón burdeo", "pantalon")
    chaqueta = store.guardar_prenda(_png(), "Blazer azul", "blazer")
    reloj = store.guardar_prenda(_png(), "Reloj", "reloj")
    assert store.puede_abrochar([polera, chaqueta]) and not store.puede_abrochar([polera, bermuda])
    store.definir_avatar(_png((220, 200, 180), (90, 240)))
    pedidos = []

    class FalsoKontext:
        def predict(self, imagen, prompt, *a, **k):
            pedidos.append(prompt)
            with Image.open(imagen) as im:
                tam = im.size
            salida = store.base_dir() / ("kontext_%d.png" % len(pedidos))
            Image.new("RGB", tam, (0, 0, 200)).save(salida)
            return str(salida)

    import types
    monkeypatch.setitem(sys.modules, "gradio_client", types.SimpleNamespace(handle_file=lambda x: x))
    monkeypatch.setattr(tryon, "_cliente", lambda space: FalsoKontext())
    ids = [polera["id"], bermuda["id"], chaqueta["id"]]
    tal_cual = tryon.probar(ids, fondo_limpio=False)
    assert tal_cual["abrochado"] is None and not pedidos
    cerrada = tryon.probar(ids, fondo_limpio=False, abrochado=True)
    assert cerrada["abrochado"] is True and len(pedidos) == 1 and "Kontext" in cerrada["modelo"]
    assert pedidos[-1].startswith("Close the person's outer jacket") and "tuck" not in pedidos[-1].lower()
    abierta = tryon.probar(ids, fondo_limpio=False, abrochado=False)
    assert abierta["abrochado"] is False and pedidos[-1].startswith("Open the person's outer jacket")
    assert len({tal_cual["clave"], cerrada["clave"], abierta["clave"]}) == 3
    assert tryon.probar(ids, fondo_limpio=False, abrochado=True)["desde_cache"] and len(pedidos) == 2
    # polera por dentro y chaqueta abrochada: una sola pasada con las dos cosas
    tryon.probar(ids, fondo_limpio=False, abrochado=True, por_dentro=True)
    assert len(pedidos) == 3 and "Tuck" in pedidos[-1] and "Close the person's outer jacket" in pedidos[-1]
    # con pantalón largo va en la misma pasada que lo alarga
    tryon.probar([polera["id"], pantalon["id"], chaqueta["id"]], fondo_limpio=False, abrochado=False)
    assert len(pedidos) == 4 and "too short" in pedidos[-1] and "Open the person's outer jacket" in pedidos[-1]
    # sin chaqueta no aplica
    sin = tryon.probar([polera["id"], bermuda["id"]], fondo_limpio=False, abrochado=True)
    assert sin["abrochado"] is None and len(pedidos) == 4

    # accesorios con IA: se recuerda la polera por fuera y la chaqueta abierta
    tryon.probar(ids + [reloj["id"]], fondo_limpio=False, abrochado=False, accesorios_ia=True)
    assert "untucked" in pedidos[-1] and "jacket or coat still worn open" in pedidos[-1]
    tryon.probar([polera["id"], bermuda["id"], reloj["id"]], fondo_limpio=False, por_dentro=True,
                 accesorios_ia=True)
    assert "still tucked" in pedidos[-1] and "jacket" not in pedidos[-1]

    o = store.guardar_outfit("Oficina", ids, abrochado=True)
    assert store.obtener_outfit(o["id"])["abrochado"] is True
    assert store.guardar_outfit("Abierta", ids, abrochado=False)["abrochado"] is False
    assert store.guardar_outfit("Como en la foto", ids)["abrochado"] is None
    assert store.guardar_outfit("Sin chaqueta", [polera["id"]], abrochado=True)["abrochado"] is None


def test_vista_realista_con_la_generacion_de_imagenes(A, monkeypatch):
    """Con una API key de imágenes, la vista realista se hace de una pasada con todas las prendas: 2 poses,
    con lo que costó (se guarda y queda en el outfit). Las instrucciones dicen cómo va la polera y la
    chaqueta. Sin saldo, un mensaje claro; con «auto» y sin key, Hugging Face."""
    store, tryon, vistos = A
    gen = tryon.generador
    polera = store.guardar_prenda(_png(), "Polera rayas", "polera")
    pantalon = store.guardar_prenda(_png(), "Pantalón negro", "pantalon")
    chaqueta = store.guardar_prenda(_png(), "Bomber café", "chaqueta")
    cinturon = store.guardar_prenda(_png(), "Cinturón cognac", "cinturon")
    reloj = store.guardar_prenda(_png(), "Reloj café", "reloj")
    store.definir_avatar(_png((220, 200, 180), (90, 240)))
    ids = [chaqueta["id"], reloj["id"], polera["id"], pantalon["id"], cinturon["id"]]
    pedidos = []

    async def falso_editar(prompt, imagenes, modelo, proporcion):
        pedidos.append({"prompt": prompt, "n": len(imagenes), "modelo": modelo, "proporcion": proporcion})
        buf = io.BytesIO()
        Image.new("RGB", (60, 90), (len(pedidos) * 40, 0, 0)).save(buf, "PNG")
        return buf.getvalue(), modelo, 0.05

    monkeypatch.setattr(gen, "disponible", lambda modelo: (True, ""))
    monkeypatch.setattr(gen, "_editar", falso_editar)
    r = tryon.probar(ids, por_dentro=False, abrochado=False)
    assert r["motor"] == "ruffs" and not vistos and len(pedidos) == 2 and len(r["urls"]) == 2
    assert abs(r["costo_usd"] - 0.10) < 1e-9 and r["modelo"] == "Nano Banana 3" and not r["desde_cache"]
    assert all(p["n"] == 6 and p["modelo"] == "google/gemini-nano-banana-3" for p in pedidos)
    pr = pedidos[0]["prompt"]
    assert "untucked" in pr and "worn open" in pr and "one shoe on each foot" not in pr     # no hay zapatos
    assert "left wrist" in pr and "image 2: «Pantalón negro»" in pr                          # de abajo hacia arriba
    assert pedidos[0]["prompt"] != pedidos[1]["prompt"]                                       # dos poses distintas
    assert all((store.base_dir() / "resultados" / u.rsplit("/", 1)[1]).is_file() for u in r["urls"])
    # la misma combinación sale de la caché, sin volver a cobrar
    again = tryon.probar(ids, por_dentro=False, abrochado=False)
    assert again["desde_cache"] and len(pedidos) == 2 and again["urls"] == r["urls"] and again["costo_usd"] == r["costo_usd"]
    # por dentro y abrochada: otra foto, con esas instrucciones
    otra = tryon.probar(ids, por_dentro=True, abrochado=True)
    assert len(pedidos) == 4 and "neatly tucked" in pedidos[-1]["prompt"] and "closed" in pedidos[-1]["prompt"]
    assert "buckle is visible" in pedidos[-1]["prompt"] and otra["clave"] != r["clave"]
    assert abs(store.gasto_total_usd() - 0.20) < 1e-9 and abs(store.vista_realista()["gasto_total_usd"] - 0.20) < 1e-9
    # el outfit guarda las poses y lo que costó
    o = store.guardar_outfit("Bomber", ids, r["url"].rsplit("/", 1)[1], abrochado=False)
    assert o["urls"] == r["urls"] and abs(o["costo_usd"] - 0.10) < 1e-9

    # una pose falla: sale la otra, con aviso
    async def a_medias(prompt, imagenes, modelo, proporcion):
        if "walking" in prompt:
            raise RuntimeError("El proveedor respondió 500: error")
        return await falso_editar(prompt, imagenes, modelo, proporcion)
    monkeypatch.setattr(gen, "_editar", a_medias)
    media = tryon.probar([polera["id"], pantalon["id"]], usar_cache=False)
    assert len(media["urls"]) == 1 and "1 de 2" in media["aviso"]

    # sin saldo: mensaje claro
    async def sin_saldo(*a):
        raise RuntimeError("El proveedor respondió 402: This request would exceed your available credits")
    monkeypatch.setattr(gen, "_editar", sin_saldo)
    with pytest.raises(tryon.ErrorProbador, match="saldo"):
        tryon.probar([polera["id"]], usar_cache=False)

    # motor elegido: Hugging Face aunque haya key; «ruffs» sin key → error; «auto» sin key → Hugging Face
    store.poner_vista_realista(motor="hf")
    vistos.clear()
    hf = tryon.probar([polera["id"]], fondo_limpio=False)
    assert hf["motor"] == "hf" and vistos == ["upper_body"] and hf["costo_usd"] == 0
    store.poner_vista_realista(motor="ruffs", modelo="google/gemini-3.1-flash-lite-image")
    assert store.vista_realista()["modelo"] == "google/gemini-3.1-flash-lite-image"
    monkeypatch.setattr(gen, "disponible", lambda modelo: (False, "No encontré un modelo de imágenes."))
    with pytest.raises(tryon.ErrorProbador, match="generación de imágenes"):
        tryon.probar([polera["id"]])
    store.poner_vista_realista(motor="auto")
    assert tryon.probar([polera["id"]], fondo_limpio=False)["motor"] == "hf"
    with pytest.raises(ValueError):
        store.poner_vista_realista(motor="otro")


def test_lista_de_deseos(A):
    """La ropa que aún no tienes va a «Mi lista de deseos»: no cuenta como closet (ni para los estilistas,
    salvo como lista aparte), te la puedes probar igual y se pasa al armario cuando la compras."""
    store, tryon, vistos = A
    from mcp_servers.armario import estilistas as est
    polera = store.guardar_prenda(_png(), "Polera blanca", "polera")
    deseo = store.guardar_prenda(_png(), "Blazer verde", "blazer", deseo=True)
    assert deseo["deseo"] is True and polera["deseo"] is False
    assert [p["id"] for p in store.listar_prendas(deseo=False)] == [polera["id"]]
    assert [p["id"] for p in store.listar_prendas(deseo=True)] == [deseo["id"]]
    assert len(store.listar_prendas()) == 2 and len(store.listar_prendas("abrigo", deseo=True)) == 1
    # los estilistas ven el closet y, aparte, la lista de deseos
    instr = est.instrucciones(est.listar()[0]["id"], store.listar_prendas(), [], True)
    closet = instr.split("EL CLOSET DEL USUARIO")[1].split("LISTA DE DESEOS")[0]
    assert "Polera blanca" in closet and "Blazer verde" not in closet
    assert "SU LISTA DE DESEOS" in instr and "Blazer verde" in instr.split("SU LISTA DE DESEOS")[1]
    sin = est.instrucciones(est.listar()[0]["id"], [polera], [], True)
    assert "LISTA DE DESEOS" not in sin
    # se la puede probar igual (vista realista)
    store.definir_avatar(_png((220, 200, 180), (90, 240)))
    assert tryon.probar([polera["id"], deseo["id"]], fondo_limpio=False)["motor"] == "hf"
    # la compró: pasa al armario
    assert store.actualizar_prenda(deseo["id"], deseo=False)["deseo"] is False
    assert len(store.listar_prendas(deseo=True)) == 0

    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    sys.modules.pop("routes.armario_routes", None)
    rutas = importlib.import_module("routes.armario_routes")
    app = FastAPI()
    app.include_router(rutas.setup_armario_routes())
    c = TestClient(app)
    r = c.post("/api/armario/prendas", data={"nombre": "Zapatillas", "categoria": "zapatillas", "deseo": "true"},
               files={"archivo": ("z.png", _png(), "image/png")})
    assert r.status_code == 200 and r.json()["deseo"] is True
    assert c.patch("/api/armario/prendas/" + r.json()["id"], json={"deseo": False}).json()["deseo"] is False
    normal = c.post("/api/armario/prendas", data={"categoria": "polera"}, files={"archivo": ("p.png", _png(), "image/png")})
    assert normal.json()["deseo"] is False
    estado = c.get("/api/armario/estado").json()
    assert all("deseo" in p for p in estado["prendas"])

    # herramientas MCP: ver_armario separa la lista; mover_prenda la pasa al armario o a la lista
    from mcp_servers.armario import server
    otra = store.guardar_prenda(_png(), "Gorro rojo", "gorro", deseo=True)
    vista = json.loads(server.ver_armario().split("\n", 1)[-1] if not server.ver_armario().startswith("{") else server.ver_armario())
    assert otra["id"] in [p["id"] for p in vista["lista_de_deseos"]]
    assert otra["id"] not in [p["id"] for p in vista["prendas"]]
    assert "su armario" in server.mover_prenda(otra["id"], "armario")
    assert "lista de deseos" in server.mover_prenda(otra["id"], "deseos")
    assert server.mover_prenda(otra["id"], "basura").startswith("Error")
