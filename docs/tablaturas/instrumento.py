"""Modela y renderiza la guitarra o el bajo de RUFFS (solo CPU) y guarda dónde cae cada cuerda y traste.
blender -b --factory-startup -P instrumento.py -- guitarra|bajo salida.png ancho muestras"""
import json
import math
import sys

import bpy
import numpy as np
from mathutils import Matrix, Vector

CUAL, SALIDA, ANCHO, MUESTRAS = sys.argv[sys.argv.index("--") + 1:][:4]
ANCHO, MUESTRAS = int(ANCHO), int(MUESTRAS)
BAJO = CUAL == "bajo"
L = 86.4 if BAJO else 64.8                       # escala, cm
NC = 4 if BAJO else 6
NT = 24
W0, W1 = (4.7, 7.0) if BAJO else (5.3, 6.9)
SEP0, SEP1 = (3.7, 6.2) if BAJO else (4.45, 6.25)
GROSOR = [0.26, 0.21, 0.165, 0.125] if BAJO else [0.125, 0.1, 0.08, 0.062, 0.052, 0.045]   # de grave a aguda

bpy.ops.wm.read_factory_settings(use_empty=True)
esc = bpy.context.scene


def traste(n):
    return L * (1 - 2 ** (-n / 12))


X24 = traste(24)


def ancho(x):
    return W0 + (W1 - W0) * x / X24


def y_cuerda(c, x):
    """c = 0 la más grave (abajo a la izquierda en pantalla) … NC-1 la más aguda."""
    s = SEP0 + (SEP1 - SEP0) * x / L
    return (c / (NC - 1) - 0.5) * s


# ── materiales ───────────────────────────────────────────────────────────────
def lin(h):
    v = [int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    return [(c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4) for c in v] + [1]


def mat(nombre, color, rug=0.4, metal=0.0, capa=0.0, **k):
    m = bpy.data.materials.new(nombre)
    m.use_nodes = True
    b = m.node_tree.nodes["Principled BSDF"]
    b.inputs["Base Color"].default_value = lin(color)
    b.inputs["Roughness"].default_value = rug
    b.inputs["Metallic"].default_value = metal
    b.inputs["Coat Weight"].default_value = capa
    b.inputs["Coat Roughness"].default_value = 0.12
    for a, v in k.items():
        b.inputs[a].default_value = v
    return m


def madera(nombre, c1, c2, c3, rug, capa, escala=1.0):
    m = mat(nombre, c1, rug, 0, capa)
    t = m.node_tree
    n, e, b = t.nodes, t.links, t.nodes["Principled BSDF"]
    co = n.new("ShaderNodeTexCoord")
    mp = n.new("ShaderNodeMapping")
    mp.inputs["Scale"].default_value = (0.045 * escala, 1.15 * escala, 1.15 * escala)
    a = n.new("ShaderNodeTexNoise")
    a.inputs["Scale"].default_value, a.inputs["Detail"].default_value, a.inputs["Distortion"].default_value = 2.2, 8, 0.5
    f = n.new("ShaderNodeTexNoise")
    f.inputs["Scale"].default_value, f.inputs["Detail"].default_value = 16, 6
    r = n.new("ShaderNodeValToRGB")
    r.color_ramp.elements[0].position, r.color_ramp.elements[0].color = 0.28, lin(c2)
    r.color_ramp.elements[1].position, r.color_ramp.elements[1].color = 0.72, lin(c1)
    x = r.color_ramp.elements.new(0.5)
    x.color = lin(c3)
    mx = n.new("ShaderNodeMix")
    mx.data_type, mx.blend_type = "RGBA", "MULTIPLY"
    mx.inputs["Factor"].default_value = 0.22
    e.new(co.outputs["Object"], mp.inputs["Vector"])
    e.new(mp.outputs["Vector"], a.inputs["Vector"])
    e.new(mp.outputs["Vector"], f.inputs["Vector"])
    e.new(a.outputs["Fac"], r.inputs["Fac"])
    e.new(r.outputs["Color"], mx.inputs[6])
    e.new(f.outputs["Fac"], mx.inputs[7])
    e.new(mx.outputs[2], b.inputs["Base Color"])
    return m


if BAJO:
    M_DIAP = madera("palisandro", "#6b3d26", "#3a1f14", "#532d1c", 0.45, 0.2)
    M_MAST = madera("arce", "#cf9148", "#a9692c", "#bd7d3a", 0.38, 0.4)
    M_CUERPO = mat("laca", "#1f8583", 0.28, 0.25, 1.0)
    M_GOLPE = mat("golpeador", "#15161f", 0.3, 0, 0.6)
    M_PUNTO = mat("nacar", "#f1ece0", 0.25, 0, 0.6)
else:
    M_DIAP = madera("arce", "#e39a3e", "#bb6f22", "#d08832", 0.36, 0.5)
    M_MAST = madera("arce2", "#cf9148", "#a9692c", "#bd7d3a", 0.38, 0.4)
    M_CUERPO = mat("laca", "#6a48d0", 0.28, 0.25, 1.0)
    M_GOLPE = mat("golpeador", "#f2eff6", 0.3, 0, 0.6)
    M_PUNTO = mat("punto", "#1b1714", 0.4, 0, 0.3)
M_ACERO = mat("acero", "#d9dce4", 0.22, 1.0)
M_ENTOR = mat("entorchado", "#c9c3b8", 0.34, 1.0)
M_CROMO = mat("cromo", "#e6e8ee", 0.12, 1.0)
M_HUESO = mat("hueso", "#f3ead6", 0.4, 0, 0.3)
M_NEGRO = mat("negro", "#121218", 0.35, 0, 0.4)


def poner(o, m, suave=True):
    o.data.materials.clear()
    o.data.materials.append(m)
    if suave and o.type == "MESH":
        for p in o.data.polygons:
            p.use_smooth = True
    return o


def malla(nombre, v, c, m, suave=True):
    d = bpy.data.meshes.new(nombre)
    d.from_pydata([tuple(map(float, q)) for q in v], [], c)
    d.update()
    o = bpy.data.objects.new(nombre, d)
    esc.collection.objects.link(o)
    return poner(o, m, suave)


def cilindro(a, b, r, m, lados=20):
    a, b = Vector(a), Vector(b)
    bpy.ops.mesh.primitive_cylinder_add(radius=r, depth=(b - a).length, vertices=lados, location=(a + b) / 2)
    o = bpy.context.object
    o.rotation_euler = (b - a).to_track_quat("Z", "Y").to_euler()
    return poner(o, m)


def bisel(o, w, n=3):
    k = o.modifiers.new("b", "BEVEL")
    k.width, k.segments, k.limit_method = w, n, "ANGLE"
    o.modifiers.new("n", "WEIGHTED_NORMAL")
    return o


def caja(x, y, z, sx, sy, sz, m, b=0.12):
    bpy.ops.mesh.primitive_cube_add(size=1, location=(x, y, z))
    o = bpy.context.object
    o.scale = (sx, sy, sz)
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    return bisel(poner(o, m), b)


def suave_cerrada(P, n=14):
    """Curva cerrada de Catmull-Rom centrípeta; un punto con tercer valor 1 es una esquina."""
    out = []
    N = len(P)
    for i in range(N):
        p0, p1, p2, p3 = (np.array(P[(i + k) % N][:2], float) for k in (-1, 0, 1, 2))
        if len(P[i]) > 2:
            p0 = 2 * p1 - p2
        if len(P[(i + 1) % N]) > 2:
            p3 = 2 * p2 - p1
        t0 = 0
        t1 = t0 + max(1e-3, np.linalg.norm(p1 - p0)) ** 0.5
        t2 = t1 + max(1e-3, np.linalg.norm(p2 - p1)) ** 0.5
        t3 = t2 + max(1e-3, np.linalg.norm(p3 - p2)) ** 0.5
        for t in np.linspace(t1, t2, n, endpoint=False):
            a1 = (t1 - t) / (t1 - t0) * p0 + (t - t0) / (t1 - t0) * p1
            a2 = (t2 - t) / (t2 - t1) * p1 + (t - t1) / (t2 - t1) * p2
            a3 = (t3 - t) / (t3 - t2) * p2 + (t - t2) / (t3 - t2) * p3
            b1 = (t2 - t) / (t2 - t0) * a1 + (t - t0) / (t2 - t0) * a2
            b2 = (t3 - t) / (t3 - t1) * a2 + (t - t1) / (t3 - t1) * a3
            out.append((t2 - t) / (t2 - t1) * b1 + (t - t1) / (t2 - t1) * b2)
    return out


def placa(nombre, contorno, z, alto, b, m):
    c = bpy.data.curves.new(nombre, "CURVE")
    c.dimensions, c.fill_mode = "2D", "BOTH"
    c.extrude, c.bevel_depth, c.bevel_resolution = alto / 2 - b, b, 6
    s = c.splines.new("POLY")
    s.points.add(len(contorno) - 1)
    for q, p in zip(s.points, contorno):
        q.co = (p[0], p[1], 0, 1)
    s.use_cyclic_u = True
    o = bpy.data.objects.new(nombre, c)
    o.location.z = z
    esc.collection.objects.link(o)
    c.materials.append(m)
    return o


# ── diapasón y mástil ────────────────────────────────────────────────────────
XF = X24 + 0.9
v, c = [], []
xs = np.linspace(0, XF, 60)
radio = 30.0                                                  # el diapasón es levemente curvo
ny = 13


def z_diap(y, x):
    return -(y * y) / (2 * radio)


for x in xs:
    w = ancho(x) / 2
    for y in np.linspace(-w, w, ny):
        v.append((x, y, z_diap(y, x)))
    v += [(x, w, -0.62), (x, -w, -0.62)]
k = ny + 2
for i in range(len(xs) - 1):
    for j in range(k):
        a, b = i * k + j, i * k + (j + 1) % k
        c.append((a, a + k, b + k, b))
c += [tuple(range(k))[::-1], tuple(range((len(xs) - 1) * k, len(xs) * k))]
bisel(malla("diapason", v, [q[::-1] for q in c], M_DIAP), 0.07, 3)

v, c = [], []
m_ = 20
xs2 = np.linspace(-1.2, XF - 1.5, 50)
for x in xs2:
    w = ancho(max(x, 0)) / 2 - 0.02
    g = (2.0 if not BAJO else 2.2) + 0.25 * max(0, x) / X24
    for t in np.linspace(0, math.pi, m_):
        v.append((x, w * math.cos(t), -0.62 - g * math.sin(t) ** 0.8 * 0.92))
for i in range(len(xs2) - 1):
    for j in range(m_ - 1):
        a = i * m_ + j
        c.append((a, a + 1, a + m_ + 1, a + m_))
malla("mastil", v, c, M_MAST)

# trastes, puntos y cejuela
for n in range(1, NT + 1):
    x, w = traste(n), ancho(traste(n)) / 2 - 0.06
    pts = [(x, y, z_diap(y, x) + 0.045) for y in np.linspace(-w, w, 9)]
    cu = bpy.data.curves.new("t", "CURVE")
    cu.dimensions, cu.bevel_depth, cu.bevel_resolution = "3D", 0.125, 5
    cu.use_fill_caps = True
    s = cu.splines.new("POLY")
    s.points.add(8)
    for q, p in zip(s.points, pts):
        q.co = (*p, 1)
    o = bpy.data.objects.new("t", cu)
    esc.collection.objects.link(o)
    cu.materials.append(M_ACERO)
for n in (3, 5, 7, 9, 12, 15, 17, 19, 21, 24):
    x = (traste(n) + traste(n - 1)) / 2
    yy = [0] if n not in (12, 24) else [-ancho(x) * 0.26, ancho(x) * 0.26]
    for y in yy:
        cilindro((x, y, z_diap(y, x) - 0.1), (x, y, z_diap(y, x) + 0.012), 0.36 if not BAJO else 0.42, M_PUNTO, 40)
        cilindro((x, -ancho(x) / 2 - 0.012, -0.3), (x, -ancho(x) / 2 + 0.1, -0.3), 0.13, M_NEGRO if not BAJO else M_PUNTO, 24)
caja(-0.3, 0, -0.1, 0.6, W0, 0.95, M_HUESO, 0.08)

# ── pala ─────────────────────────────────────────────────────────────────────
h = W0 / 2
if BAJO:
    pala = [(-0.5, -h, 1), (-2.5, -h - 0.25), (-5, -4.1), (-10, -4.5), (-16, -4.2), (-20.5, -3.6), (-22.6, -1.7), (-21.4, 0.3),
            (-22.4, 2.0), (-20.2, 3.9), (-16, 4.3), (-10, 4.5), (-5, 4.1), (-2.5, h + 0.25), (-0.5, h, 1)]
    postes = [(-7.0, -2.55), (-14.5, -2.45), (-14.5, 2.45), (-7.0, 2.55)]
else:
    pala = [(-0.5, -h, 1), (-2.2, -h - 0.2), (-4.2, -3.9), (-8, -4.25), (-13, -3.9), (-16.4, -3.5), (-18.4, -1.8), (-17.2, 0.25),
            (-18.2, 1.9), (-16.2, 3.6), (-13, 3.9), (-8, 4.25), (-4.2, 3.9), (-2.2, h + 0.2), (-0.5, h, 1)]
    postes = [(-5.6, -2.5), (-9.8, -2.4), (-14.0, -2.25), (-14.0, 2.25), (-9.8, 2.4), (-5.6, 2.5)]
placa("pala", suave_cerrada(pala), -1.35, 1.5, 0.16, M_MAST)
for x, y in postes:
    s = 1 if y > 0 else -1
    g = 1.35 if BAJO else 1.0
    cilindro((x, y, -0.65), (x, y, -0.42), 0.62 * g, M_CROMO, 36)
    cilindro((x, y, -0.6), (x, y, 0.72), 0.3 * g, M_CROMO, 28)
    cilindro((x, y + s * 1.2, -1.5), (x, y + s * 2.9, -1.5), 0.16 * g, M_CROMO)
    o = caja(x, y + s * (3.5 if not BAJO else 4.0), -1.5, 1.5 * g, 1.25 * g, 0.55 * g, M_CROMO, 0.24)

# ── cuerdas ──────────────────────────────────────────────────────────────────
XP = L + 0.4
for i in range(NC):
    r = GROSOR[i] / 2 * (1.0 if BAJO else 1.15)
    px, py = postes[i]
    alt = 0.27 + r
    P = [(px, py + (0.3 if py < 0 else -0.3), 0.1), (-0.55, y_cuerda(i, 0), 0.3), (0, y_cuerda(i, 0), alt - 0.05),
         (XP, y_cuerda(i, L), 1.05), (XP + 2.2, y_cuerda(i, L), 0.3)]
    cu = bpy.data.curves.new("c", "CURVE")
    cu.dimensions, cu.bevel_depth, cu.bevel_resolution = "3D", r, 4
    s = cu.splines.new("POLY")
    s.points.add(len(P) - 1)
    for q, p in zip(s.points, P):
        q.co = (*p, 1)
    o = bpy.data.objects.new("c", cu)
    esc.collection.objects.link(o)
    cu.materials.append(M_ENTOR if i < (4 if BAJO else 3) else M_ACERO)

# ── cuerpo ───────────────────────────────────────────────────────────────────
e = L / 64.8
b0 = X24 - 2.0
if BAJO:
    cuerpo = [(b0 + 1, -3.3, 1), (b0 - 1.0, -6.0), (b0 - 7.5, -9.2), (b0 - 12.5, -12.0), (b0 - 11.5, -14.6), (b0 - 4, -14.3), (b0 + 6, -12.0),
              (b0 + 15, -12.4), (b0 + 25, -15.8), (b0 + 35, -16.2), (b0 + 42.5, -11), (b0 + 44.3, -2), (b0 + 42.5, 7), (b0 + 37, 14.2),
              (b0 + 28, 16.2), (b0 + 18, 13.2), (b0 + 9, 11.3), (b0 + 1, 12.8), (b0 - 5.5, 13.2), (b0 - 6.0, 10.8), (b0 - 1.2, 6.5), (b0 + 1, 3.3, 1)]
    golpe = [(b0 + 2.5, 3.6, 1), (b0 - 0.5, 7.6), (b0 - 2.8, 10.8), (b0 + 3, 10.6), (b0 + 10, 9.4), (b0 + 18, 10.6), (b0 + 23, 10.0), (b0 + 21, 5.5),
             (b0 + 15, 4.6), (b0 + 14, -4.6), (b0 + 9, -6.8), (b0 + 2.5, -5.4, 1)]
    pastillas = [(b0 + 10.5, 8.2, 2.6), (b0 + 20.5, 8.2, 2.6)]
    perillas = [(b0 + 31, 8.6), (b0 + 35, 6.9), (b0 + 38, 3.8)]
else:
    cuerpo = [(b0 + 1, -3.0, 1), (b0 - 0.6, -5.4), (b0 - 4.6, -8.6), (b0 - 8.3, -11.6), (b0 - 7.2, -14.2), (b0 - 1.0, -13.8), (b0 + 6, -11.6),
              (b0 + 13, -11.9), (b0 + 21, -15.4), (b0 + 29, -16.2), (b0 + 35.8, -11.5), (b0 + 37.8, -2.5), (b0 + 36.2, 6.5), (b0 + 31, 14.0),
              (b0 + 23, 16.1), (b0 + 14.5, 12.8), (b0 + 7.5, 11.0), (b0 + 1, 12.4), (b0 - 4.0, 13.0), (b0 - 4.6, 10.4), (b0 - 0.8, 6.0), (b0 + 1, 3.0, 1)]
    golpe = [(b0 + 2.6, 3.3, 1), (b0 + 0.6, 7.4), (b0 - 1.4, 10.7), (b0 + 3, 10.0), (b0 + 8, 9.2), (b0 + 15, 10.9), (b0 + 23, 14.0), (b0 + 28.5, 12.6),
             (b0 + 27.5, 7.8), (b0 + 20, 5.0), (b0 + 18.3, -4.6), (b0 + 12, -7.4), (b0 + 2.6, -5.6, 1)]
    pastillas = [(b0 + 5.4, 7.0, 3.4), (b0 + 15.3, 7.2, 3.4)]
    perillas = [(b0 + 22.5, 9.0), (b0 + 26.3, 10.4)]
placa("cuerpo", suave_cerrada(cuerpo), -3.05, 4.4, 1.0, M_CUERPO)
Z = -0.85
placa("golpeador", suave_cerrada(golpe), Z + 0.1, 0.24, 0.06, M_GOLPE)
for x, ly, lx in pastillas:
    caja(x, 0, Z + 0.45, lx + 0.7, ly + 1.5, 0.5, M_NEGRO if not BAJO else M_CROMO, 0.14)
    caja(x, 0, Z + 0.72, lx, ly, 0.5, M_CROMO if not BAJO else M_NEGRO, 0.16)
    for i in range(NC):
        for dx in (-lx / 4, lx / 4):
            cilindro((x + dx, y_cuerda(i, x), Z + 0.9), (x + dx, y_cuerda(i, x), Z + 1.02), 0.24, M_ACERO if BAJO else M_NEGRO, 24)
caja(XP + 1.2, 0, Z + 0.3, 4.2, 7.6 if not BAJO else 8.2, 0.5, M_CROMO, 0.14)
for i in range(NC):
    caja(XP + 0.9, y_cuerda(i, L), Z + 0.95, 2.2, 0.8 if not BAJO else 1.2, 0.8, M_ACERO, 0.1)
for x, y in perillas:
    cilindro((x, y, Z), (x, y, Z + 1.5), 1.05, M_CROMO if BAJO else M_NEGRO, 48)
    bisel(bpy.context.object, 0.16)
if not BAJO:
    cilindro((b0 + 11.5, 8.6, Z), (b0 + 10.9, 8.9, Z + 1.9), 0.16, M_CROMO)

# ── cámara: el mástil cruza en diagonal, de arriba a la izquierda a abajo a la derecha ──
ANG = math.radians(52)
centro = Vector(((-20 * e + L + 17 * e) / 2, 0, -1.0))
D = 420 * e
haz = Vector((0.16, -0.50, 0.86)).normalized()                     # se ve el canto del lado grave
pos = centro + haz * D
fz = haz                                                            # eje z de la cámara (hacia atrás)
ex = (Vector((1, 0, 0)) - fz * fz.x).normalized()                   # X del instrumento visto desde la cámara
ey = fz.cross(ex)
cx, cy = ex * math.cos(ANG) + ey * math.sin(ANG), -ex * math.sin(ANG) + ey * math.cos(ANG)
cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam"))
esc.collection.objects.link(cam)
esc.camera = cam
cam.matrix_world = Matrix(((cx.x, cy.x, fz.x, pos.x), (cx.y, cy.y, fz.y, pos.y), (cx.z, cy.z, fz.z, pos.z), (0, 0, 0, 1)))
esc.render.resolution_x = ANCHO
esc.render.resolution_y = round(ANCHO * 1.34)
esc.render.resolution_percentage = 100
cam.data.sensor_fit = "HORIZONTAL"
cam.data.clip_end = 5000
bpy.context.view_layer.update()
esq = [o.matrix_world @ Vector(b) for o in esc.objects if o.type in ("MESH", "CURVE") for b in o.bound_box]
q = [cam.matrix_world.inverted() @ p for p in esq]
ax, ay = [p.x / -p.z for p in q], [p.y / -p.z for p in q]
mx, my = (max(ax) + min(ax)) / 2, (max(ay) + min(ay)) / 2
sx, sy = (max(ax) - min(ax)) * 1.03, (max(ay) - min(ay)) * 1.03
prop = sy / sx
esc.render.resolution_y = round(ANCHO * prop)
cam.data.lens = cam.data.sensor_width / sx
mayor = max(1, prop)
cam.data.shift_x, cam.data.shift_y = mx / sx, my / sx
if prop > 1:
    cam.data.sensor_fit = "HORIZONTAL"

# ── luces ────────────────────────────────────────────────────────────────────
def luz(d, tam, pot, color, blanco=centro, tam_y=None):
    a = bpy.data.lights.new("l", "AREA")
    a.shape, a.size, a.size_y = "RECTANGLE", tam, tam_y or tam
    a.energy, a.color = pot, lin(color)[:3]
    o = bpy.data.objects.new("l", a)
    o.location = blanco + Vector(d)
    o.rotation_euler = (Vector(d)).to_track_quat("Z", "Y").to_euler()
    esc.collection.objects.link(o)


k2 = e * e
luz((-35 * e, 60 * e, 110 * e), 70 * e, 120000 * k2, "#fff1dc")
luz((60 * e, -95 * e, 45 * e), 60 * e, 45000 * k2, "#b9a4ff")
luz((70 * e, 90 * e, 30 * e), 50 * e, 55000 * k2, "#ff9fc4")
luz((0, 10 * e, 130 * e), 16 * e, 26000 * k2, "#ffffff", tam_y=150 * e)
w = bpy.data.worlds.new("w")
esc.world = w
w.use_nodes = True
w.node_tree.nodes["Background"].inputs[0].default_value = lin("#9a90b8")
w.node_tree.nodes["Background"].inputs[1].default_value = 0.42

# ── render: Cycles, solo CPU ─────────────────────────────────────────────────
r = esc.render
r.engine = "CYCLES"
esc.cycles.device = "CPU"
esc.cycles.samples = MUESTRAS
esc.cycles.use_denoising = True
esc.cycles.denoiser = "OPENIMAGEDENOISE"
try:
    esc.cycles.denoising_use_gpu = False
except AttributeError:
    pass
esc.cycles.max_bounces = 6
r.threads_mode, r.threads = "FIXED", 8
r.film_transparent = True
r.image_settings.file_format, r.image_settings.color_mode, r.image_settings.color_depth = "PNG", "RGBA", "8"
esc.view_settings.view_transform = "AgX"
esc.view_settings.look = "AgX - Punchy"
esc.view_settings.exposure = 0.5
r.filepath = SALIDA
bpy.ops.render.render(write_still=True)

# ── dónde cae cada cosa en la imagen ─────────────────────────────────────────
from bpy_extras.object_utils import world_to_camera_view  # noqa: E402

W, H = r.resolution_x, r.resolution_y


def px(p):
    a = world_to_camera_view(esc, cam, Vector(p))
    return [round(a.x * W, 2), round((1 - a.y) * H, 2)]


info = {"ancho": W, "alto": H, "cuerdas": NC, "trastes": NT, "notas": [], "numeros": [], "cuerda": [], "ejes": []}
for i in range(NC):                                                  # [cuerda grave→aguda][traste 0..24] = centro del dedo
    fila, ej = [], []
    for n in range(NT + 1):
        x = -0.9 if n == 0 else traste(n) - min(1.25, (traste(n) - traste(n - 1)) * 0.45)
        y = y_cuerda(i, max(0, x))
        a, b, d = px((x, y, 0.42)), px((x + 1, y, 0.42)), px((x, y + 1, 0.42))
        fila.append(a)
        ej.append([round(b[0] - a[0], 3), round(b[1] - a[1], 3), round(d[0] - a[0], 3), round(d[1] - a[1], 3)])
    info["notas"].append(fila)
    info["ejes"].append(ej)
    info["cuerda"].append([px((x, y_cuerda(i, x), 0.27 + GROSOR[i] / 2 + (1.05 - 0.27) * x / XP)) for x in [0] + [traste(n) for n in range(1, NT + 1)] + [XP]])
for n in range(NT + 1):
    x = 0 if n == 0 else (traste(n) + traste(n - 1)) / 2
    info["numeros"].append(px((x, ancho(x) / 2 + 1.9, 0)))
json.dump(info, open(SALIDA.rsplit(".", 1)[0] + ".json", "w"), separators=(",", ":"))
print("LISTO", W, H)
