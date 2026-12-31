"""Episode-local render graph. Reuse finished GOPs, never trust cached QC."""

import hashlib
import json
import os
import platform
import shutil
import subprocess as sp
import tempfile
import time
import sys
import uuid
import zlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .runtime import ROOT, digest, ff, load, save, signature, write

AUDIO = ("mix.wav", "voice.wav", "reference.wav", "master.json", "cut-alerts.json")


def stamp(*parts):
    return hashlib.sha256(
        json.dumps(
            parts, sort_keys=True, allow_nan=False, separators=(",", ":")
        ).encode()
    ).hexdigest()


def inputs(p):
    # Include nested textures, modular code, and their names, not just draw.py.
    return [
        (str(f.relative_to(p)), digest(f))
        for f in sorted((p / "scenes").rglob("*"))
        if f.is_file() and "__pycache__" not in f.parts
    ]


def keys(plan, cat, seq, engine, custom):
    """A transition sees the *unsubtitled* outgoing plate, not its captions."""
    fps = plan["fps"]
    sound = {
        k: plan.get(k) for k in ("fps", "cuts", "music", "effects", "silence", "lufs")
    }
    if any("bed_db" in k for s in plan["scenes"] for k in s.get("blocking", [])):
        sound["envelope"] = [
            (
                s["at"],
                s["end"],
                [
                    {k: v[k] for k in ("at", "move", "bed_db") if k in v}
                    for v in s.get("blocking", [])
                ],
            )
            for s in plan["scenes"]
        ]
    media = {c["src"] for k in ("cuts", "music", "effects") for c in plan.get(k, [])}
    audio = stamp(
        engine,
        sound,
        {k: cat[k] for k in media},
        (custom, plan, cat) if plan.get("score") else None,
    )
    rows = []
    outgoing = None
    loose = stamp(custom, plan, cat)
    local = stamp(
        custom,
        plan.get("story"),
        [(c["src"], c["start"], c["stop"]) for c in seq],
        {k: cat[k] for k in plan.get("references", [])},
    )
    for s in plan["scenes"]:
        a, b = (round(fps * s[k]) for k in ("at", "end"))
        cut = [
            {
                k: c.get(k)
                for k in ("src", "start", "frame", "frames", "fit", "motion", "anchor")
            }
            for c in seq
            if c["frame"] < b and c["frame"] + c["frames"] > a
        ]
        refs = {c["src"] for c in cut} | {
            r["src"] for r in s.get("layers", []) if "src" in r
        }
        refs.update(s.get("references", []))
        logic = None
        if s.get("draw") or s.get("render"):
            # Default for arbitrary Python is whole-plan invalidation. Only opt
            # in for a pure scene function reading declared media and clocks.
            logic = local if plan.get("draw_scope") == "scene" else loose
        plate = stamp(engine, fps, s, cut, {k: cat[k] for k in refs}, logic)
        trans = s.get("transition", "cut") != "cut"
        blend = stamp(plate, outgoing, plan.get("accent")) if trans else plate
        outgoing = (
            blend
            if s.get("render")
            and trans
            and round(s.get("duration", 0.18) * fps) >= b - a
            else plate
        )
        captions = [
            c
            for c in plan["captions"]
            if round(c[0] * fps) < b and round(c[1] * fps) > a
        ]
        rows.append((a, b, stamp(blend, captions, plan.get("style"))))
    return audio, rows


def valid(d, files):
    try:
        if d.resolve() != d or not d.is_dir():
            return False
        meta = load(d / "manifest.json")
        return set(meta) == set(files) and all(
            (d / name).is_file()
            and not (d / name).is_symlink()
            and digest(d / name) == meta[name]
            for name in files
        )
    except (OSError, ValueError, TypeError, KeyError):
        return False


def commit(src, dst, names):
    save(src / "manifest.json", {f: digest(src / f) for f in names})
    if dst.is_symlink():
        raise ValueError("缓存不能指向其他目录")
    if dst.exists():
        dst.rename(dst.with_name("invalid-" + uuid.uuid4().hex))
    src.rename(dst)


def mix(p, plan, cat, seq, f, root, token):
    from .sound import mix as render

    d = root / token
    hit = valid(d, AUDIO)
    if hit:
        for name in AUDIO:
            shutil.copyfile(d / name, f / name)
    else:
        render(plan, cat, seq, f, p)
        tmp = Path(tempfile.mkdtemp(dir=root))
        for name in AUDIO:
            shutil.copyfile(f / name, tmp / name)
        commit(tmp, d, AUDIO)
    return hit


def read_scene(d, a, b):
    try:
        if d.resolve() != d or not (d / "data.json").is_file():
            return None
        data = load(d / "data.json")
        faces = data["portraits"]
        if len(data["crc"]) != b - a or not all(
            str(int(i)) == i and a <= int(i) < b for i in faces
        ):
            return None
        if valid(d, ["clip.mp4", "data.json", *(f"before-{i}.png" for i in faces)]):
            return data
    except (OSError, ValueError, TypeError, KeyError):
        pass
    return None


def feed(proc, pairs, a, b):
    # Overlap the pipe write and fingerprint with the next Metal frame.
    # Retain at most two raw frames. Do not queue up an episode in RAM.
    marks = []

    def send(frame):
        marks.append(zlib.crc32(memoryview(frame)))
        proc.stdin.write(memoryview(frame))

    with ThreadPoolExecutor(1) as writer:
        previous = None
        for i, frame in pairs:
            if i < a:
                continue
            if previous is not None:
                previous.result()
            previous = writer.submit(send, frame)
            if i == b - 1:
                break
        if previous is not None:
            previous.result()
    return marks


def render(p, plan, cat, seq, total, root, rows):
    from .picture import encoder, frames, handles

    if not rows:
        return 0
    fps = plan["fps"]
    dirty = {i for a, b, _ in rows for i in range(a, b)}
    needed = sorted(handles(plan, dirty))
    faces = {}
    with tempfile.TemporaryDirectory(dir=root) as scratch:
        tmp = Path(scratch)
        overlaps, placements, media = {}, {}, {}
        stream = frames(
            p,
            plan,
            cat,
            seq,
            total,
            tmp,
            indices=needed,
            portraits=faces,
            overlaps=overlaps,
            placements=placements,
            media=media,
        )
        pairs = iter(zip(needed, stream, strict=True))
        try:
            for a, b, k in rows:
                slot = tmp / k
                slot.mkdir()
                with sp.Popen(encoder(fps, slot / "clip.mp4"), stdin=sp.PIPE) as proc:
                    marks = feed(proc, pairs, a, b)
                if proc.returncode or len(marks) != b - a:
                    raise ValueError("镜头编码失败")
                part = {i: box for i, box in faces.items() if a <= int(i) < b}
                # Keep risk times alongside the exact cached GOP, including on a cache hit.
                risks = [[i, overlaps[i]] for i in range(a, b) if i in overlaps]
                save(
                    slot / "data.json",
                    dict(
                        crc=marks,
                        portraits=part,
                        overlaps=risks,
                        placements={
                            i: placements[i] for i in range(a, b) if i in placements
                        },
                        media={i: media[i] for i in range(a, b) if i in media},
                    ),
                )
                names = ["clip.mp4", "data.json"]
                for i in part:
                    names.append(f"before-{i}.png")
                    (tmp / names[-1]).rename(slot / names[-1])
                commit(slot, root / k, names)
            if next(pairs, None) is not None:
                raise ValueError("帧序列未闭合")
        finally:
            stream.close()
    return len(needed) - len(dirty)


def split(plan, rows):
    # Metal's render target belongs to one process. Spawn at most one isolated
    # worker and overlap optical flow with less GPU-intensive live composites.
    if (
        len(rows) < 2
        or sum(b - a for a, b, _ in rows) < 12 * plan["fps"]
        or os.environ.get("TAKEFORM_JOBS") == "1"
        or any(s.get("draw") or s.get("render") for s in plan["scenes"])
        and plan.get("draw_scope") != "scene"
    ):
        return rows, []
    shots = {round(s["at"] * plan["fps"]): s for s in plan["scenes"]}

    def work(r):
        a, b, _ = r
        flow = any(l.get("motion") == "flow" for l in shots[a].get("layers", []))
        return (b - a) * (5 if flow else 1)

    groups = [[], []]
    cost = [0, 0]
    for row in sorted(rows, key=work, reverse=True):
        i = int(cost[1] < cost[0])
        groups[i].append(row)
        cost[i] += work(row)
    return sorted(groups[0]), sorted(groups[1])


def worker():
    p, plan, cat, seq, total, root, rows = json.load(sys.stdin)
    render(Path(p), plan, cat, seq, total, Path(root), rows)


def span_us(a, b, fps):
    """FFconcat truncates each duration to microseconds. Difference of endpoints telescopes."""
    return round(b * 1_000_000 / fps) - round(a * 1_000_000 / fps)


def pictures(p, plan, cat, seq, total, f, root, rows):
    from .picture import handles

    fps = plan["fps"]
    found = {k: read_scene(root / k, a, b) for a, b, k in rows}
    dirty = [(a, b, k) for a, b, k in rows if not found[k]]
    crcs = []
    main, extra = split(plan, dirty)
    count = sum(b - a for a, b, _ in dirty)
    args = (p, plan, cat, seq, total, root)
    if extra:
        boot = "import sys;sys.path.insert(0,sys.argv[1]);from studio.accelerate import worker;worker()"
        payload = json.dumps([str(p), plan, cat, seq, total, str(root), extra]).encode()
        with ThreadPoolExecutor(1) as pool:
            bg = pool.submit(
                sp.run,
                [sys.executable, "-I", "-B", "-X", "utf8", "-c", boot, str(ROOT)],
                input=payload,
                check=True,
            )
            pre = render(*args, main)
            bg.result()
        extra_frames = {i for a, b, _ in extra for i in range(a, b)}
        pre += len(handles(plan, extra_frames)) - len(extra_frames)
    else:
        pre = render(*args, main)
    for a, b, k in dirty:
        found[k] = read_scene(root / k, a, b)
        if not found[k]:
            raise ValueError("镜头缓存损坏")
    all_faces, placements, media = {}, {}, {}
    overlaps = []
    entries = ["ffconcat version 1.0"]
    for a, b, k in rows:
        data = found[k]
        crcs.extend(data["crc"])
        placements.update(data.get("placements", {}))
        media.update(data.get("media", {}))
        for i, tag in data["overlaps"]:
            if overlaps and overlaps[-1][1:] == [i, tag]:
                overlaps[-1][1] = i + 1
            else:
                overlaps.append([i, i + 1, tag])
        for i, box in data["portraits"].items():
            name = f"before-{i}.png"
            shutil.copyfile(root / k / name, f / name)
            all_faces[i] = box
        path = Path(os.path.relpath(root / k / "clip.mp4", f)).as_posix()
        if "\n" in path or "\r" in path:
            raise ValueError("工程路径含换行")
        us = span_us(a, b, fps)
        entries += [
            "file '" + path.replace("'", "'\\''") + "'",
            f"duration {us // 1_000_000}.{us % 1_000_000:06d}",
        ]
    save(f / "render-crc.json", crcs)
    save(f / "overlap.json", [[a / fps, b / fps, tag] for a, b, tag in overlaps])
    save(f / "portraits.json", all_faces)
    save(f / "placements.json", placements)
    save(f / "media.json", media)
    write(f / "join.txt", "\n".join(entries) + "\n")
    start = time.monotonic()
    sp.run(
        ff(
            "-f",
            "concat",
            "-safe",
            0,
            "-i",
            f / "join.txt",
            "-map",
            "0:v:0",
            "-an",
            "-c:v",
            "copy",
            "-video_track_timescale",
            fps * 1000,
            f / "picture.mp4",
        ),
        check=True,
    )
    return dict(
        scenes=len(rows),
        rebuilt=len(dirty),
        lanes=1 + int(bool(extra)),
        rendered=count,
        handles=pre,
        frames=total,
        join_s=round(time.monotonic() - start, 3),
    )


def produce(p, plan, cat, seq, total, f, *, base=None):
    start = time.monotonic()
    root = base or p / "cache" / "render-v1"
    if root.resolve() != root:
        raise ValueError("本期缓存目录不可重定向")
    root.mkdir(parents=True, exist_ok=True)
    fonts = [os.environ.get(x, "") for x in ("TAKEFORM_FONT", "TAKEFORM_BOLD")]
    engine = ROOT / "studio"
    files = [
        engine / (name + ".py")
        for name in (
            "accelerate",
            "blocking",
            "picture",
            "props",
            "stage",
            "surface",
            "gpu",
            "desktop",
            "images",
            "typekit",
            "vector",
            "techniques",
            "sound",
            "splices",
            "bank",
            "arrange",
            "safe",
            "runtime",
            "narrative",
            "moves",
        )
    ]
    env = [
        signature([*files, engine / "fonts.json", engine / "instruments.json",
                   ROOT / "requirements.lock", ROOT / "windows.lock", ROOT / "portable.lock",
                   *(engine / "native").glob("*.*")]),
        sp.check_output(["ffmpeg", "-version"]).decode().splitlines()[0],
        platform.platform(),
        [(x, digest(x)) for x in fonts if x],
    ]
    token, rows = keys(plan, cat, seq, env, inputs(p))
    with ThreadPoolExecutor(1) as pool:
        audio = pool.submit(mix, p, plan, cat, seq, f, root, token)
        report = pictures(p, plan, cat, seq, total, f, root, rows)
        report["mix_reused"] = audio.result()
    report["render_s"] = round(time.monotonic() - start, 3)
    return report
