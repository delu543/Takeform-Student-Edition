"""Contrast encoded scenes with what is being said. A cue is a question, never a veto."""

from concurrent.futures import ThreadPoolExecutor
from .images import imread
import cv2 as cv
import numpy as np

from .intent import priorities, utterance
from .runtime import load
from .art import scene_frame

# Spend the space of one extra small sheet on comparisons rather than more random frames.
SIDE = 3


def wide(ranges, duration):
    """Only real changes count. In particular a score swap never reopens picture."""
    return duration >= 12 and (
        ranges is None or sum(b - a for a, b in ranges) >= duration * 0.55
    )


def inside(mark, ranges):
    return ranges is None or any(a <= mark < b for a, b in ranges)


def sampled(plan, dest, sources, ranges=None):
    """One measured thumbnail per scene already exists from mandatory decoding."""
    fps = plan["fps"]
    ticks, stock = {}, []
    for i, shot in enumerate(plan["scenes"]):
        frame = scene_frame(shot, fps)
        if not inside(frame / fps, ranges):
            continue
        ticks[i] = frame
        ids = [r.get("src") for r in shot.get("layers", [])] + shot.get("references", [])
        if any(sources.get(key, {}).get("kind") in ("image", "video") for key in ids):
            stock.append(i)
    groups = {}
    if stock:
        # Compare high-exposure inserts across the arc, not just the first and last credits.
        def length(i):
            row = plan["scenes"][i]
            return row["end"] - row["at"]

        groups["source"] = [
            int(max(chunk, key=length))
            for chunk in np.array_split(stock, min(SIDE, len(stock)))
        ]
    return ticks, groups


def triptych(plan, ranges, seen, passages=()):
    """Compare the beginning, action and landing of a specific shot away from the overview."""
    fps = plan["fps"]
    total = plan["scenes"][-1]["end"]
    focus = priorities(plan, total)
    ranked = []
    # Compare an actual handoff within the same three-seek budget. A director's
    # explicit demonstration still outranks automatic sampling.
    for cue in passages:
        if cue["kind"] != "bridge":
            continue
        k = round(cue["at"] * fps)
        triple = [k - round(.45*fps), k, k + round(.55*fps)]
        if all(0 <= i < round(total*fps) and inside(i/fps, ranges) for i in triple):
            ranked.append(((1.5, True, True, 0, 0), triple))
    for s in plan["scenes"]:
        a, b = round(s["at"] * fps), round(s["end"] * fps)
        if b - a < 5:
            continue
        # The director can pick an actual demonstration across a longer change.
        chosen = sorted({round(t * fps) for t in s.get("inspect", []) if inside(t, ranges)})
        if len(chosen) >= 3:
            triple = [chosen[0], chosen[len(chosen)//2], chosen[-1]]
            ranked.append(((2, True, True, 0, 0), triple))
        points = [t for t in focus if a <= round(t * fps) < b]
        pins = points or s.get("inspect", []) or [(a + b) / 2 / fps]
        for t in pins:
            k = min(b - 2, max(a + 1, round(t * fps)))
            lo, hi = max(a, k - round(0.95 * fps)), min(b - 1, k + round(0.95 * fps))
            if not all(inside(i / fps, ranges) for i in (lo, k, hi)):
                continue
            unseen = min((abs(i - k) / fps for i in seen), default=0)
            score = (
                bool(points),
                bool(s.get("inspect")),
                s["base"] != "host",
                min(unseen, 10),
                min(5, (b - a) / fps),
            )
            ranked.append((score, [lo, k, hi]))
    return max(ranked)[1] if ranked else []


def evidence(f, dest, plan, ranges, seen, passages=()):
    """Use only local, decoded pixels. At most three fresh seeks per broad pass."""
    from .brief import spread, still

    fps = plan["fps"]
    if not wide(ranges, plan["scenes"][-1]["end"]):
        return [], {}
    ticks, groups = sampled(plan, dest, load(f / "sources.json"), ranges)
    tiles, prompts = [], {}
    used = set(seen)

    def ask(key, frames, images):
        prompts[key] = [
            dict(at=round(k / fps, 4), line=utterance(plan, k / fps)) for k in frames
        ]
        tiles.extend((k / fps, img) for k, img in zip(frames, images, strict=True))
        used.update(frames)

    for key, ids in groups.items():
        chosen = spread(ids, SIDE)
        ask(
            key,
            [ticks[i] for i in chosen],
            [imread(str(dest / "review" / f"scene{i}.jpg")) for i in chosen],
        )
    # Ask what the actual frame adds, including footage without a public URL.
    art_file = dest / "art.json"
    if art_file.exists() and ticks:
        rows = load(art_file)
        ids = list(ticks)
        urgent = max(ids, key=lambda i: (any("测试" in n for n in rows[i]["notes"]),
                                         len(rows[i]["notes"])))
        focus = sorted(set([ids[0], urgent if rows[urgent]["notes"] else ids[len(ids)//2], ids[-1]]))
        prompts["composition"] = [rows[i] for i in focus]
        for i in focus:
            if ticks[i] not in used:
                tiles.append((ticks[i]/fps, imread(str(dest / "review" / f"scene{i}.jpg"))))
                used.add(ticks[i])
    motion = triptych(plan, ranges, used, passages)
    if motion:
        with ThreadPoolExecutor(3) as pool:
            rows = list(pool.map(lambda k: still(f / "film.mp4", k, fps)[1], motion))
        ask("action", motion, rows)
    return tiles, prompts


def voice(plan, windows, total, changes=None):
    """The reviewer hears a contrast. Do not infer fit from tempo, genre or silence."""
    if not windows or not wide(changes, total):
        return []
    result = []
    for a, b in windows:
        at = (a + b) / 2
        result.append(dict(at=round(at, 4), line=utterance(plan, at), window=[a, b]))
    return result


def check(prompts, observed):
    if not isinstance(observed, dict) or set(observed) != set(prompts):
        raise ValueError("请核对本次真实画面与试听的对照项")
    notes = set()
    for key, options in prompts.items():
        row = observed[key]
        if not isinstance(row, dict) or set(row) != {"at", "evidence"}:
            raise ValueError("请用本轮对照表单")
        t = row["at"]
        if type(t) not in (int, float) or not any(
            p["window"][0] <= t < p["window"][1]
            if "window" in p
            else abs(p["at"] - t) < 0.011
            for p in options
        ):
            raise ValueError("对照观察必须来自该组画面或试听范围")
        line = row["evidence"]
        if not isinstance(line, str) or len(line.strip()) < 6 or line.strip() in notes:
            raise ValueError("请分别写出听到或看到的细节及影响")
        notes.add(line.strip())
