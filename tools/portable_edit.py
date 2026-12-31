"""Local, CPU-only editing in the current workspace."""

import argparse
import hashlib
import io
import json
import math
import os
import re
import secrets
import shutil
import subprocess as sp
import sys
import tempfile
import time
import wave
from functools import lru_cache
from pathlib import Path


@lru_cache(maxsize=1)
def ffmpeg():
    import imageio_ffmpeg

    binary = Path(imageio_ffmpeg.get_ffmpeg_exe()).resolve(strict=True)
    if not binary.is_relative_to(Path(sys.prefix).resolve()):
        raise ValueError("找不到当前通用模式自带的 FFmpeg")
    return str(binary)


ROOT = Path(__file__).resolve().parents[1]
RATE = 48000
ASK = "这个方向可以吗？"


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(path):
    with Path(path).open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def load(path):
    return json.loads(path.read_bytes())


def save(path, data):
    body = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write((body + "\n").encode("utf-8"))
    os.replace(f.name, path)


def run_ff(*args, cwd=None, capture=False):
    return sp.run(
        [
            ffmpeg(),
            "-hide_banner",
            "-loglevel",
            "error",
            "-nostdin",
            "-n",
            "-xerror",
            *map(str, args),
        ],
        cwd=cwd,
        check=True,
        stdout=sp.PIPE if capture else None,
    ).stdout


def media(path):
    import av

    with av.open(str(path), options={"protocol_whitelist": "file"}) as src:
        require(src.streams.video and src.streams.audio, "请提供带原声的视频")
        v, a = src.streams.video[0], src.streams.audio[0]
        require(not (int(v.disposition) & 0x400), "首轨是封面图，请选择原始视频")
        if v.codec_context.name in ("hevc", "h264", "av1", "vp9", "prores"):
            require(
                v.codec_context.color_trc not in (16, 18)
                and v.codec_context.colorspace not in (9, 10),
                "检测到 HDR 或广色域，请先单独转换和对照 SDR 副本，保留原件",
            )
        dur = (
            float(v.duration * v.time_base)
            if v.duration
            else float(src.duration or 0) / av.time_base
        )
        require(math.isfinite(dur) and dur > 0.1, "视频时长无效")
        start = float((v.start_time or 0) * v.time_base)
        delay = float((a.start_time or 0) * a.time_base) - start
        rate = float(v.average_rate or 30)
        fps = min((24, 25, 30, 48, 50, 60), key=lambda x: abs(x - rate))
        return dict(
            seconds=dur,
            fps=fps,
            offset=delay,
            width=v.width,
            height=v.height,
            video=v.codec_context.name,
            audio=a.codec_context.name,
            frames=v.frames,
            audio_seconds=float(a.duration * a.time_base) if a.duration else None,
        )


def extract(path, meta, folder):
    size = round(meta["seconds"] * meta["fps"]) / meta["fps"]
    delay = meta["offset"]
    filters = (
        f"asetpts=PTS-STARTPTS+({delay:.9f})/TB,aresample={RATE}:async=1:first_pts=0,"
        f"apad,atrim=end_sample={round(size * RATE)}"
    )
    run_ff(
        "-protocol_whitelist",
        "file",
        "-i",
        path,
        "-map",
        "0:a:0",
        "-af",
        filters,
        "-ac",
        2,
        "-ar",
        RATE,
        "-c:a",
        "pcm_s16le",
        "-map_metadata",
        -1,
        folder / "voice.wav",
    )
    run_ff(
        "-protocol_whitelist",
        "file",
        "-i",
        path,
        "-map",
        "0:v:0",
        "-vf",
        f"fps=3/{size:.6f},scale=300:500:force_original_aspect_ratio=decrease,tile=3x1",
        "-frames:v",
        1,
        "-q:v",
        3,
        folder / "source.jpg",
    )


def silences(wav):
    """10 ms RMS on the same aligned PCM used for the edit. Only propose long gaps."""
    import numpy as np

    step = RATE // 100
    all_levels = []
    with wave.open(str(wav), "rb") as f:
        while chunk := f.readframes(30 * RATE):
            data = np.frombuffer(chunk, dtype="<i2").astype(np.float32) / 32768
            data = data[: data.size // (step * 2) * (step * 2)]
            if data.size:
                all_levels.append(
                    10 * np.log10(1e-12 + (data.reshape(-1, step * 2) ** 2).mean(axis=1))
                )
    levels = np.concatenate(all_levels)
    require(levels.max() > -60, "没有检测到可用原声")
    threshold = float(np.clip(np.percentile(levels, 90) - 24, -56, -38))
    edges = np.flatnonzero(np.diff(np.r_[False, levels < threshold, False]))
    return [[int(a) / 100, int(b) / 100] for a, b in edges.reshape(-1, 2) if b - a >= 20]


def transcribe(base, wav, language, gaps):
    from faster_whisper import WhisperModel

    engine = WhisperModel(
        str(base / "whisper"),
        device="cpu",
        compute_type="int8",
        cpu_threads=max(1, min(6, os.cpu_count() or 2)),
        local_files_only=True,
    )
    # Feed normalized 16 kHz PCM directly, with the same channel downmix on every OS.
    import numpy as np

    pcm = run_ff("-i", wav, "-ac", 1, "-ar", 16000, "-f", "f32le", "pipe:1", capture=True)
    audio = np.frombuffer(pcm, dtype="<f4")
    # A repeated take after a long pause can be suppressed by a single Whisper decode.
    # Partition only inside actual silence, then restore times to the uncut recording.
    spans, cursor = [], 0.0
    for a, b in gaps:
        if b - a >= 1.25 or (a - cursor >= 18 and b - a >= 0.5):
            if a - cursor > 0.02:
                spans.append((cursor, a + 0.23))
            cursor = b - 0.23
    if len(audio) / 16000 - cursor > 0.25 or not spans:
        spans.append((cursor, len(audio) / 16000))
    words, speech = [], []
    lang = None if language == "auto" else language
    for lo, hi in spans:
        samples = audio[round(lo * 16000) : round(hi * 16000)]
        segments, report = engine.transcribe(
            samples,
            word_timestamps=True,
            beam_size=5,
            language=lang,
            initial_prompt="以下为简体中文口播，请保留原话与标点。" if lang == "zh" else None,
            condition_on_previous_text=False,
            vad_filter=False,
        )
        lang = lang or report.language
        for seg in segments:
            if not seg.text.strip():
                continue
            speech.append(f"[{lo + seg.start:.2f}–{lo + seg.end:.2f}] {seg.text.strip()}")
            words.extend(
                [[round(lo + w.start, 3), round(lo + w.end, 3), w.word] for w in seg.words or []]
                or [[round(lo + seg.start, 3), round(lo + seg.end, 3), seg.text]]
            )
    require(words, "未识别到对白，请核对语言和原声")
    return dict(language=lang, words=words), "\n".join(speech) + "\n"


def proposed_keep(seconds, gaps, fps):
    last = round(seconds * fps)
    start, spans = 0, []
    for lo, hi in gaps:
        if hi - lo < 1.25:
            continue
        left = 0 if lo <= 0.02 else round((lo + 0.36) * fps)
        right = last if hi > seconds - 0.05 else round((hi - 0.28) * fps)
        if right <= left:
            continue
        if left > start:
            spans.append([start / fps, left / fps])
        start = min(right, last)
    if last > start:
        spans.append([start / fps, last / fps])
    return [[round(a, 5), round(b, 5)] for a, b in spans] or [[0, last / fps]]


def analyze(base, p, d):
    if (p / "analysis.json").is_file():
        return
    with tempfile.TemporaryDirectory(dir=p) as tmp:
        folder = Path(tmp)
        extract(d["source"], d["meta"], folder)
        gaps = silences(folder / "voice.wav")
        asr, speech = transcribe(base, folder / "voice.wav", d["language"], gaps)
        (folder / "speech.txt").write_text(speech, encoding="utf-8")
        for name in ("voice.wav", "source.jpg", "speech.txt"):
            item = p / name
            if item.exists():
                require(
                    digest(item) == digest(folder / name), "中断后文件有变化，保留工程，请重新导入"
                )
            else:
                (folder / name).rename(item)
        save(
            p / "analysis.json",
            dict(**asr, gaps=gaps, audio=digest(p / "voice.wav"), speech=digest(p / "speech.txt")),
        )


def start(base, args):
    source = args.target.expanduser().resolve(strict=True)
    w = Path(args.workspace or Path.cwd()).resolve(strict=True)
    require(
        w.is_dir() and not w.is_relative_to(ROOT) and not w.is_relative_to(base.parent),
        "请指定仓库和安装目录以外的工作区",
    )
    require(
        source.suffix.lower() in (".mov", ".mp4", ".m4v", ".mkv", ".webm", ".avi", ".mts"),
        "请指定本地原始视频",
    )
    meta = media(source)
    key = time.strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(4)
    p = w / "work/takeform-portable" / key
    require(p.resolve() == p, "工作目录不能跳转到其他路径")
    p.mkdir(parents=True, mode=0o700)
    d = dict(
        schema=1,
        id=key,
        source=str(source),
        source_sha=digest(source),
        workspace=str(w),
        meta=meta,
        language=args.language,
    )
    save(p / "episode.json", d)
    print(f"当前工程 {p}", file=sys.stderr, flush=True)
    analyze(base, p, d)
    return p, d


def read_project(base, args):
    p = args.target.expanduser().resolve(strict=True)
    if p.is_file():
        require(args.command == "go", "新片请用 go 导入")
        return start(base, args)
    d = load(p / "episode.json")
    require(
        d.get("schema") == 1
        and p.name == d["id"]
        and p == Path(d["workspace"]) / "work/takeform-portable" / p.name,
        "工程位置或格式错误",
    )
    require(digest(d["source"]) == d["source_sha"], "原片已变化，保留旧工程，请重新导入")
    if args.command == "go":
        analyze(base, p, d)
    analysis = load(p / "analysis.json")
    require(
        digest(p / "voice.wav") == analysis["audio"]
        and digest(p / "speech.txt") == analysis["speech"],
        "原声分析或逐字稿已变化，请复核工程",
    )
    return p, d


def ticket(p, d, proposal):
    payload = [
        d["id"],
        d["source_sha"],
        digest(p / "episode.json"),
        digest(p / "analysis.json"),
        proposal["nonce"],
        proposal["vision"],
    ]
    return hashlib.sha256(json.dumps(payload).encode()).hexdigest()[:16]


def direction(p, d, args):
    path = p / "direction.json"
    if args.command == "pitch":
        vision = args.vision.strip().removesuffix(ASK).strip()
        require(vision, "请写明这条片子的立场和整体讲法")
        item = dict(vision=vision, nonce=secrets.token_hex(12))
        item["token"] = ticket(p, d, item)
        save(path, item)
    if not path.exists():
        require(args.command == "go", "请先听原声和提交构想")
        return dict(stage="listen")
    item = load(path)
    code = ticket(p, d, item)
    require(code == item["token"], "本期构想或分析已变化，请重新提案")
    if args.command == "confirm":
        require(not item.get("confirmed") and code == args.token, "请核对最新待确认提案")
        item["confirmed"] = code
        save(path, item)
    if item.get("confirmed") != code:
        require(args.command in ("go", "pitch"), "等待本人确认最新构想后再开剪")
        return dict(stage="await_confirmation", token=code, message=item["vision"] + "\n\n" + ASK)
    edit = p / f"edit-{code}.json"
    if not edit.exists():
        data = load(p / "analysis.json")
        m = d["meta"]
        save(
            edit,
            dict(
                keep=proposed_keep(m["seconds"], data["gaps"], m["fps"]),
                words=data["words"],
                captions=True,
                caption_y=0.765,
            ),
        )
    return dict(stage="direct", token=code, edit=edit, vision=item["vision"])


def timeline(edit, meta):
    fps = meta["fps"]
    end = round(meta["seconds"] * fps)
    cuts = []
    for start, stop in edit["keep"]:
        a, b = round(start * fps), round(stop * fps)
        require(
            0 <= a < b <= end and (not cuts or cuts[-1][1] <= a),
            "keep 按原片秒从前到后排列，不能重叠或越界",
        )
        if cuts and cuts[-1][1] == a:
            cuts[-1][1] = b
        else:
            cuts.append([a, b])
    require(cuts, "请至少保留一段原话")
    return cuts


def mapped_words(cuts, words, fps):
    output = []
    cursor = 0
    for start, stop in cuts:
        for left, right, word in words:
            require(0 <= left <= right and isinstance(word, str), "请核实词级时间和文字")
            if start <= (left + right) * fps / 2 < stop and word.strip():
                x = (cursor + max(0, left * fps - start)) / fps
                y = (cursor + min(stop - start, right * fps - start)) / fps
                output.append((x, y, word.replace("\n", " ").replace("\r", " ")))
        cursor += stop - start
    require(output, "保留范围内没有对白，请核实剪口")
    return output


def captions(words, end, width, height):
    """Phrase breaks use real pauses, punctuation and the available frame width."""
    units = 26 if height >= width else 54

    def size(text):
        return sum(1 if c.isascii() else 2 for c in text)

    cues = []
    line, first, last = "", 0, 0
    for a, b, word in words:
        if line and (
            a - last > 0.48
            or size(line + word) > units
            or b - first > 4.2
            or re.search(r"[。！？!?；.]$", line)
            or (
                re.search(r"[,，、]$", line)
                and (a - last >= 0.15 or size(line) >= min(12, units * 0.48))
            )
        ):
            cues.append([first, min(a, last + 0.12), line.strip()])
            line = ""
        if not line:
            first = a
        line += word
        last = b
    if line:
        cues.append([first, min(end, max(last + 0.18, first + 0.12)), line.strip()])
    result = [[round(a, 3), round(b, 3), t] for a, b, t in cues if b - a >= 0.001 and t]
    require(result, "字幕为空，先核对逐字稿")
    return result


def timestamp(seconds):
    h, r = divmod(round(seconds * 1000), 3600000)
    m, r = divmod(r, 60000)
    s, n = divmod(r, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{n:03d}"


def srt(cues):
    return (
        "\n\n".join(
            f"{i}\n{timestamp(a)} --> {timestamp(b)}\n{text}"
            for i, (a, b, text) in enumerate(cues, 1)
        )
        + "\n"
    )


def mix(wav, output, cuts, fps):
    """Exact frame-to-sample mapping plus 5 ms declick fades at interior joins."""
    import numpy as np

    issues = []
    per = RATE // fps
    elapsed = 0
    with wave.open(str(wav), "rb") as src, wave.open(str(output), "wb") as dest:
        require(src.getparams()[:3] == (2, 2, RATE), "请核对工程中的原声格式")
        dest.setparams((2, 2, RATE, 0, "NONE", ""))
        for a, b in cuts:
            src.setpos(a * per)
            left = (b - a) * per
            while left > 0:
                n = min(left, RATE * 15)
                block = np.frombuffer(src.readframes(n), "<i2").reshape(-1, 2).astype("f")
                require(len(block) == n, "原始音轨长度不足")
                edges = []
                if left == (b - a) * per and a > 0:
                    edges.append((a, block, "in"))
                if n == left and b * per < src.getnframes():
                    edges.append((b, block[::-1], "out"))
                for frame, samples, side in edges:
                    db = 10 * math.log10(1e-12 + float(((samples[:384] / 32768) ** 2).mean()))
                    if db > -32:
                        issues.append(
                            dict(
                                src=frame / fps,
                                side=side,
                                db=round(db, 1),
                                at=(elapsed + (n if side == "out" else 0)) / RATE,
                            )
                        )
                    samples[:240] *= np.linspace(0, 1, 240)[:, None]
                dest.writeframesraw(np.rint(block).astype("<i2").tobytes())
                left -= n
                elapsed += n
    return issues


def size_for(path):
    from PIL import Image

    png = run_ff(
        "-protocol_whitelist",
        "file",
        "-i",
        path,
        "-map",
        "0:v:0",
        "-frames:v",
        1,
        "-c:v",
        "png",
        "-f",
        "image2pipe",
        "pipe:1",
        capture=True,
    )
    with Image.open(io.BytesIO(png)) as im:
        w, h = im.size
    factor = min(1, 1920 / max(w, h))
    return 2 * round(w * factor / 2), 2 * round(h * factor / 2)


def overlays(folder, fontpath, w, h, cues, duration, fps):
    """Render only changes in the caption strip. All concat filenames are generated locally."""
    from PIL import Image, ImageDraw, ImageFont

    fs = max(14, round(min(0.051 * w, 0.062 * h)))
    strip = fs * 3

    @lru_cache(32)
    def face(sz):
        font = ImageFont.truetype(str(fontpath), sz)
        if hasattr(font, "set_variation_by_axes"):
            font.set_variation_by_axes([665])
        return font

    def picture(file, text):
        im = Image.new("RGBA", (w, strip))
        if text:
            pen = ImageDraw.Draw(im)
            for sz in range(fs, max(8, fs // 2) - 1, -1):
                font = face(sz)
                stroke = max(1, round(sz * 0.061))
                if pen.textlength(text, font=font) + 2 * stroke < w * 0.84:
                    break
            else:
                raise ValueError("单条字幕过宽，请拆分这句逐字稿")
            # Center actual ink, including stroke, across Latin and CJK fonts.
            l, t, r, b = pen.textbbox((0, 0), text, font=font, stroke_width=stroke)
            xy = ((w - l - r) // 2, (strip - t - b) // 2)
            pen.text(
                (xy[0], xy[1] + max(1, sz // 17)),
                text,
                font=font,
                fill=(0, 0, 0, 160),
                stroke_width=stroke + 1,
                stroke_fill=(0, 0, 0, 120),
            )
            pen.text(
                xy,
                text,
                font=font,
                fill="white",
                stroke_width=stroke,
                stroke_fill=(12, 15, 18, 230),
            )
        im.save(folder / file)

    picture("empty.png", "")
    events = {0: "empty.png"}
    for i, (a, b, text) in enumerate(cues):
        start, end = round(a * fps), round(b * fps)
        if end <= start:
            end = start + 1
        file = f"title{i:06}.png"
        picture(file, text)
        events[start] = file
        events[end] = "empty.png"
    total = round(duration * fps)
    events[total] = "empty.png"
    entries = ["ffconcat version 1.0"]
    times = sorted(events)
    for a, b in zip(times, times[1:]):
        entries.extend(
            [f"file {events[a]}", f"option framerate {fps}", f"duration {(b - a) / fps:.9f}"]
        )
    entries.extend(["file empty.png", f"option framerate {fps}"])
    (folder / "captions.ffconcat").write_text("\n".join(entries) + "\n", encoding="ascii")


def encode(base, tmp, video, edit, cuts, cues, fps, frames, size, dest):
    w, h = size
    show = edit["captions"]
    require(type(show) == bool and 0.15 <= edit["caption_y"] <= 0.88, "请核实字幕开关和位置")
    args = ["-protocol_whitelist", "file", "-i", video, "-i", "cut.wav"]
    spans = "+".join(f"between(n,{a},{b - 1})" for a, b in cuts)
    graph = (
        f"[0:v:0]setpts=PTS-STARTPTS,fps={fps},tpad=stop_mode=clone:stop_duration=0.12,"
        f"select='{spans}',setpts=N/({fps}*TB),scale={w}:{h}:flags=lanczos,setsar=1"
    )
    if show:
        font = base / "fonts/noto.ttf"
        overlays(tmp, font, w, h, cues, frames / fps, fps)
        args.extend(
            ["-protocol_whitelist", "file", "-f", "concat", "-safe", "0", "-i", "captions.ffconcat"]
        )
        graph += (
            f"[main];[main][2:v]overlay=x=0:y=main_h*{edit['caption_y']:.5f}-overlay_h/2"
            ":eof_action=pass:format=auto"
        )
    # The loudness filter works in blocks. Bound the post-resample PCM to the exact
    # number of samples in the video timeline, including fractional tenths of a second.
    samples = frames * (RATE // fps)
    (tmp / "filter.txt").write_text(graph + ",format=yuv420p[video]", encoding="ascii")
    run_ff(
        *args,
        "-/filter_complex",
        "filter.txt",
        "-map",
        "[video]",
        "-map",
        "1:a",
        "-map_metadata",
        -1,
        "-map_chapters",
        -1,
        "-c:v",
        "libx264",
        "-preset",
        "fast",
        "-crf",
        18,
        "-af",
        f"loudnorm=I=-16:TP=-1.5:LRA=11,aresample={RATE},"
        f"apad=whole_len={samples},atrim=end_sample={samples},asetpts=N/SR/TB",
        "-ar",
        RATE,
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-movflags",
        "+faststart",
        dest,
        cwd=tmp,
    )


def verify(movie, frames, fps):
    report = media(movie)
    duration = frames / fps
    require(
        report["video"] == "h264" and report["audio"] == "aac" and report["frames"] == frames,
        "输出编码或视频帧数不符",
    )
    require(
        abs(report["seconds"] - duration) < 0.04
        and abs(report["offset"]) < 0.05
        and report["audio_seconds"]
        and abs(report["audio_seconds"] - duration) < 0.023,
        f"输出声画长度不符。目标 {duration:.4f}s，视频 {report['seconds']:.4f}s，"
        f"音频 {report['audio_seconds']}s，起点差 {report['offset']:.4f}s",
    )
    run_ff("-i", movie, "-map", "0:v:0", "-map", "0:a:0", "-f", "null", "-")
    return report


def render(base, p, d, edit):
    fps = d["meta"]["fps"]
    cuts = timeline(edit, d["meta"])
    frames = sum(b - a for a, b in cuts)
    with tempfile.TemporaryDirectory(dir=p) as td:
        tmp = Path(td)
        alerts = mix(p / "voice.wav", tmp / "cut.wav", cuts, fps)
        if alerts:
            return dict(stage="fix_cuts", alerts=alerts, next="按 src 秒复听原声，在安静处重新选点")
        size = size_for(d["source"])
        cues = captions(mapped_words(cuts, edit["words"], fps), frames / fps, *size)
        folder = p / ("review-" + secrets.token_hex(5))
        folder.mkdir()
        film = folder / "film.mp4"
        (folder / "captions.srt").write_text(srt(cues), encoding="utf-8-sig")
        encode(base, tmp, d["source"], edit, cuts, cues, fps, frames, size, film)
        report = verify(film, frames, fps)
        save(
            folder / "qc.json",
            dict(**report, cuts=cuts, subtitles=len(cues), cut_alerts=alerts, decoded=True),
        )
        return dict(
            stage="review",
            build=folder.name,
            hashes={n: digest(folder / n) for n in ("film.mp4", "captions.srt", "qc.json")},
        )


def review(base, p, d, state, args):
    edit = state["edit"]
    stamp = digest(edit)
    record = p / f"latest-{state['token']}.json"
    data = load(record) if record.is_file() else None
    engine = digest(Path(__file__))
    refresh = (
        args.command == "render"
        and data
        and data["stage"] == "review"
        and data.get("engine") != engine
    )
    if not data or data["plan"] != stamp or refresh:
        if args.command == "render":
            made = render(base, p, d, load(edit))
            if made["stage"] == "fix_cuts":
                return made
            require(
                digest(edit) == stamp and digest(d["source"]) == d["source_sha"],
                "渲染期间原件或计划变化，保留已有候选，请复核",
            )
            data = dict(**made, plan=stamp, engine=engine)
            save(record, data)
        else:
            require(args.command != "finish", "请先对当前剪辑计划执行 render 并复核")
            return {}
    require(re.fullmatch("review-[0-9a-f]{10}", data["build"]), "候选编号不符")
    folder = p / data["build"]
    names = ("film.mp4", "captions.srt", "qc.json")

    def intact(where):
        return all(
            (where / n).resolve() == where / n and digest(where / n) == data["hashes"][n]
            for n in names
        )

    require(intact(folder), "候选文件已变化，请核实")
    target = Path(d["workspace"]) / "outputs" / ("Takeform-" + d["id"]) / data["build"]
    if args.command == "finish":
        require(
            args.revision == data["build"] and args.note.strip() and data["stage"] == "review",
            "请先复核当前版本，按实写明检查范围和限制",
        )
        require(target.resolve() == target, "交付目录被重定向")
        target.mkdir(parents=True, exist_ok=False)
        for name in names:
            shutil.copyfile(folder / name, target / name)
        require(intact(target), "导出文件校验失败")
        data.update(stage="delivered", review_note=args.note.strip())
        save(record, data)
    if data["stage"] == "delivered":
        require(intact(target), "已交付文件有变化，请核实")
        folder = target
    return dict(
        stage=data["stage"],
        revision=data["build"],
        qc=load(folder / "qc.json"),
        files={name: folder / name for name in names},
    )


def dispatch(base, argv):
    if argv == ["self-test"]:
        from portable_smoke import test

        return test(base)
    if argv and argv[0] == "ffmpeg":
        raise SystemExit(sp.call([ffmpeg(), *argv[1:]]))
    parser = argparse.ArgumentParser(description="Takeform 学员版本 · 通用模式")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("go", "pitch", "confirm", "render", "finish"):
        cmd = commands.add_parser(name)
        cmd.add_argument("target", type=Path)
        if name == "go":
            cmd.add_argument("--workspace", type=Path)
            cmd.add_argument("--language", default="zh")
        if name == "pitch":
            cmd.add_argument("vision")
        if name == "confirm":
            cmd.add_argument("token")
        if name == "finish":
            cmd.add_argument("revision")
            cmd.add_argument("note")
    args = parser.parse_args(argv)
    p, d = read_project(base, args)
    result = direction(p, d, args)
    if result["stage"] == "direct":
        result.update(review(base, p, d, result, args))
    return dict(
        mode="portable",
        project=p,
        seconds=d["meta"]["seconds"],
        audio=p / "voice.wav",
        source_view=p / "source.jpg",
        speech=p / "speech.txt",
        analysis=p / "analysis.json",
        **result,
    )
