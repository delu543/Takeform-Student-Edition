"""Shot choreography on the dialogue clock. All poses are absolute-time, seekable and optional."""

import math
from bisect import bisect_right

import numpy as np

from . import safe

# Optical coordinates are independent of layer placement. A hold is a legitimate cue.
DEFAULT = dict(
    eye=(540.0, 690.0),
    camera=(0.0, 0.0, 1.0),
    focus=0.0,
    aperture=0.0,
    light=0.0,
    quiet=0.0,
    bed_db=0.0,
    energy=0.0,
    radius=365.0,
)
LIMITS = dict(camera=3, eye=2)
MODES = ("off", "full", "close", "circle", "inset", "split")
SMALL = ("circle", "inset", "split")


def ease(x):
    x = min(1.0, max(0.0, x))
    return x * x * x * (10 + x * (-15 + 6 * x))


def between(a, b, p):
    if isinstance(a, tuple):
        return tuple(between(x, y, p) for x, y in zip(a, b, strict=True))
    return a + (b - a) * p


def point(v, n):
    if not isinstance(v, (list, tuple)) or len(v) != n:
        raise ValueError("分镜坐标或镜头参数维数不符")
    return tuple(number(x) for x in v)


def number(x):
    if isinstance(x, bool) or not isinstance(x, (float, int)) or not math.isfinite(x):
        raise ValueError("调度值需要有限数字")
    return float(x)


class Track:
    """A shot's lead, optical axis and sound intensity change together, or separately."""

    def __init__(self, s):
        self.start, self.end = s["at"], s["end"]
        self.times, self.values, self.arcs, self.moves, self.leads = [], [], [], [], []
        nodes = s.get("blocking", [])
        if not isinstance(nodes, list):
            raise ValueError("blocking 应为成片时刻列表")
        prev, lead = dict(DEFAULT), ""
        if not nodes:
            nodes = [{}]
        for i, row in enumerate(nodes):
            if not isinstance(row, dict) or set(row) - set(DEFAULT) - {
                "at",
                "arc",
                "move",
                "lead",
            }:
                raise ValueError("检查 blocking 字段")
            t = number(row.get("at", self.start))
            if not self.start <= t <= self.end or (i and t <= self.times[-1]):
                raise ValueError("调度时间应在本场内严格递增")
            pose = prev.copy()
            for k in DEFAULT.keys() & row.keys():
                pose[k] = point(row[k], LIMITS[k]) if k in LIMITS else number(row[k])
            if not (
                0 < pose["camera"][2] <= 12
                and 0 <= pose["aperture"] <= 42
                and 0 <= pose["energy"] <= 1
                and 0 <= pose["quiet"] <= 1
                and 0 <= pose["light"] <= 1
                and 1 <= pose["radius"] <= 4096
                and -90 <= pose["bed_db"] <= 12
            ):
                raise ValueError("检查镜头焦距、虚化、光比和音乐增益")
            self.arcs.append(point(row.get("arc", (0, 0)), 2))
            length = t - self.times[-1] if i else 0
            move = number(row.get("move", length))
            if move < 0:
                raise ValueError("交接时长不能为负")
            self.moves.append(min(length, move))
            self.times.append(t)
            lead = row.get("lead", lead)
            if not isinstance(lead, str):
                raise ValueError("lead 描述观众此刻在看什么")
            self.leads.append(lead)
            self.values.append(pose)
            prev = pose

    def sample(self, t):
        j = bisect_right(self.times, t)
        i = max(0, j - 1)
        a = self.values[i]
        if not j or j == len(self.times) or t <= self.times[j] - self.moves[j]:
            return dict(a, lead=self.leads[i])
        k = ease(1 - (self.times[j] - t) / self.moves[j])
        b = self.values[j]
        z = {n: between(a[n], b[n], k) for n in a}
        z["eye"] = tuple(
            v + 4 * k * (1 - k) * d for v, d in zip(z["eye"], self.arcs[j])
        )
        return dict(z, lead=self.leads[j if k >= 0.5 else i])


class Lens:
    """Registered multi-plane travel, focus pulls, moving practical light and contact shadows."""

    def __init__(self, track, t):
        self.track = track
        self.time = t
        self.now = track.sample(t)

    def plane(
        self,
        x,
        y,
        w,
        h,
        *,
        depth=0.0,
        lag=0.0,
        shadow=0.0,
        roll=0.0,
        anchor=(540.0, 960.0),
    ):
        # A delayed support plane still racks focus with the lens at current time.
        q = self.track.sample(self.time - lag) if lag else self.now
        dx, dy, zoom = q["camera"]
        factor = 2 ** float(np.clip(depth, -3, 3))
        scale = zoom**factor
        px, py = anchor
        b = min(36.0, self.now["aperture"] * abs(depth - self.now["focus"]))
        return dict(
            x=px + (x - px) * scale - dx * factor,
            y=py + (y - py) * scale - dy * factor,
            w=w * scale,
            h=h * scale,
            rot=roll,
            blur=b,
            sh=shadow,
            sy=6 + 13 * factor,
            sp=6 + 11 * factor + b * 0.5,
        )

    def response(self, delay=0.16):
        """Camera impulse for a restrained secondary response. Settles during a hold."""
        before = self.track.sample(self.time - delay)
        return tuple(
            (p - b) * self.now["energy"] for p, b in zip(self.now["eye"], before["eye"])
        )

    def light(
        self, stage, color="FFDFB0", shade="10151F", angle=0.0, pattern=0.0, drift=0.0
    ):
        q = self.now
        if q["quiet"] or q["light"]:
            stage.field(
                *q["eye"],
                q["radius"],
                color,
                shade,
                q["light"],
                q["quiet"],
                angle=angle,
                pattern=pattern,
                phase=(self.time - self.track.start) * drift,
            )


def cast_spec(scene):
    value = scene.get("cast", "off")
    item = {"mode": value} if isinstance(value, str) else value
    if not isinstance(item, dict) or item.get("mode") not in MODES:
        raise ValueError("检查人物出场方式 cast")
    if item["mode"] != "off" and scene.get("base") != "stage":
        raise ValueError("cast 调度使用 stage 底层，避免重复绘制真人")
    for key in ("enter", "leave"):
        if number(item.get(key, 0)) < 0:
            raise ValueError("出场时长不能为负")
    if item.get("from", "off") not in ("off", "full", "close") or item.get(
        "to", "off"
    ) not in ("off", "full", "close"):
        raise ValueError("人物过渡端需为 off、full 或 close")
    if not 0 <= number(item.get("rim", 0)) <= 80 or number(item.get("round", 0)) < 0:
        raise ValueError("人物边界参数不正确")
    if item.get("enter", 0) + item.get("leave", 0) > scene["end"] - scene["at"] + 1e-6:
        raise ValueError("人物进退时间超过场长")
    if "center" in item:
        point(item["center"], 2)
    if "crop" in item:
        point(item["crop"], 2)
    if (
        any(not 0 <= v <= 1 for v in item.get("crop", ()))
        or not 1 <= number(item.get("zoom", 1)) <= 8
    ):
        raise ValueError("人物裁切中心为比例，放大率在 1–8 之间")
    return item


def auto_position(scene, w, h):
    """One stable position for the whole passage, not a jump at each crossing."""
    left, top, right, _ = safe.BOX
    x0 = left + 16 + w / 2
    hi = top + 24 + h / 2
    lo = 1215 - h / 2
    options = []
    for y in (lo, hi, (lo + hi) / 2):
        x1 = safe.right_edge(y + h / 2 + 12) - 16 - w / 2
        if x1 >= x0 and lo >= hi:
            options.extend([(x0, y), (x1, y)])
    if not options:
        raise ValueError("当前人物窗口尺寸需要更多空间，请指定中心或缩小尺寸")
    track = Track(scene)
    eyes = [
        track.sample(scene["at"] + (scene["end"] - scene["at"]) * i / 8)["eye"]
        for i in range(9)
    ]

    def distance(pos):
        x, y = pos
        return min(
            math.hypot(max(0, abs(x - a) - w / 2), max(0, abs(y - b) - h / 2))
            for a, b in eyes
        )

    return max(options, key=distance)


def home(mode):
    return (540.0, 960.0, 1080.0, 1920.0, 0.0, 1.2 if mode == "close" else 1.0, 1.0)


class Cast:
    def __init__(self, s):
        self.scene = s
        d = self.d = cast_spec(s)
        m = self.mode = d["mode"]
        self.crop = d.get("crop", (0.5, 0.435))
        if m in SMALL:
            w = number(d.get("width", 310 if m == "circle" else 423))
            h = (
                w
                if m == "circle"
                else number(d.get("height", 475 if m == "split" else w * 0.92))
            )
            if min(w, h) < 12:
                raise ValueError("人物窗口尺寸须为正")
            x, y = d.get("center") or auto_position(s, w, h)
            self.pose = (
                x,
                y,
                w,
                h,
                w * 0.5 if m == "circle" else d.get("round", 12),
                d.get("zoom", 1),
                1.0,
            )
        else:
            self.pose = (*home(m)[:5], d.get("zoom", home(m)[5]), float(m != "off"))

    def at(self, t):
        d = self.d
        if self.mode == "off":
            return self.pose
        # Frame quantization can sample just outside a decimal shot boundary.
        elapsed = max(0.0, t - self.scene["at"])
        remain = max(0.0, self.scene["end"] - t)

        def target(key):
            m = d.get(key, "off")
            if m == "off":
                x, y, w, h, r, z, _ = self.pose
                return (x, y + min(22, h * 0.05), w * 0.9, h * 0.9, r * 0.9, z, 0.0)
            return home(m)

        if elapsed < d.get("enter", 0):
            return between(target("from"), self.pose, ease(elapsed / d["enter"]))
        if remain < d.get("leave", 0):
            return between(target("to"), self.pose, ease(remain / d["leave"]))
        return self.pose

    def paint(self, stage, host, t):
        if self.mode == "off":
            return
        x, y, w, h, r, z, a = self.at(t)
        if a < 0.005:
            return
        edge = self.d.get("rim", 0)
        if self.mode in SMALL:
            # At the full-screen end of a reveal the mask becomes the picture border.
            if w <= self.pose[2] + 0.01 and h <= self.pose[3] + 0.01:
                if self.mode == "circle":
                    stage.guard.circle(x, y, w / 2, pad=edge)
                else:
                    stage.guard.protect(
                        [
                            x - w / 2 - edge,
                            y - h / 2 - edge,
                            x + w / 2 + edge,
                            y + h / 2 + edge,
                        ]
                    )
            if edge:
                stage.rect(
                    x,
                    y,
                    w + edge * 2,
                    h + edge * 2,
                    self.d.get("ink", "FFFDF9"),
                    a,
                    r=r + edge,
                )
        if not stage.dry:
            stage.p(
                host,
                x,
                y,
                w,
                h,
                r=r,
                a=a,
                z=z,
                cx=self.crop[0],
                cy=self.crop[1],
                dyn=True,
            )


def gain(bed, rate, scenes):
    """Only the added bed follows the shot cues. Never change dialogue or edit timing."""
    if not any("bed_db" in k for s in scenes for k in s.get("blocking", [])):
        return
    # Small control-rate buffer; interpolate samples in bounded blocks, avoiding clicks at cuts.
    knots, values = [0], [0.0]
    for s in scenes:
        tr = Track(s)
        for t in np.arange(s["at"], s["end"], 0.02):
            i = round(t * rate)
            if i == knots[-1]:
                values[-1] = tr.sample(t)["bed_db"]
            else:
                knots.append(i)
                values.append(tr.sample(t)["bed_db"])
    for i in range(0, len(bed), rate):
        block = bed[i : i + rate]
        g = np.interp(np.arange(i, i + len(block)), knots, values)
        block *= (10 ** (g / 20))[:, None]


def overview(plan):
    """Suggest a small number of edit points to study. No aesthetic thresholds gate delivery."""
    rows = []
    shapes = []
    for scene in plan["scenes"]:
        motion = Track(scene)
        actor = Cast(scene)
        if scene.get("cast") is not None:
            mode = actor.mode
        elif scene["base"] == "host":
            mode = "full"
        else:
            mode = (
                "custom"
                if scene.get("uses_host", True)
                and (scene.get("draw") or scene.get("render"))
                else "off"
            )
        shapes.append(mode)
        if scene.get("blocking"):
            for j, value in enumerate(motion.values):
                rows.append(
                    (
                        motion.times[j],
                        value["eye"],
                        motion.leads[j],
                        value["energy"],
                        mode,
                    )
                )
    moments = []
    for a, b in zip(rows, rows[1:]):
        span = b[0] - a[0]
        delta = math.dist(b[1], a[1])
        if delta > 420 or b[2] != a[2] or abs(a[3] - b[3]) > 0.4:
            moments.append(
                (
                    delta + 220 * abs(a[3] - b[3]) + 200 * (b[4] != a[4]),
                    dict(
                        at=b[0],
                        previous=a[2],
                        lead=b[2],
                        travel=round(delta),
                        gap=round(span, 3),
                    ),
                )
            )
    top = sorted(moments, key=lambda r: -r[0])[:5]
    return dict(
        cues=len(rows),
        cast_changes=sum(a != b for a, b in zip(shapes, shapes[1:])),
        study=sorted([r for _, r in top], key=lambda r: r["at"]),
    )
