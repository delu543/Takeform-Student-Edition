"""Choose high-consequence moments before rendering. Never infer artistic merit."""

from .runtime import load


def utterance(plan, at):
    words = [
        c for c in plan.get("captions", []) if c[1] > at - 0.18 and c[0] < at + 0.55
    ]
    return " ".join(c[2].replace("|", "") for c in words)[:60]


def priorities(plan, total):
    """An author may bring any set of actual moments, including unscripted pauses."""
    direction = plan.get("direction", {})
    if not isinstance(direction, dict):
        raise ValueError("direction 应为本片的创作意图对象")
    marks = direction.get("turns", [])
    if not isinstance(marks, list) or any(
        type(t) not in (float, int) or not 0 <= t < total for t in marks
    ):
        raise ValueError("direction.turns 请用成片内的秒数")
    return sorted(set(marks))


def choose(plan, total):
    """The opening, a proof and a late turn. Prefer author's intent, then a real setup."""
    focus = priorities(plan, total)
    candidates = sorted(
        set(
            [t for s in plan["scenes"] for t in s.get("inspect", [])]
            + list(plan.get("listen", []))
        )
    )
    result = []
    for a, b, t in (
        (0, 0.22, min(2, total * 0.1)),
        (0.22, 0.68, total * 0.48),
        (0.68, 1, total * 0.81),
    ):
        lo, hi = total * a, total * b
        if not a:
            hi = min(hi, 15.0)
        for src in (focus, candidates, [t]):
            here = [x for x in src if lo <= x < hi]
            if here:
                result.append(min(here, key=lambda x: abs(x - t)))
                break
    return sorted(set(result))


def study(p, times, span=3.0, against=None):
    """A creative audition, prior to a master. No signatures, no candidate history."""
    from .reels import sketch
    from .project import checked, timeline
    from .delivery import intent
    from .pipeline import sets

    p, _ = checked(p)
    sets(p)
    plan = load(p / "edit.json")
    _, n = timeline(plan, load(p / "sources.json"))
    at = times or choose(plan, n / plan["fps"])
    old = alternative(p, against) if against else None
    before = intent(p)
    path = sketch(p, at, span, audition=True)
    if before != intent(p):
        raise ValueError("试剪期间工程改变，请核实本次样片")
    notes = load(path / "takes.json")
    if old:
        notes["compare"] = compare(old, path, notes)
    from .desk import study as report
    report(path, notes)
    for row in notes["takes"]:
        row.pop("voice", None)
    return dict(stage="study", id=path.name, folder=str(path), **notes)


def alternative(p, key):
    import re

    if not re.fullmatch(r"[0-9a-f]{12}", key):
        raise ValueError("请指定本工程试镜编号")
    folder = p / "proof" / key
    if folder.resolve() != folder or not (folder / "takes.json").is_file():
        raise ValueError("未找到本工程的试镜")
    return folder


def compare(old, new, current):
    """Compare the same performance. Match perceived level by the voice, not by peaks."""
    from .images import imread, imwrite
    import numpy as np
    from scipy.io import wavfile

    def read(name):
        path = old / name
        if path.resolve() != path or not path.is_file():
            raise ValueError("前一版试镜文件不完整")
        return path

    prev = load(read("takes.json"))
    shots = current["takes"]
    if (
        prev.get("frames") != current["frames"]
        or prev.get("fps") != current["fps"]
        or [r.get("voice") for r in prev.get("takes", [])]
        != [r["voice"] for r in shots]
    ):
        raise ValueError("对照需要同一组原声、剪点与试镜窗口。此版可单独查看")
    result = []
    for i, row in enumerate(shots, 1):
        name = f"dry-mix-{i}.wav"
        rate, a = wavfile.read(read(name))
        hz, b = wavfile.read(new / name)
        if hz != rate or a.shape != b.shape:
            raise ValueError("对照声道或长度不匹配")
        n = (len(a) - round(0.22 * hz)) // 2

        # The dry section carries the master gain applied in each respective mix.
        def level(x):
            return max(1e-7, np.linalg.norm(x[:n]))

        gain = min(level(a), level(b))
        ab = np.vstack(
            [a[-n:] * (gain / level(a)), b[n:-n], b[-n:] * (gain / level(b))]
        )
        out = f"ab-{i}.wav"
        wavfile.write(new / out, hz, ab.astype("f"))
        result.append(out)
    for name in current["boards"]:
        if not name.startswith("study-"):
            continue
        a, b = imread(str(read(name))), imread(str(new / name))
        if a is None or b is None or a.shape != b.shape:
            raise ValueError("试镜画面规格不符")
        out = "ab-" + name
        if not imwrite(str(new / out), np.hstack((a, b))):
            raise IOError("无法写入试镜对照")
        result.append(out)
    return result
