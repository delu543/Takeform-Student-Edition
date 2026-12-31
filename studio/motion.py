"""Cadence diagnostics on decoded pixels. Report evidence, never grade an artistic pause."""

from fractions import Fraction
import math
from pathlib import Path
import subprocess

import cv2 as cv
import numpy as np

from .runtime import ff, probe


def measure(images, fps, at=0):
    """Track the same corners forward and backward from the middle of each triplet."""
    speeds, changes, holds = [], [], 0
    count = 0
    last = prev = None
    for count, current in enumerate(images, start=1):
        if prev is not None and np.array_equal(prev, current):
            holds += 1
        if last is not None:
            points = cv.goodFeaturesToTrack(prev, 48, .009, 13, blockSize=7)
            if points is not None:
                def track(img):
                    return cv.calcOpticalFlowPyrLK(prev, img, points, None, winSize=(23, 23),
                                                   maxLevel=2)
                left, ls, le = track(last)
                right, rs, re = track(current)
                keep = ((ls == 1) & (rs == 1) & (le < 14) & (re < 14)).ravel()
                if keep.sum() >= 5:
                    fwd = right[keep] - points[keep]
                    back = points[keep] - left[keep]
                    speeds.append(np.median(np.linalg.norm(fwd, axis=2)))
                    jump = float(np.median(np.linalg.norm(fwd - back, axis=2)))
                    changes.append((jump, count-2))
        last, prev = prev, current
    result = dict(frames=count, measured=len(changes), identical_pairs=holds)
    if not changes:
        return dict(result, note="特征点不足，请看原片或换取景区域")
    def percentile(values, q):
        return round(float(np.percentile(values, q)), 4)
    peak, frame = max(changes)
    return dict(result, median_step_px=percentile(speeds, 50),
                change_p90_px=percentile([c for c, i in changes], 90),
                peak_change_px=round(peak, 4), inspect_at=round(at+frame/fps, 4))


def window(roi, w, h):
    if len(roi) != 4 or any(type(v) is not int for v in roi):
        raise ValueError("运动取景用四个像素整数")
    l, t, r, b = roi
    if l < 0 or t < 0 or r > w or b > h or r-l < 16 or b-t < 16:
        raise ValueError("运动取景超出画幅或过小")
    return l, t, r-l, b-t


def inspect(file, at, span, roi):
    file = Path(file).resolve(strict=True)
    stream = next(s for s in probe(file)["streams"] if s["codec_type"] == "video")
    fps = float(Fraction(stream["avg_frame_rate"]))
    l, t, w, h = window(roi, stream["width"], stream["height"])
    if at < 0 or span <= 0 or not np.isfinite(at + span):
        raise ValueError("请指定有效的成片时间范围")
    first = math.ceil(at*fps - 1e-7)
    requested = round(span*fps)
    if requested < 3:
        raise ValueError("运动抽检至少需要三帧")
    at = first/fps
    cmd = ff("-threads", 2, "-ss", max(0., at-1e-6), "-i", file, "-an",
             "-frames:v", requested, "-vsync", 0,
             "-vf", f"crop={w}:{h}:{l}:{t}:exact=1,format=gray",
             "-f", "rawvideo", "pipe:1")
    with subprocess.Popen(cmd, stdout=subprocess.PIPE) as proc:
        def frames():
            while packet := proc.stdout.read(w*h):
                if len(packet) != w*h:
                    raise ValueError("运动抽检解码不完整")
                yield np.frombuffer(packet, np.uint8).reshape(h, w)
        try:
            result = measure(frames(), fps, at)
        finally:
            proc.stdout.close()
        if proc.wait() or result["frames"] < 3:
            raise ValueError("运动抽检需要至少三帧，请核对时间范围")
    return dict(at=at, span=span, roi=roi, fps=fps, **result)


def requests(plan, cat):
    """User-defined windows win. Otherwise test the largest moving part per shot."""
    from .picture import anim
    for scene in plan["scenes"]:
        if "motion_probe" in scene:
            q = scene["motion_probe"]
            window(q["roi"], 1080, 1920)
            if not (scene["at"] <= q["at"] < q["at"]+q["span"] <= scene["end"]+1e-6
                    and q["span"]*plan["fps"] >= 3):
                raise ValueError("motion_probe 必须位于本场内，至少三帧")
            yield dict(at=q["at"], span=q["span"], roi=q["roi"], origin="authored")
            continue
        options = []
        for layer in scene.get("layers", []):
            pose = layer.get("pose", {})
            view = pose.get("view")
            if "part" not in layer or not isinstance(view, list) or min(view) == max(view):
                continue
            start, stop = layer.get("at", scene["at"]), layer.get("end", scene["end"])
            if stop-start < max(.25, 4/plan["fps"]):
                continue
            x = round(anim(pose.get("x", 540), .5))
            y = round(anim(pose.get("y", 720), .5))
            radius = min(260, round(anim(pose.get("w", 320), .5)*.3))
            span = min(3., (stop-start)*.7)
            roi = [max(0, x-radius), max(0, y-radius), min(1080, x+radius), min(1920, y+radius)]
            if roi[2]-roi[0] >= 32 and roi[3]-roi[1] >= 32:
                mesh = "mesh" in cat[layer["src"]].get("poses", {})
                options.append((radius, dict(at=round((start+stop-span)/2, 5), span=span, roi=roi,
                                             origin="mesh" if mesh else "keys", src=layer["src"])))
        if options:
            yield max(options, key=lambda pair: pair[0])[1]


def audit(folder, plan, cat):
    rows = []
    for q in requests(plan, cat):
        data = inspect(folder/"film.mp4", q["at"], q["span"], q["roi"])
        rows.append({**q, **data})
    return rows
