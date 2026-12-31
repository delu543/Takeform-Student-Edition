"""Listen to source speech or render short in-context takes on the real timeline."""

import subprocess
import tempfile
import uuid
from pathlib import Path
from math import ceil

from .runtime import ROOT, ff, run, save, seek
from .safe import OUTPUT


def source_view(source, folder):
    """One small local contact sheet. Seek independently even on long recordings."""
    from io import BytesIO
    from PIL import Image

    dest = folder / "source-view.jpg"
    if dest.is_file():
        return dest
    frames = []
    for fraction in (.06, .50, .92, 0):
        if not fraction and frames:
            break
        data = subprocess.check_output(ff(
            "-ss", seek(source, source["duration"] * fraction), "-i", source["path"],
            "-map", "0:V:0", "-frames:v", 1, "-an", "-sn", "-map_metadata", "-1",
            "-vf", "scale=256:336:force_original_aspect_ratio=decrease",
            "-threads", 1, "-c:v", "png", "-f", "image2pipe", "pipe:1",
        ))
        if data:
            with Image.open(BytesIO(data)) as frame:
                frames.append(frame.convert("RGB"))
    if not frames:
        raise ValueError("未解到原片画面，请核查视频轨")
    sheet = Image.new("RGB", (sum(im.width for im in frames) + 4 * (len(frames) - 1),
                              max(im.height for im in frames)), "#222222")
    left = 0
    for frame in frames:
        sheet.paste(frame, (left, (sheet.height - frame.height) // 2))
        left += frame.width + 4
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        target = Path(tmp) / dest.name
        sheet.save(target, quality=90)
        target.replace(dest)
    return dest


def listen(source, dest, duration, step=12, *, origin=0):
    """Decode each excerpt separately. MP3 bit reservoirs must never cross a file cut."""
    dest = Path(dest).resolve()
    if dest.is_relative_to(ROOT):
        raise ValueError("审片资料不能放进仓库")
    dest.mkdir(parents=True, mode=0o700, exist_ok=True)
    from concurrent.futures import ThreadPoolExecutor

    def chunk(n):
        first = max(0, n * step - 0.25)
        end = min(duration, (n + 1) * step + 0.25)
        target = dest / f"a{n:04d}.mp3"
        run(
            *ff(
                "-ss",
                str(origin + first),
                "-t",
                str(end - first),
                "-i",
                source,
                "-map",
                "0:a:0",
                "-vn",
                "-map_metadata",
                "-1",
                "-map_chapters",
                "-1",
                "-af",
                "aresample=first_pts=0,adelay=250:all=1,apad=pad_dur=0.25",
                "-ar",
                24000,
                "-c:a",
                "libmp3lame",
                "-b:a",
                "128k" if step == 12 else "96k",
                target,
            )
        )
        return [first, end]

    with ThreadPoolExecutor(3) as pool:
        return list(pool.map(chunk, range(ceil(duration / step))))


def windows(seconds, span, fps, count):
    length = min(count, round(span * fps))
    if length < 1 or not seconds:
        raise ValueError("需要时间和试剪时长")
    for t in seconds:
        if not 0 <= t < count / fps:
            raise ValueError("试剪点在成片外")
        a = min(count - length, max(0, round(t * fps) - length // 2))
        yield a, a + length


def targets(marks, clock):
    """Accept a cut time or @label from this episode's source clock."""
    for mark in marks:
        if isinstance(mark, str) and mark.startswith("@"):
            times = clock.get(mark[1:])
            if not times:
                raise ValueError(f"没有保留的原声位置 {mark}")
            yield from times
        else:
            yield float(mark)


def sketch(project, seconds, span, *, folder=None, audition=False):
    """Same mix and renderer, only requested frames. No review, ledger or release."""
    from .picture import frames, handles
    from .project import checked, validate
    from .sound import mix

    if audition:
        import cv2
        from scipy.io import wavfile
        from .acceptance import guides
        from .brief import board
        from .intent import utterance
        from .runtime import load
    p, _ = checked(project)
    plan, cat, seq, count = validate(p, preview=True)
    fps = plan["fps"]
    from .techniques import beats

    cues = list(targets(seconds, beats(plan, cat, seq)))
    spans = list(dict.fromkeys(windows(cues, span, fps, count)))
    out = folder or p / "proof" / uuid.uuid4().hex[:12]
    out.mkdir(mode=0o700, parents=True)
    with tempfile.TemporaryDirectory(dir=out) as work:
        work = Path(work)
        # Full audio context keeps ducking, release tails and master gain intact.
        mix(plan, cat, seq, work, p)
        meta = {}
        if audition:
            def excerpt(key, a, b):
                # Copy only the audition span. Returning a view would keep the
                # temporary WAV mapped and prevent its removal on Windows.
                rate, data = wavfile.read(work / (key + ".wav"), mmap=True)
                return rate, data[round(rate*a/fps):round(rate*b/fps)].copy()
            gain = 10 ** (load(work / "master.json")["gain_db"] / 20)
            meta["takes"] = []
            tiles, clean = [], []
        for i, (a, b) in enumerate(spans):
            if audition:
                rate, voice = excerpt("voice", a, b)
                mix_rate, master = excerpt("mix", a, b)
                if mix_rate != rate:
                    raise ValueError("试听轨采样率不一致")
                import numpy as np

                name = f"dry-mix-{i + 1}.wav"
                gap = np.zeros((round(0.22 * rate), 2), dtype="f")
                wavfile.write(
                    out / name, rate, np.vstack((voice * gain, gap, master)).astype("f")
                )
                marks = sorted(
                    {min(b - 1, a + round((b - a - 1) * f)) for f in (0.09, 0.5, 0.91)}
                )
                import hashlib

                meta["takes"].append(
                    dict(
                        at=round((a + b) / 2 / fps, 3),
                        line=utterance(plan, (a + b) / 2 / fps),
                        sound=name,
                        voice=hashlib.sha256(voice.tobytes()).hexdigest(),
                        clip=f"take-{i + 1}.mp4",
                    )
                )
            under = dict.fromkeys(marks) if audition else None
            sample = handles(plan, set(range(a, b)))
            cmd = ff(
                "-f",
                "rawvideo",
                "-s",
                "1080x1920",
                "-pix_fmt",
                "bgr24",
                "-r",
                fps,
                "-i",
                "-",
                "-ss",
                a / fps,
                "-t",
                (b - a) / fps,
                "-i",
                work / "mix.wav",
                "-vf",
                OUTPUT,
                "-colorspace",
                "bt709",
                "-color_primaries",
                "bt709",
                "-color_trc",
                "bt709",
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "12",
                "-threads",
                5,
                "-c:a",
                "aac",
                "-b:a",
                "320k",
                "-movflags",
                "+faststart",
                out / f"take-{i + 1}.mp4",
            )
            with subprocess.Popen(cmd, stdin=subprocess.PIPE) as proc:
                for j, img in zip(
                    sorted(sample),
                    frames(p, plan, cat, seq, count, work, sample=sample, under=under),
                    strict=True,
                ):
                    if audition and j in marks:
                        clean.append(
                            (
                                j / fps,
                                cv2.resize(
                                    under.pop(j),
                                    (270, 480),
                                    interpolation=cv2.INTER_AREA,
                                ),
                            )
                        )
                        tiles.append(
                            (
                                j / fps,
                                cv2.resize(
                                    guides(img),
                                    (270, 480),
                                    interpolation=cv2.INTER_AREA,
                                ),
                            )
                        )
                    if j >= a:
                        proc.stdin.write(memoryview(img))
            if proc.returncode:
                raise ValueError("试剪输出失败")
    if audition:
        meta["boards"] = []
        for start in range(0, len(tiles), 12):
            name = f"study-{start // 12}.jpg"
            page = tiles[start : start + 12]
            board(out / name, page, len(page))
            meta["boards"].append(name)
            name = name.replace("study-", "under-")
            board(out / name, clean[start : start + 12], len(page))
            meta["boards"].append(name)
    save(out / "takes.json", dict(fps=fps, frames=spans, **meta))
    return out
