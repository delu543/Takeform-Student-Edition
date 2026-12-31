"""Flag places to look and listen. No automated taste score or shot quota."""

from collections import defaultdict
from math import isfinite
from fractions import Fraction

from . import continuity
from .runtime import save
from .narrative import direct_review


def review_map(plan, sources, seq, gaps=()):
    fps = plan["fps"]
    total = seq[-1]["frame"] + seq[-1]["frames"]
    scenes = plan["scenes"]
    pins, issues, pieces = defaultdict(list), [], []
    flow = continuity.analyze(plan, seq, gaps)

    def pin(frame, label):
        i = max(0, min(total - 1, int(frame)))
        if label not in pins[i]:
            pins[i].append(label)
        return i

    def look(lo, hi, code, reason):
        j = pin(lo, code)
        issues.append(
            dict(at=j / fps, end=min(total, hi) / fps, code=code, reason=reason)
        )

    from .intent import priorities

    for t in priorities(plan,total/fps):
        pin(round(t*fps),"turn")
    pin(0, "first")
    for sec in (3, 15):
        if sec * fps < total:
            pin(sec * fps, f"hook-{sec}")
    pin(total // 2, "middle")
    pin(max(0, total - 1 - 3 * fps), "payoff")
    pin(total - 1, "last")

    for scene_idx, s in enumerate(scenes):
        a, b = round(s["at"] * fps), round(s["end"] * fps)
        layers = s.get("layers", [])
        # Inspect the hardest moment in every scene as well as the transitions.
        pin((a + b - 1) // 2, "body")
        if scene_idx and s.get("transition", "cut") != "cut":
            d = round(s.get("duration", 0.18) * fps)
            pin(a - 1, "out")
            pin(min(b - 1, a + max(0, (d - 1) // 2)), "overlap")
            pin(min(b - 1, a + d), "settle")
        inspect = s.get("inspect", [])
        if not isinstance(inspect, list):
            raise ValueError("inspect 请给出本场的成片秒数列表")
        for mark in inspect:
            if (
                type(mark) not in (float, int)
                or not isfinite(mark)
                or not a <= round(mark * fps) < b
            ):
                raise ValueError(f"inspect 请写本场以内的成片秒数，第 {scene_idx+1} 场")
            pin(round(mark * fps), "director")
        for r in layers:
            k = r.get("src")
            x, y = round(r.get("at", s["at"]) * fps), round(
                r.get("end", s["end"]) * fps
            )
            if not k:
                continue
            m = sources[k]
            if m["kind"] == "video" and r.get("motion") == "flow" and m.get("rate"):
                rate = Fraction(str(m["rate"])) / fps
                if rate.denominator > 1 and y - x >= 3:
                    # Optical-flow failure can be invisible at the exact source frames.
                    # Sample the between-frames too, including near any manual marks.
                    seeds = {x + round((y - x - 1) * f) for f in (0.12, 0.5, 0.85)}
                    seeds.update(
                        round(t * fps) for t in inspect if x <= round(t * fps) < y
                    )
                    for seed in seeds:
                        i = max(x + 1, min(y - 2, seed))
                        if ((i - x) * rate).denominator == 1:
                            i = i + 1 if i + 2 < y else i - 1
                        if x < i < y - 1:
                            pin(i - 1, "motion-left")
                            pin(i, "motion")
                            pin(i + 1, "motion-right")
                    look(
                        x,
                        y,
                        "flow",
                        "逐帧看快速交叠、文字、手指和细边。重影或拉花时回到源场景补渲染，或改用原生时序。",
                    )
        pieces.append(
            dict(
                index=scene_idx,
                beat=s.get("beat", ""),
                at=a / fps,
                end=b / fps,
                why=s.get("why", ""),
                sound=s.get("sound", ""),
            )
        )

    # Covering only one side of a cut already breaks the face-to-face jump.
    for join in flow["joins"]:
        f = join["frame"]
        if join["exposed"]:
            pin(f - 1, "left")
            look(f, f + 1, "join", "对照眼神、发音和手势，连听前因后果是否接得住。")
        if join["kind"] in ("return", "overlap") or abs(join["delta"] or 0) >= 60:
            pin(f - 1, "sequence-before")
            pin(f, "sequence-after")
    for lo, hi, msg, *extra in plan["captions"]:
        chars = sum(c.isalnum() for c in msg)
        if chars >= 6 and chars / (hi - lo) > 10:
            look(
                round(lo * fps),
                round(hi * fps),
                "reading",
                "手机上读一遍，听清句尾再决定拆分或调整入点。",
            )
    narrative = direct_review(plan, sources, seq, pin, look)
    return dict(
        **narrative,
        fps=fps,
        frames=total,
        scenes=pieces,
        joins=flow["joins"],
        continuity=continuity.highlights(plan, flow),
        notes=sorted(issues, key=lambda q: q["at"]),
        proof=[dict(frame=i, seconds=i / fps, reasons=pins[i]) for i in sorted(pins)],
    )


def record(folder, plan, cat, seq, project=None):
    data = review_map(plan, cat, seq, continuity.silence(project) if project else ())
    if project and "host" in cat:
        from . import omissions

        removed = omissions.report(project, plan, seq, cat["host"]["duration"])
        data["continuity"]["omissions"] = omissions.summary(removed)
    save(folder / "direction.json", data)
    return data
