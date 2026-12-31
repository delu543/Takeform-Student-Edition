"""A shared image plane for live action, letterforms and authored paths."""

from math import cos, sin, isfinite

import skia

from .safe import W, H
from .techniques import register
from .typekit import font


def cover_pose(aspect, anchor, *, x=W / 2, y=H / 2, rot=0, z=1, pad=3):
    """Smallest untrimmed plane covering the aperture at this rotation and anchor."""
    u, v = anchor
    if (not all(map(isfinite, (aspect, u, v, x, y, rot, z, pad)))
            or not (0 < u < 1 and 0 < v < 1 and aspect > 0 and z >= 1 and pad >= 0)):
        raise ValueError("满幅定位需要源图内部的点、正宽高比、非负余量和至少 1 倍放大")
    c, s = cos(rot), sin(rot)
    height = 0
    for dx in (-pad - x, W + pad - x):
        for dy in (-pad - y, H + pad - y):
            # Inverse rotate around the chosen subject. The two sides of each
            # axis generally have different amounts of image available.
            a, b = c * dx + s * dy, c * dy - s * dx
            height = max(height, -a / (aspect * u), a / (aspect * (1 - u)),
                         -b / v, b / (1 - v))
    h = z * height
    w = aspect * h
    left, top = register(anchor, (x, y), (w, h), rot)
    return dict(x=left, y=top, w=w, h=h, rot=rot, uv=(0, 0, 1, 1))


def mount(item, anchor, opts):
    """Resolve after keyframe evaluation, before dry layout or GPU projection."""
    options = opts.copy()
    move = {k: options.pop(k) for k in ("x", "y", "rot", "z") if k in options}
    if set(options) & {"w", "h", "uv", "cx", "cy", "rx", "ry", "bend", "sway", "r"}:
        raise ValueError("cover 自动计算整幅平面，用 x/y、rot 和 z 调度")
    return dict(cover_pose(item["width"] / item["height"], anchor, **move), **options)


def lettering(text, face, size, x, y, tracking=0):
    """Return a mutable path centred on visible ink, independent of bearings."""
    path = font(face, size).path(text, tracking)
    if path.isEmpty():
        raise ValueError("字形没有可绘制的轮廓")
    box = path.computeTightBounds()
    path.offset(x - box.centerX(), y - box.centerY())
    return path


def trim(path, stop, start=0):
    """One distance clock over all contours. Return both the stroke and its tip."""
    if not 0 <= start <= stop <= 1:
        raise ValueError("路径进度需要 0 ≤ start ≤ stop ≤ 1")
    lengths = []
    measure = skia.PathMeasure(path, False)
    while True:
        lengths.append(measure.getLength())
        if not measure.nextContour():
            break
    total = sum(lengths)
    lo, hi = start * total, stop * total
    partial, head = skia.Path(), None
    measure = skia.PathMeasure(path, False)
    for length in lengths:
        if min(length, hi) > max(0, lo):
            measure.getSegment(max(0, lo), min(length, hi), partial, True)
            head = tuple(measure.getPosTan(min(length, hi))[0])
        if hi <= length:
            break
        lo, hi = lo - length, hi - length
        measure.nextContour()
    return partial, head


def window(stage, path, color, *, a=1, text=True):
    """Reveal the live stack through real contours, preserving counters and overlaps."""
    if a < .001:
        return
    if path.isEmpty() or path.isInverseFillType():
        raise ValueError("开窗需要非空正向填充路径")
    if text and stage.guard:
        box = tuple(path.computeTightBounds())
        stage.guard.protect(box)
        if a >= .2:
            stage.guard.type_boxes.append(box)

    def paint(canvas):
        canvas.clear(0xff000000 | int(color, 16))
        canvas.drawPath(path, skia.Paint(AntiAlias=True, BlendMode=skia.BlendMode.kClear))

    index = len(stage.layers)
    stage.vector(paint, a=a)
    if text and not stage.dry:
        stage.letter_masks.add(index)
        stage.media.add("type")
