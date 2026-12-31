"""Neutral construction tools, loaded only inside Blender. Units and art direction are local."""

import math
import bpy
from bpy_extras.object_utils import world_to_camera_view
from mathutils import Vector


def group(name, position=(0, 0, 0), parent=None):
    root = bpy.data.objects.new(name, None)
    bpy.context.collection.objects.link(root)
    root.parent, root.location = parent, position
    return root


def drive(pivot, *, shift=(0, 0, 0), turn=(0, 0, 0), span=(0, 1)):
    """Capture a pivot once, then sample it in any order on the shot clock."""
    start, end = span
    if (not end > start or pivot.rotation_mode != "XYZ"
            or not all(math.isfinite(x) for x in (*span, *shift, *turn))):
        raise ValueError("请用 XYZ 轴组和有限的位移、转角与递增的时间段")
    rest = pivot.location.copy()
    angles = Vector(pivot.rotation_euler)
    delta, spin = Vector(shift), Vector(turn)

    def sample(t):
        u = min(1, max(0, (t - start) / (end - start)))
        q = u ** 3 * (10 + u * (6 * u - 15))
        pivot.location = rest + delta * q
        pivot.rotation_euler = angles + spin * q
        return q

    return sample


def surface(name, color, *, roughness=.4, metal=0, coat=0, grain=0, print_file=None):
    """Linear RGB. A transparent image prints ink over the base, not a second surface."""
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    tree = mat.node_tree
    link, node = tree.links.new, tree.nodes.new
    shader = tree.nodes["Principled BSDF"].inputs
    mat.diffuse_color = (*color, 1)
    shader["Base Color"].default_value = mat.diffuse_color
    shader["Roughness"].default_value = roughness
    shader["Metallic"].default_value = metal
    shader["Coat Weight"].default_value = coat
    if grain:
        noise, bump = node("ShaderNodeTexNoise"), node("ShaderNodeBump")
        noise.inputs["Scale"].default_value = grain
        bump.inputs["Distance"].default_value = .007
        bump.inputs["Strength"].default_value = .21
        link(node("ShaderNodeTexCoord").outputs["Object"], noise.inputs["Vector"])
        link(noise.outputs["Fac"], bump.inputs["Height"])
        link(bump.outputs["Normal"], shader["Normal"])
    if print_file:
        tex, mix = node("ShaderNodeTexImage"), node("ShaderNodeMixRGB")
        tex.image = bpy.data.images.load(str(print_file), check_existing=True)
        tex.extension = "CLIP"
        mix.inputs[1].default_value = mat.diffuse_color
        link(tex.outputs["Alpha"], mix.inputs[0])
        link(tex.outputs["Color"], mix.inputs[2])
        link(mix.outputs[0], shader["Base Color"])
    return mat


def finish(obj, material, *, bevel=0, parent=None):
    obj.parent = parent
    obj.data.materials.append(material)
    if bevel:
        edge = obj.modifiers.new("Edge", "BEVEL")
        edge.width, edge.segments, edge.harden_normals = bevel, 4, True
        obj.modifiers.new("Weighted normals", "WEIGHTED_NORMAL")
    return obj


def body(name, size, material, *, radius=0, at=(0, 0, 0), **options):
    """Rounded extrusion. Keep geometry in local units so bevel width stays physical."""
    w, h, depth = size
    if min(size) <= 0 or not 0 <= radius < min(w, h) / 2:
        raise ValueError("检查圆角和物体尺寸")
    xy = []
    for i, (sx, sy) in enumerate(((1, 1), (-1, 1), (-1, -1), (1, -1))):
        for j in range(13 if radius else 1):
            a = (i + j / 12) * math.pi / 2
            xy.append((sx * (w/2 - radius) + radius * math.cos(a),
                       sy * (h/2 - radius) + radius * math.sin(a)))
    n = len(xy)
    vertices = [(x, y, z) for z in (-depth/2, depth/2) for x, y in xy]
    faces = [tuple(reversed(range(n))), tuple(range(n, n * 2))]
    faces.extend((i, (i+1) % n, (i+1) % n + n, i+n) for i in range(n))
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(vertices, [], faces)
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.collection.objects.link(obj)
    obj.location = at
    return finish(obj, material, **options)


def imprint(obj, surface, size):
    """UV-map a registered illustration, product face or label onto the local +Z face."""
    data = obj.data
    data.materials.append(surface)
    uv = (data.uv_layers.active or data.uv_layers.new()).data
    for face in data.polygons:
        if face.normal.z > .99:
            face.material_index = len(data.materials) - 1
            for i in face.loop_indices:
                p = data.vertices[data.loops[i].vertex_index].co
                uv[i].uv = (.5 + p.x / size[0], .5 + p.y / size[1])


def camera(scene, eye, target=(0, 0, 0), *, lens=50, ortho=None, focus=None, aperture=4):
    bpy.ops.object.camera_add(location=eye)
    cam = scene.camera = bpy.context.object
    cam.rotation_euler = (Vector(target) - cam.location).to_track_quat("-Z", "Y").to_euler()
    cam.data.lens = lens
    if ortho:
        cam.data.type, cam.data.ortho_scale = "ORTHO", ortho
    if focus:
        cam.data.dof.use_dof = True
        cam.data.dof.focus_object, cam.data.dof.aperture_fstop = focus, aperture
    return cam


def in_frame(scene, subjects, margin=0):
    """Project evaluated vertices, including parent transforms and bevels, before tracing."""
    bpy.context.view_layer.update()
    deps = bpy.context.evaluated_depsgraph_get()
    cam = scene.camera.evaluated_get(deps)
    for source in subjects:
        obj = source.evaluated_get(deps)
        if obj.type != "MESH":
            raise ValueError("主体列表需要具体网格物体")
        for vertex in obj.data.vertices:
            u, v, z = world_to_camera_view(scene, cam, obj.matrix_world @ vertex.co)
            if not (margin <= min(u, v, 1-u, 1-v) and cam.data.clip_start < z < cam.data.clip_end):
                raise ValueError(f"第 {scene.frame_current} 帧的主体 {source.name} 超出三维取景，请调整机位")
