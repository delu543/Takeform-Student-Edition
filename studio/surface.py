"""Sample rigid Blender geometry at film time, with adjacent Cycles lighting."""

import ctypes as C
from functools import lru_cache
from itertools import count
from math import cos, sin
from pathlib import Path

import cv2 as cv
import numpy as np
from scipy.ndimage import gaussian_filter1d

from .runtime import digest, libs, WEBGPU

_ids = count(1)


@lru_cache(1)
def engine():
    run = C.CDLL(str(libs() / "surface.dylib")).pose
    ptr, num = C.c_void_p, C.c_int
    run.argtypes = [C.c_uint64, ptr, num, ptr, num, ptr, ptr, num, ptr, ptr,
                    num, num, C.c_float, ptr]
    run.restype = num
    return run


@lru_cache(3)
def geometry(file, sha, frames):
    if file.is_symlink() or digest(file) != sha:
        raise ValueError("分格几何已改变")
    with np.load(file, allow_pickle=False) as arrays:
        v, f, m = [np.ascontiguousarray(arrays[k]) for k in ("vertices", "indices", "matrices")]
    if (v.dtype != np.float32 or v.ndim != 2 or v.shape[1] != 4 or not len(v)
            or f.dtype != np.int32 or f.ndim != 1 or not len(f) or len(f) % 3
            or f.min() < 0 or f.max() >= len(v) or len(f) >= 2**31
            or m.dtype != np.float32 or m.ndim != 4 or m.shape[2:] != (4, 4)
            or m.shape[0] != frames or frames < 2 or not np.isfinite(m).all()
            or not np.isfinite(v).all() or v[:, 3].min() < 0 or v[:, 3].max() >= m.shape[1]
            or np.any(v[:, 3] % 1)):
        raise ValueError("请重建分格网格、索引及相机矩阵")
    return next(_ids), v, f, m


@lru_cache(16)
def centers(boxes):
    # Damp only half-pixel bounding-box rounding, never the movement of a part.
    b = np.asarray(boxes, float)
    return gaussian_filter1d(b[:, :2] + b[:, 2:] / 2, .94, axis=0, mode="nearest")


@lru_cache(6)
def shade(folder, sha, frames, i, left, right, bounds, size, phase):
    from .props import _page

    serial, vertices, indices, matrices = geometry(folder / "geometry.npz", sha, frames)
    x, y, w, h = bounds
    width, height = size
    pair = matrices[i:i + 2].copy()
    # Convert full-film clip coordinates to this cell, including odd-sized gutters.
    pair[:, :, 0] = (pair[:, :, 0] * width + (width - w - 2*x) * pair[:, :, 3]) / w
    pair[:, :, 1] = (pair[:, :, 1] * height + (h - height + 2*y) * pair[:, :, 3]) / h

    def image(j, expected):
        page = _page(folder / f"shot{j:05d}.png", expected)
        if page.shape != (height, width, 4) or page.dtype != np.uint8:
            raise ValueError("实渲姿态的透明通道或尺寸不匹配")
        return np.ascontiguousarray(page[y:y+h, x:x+w])

    first, last = image(i, left), image(i + 1, right)
    if WEBGPU:
        from .gpu import renderer
        pixels = renderer().mesh(serial, vertices, indices, pair, first, last, phase)
    else:
        pixels = np.empty_like(first)
        error = engine()(serial, vertices.ctypes.data, len(vertices), indices.ctypes.data,
                         len(indices), pair[0].ctypes.data, pair[1].ctypes.data, pair.shape[1],
                         first.ctypes.data, last.ctypes.data, w, h, phase, pixels.ctypes.data)
        if error:
            raise RuntimeError(f"Metal 几何合成失败 ({error})")
    # A multisample resolve averages covered colours with transparent black.
    # Restore straight alpha before the stage blends against the live plate.
    return cv.cvtColor(pixels, cv.COLOR_mRGBA2RGBA)


@lru_cache(3)
def mesh_names(file, sha):
    # Called after geometry() verifies these bytes. Old files remain readable.
    with np.load(file, allow_pickle=False) as data:
        return {name: i for i, name in enumerate(data.get("objects", ()))}


def place(stage, item, part, view, *, x, y, w, a, rot, blur, sh, sy, sp, pad, core, pins=None):
    from .fusion import cutout

    poses = item["poses"]
    frames = poses["frames"]
    rows, cols = poses["grid"]
    width, height = item["width"], item["height"]
    row, col = divmod(part, cols)
    x0, y0 = col * width // cols, row * height // rows
    fw, fh = (col+1)*width//cols - x0, (row+1)*height//rows - y0
    q = view * (len(frames)-1)
    i = min(int(q), len(frames)-2)
    t = q-i
    points = centers(tuple(tuple(f["cells"][part]["box"]) for f in frames))
    cx, cy = points[i]*(1-t) + points[i+1]*t
    scale = w / poses["spans"][part]
    c, s = cos(rot)*scale, sin(rot)*scale

    def position(u, v):
        return x + c*(u-cx) - s*(v-cy), y + s*(u-cx) + c*(v-cy)

    if pins:
        file = Path(item["path"]).parent / "geometry.npz"
        matrices = geometry(file, poses["mesh"], len(frames))[-1]
        names = mesh_names(file, poses["mesh"])
        for label, (obj, xyz) in pins.items():
            if label in stage.pins:
                raise ValueError("当前帧存在同名定位点 " + label)
            if obj not in names or len(xyz) != 3 or not np.isfinite(xyz).all():
                raise ValueError("定位需要带名称的连续网格、实际物体名和物体局部三维坐标")
            # Match surface.mm: perspective divide first, then mix endpoints.
            clip = matrices[i:i+2, names[obj]] @ np.array([*xyz, 1.], dtype=float)
            if (clip[:, 3] <= 0).any():
                continue
            ab = clip[:, :2] / clip[:, 3:] * [.5, -.5] + .5
            px, py = ((1-t)*ab[0] + t*ab[1]) * [width, height]
            if x0 <= px < x0 + fw and y0 <= py < y0 + fh:
                stage.pins[label] = position(px, py)

    if core and stage.guard:
        # Vertex positions are linear in projected film space. Both endpoint
        # hulls enclose the full intermediate silhouette, including rotations.
        for frame in frames[i:i+2]:
            cell = frame["cells"][part]
            px, py = cell["box"][:2]
            stage.guard.contour([position(px+u+.5, py+v+.5) for u, v in cell["outline"]],
                                pad=pad + 1.2*scale)
    if stage.dry:
        return
    img = shade(Path(item["path"]).parent, poses["mesh"], len(frames), i,
                frames[i]["sha"], frames[i+1]["sha"], (x0, y0, fw, fh),
                (width, height), t)
    cutout(stage, img, *position(x0+fw/2, y0+fh/2), fw*scale, fh*scale,
           a=a, rot=rot, blur=blur, sh=sh, sy=sy, sp=sp)
