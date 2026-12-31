"""Full sensor for imagery. Separate per-height reading lanes for essential information."""

import math
from numbers import Real

W, H = 1080, 1920
OUTPUT = "scale=iw:ih:out_color_matrix=bt709:out_range=tv:flags=accurate_rnd+bilinear,format=yuv420p,setsar=1/1"
# Design stress cases, in master pixels after centre-cover. Not platform guarantees.
UI = {"抖音": [212, 136, 420], "小红书": [232, 132, 448], "视频号": [220, 128, 432]}
SIDES = {f"{a}:9": math.ceil((W - H * 9 / a) / 2) for a in (20, 19.5, 16)}
PREVIEW = (H - W * 4 // 3) // 2
# Crop and UI occur together in a player. A feed tile is a separate view without controls.
PAD, RAIL_TOP = 24, 900
CENTER, BASELINE = W // 2, 1324
VIEWS = {
    f"{app}/{ratio}": (edge + PAD, top + PAD, W - edge - PAD, H - foot - PAD,
                       W - edge - rail - PAD, RAIL_TOP - PAD)
    for app, (top, rail, foot) in UI.items() for ratio, edge in SIDES.items()
}
VIEWS["3:4"] = (PAD, PREVIEW + PAD, W - PAD, H - PREVIEW - PAD, W, H)
LEFT, UPPER, RIGHT, LOWER, STOP, RISE = (
    fn(values) for fn, values in zip((max, max, min, min, min, min), zip(*VIEWS.values()))
)
BOX = LEFT, UPPER, RIGHT, LOWER
NOTCH = STOP, RISE
OUTLINE = [(LEFT, UPPER), (RIGHT, UPPER), (RIGHT, NOTCH[1]),
           NOTCH, (NOTCH[0], LOWER), (LEFT, LOWER)]
WIDTH = RIGHT - LEFT - 32
GUIDES = dict(ui=UI, sides=SIDES, preview=PREVIEW, box=BOX, w=W, h=H,
              railTop=RAIL_TOP, outline=OUTLINE, center=CENTER, notch=NOTCH)


def right_edge(bottom):
    return NOTCH[0] if bottom > NOTCH[1] else RIGHT


def lane(bottom, ink_width=None):
    """Return (optical axis, max advance). Only shift as far as the line requires."""
    right = right_edge(bottom)
    width = right - LEFT - 12
    written = width if ink_width is None else min(width, ink_width)
    return min(CENTER, right - 6 - written / 2), width


def overlaps(box):
    l, t, r, b = box
    return [key for key, (x, y, u, v, rail, start) in VIEWS.items()
            if l < x or t < y or r > u or b > v or (b > start and r > rail)]


def span(x, bottom):
    # Leave breathing room on both sides of the chosen axis.
    return max(1, 2 * min(x - LEFT, right_edge(bottom) - x) - 12)


def inside(box):
    l, t, r, b = box
    return LEFT <= l < r <= right_edge(b) and UPPER <= t < b <= LOWER


def projected(x, y, w, h, rx=0, ry=0, rot=0, bend=0, sway=0, d=1650, t=0,
              bounds=(0, 0, 1, 1)):
    """Match stage.metal's vertices, including the perspective divide around the canvas."""
    l, top, r, bottom = bounds
    if not (rx or ry or rot or bend or sway):
        return x + (l-.5)*w, y + (top-.5)*h, x + (r-.5)*w, y + (bottom-.5)*h
    if not math.isfinite(d) or d <= 0:
        raise ValueError("安全区投影的视距必须为正数")

    def turn(a, b, angle):
        c, s = math.cos(angle), math.sin(angle)
        return a * c - b * s, a * s + b * c

    # Each column is linear in v, so its two endpoints bound all six rows.
    xs, ys = [], []
    columns = [l, r]
    if bend or sway:
        columns.extend(i / 48 for i in range(49) if l < i / 48 < r)
    for u in columns:
        for v in (top - .5, bottom - .5):
            a, b, z = (u - 0.5) * w, v * h, 0
            if abs(bend) > 0.0001:
                theta = (u - 0.5) * bend
                a, z = w / bend * math.sin(theta), w / bend * (1 - math.cos(theta))
            if abs(sway) > 0.001:
                b += math.cos(u * 5 + t) * sway * 0.25
                z += math.sin(u * 5 + t) * sway
            b, z = turn(b, z, rx)
            a, z = turn(a, z, ry)
            a, b = turn(a, b, rot)
            scale = 1 + z / d
            if not scale > 0:
                raise ValueError("安全区投影越过镜头")
            xs.append(W / 2 + (x + a - W / 2) / scale)
            ys.append(H / 2 + (y + b - H / 2) / scale)
    return min(xs), min(ys), max(xs), max(ys)


class Guard:
    """Validate, never silently shrink the master, move a face or truncate a line."""

    def __init__(self, seconds):
        self.at = seconds
        self.kind = "主体"
        self.declared = False
        self.type_boxes = []

    def caption_risk(self, split, previous=()):
        """Native lettering may be inside the safe zone yet hidden by a subtitle.
        This is a review cue. A mask, moving crop or custom pass can clear it.
        """
        if len(self.type_boxes) == split:
            return
        for tag, boxes in (("同镜", self.type_boxes[:split]), ("转场", previous)):
            for x, y, r, b in boxes:
                for l, t, u, v in self.type_boxes[split:]:
                    dx, dy = min(r, u) - max(x, l), min(b, v) - max(y, t)
                    if dx > 8 and dy > max(6, min(v - t, b - y) * .14):
                        return tag

    def validate_box(self, box):
        if (
            not isinstance(box, (list, tuple))
            or len(box) != 4
            or not all(
                not isinstance(v, bool) and isinstance(v, Real) and math.isfinite(v)
                for v in box
            )
        ):
            raise ValueError(f"{self.at:.3f}s 安全区需要四个有限坐标 [左,上,右,下]")

    def __call__(self, box):
        self.validate_box(box)
        if not inside(box):
            actual = [round(v, 2) for v in box]
            raise ValueError(
                f"{self.at:.3f}s {self.kind} {actual} 超出可读安全区 {overlaps(box)[:2]}，此高度右沿至 {right_edge(box[3])}。"
                "请调整位置、断句或运动范围，背景继续满幅"
            )

    def protect(self, box):
        self(box)
        self.declared = True

    def circle(self, x, y, radius, pad=0):
        """An actual circular rim, excluding empty corners around the button rail."""
        self.validate_box([x, y, radius, pad])
        if not (radius > 0 and pad >= 0 and math.isfinite(radius + pad)):
            raise ValueError("主体圆的半径须为正，留白不能为负")
        r = radius + pad
        cut = NOTCH[1]
        if y - r < cut:
            self.protect([x - r, y - r, x + r, min(cut, y + r)])
        if y + r > cut:
            dx = r if y >= cut else math.sqrt(max(0, r * r - (cut - y) ** 2))
            self.protect([x - dx, max(cut, y - r), x + dx, y + r])

    def contour(self, points, pad=0):
        """Bound a projected convex silhouette separately above and below the rail."""
        points = list(points)
        if len(points) < 3 or not math.isfinite(pad) or pad < 0:
            raise ValueError("检查主体轮廓与留白")
        for x, y in points:
            if not math.isfinite(x) or not math.isfinite(y):
                raise ValueError("轮廓投影无效")
        cut = NOTCH[1] - pad
        xs, ys = zip(*points)
        if min(ys) < cut:
            self.protect([min(xs) - pad, min(ys) - pad,
                          max(xs) + pad, min(max(ys), cut) + pad])
        if max(ys) > cut:
            low = [x for x, y in points if y >= cut]
            for (x, y), (u, v) in zip(points, points[1:] + points[:1]):
                if min(y, v) < cut < max(y, v):
                    low.append(x + (u - x) * (cut - y) / (v - y))
            self.protect([min(low) - pad, max(cut, min(ys)) - pad,
                          max(low) + pad, max(ys) + pad])

    def crop(self, pixels):
        if pixels < -1e-5:
            raise ValueError(f"{self.at:.3f}s {self.kind} 取景裁掉主体 {abs(pixels):.1f}px，"
                             "请调整取景中心、缩放或画幅比例")

    def window(self, subject, uv, clip, w, h):
        """Map a normalized source subject through the actual fill/zoom and mask."""
        self.validate_box(subject)
        l, t, r, b = subject
        x, y, du, dv = uv
        if not (0 <= l < r <= 1 and 0 <= t < b <= 1 and du > 0 and dv > 0):
            raise ValueError("subject 应标明原素材 0–1 范围内的左、上、右、下")
        l, t, r, b = (l-x)/du, (t-y)/dv, (r-x)/du, (b-y)/dv
        self.crop(min((l-max(0,clip[0]))*w, (t-max(0,clip[1]))*h,
                      (min(1,clip[2])-r)*w, (min(1,clip[3])-b)*h))
        return l, t, r, b


class Ruler(Guard):
    """Measure signed clearance. Strict Guard is still used on every render."""

    def __init__(self, seconds, report):
        super().__init__(seconds)
        self.report = report

    def crop(self, pixels):
        if pixels < -1e-5:
            self.report.setdefault("first_out_s", self.at)
            self.report.setdefault("source_crop_s", self.at)
            if pixels < self.report.get("clearance_px", math.inf):
                self.report.update(clearance_px=float(pixels), at=self.at,
                                   edge="source", element=self.kind)

    def __call__(self, box):
        self.validate_box(box)
        l, t, r, b = box
        if r <= l or b <= t:
            raise ValueError("运动范围宽高须为正")
        # The notch is a union of two allowed half planes. The shorter exit
        # can be a small lift, even if the horizontal overshoot looks large.
        dx, dy = NOTCH[0] - r, NOTCH[1] - b
        limits = {"left": l - LEFT, "top": t - UPPER, "right": RIGHT - r,
                  "bottom": LOWER - b, "rail_x" if dx > dy else "rail_y": max(dx, dy)}
        edge = min(limits, key=limits.get)
        if not inside(box):
            self.report.setdefault("first_out_s", self.at)
        if limits[edge] < self.report.get("clearance_px", math.inf):
            self.report.update(clearance_px=float(limits[edge]), at=self.at,
                               edge=edge, element=self.kind)


def scene(shot, *, preview=False):
    if "focus" in shot:
        Guard(shot["at"]).protect(shot["focus"])
    for row in shot.get("layers", []):
        if "cover" in row and ("src" not in row or "part" in row or "decode" in row
                               or "plane" in row or row.get("core") or row.get("bleed") is False):
            raise ValueError("cover 用于满幅素材，自动保留原视野，用 subject 保护主体")
        if ("part" in row or "subject" in row) and "src" not in row:
            raise ValueError("part 和 subject 用于已经登记的素材图层")
        if "subject" in row and "decode" in row:
            raise ValueError("追踪原件 subject 时自动保留源视野，请在 pose 调整取景")
        if "bleed" in row.get("pose", {}):
            raise ValueError("请在图层上声明背景 bleed，不能在 pose 里绕过安全区")
        if row.get("bleed", False) is not False:
            if row["bleed"] is not True or not any(k in row for k in ("src", "bar", "svg")):
                raise ValueError("只有背景素材与装饰色块能设置 bleed")
        if "focus" in row:
            Guard(shot["at"]).protect(row["focus"])


def check_format(stream):
    if (
        stream.get("width"),
        stream.get("height"),
        stream.get("sample_aspect_ratio"),
        stream.get("display_aspect_ratio"),
    ) != (W, H, "1:1", "9:16") or any(
        float(m.get("rotation", 0)) % 360 for m in stream.get("side_data_list", [])
    ):
        raise ValueError("成片须为正向 1080×1920，显式 SAR 1:1、DAR 9:16")
    return dict(sar="1:1", dar="9:16", box=list(BOX), notch=list(NOTCH), center=CENTER)


def detector():
    """Read regions, not identities or text, from a 1/2 scale decoded frame."""
    from .runtime import WEBGPU
    if WEBGPU:
        from .desktop import regions
        return regions()
    import ctypes as C
    import cv2 as cv
    import numpy as np
    from .runtime import libs

    fn = C.CDLL(str(libs() / "safe.dylib")).regions
    fn.argtypes = [C.c_void_p, C.c_int, C.c_int, C.c_void_p, C.c_int]
    fn.restype = C.c_int
    out = np.empty((512, 5), np.float32)

    def detect(frame):
        small = cv.resize(frame, (W // 2, H // 2), interpolation=cv.INTER_AREA)
        img = cv.cvtColor(small, cv.COLOR_BGR2BGRA)
        n = fn(img.ctypes.data, W // 2, H // 2, out.ctypes.data, len(out))
        if n < 0:
            return None
        return [
            (bool(face), [round(float(v) * size) for v, size in zip(box, (W, H, W, H))])
            for face, *box in out[:n]
        ]

    return detect


def risks(at, regions, host):
    # Vision can see background signage and extras. Surface a time and the
    # largest questionable box per class for a human decision, never auto-crop.
    if regions is None:
        return [[at, "识别不可用，核对主体和画内字"]]
    reports = []
    for face, label in ((True, "人脸"), (False, "画内字")):
        hits = []
        for is_face, box in regions:
            if is_face != face:
                continue
            l, t, r, b = box
            if face:
                if r - l < 88:
                    continue
                t -= round((b - t) * 0.16)
            elif b - t < 20 or r - l < 40:
                continue
            hits.append(((b - t) * (r - l), [l, t, r, b]))
        if not hits and face and host:
            reports.append([at, "未定位主脸，请核对实际主体"])
        candidates = [p for p in hits if not inside(p[1])]
        if candidates:
            reports.append([at, label, max(candidates)[1]])
    return reports
