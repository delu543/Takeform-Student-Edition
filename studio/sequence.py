"""Look for passages worth watching together. No medium targets or quality score."""

from collections import defaultdict
from math import dist

import cv2 as cv
import numpy as np

from .intent import utterance


def declared(shot, catalog):
    """Only scene-local candidates. References do not prove what reached the image."""
    kinds = set()
    cast = shot.get("cast", "off")
    if shot.get("base") == "host" or (cast if isinstance(cast, str) else cast["mode"]) != "off":
        kinds.add("host")
    keys = list(shot.get("references", []))
    for row in shot.get("layers", []):
        if "src" in row:
            keys.append(row["src"])
        for key, name in (("speaker", "host"), ("text", "type"), ("svg", "vector"),
                          ("part", "spatial")):
            if key in row:
                kinds.add(name)
    for key in keys:
        item = catalog.get(key, {})
        if item.get("rig") or item.get("poses"):
            kinds.add("spatial")
        elif item.get("kind") in ("image", "video"):
            kinds.add(item["kind"])
    if shot.get("draw") or shot.get("render"):
        kinds.add("custom")
    return sorted(kinds)


def preparation(plan, catalog):
    """The longest runs and important changes of visual vocabulary, before rendering."""
    spans = []
    for shot in plan["scenes"]:
        kinds = declared(shot, catalog)
        if spans and spans[-1]["media"] == kinds and spans[-1]["end"] == shot["at"]:
            spans[-1].update(end=shot["end"], shots=spans[-1]["shots"]+1)
        else:
            spans.append(dict(at=shot["at"], end=shot["end"], media=kinds, shots=1))
    pivots = plan.get("direction", {}).get("turns", [])
    examples = sorted(spans, key=lambda r: (any(r["at"] <= t < r["end"] for t in pivots),
                                            r["end"]-r["at"]), reverse=True)[:3]
    return dict(passages=len(spans), study=[
        dict(r, line=utterance(plan, r["at"])) for r in sorted(examples, key=lambda r: r["at"])
    ], evidence="分镜与场内引用估计。沿着原话问，这段变化让观众看懂了什么？")


def change(previous, current):
    """Factor out simple camera motion, near the reading area but above captions.

    Fit pan, uniform zoom and rotation from local tracks. Two robust refits avoid
    following a single moving label. An uncertain fit is never proof of a pan.
    """
    a, b = (x.astype("uint8") for x in (previous, current))
    raw = cv.absdiff(a, b)
    if raw.mean() < .65 and np.mean(raw > 12) < .005:
        return "hold"
    # Match the subpixel sampling footprint. Otherwise the extra resampling
    # in even a tiny zoom turns stationary fine texture into a false local edit.
    a, b = (cv.GaussianBlur(x, (5, 5), .85) for x in (a, b))
    pts = cv.goodFeaturesToTrack(a, 64, .015, 5)
    if pts is None or len(pts) < 7:
        return "unknown"
    end, ok, err = cv.calcOpticalFlowPyrLK(a, b, pts, None, winSize=(13, 13), maxLevel=2)
    back, valid, _ = cv.calcOpticalFlowPyrLK(b, a, end, None, winSize=(13, 13), maxLevel=2)
    use = ((ok == 1) & (valid == 1) & (err < 20) &
           (np.linalg.norm(back - pts, axis=2) < .8)).ravel()
    src, dst = pts[use, 0, :], end[use, 0, :]
    if len(src) < 7:
        return "unknown"
    x, y = src.T
    ones, zeros = np.ones_like(x), np.zeros_like(x)
    basis = np.stack((np.column_stack((x, -y, ones, zeros)),
                      np.column_stack((y, x, zeros, ones))), axis=1)
    keep = np.ones(len(src), dtype=bool)
    for _ in range(3):
        if keep.sum() < max(6, .55 * len(src)) or np.ptp(src[keep], axis=0).min() < 15:
            return "unknown"
        fit = np.linalg.lstsq(basis[keep].reshape(-1, 4), dst[keep].ravel(), rcond=None)[0]
        error = np.linalg.norm(basis @ fit - dst, axis=1)
        keep = error <= max(.6, min(2., 2.5 * np.median(error)))
    c, s, dx, dy = fit
    if not .75 < c*c+s*s < 1.32 or np.median(error) > 1.2 or keep.sum() < 6:
        return "unknown"
    warp = np.array([[c, -s, dx], [s, c, dy]])
    prediction = cv.warpAffine(a, warp, a.shape[::-1], borderMode=cv.BORDER_REPLICATE)
    valid = cv.warpAffine(np.ones_like(a), warp, a.shape[::-1], flags=cv.INTER_NEAREST)
    if valid.mean() < .75:
        return "unknown"
    residual = (b.astype("f") - prediction)[valid > 0]
    changed = np.mean(np.abs(residual - np.median(residual)) > 13)
    if changed > .026:
        return "local"
    return "plane" if np.median(np.linalg.norm(dst[keep] - src[keep], axis=1)) > .22 else "hold"


def tone(bgr):
    """Representative-frame lightness and chroma. This does not infer a grade."""
    small = cv.resize(bgr, (27, 48), interpolation=cv.INTER_AREA)[:31]
    lab = cv.cvtColor(small.astype("f")/255, cv.COLOR_BGR2LAB)
    return [round(float(x), 1) for x in lab.mean(axis=(0, 1))]


def passage(plan, catalog, rows, tones):
    groups = defaultdict(list)
    for r in rows:
        groups[r["scene"]].append(r)
    shots = []
    for j, shot in enumerate(plan["scenes"]):
        batch = groups[j]
        kinds = sorted(set().union(*(r["media"] for r in batch if "media" in r)))
        record = any("media" in r for r in batch)
        modes = [r["change"] for r in batch if "change" in r]
        shots.append(dict(at=shot["at"], end=shot["end"], submitted=kinds if record else None,
                          declared=declared(shot, catalog), lab=tones.get(j), pairs=len(modes),
                          planar=modes.count("plane"), quiet=modes.count("hold"),
                          local=modes.count("local"), unknown=modes.count("unknown")))

    def media(row):
        return set(row["declared"] if row["submitted"] is None else row["submitted"])

    albums, plates, bridges, busy = [], [], [], []
    start = plate = None
    for j, shot in enumerate(shots):
        group = groups[j]
        kinds = media(shot)
        # A source can be highly mobile yet do nothing more than replace
        # the preceding source. Keep that question distinct from pan/zoom.
        sourcing = (bool(kinds & {"image", "video"}) and group
                    and not any(r["cast"] in ("full", "close") for r in group))
        if sourcing and not kinds & {"spatial", "vector"}:
            if plate is None:
                plate = j
            if j - plate >= 2:
                plates.append((shot["end"] - shots[plate]["at"], plate, j))
        else:
            plate = None
        if (sourcing and shot["pairs"] >= 3
                and shot["quiet"] + shot["planar"] >= .68*shot["pairs"]):
            if start is None:
                start = j
            span = shot["end"] - shots[start]["at"]
            if j > start and span >= 5:
                albums.append((span, start, j))
        else:
            start = None
        if not group:
            continue
        rival = [r for r in group if r["rival"] > .79 and r.get("change") == "local"
                 and r["contrast"] >= 3 and r.get("offset", 0) > 1]
        if len(rival) >= 3 and len(media(shot) - {"custom"}) >= 2:
            busy.append((len(rival), rival[len(rival)//2]["at"]))
        if not j or not groups[j-1]:
            continue
        prev = shots[j-1]
        left, right = groups[j-1][-2:], group[:3]
        switch = media(prev) != media(shot) or left[-1]["cast"] != right[-1]["cast"]
        if not switch:
            continue
        def centre(qs):
            peaks = [r["peak"] for r in qs if r["peak"]]
            return np.median(peaks, axis=0) if peaks else None
        a, b = centre(left), centre(right)
        jump = round(dist(a, b)) if a is not None and b is not None else None
        lab = (round(dist(prev["lab"], shot["lab"]), 1)
               if prev["lab"] is not None and shot["lab"] is not None else None)
        if (jump or 0) > 470 or (lab or 0) > 25:
            weight = (jump or 0)/540 + (lab or 0)/35
            bridges.append((weight, j, jump, lab))

    study = []
    if albums:
        _, first, last = max(albums)
        study.append(dict(kind="sequence", at=shots[first]["at"], end=shots[last]["end"],
                          shots=last-first+1, reason="多镜以停驻或整体移动为主。换图时观点有新进展吗？"))
    if plates:
        _, first, last = max(plates)
        a, b = shots[first]["at"], shots[last]["end"]
        if not any(a < q["end"] and b > q["at"] for q in study):
            study.append(dict(kind="sources", at=a, end=b, shots=last-first+1,
                              reason="连续多镜用图或视频。区分必要的现场证据、镜内演示和仅仅换图。"))
    if bridges:
        _, j, jump, lab = max(bridges)
        study.append(dict(kind="bridge", at=shots[j]["at"], peak_jump_px=jump,
                          lab_distance=lab, reason="媒介或景别切换。连看交接两侧的视线、光向、色温和气口。"))
    if busy:
        _, at = max(busy)
        study.append(dict(kind="competition", at=at,
                          reason="多层局部运动与强点竞争。试让次要动作先退，复看主次。"))
    return dict(recorded=sum(q["submitted"] is not None for q in shots),
                scenes=len(shots), study=sorted(study, key=lambda r: r["at"]),
                evidence="图层记录仅表明参与合成，缺失时按场内引用推测。运动与代表帧色差只供选段。"), shots


def review(plan, summary, ranges):
    """Keep the screening pass local, even when only the middle of a run changed."""
    rows = []
    for cue in summary.get("study", []):
        t = cue["at"]
        if ranges is not None:
            hits = [max(t, a) for a, b in ranges if t < b and
                    (a < cue["end"] if "end" in cue else a <= t)]
            if not hits:
                continue
            t = min(hits)
        rows.append(dict(cue, inspect_at=t, line=utterance(plan, t)))
    return rows
