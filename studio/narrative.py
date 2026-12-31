"""Follow the editor's original speech markers and visual subjects through recuts.

These checks cannot infer meaning or aesthetics. The editor decides which details
carry a story and which shots form an intentional visual callback.
"""

from math import isfinite
from unicodedata import normalize


def _name(value, field):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} 需要非空文字")
    return " ".join(value.split())


def trace_story(plan, sources, seq, *, selected_only=False):
    """Preserve original seconds across reorderings. Exclude ambience and room tone."""
    data = plan.get("story", [])
    if not isinstance(data, list):
        raise ValueError("story 请填写原声要点列表")
    fps = plan["fps"]
    groups = []
    for group in data:
        if not isinstance(group, dict):
            raise ValueError("story 每段需要 label 和 marks")
        label = _name(group.get("label"), "story.label")
        src = _name(group.get("src", "host"), "story.src")
        # validate and remap receive the full catalog. The render report only
        # receives credited sources, possibly excluding an entirely cut speaker.
        absent = (
            selected_only
            and src not in sources
            and not any(c["src"] == src for c in seq)
        )
        if not absent and (src not in sources or not sources[src].get("audio")):
            raise ValueError(f"story.src 找不到有声原件 {src}")
        marks = group.get("marks")
        if not isinstance(marks, list) or not marks:
            raise ValueError("story.marks 需要至少一个原声秒数")
        if any(
            type(t) not in (int, float)
            or not isfinite(t)
            or t < 0
            or (not absent and t >= sources[src]["duration"])
            for t in marks
        ) or len(set(marks)) != len(marks):
            raise ValueError("story.marks 需用原件范围内互不重复的秒数")
        cuts = [c for c in seq if c["src"] == src and c.get("dialogue", src == "host")]
        mapped = []
        for mark in marks:
            frames = []
            for c in cuts:
                # Both the requested out point and actual quantised end are exclusive.
                if c["start"] <= mark < min(c["stop"], c["start"] + c["frames"] / fps):
                    rel = min(c["frames"] - 1, int((mark - c["start"]) * fps + 1e-7))
                    frames.append(c["frame"] + rel)
            mapped.append(
                dict(source=mark, frames=frames, at=[f / fps for f in frames])
            )
        groups.append(
            dict(
                label=label,
                src=src,
                points=mapped,
                missing=[row["source"] for row in mapped if not row["frames"]],
            )
        )
    return groups


def visual_subjects(plan):
    """Group authored subjects even across different assets and drawing functions."""
    fps = plan["fps"]
    groups = {}
    for i, s in enumerate(plan["scenes"]):
        if "motif" not in s:
            if "callback" in s:
                raise ValueError("callback 需要说明呼应的 motif")
            continue
        name = _name(s["motif"], "motif")
        key = normalize("NFKC", name).casefold()
        group = groups.setdefault(key, dict(motif=name, frames=0, uses=[]))
        a, b = round(s["at"] * fps), round(s["end"] * fps)
        group["frames"] += b - a
        use = dict(index=i, at=a / fps, end=b / fps)
        if "callback" in s:
            use["callback"] = _name(s["callback"], "callback")
        group["uses"].append(use)
    return sorted(groups.values(), key=lambda x: -x["frames"])


def direct_review(plan, sources, seq, pin, look):
    fps = plan["fps"]
    story = trace_story(plan, sources, seq, selected_only=True)
    for group in story:
        kept = [f for m in group["points"] for f in m["frames"]]
        for f in kept:
            pin(f, "story")
        if group["missing"]:
            # A removed point has no output frame. Flag a nearby surviving
            # passage as a listening cue, never report it as the deleted line.
            anchor = kept[0] if kept else 0
            times = "、".join(str(s) for s in group["missing"])
            look(
                anchor,
                anchor + 1,
                "omission",
                f"「{group['label']}」缺 {group['src']} 原声 {times} 秒。标记仅供定位，回原片核对条件、选择和结果。",
            )
    motifs = visual_subjects(plan)
    for group in motifs:
        for use in group["uses"][1:]:
            a, b = round(use["at"] * fps), round(use["end"] * fps)
            pin((a + b - 1) // 2, "motif")
    return dict(story=story, motifs=motifs)
