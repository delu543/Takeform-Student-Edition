# Compositing primitives. All geometry is authored in 1080 x 1920 design units.
import ctypes as C
import os, math, itertools, weakref
from functools import lru_cache
import numpy as np
import cv2 as cv
from .typekit import font, mask
from .runtime import NATIVE, libs, WEBGPU
from .safe import W, H, projected

cv.setNumThreads(2)
P, I = C.c_void_p, C.c_int
if WEBGPU:
    from .desktop import Motion
else:
    vt = C.CDLL(str(libs() / "motion.dylib"))
    vt.createSession.argtypes = [I, I, I]
    vt.createSession.restype = P
    vt.runMotion.argtypes = [P, P, P, P, C.c_float, I]
    vt.runMotion.restype = I
    vt.retire.argtypes = [P]
    vt.retire.restype = None


    class Motion:
        def __init__(self, w, h):
            self.w, self.h = w, h
            self.s = vt.createSession(w, h, 1)
            if not self.s:
                raise RuntimeError("VideoToolbox 不支持此尺寸或机型")

        def __call__(self, k, p, q, a):
            v = np.empty_like(p)
            if not (
                p.shape == q.shape == (self.h, self.w, 3)
                and p.flags.c_contiguous
                and q.flags.c_contiguous
                and p.dtype == q.dtype == np.uint8
            ):
                raise ValueError("expected contiguous BGR uint8 pair")
            if vt.runMotion(self.s, p.ctypes.data, q.ctypes.data, v.ctypes.data, a, k):
                raise RuntimeError("VideoToolbox interpolation failed")
            return v

        def __del__(self):
            if self.s:
                vt.retire(self.s)


def sat(v):
    return min(1, max(0, v))


def eased(t, start=0, stop=1):
    q = sat((t - start) / (stop - start))
    return q * q * (3 - 2 * q)


def release(t, a, b):
    return 1 - (1 - sat((t - a) / (b - a))) ** 4


def rgb(c):
    return tuple(int(c[j : j + 2], 16) for j in (4, 2, 0))


# Pointer reuse alone must never identify an evicted GPU texture.
_ids = itertools.count(1)
_static = {}


# Exact identities only. Never mask live action, signs or captured text.
_type_textures = {}


def _glyph(image):
    key = id(image)
    _type_textures[key] = weakref.ref(image, lambda _: _type_textures.pop(key, None))
    return image


def texture_id(img):
    a = id(img)
    if a not in _static:
        _static[a] = (weakref.ref(img, lambda _: _static.pop(a, None)), next(_ids))
    return _static[a][1]


class Obj(C.Structure):
    _fields_ = [
        ("idn", C.c_long),
        ("w", I),
        ("h", I),
        ("pixels", P),
        ("f", C.c_float * 40),
    ]


if not WEBGPU:
    lib = C.CDLL(str(libs() / "scene.dylib"))
    lib.openStage.argtypes = [C.c_char_p]
    lib.run.argtypes = [I, P, P]
    if lib.openStage(os.fsencode(NATIVE / "stage.metal")):
        raise RuntimeError("Metal shader unavailable")


def col(s):
    return tuple(v / 255 for v in rgb(s)[::-1]) if isinstance(s, str) else s


wh = "fffdf7"
bk = "101116"
red = "fd4228"
silver = "c9d7ea"
ember = "ff5b35"
pearl = "edece8"
dummy = np.full((2, 2, 4), 255, np.uint8)


class Stage:
    def __init__(self, t, *, dry=False):
        self.t = t
        self.dry = dry
        self.guard = None
        self.layers = []
        self.keep = []
        self.pins = {}
        self.media = set()
        self.letter_masks = set()
        self.observer = None

    def p(
        self,
        img,
        x=540,
        y=960,
        w=None,
        h=None,
        *,
        a=1,
        rot=0,
        rx=0,
        ry=0,
        bend=0,
        sway=0,
        d=1650,
        c="ffffff",
        m=0,
        r=0,
        dyn=False,
        blur=0,
        shine=0,
        soft=0,
        z=1,
        cx=0.5,
        cy=0.5,
        uv=None,
        k=None,
        clip=(0, 0, 1, 1),
        vign=0,
        streak=None,
        t=None,
        rf=(0, 0, 0, 0),
        extra=(0, 0, 0, 0),
        key=None,
        sh=0,
        sp=42,
        sy=25,
        sx=0,
        swipe=0,
        bleed=None,
        subject=None,
        pins=None,
    ):
        if a < 0.001:
            return
        if img.ndim != 3 or img.shape[2] not in (3, 4) or img.dtype != np.uint8:
            raise ValueError("Only uint8 BGR or BGRA textures are supported")
        ih, iw = img.shape[:2]
        if w == None:
            w = h * iw / ih if h != None else iw
        if h == None:
            h = w * ih / iw
        if w < 0.3 or h < 0.3:
            return
        if id(img) in _type_textures:
            self.media.add("type")
        if self.observer is not None and m in (0, 11):
            self.observer(img, x, y, w, h, r, z, a)
        if self.guard and (bleed is False or id(img) in _type_textures):
            box = projected(
                x, y, w, h, rx, ry, rot, bend, sway, d, self.t if t is None else t
            )
            self.guard(box)
            if id(img) in _type_textures and a >= .2 and blur < 2:
                self.guard.type_boxes.append(box)
        if self.dry and subject is None and not pins:
            return
        sx0 = min(1.0, w / h * ih / iw) / z
        sy0 = min(1.0, h / w * iw / ih) / z
        if uv == None:
            uv = (
                (
                    min(1.0 - sx0, max(0, cx - sx0 * 0.5)),
                    min(1.0 - sy0, max(0, cy - sy0 * 0.5)),
                    sx0,
                    sy0,
                )
                if m not in (1, 2, 3, 7, 8)
                else (0, 0, 1, 1)
            )
        if pins:
            from .fusion import landmarks
            landmarks(self, pins, uv, clip, (x, y, w, h, rx, ry, rot, bend, sway, d,
                                             self.t if t is None else t))
        if subject is not None and self.guard:
            bounds = self.guard.window(subject, uv, clip, w, h)
            self.guard.protect(projected(
                x, y, w, h, rx, ry, rot, bend, sway, d,
                self.t if t is None else t, bounds=bounds,
            ))
        if self.dry:
            return
        if sh > 0.001:
            self.p(
                dummy,
                x + sx,
                y + sy,
                w + sp * 3.34,
                h + sp * 3.34,
                m=2,
                bleed=True,
                c="050407",
                a=sh * a,
                k=(0, sp, 0, 0),
                r=r,
                rx=rx,
                ry=ry,
                rot=rot,
                bend=bend,
                sway=sway,
                d=d,
            )
        if k == None:
            k = (blur, 0, shine, soft)
        if swipe:
            extra = (0, 0, 0, swipe)
        vals = (
            x,
            y,
            w,
            h,
            rx,
            ry,
            bend,
            sway,
            rot,
            d,
            m,
            r,
            *col(c),
            a,
            *uv,
            *k,
            *clip,
            vign,
            float(streak != None),
            streak or 0,
            self.t if t == None else t,
            *rf,
            *extra,
        )
        if not img.flags.c_contiguous:
            img = np.ascontiguousarray(img)
            dyn = True
        if img.shape[2] != 4:
            img = cv.cvtColor(img, cv.COLOR_BGR2BGRA)
            dyn = True
        if key == None:
            key = -1 - len(self.layers) if dyn else texture_id(img)
        self.keep.append(img)
        self.layers.append(Obj(key, iw, ih, img.ctypes.data, (C.c_float * 40)(*vals)))

    def vector(self, draw, x=540, y=960, w=W, h=H, *, scale=1, core=False, **pose):
        """A Skia canvas or inline SVG with Metal perspective, motion and masks."""
        from .vector import paint, svg
        dynamic = callable(draw)
        if self.dry:
            img = dummy
        elif dynamic:
            img = paint(w, h, draw, scale)
        else:
            img = svg(draw, w, h, scale)
        if pose.get("a", 1) >= .001:
            self.media.add("vector")
        self.p(img, x, y, w, h, dyn=dynamic, bleed=not core, **pose)

    def finish(self, *, lettering=True):
        rows = [(row, texture) for i, (row, texture) in enumerate(zip(self.layers, self.keep, strict=True))
                if lettering or (id(texture) not in _type_textures and i not in self.letter_masks)]
        if WEBGPU:
            from .gpu import renderer
            return renderer().compose(rows)
        layers = [row for row, _ in rows]
        b = (Obj * len(layers))(*layers)
        out = np.empty((1920, 1080, 4), np.uint8)
        if lib.run(len(b), C.addressof(b), out.ctypes.data):
            raise RuntimeError("GPU command failed")
        return cv.cvtColor(out, cv.COLOR_BGRA2BGR)

    def bg(self, idx=0, x=-0.28, y=-0.38):
        data = [
            ("06080c", "263242", "0b0606", 0.036, 0.19),
            ("d8d9dc", "ffffff", "0c0904", 0.048, 0.074),
            ("11090a", "92261d", "390600", 0.056, 0.24),
            ("0a0b0e", "474545", "1f1211", 0.043, 0.36),
            ("ee2819", "ff5a28", "170100", 0.059, 0.25),
            ("080b13", "263c66", "111105", 0.043, 0.25),
            ("030305", "251d1e", "100803", 0.02, 0.43),
        ]
        a, b, c, q, v = data[idx]
        self.p(
            dummy,
            w=1080,
            h=1920,
            m=1,
            bleed=True,
            c=a,
            k=(x, y, q, v),
            rf=(*col(b), 0),
            extra=(*col(c), 0),
        )

    def rect(self, x, y, w, h, c=bk, a=1, **kw):
        self.p(dummy, x, y, w, h, m=3, a=a, c=c, **kw)

    def glass(
        self,
        img,
        x,
        y,
        w,
        h,
        *,
        edge=9.0,
        refraction=0.035,
        glint=0.0,
        frost=0.0,
        tint="FFFFFF",
        **kwargs,
    ):
        """Local, texture-space refraction. Input is the actual live or recorded plate."""
        if not 0 <= frost <= 18 or not 0 <= refraction <= 0.2 or edge < 0:
            raise ValueError("检查介质厚度与折射参数")
        self.p(
            img, x, y, w, h, m=11, k=(edge, refraction, glint, frost), c=tint, **kwargs
        )

    def field(
        self,
        x,
        y,
        radius,
        color,
        shade,
        light,
        quiet,
        *,
        angle=0.0,
        pattern=0.0,
        phase=0.0,
    ):
        """A moving elliptical light with optional cast shadows, before type and presenter."""
        self.p(
            dummy,
            540,
            960,
            W,
            H,
            m=10,
            c=color,
            k=(x, y, radius, angle),
            rf=(*col(shade), quiet),
            extra=(pattern, phase, light, 0),
            bleed=True,
        )

    def grad(self, y, h, a=0.8, c="050507", dn=True):
        top = (y - h / 2) / 1920
        end = top + h / 1920
        self.p(
            dummy,
            540,
            960,
            W,
            H,
            m=7,
            bleed=True,
            c=c,
            a=a,
            k=(0, 1, top, end) if dn else (0, -1, -end, -top),
        )


def rad(a):
    return a * math.pi / 180


def mix(a, b, t):
    return a + (b - a) * t


def ease(x, a=0, b=1):
    return eased(x, a, b)


def power(x, a=0, b=1):
    t = sat((x - a) / (b - a))
    return 16 * t**5 if t < 0.5 else 1 - 16 * (1 - t) ** 5


def flutter(x):
    return math.sin(2 * math.pi * x)


def bgra(p):
    return (
        cv.cvtColor(p, cv.COLOR_BGR2BGRA)
        if p.shape[2] == 3
        else np.ascontiguousarray(p)
    )


@lru_cache(180)
def ink(s, sz, f="B", tr=0, stroke=0, out=False):
    return _glyph(mask(font(f, sz).path(s, tr), stroke, out))


@lru_cache(40)
def bevel(s, sz, f, tr, bevel):
    p = ink(s, sz, f, tr).copy()
    d = cv.distanceTransform(np.uint8(p[:, :, 3] > 96), cv.DIST_L2, 5)
    d = cv.GaussianBlur(d, (5, 5), 0.88)
    b = np.minimum(1, d / bevel)
    height = bevel * np.sqrt(1 - (1 - b) ** 2)
    v, u = np.gradient(cv.GaussianBlur(height, (5, 5), 1.03))
    p[:, :, 2] = np.clip((-u * 0.72 + 1) * 127.5, 0, 255)
    p[:, :, 1] = np.clip((-v * 0.72 + 1) * 127.5, 0, 255)
    p[:, :, 0] = np.clip(b * 255, 0, 255)
    return _glyph(p)


def words(
    l,
    s,
    x,
    y,
    sz,
    f="B",
    c=wh,
    a=1,
    side=0,
    tr=0,
    width=980,
    stretch=1,
    lift=0,
    out=False,
    shade=0,
    be=0,
    th=0,
    tilt=0,
    **kw,
):
    if "bleed" in kw:
        raise ValueError("文字不可豁免安全区")
    if a < 0.003 or not s.strip():
        return
    sz0 = round(sz)
    if sz0 < 8:
        return
    if be:
        img = bevel(s, sz0, f, tr, be)
    else:
        img = ink(s, sz0, f, tr, max(1, round(sz / 102)) if out else 0, out)
    h, w = img.shape[:2]
    w *= stretch
    z = min(1, width / w)
    w *= z
    h *= z
    x += side * (w / 2 - 3)
    v = dict(uv=(0, 0, 1, 1), **kw)
    if lift:
        op = release(lift, 0, 0.31)
        if lift < 0.001:
            return
        y += (1 - op) * sz * 0.63
        a *= op
        v.update(clip=(0, 0, 1, op))
    if shade:
        l.p(
            img,
            x + 1,
            y + 5,
            w,
            h,
            a=a * shade,
            c="010103",
            blur=7,
            **{k: u for k, u in v.items() if k != "blur"},
        )
        l.p(
            img,
            x + 1,
            y + 3,
            w,
            h,
            a=a * 0.72 * shade,
            c="000103",
            blur=2.4,
            **{k: u for k, u in v.items() if k != "blur"},
        )
    if th:
        for j in range(10, 0, -1):
            l.p(
                img,
                x + j * th * tilt / 10,
                y + j * th / 10,
                w,
                h,
                a=a,
                c="490f0c" if c in (red, ember) else "3b404b",
                m=4,
                **v,
            )
    l.p(img, x, y, w, h, a=a, c=c, m=4 if be else 0, **v)


def fill(l, s, x, y, sz, f="B", c=wh, a=1, tr=0, width=1020, side=0, **kw):
    words(l, s, x, y, sz, f, c, a, side, tr, width, **kw)


def flow(
    l,
    s,
    x,
    y,
    sz,
    f,
    c,
    clock,
    width=944,
    span=0.28,
    dist=75,
    tr=0,
    side=0,
    angle=0,
    **kw,
):
    fo = font(f, sz)
    width0 = fo.getlength(s) + tr * (len(s) - 1)
    shr = min(1, width / width0)
    w = width0 * shr
    x = x + (side - 1) * w / 2
    for j, u in enumerate(s):
        w0 = (fo.getlength(u) + tr) * shr
        z = release(clock - j * span / max(1, len(s) - 1), 0, 0.33)
        if u != " " and z > 0:
            words(
                l,
                u,
                x + w0 * 0.5,
                y + dist * (1 - z),
                round(sz * shr),
                f,
                c,
                z,
                rot=(1 - z) * angle,
                **kw,
            )
        x += w0


def note(l, s, x, y, c=wh, a=1, sz=37, side=0, tr=2):
    words(l, s, x, y, sz, "m", c, a, side, tr)


def line(l, x, y, w, c, a=1, rot=0, q=2):
    l.rect(x, y, w, q, c, a, rot=rot)


def badge(l, s, x, y, sz=34, c=red, fc=wh, a=1, **kw):
    p = ink(s, sz, "b", 1)
    w = p.shape[1] + sz * 0.98
    l.rect(x, y, w, sz * 1.55, c, a, r=sz * 0.12, **kw)
    words(l, s, x, y, sz, "b", fc, a, 0, 1, **kw)


def transition(stage, last, mode, u, color=red):
    if mode == "cut" or u >= 1:
        return
    l = stage
    p = bgra(last)
    k = ease(u)
    from math import sin, pi

    # Animate the reveal, keeping the outgoing composition in register.
    if mode == "pop":
        l.p(p, blur=k * 27, a=(1 - u) ** 2)
        l.rect(540, 960, W, H, "fff6dd", 0.18 * (1 - u) ** 3)
    if mode == "shutter":
        for lo, hi in ((0, (1 - k) / 2), ((1 + k) / 2, 1)):
            l.p(
                p, clip=(0, lo, 1, hi), blur=32 * sin(pi * u), streak=pi / 2, a=1 - u**5
            )
    if mode in ("pull", "push"):
        l.p(p, swipe=-k if mode == "pull" else 1 - k, blur=18 * sin(pi * u), streak=0)
    if mode == "drift":
        l.p(p, blur=18 * k, a=1 - k)
