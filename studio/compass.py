"""Optional techniques and episode-local notes. No cross-project preference reads."""

from contextlib import contextmanager
import os
from .runtime import save, load

AXES = ("story", "attention", "picture", "motion", "sound", "type", "portrait")
MODES = ("argument", "experience", "reflection", "mixed")
LENSES = {
    "argument": "观点 · 让同一句里的前提和结论互相照亮。反问可以只靠眼神、停顿、排版和位置变化。",
    "experience": "个人成长 · 留下迟疑、代价和下一次改变的行动。让当年的自己与今天的自己互相回答。",
    "reflection": "深度思考 · 先让观众相信一种观看方式，再改变视点。把没有想通的那口气留给本人。",
}
# Keys are stable handles. Improve a method in place rather than adding a rule per film.
MOVES = {
    "compare": "一份证据，两种决定。保持素材、时长或构图相同，只让决定结果的变量改变。",
    "match": "换时空时让视线落在同一位置，动作方向接续。用切换后的差异制造新意思。",
    "threshold": "跟一次具体的犹豫。空间先挡住观众，等人物真正做了选择，才让人看见另一侧。",
    "air": "提前听见下一场，或让上一场的声音留在人物脸上。把最难开口的那一刻留空。",
    "reveal": "先给局部，再让空间关系推翻第一印象。每一层出现都要改变理解。",
    "return": "回到之前的机位、乐句或动作，更换一次结果。最后一镜回答开头，或把问题交给观众。",
}


@contextmanager
def locked(file):
    file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with file.open("a+b") as f:
        if os.name == "nt":
            import msvcrt
            if not f.tell():
                f.write(b"\0")
                f.flush()
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_LOCK, 1)
            try:
                yield
            finally:
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX)
            yield


def compass(mode="mixed"):
    return dict(mode=mode if mode in MODES else "mixed", lenses=LENSES)


def learn(p, mode, feedback=None, methods=None):
    """Explicit release notes are local to one project and never enter another brief."""
    if (set(feedback or ()) - set(AXES)) or (set(methods or ()) - MOVES.keys()):
        raise ValueError("只能保存已定义的技法或维度")
    path = p / "analysis/notes.json"
    with locked(path.with_suffix(".lock")):
        notes = load(path) if path.exists() else {}
        notes["mode"] = mode if mode in MODES else "mixed"
        for key, rows in (("methods", methods), ("feedback", feedback)):
            if rows is not None:
                notes[key] = list(dict.fromkeys(rows))
        save(path, notes)
    return notes
