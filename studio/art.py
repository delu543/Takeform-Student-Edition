"""Read the final pictures beside their lines. Signals guide a human, never score style."""

from collections import Counter
from pathlib import Path
import re
from .images import imread, imwrite
import cv2 as cv
import numpy as np

from .intent import utterance
from .runtime import load, save


def scene_frame(shot, fps):
    """Prefer the actual insert to a frame before it appears."""
    a, b = shot["at"], shot["end"]
    spans = [
        (row.get("at", a), row.get("end", b))
        for row in shot.get("layers", [])
        if "src" in row
    ]
    if spans:
        a, b = max(spans, key=lambda pair: pair[1] - pair[0])
    return max(
        round(a * fps), min(round(b * fps) - 1, round((a * 0.42 + b * 0.58) * fps))
    )


def inspect(plan, catalog, folder):
    """One fingerprint per decoded scene. Store full notes on disk, send a few times."""
    rows, previous = [], None
    roles = Counter()
    duration = 0
    dark = 0
    for i, scene in enumerate(plan["scenes"]):
        image = imread(str(folder / "review" / f"scene{i}.jpg"))
        if image is None:
            raise ValueError("未找到解码后的镜头缩略图")
        # Remove the lower caption band from the comparison.
        small = cv.resize(image, (27, 48), interpolation=cv.INTER_AREA)[:31]
        luma = cv.cvtColor(small, cv.COLOR_BGR2GRAY)
        at = scene_frame(scene, plan["fps"]) / plan["fps"]
        length = scene["end"] - scene["at"]
        duration += length
        classes = set()
        if "cast" in scene:
            from .blocking import Cast

            if Cast(scene).at(at)[-1] >= 0.2:
                classes.add("真人")
        if scene["base"] == "host":
            classes.add("真人")
        if scene.get("draw") or scene.get("render"):
            classes.add("自绘")
        refs = list(scene.get("references", []))
        for key in refs:
            src = catalog.get(key, {})
            classes.add("三维" if src.get("recipe") else src.get("kind", "素材"))
        flags = []
        for layer in scene.get("layers", []):
            if not layer.get("at", scene["at"]) <= at < layer.get("end", scene["end"]):
                continue
            if "src" in layer:
                key = layer["src"]
                src = catalog.get(key, {})
                refs.append(key)
                classes.add("三维" if src.get("recipe") else src.get("kind", "素材"))
                path = Path(src.get("path", ""))
                if re.search(
                    r"waveform|气口|停顿|波形|试音|dry-mix|testsrc|诊断|^board-|^source-view",
                    path.stem + " " + key,
                    re.I,
                ) or path.parent.name in {"analysis", "acceptance", "brief"}:
                    flags.append("疑似测试或分析素材，核对与原话的关系")
            elif "svg" in layer:
                classes.add("SVG")
            elif "speaker" in layer:
                classes.add("真人")
            elif "text" in layer:
                classes.add("文字")
        roles.update(classes or {scene["base"]})
        is_dark = float((luma < 64).mean()) > 0.74
        if is_dark:
            dark += length
        if previous is not None and float(cv.absdiff(small, previous).mean()) < 11:
            flags.append("相邻构图近似，比较视线和信息变化")
        if scene["base"] == "stage" and is_dark and not refs:
            flags.append("暗底自绘，核对层次与叙事作用")
        rows.append(
            dict(
                at=round(at, 4),
                line=utterance(plan, at),
                sources=refs,
                why=scene.get("why", "")[:80],
                notes=flags,
            )
        )
        previous = small
    save(folder / "art.json", rows)
    watch = [
        row["at"]
        for row in sorted(
            rows,
            key=lambda r: (any("测试" in v for v in r["notes"]), len(r["notes"])),
            reverse=True,
        )
        if row["notes"]
    ]
    return dict(
        scene_samples=len(rows),
        media=dict(roles),
        dark_sample_pct=round(100 * dark / max(duration, 0.001)),
        inspect=watch[:4],
    )


def echoes(plan, trace):
    """Compare distant as well as adjacent designs on the actual decoded clock.

    Compare multiple phases above the caption band. Keep just the closest
    earlier neighbour per shot. A deliberate reprise needs editorial context.
    """
    prior, result = [], []
    fps = plan["fps"]
    for i, shot in enumerate(plan["scenes"]):
        if ((shot.get("base") == "host" or shot.get("uses_host"))
                and not shot.get("references") and not shot.get("layers")):
            continue
        a, b = round(shot["at"]*fps), round(shot["end"]*fps)
        marks = [a + int((b-a-1)*q) for q in (.21, .52, .83)]
        sample = trace[marks, :31].astype("f")
        if np.median(sample.std(axis=(1, 2))) < 7:
            continue  # Bare fields of one shade are not evidence of a template.
        centered = sample - sample.mean(axis=(1, 2), keepdims=True)
        normal = centered / np.maximum(centered.std(axis=(1, 2), keepdims=True), 1.)
        closest = None
        for prev, k, ref, shape in prior:
            gap = float(np.median(np.abs(sample-ref).mean(axis=(1, 2))))
            if gap >= 12 or np.median((normal*shape).mean(axis=(1, 2))) < .9:
                continue  # A common palette alone is not a shared design.
            if closest is None or gap < closest[0]:
                closest = gap, prev, k
        if closest:
            gap, prev, k = closest
            result.append(dict(at=marks[1]/fps, previous=k/fps, scene=i, other=prev,
                               luma_difference=round(gap, 2)))
        prior.append((i, marks[1], sample, normal))
    return result


def plates(p, keys, at=None, span=None, anchor=None):
    """Preview catalog sources without exposing a whole directory to the conversation."""
    from .project import checked
    from .runtime import digest, ff, run, seek
    from tempfile import TemporaryDirectory

    p, _ = checked(p)
    if anchor is not None and not 0 <= anchor <= 1:
        raise ValueError("取景锚点为 0 至 1")
    cat = load(p / "sources.json")
    result = {}
    for key in keys:
        src = cat[key]
        if (
            src["kind"] not in ("video", "image")
            or digest(src["path"]) != src["sha256"]
        ):
            raise ValueError("需已登记且内容未变化的视频或图片")
        from .accelerate import stamp
        start = 0 if at is None else at
        stop = src["duration"] if span is None else start + span
        if src["kind"] == "video":
            if not 0 <= start < stop <= src["duration"] + .001:
                raise ValueError("请核对实拍素材的起点与用段长度 " + key)
        elif at is not None or span is not None:
            raise ValueError("静态素材不需要用段时间")
        token = stamp(src["sha256"], start, stop, anchor)
        out = p / "analysis" / ("plate-" + token[:16] + ".jpg")
        if not out.is_file():
            with TemporaryDirectory(dir=out.parent) as tmp:
                images = []
                for i, u in enumerate(
                    [0.08, 0.5, 0.91] if src["kind"] == "video" else [0]
                ):
                    file = Path(tmp) / f"{i}.jpg"
                    end = max(0, src["duration"] - 1 / float_rate(src))
                    clock = seek(src, min(start + u * (stop-start), end))
                    wide = "scale=288:300:force_original_aspect_ratio=decrease,pad=288:300:(ow-iw)/2:(oh-ih)/2"
                    graph = wide
                    if anchor is not None:
                        graph = (f"split[a][b];[a]{wide}[full];[b]scale=162:288:"
                                 "force_original_aspect_ratio=increase,"
                                 f"crop=162:288:(iw-ow)*{anchor}:(ih-oh)/2,"
                                 "pad=162:300:0:6[crop];[full][crop]hstack")
                    run(
                        *ff(
                            *(["-ss", clock] if clock > 0 else []),
                            "-i",
                            src["path"],
                            "-map",
                            "0:V:0",
                            "-frames:v",
                            1,
                            "-vf",
                            graph,
                            "-q:v",
                            "2",
                            file,
                        )
                    )
                    images.append(imread(str(file)))
                target = Path(tmp) / "plate.jpg"
                if any(v is None for v in images) or not imwrite(
                    str(target), np.hstack(images)
                ):
                    raise ValueError("素材抽帧失败")
                target.replace(out)
        result[key] = dict(
            preview=str(out),
            width=src["width"],
            height=src["height"],
            seconds=src["duration"],
            range_s=[start, stop], anchor=anchor,
            crop_height_px=round(min(src["height"], src["width"] * 16/9)),
            credit=src["credit"],
            rights=src["rights"],
        )
    return result


def float_rate(src):
    from fractions import Fraction

    try:
        return max(0.01, float(Fraction(src.get("rate") or 1)))
    except (ValueError, ZeroDivisionError):
        return 1
