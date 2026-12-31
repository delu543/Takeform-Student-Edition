"""Bounded director handoffs. Full PCM, speech timings, stems and plates stay on disk."""

from functools import lru_cache
from pathlib import Path
import re
import subprocess as sp
import tempfile

import numpy as np

from .images import imread, imwrite
from .runtime import digest, ff, load, run, save, seek, write


def levels(movie):
    proc = sp.run(
        ff(
            "-i",
            movie,
            "-map",
            "0:a:0",
            "-vn",
            "-af",
            "ebur128=peak=true:framelog=verbose",
            "-loglevel",
            "info",
            "-f",
            "null",
            "-",
        ),
        check=True,
        stderr=sp.PIPE,
    )
    summary = proc.stderr.decode(errors="replace").split("Summary:")[-1]

    def meter(key):
        match = re.search(r"\b" + key + r":\s+([.\d-]+) ", summary)
        return float(match[1]) if match else None

    return dict(lufs=meter("I"), true_peak=meter("Peak"))


def passage(lines, gaps):
    """A pause must have a spoken neighbour on each side. Keep the lead-in audible."""
    from bisect import bisect_left

    voiced = sorted((r for r in lines if r["level"] is not None), key=lambda r: r["at"])
    starts = [r["at"] for r in voiced]
    proposals = []
    for a, b in gaps:
        j = bisect_left(starts, b - 0.35)
        if not 0 < j < len(voiced) or b - a < 0.36:
            continue
        before, after = voiced[j - 1], voiced[j]
        if not (a - 0.42 <= before["end"] <= b and after["at"] <= b + 0.45):
            continue
        question = after["text"].rstrip(" ”’」").endswith(("?", "？", "吗", "呢", "么"))
        # A long interruption should not displace an expressive short reply.
        score = (
            min(2.5, b - a)
            + 0.9 * question
            + 0.25 * (after["end"] - after["at"] <= 1.5)
        )
        start = max(0, b - 3.35, a - 1.45)
        proposals.append((score, round(start, 3)))
    return max(proposals)[1] if proposals else None


def analyze(d, src, db, gate):
    """One pass over all 10 ms hops and all ASR intervals, no MP3 fan-out."""
    segs = load(d / "asr.json")["segments"]
    gaps = load(d / "breaths.json")["intervals"]
    lines = []
    spans = []
    last = 0
    for row in segs:
        a, b = row["start"], row["end"]
        if b < a or a < last - 0.1 or b > src["duration"] + 0.2:
            spans.append([a, b])
        last = b
        i, j = (max(0, round((v - src["start"]) * 100)) for v in (a, b))
        cells = db[i:j]
        voiced = cells[cells > gate]
        if b - a > 0.65 and not len(voiced):
            spans.append([a, b])
        lines.append(
            dict(
                at=a,
                end=b,
                text=row["text"].strip(),
                level=round(float(np.median(voiced)), 1) if len(voiced) else None,
            )
        )
    words = [
        w for s in segs for w in s.get("words", []) if w.get("probability", 1) < 0.55
    ]
    longest = sorted(
        ((a, b) for a, b in gaps if a > 0.3 and b < src["duration"] - 0.4),
        key=lambda g: g[0] - g[1],
    )
    # Human reading copy. Preserve every word, mark time sparingly, page longer takes.
    paragraphs = []
    for line in lines:
        if not paragraphs or line["at"] - paragraphs[-1][0] >= 16:
            paragraphs.append([line["at"], []])
        paragraphs[-1][1].append(line["text"])
    write(
        d / "speech.txt",
        "\n".join(f"[{t:.2f}] " + " ".join(text) for t, text in paragraphs),
    )
    picks = []
    candidates = [r for r in lines if r["level"] is not None]
    if candidates:
        picks.append(("开场", candidates[0]["at"]))
        start = passage(candidates, longest)
        if start is not None:
            picks.append(("停顿衔接", start))
        picks.append(("收尾", max(0, candidates[-1]["end"] - 4)))
    stats = dict(
        **levels(src["path"]),
        seconds=round(len(db) / 100, 2),
        speech_hops=int((db > gate).sum()),
        hops=len(db),
        segments=len(lines),
        quiet_gaps=len(gaps),
        longest=longest[:3],
        timing_flags=len(spans),
        uncertain_words=len(words),
        cues=picks,
    )
    save(
        d / "desk.json", dict(summary=stats, timing=spans, uncertain=words, lines=lines)
    )


def sample(project, at, span):
    from .project import checked

    p, _ = checked(project)
    src = load(p / "sources.json")["host"]
    if digest(src["path"]) != src["sha256"]:
        raise ValueError("原声已变化，核对原片")
    if not (0 <= at < src["duration"] and 0 < span <= 12):
        raise ValueError("请给出有效的原声起点和 0–12 秒试听长度")
    length = min(span, src["duration"] - at)
    folder = p / "analysis/host"
    key = f"cue-{at:.6f}-{length:.6f}.mp3"
    dest = folder / key
    if not dest.exists():
        with tempfile.TemporaryDirectory(dir=folder) as tmp:
            out = Path(tmp) / key
            run(
                *ff(
                    "-ss",
                    seek(src, at),
                    "-i",
                    src["path"],
                    "-t",
                    length,
                    "-vn",
                    "-map",
                    "0:a:0",
                    "-map_metadata",
                    "-1",
                    "-ar",
                    24000,
                    "-ac",
                    1,
                    "-c:a",
                    "libmp3lame",
                    "-b:a",
                    "96k",
                    out,
                )
            )
            out.replace(dest)
    return dict(at=at, seconds=length, audio=str(dest))


def relative(dry, mix, rate):
    """Voice-correlated gain and residual on active 80 ms blocks. Never rate artistic fit."""
    n = min(len(dry), len(mix))
    hop = max(1, round(rate * 0.08))
    if n < hop:
        return {}

    def blocks(x):
        return x[: n // hop * hop].reshape(n // hop, -1).astype(np.float64)

    a, b = blocks(dry), blocks(mix)
    power = np.mean(a * a, axis=1)
    active = power > max(1e-9, power.max() / 400)
    if not active.any():
        return dict(active=0)
    gains = np.mean(a * b, axis=1) / (power + 1e-12)
    gain = np.median(gains[active])
    residue = np.mean((b - gain * a) ** 2, axis=1)
    ratio = 10 * np.log10((residue + 1e-12) / (gain**2 * power + 1e-12))
    return dict(
        active=int(active.sum()),
        bed_p90_db=round(float(np.percentile(ratio[active], 90)), 1),
        weak_s=float(
            round(np.argmax(np.where(active, ratio, -np.inf)) * hop / rate, 3)
        ),
    )


def audition(files):
    """Return matched pairs at a common phrase, in request order. No genre or level winner."""

    def decode(file):
        return np.frombuffer(
            sp.check_output(ff("-i", file, "-ar", 24000, "-ac", 2, "-f", "f32le", "-")),
            "<f",
        ).reshape(-1, 2)

    keys = list(files)
    dry = decode(files[keys[0]])
    rows = {k: relative(dry, decode(files[k]), 24000) for k in keys[1:]}
    # A masking peak identifies a phrase worth comparing, never the winning track.
    focus = max(rows, key=lambda k: rows[k].get("bed_p90_db", -np.inf))
    length = min(len(dry), 4 * 24000)
    mid = round(rows[focus].get("weak_s", len(dry) / 48000) * 24000)
    start = min(len(dry) - length, max(0, mid - length // 2))
    window = slice(start, start + length)
    folder = Path(files[keys[0]]).parent
    pairs = {}
    for i, key in enumerate(rows):
        out = folder / ("pair.mp3" if i == 0 else f"pair-{i}.mp3")
        wet = decode(files[key])
        m = min(len(dry), len(wet))
        gain = max(.01, float(np.sum(dry[:m] * wet[:m]) / max(1e-9, np.sum(dry[:m]**2))))
        data = np.concatenate((
            dry[window] * min(1, gain),
            np.zeros((4800, 2), "<f"),
            wet[window] / max(1, gain),
        ))
        sp.run(
            ff("-f", "f32le", "-ar", 24000, "-ac", 2, "-i", "-", "-b:a", "160k", out),
            input=data.astype("<f").tobytes(), check=True,
        )
        pairs[key] = str(out)
    return dict(
        metrics=rows, pairs=pairs, sample=keys[1], pair=pairs[keys[1]],
        offset=start / 24000,
        order="各曲同窗，干声后接混音。按输入顺序，比较语气、分量和推进，电平仅定位遮字。",
        folder=str(folder),
    )


def sheet(files, dest, limit=6):
    import cv2 as cv

    if not files:
        return None
    ids = np.linspace(0, len(files) - 1, min(limit, len(files))).round().astype(int)
    tiles = []
    for i in ids:
        src = imread(str(files[i]))
        if src is None:
            raise ValueError("缺少实测画面")
        tiles.append(cv.resize(src, (153, 272), interpolation=cv.INTER_AREA))
    if not imwrite(str(dest), np.hstack(tiles), [cv.IMWRITE_JPEG_QUALITY, 89]):
        raise IOError("缩略图保存失败")
    return str(dest)


def study(folder, notes):
    import cv2 as cv
    from scipy.io import wavfile

    for row in notes["takes"]:
        rate, track = wavfile.read(folder / row["sound"], mmap=True)
        n = (len(track) - round(0.22 * rate)) // 2
        row["sound_check"] = relative(track[:n], track[-n:], rate)
    if notes["boards"]:
        photo = imread(str(folder / notes["boards"][0]))
        h, w = photo.shape[:2]
        ratio = min(1, 900 / w, 540 / h)
        name = folder / "desk.jpg"
        if not imwrite(
            str(name),
            cv.resize(photo, None, fx=ratio, fy=ratio, interpolation=cv.INTER_AREA),
        ):
            raise IOError("试镜缩略图保存失败")
        notes["overview"] = str(name)


def cuts(p):
    """Inspect both sides of every proposed splice. Suggest quiet points, never change an EDL."""
    from .project import checked, timeline, clip_captions

    p, _ = checked(p)
    plan, cat = load(p / "edit.json"), load(p / "sources.json")
    seq, _ = timeline(plan, cat)
    _, risks = clip_captions(p, plan, cat)

    @lru_cache(None)
    def source(key):
        from scipy.io import wavfile

        folder = p / "analysis" / key
        if (
            not (folder / "raw.wav").is_file()
            or not (folder / "breaths.json").is_file()
        ):
            return None
        return *wavfile.read(folder / "raw.wav", mmap=True), load(
            folder / "breaths.json"
        )["intervals"]

    from .splices import inspect

    edges = list(inspect(seq, cat))
    for row in edges:
        key, t = row["src"], row["original"]
        left = row["edge"] == "start"
        row["reasons"] = []
        info = source(key)
        if info is None:
            row["reasons"].append("无本地分析")
        else:
            rate, track, gaps = info
            idx = round((t - cat[key]["start"]) * rate)
            n = round(0.012 * rate)
            a, b = (idx, idx + n) if left else (idx - n, idx)
            x = track[max(0, a) : max(0, b)].astype(np.float32) / 32768
            if len(x):
                row["dbfs"] = round(float(10 * np.log10(1e-12 + np.mean(x * x))), 1)
                if row["dbfs"] > -35:
                    row["reasons"].append("边缘有声")
            if any(k == key and a < t < b for k, a, b, *_ in risks):
                row["reasons"].append("可能截字")
            near = [
                min(max(t, a + 0.025), b - 0.025)
                for a, b in gaps
                if a - 0.3 < t < b + 0.3 and b - a >= 0.06
            ]
            if near:
                row["quiet"] = round(min(near, key=lambda v: abs(v - t)), 4)
    # One row per real join, ranked for listening. Short breaths and rhetorical
    # pauses may be intentional, so only the raw edge alerts block a release.
    gaps = []
    for before, after in zip(edges, edges[1:]):
        if before["edge"] == "stop" and before["at"] == after["at"]:
            ms = before["quiet_ms"] + after["quiet_ms"]
            gaps.append(dict(at=round(after["at"], 4), quiet_ms=ms))
            before["join_ms"] = after["join_ms"] = ms
    path = p / "analysis" / "cuts.json"
    save(path, edges)
    alerts = [r for r in edges if r["reasons"]]
    alerts.sort(key=lambda r: (len(r["reasons"]), r.get("dbfs", -120)), reverse=True)
    blocked = [r for r in edges if r["alert"]]
    gaps.sort(key=lambda r: r["quiet_ms"])
    return dict(
        edges=len(edges), cut_alerts=len(blocked), blocking=blocked[:4],
        flags=len(alerts), highest=alerts[:4], detail=str(path),
        shortest=gaps[:2], longest=gaps[-2:][::-1],
    )
