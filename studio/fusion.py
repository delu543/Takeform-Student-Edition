"""Episode-local plates, their projected landmarks and silhouette contact shadows."""

from functools import lru_cache
from pathlib import Path

from .images import imread
import cv2 as cv
import numpy as np

from .safe import projected


def landmarks(stage, pins, uv, clip, plane):
    """A hidden landmark is absent. Never snap it onto the edge of a crop."""
    for name, (u, v) in pins.items():
        if name in stage.pins:
            raise ValueError("当前帧存在同名定位点 " + name)
        u, v = (u-uv[0])/uv[2], (v-uv[1])/uv[3]
        if clip[0] <= u <= clip[2] and clip[1] <= v <= clip[3]:
            stage.pins[name] = projected(*plane, bounds=(u, v, u, v))[:2]


@lru_cache(6)
def plate(file, sha):
    """Cache by the same file identity as the validated source catalog."""
    im = imread(str(file), cv.IMREAD_UNCHANGED)
    if im is None or im.dtype != np.uint8:
        raise ValueError("请使用可读取的八位图片，矢量路径用 stage.vector")
    if im.ndim == 2:
        im = cv.cvtColor(im, cv.COLOR_GRAY2BGRA)
    elif im.shape[2] == 3:
        im = cv.cvtColor(im, cv.COLOR_BGR2BGRA)
    im.flags.writeable = False
    return im


def still(stage, cat, references, key, *args, **options):
    if key not in references or not (
        cat[key]["kind"] == "image" or
        (cat[key]["duration"] <= .1 and Path(cat[key]["path"]).suffix.lower() in {".jpg", ".jpeg"})
    ):
        raise ValueError("请在 references 登记本期静态素材 " + key)
    item = cat[key]
    file = Path(item["path"])
    if not item["width"] or not item["height"]:
        raise ValueError("无像素尺寸，矢量路径用 stage.vector")
    if "cover" in options:
        from .editorial import mount
        if args:
            raise ValueError("cover 用关键字 x 和 y 指定落点")
        anchor = options.pop("cover")
        options = mount(item, anchor, options)
    if options.get("a", 1) >= .001:
        stage.media.add("image")
    if stage.dry:
        pixels = np.broadcast_to(np.uint8(0), (item["height"], item["width"], 4))
    else:
        pixels = plate(file, item["sha256"])
    stage.p(pixels, *args, **options)


def cutout(stage, pixels, x, y, w, h, *, a=1, rot=0, blur=0, sh=0, sy=12, sp=16, sx=0):
    """Downsample coverage, not coordinates. Blank cell borders cast no shadow."""
    if stage.dry or a < .001:
        return
    if sh > 0:
        ih, iw = pixels.shape[:2]
        scale = min(1, 144/max(iw, ih))
        width, height = max(1, round(iw*scale)), max(1, round(ih*scale))
        alpha = cv.resize(pixels[:, :, 3], (width, height), interpolation=cv.INTER_AREA)
        radius = min(12, max(.25, sp*width/w))
        pad = int(np.ceil(radius*3))
        mask = np.pad(alpha, pad)
        shadow = np.zeros((*mask.shape, 4), np.uint8)
        shadow[:, :, 3] = cv.GaussianBlur(mask, (0, 0), radius)
        stage.p(shadow, x+sx, y+sy, w*(1+2*pad/width), h*(1+2*pad/height),
                rot=rot, dyn=True, a=sh*a, bleed=True, uv=(0, 0, 1, 1))
    stage.p(pixels, x, y, w, h, a=a, rot=rot, dyn=True, blur=blur, bleed=True)
