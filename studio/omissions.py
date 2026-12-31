"""What fell outside the edit, in source order, including the head and tail."""

from bisect import bisect_left

from .runtime import load


def uncovered(seq, fps, duration):
    """Complement of the union, not the sum of jumps across reordered speech."""
    cursor = 0.
    before = None
    for cut in sorted((c for c in seq if c["src"] == "host" and c.get("dialogue", True)),
                      key=lambda c: c["start"]):
        start = cut["start"]
        end = min(duration, cut["stop"], start + cut["frames"] / fps)
        if start > cursor + 1e-7:
            yield cursor, start, before, cut["at"]
        if end > cursor:
            cursor, before = end, cut["end"]
    if duration > cursor + 1e-7:
        yield cursor, duration, before, None


def compare(plan, seq, duration, segments, gaps=()):
    from .continuity import quiet

    # ASR is a locator. Never decide that a quiet consonant is expendable.
    words = sorted(((w["start"] + w["end"]) / 2, w["word"])
                   for s in segments for w in (s.get("words") or [
                       dict(start=s["start"], end=s["end"], word=s["text"])]))
    mid = [t for t, _ in words]
    lines = plan.get("captions", [])
    fps = plan["fps"]
    for start, stop, before, after in uncovered(seq, fps, duration):
        i, j = bisect_left(mid, start), bisect_left(mid, stop)
        text = "".join(w for _, w in words[i:j]).strip()
        whole = sum(start <= s["start"] and s["end"] <= stop and bool(s["text"].strip())
                    for s in segments)
        location = after if after is not None else max(0., (before or 0.) - 1 / fps)
        left = "".join(line[2] for line in lines if location - 4 < line[1] and line[0] < location)
        right = "".join(line[2] for line in lines if location <= line[0] < location + 4)
        yield dict(source=[start, stop], at=location, outgoing=before, incoming=after,
                   seconds=round(stop-start, 4), whole=whole, text=text,
                   pause=not text and not whole and quiet(start, stop, gaps),
                   before=left[-64:], after=right[:64])


def report(p, plan, seq, duration):
    from .continuity import silence

    source = p / "analysis/host/asr.json"
    segments = load(source)["segments"] if source.is_file() else []
    rows = list(compare(plan, seq, duration, segments, silence(p)))
    # Always compare the largest omission, plus every removed passage. No
    # duration target, automatic excision, or exemption based on film length.
    spoken = [i for i, row in enumerate(rows) if not row["pause"]]
    focus = {i for i in spoken if rows[i]["whole"] >= 2}
    if spoken:
        focus.add(max(spoken, key=lambda k: rows[k]["seconds"]))
    return dict(transcribed=bool(segments), gaps=rows, focus=sorted(focus))


def summary(report):
    rows = report["gaps"]
    focus = sorted(report["focus"], key=lambda i: -rows[i]["seconds"])
    return dict(gaps=len(rows), transcribed=report["transcribed"], passages=len(focus),
                inspect=[dict(rows[i], text=rows[i]["text"][:120]) for i in focus[:3]])
