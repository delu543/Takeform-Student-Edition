"""A first release is a finished work. Keep prompts and receipts local to one cut."""

from math import ceil
from pathlib import Path
import subprocess
import tempfile

from .images import imread, imwrite
import cv2 as cv
import numpy as np

from . import art, omissions
from .runtime import ff, load, save


QUESTIONS = {
    "argument": "前提、例证、反面意见和结论怎样相接？留意转念、指代和情绪因果。",
    "selection": "对照原声，为什么留住或删去这一段？怎样避免碎剪，也不留下无效重复？",
    "variety": "跨段比较画面信息与动作。重复构图、近似素材或照片轮换有没有替代推进？",
    "craft": "结合本期具体镜头，判断实拍、排版、二维或三维的光色、空间、材质与运动。",
    "gaze": "真人进退与视觉重心如何交接？观察字幕层级、笔画、留白和过渡中间帧。",
    "score": "比较前后乐句或留白。音色、时代感、空间和强弱是否托住作者的态度与转折？",
    "breath": "具体哪次收音、弱字或换气会影响下一句？核对编码后的人声与伴奏。",
}


def intervals(seconds):
    # Bound each item of review material, never the duration or pacing of an edit.
    count = max(1, ceil(seconds / 90))
    edges = [seconds*i/count for i in range(count)] + [seconds]
    return list(zip(edges, edges[1:]))


def prepare(f, dest, plan, seq, flow):
    """Build once from the sealed timeline and decoded film, not the user's description."""
    p = f.parent.parent
    catalog = load(f / "sources.json")
    duration = (catalog.get("host") or load(p / "sources.json")["host"])["duration"]
    removed = omissions.report(p, plan, seq, duration)
    usage = load(f / "reuse.json") if (f / "reuse.json").is_file() else {}
    music = usage.get("music", {})
    echoes = art.echoes(plan, np.load(dest / "trace.npy", mmap_mode="r", allow_pickle=False))
    attention = load(dest / "qc.json")["video"].get("attention", {})
    sequence = attention.get("sequence", {}).get("study", [])
    # Full local detail, plus compact timecoded questions. No thresholds for
    # keeping a passage, choosing a medium, or judging the work's quality.
    flags = {}
    for i in removed["focus"]:
        row = removed["gaps"][i]
        flags[f"omission_{i}"] = dict(at=row["at"], source=row["source"])
    for name, rows in (
        ("fragments", [q for q in flow["cues"] if "out" in q and
                       any(t in q["reasons"] for t in ("密集删接原声", "紧邻短语段", "连续跳切"))]),
        ("returns", [q for q in flow["joins"] if q["kind"] in ("return", "overlap")]),
        ("assets", usage.get("within", [])),
        ("composition", echoes),
        ("sequence", [q for q in sequence if q["kind"] in ("sequence", "sources")]),
        ("music_returns", music.get("returns", [])),
        ("music_history", music.get("matches", [])),
    ):
        if rows:
            flags[name] = dict(count=len(rows), at=rows[0]["at"])
    if usage.get("match_count"):
        flags["prior_assets"] = dict(count=usage["match_count"])
    review = dict(omissions=removed, joins=flow["joins"], cues=flow["cues"], echoes=echoes,
                  sequence=sequence, usage=usage, music=plan.get("music", []),
                  silence=plan.get("silence", []), flags=flags)
    save(dest / "brief/inspection.json", review)
    return dict(flags=flags, echoes=echoes[:3], omissions=omissions.summary(removed))


def comparisons(dest, echoes):
    """Pair decoded scene stills, in order. Contact sheets are only navigation."""
    from .brief import board
    if not echoes:
        return
    rows = load(dest / "art.json")
    tiles = []
    for pair in echoes:
        for k in ("other", "scene"):
            i = pair[k]
            image = imread(str(dest / "review" / f"scene{i}.jpg"))
            if image is None:
                raise ValueError("缺少构图对照帧")
            tiles.append((rows[i]["at"], image))
    board(dest / "brief/echoes.jpg", tiles, len(tiles), columns=2)


def form(seconds, flags):
    return dict(
        judgment={key: dict(at=None, evidence="") for key in QUESTIONS},
        reasons={key: "" for key in flags},
        coverage=dict(view="", audio="", spans=[
            dict(start=a, end=b, at=None, picture="", sound="") for a, b in intervals(seconds)
        ]),
    )


def check(data, seconds, flags):
    """Validate completeness and attachment to this cut. Cannot certify human perception."""
    def fields(obj, expected):
        if not isinstance(obj, dict) or set(obj) != set(expected):
            raise ValueError("请完整核对本轮的审片项目和全片看听范围")

    def moment(obj, start, end):
        t = obj.get("at")
        if type(t) not in (int, float) or not start <= t < end:
            raise ValueError("观察时码必须落在对应成片区间")

    notes = set()

    def note(value):
        if not isinstance(value, str) or len(value.strip()) < 6 or value.strip() in notes:
            raise ValueError("逐项写出不同的具体观察和影响，不能空填或复用结论")
        notes.add(value.strip())

    fields(data["judgment"], QUESTIONS)
    for row in data["judgment"].values():
        fields(row, ("at", "evidence"))
        moment(row, 0, seconds)
        note(row["evidence"])
    fields(data["reasons"], flags)
    for reason in data["reasons"].values():
        note(reason)
    coverage = data["coverage"]
    fields(coverage, ("view", "audio", "spans"))
    spans = coverage["spans"]
    ranges = intervals(seconds)
    if (coverage["view"] not in ("playback", "frames") or coverage["audio"] != "full"
            or not isinstance(spans, list) or len(spans) != len(ranges)):
        raise ValueError("请按时间线完整看听并如实记录画面复看方式和原速通听范围")
    for row, (a, b) in zip(spans, ranges, strict=True):
        fields(row, ("start", "end", "at", "picture", "sound"))
        if (row["start"], row["end"]) != (a, b) or any(
                type(row[k]) not in (int, float) for k in ("start", "end")):
            raise ValueError("请按原始区间顺序复核，不漏过开头、接缝或末尾")
        moment(row, a, b)
        note(row["picture"])
        note(row["sound"])


def reel(pack, part):
    """Prepare listening and picture navigation without filling in any opinion."""
    ranges = intervals(pack["seconds"])
    if not 1 <= part <= len(ranges):
        raise ValueError("请使用从 1 开始的全片复看区间编号")
    a, b = ranges[part-1]
    folder = Path(tempfile.mkdtemp(prefix="reel-", dir=pack["scratch"]))
    result = []
    count = ceil((b-a)/20)
    edges = [a + (b-a)*j/count for j in range(count)] + [b]
    for i, (start, stop) in enumerate(zip(edges, edges[1:])):
        sound = folder / f"{i}.mp3"
        image = folder / f"{i}.jpg"
        # Two frames per second and stereo from the same seek. Never imply
        # that a contact sheet describes in-between motion or proves viewing.
        raw = subprocess.check_output(ff(
            "-ss", start, "-t", stop-start, "-i", pack["movie"],
            "-map", "0:a:0", "-ac", 2, "-c:a", "libmp3lame", "-b:a", "160k", sound,
            "-map", "0:v:0", "-vf", "fps=2:round=up,scale=108:192:flags=area",
            "-pix_fmt", "bgr24", "-f", "rawvideo", "pipe:1"))
        frames = np.frombuffer(raw, np.uint8).reshape(-1, 192, 108, 3)
        if not len(frames):
            raise ValueError("本段没有画面，请核对实际编码")
        sheet = np.zeros((ceil(len(frames)/8)*192, 864, 3), np.uint8)
        for j, frame in enumerate(frames):
            y, x = divmod(j, 8)
            sheet[y*192:(y+1)*192, x*108:(x+1)*108] = frame
        if not imwrite(str(image), sheet, [cv.IMWRITE_JPEG_QUALITY, 93]):
            raise IOError("复看图保存失败")
        result.append(dict(start=start, end=stop, audio=str(sound), frames=str(image)))
    return dict(part=part, parts=len(ranges), view="frames", fps=2, clips=result)
