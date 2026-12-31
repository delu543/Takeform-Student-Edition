"""Capture evaluated rigid parts and camera matrices on the Cycles clock."""

import bpy
import numpy as np


class Capture:
    def __init__(self):
        self.parts = {}
        self.transforms = []
        self.vertices = []
        self.indices = []
        self.count = 0

    def sample(self, scene):
        bpy.context.view_layer.update()
        graph = bpy.context.evaluated_depsgraph_get()
        cam = scene.camera.evaluated_get(graph)
        if cam.data.type not in ("ORTHO", "PERSP"):
            raise ValueError("分格连续取样需要正交或透视摄影机")
        render = scene.render
        project = cam.calc_matrix_camera(
            graph, x=render.resolution_x, y=render.resolution_y,
            scale_x=render.pixel_aspect_x, scale_y=render.pixel_aspect_y,
        ) @ cam.matrix_world.normalized().inverted()
        transforms = []
        objects = sorted((o for o in scene.objects if o.type in
                          {"MESH", "CURVE", "FONT", "SURFACE"} and not o.hide_render),
                         key=lambda o: o.name)
        if not objects or (self.transforms and list(self.parts) != [o.name for o in objects]):
            raise ValueError("物件出现或消失，请逐帧渲染此镜头")
        for index, obj in enumerate(objects):
            evaluated = obj.evaluated_get(graph)
            transforms.append(np.array(project @ evaluated.matrix_world, dtype='f'))
            mesh = evaluated.to_mesh()
            try:
                mesh.calc_loop_triangles()
                xyz = np.empty(len(mesh.vertices)*3, 'f')
                mesh.vertices.foreach_get('co', xyz)
                triangles = np.empty(len(mesh.loop_triangles)*3, np.int32)
                mesh.loop_triangles.foreach_get('vertices', triangles)
                if not self.transforms:
                    self.parts[obj.name] = xyz, triangles
                    local = np.empty((len(xyz)//3, 4), 'f')
                    local[:, :3] = xyz.reshape(-1, 3)
                    local[:, 3] = index
                    self.vertices.append(local)
                    self.indices.append(triangles + self.count)
                    self.count += len(local)
                else:
                    prev, faces = self.parts[obj.name]
                    if (not np.array_equal(faces, triangles) or xyz.shape != prev.shape
                            or not np.allclose(prev, xyz, atol=1e-6, rtol=1e-6)):
                        raise ValueError("网格在变形，请用逐帧 Cycles 或显式关键姿态")
            finally:
                evaluated.to_mesh_clear()
        self.transforms.append(transforms)

    def save(self, file):
        np.savez(file, objects=np.asarray(list(self.parts)),
                 vertices=np.vstack(self.vertices), indices=np.concatenate(self.indices),
                 matrices=np.asarray(self.transforms, dtype='f'))
