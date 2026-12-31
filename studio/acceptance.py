"""Choose review frames before QC. Extract in the existing final MP4 decode."""

from bisect import bisect_right
from math import ceil

from . import safe

LIMIT = 9


def select(plan, total):
    """Stratify time, reward an intelligible subtitle after the entrance,
    and reserve a direct-to-camera frame whenever one exists.
    """
    fps = plan["fps"]
    shots = plan["scenes"]
    if not shots or total < 1:
        return {}
    count = min(total, min(LIMIT, max(6, ceil(total / fps / 18))))
    cuts = [round(s["at"] * fps) for s in shots]
    captions = plan.get("captions", [])
    starts = [round(c[0] * fps) for c in captions]
    # Prefer an explicit direction mark or a scene's stable action within
    # each interval. Never let evenly spaced sampling miss the hook or tail.
    nodes = {
        round(float(t) * fps)
        for t in plan.get("listen", [])
        if isinstance(t, (float, int))
    }
    for shot in shots:
        nodes.update(round(t * fps) for t in shot.get("inspect", []))
    from .intent import priorities

    turns = {round(t * fps) for t in priorities(plan, total / fps)}
    by_window = [[] for _ in range(count)]
    direct = []
    for i in range(total):
        j = bisect_right(cuts, i) - 1
        s = shots[j]
        slot = i * count // total
        a, b = cuts[j], round(s["end"] * fps)
        k = bisect_right(starts, i) - 1
        readable = (
            k >= 0
            and i < round(captions[k][1] * fps)
            and all(
                d.get("mode") != "off"
                for d in [plan.get("style", {}), s.get("style", {}), *captions[k][3:]]
            )
        )
        lead = s.get("duration", 0.18) if s.get("transition", "cut") != "cut" else 0
        stable = i >= a + round((lead + 0.12) * fps) and i < b - 0.08 * fps
        center = abs((i + 0.5) * count / total - slot - 0.5)
        score = (
            4 * readable
            + 3 * stable
            + (readable and i - starts[k] >= 0.12 * fps)
            - center
        )
        if slot == 0:
            score += 10 * (i < 3 * fps)
        elif slot == count - 1:
            score += 10 * (i >= total - 4 * fps)
        else:
            score += 1.4 * (i in nodes) + 6 * (i in turns and stable)
        entry = (score, i, j)
        by_window[slot].append(entry)
        if s["base"] == "host":
            direct.append(entry)
    selected = []
    used = set()
    fixed = {}
    if direct:
        best = max(direct)
        fixed[best[1] * count // total] = best
        used.add(best[2])
    for slot, candidates in enumerate(by_window):
        win = fixed.get(slot) or max(
            candidates, key=lambda e: e[0] + 1.2 * (e[2] not in used)
        )
        selected.append(win[1])
        used.add(win[2])
    return {i: j for j, i in enumerate(selected)}


def guides(img):
    """The subject, type and captions are pixels decoded from the master.
    Only the common safety frame and centre-cover mask are drawn here.
    """
    import cv2 as cv

    out = img.copy()
    crop = max(safe.SIDES.values())
    top, rail, bottom = map(max, zip(*safe.UI.values()))
    import numpy as np

    out[:] = cv.convertScaleAbs(out, alpha=0.60)
    out[top:safe.H-bottom, crop:safe.W-crop] = img[top:safe.H-bottom, crop:safe.W-crop]
    rail_box = np.s_[safe.RAIL_TOP:safe.H-bottom, safe.W-crop-rail:safe.W-crop]
    out[rail_box] = cv.convertScaleAbs(img[rail_box], alpha=0.60)
    cv.polylines(out, [np.asarray(safe.OUTLINE, np.int32)], True, (173, 240, 133), 3, cv.LINE_AA)
    for y in (safe.PREVIEW, safe.H - safe.PREVIEW):
        for x in range(crop, safe.W - crop, 34):
            cv.line(out, (x, y), (x + 16, y), (145, 199, 242), 2)
    return out
