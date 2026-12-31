"""Small opt-in moves. Pass the shot clock in seconds; no automatic style."""

import numpy as np

from . import safe
from .techniques import phase, register, reveal


def kinetic(
    stage,
    text,
    t,
    *,
    y,
    size,
    color,
    face="B",
    x=safe.CENTER,
    width=None,
    lead=0.24,
    rise=32,
    tracking=0,
    depth=0.33,
):
    """Staggered focus pull for a short phrase, settled on a single baseline."""
    from .stage import font, words

    if width is None:
        width = safe.span(x, y + size + rise) if x == safe.CENTER else safe.WIDTH
    if not text or size < 8 or lead <= 0 or width <= 0:
        raise ValueError("请核对短句、字重和时长")
    f = font(face, size)
    widths = [f.getlength(c) for c in text]
    total = sum(widths) + tracking * (len(text) - 1)
    if total <= 0:
        raise ValueError("字距过小")
    scale = min(1, width / total)
    pen = x - total * scale / 2
    for i, (letter, advance) in enumerate(zip(text, widths)):
        v = phase(t - i * lead / max(1, len(text) - 1), 0, lead)
        if letter.strip() and v > 0:
            words(
                stage,
                letter,
                pen + advance * scale / 2,
                y + rise * (1 - v),
                round(size * scale),
                face,
                color,
                a=v,
                rx=depth * (1 - v),
                blur=4 * (1 - v),
                shade=0.28,
                width=width,
            )
        pen += (advance + tracking) * scale


def match(landmark, start, finish, size, progress, roll=0, zoom=1):
    """Keep one visual landmark on the moving eye path through a match cut."""
    if min(*size, zoom) <= 0:
        raise ValueError("画面尺寸必须为正")
    t = phase(progress, 0, 1)
    target = [a + (b - a) * t for a, b in zip(start, finish, strict=True)]
    size = [d * (1 + (zoom - 1) * t) for d in size]
    angle = roll * (1 - t)
    x, y = register(landmark, target, size, angle)
    return dict(x=x, y=y, w=size[0], h=size[1], rot=angle)


def aperture(image, ctx):
    """render callback for a circular reveal in linear light, from the subject."""
    if ctx["previous"] is None:
        return image
    h, w = image.shape[:2]
    x, y = ctx["scene"].get("pivot", (safe.CENTER, safe.H * 0.46))
    yy, xx = np.ogrid[:h, :w]
    r = np.hypot(xx.astype("f") - x, yy.astype("f") - y)
    return reveal(
        ctx["previous"],
        image,
        r / max(float(r.max()), 1.0),
        phase(ctx["blend"], 0, 1),
        0.13,
    )


def shoot(stage, planes, eye, *, focus, focal, iris=0, principal=(540, 960)):
    """Truck or dolly through moving image planes. Coordinates right/down/forward.
    focus is an absolute Z plane. iris is the equivalent aperture diameter in pixels.
    Leave bleed off for content. Staging and movement are controlled by the author.
    """
    ex, ey, ez = eye
    if not (focus > ez and focal > 0 and iris >= 0):
        raise ValueError("核对机位、焦平面与光圈")
    for row in sorted(planes, key=lambda r: r["at"][2], reverse=True):
        data = row.copy()
        img = data.pop("image")
        x, y, z = data.pop("at")
        width = data.pop("width")
        height = data.pop("height", width * img.shape[0] / img.shape[1])
        if z <= ez or min(width, height) <= 0:
            raise ValueError("将图层放在镜头前方，宽高须为正")
        scale = focal / (z - ez)
        blur = min(48, 0.5 * iris * abs(z - focus) / (z - ez))
        stage.p(
            img,
            principal[0] + (x - ex) * scale,
            principal[1] + (y - ey) * scale,
            w=width * scale,
            h=height * scale,
            blur=blur,
            **data,
        )


def cue(src, duration, *, event, at, start, end, db, fade=0.12):
    """Put a source transient or downbeat at a spoken event without stretching.
    Trim either edge to real available handles; never move the sync point.
    """
    if not (0 <= event < duration and 0 <= start <= at < end and fade >= 0):
        raise ValueError("核对原声落点与素材范围")
    lo, hi = max(start, at - event), min(end, at + (duration - event))
    return dict(
        src=src,
        at=lo,
        end=hi,
        offset=round(max(0, event - (at - lo)), 9),
        db=db,
        fade_in=min(fade, at - lo),
        fade_out=min(fade, hi - at),
    )
