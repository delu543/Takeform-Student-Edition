"""Use an alpha Cycles turntable as a set of addressable, independently lit objects."""

from functools import lru_cache
from hashlib import sha256
import math
from pathlib import Path

from .images import imread
import cv2 as cv
import numpy as np

from .runtime import digest


def dimensions(grid):
    if (not isinstance(grid, (list, tuple)) or len(grid) != 2 or
            any(type(x) is not int or x <= 0 for x in grid)):
        raise ValueError("物件分格为 [行数,列数]")
    return tuple(grid)


def index(folder, grid, count):
    """Keep the same physical scale across all poses. Cell borders must be clear."""
    rows, cols = dimensions(grid)
    frames, spans = [], [0] * (rows * cols)
    for i in range(count):
        file = folder / f"shot{i:05d}.png"
        plane = imread(str(file), cv.IMREAD_UNCHANGED)
        if plane is None or plane.ndim != 3 or plane.shape[2] != 4:
            raise ValueError("物件分格需要透明的 PNG 渲染")
        h, w = plane.shape[:2]
        cells = []
        for j in range(rows * cols):
            r, c = divmod(j, cols)
            x, y = w*c//cols, h*r//rows
            alpha = plane[y:h*(r+1)//rows, x:w*(c+1)//cols, 3]
            mask = cv.compare(alpha, 2, cv.CMP_GT)
            a, b, cw, ch = cv.boundingRect(mask)
            if not cw or min(a, b, alpha.shape[1]-a-cw, alpha.shape[0]-b-ch) < 1:
                raise ValueError(f"第 {i} 帧第 {j} 件为空或触边，请在分格周围留出透明像素")
            contours, _ = cv.findContours(mask, cv.RETR_EXTERNAL, cv.CHAIN_APPROX_SIMPLE)
            hull = cv.convexHull(np.vstack(contours)).reshape(-1, 2)
            if len(hull) < 3:
                raise ValueError("主体轮廓过小")
            spans[j] = max(spans[j], cw, ch)
            cells.append(dict(box=[x+a, y+b, cw, ch],
                              outline=(hull - [a, b]).tolist()))
        frames.append(dict(sha=digest(file), cells=cells))
    return dict(grid=list(grid), spans=spans, frames=frames)


def source(item, i):
    return Path(item["path"]).parent / f"shot{i:05d}.png"


def verify(item):
    poses = item["poses"]
    if "mesh" in poses:
        mesh = Path(item["path"]).parent / "geometry.npz"
        if mesh.is_symlink() or not mesh.is_file() or digest(mesh) != poses["mesh"]:
            raise ValueError("三维物件网格缺失或已变，请换编号重建")
    for i, frame in enumerate(item["poses"]["frames"]):
        file = source(item, i)
        if file.is_symlink() or not file.is_file() or digest(file) != frame["sha"]:
            raise ValueError(f"三维物件第 {i} 帧原件已变或缺失，请换编号重建")


@lru_cache(maxsize=4)
def _page(file, expected):
    data = file.read_bytes()
    if sha256(data).hexdigest() != expected:
        raise ValueError("三维物件帧校验失败")
    return cv.imdecode(np.frombuffer(data, np.uint8), cv.IMREAD_UNCHANGED)


@lru_cache(maxsize=24)
def _sprite(file, sha, box):
    x, y, w, h = box
    return _page(file, sha)[y:y+h, x:x+w].copy()


def place(stage, item, part=0, view=0, *, x=540, y=720, w=320, a=1, rot=0,
          blur=0, sh=0, sy=12, sp=16, pad=0, core=True, pins=None):
    """View selects a physical camera pose. All transforms share its measured silhouette."""
    if not 0 <= view <= 1 or w <= 0 or type(part) is not int or part < 0:
        raise ValueError("检查物件编号、角度进度和正尺寸")
    if a < .001:
        return
    if item.get("pending_geometry"):
        if hasattr(stage.guard, "report"):
            stage.guard.report["pending_outline"] = True
        return
    poses = item.get("poses")
    if not poses or part >= len(poses["spans"]):
        raise ValueError("需要已渲染的物件分格和有效的 part 编号")
    stage.media.add("spatial")
    if "mesh" in poses:
        from . import surface
        return surface.place(stage, item, part, view, x=x, y=y, w=w, a=a, rot=rot,
                             blur=blur, sh=sh, sy=sy, sp=sp, pad=pad, core=core, pins=pins)
    if pins:
        raise ValueError("物件定位点需要带网格的连续姿态")
    i = round(view * (len(poses["frames"]) - 1))
    frame = poses["frames"][i]
    cell = frame["cells"][part]
    _, _, cw, ch = cell["box"]
    scale = w / poses["spans"][part]
    if core and stage.guard:
        c, s = math.cos(rot)*scale, math.sin(rot)*scale
        xy = [(u+.5-cw/2, v+.5-ch/2) for u, v in cell["outline"]]
        stage.guard.contour([(x+c*u-s*v, y+s*u+c*v) for u, v in xy],
                            pad=pad + scale * .72)
    if not stage.dry:
        img = _sprite(source(item, i), frame["sha"], tuple(cell["box"]))
        stage.p(img, x, y, cw*scale, ch*scale, a=a, rot=rot,
                blur=blur, sh=sh, sy=sy, sp=sp)


def space(ctx, objects, *, eye, target, focal, center=(540, 960), up=(0, 1, 0),
          focus=None, defocus=0):
    """Project art-directed positions. Sort occlusion and rack focus on the same clock."""
    from .techniques import project

    if not objects:
        return
    if defocus < 0 or (focus is not None and focus <= 0):
        raise ValueError("焦平面距离为正，虚化强度非负")
    xyz = project([row["position"] for row in objects], eye, target, focal, center, up)
    for index in np.argsort(-xyz[:, 2], kind="stable"):
        row = objects[index].copy()
        row.pop("position")
        x, y, depth = map(float, xyz[index])
        blur = defocus * abs(1 - focus/depth) if focus else 0
        ctx["prop"](row.pop("src"), x=x, y=y, w=focal * row.pop("size") / depth,
                    blur=min(32, blur), **row)
