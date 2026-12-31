"""Read the speech edit and picture separately. These are listening cues, not a grade."""

from bisect import bisect_right
from collections import Counter
from itertools import pairwise

from .runtime import load


def silence(project):
    path = project / "analysis/host/breaths.json"
    return load(path).get("intervals", []) if path.exists() else []


def quiet(a, b, gaps):
    """A pause trim can still cause a visible jump. Keep both signals."""
    if not gaps or b <= a:
        return False
    i = max(0, bisect_right(gaps, [a, float("inf")]) - 1)
    span = 0
    while i < len(gaps) and gaps[i][0] < b:
        x, y = gaps[i]
        span += max(0, min(y, b) - max(x, a))
        i += 1
    return span >= .8 * (b - a)


def transparent_sets(plan):
    return {s["id"] for s in plan.get("sets", []) if s.get("alpha")}


def subject(shot, at, fps, transparent):
    """Estimate both portrait exposure and the top full-frame insert."""
    visible = shot.get("base") == "host"
    cover = None
    for row in shot.get("layers", []):
        if not (round(row.get("at", shot["at"]) * fps) <= at <
                round(row.get("end", shot["end"]) * fps)):
            continue
        pose = row.get("pose", {})
        if pose.get("a", 1) == 0:
            continue
        if "speaker" in row:
            visible = True
        elif ("src" in row and row["src"] not in transparent
              and "part" not in row and not row.get("core")
              and not row.get("alpha") and row.get("bleed") is not False
              and not (set(pose) - {"a", "cx", "cy", "z"}) and pose.get("a", 1) == 1):
            visible = False
            cover = row["src"]
    if "cast" in shot:
        from .blocking import Cast

        actor = Cast(shot)
        if actor.mode != "off" and actor.at(at / fps)[-1] >= 0.2:
            visible = True
            if actor.mode in ("full", "close"):
                cover = None
    return visible, cover


def joins(plan, seq, gaps=()):
    """Signed jump distance is from the previous out point, not from clip starts."""
    fps, shots = plan["fps"], plan.get("scenes", [])
    transparent = transparent_sets(plan)
    starts = [round(s["at"] * fps) for s in shots]

    def scene(i):
        j = bisect_right(starts, i) - 1
        return j if j >= 0 and i < round(shots[j]["end"] * fps) else None

    for left, right in pairwise(seq):
        f = right["frame"]
        before, after = scene(f - 1), scene(f)
        same = left["src"] == right["src"]
        delta = right["start"] - left["stop"] if same else None
        if not same:
            kind = "source"
        elif abs(delta) <= 1 / fps + 1e-8:
            kind = "continuous"
        elif delta < 0:
            kind = "return" if right["start"] < left["start"] else "overlap"
        elif right["src"] == "host" and quiet(left["stop"], right["start"], gaps):
            kind = "pause"
        else:
            kind = "skip"
        visible = None
        if before is not None and after is not None:
            visible = (subject(shots[before], f - 1, fps, transparent)[0] and
                       subject(shots[after], f, fps, transparent)[0])
        hard = before == after or after is None or shots[after].get("transition", "cut") == "cut"
        yield dict(frame=f, at=round(f / fps, 6), scene=after, jump=kind != "continuous",
                   visible=visible, exposed=bool(visible and hard and kind != "continuous"),
                   kind=kind, src=left["src"], to=right["src"], out=left["stop"],
                   into=right["start"], delta=round(delta, 5) if same else None)


def short_views(plan):
    """Follow full-frame inserts inside a shot, ignoring changes of text or props."""
    fps = plan["fps"]
    transparent = transparent_sets(plan)
    runs = []
    for i, s in enumerate(plan.get("scenes", [])):
        a, b = round(s["at"] * fps), round(s["end"] * fps)
        edges = {a, b}
        for layer in s.get("layers", []):
            if "src" in layer:
                for field in ("at", "end"):
                    if field in layer:
                        f = round(layer[field] * fps)
                        if a < f < b:
                            edges.add(f)
        base = (("host",) if s.get("base") == "host" else
                ("stage", s.get("motif") or s.get("draw") or s.get("render") or i))
        for start, stop in pairwise(sorted(edges)):
            _, full = subject(s, start, fps, transparent)
            key = ("media", full) if full is not None else base
            if runs and runs[-1][2] == key and runs[-1][1] == start:
                runs[-1][1] = stop
            else:
                runs.append([start, stop, key])
    return [dict(at=a / fps, end=b / fps, seconds=(b - a) / fps, view=key[0])
            for a, b, key in runs if b - a < 2 * fps]


def analyze(plan, seq, gaps=()):
    fps = plan["fps"]
    total = (seq[-1]["frame"] + seq[-1]["frames"]) / fps
    rows = list(joins(plan, seq, gaps))
    counts = Counter(r["kind"] for r in rows)
    exposed = [r["at"] for r in rows if r["exposed"]]
    shots = plan.get("scenes", [])
    flashes = short_views(plan)
    # Coalesce administrative splits and edits inside measured silence for the
    # speech view. All cuts, including those, stay in the picture inspection.
    spans = [0] + [r["frame"] for r in rows if r["kind"] not in ("continuous", "pause")]
    spans.append(round(total * fps))
    lengths = [(b - a) / fps for a, b in pairwise(spans)]
    long_jumps = [r for r in rows if abs(r["delta"] or 0) >= 60 and r["kind"] != "pause"]
    stats = dict(seconds=round(total, 4), clips=len(seq), speech_runs=len(lengths),
                 runs_under_2s=sum(d < 2 for d in lengths), pause_trims=counts["pause"],
                 backwards=counts["return"], overlaps=counts["overlap"],
                 jumps_60s=len(long_jumps), source_changes=counts["source"],
                 exposed_joins=len(exposed) if shots else None,
                 scenes=len(shots), scenes_under_2s=sum(
                     round(s["end"] * fps) - round(s["at"] * fps) < 2 * fps for s in shots),
                 short_views=len(flashes), flashes_under_1s=sum(v["seconds"] < 1 for v in flashes))

    speech = [f / fps for f in spans[1:-1]]
    next_to_fragment = {f for a, b in pairwise(spans) if b - a < 2 * fps for f in (a, b)}

    def nearby(times, t):
        return bisect_right(times, t + 4 + 1e-6) - bisect_right(times, t - 4 - 1e-6)

    cues = []
    for r in rows:
        if not r["jump"]:
            continue
        reasons = []
        if r["kind"] in ("return", "overlap"):
            reasons.append("原声回跳" if r["kind"] == "return" else "原声重叠")
        if abs(r["delta"] or 0) >= 60 and r["kind"] != "pause":
            reasons.append("跨度超过一分钟" if abs(r["delta"]) > 60 else "跨度一分钟")
        if r["exposed"]:
            reasons.append("真人直切")
            if nearby(exposed, r["at"]) >= 3:
                reasons.append("连续跳切")
        # Speech can be fragmented in source order, even before storyboarding
        # or under a single uninterrupted cutaway. Ignore measured pause trims.
        if r["kind"] != "pause":
            if r["frame"] in next_to_fragment:
                reasons.append("紧邻短语段")
            if nearby(speech, r["at"]) >= 3 and "连续跳切" not in reasons:
                reasons.append("密集删接原声")
        if reasons:
            cues.append(dict(at=r["at"], reasons=reasons, out=r["out"], into=r["into"]))
    for v in flashes:
        # Aim at the middle, so both sides of a short insert fit in the sample.
        cues.append(dict(at=(v["at"] + v["end"]) / 2,
                         reasons=["短暂回到真人" if v["view"] == "host" else "短镜头"],
                         seconds=v["seconds"]))
    # For equally dense passages, hear an inversion of the argument first.
    cues.sort(key=lambda r: (-len(r["reasons"]), r.get("into", 0) >= r.get("out", 0),
                             -nearby(exposed, r["at"]),
                             -nearby(speech, r["at"]),
                             r.get("seconds", 2), r["at"]))
    return dict(summary=stats, joins=rows, short_views=flashes, cues=cues)


def highlights(plan, report, ranges=None):
    """A compact question with both adjacent utterances. Keep full detail local."""
    lines = plan.get("captions", [])
    picked = []
    for cue in report["cues"]:
        t = cue["at"]
        if ranges is not None and not any(a <= t < b for a, b in ranges):
            continue
        if any(abs(t - p["at"]) < 5 for p in picked):
            continue
        before = [c[2] for c in lines if t - 4 < c[1] and c[0] < t]
        after = [c[2] for c in lines if t <= c[0] < t + 4]
        picked.append(dict(**cue, before="".join(before)[-60:], after="".join(after)[:60]))
        if len(picked) == 3:
            break
    return dict(summary=report["summary"], review=picked)


def rehearse(seq, sources, center, span):
    """Use the same gain rides, source clock and fades, before any art or music."""
    import numpy as np
    from .sound import n
    from .splices import render

    total = seq[-1]["end"]
    if not (0 <= center < total and 0 < span < float("inf")):
        raise ValueError("请核对成片内的试听中心和正数时长")
    span = min(span, total)
    start = min(max(0, center - span / 2), total - span)
    a, b = n(start), n(start + span)
    if b <= a:
        raise ValueError("试听长度至少一个采样点")
    track, _ = render(seq, sources, a, b, verify=True)
    # One common safety gain for MP3. Preserve the level contrast at cuts.
    track *= min(1, .87 / max(float(np.abs(track).max()), 1e-6))
    return start, track


def listen(root, seq, cat, center, span):
    from pathlib import Path
    import hashlib
    import subprocess
    import tempfile
    from .runtime import ff
    from .sound import R

    start, track = rehearse(seq, cat, center, span)
    key = hashlib.sha256(track).hexdigest()[:20]
    dest = root / "analysis" / f"passage-{key}.mp3"
    if not dest.is_file():
        with tempfile.TemporaryDirectory(dir=dest.parent) as work:
            path = Path(work) / dest.name
            subprocess.run(ff("-f", "f32le", "-ar", R, "-ac", 2, "-i", "-",
                              "-ar", 24000, "-ac", 1, "-c:a", "libmp3lame", "-b:a",
                              "96k", path), input=memoryview(track).cast("B"), check=True)
            path.replace(dest)
    return dict(at=center, start=start, seconds=len(track) / R, audio=str(dest))


def inspect(project, details=False, audition=False, at=None, span=12):
    from . import pitch
    from .project import checked, timeline, clip_captions

    root, _ = checked(project)
    plan, cat = load(root / "edit.json"), load(root / "sources.json")
    seq, _ = timeline(plan, cat)
    if audition:
        pitch.require(root)
    elif at is not None:
        raise ValueError("请用 --listen --at 指定试听中心")
    if not plan.get("captions") and (root / "analysis/host/asr.json").is_file():
        plan["captions"], _ = clip_captions(root, plan, cat)
    report = analyze(plan, seq, silence(root))
    result = report if details else highlights(plan, report)
    from . import omissions

    removed = omissions.report(root, plan, seq, cat["host"]["duration"])
    result["omissions"] = removed if details else omissions.summary(removed)
    if audition:
        if at is None:
            if report["cues"]:
                at = report["cues"][0]["at"]
            else:
                skips = [j for j in report["joins"] if j["kind"] == "skip"]
                at = (max(skips, key=lambda j: j["delta"])["at"] if skips
                      else seq[-1]["end"] / 2)
        result["listen"] = listen(root, seq, cat, at, span)
    return result
