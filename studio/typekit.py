"""HarfBuzz shapes OpenType runs. The same vector outlines drive Skia and layout."""

from functools import lru_cache
import itertools
import math
import os
from pathlib import Path

import numpy as np
import skia
import uharfbuzz as hb

from .runtime import BASE, ROOT, digest, load

MANIFEST = load(ROOT / "studio/fonts.json")
DIR = BASE / "runtime/4.1/fonts" / MANIFEST["revision"]
FAMILIES = MANIFEST["families"]
ROLES = {
    "B": "grotesk:700+sans:740",
    "b": "grotesk:650+sans:650",
    "m": "grotesk:500+sans:500",
    "r": "grotesk:400+sans:400",
    "F": "grotesk:500",
    "K": "figure",
    "S": "book:650+serif:650",
}
EM = 4096


def location(name):
    return DIR / Path(FAMILIES[name]["path"]).name


def inventory():
    result = {}
    for name, entry in FAMILIES.items():
        file = location(name)
        rights = DIR / (entry["path"].split("/")[0] + "-OFL.txt")
        if any(
            not p.is_file() or digest(p) != entry[key]
            for p, key in ((file, "font"), (rights, "license"))
        ):
            raise ValueError(
                f"{name} 字体或 OFL 文本未通过校验，请重跑 tools/install.zsh"
            )
        result[name] = dict(
            file=str(file),
            license=str(rights),
            axes={
                a.tag: [a.min_value, a.max_value] for a in face(str(file)).axis_infos
            },
        )
    return result


@lru_cache(16)
def face(path):
    return hb.Face(Path(path).read_bytes())


@lru_cache(64)
def instance(spec):
    name, _, weight = spec.partition(":")
    file = location(name) if name in FAMILIES else Path(name).expanduser()
    if not file.is_file():
        raise ValueError(f"字体 {name} 不存在，请查 takeform fonts 或重跑安装")
    f = hb.Font(face(str(file)))
    f.scale = (EM, EM)
    if weight:
        f.set_variations({"wght": float(weight)})
    return f


def stack(name):
    name = str(name)
    custom = os.getenv("TAKEFORM_BOLD") if name in ("B", "b") else None
    if name in ("B", "b", "m", "r"):
        custom = custom or os.getenv("TAKEFORM_FONT")
    chain = (custom or ROLES.get(name, name)).split("+")
    return tuple(dict.fromkeys([*chain, "sans:500"]))


@lru_cache(16384)
def pick(chain, letter):
    for key in chain:
        if instance(key).get_nominal_glyph(ord(letter)):
            return key
    raise ValueError(f"缺少字形 {letter} U+{ord(letter):04X}，可用 + 加入后备字体")


@lru_cache(2048)
def shape(chain, text):
    glyphs = []
    for key, letters in itertools.groupby(text, lambda c: pick(chain, c)):
        font = instance(key)
        buf = hb.Buffer()
        buf.add_str("".join(letters))
        buf.guess_segment_properties()
        hb.shape(font, buf, {"kern": True})
        for info, pos in zip(buf.glyph_infos, buf.glyph_positions, strict=True):
            glyphs.append(
                (key, info.codepoint, pos.x_offset, pos.y_offset, pos.x_advance)
            )
    return tuple(glyphs)


class Pen:
    def __init__(self):
        self.path = skia.Path()

    def moveTo(self, p):
        self.path.moveTo(p[0], -p[1])

    def lineTo(self, p):
        self.path.lineTo(p[0], -p[1])

    def qCurveTo(self, p, q):
        self.path.quadTo(p[0], -p[1], q[0], -q[1])

    def curveTo(self, p, q, r):
        self.path.cubicTo(p[0], -p[1], q[0], -q[1], r[0], -r[1])

    def closePath(self):
        self.path.close()


@lru_cache(4096)
def outline(key, glyph):
    pen = Pen()
    instance(key).draw_glyph_with_pen(glyph, pen)
    return pen.path


class Typeface:
    def __init__(self, family, size):
        self.chain = stack(family)
        self.size = size

    def getlength(self, text, tracking=0):
        run = shape(self.chain, text)
        return (
            sum(g[-1] for g in run) * self.size / EM + max(0, len(run) - 1) * tracking
        )

    def path(self, text, tracking=0):
        result = skia.Path()
        x = 0
        for key, gid, dx, dy, advance in shape(self.chain, text):
            result.addPath(outline(key, gid), x + dx, -dy)
            x += advance + tracking * EM / self.size
        result.transform(skia.Matrix.Scale(self.size / EM, self.size / EM))
        return result

    def getmask(self, text):
        return mask(self.path(text))[:, :, 3].copy()


@lru_cache(256)
def font(f, sz):
    return Typeface(f, sz)


def pixels(surface):
    return surface.makeImageSnapshot().toarray(
        colorType=skia.kBGRA_8888_ColorType, alphaType=skia.kUnpremul_AlphaType
    )


def mask(path, stroke=0, outline_only=False):
    box = path.computeTightBounds()
    pad = 4 + math.ceil(stroke)
    width, height = (
        max(1, math.ceil(n)) + 2 * pad for n in (box.width(), box.height())
    )
    # Rasterize once per distinct run, at double resolution, independent of movie fps.
    surface = skia.Surface(2 * width, 2 * height)
    c = surface.getCanvas()
    c.clear(0)
    c.scale(2, 2)
    c.translate(pad - box.left(), pad - box.top())
    brush = skia.Paint(AntiAlias=True, Color=skia.ColorWHITE)
    if stroke:
        brush.setStyle(skia.Paint.kStroke_Style)
        brush.setStrokeWidth(stroke * 2)
        brush.setStrokeJoin(skia.Paint.kRound_Join)
        c.drawPath(path, brush)
        brush.setStyle(skia.Paint.kFill_Style)
    if outline_only:
        brush.setBlendMode(skia.BlendMode.kClear)
    c.drawPath(path, brush)
    alpha = pixels(surface)[:, :, 3]
    out = np.full((height, width, 4), 255, np.uint8)
    out[:, :, 3] = (
        alpha.reshape(height, 2, width, 2).sum((1, 3), dtype=np.uint16) + 2
    ) // 4
    return out
