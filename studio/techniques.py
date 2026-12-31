"""Independent timing, registration, camera and mixing primitives. No look or cut list."""

from math import cos, sin
import runpy
import numpy as np
from .narrative import trace_story


def extension(project, name):
    src = project / "scenes" / name
    if src.is_symlink() or src.resolve().parent != project / "scenes":
        raise ValueError("扩展须为本期自己的本地代码")
    return runpy.run_path(str(src))


def beats(plan, cat, seq):
    """Absolute seconds of spoken anchors after cuts, including repeated takes."""
    result = {}
    for group in trace_story(plan, cat, seq, selected_only=True):
        result.setdefault(group["label"], []).extend(
            t for m in group["points"] for t in m["at"]
        )
    return {k: tuple(sorted(v)) for k, v in result.items()}


def phase(t, start, end):
    """C2-continuous move with zero speed and acceleration at the handles."""
    if end <= start:
        raise ValueError("动作须有时长")
    x = min(1.0, max(0.0, (t - start) / (end - start)))
    return x * x * x * (10 + x * (6 * x - 15))


def register(point, target, size, angle=0.0):
    """Place a rotated plane so its normalized landmark hits target in screen pixels."""
    dx, dy = ((u - 0.5) * w for u, w in zip(point, size, strict=True))
    c, s = cos(angle), sin(angle)
    return target[0] - dx * c + dy * s, target[1] - dy * c - dx * s


def project(points, eye, target, focal, center=(540, 960), up=(0, 1, 0)):
    """Look-at camera. Return x,y and positive forward depth, in input order."""

    def unit(v):
        length = np.linalg.norm(v)
        if length < 1e-8:
            raise ValueError("摄影机的视轴或上轴退化")
        return v / length

    eye = np.asarray(eye, float)
    f = unit(np.asarray(target, float) - eye)
    r = unit(np.cross(f, up))
    xyz = (np.asarray(points, float) - eye) @ np.stack((r, np.cross(f, r), f)).T
    if focal <= 0 or np.any(xyz[..., 2] <= 0):
        raise ValueError("请先裁掉近裁剪面外的几何")
    xyz[..., :2] = center + xyz[..., :2] * focal / xyz[..., 2:]
    return xyz


def reveal(old, new, field, t, soft):
    """Linear-light Rec.709 reveal driven by a live depth, luminance or matte field."""
    if old.shape != new.shape or old.shape[:2] != field.shape or soft <= 0:
        raise ValueError("前后帧、遮罩尺寸或羽化不符")
    if t <= 0:
        return old.copy()
    if t >= 1:
        return new.copy()
    a = np.clip(((1 + soft) * t - field.astype("f")) / soft, 0, 1)[..., None]
    a = a * a * (3 - 2 * a)
    code = np.arange(256, dtype="f") / 255
    linear = np.where(code < 0.081, code / 4.5, ((code + 0.099) / 1.099) ** (1 / 0.45))
    x = linear[old] * (1 - a) + linear[new] * a
    return (
        np.rint(255 * np.where(x < 0.018, 4.5 * x, 1.099 * x**0.45 - 0.099))
        .clip(0, 255)
        .astype("uint8")
    )


def dip(track, rate, start, end, db, attack, release):
    """Change only the requested bed. Smooth cosine handles, no edge clicks."""
    if not 0 <= start < end <= len(track) / rate or min(attack, release) <= 0 or db > 0:
        raise ValueError("检查音乐退让时间、衰减与回升")
    lo, hi = max(0, round((start - attack) * rate)), min(
        len(track), round((end + release) * rate)
    )
    t = np.arange(lo, hi) / rate
    amount = np.clip(
        np.minimum(1 + (t - start) / attack, 1 + (end - t) / release), 0.0, 1.0
    )
    gain = 1 + (10 ** (db / 20) - 1) * (0.5 - 0.5 * np.cos(np.pi * amount))
    track[lo:hi] *= gain[:, None] if track.ndim == 2 else gain


def bed_curve(bed, rate, marks):
    """Ride a score in dB between absolute dialogue cues without overshoot or steps.

    Hold the outer gains, with zero slope at either endpoint. Bounded memory
    even for a long programme. The supplied bed can be mono or stereo.
    """
    from scipy.interpolate import PchipInterpolator

    points = np.asarray(marks, dtype=float)
    if (points.ndim != 2 or points.shape[1] != 2 or len(points) < 2
            or not np.isfinite(points).all() or rate <= 0
            or points[0, 0] < 0 or points[-1, 0] > (len(bed) + .5) / rate
            or np.any(np.diff(points[:, 0]) <= 0)):
        raise ValueError("配乐曲线需要至少两个递增、片内的 [成片秒, 相对 dB] 节点")
    at, gain = points.T
    curve = PchipInterpolator(np.r_[at[0] - 1, at, at[-1] + 1],
                              np.r_[gain[0], gain, gain[-1]])
    for a in range(0, len(bed), 96000):
        block = bed[a:a + 96000]
        t = np.arange(a, a + len(block)) / rate
        g = 10 ** (curve(np.clip(t, at[0], at[-1])) / 20)
        block *= g[:, None] if block.ndim == 2 else g
