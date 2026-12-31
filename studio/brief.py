"""Time-bounded editorial samples, computed from the deliverable, never from proxies."""

import subprocess
import math
from concurrent.futures import ThreadPoolExecutor
from .images import imread, imwrite
import cv2 as cv
import numpy as np
from .runtime import ff, load, save
from .delta import merge
from . import spotlight, continuity

# Bound what enters a conversation, not the scope of deterministic QA.
from .acceptance import LIMIT, select

FIRST = LIMIT
LOCAL = 12
EARS = 5


def spread(items, limit):
    if len(items) <= limit:
        return list(items)
    return [items[i] for i in np.linspace(0, len(items) - 1, limit).round().astype(int)]


def group(mask, fps, gap=0.22):
    """Return half-open windows on the output clock."""
    runs = []
    for i in np.flatnonzero(mask).tolist():
        if runs and i - runs[-1][1] <= gap * fps:
            runs[-1][1] = i + 1
        else:
            runs.append([i, i + 1])
    return [[round(a / fps, 4), round(b / fps, 4)] for a, b in runs]


def alignment(old, new, oldrate, rate, n):
    """Map to original source time. A ripple delete does not change the whole tail."""

    # Round the source origin once. Half-frame starts must be stable across edits.
    def origin(c):
        return math.floor(c["start"] * oldrate + 0.50000001)

    lookup = {}
    for c in old:
        start = origin(c)
        for i in range(c["frames"]):
            key = (c["src"], start + i)
            lookup.setdefault(key, []).append(c["frame"] + i)
    out = np.full(n, -1, dtype=np.int64)
    for c in new:
        start = origin(c)
        for i in range(c["frames"]):
            here = c["frame"] + i
            choices = lookup.get((c["src"], start + round(i * oldrate / rate)))
            if choices:
                out[here] = min(choices, key=lambda j: abs(here / rate - j / oldrate))
    return out


def joins(mask, ids, old_length):
    # Deleting a prefix or suffix changes the join even when all retained samples match.
    if len(ids):
        mask[0] |= ids[0] != 0
        mask[1:] |= np.diff(ids) != 1
        mask[-1] |= ids[-1] != old_length - 1


def visual_diff(old, new, mapping, fps, originals=None):
    dirty = mapping < 0
    if originals is not None:
        left, right = originals
        if len(left) != len(old) or len(right) != len(new):
            raise ValueError("渲染帧指纹与解码不符")
        dirty |= np.asarray(left)[mapping.clip(min=0)] != np.asarray(right)
    for i in range(0, len(mapping), 500):
        ids = mapping[i : i + 500].clip(min=0)
        d = np.abs(new[i : i + len(ids)].astype("int16") - old[ids])
        # Compare local peaks for small text changes as well as scene means.
        dirty[i : i + len(ids)] |= (d.max((1, 2)) > 4) | (d.mean((1, 2)) > 0.65)
    joins(dirty, mapping, len(old))
    return group(dirty, fps)


def trace(folder, fps):
    """Bootstrap a previous 2.x release once. Never modify the old build."""
    from .scan import frames

    path = folder / "trace.npy"
    if path.is_file():
        return np.load(path, mmap_mode="r", allow_pickle=False)
    index = [
        cv.resize(y, (27, 48), interpolation=cv.INTER_AREA)
        for _, y, _ in frames(folder / "film.mp4", fps, set())
    ]
    if len(index) != load(folder / "qc.json")["video"]["frames"]:
        raise ValueError("旧版时钟异常")
    return np.asarray(index)


def differences(prev, pf, current, dest):
    a, b = [load(f / "edit.json") for f in (prev, current)]
    left, right = [load(f / "mapped.json")["sequence"] for f in (prev, current)]
    fps = b["fps"]
    now = np.load(dest / "trace.npy", mmap_mode="r", allow_pickle=False)
    old = trace(pf, a["fps"])
    ids = alignment(left, right, a["fps"], fps, len(now))
    markers = [x / "render-crc.json" for x in (prev, current)]
    originals = [load(x) for x in markers] if all(x.exists() for x in markers) else None
    picture = visual_diff(old, now, ids, fps, originals)
    # Include the start of a dissolve even before it clears the noise floor.
    starts = [s["at"] for s in b["scenes"]]
    ends = [s["end"] for s in b["scenes"]]
    picture = merge(
        [
            [
                max([t for t in starts if 0 <= x - t < 0.2], default=x),
                min([t for t in ends if 0 <= t - y < 0.2], default=y),
            ]
            for x, y in picture
        ]
    )
    # Compare the actual AAC decode. For time shifts align the reference master
    # on the edit clock, instead of treating every shifted AAC packet as a cut.
    new = load(dest / "audio-hashes.json")
    prior = pf / "audio-hashes.json"
    if len(old) == len(now) and fps == a["fps"] and np.all(ids == np.arange(len(now))):
        if prior.exists():
            hist = load(prior)
            if len(hist) == len(new):
                return picture, group(np.not_equal(new, hist), 10)
        from .delta import listening

        return picture, listening(prev, current, len(now) / fps)
    from scipy.io.wavfile import read

    x, y = [read(f / "mix.wav", mmap=True)[1] for f in (prev, current)]
    changes = ids < 0
    for i, k in enumerate(ids):
        if k < 0:
            continue
        lo, hi = round(i * 48000 / fps), round((i + 1) * 48000 / fps)
        start = round(k * 48000 / a["fps"])
        changes[i] = not np.array_equal(y[lo:hi], x[start : start + hi - lo])
    joins(changes, ids, len(old))
    return picture, group(changes, fps)


def sound_cues(f, plan, seq, total, qc, craft_data):
    # The author may name listening moments without implying an edit style.
    choices = plan.get("listen", [])
    if choices:
        if not all(type(t) in (int, float) and 0 <= t < total for t in choices):
            raise ValueError("listen 请写成片内的秒数")
        choices = sorted(set(choices))
        if f is None:  # A plan can be auditioned before word and mix reports exist.
            return [0, *spread(choices, 3), total]
    cues = [0]
    alerts = load(f / "cut-alerts.json")
    words = load(f / "mapped.json")["check_words"]
    # High-risk joins and score changes, distributed across the arc.
    hits = [r[0] for r in qc["audio"]["suspect"]]
    hits.extend(qc["audio"].get("splices", {}).get("listen", []))
    for cut in seq:
        for edge, at in (("start", "at"), ("stop", "end")):
            if any(s.startswith(f"{cut['src']} {cut[edge]:.3f}s") for s in alerts):
                hits.append(cut[at])
            elif any(
                src == cut["src"] and start < cut[edge] < stop
                for src, start, stop, *_ in words
            ):
                hits.append(cut[at])
    gaps = craft_data["quiet_bed"] + craft_data["low_periodicity"]
    master = f / "master.json"
    rhythm = load(master).get("rhythm", {}) if master.is_file() else {}
    changes = [t for t, _ in rhythm.get("bed_change_db", []) if 1 <= t <= total - 1]
    focus = changes + rhythm.get("listen", [])
    for mid in (0.24, 0.5, 0.76):
        region = [t for t in hits if abs(t / total - mid) < 0.128]
        if not region:
            region.extend(t for t in focus if abs(t / total - mid) < .128)
        if not region:
            region.extend(a for a, b in gaps if abs(a / total - mid) < 0.128)
        cues.append(min(region or [total * mid], key=lambda t: abs(t / total - mid)))
    if choices:
        # Keep a high-risk syllable or score change, even with a director's listen list.
        picks = spread(choices, 2)
        pool = [t for t in hits if 2.5 <= t <= total - 2.5]
        options = pool or focus or choices + cues[1:]
        last = max(options, key=lambda t: min(abs(t - v) for v in [0, *picks, total]))
        cues = [0, *sorted(set([*picks, last]))]
    # Keep the most abrupt interior mix change audible even if weak syllables
    # and ASR hints fill every region. Preserve a nominated dialogue point.
    if changes and all(abs(t - changes[0]) > 1.5 for t in cues):
        candidates = [i for i, t in enumerate(cues) if i and t not in hits]
        if candidates:
            cues[min(candidates, key=lambda i: abs(cues[i] - changes[0]))] = changes[0]
    return sorted(set(cues)) + [total]


def ear_windows(cues, total, duration):
    length = min(total, duration)
    return merge(
        [
            [
                round(max(0, min(t - length / 2, total - length)), 4),
                round(max(0, min(t - length / 2, total - length)) + length, 4),
            ]
            for t in cues
        ]
    )


def passage_windows(cues, total, center):
    """Trade four short samples for one longer turn within the same 25 s budget."""
    ends = [0, total]
    middle = sorted(cues[1:-1], key=lambda t: abs(t - center), reverse=True)[:2]
    longer = ear_windows([center], total, 9.0)
    return merge(longer + ear_windows(ends + middle, total, 4.0))


def passage(movie, flow, sound, fps, n):
    """Inspect what happened on both sides; short inserts need both neighbours."""
    turn = flow["review"][0]
    at = turn["at"]
    outside = round((turn.get("seconds", 0) / 2 + .1) * fps)
    mid = round(at * fps)
    frames = [mid - outside, mid + outside]
    if "seconds" in turn:
        frames.insert(1, mid)
    indices = sorted({max(0, min(n - 1, i)) for i in frames})
    with ThreadPoolExecutor(3) as pool:
        shots = list(pool.map(lambda k: still(movie, k, fps), indices))
    prompt = dict(**turn, frames=[k / fps for k in indices])
    for start, stop in sound:
        if start <= at < stop:
            prompt["window"] = [start, stop]
            break
    return shots, [prompt]


def changed_samples(ranges, fps, total, repairs):
    marks = []
    for start, end in spread(ranges, 4):
        # Both sides of the cut and the midpoint; protect the one-frame case.
        left = round(start * fps)
        right = max(left, round(end * fps) - 1)
        marks.extend([left - 1, left, (left + right) // 2, right, right + 1])
    marks += [
        round(item["at"] * fps)
        for item in repairs.values()
        if any(a <= item["at"] <= b for a, b in ranges)
    ]
    return spread(sorted({min(total - 1, max(0, i)) for i in marks}), LOCAL)


def board(dest, tiles, count, columns=3):
    cols = min(columns, count)
    rows = math.ceil(count / cols)
    sheet = np.zeros((rows * 410, cols * 216, 3), dtype=np.uint8)
    for j, (t, image) in enumerate(tiles):
        y, x = divmod(j, cols)
        tile = sheet[410 * y : 410 * (y + 1), 216 * x : 216 * (x + 1)]
        tile[:384] = cv.resize(image, (216, 384), interpolation=cv.INTER_AREA)
        cv.putText(
            tile,
            f"{t:.2f}s",
            (6, 402),
            cv.FONT_HERSHEY_SIMPLEX,
            0.53,
            (230, 230, 230),
            1,
            cv.LINE_AA,
        )
    if not imwrite(str(dest), sheet, [cv.IMWRITE_JPEG_QUALITY, 93]):
        raise IOError("复看图保存失败")


def still(movie, frame, fps):
    # Seek slightly before the requested presentation time (never round up).
    t = max(0, frame / fps - 0.0001)
    raw = subprocess.check_output(
        ff(
            "-ss",
            f"{t:.7f}",
            "-i",
            movie,
            "-map",
            "0:v:0",
            "-frames:v",
            1,
            "-vf",
            "scale=270:480:in_color_matrix=bt709:flags=area",
            "-pix_fmt",
            "bgr24",
            "-f",
            "rawvideo",
            "-",
        )
    )
    return (frame / fps, np.frombuffer(raw, np.uint8).reshape(480, 270, 3))


def alerts(qc):
    video = qc["video"]
    notes = {}
    mobile = video.get("mobile", {}).get("risks")
    if mobile:
        notes["mobile"] = mobile
    if video.get("text_overlap"):
        notes["text_overlap"] = video["text_overlap"]
    if video.get("black"):
        notes["black"] = video["black"]
    if video["flat"]:
        notes["flat"] = video["flat"]
    if video["holds"]:
        notes["hold"] = video["holds"]
    if video.get("stalls"):
        notes["stalls"] = video["stalls"]
    if video["cadence"]:
        # Report clusters once. Do not force optical-flow interpolation of 24p.
        items = [[r["at"], r["end"]] for r in video["cadence"]]
        merged = []
        for a, b in items:
            if merged and a - merged[-1][1] < 0.15:
                merged[-1][1] = b
            else:
                merged.append([a, b])
        notes["cadence"] = merged
    if qc["warnings"]:
        notes["check"] = qc["warnings"]
    return notes


def build(f, dest, repairs, previous=None, prior=None):
    """Return only overview stills and audition windows. Keep diagnostic arrays local."""
    plan = load(f / "edit.json")
    seq = load(f / "mapped.json")["sequence"]
    qc = load(dest / "qc.json")
    fps = plan["fps"]
    n = qc["video"]["frames"]
    total = n / fps
    out = dest / "brief"
    out.mkdir()
    movie = f / "film.mp4"
    if qc["sha256"] != load(f / "verified.json")["artifacts"]["film.mp4"]:
        raise ValueError("实际编码与校验摘要不一致")
    info = load(dest / "craft.json")
    warning = alerts(qc)
    flow = continuity.analyze(plan, seq, continuity.silence(f.parent.parent))
    focus = continuity.highlights(plan, flow)
    if previous is None:
        pages = []
        for frame in select(plan, n):
            image = imread(str(dest / "acceptance" / f"{frame:09d}.jpg"))
            if image is None:
                raise ValueError("缺少成片安全框图")
            pages.append((frame / fps, image))
        cues = sound_cues(f, plan, seq, total, qc, info)
        sound = ear_windows(cues, total, 5.0)
        picture = []
        changes = None
    else:
        picture, changes = differences(previous, prior or previous, f, dest)
        marks = changed_samples(picture, fps, n, repairs)
        with ThreadPoolExecutor(3) as pool:
            pages = list(pool.map(lambda k: still(movie, k, fps), marks))
        # Up to 3 changed moments, time-limited even after a complete music swap.
        cues = spread(
            [
                t
                for a, b in changes
                for t in ([a, (a + b) / 2, b] if b - a > 5 else [(a + b) / 2])
            ],
            3,
        )
        sound = ear_windows(cues, total, 4.0)
        if spotlight.wide(picture, total):
            # A rebuilt timeline can be one continuous difference. Its midpoint is insufficient.
            marked = list(
                dict.fromkeys(
                    [round(t * fps) for t, _ in pages]
                    + [i for i in select(plan, n) if spotlight.inside(i / fps, picture)]
                )
            )
            existing = {round(t * fps): (t, v) for t, v in pages}
            samples = spread(sorted(marked), LOCAL)
            pages = []
            for i in samples:
                path = dest / "acceptance" / f"{i:09d}.jpg"
                if path.is_file():
                    img = imread(str(path))
                    if img is None:
                        raise ValueError("无法读取本次改变的安全框成片")
                    pages.append((i / fps, img))
                else:
                    pages.append(existing[i])
        if spotlight.wide(changes, total):
            accents = sound_cues(f, plan, seq, total, qc, info)
            spots = [
                t for t in accents if spotlight.inside(min(t, total - 1 / fps), changes)
            ]
            sound = ear_windows(
                sorted(set([*spots, *cues])) if len(spots) < 2 else spots, total, 4.0
            )
        if not pages and not sound:
            # A tiny colour/lettering-only edit can be below the luma threshold.
            from .delta import packets, video_diff

            left, right = packets(previous / "film.mp4"), packets(movie)
            if left["video"] != right["video"]:
                _, groups = video_diff(left["video"], right["video"], fps, n)
                picture = [[a / fps, b / fps] for a, b in groups]
                pages = [
                    still(movie, k, fps)
                    for k in changed_samples(picture, fps, n, repairs)
                ]
            if not pages:
                raise ValueError("未发现可核实的音画改动")
    if previous:
        focus = continuity.highlights(plan, flow, picture)
    # Short edits stay local. No extra sound when only the image changed.
    sample_turn = focus["review"] and spotlight.wide(picture if previous else None, total)
    if sample_turn and spotlight.wide(changes, total):
        sound = passage_windows(sound_cues(f, plan, seq, total, qc, info), total,
                                focus["review"][0]["at"])
    # Keep the board budget. Sample at the start of contact before a wipe clears it.
    risks = warning.get("text_overlap", [])
    if previous:
        risks = [r for r in risks if any(a < r[1] and b > r[0] for a, b in picture)]
    if risks:
        selected = {round(t * fps): image for t, image in pages}
        hot = sorted(set(round(a * fps) for a, _, _ in spread(risks, 3)))
        for k in hot:
            if k not in selected:
                slots = [i for i in selected if i not in hot]
                if slots:
                    del selected[min(slots, key=lambda i: abs(i - k))]
                if len(selected) < (LOCAL if previous else FIRST):
                    image = still(movie, k, fps)[1]
                    if not previous:
                        from .acceptance import guides
                        image = guides(cv.resize(image, (1080, 1920)))
                    selected[k] = image
        pages = [(i / fps, v) for i, v in sorted(selected.items())]
    for start in range(0, len(pages), 36):
        tiles = pages[start : start + 36]
        board(out / f"board-{start // 36}.jpg", tiles, len(tiles))
    seen = [round(t * fps) for t, _ in pages]
    from .sequence import review
    info_attention = qc["video"].get("attention", {})
    ranges = picture if previous else None
    passages = review(plan, info_attention.get("sequence", {}), ranges)
    strips, comparisons = spotlight.evidence(f, dest, plan, ranges, seen, passages)
    if sample_turn:
        nearby, comparisons["continuity"] = passage(movie, focus, sound, fps, n)
        strips.extend(nearby)
    if strips:
        board(out / "compare.jpg", strips, len(strips))
    audible = spotlight.voice(plan, sound, total, changes)
    if audible:
        comparisons["sound"] = audible
    for k, (a, b) in enumerate(sound):
        subprocess.run(
            ff(
                "-ss",
                a,
                "-i",
                movie,
                "-t",
                round(b - a, 4),
                "-vn",
                "-ac",
                1,
                "-ar",
                24000,
                "-c:a",
                "pcm_s16le",
                out / f"sound-{k}.wav",
            ),
            check=True,
        )
    # Preserve the full diagnostics outside of the prompt. A repeated known
    # cadence does not send the producer back to an unchanged scene.
    summary = {k: dict(count=len(v), examples=v[:2]) for k, v in warning.items()}
    if previous:
        old = alerts(load((prior or previous) / "qc.json"))
        summary = {k: v for k, v in summary.items() if old.get(k) != warning[k]}
        # Existing 2.x audits used a different pixel grid. Compare the actual
        # time ranges, tolerating a few boundary frames only outside changed shots.
        for k in ("hold", "cadence", "flat"):
            if k not in summary or len(old.get(k, [])) != len(warning[k]):
                continue

            def bounds(row):
                x, y = row
                return x, y if k == "cadence" else x + y / fps

            pairs = [(bounds(a), bounds(b)) for a, b in zip(old[k], warning[k])]
            if all(
                abs(a - x) < 0.12
                and abs(b - y) < 0.12
                and not any(lo < y and hi > x for lo, hi in picture)
                for (a, b), (x, y) in pairs
            ):
                summary.pop(k)
    hints = {}
    if info_attention and (not previous or picture):
        hints["attention"] = dict(
            cast_s=info_attention["cast_s"],
            sequence=passages,
            review=[
                q
                for q in info_attention["review"]
                if not previous or any(a <= q["at"] < b for a, b in picture)
            ],
        )
    if not previous or focus["review"]:
        hints["continuity"] = focus
    if qc["video"].get("art") and not previous:
        hints["art"] = qc["video"]["art"]
    bands = [(a, b) for a, b in info["dark_bands"] if not previous
             or any(a < y and b > x for x, y in picture)]
    if bands:
        hints["dark_bands"] = spread(bands, 3)
    from . import inspection

    finish = inspection.prepare(f, dest, plan, seq, flow)
    inspection.comparisons(dest, finish["echoes"])
    result = dict(
        finish=finish,
        mode="edit" if previous else "first",
        seconds=total,
        boards=math.ceil(len(pages) / 36) + bool(strips) + bool(finish["echoes"]),
        frames=len(pages) + len(strips) + 2*len(finish["echoes"]),
        comparisons=comparisons,
        changed=picture,
        audio=sound,
        exceptions=summary,
        cues=hints,
    )
    save(out / "manifest.json", result)
    return result
