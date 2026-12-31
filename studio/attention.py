"""Read-only composition cues. Contrast and motion locate candidates, not human gaze."""

import math
from bisect import bisect_right
from collections import Counter
from pathlib import Path

import cv2 as cv
import numpy as np
from scipy.io import wavfile

from .blocking import Track
from . import sequence
from .runtime import load, save


def visual(y, previous, eye=None, radius=365):
    """Two separated peaks of local contrast + change above the typical subtitle band."""
    frame = cv.resize(y, (81, 144), interpolation=cv.INTER_AREA).astype("f")[:92]
    base = cv.GaussianBlur(frame, (0, 0), 2.8)
    change = (
        cv.absdiff(frame, previous) if previous is not None else np.zeros_like(frame)
    )
    contrast = cv.absdiff(frame, base)
    signal = cv.GaussianBlur(contrast + 0.44 * change, (0, 0), 4.2)
    _, strength, _, (x, y0) = cv.minMaxLoc(signal)
    v, u = np.ogrid[: frame.shape[0], : frame.shape[1]]
    signal[(u - x) ** 2 + (v - y0) ** 2 < 20**2] = 0
    _, second, _, (xx, yy) = cv.minMaxLoc(signal)
    scale = 1080 / 81
    axis = [round((x + 0.5) * scale), round((y0 + 0.5) * scale)]
    out = dict(
        peak=axis if strength >= 1 else None,
        other=[round((xx + 0.5) * scale), round((yy + 0.5) * scale)]
        if second >= 1
        else None,
        rival=round(second / max(1.0, strength), 2),
        luma=round(float(frame.mean()), 1),
        motion=round(float(change.mean()), 2),
        contrast=round(float(contrast.mean()), 2),
    )
    if eye is not None and out["peak"]:
        out["offset"] = round(math.dist(axis, eye) / radius, 2)
    return frame, out


def sound(folder):
    # A cue comes from the accepted voice and post-score programme, before AAC.
    if not (folder / "voice.wav").is_file() or not (folder / "mix.wav").is_file():
        return lambda t: {}
    sr, voice = wavfile.read(folder / "voice.wav", mmap=True)
    hz, mix = wavfile.read(folder / "mix.wav", mmap=True)
    if sr != hz or voice.shape != mix.shape:
        return lambda t: {}

    def measure(t):
        a = max(0, round(sr * (t - 0.1)))
        b = min(len(voice), round(sr * (t + 0.1)))

        def rms(x):
            return round(
                10 * math.log10(max(1.0e-10, float(np.mean(x.astype("f") ** 2)))), 1
            )

        return dict(voice_db=rms(voice[a:b]), mix_db=rms(mix[a:b])) if b > a else {}

    return measure


def summarize(rows, step):
    modes = Counter()
    places = Counter()
    candidates = []

    def note(kind, t, detail, priority):
        candidates.append((priority, dict(at=t, kind=kind, reason=detail)))

    last = None
    for q in rows:
        t = q["at"]
        mode = q["cast"]
        modes[mode] += 1
        if mode in ("circle", "inset", "split") and q.get("actor"):
            x, y = q["actor"]
            places[(mode, round(x / 96), round(y / 96))] += 1
            if (
                q.get("eye")
                and q.get("lead") != "host"
                and math.dist((x, y), q["eye"]) < q.get("width", 0) * 0.6
            ):
                note("occlusion", t, "人物窗口进入主视区，检查遮挡和重叠", 4)
        if q.get("offset", 0) > 1.37 and q["rival"] > 0.76 and q["contrast"] > 4:
            note(
                "rivals",
                t,
                "画面有两个较强中心，复核主次和字幕层级",
                2 + min(0.8, q["offset"] / 8),
            )
        if last and q["peak"] and last["peak"]:
            jump = math.dist(q["peak"], last["peak"])
            if jump > 740 and q["motion"] > 15:
                note(
                    "handoff",
                    t,
                    "视觉强点远跳，核对视线交接、动作和声音",
                    1 + jump / 1000,
                )
            if (
                q.get("voice_db", 0) < -39
                and q["motion"] > 18
                and q.get("mix_db", -90) > -30
            ):
                note("rest", t, "原声换气处画面和混音一同加强，检查是否抢拍", 2.6)
        last = q
    if places:
        (mode, x, y), n = places.most_common(1)[0]
        if n * step >= 8 and n >= 0.68 * sum(places.values()):
            t = next(
                row["at"]
                for row in rows
                if row["cast"] == mode
                and row.get("actor")
                and [round(a / 96) for a in row["actor"]] == [x, y]
            )
            note("fixed", t, "人物小窗集中在同一位置，确认是否需要交还现场或换景别", 5)
    # Preserve pauses. Compare intervals, not a minimum effect count.
    for a in range(0, len(rows), max(1, round(6 / step))):
        group = rows[a : a + round(6 / step)]
        if len(group) * step < 5:
            continue
        marks = [v["peak"] for v in group if v["peak"]]
        if (
            len(marks) >= 0.8 * len(group)
            and max(np.std(marks, axis=0)) < 58
            and np.median([v["motion"] for v in group]) < 1
        ):
            note(
                "hold",
                group[len(group) // 2]["at"],
                "主视区长时间近似不变，辨别有意停留与重复底板",
                2.8,
            )
    selected = []
    for _, x in sorted(candidates, key=lambda a: -a[0]):
        if all(
            abs(y["at"] - x["at"]) >= 3 and y["kind"] != x["kind"] for y in selected
        ):
            selected.append(x)
    return dict(
        samples=len(rows),
        step_s=round(step, 4),
        cast_s={k: round(v * step, 2) for k, v in modes.items()},
        inset_zones=len(places),
        review=sorted(selected, key=lambda r: r["at"]),
        evidence="画面亮度、局部反差与运动估计，人物为合成记录，需结合实片判断。",
    )


class Meter:
    def __init__(self, folder, plan):
        self.fps = plan["fps"]
        self.skip = max(1, round(self.fps / 4))
        self.starts = [round(s["at"] * self.fps) for s in plan["scenes"]]
        self.scenes = plan["scenes"]
        self.plan = plan
        self.tones = {}
        self.catalog = load(folder / "sources.json") if (folder / "sources.json").is_file() else {}
        self.media = load(folder / "media.json") if (folder / "media.json").is_file() else {}
        self.tracks = [Track(s) for s in self.scenes]
        places = folder / "placements.json"
        self.events = load(places) if places.exists() else None
        self.measure = sound(folder)
        self.last = None
        self.rows = []

    def feed(self, i, y):
        if i % self.skip or not self.scenes:
            return
        t = i / self.fps
        idx = bisect_right(self.starts, i) - 1
        shot = self.scenes[idx]
        point = self.tracks[idx].sample(t)
        target = point["eye"] if shot.get("blocking") else None
        previous = self.last
        self.last, row = visual(y, previous, target, point["radius"])
        if self.rows and self.rows[-1]["scene"] == idx and y.shape[1] >= 81:
            row["change"] = sequence.change(previous, self.last)
        if str(i) in self.media:
            row["media"] = self.media[str(i)]
        row.update(at=round(t, 3), scene=idx, **self.measure(t))
        if target:
            row.update(
                eye=[round(v) for v in target],
                lead=point["lead"],
                energy=round(point["energy"], 3),
            )
        positions = self.events.get(str(i), []) if self.events is not None else []
        row["cast"] = "off" if self.events is not None else "unknown"
        if positions:
            mode, x, y, w, _h, _a = positions[-1]
            row.update(cast=mode, actor=[x, y], width=w)
        self.rows.append(row)

    def report(self):
        result = summarize(self.rows, self.skip / self.fps)
        result["sequence"], scenes = sequence.passage(self.plan, self.catalog, self.rows, self.tones)
        return dict(summary=result, samples=self.rows, scenes=scenes)

    def finish(self, target):
        data = self.report()
        save(target / "attention.json", data)
        return data["summary"]


def inspect(folder, details=False, replay=False):
    folder = Path(folder)
    if replay:
        from .art import scene_frame
        from .scan import frames

        plan = load(folder / "edit.json")
        meter = Meter(folder, plan)
        marks = {scene_frame(s, meter.fps): j for j, s in enumerate(meter.scenes)}
        for i, y, v in frames(folder / "film.mp4", meter.fps, marks):
            meter.feed(i, y)
            if i in marks:
                meter.tones[marks[i]] = sequence.tone(v)
        data = meter.report()
        return data if details else data["summary"]
    if (folder / "attention.json").is_file():
        data = load(folder / "attention.json")
        return data if details else data["summary"]
    # Older projects already have a grayscale trace, but no presenter metadata.
    meter = Meter(folder, load(folder / "edit.json"))
    for i, tile in enumerate(
        np.load(folder / "trace.npy", mmap_mode="r", allow_pickle=False)
    ):
        meter.feed(i, tile)
    data = meter.report()
    return data if details else data["summary"]
