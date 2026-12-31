"""Run inside a factory-startup Blender process. One setup per scene, one clock per frame."""

import json
from pathlib import Path
import runpy
import sys
from types import SimpleNamespace
import bpy

cfg = json.loads(Path(sys.argv[-1]).read_text(encoding="utf-8"))
out = Path(sys.argv[-1]).parent
lighting = runpy.run_path(str(Path(__file__).with_name("lighting.py")))
bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
device = lighting["configure"](scene, cfg["samples"])
scene.view_settings.view_transform = "AgX"
scene.view_settings.look = "AgX - Medium High Contrast"
scene.world = bpy.data.worlds.new("World")
scene.world.color = (0.12, 0.12, 0.12)
scene.render.resolution_x = cfg["width"]
scene.render.resolution_y = cfg["width"] * 16 // 9
scene.render.resolution_percentage = 100
scene.render.fps = cfg["fps"]
scene.frame_start, scene.frame_end = 1, cfg["frames"]
kit = SimpleNamespace(**{k: v for k, v in runpy.run_path(
    str(Path(__file__).with_name("objects.py"))).items() if not k.startswith("_")})
ctx = dict(cfg, light=lighting["softbox"], studio=lighting["studio_rig"],
           kit=kit, subjects=[])
author = runpy.run_path(cfg["script"])
author["setup"](scene, ctx)
if scene.camera is None:
    raise ValueError("setup 需要为本镜头设置 scene.camera")
scene.render.film_transparent = cfg["alpha"]
scene.render.image_settings.file_format = "PNG"
scene.render.image_settings.color_mode = "RGBA" if cfg["alpha"] else "RGB"
scene.render.image_settings.color_depth = "8"
scene.render.image_settings.compression = 12
print(
    "Takeform",
    device,
    scene.render.engine,
    scene.view_settings.view_transform,
    flush=True,
)
capture = None
if cfg.get("mesh"):
    capture = runpy.run_path(str(Path(__file__).with_name("capture.py")))["Capture"]()
for j in range(cfg["frames"]):
    scene.frame_set(j + 1)
    ctx.update(i=j, t=j / cfg["fps"], u=j / max(1, cfg["frames"] - 1))
    if "frame" in author:
        author["frame"](scene, ctx)
    if ctx["subjects"]:
        kit.in_frame(scene, ctx["subjects"], ctx.get("margin", 0))
    if capture:
        capture.sample(scene)
    scene.render.filepath = str(out / f"shot{j:05d}.png")
    bpy.ops.render.render(write_still=True)
if capture:
    capture.save(out / "geometry.npz")
