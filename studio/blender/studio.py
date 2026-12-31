import bpy as b, json, sys, runpy
from pathlib import Path
from mathutils import Vector
from math import sin, cos, pi

config = json.loads(Path(sys.argv[-1]).read_text(encoding="utf-8"))
path = Path(sys.argv[-1]).parent
b.ops.wm.read_factory_settings(use_empty=True)
s = b.context.scene
kit = runpy.run_path(str(Path(__file__).with_name("lighting.py")))
device = kit["configure"](s, config.get("samples", 16))
print("Takeform Cycles", device, "samples", s.cycles.samples, "denoise", s.cycles.denoiser)
s.render.resolution_x = 972
s.render.resolution_y = 1728
s.render.resolution_percentage = 100
s.render.image_settings.file_format = "JPEG"
s.render.image_settings.quality = 99
s.view_settings.view_transform = "AgX"
s.view_settings.look = "AgX - Medium High Contrast"
s.world = b.data.worlds.new("Charcoal")
s.world.use_nodes = True
s.world.node_tree.nodes["Background"].inputs[0].default_value = (0.038, 0.041, 0.054, 1)


def finish(label, c, m=0, r=0.3, glow=0, grain=False):
    a = b.data.materials.new(label)
    a.use_nodes = True
    n = a.node_tree
    bs = n.nodes["Principled BSDF"]
    p = bs.inputs
    p["Base Color"].default_value = (*c, 1)
    p["Metallic"].default_value = m
    p["Roughness"].default_value = r
    if glow:
        p["Emission Color"].default_value = (*c, 1)
        p["Emission Strength"].default_value = glow
    if grain:
        q = n.nodes.new("ShaderNodeTexNoise")
        q.inputs["Scale"].default_value = 260
        q.inputs["Detail"].default_value = 2
        bump = n.nodes.new("ShaderNodeBump")
        bump.inputs["Distance"].default_value = 0.0045
        bump.inputs["Strength"].default_value = 0.3
        n.links.new(q.outputs["Fac"], bump.inputs["Height"])
        n.links.new(bump.outputs["Normal"], p["Normal"])
    return a


night = finish("Unlit glass", (0.002, 0.003, 0.005), 0.37, 0.18)
iron = finish("Titanium", (0.59, 0.54, 0.48), 0.95, 0.182, 0, True)
alu = finish("Silver", (0.33, 0.36, 0.39), 0.94, 0.198)
graphite = finish("Leatherette", (0.017, 0.019, 0.023), 0.27, 0.34, 0, True)
dark = finish("Graphite", (0.014, 0.017, 0.023), 0.66, 0.268)
rose = finish("Brass", (0.806, 0.41, 0.155), 0.9, 0.189)
light = finish("Warm LED", (1, 0.36, 0.059), 0.08, 0.26, 3.5)
blue = finish("Coatings", (0.019, 0.071, 0.13), 0.7, 0.076)
cold = finish("Frost", (0.8, 0.87, 0.95), 0.32, 0.29)


def polish(o, mat, bvl=0):
    o.data.materials.append(mat)
    if bvl:
        md = o.modifiers.new("Edge", "BEVEL")
        md.width = bvl
        md.segments = 4
    for face in o.data.polygons:
        face.use_smooth = True
    if bvl:
        o.modifiers.new("Surface", "WEIGHTED_NORMAL")
    return o


def tube(cx, cy, z, r, h, mat, bvl=0.012):
    b.ops.mesh.primitive_cylinder_add(
        vertices=144, radius=r, depth=h, location=(cx, cy, z)
    )
    return polish(b.context.object, mat, bvl)


def bevelbox(x, y, z, w, h, t, r, mat, bt=0.012):
    pts = []
    for i in range(4):
        u = (w / 2 - r) * (1 if i == 0 or i == 3 else -1)
        v = (h / 2 - r) * (1 if i < 2 else -1)
        for j in range(21):
            a = pi / 2 * (i + j / 20)
            pts.append((u + r * cos(a), v + r * sin(a)))
    n = len(pts)
    vert = [(x + u, y + v, z + d) for d in [-t / 2, t / 2] for u, v in pts]
    polys = [list(range(n - 1, -1, -1)), list(range(n, 2 * n))] + [
        (i, (i + 1) % n, (i + 1) % n + n, i + n) for i in range(n)
    ]
    mesh = b.data.meshes.new("Gasket")
    mesh.from_pydata(vert, [], polys)
    ob = b.data.objects.new(mat.name, mesh)
    s.collection.objects.link(ob)
    return polish(ob, mat, bt)


def ring(cx, cy, z, r, d, m):
    b.ops.mesh.primitive_torus_add(
        major_segments=160,
        minor_segments=12,
        major_radius=r,
        minor_radius=d,
        location=(cx, cy, z),
    )
    return polish(b.context.object, m)


def align(obj, to):
    obj.rotation_euler = (Vector(to) - obj.location).to_track_quat("-Z", "Y").to_euler()


soft = kit["softbox"]

s.render.resolution_x = config.get("width", 1080)
s.render.resolution_y = s.render.resolution_x * 16 // 9
s.world.node_tree.nodes["Background"].inputs[0].default_value = (0.087, 0.099, 0.153, 1)
s.view_settings.exposure = -0.38
b.ops.object.camera_add()
cam = s.camera = b.context.object
cam.data.lens = config.get("lens", 61)
cam.data.dof.use_dof = True
cam.data.dof.aperture_fstop = 2.85


def box(x, y, z, w, h, t, m, r=0, bv=0.01):
    o = bevelbox(0, 0, 0, w, h, t, min(0.029, h * 0.24, w * 0.18), m, bv)
    o.rotation_euler.z = r
    o.location = (x, y, z)
    return o


def txt(st, x, y, z, h, m, th=0.002, r=0, sz=1, be=0.0002, F="bold"):
    b.ops.object.text_add(location=(x, y, z), rotation=(0, 0, r))
    o = b.context.object
    d = o.data
    d.body = st
    if fonts[F] is not None:
        d.font = fonts[F]
    d.extrude = th
    d.bevel_depth = be
    d.bevel_resolution = 4
    d.resolution_u = 24
    d.align_x = "CENTER"
    d.align_y = "CENTER"
    d.size = h
    d.materials.append(m)
    o.scale.x = sz
    return o


def display_font(name):
    file = Path("/System/Library/Fonts/Supplemental") / (name + ".ttf")
    if sys.platform == "win32":
        import os
        root = Path(os.environ["TAKEFORM_RUNTIME"]) / "fonts"
        file = next(root.glob("*/BarlowCondensed-SemiBold.ttf"))
    return b.data.fonts.load(str(file)) if file.is_file() else None


fonts = {"bold": display_font("Arial Black"), "n": display_font("DIN Alternate Bold")}
verm = finish("Enamel", (1, 0.036, 0.005), 0.36, 0.21, 0.18)
sil = finish("Bone", (0.83, 0.87, 0.95), 0.57, 0.27, 0.22)
ink = finish("Ink", (0.012, 0.012, 0.013), 0.39, 0.26, 0, True)
glow = finish("LED", (1, 0.038, 0.003), 0.12, 0.22, 5)


def set1():
    tube(0, 0, -0.24, 26, 0.33, ink)
    kit["studio_rig"](edge=(1, .154, .064))
    soft((2, -6.8, 3.5), (0.71, 0.82, 1), 3, 0.45, 426)
    for z, r, h, m in [
        (0.05, 4.41, 0.32, alu),
        (0.15, 4.29, 0.19, dark),
        (0.186, 4.21, 0.16, night),
        (0.265, 4.02, 0.076, glow),
        (0.475, 3.989, 0.385, dark),
        (0.562, 3.905, 0.261, iron),
        (0.597, 3.854, 0.25, ink),
        (0.734, 3.29, 0.033, alu),
        (0.735, 3.266, 0.054, dark),
        (0.736, 3.19, 0.092, ink),
    ]:
        tube(0, 0, z, r, h, m, min(0.022, h * 0.25))
    for i in range(200):
        v = i / 200 * 2 * pi
        box(cos(v) * 3.995, sin(v) * 3.995, 0.47, 0.057, 0.062, 0.31, alu, v, 0.011)
        a = v - pi * 0.5
        m = (
            glow
            if i >= 200 - int(config["value"]) * 2 and i % 5 == 0
            else verm if i >= 200 - int(config["value"]) * 2 else alu
        )
        x = 0.278 if i % 10 == 0 else 0.156 if i % 5 == 0 else 0.087
        rho = 3.415 + x * 0.5
        box(sin(v) * rho, -cos(v) * rho, 0.738, x, 0.027, 0.016, m, a, 0.004)
        if i % 10 == 0:
            txt(
                str((200 - i) // 2),
                sin(v) * 3.038,
                -cos(v) * 3.038,
                0.787,
                0.201,
                sil if i >= 200 - int(config["value"]) * 2 else alu,
                0.001,
                v + pi,
                1,
                0.0001,
                "n",
            )
    for j in range(5):
        ring(0, 0, 0.786, 2.704 + 0.023 * j, 0.005, alu if j == 0 else dark)
    # Cast digits, ceramic faces and a vermilion percent sign.
    digits = len(str(config["value"]))
    for x, h, word, m, sy, w in [
        (
            -0.52 if digits == 1 else -0.79,
            2.24 if digits == 3 else 2.69,
            str(config["value"]),
            sil,
            -0.029,
            0.69 if digits == 3 else 0.886,
        ),
        (1.257, 1.95, "%", verm, -0.006, 0.94),
    ]:
        txt(word, x, sy, 0.945, h, alu, 0.154, 0, w, 0.019)
        txt(word, x, sy, 1.125, h, m, 0.042, 0, w, 0.014)
    txt(config.get("label", ""), 0, 1.53, 0.789, 0.242, sil, 0.003, 0, 1, 0.0002, "n")
    txt(config.get("note", ""), 0, -1.57, 0.789, 0.18, sil, 0.003, 0, 1, 0.0002, "n")
    for x in [-1, 1]:
        for j in range(3):
            r = 1.61 + 0.16 * j
            box(x * r, 1.525, 0.791, 0.104, 0.013, 0.008, iron)
            box(x * (r - 0.56), -1.562, 0.791, 0.118, 0.013, 0.008, iron)


def cam1(t):
    q = (1 - t) ** 3
    tar = Vector((-0.53 * q, -0.307 + 0.33 * q, 1.16))
    cam.location = tar + Vector(
        (-4.5 * q + 2.35 * t - 1.16, -6.18 + 5.38 * t, 12.5 + 6.35 * (1 - q) + 0.4 * t)
    )
    cam.data.dof.aperture_fstop = 2.75
    return tar, 0.262 * q - 0.078 * t


def printmat(j):
    m = finish("Footage", (0.8, 0.8, 0.8), 0.22, 0.327, 0.84)
    t = m.node_tree
    im = t.nodes.new("ShaderNodeTexImage")
    im.image = b.data.images.load(str(path / f"tile{j}.jpg"), check_existing=True)
    t.links.new(im.outputs["Color"], t.nodes["Principled BSDF"].inputs["Base Color"])
    t.links.new(
        im.outputs["Color"], t.nodes["Principled BSDF"].inputs["Emission Color"]
    )
    return m


def set2():
    global needle
    soft((-5.8, -4.1, 9.8), (0.64, 0.82, 1), 4.3, 3, 1040)
    soft((4.3, 3.2, 4.8), (1, 0.362, 0.24), 1, 7, 380)
    soft((-1, 3.6, 4.2), (1, 0.94, 0.9), 4, 0.36, 245)
    box(0, 0, 0, 40, 42, 0.11, dark)
    for j in range(15):
        x = (j - 7) * 1.12
        for k in range(2):
            y = 2.004 - k * 1.95
            z = 0.194 + k * 0.074
            box(x, y, z, 1.099, 1.797, 0.24, ink, 0, 0.022)
            b.ops.mesh.primitive_plane_add(size=1, location=(x, y, z + 0.121))
            o = b.context.object
            o.scale = (1.046, 1.698, 1)
            o.data.materials.append(printmat(j + 15 * k))
        for d in range(5):
            h = 0.117 if d else 0.265
            box(
                x + d * 0.224 - 0.56,
                3.342 - h / 2,
                0.137,
                0.014,
                h,
                0.04,
                sil if not d else alu,
            )
        txt(
            "%02d:%02d" % ((config["seconds"] + j // 2), config["fps"] // 2 * (j % 2)),
            x,
            3.553,
            0.136,
            0.23,
            sil,
            0.003,
            0,
            1,
            0.0004,
            "n",
        )
    vals = json.loads((path / "wave.json").read_text(encoding="utf-8"))
    for i, q in enumerate(vals):
        x = (i - len(vals) / 2) * 0.041
        m = verm if x < 0 else sil
        box(x, -1.782, 0.18, 0.029, max(0.036, q * 1.29), 0.247, m, 0, 0.007)
    for y, w in [(-2.96, 2.26), (-3.55, 3.412), (4.56, 3.18)]:
        for j in range(-4, 5):
            x = j * w + y * 0.82
            box(x, y, 0.21, w - 0.064, 0.491, 0.31, alu if j % 2 else graphite)
            box(x, y + 0.233, 0.382, w - 0.083, 0.025, 0.018, verm if y < 0 else sil)
            for k in range(3):
                box(x - w * 0.5 + 0.245 + 0.185 * k, y, 0.376, 0.131, 0.07, 0.03, sil)
    needle = []
    for y, z, w, h, m in [
        (0.36, 0.585, 0.056, 8.84, glow),
        (4.61, 0.49, 0.602, 0.377, verm),
        (-3.984, 0.5, 0.52, 0.364, verm),
    ]:
        needle.append(box(0, y, z, w, h, 0.115, m))


def cam2(t):
    tar = Vector((-2.246 + 3.81 * t, 0.11, 0.413))
    cam.location = tar + Vector((5.3 - 7.4 * t, -7.1 + 4.82 * t, 10.43 + 8.63 * t))
    for o in needle:
        o.location.x = -2.451 + 4.61 * t
    cam.data.dof.aperture_fstop = 2.48
    return tar, -0.32 + 0.499 * t


kind = config["kind"]
n = config["frames"]
{"dial": set1, "track": set2}[kind]()
for j in range(n):
    tar, r = (cam1 if kind == "dial" else cam2)(j / max(1, n - 1))
    align(cam, tar)
    cam.rotation_euler.rotate_axis("Z", r)
    cam.data.dof.focus_distance = (cam.location - tar).length
    b.context.view_layer.update()
    s.render.filepath = str(path / f"shot{j:05d}.jpg")
    b.ops.render.render(write_still=True)
