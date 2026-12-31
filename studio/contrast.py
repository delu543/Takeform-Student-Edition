"""Match blind source nominations to what was actually said in a cut.

Neither the editor's story labels nor a presumed ideal duration participate.
"""

from pathlib import Path
from .runtime import load, digest
from .narrative import trace_story

PICKS = {
    "action": "最独特、看得见代价的行动，或真正改变结果的一步",
    "contrast": "最能推翻观众旧直觉的一组对照、反例或条件",
    "transfer": "不同处境的具体连接，或开始时的问题在后来怎样得到回应",
}


def windows(length, step=24):
    return {
        str(t): min(length, t + step)
        for t in range(0, int(length) + 1, step)
        if t < length
    }


def missing(sequence, fps, length):
    cuts = sorted(
        (c["start"], min(c["stop"], c["start"] + c["frames"] / fps))
        for c in sequence
        if c["src"] == "host" and c.get("dialogue", True)
    )
    start = 0
    for left, right in cuts + [(length, length)]:
        if left - start >= 0.4:
            yield [start, left]
        start = max(start, right)


def kept(seq, fps, length, at):
    group = dict(label="source", marks=[at])
    row = trace_story(
        dict(fps=fps, story=[group]), {"host": dict(audio=True, duration=length)}, seq
    )[0]
    return row["points"][0]["at"]


def nominees(picks, echo):
    result = dict(picks)
    if echo and echo["setup"] is not None:
        for k in ("setup", "payoff"):
            result[k] = dict(at=echo[k], evidence=echo["evidence"])
    return result


def compare(sequence, fps, length, picks, echo=None):
    if not isinstance(picks, dict) or picks.keys() != PICKS.keys():
        raise ValueError("请独立提名原声中的行动、反差与连接。缺项说明原因")
    cuts = list(missing(sequence, fps, length))
    points = {}
    for name, item in nominees(picks, echo).items():
        if not isinstance(item, dict) or set(item) != {"at", "evidence"}:
            raise ValueError("原声提名需写时间和理由")
        if not isinstance(item["evidence"], str) or not item["evidence"].strip():
            raise ValueError("提名和缺项均需说明")
        at = item["at"]
        if at is None:
            continue
        targets = kept(sequence, fps, length, at)
        nearby = [[a, b] for a, b in cuts if b > at - 4 and a < at + 4]
        points[name] = dict(source=at, at=targets, context=nearby)
    return dict(
        points=points,
        absent=[k for k, v in points.items() if not v["at"]],
        long_cuts={
            str(i): pair for i, pair in enumerate(cuts) if pair[1] - pair[0] >= 4
        },
        cuts=cuts,
    )


def replay(build, files):
    """Read-only historical backtest, never create a review or a release receipt."""
    f = Path(build).resolve(strict=True)
    seal = load(f / "verified.json")
    if digest(f / "film.mp4") != seal["artifacts"]["film.mp4"]:
        raise ValueError("成片指纹变化")
    plan = load(f / "edit.json")
    from .project import timeline

    cat = load(f / "sources.json")
    seq, _ = timeline(plan, cat)
    if seq != load(f / "mapped.json")["sequence"]:
        raise ValueError("本地时间线与原构建不符")
    if not files:
        raise ValueError("需要独立原声提名")
    reports = []
    for file in files:
        content = load(file)
        reports.append(
            compare(
                seq,
                plan["fps"],
                cat["host"]["duration"],
                content.get("picks", content),
                content.get("echo"),
            )
        )
    return dict(
        revision=f.name,
        sha256=seal["artifacts"]["film.mp4"],
        picks=[dict(points=d["points"], absent=d["absent"]) for d in reports],
        long_cuts=reports[0]["long_cuts"],
    )


def check_repair(issue, repair, seq, fps, length):
    if "source" not in issue:
        return
    other = repair.get("equivalent")
    if other is None and kept(seq, fps, length, issue["source"]):
        return
    if other is None or not kept(seq, fps, length, other):
        raise ValueError(
            "关键原声仍缺。先试放回，或用 equivalent 标出保有相同含义的实录原声秒数"
        )
    if not isinstance(repair.get("why"), str) or not repair["why"].strip():
        raise ValueError("说明为何替代及如何保住原意，复听修改处")


def protect_repairs(rounds, pending, seq, fps, length):
    """A later picture or sound pass must not silently undo a verified story repair."""
    active = {v.get("source") for v in pending.values()}
    approved = {}
    for r in rounds:
        for key, item in r["pending"].items():
            at = item.get("source")
            if at is None or at in active:
                continue
            if r.get("protocol") == 3 or all(
                role["final"]["followups"][key]["decision"] == "pass"
                for role in r["roles"].values()
            ):
                approved[at] = r["repairs"][key]
    for at, repair in approved.items():
        if not kept(seq, fps, length, at):
            check_repair(dict(source=at), repair, seq, fps, length)


def findings(seat, first):
    """Keep divergent opinions. Require a practical edit test even for a blind consensus to cut."""
    cross = seat["cross"]
    for k, item in cross["context"].items():
        pick = nominees(seat["source"]["picks"], seat["source"]["echo"])[k]
        missing = k in seat["absent"]
        if item["decision"] == "revise" or (missing and first):
            yield dict(
                axis="story",
                source=pick["at"],
                decision="revise" if item["decision"] == "revise" else "refine",
                evidence=pick["evidence"] + " / " + item["evidence"],
                change=item.get("change")
                or "原声提名缺失。实剪含前因与后果的版本，核验原声或同义替代。",
            )
    for row in cross.get("omissions", {}).values():
        if row["decision"] == "revise":
            yield dict(
                axis="story",
                source=row["at"],
                decision="revise",
                evidence=row["evidence"],
                change=row["change"],
            )
    if cross["picture"]["decision"] == "revise":
        yield dict(
            axis="picture",
            at=cross["exchange"]["at"],
            other=cross["exchange"]["other"],
            evidence=cross["exchange"]["evidence"],
            **cross["picture"]
        )
