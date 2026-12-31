"""Local Skia layers in design pixels, composited as straight-alpha textures."""

from functools import lru_cache
import skia

from .typekit import pixels


def paint(width, height, draw, scale=1):
    layer = skia.Surface(round(width * scale), round(height * scale))
    canvas = layer.getCanvas()
    canvas.clear(0)
    canvas.scale(scale, scale)
    draw(canvas)
    return pixels(layer)


@lru_cache(16)
def svg(markup, width, height, scale=1):
    data = skia.MemoryStream(markup.encode("utf-8"))
    doc = skia.SVGDOM.MakeFromStream(data)
    if not doc:
        raise ValueError("SVG 解析失败，请核对 viewBox 和路径")
    doc.setContainerSize(skia.Size.Make(width, height))
    return paint(width, height, doc.render, scale)
