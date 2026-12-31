"""Episode boundaries, media catalog and frame-accurate editorial decisions."""

import re, time, uuid, math
from urllib.parse import parse_qsl, urlsplit
from pathlib import Path
from .runtime import (
    ROOT,
    BASE,
    clock,
    code_id,
    digest,
    ff,
    info,
    load,
    model,
    run,
    save,
    write,
)

from .narrative import trace_story
from . import captions


def checked(root):
    p = Path(root).resolve(strict=True)
    d = load(p / "episode.json")
    if (
        d.get("schema") != 1
        or (Path(d["workspace"]) / "work/takeform" / d["id"]).resolve() != p
        or p.name != d["id"]
    ):
        raise ValueError("工程身份或位置不匹配")
    return p, d


def source(f, credit="用户提供", url="", rights="本期使用"):
    return dict(**info(f), credit=credit, url=url, rights=rights)


def workspace():
    """Keep even the very first edit outside the checkout and runtime."""
    cwd = Path.cwd().resolve()
    if cwd.is_relative_to(ROOT) or cwd.is_relative_to(BASE):
        return Path.home() / "Movies" / "Takeform-Student"
    return cwd


def new(workspace, video, assets=(), fps=None):
    w = Path(workspace).expanduser().resolve()
    if w.is_relative_to(ROOT) or w.is_relative_to(BASE):
        raise ValueError("请在本期工作目录开片，不能写进产品仓库或安装目录")
    host = source(video)
    if not host["audio"] or host["kind"] != "video":
        raise ValueError("需要带原声的口播视频")
    # Choose a delivery cadence with respect for the original timebase.
    from fractions import Fraction

    if not fps:
        fps = (
            60
            if abs(float(Fraction(host["rate"])) - 60) < 0.6
            or abs(float(Fraction(host["rate"])) - 30) < 0.3
            else 48 if abs(float(Fraction(host["rate"])) - 24) < 0.4 else 50
        )
    validate_rate(fps)
    key = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:9]
    cat = {"host": host}
    for j, f in enumerate(assets, 1):
        cat["a" + str(j)] = source(f)
    p = w / "work/takeform" / key
    if p.resolve() != p:
        raise ValueError("本期工作目录不能借符号链接跳转")
    p.mkdir(parents=True, mode=0o700)
    for x in ("media", "analysis", "scenes", "builds"):
        (p / x).mkdir()
    save(
        p / "episode.json",
        dict(
            schema=1,
            id=key,
            workspace=str(w),
            created_with=code_id(),
        ),
    )
    save(p / "sources.json", cat)
    plan = dict(
        fps=fps,
        brief={},
        direction={"turns": []},
        cuts=[dict(src="host", start=0, stop=math.floor(host["duration"] * fps) / fps)],
        scenes=[],
        captions=[],
        music=[],
        effects=[],
        silence=[],
        accent="ff5839",
    )
    save(p / "edit.json", plan)
    return p


def public_credit(credit, url, rights):
    if not all(v.strip() for v in (credit, rights)):
        raise ValueError("请填写真实来源及使用范围")
    if not url:
        return
    link = urlsplit(url)
    if (
        link.scheme not in ("http", "https")
        or not link.hostname
        or link.username is not None
        or any(
            re.search(
                r"token|signature|credential|secret|password|api[_-]?key", k, re.I
            )
            for k, _ in parse_qsl(link.query)
        )
    ):
        raise ValueError("仅登记不带凭据的公开来源页")


def add(p, key, f, credit, url, rights):
    p, _ = checked(p)
    if not re.fullmatch(r"[a-zA-Z][\w-]{0,63}", key):
        raise ValueError("素材编号只使用字母、数字、_ 和 -")
    c = load(p / "sources.json")
    if key in c:
        raise ValueError("素材编号重复，请为替换版本取新名")
    public_credit(credit, url, rights)
    c[key] = source(f, credit, url, rights)
    save(p / "sources.json", c)
    return key


def validate_rate(f):
    if f not in (24, 25, 30, 48, 50, 60) or type(f) != int:
        raise ValueError("fps 支持 24/25/30/48/50/60")


def validate_voice_gain(points, seconds):
    """Local-second gain moves ride the source, never alter its clock."""
    if points == []:
        return
    if not isinstance(points, list) or len(points) < 2:
        raise ValueError("voice_gain 至少要有两个节点")
    last = -1
    for pair in points:
        if (
            not isinstance(pair, list)
            or len(pair) != 2
            or not all(type(v) in (float, int) and math.isfinite(v) for v in pair)
        ):
            raise ValueError("voice_gain 节点为时间与分贝数值")
        sec, db = pair
        if sec <= last or sec < 0 or sec > seconds + 0.0001 or not -96 <= db <= 24:
            raise ValueError(
                "voice_gain 时间需在片段内递增，增益需在 -96 到 +24 dB 之间"
            )
        last = sec
    if points[0][0] != 0 or abs(last - seconds) > 0.0001:
        raise ValueError("voice_gain 从片段 0 秒写到取整后的末尾")


def timeline(plan, cat):
    fps = plan["fps"]
    validate_rate(fps)
    n = 0
    seq = []
    for cut in plan["cuts"]:
        k = cut["src"]
        src = cat[k]
        if src["kind"] != "video" or not src["audio"]:
            raise ValueError(f"{k} 不能作为带声主轨，请用图层")
        if cut.get("fit", "fill") != "fill":
            raise ValueError("主轨请满幅铺底。横片作前景图层，背景另行满幅构图")
        a, b = cut["start"], cut["stop"]
        duration = round((b - a) * fps)
        if a < 0 or b > src["duration"] + 0.002 or duration < 1:
            raise ValueError(f"{k} 剪点无效 {a}–{b}")
        for name in ("fade_in", "fade_out"):
            t = cut.get(name, 0)
            if type(t) not in (int, float) or not math.isfinite(t) or t < 0:
                raise ValueError(f"{name} 请用非负秒数")
        if "dialogue" in cut and type(cut["dialogue"]) is not bool:
            raise ValueError("dialogue 请写 true 或 false")
        validate_voice_gain(cut.get("voice_gain", []), duration / fps)
        seq.append(
            {
                **cut,
                "at": n / fps,
                "end": (n + duration) / fps,
                "frame": n,
                "frames": duration,
            }
        )
        n += duration
    if not seq:
        raise ValueError("没有有效主轨")
    return seq, n


def clip_captions(p, plan, cat):
    # Map each word through the EDL, including reordered sections. A partial word is a review finding.
    seq, _ = timeline(plan, cat)
    cues = []
    risks = []
    transcripts = {}
    for cut in seq:
        k = cut["src"]
        f = p / "analysis" / k / "asr.json"
        if not f.exists():
            continue
        a, b = cut["start"], cut["stop"]
        if k not in transcripts:
            transcripts[k] = load(f).get("segments")
            if not isinstance(transcripts[k], list):
                raise ValueError(f"{k} 转写缺少分段，请重新分析原声")
        for s in transcripts[k]:
            words = s.get("words") or [
                dict(start=s["start"], end=s["end"], word=s["text"])
            ]
            chunk = []

            def flush():
                if not chunk:
                    return
                start = max(a, chunk[0]["start"]) - a + cut["at"]
                end = min(b, chunk[-1]["end"]) - a + cut["at"]
                text = "".join(x["word"] for x in chunk).strip()
                if text and min(end, cut["end"]) - start >= 0.035:
                    # A 48/60 fps boundary can fall between milliseconds.
                    cues.append(
                        [
                            max(cut["at"], round(start, 3)),
                            min(cut["end"], round(end, 3)),
                            text,
                        ]
                    )
                chunk.clear()

            for word in words:
                u, v = word["start"], word["end"]
                if v <= a or u >= b:
                    continue
                if u + 0.018 < a < v - 0.018 or u + 0.018 < b < v - 0.018:
                    risks.append([k, u, v, word["word"]])
                if chunk and (
                    u - chunk[-1]["end"] > 0.42
                    or len("".join(x["word"] for x in chunk)) + len(word["word"]) > 14
                ):
                    flush()
                chunk.append(word)
                if (
                    word["word"]
                    .rstrip()
                    .endswith(("。", "？", "！", "，", ",", ".", "?", "!"))
                ):
                    flush()
            flush()
    return cues, risks


def analyze(p, k="host", lang="zh", prompt=None):
    p, _ = checked(p)
    src = load(p / "sources.json")[k]
    d = p / "analysis" / k
    d.mkdir(exist_ok=True)
    if not src["audio"] or digest(src["path"]) != src["sha256"]:
        raise ValueError("声源缺失或原件已改变")
    wav = d / "raw.wav"
    if not wav.exists():
        tmp = d / ("capture-" + uuid.uuid4().hex + ".wav")
        run(
            *ff(
                "-i",
                src["path"],
                "-map",
                "0:a:0",
                "-ac",
                "1",
                "-ar",
                "16000",
                "-c:a",
                "pcm_s16le",
                tmp,
            )
        )
        tmp.rename(wav)
    import numpy as np
    from scipy.io import wavfile

    sr, samples = wavfile.read(wav)
    s = np.asarray(samples, dtype=np.float32) / 32768
    if not len(s) or np.max(abs(s)) < 0.001:
        raise ValueError("原声为空，请检查音轨")
    hop = sr // 100
    db = 20 * np.log10(
        1e-7 + np.mean(s[: len(s) // hop * hop].reshape(-1, hop) ** 2, 1) ** 0.5
    )
    threshold = float(np.clip(np.percentile(db, 90) - 23, -58, -36))
    transitions = np.flatnonzero(np.diff(np.r_[False, db < threshold, False]))

    def on_picture(i):
        return min(src["duration"], max(0, round(float(i) / 100 + src["start"], 6)))

    save(
        d / "breaths.json",
        dict(
            db=round(threshold, 1),
            intervals=[
                [on_picture(i), on_picture(j)]
                for i, j in transitions.reshape(-1, 2)
                if on_picture(j) - on_picture(i) >= 0.059999
            ],
        ),
    )
    if not (d / "asr.json").exists():
        import os
        language = None if lang == "auto" else lang
        cue = prompt or ("以下为简体中文口播，请保留原话与标点。" if lang == "zh" else None)
        if os.name == "nt":
            from .desktop import transcribe
            out = transcribe(s, model(), language, cue, transitions.reshape(-1, 2))
        else:
            import mlx_whisper
            out = mlx_whisper.transcribe(
                str(wav), path_or_hf_repo=str(model()), language=language,
                word_timestamps=True, condition_on_previous_text=False,
                initial_prompt=cue, verbose=None,
            )
        if not out["segments"]:
            raise ValueError("未识别到语音。请复听原声并检查语言")
        for u in out["segments"]:
            for x in [u, *u.get("words", [])]:
                for field in ("start", "end"):
                    x[field] = round(max(0, x[field] + src["start"]), 4)
        save(d / "asr.json", out)
    segs = load(d / "asr.json")["segments"]
    write(
        d / "listen.txt",
        "\n".join(
            f"{clock(u['start'])} - {clock(u['end'])}  {u['text']}" for u in segs
        ),
    )
    if k == "host":
        from .reels import source_view

        source_view(src, d)
        from .desk import analyze as sound_report
        sound_report(d, src, db, threshold)
    return remap(p)


def remap(p):
    p, _ = checked(p)
    plan = load(p / "edit.json")
    cat = load(p / "sources.json")
    seq, _ = timeline(plan, cat)
    cues, risks = clip_captions(p, plan, cat)
    save(
        p / "analysis/mapped.json",
        dict(
            sequence=seq,
            captions=cues,
            check_words=risks,
            story=trace_story(plan, cat, seq),
        ),
    )
    return p / "analysis/mapped.json"


def _preview(shots, fps, n):
    """Unstaged intervals show the main track. Never written to the edit or used for delivery."""
    result = []
    at = 0
    for s in shots:
        if round(s["at"] * fps) > at:
            result.append(dict(at=at / fps, end=s["at"], base="film"))
        result.append(s)
        at = round(s["end"] * fps)
    if at < n:
        result.append(dict(at=at / fps, end=n / fps, base="film"))
    return result


def validate(p, *, preview=False, measure=False):
    p, meta = checked(p)
    plan, cat = load(p / "edit.json"), load(p / "sources.json")
    seq, n = timeline(plan, cat)
    trace_story(plan, cat, seq)
    fps = plan["fps"]
    total = n / fps
    # Layout knows the exact output geometry of an unrendered rig. No file, no
    # side effects, and no synthetic catalog entries on a real render path.
    pending_sets = set()
    if preview and measure:
        for item in plan.get("sets", []):
            key = item["id"]
            if key in cat:
                continue
            width = item.get("width", 1080)
            cat[key] = dict(kind="video", width=width, height=width * 16 // 9,
                            duration=item["frames"] / fps, audio=False,
                            pending_geometry=True, grid=item.get("grid"))
            pending_sets.add(key)
    if not -30 <= plan.get("lufs", -16) <= -12:
        raise ValueError("请核对目标响度")
    if not (p / "analysis/host/asr.json").is_file():
        raise ValueError("请先做原声分析")
    # Description is for the audience, not a production form. Derive chapter
    # labels in memory; leave the authored timeline and its signature untouched.
    brief = plan.get("brief", {})
    if isinstance(brief, str):
        brief = {"thesis": brief}
    if not isinstance(brief, dict):
        raise ValueError("brief 可省略，或写一句话或对象")
    plan["brief"] = brief
    for k in ("thesis", "picture", "sound"):
        brief.setdefault(k, "")
    for k in ("music", "effects", "silence"):
        plan.setdefault(k, [])
    plan.setdefault("accent", "ff5839")
    refs = set(c["src"] for c in seq)

    def bounds(start, end):
        if not (
            0 <= start < end <= total + 0.00001
            and round(start * fps) < round(end * fps)
        ):
            raise ValueError(f"时间越界或短于一帧 {start} 到 {end}")

    if preview:
        plan["scenes"] = _preview(plan.get("scenes", []), fps, n)
        plan.setdefault("captions", [])
    elif not plan["scenes"] or not plan["captions"]:
        raise ValueError("需要审过的场景和字幕")
    end = 0
    for cue in plan["captions"]:
        a, b, s = cue[:3]
        bounds(a, b)
        if a < end or not s.strip():
            raise ValueError("字幕重叠或为空")
        end = b
    if plan["captions"]:
        mapped, _ = clip_captions(p, plan, cat)
        captions.check(plan["captions"], mapped, partial=preview,
                       verified=plan.get("caption_verified", []))
    end = 0
    from .blocking import Cast, Track

    for scene in plan["scenes"]:
        a, b = scene["at"], scene["end"]
        bounds(a, b)
        Track(scene)
        actor = Cast(scene)
        if actor.mode != "off" and any(
            cut["src"] != "host" and cut["at"] < b and cut["end"] > a for cut in seq
        ):
            raise ValueError("调度人物需要原声主轨 host")
        if round(a * fps) != round(end * fps):
            raise ValueError("场景必须连续且不重叠")
        end = b
        if not scene.get("beat"):
            scene["beat"] = next(
                (c[2].replace("|", "")[:24] for c in plan["captions"] if a <= c[0] < b),
                clock(a)[3:-4],
            )
        scene.setdefault("why", "")
        if scene.get("transition", "cut") not in (
            "cut",
            "push",
            "pull",
            "pop",
            "drift",
            "shutter",
            "custom",
        ):
            raise ValueError("未知转场")
        if scene.get("transition", "cut") != "cut" and not 0 < round(
            scene.get("duration", 0.18) * fps
        ) <= round(b * fps) - round(a * fps):
            raise ValueError("转场时长无效")
        if scene.get("transition") == "custom" and not scene.get("render"):
            raise ValueError("自定义转场需要指定 render")
        if scene["base"] not in ("host", "stage", "film"):
            raise ValueError("无效场景底层")
        if scene["base"] == "host" and any(
            c["src"] != "host" and c["at"] < b and c["end"] > a for c in seq
        ):
            raise ValueError("人像必须使用原声主轨 host")
        if (
            scene["base"] == "stage"
            and actor.mode == "off"
            and not scene.get("layers")
            and not scene.get("draw")
            and not scene.get("render")
        ):
            raise ValueError("空场景")
        if not isinstance(scene.get("references", []), list):
            raise ValueError("场内 references 请用素材编号列表")
        refs.update(scene.get("references", []))
        for layer in scene.get("layers", []):
            x, y = layer.get("at", a), layer.get("end", b)
            bounds(x, y)
            if x < a or y > b:
                raise ValueError("图层须在场内")
            if sum(k in layer for k in ("src", "text", "speaker", "bar", "svg")) != 1:
                raise ValueError("图层只能有一个主体")
            if "part" in layer and "pins" in layer:
                if not isinstance(layer["pins"], dict) or "clip" in layer:
                    raise ValueError("三维物件 pins 按名称指定网格与局部坐标")
            elif "pins" in layer or "clip" in layer:
                if "src" not in layer or "part" in layer:
                    raise ValueError("定位点与分屏裁剪用于实拍和图片图层")
                if not isinstance(layer.get("pins", {}), dict):
                    raise ValueError("请按名称声明定位点")
                for point in layer.get("pins", {}).values():
                    if len(point) != 2:
                        raise ValueError("定位点用原图归一化 [x,y]")
                if "clip" in layer and len(layer["clip"]) != 4:
                    raise ValueError("分屏裁剪用图层 [左,上,右,下]")
            if "speaker" in layer:
                if any(
                    s["src"] != "host" and s["at"] < y and s["end"] > x for s in seq
                ):
                    raise ValueError("画中画必须来自口播原片")
                if any(
                    layer.get("pose", {}).get(k)
                    for k in (
                        "blur",
                        "vign",
                        "shine",
                        "soft",
                        "m",
                        "c",
                        "bend",
                        "swipe",
                    )
                ):
                    raise ValueError("请保留画中画原色和清晰度")
            if "src" in layer:
                k = layer["src"]
                refs.add(k)
                m = cat[k]
                if "part" in layer:
                    from .props import dimensions
                    rows, cols = dimensions(m.get("poses", {}).get("grid", m.get("grid")))
                    if (type(layer["part"]) is not int or not 0 <= layer["part"] < rows * cols
                            or "offset" in layer or "subject" in layer):
                        raise ValueError("物件图层请用有效 part 和 pose.view 选择姿态")
                    continue
                offset = layer.get("offset", 0)
                if k == "host":
                    raise ValueError("请用 speaker 同步引用口播人物")
                if (
                    m["kind"] == "audio"
                    or offset < 0
                    or (
                        m["kind"] == "video"
                        and offset + y - x > m["duration"] + 0.5 / fps
                    )
                ):
                    raise ValueError("图层素材长度或类型不对 " + k)
                if m["kind"] == "video" and layer.get("motion", "native") not in (
                    "native",
                    "flow",
                ):
                    raise ValueError("未知运动采样")
    for k in ("music", "effects"):
        for s in plan[k]:
            m = cat[s["src"]]
            refs.add(s["src"])
            bounds(s["at"], s["end"])
            if (
                not m["audio"]
                or s.get("offset", 0) < 0
                or s["end"] - s["at"] + s.get("offset", 0) > m["duration"] + 0.02
            ):
                raise ValueError("音轨越界")
            if "gain" in s:
                times = [q[0] for q in s["gain"]]
                if (
                    len(times) < 2
                    or times[0] != 0
                    or abs(times[-1] - (s["end"] - s["at"])) > 0.0001
                    or any(b <= a for a, b in zip(times, times[1:]))
                ):
                    raise ValueError("增益节点请从素材局部 0 严格递增到片段末尾")

    for a, b in plan["silence"]:
        bounds(a, b)
    if round(end * fps) != n:
        raise ValueError("场景未覆盖全部成片")
    for item in plan.get("references", []):
        refs.add(item)
    pending = list(refs)
    while pending:
        for k in cat[pending.pop()].get("derived", []):
            if k not in refs:
                refs.add(k)
                pending.append(k)
    for k in refs:
        if k in pending_sets:
            continue
        m = cat[k]
        public_credit(m["credit"], m["url"], m["rights"])
        if digest(m["path"]) != m["sha256"]:
            raise ValueError("原件已变化 " + k)
        if "poses" in m:
            from .props import verify
            verify(m)
        if m["transfer"] in ("smpte2084", "arib-std-b67") or m["space"] in (
            "bt2020nc",
            "bt2020c",
        ):
            raise ValueError(
                "HDR 或广色域原件先单独做参考对照和色彩管理，避免错误套用 SDR"
            )
    return plan, {k: cat[k] for k in sorted(refs)}, seq, n
