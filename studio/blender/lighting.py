"""Reusable Cycles settings and softboxes. Import inside Blender via runpy."""

import sys


def configure(scene, samples=32, bounces=4):
    import bpy

    scene.render.engine = "CYCLES"
    prefs = bpy.context.preferences.addons["cycles"].preferences
    device = "CPU"
    backends = ("METAL",) if sys.platform == "darwin" else ("OPTIX", "CUDA", "HIP", "ONEAPI")
    for backend in backends:
        try:
            prefs.compute_device_type = backend
            for item in prefs.get_devices_for_type(backend):
                item.use = item.type == backend
                if item.use:
                    device = "GPU"
            if device == "GPU":
                break
        except (AttributeError, RuntimeError, TypeError, ValueError):
            device = "CPU"
    if samples < 1:
        raise ValueError("采样上限至少为 1")
    engine = scene.cycles
    engine.device = device
    engine.samples = samples
    engine.max_bounces = bounces
    engine.use_denoising = True
    engine.denoiser = "OPENIMAGEDENOISE"
    # Preserve short test runs. Only stop long runs early on converged tiles.
    engine.use_adaptive_sampling = samples >= 16
    engine.adaptive_min_samples = min(12, samples)
    engine.adaptive_threshold = 0.008
    scene.render.use_persistent_data = True
    return device


def softbox(position, color, width, height, watts, target=(0, 0, 0)):
    import bpy
    from mathutils import Vector

    bpy.ops.object.light_add(type="AREA", location=position)
    obj = bpy.context.object
    light = obj.data
    light.shape = "RECTANGLE"
    light.size, light.size_y = width, height
    light.energy, light.color = watts, color
    obj.rotation_euler = (
        (Vector(target) - obj.location).to_track_quat("-Z", "Y").to_euler()
    )
    return obj


def studio_rig(target=(0, 0, 0), size=1, energy=1, edge=(1, 0.82, 0.63)):
    """Z-up. Large key, narrow warm rim, feathered skylight. Keep EV under scale."""
    if min(size, energy) <= 0:
        raise ValueError("尺寸和亮度必须为正")
    return [
        softbox(
            tuple(t + d * size for t, d in zip(target, pos)),
            color,
            w * size,
            h * size,
            power * size**2 * energy,
            target,
        )
        for pos, color, w, h, power in (
            ((-4, -2, 8), (0.8, 0.91, 1), 2.7, 5, 880),
            ((4, 3, 4), edge, 0.96, 6, 525),
            ((1, 2.3, 7), (1, 0.92, 0.77), 6, 1.36, 680),
        )
    ]
