"""Local editing. Audio comes from local project assets."""

import argparse, json, shutil
from pathlib import Path
from .runtime import ROOT, BASE, VERSION, libs, model, load, build_native
from . import project, compass, screening, safe, pitch


def doctor():
    from .bank import inventory as instruments
    from .sets import blender

    for k in ("ffmpeg", "ffprobe"):
        if not shutil.which(k):
            raise ValueError("缺少 " + k)
    import os
    import scipy, cv2  # noqa: F401
    if os.name == "nt":
        import faster_whisper
        from .gpu import renderer
        metadata = dict(renderer=dict(renderer().d.adapter.info),
                        asr="Whisper large-v3-turbo / CTranslate2", metal=False)
        if not shutil.which(blender()):
            raise ValueError("请重跑 takeform.ps1 install，缺少 Blender")
    else:
        import mlx_whisper
        metadata = dict(mlx_model=model().name, metal=True, compiled=libs().name)
        if not all(
            (libs() / i).exists()
            for i in ["surface.dylib", "scene.dylib", "motion.dylib", "safe.dylib", "scan"]
        ):
            raise ValueError("先运行 takeform compile")
    from .stage import Stage, words, W, H, font
    from .editorial import lettering, trim, window
    import subprocess

    tools = {
        k: subprocess.check_output([k, "-version"], text=True)
        .splitlines()[0]
        .split()[2]
        for k in ("ffmpeg", "ffprobe")
    }
    for weight in ("B", "m", "r"):
        face = font(weight, 48)
        if bytes(face.getmask("你")) == bytes(face.getmask("好")):
            raise ValueError("无法绘制中文。请安装中文字体或设置 TAKEFORM_FONT。")
    stage = Stage(0)
    stage.bg()
    words(stage, "试镜", 540, 940, 148, be=4)
    im = stage.finish()
    if im.shape != (H, W, 3) or im.std() < 1:
        raise ValueError("合成器自检失败")
    if os.name == "nt":
        safe.detector()(im)
    path = lettering("影", "sans:730", 210, 540, 700)
    window(stage, path, "f1f1f1")
    if trim(path, .5)[1] is None or (stage.finish() == im).all():
        raise ValueError("字形开窗和轮廓路径自检失败")
    from .typekit import inventory
    return dict(
        engine=VERSION, fonts=list(inventory()), vector="HarfBuzz + Skia",
        editorial="glyph window + path measure",
        instruments=list(instruments(BASE / "runtime/4.1")),
        media=tools,
        model=model().name,
        **metadata,
        blender=bool(shutil.which(blender())),
        edition="Takeform 学员版本",
    )


def main():
    cli = argparse.ArgumentParser(
        prog="takeform", description="Takeform · 本机口播工作室",
        epilog="媒体工具可直接用 takeform ffmpeg 或 takeform ffprobe，后接原生命令参数。"
    )
    cli.add_argument("--version", "-V", action="version", version=VERSION)
    sub = cli.add_subparsers(dest="cmd", required=True)
    sub.add_parser("version", help="显示版本号")
    sub.add_parser("root", help="当前入口实际使用的仓库绝对路径，含 studio 和 skills")
    c = sub.add_parser("layout", help="测量各场运动余量，含不读取真人画面的本期 draw")
    c.add_argument("project", type=Path)
    c = sub.add_parser("sets", help="确认后按计划建造或复用本期三维镜头，供 layout 和 study 使用")
    c.add_argument("project", type=Path)
    c = sub.add_parser("continuity", help="在粗剪或分镜后查原声回跳、真人直切和闪切，列出值得连听的位置")
    c.add_argument("project", type=Path)
    c.add_argument("--details", action="store_true", help="列出全部接点和短镜头")
    c.add_argument("--listen", action="store_true", help="确认后连听剪后主轨，不需要分镜、配乐或渲染")
    c.add_argument("--at", type=float, help="剪后试听中心秒，默认取优先接点")
    c.add_argument("--span", type=float, default=12, help="试听总秒数")
    c = sub.add_parser("cuts", help="核对全部对白剪点、清零告警与两侧换气余量")
    c.add_argument("project", type=Path)
    c = sub.add_parser("attention", help="看片后的视线交接、人物调度与声画强弱线索")
    c.add_argument("build", type=Path)
    c.add_argument("--details", action="store_true")
    c.add_argument("--replay", action="store_true", help="只读重测成片，补看旧版没有的连续镜头线索")
    c = sub.add_parser("motion", help="在实际导出画面中测量局部逐帧位移变化")
    c.add_argument("movie", type=Path)
    c.add_argument("--at", required=True, type=float)
    c.add_argument("--span", type=float, default=3.)
    c.add_argument("--roi", nargs=4, required=True, type=int, metavar=("X0", "Y0", "X1", "Y1"))
    c.add_argument("--against", type=Path, help="相同时间与取景范围的对照版本")
    c = sub.add_parser("reuse", help="检查片内重复画面、配乐复现与跨期交付指纹")
    c.add_argument("project", type=Path)
    c.add_argument("keys", nargs="*", help="待选素材编号，默认核对时间线选用的素材")
    c.add_argument("--history", type=Path, help="另一工作区的指纹清单")
    c.add_argument("--export", type=Path, help="只导出已交付的素材指纹，新文件")
    c = sub.add_parser("plates", help="实拍、照片和三维素材的三点小样及来源")
    c.add_argument("project", type=Path)
    c.add_argument("keys", nargs="+")
    c.add_argument("--at", type=float, help="实拍用段在素材内的起点秒数")
    c.add_argument("--span", type=float, help="查看用段长度，默认至素材结束")
    c.add_argument("--anchor", type=float, help="并列显示竖幅取景，0 左至 1 右")
    sub.add_parser("fonts", help="字体别名、字重轴和本机许可")
    c = sub.add_parser("sample", help="按需提取一处原声，完整分析留在本地")
    c.add_argument("project", type=Path)
    c.add_argument("--at", type=float, required=True)
    c.add_argument("--span", type=float, default=5)
    for cmd in ("doctor", "compile"):
        sub.add_parser(cmd)
    c = sub.add_parser("craft", help="查声音区间、暗边与自绘文字时码")
    c.add_argument("build", type=Path)

    c = sub.add_parser(
        "review-scope", help="只读回测本期相邻版本的复审范围，不改动交付或回执"
    )
    c.add_argument("build", type=Path)
    c = sub.add_parser("replay", help="只读回测历史构建与独立提名，不补签")
    c.add_argument("build", type=Path)
    c.add_argument("picks", nargs="+", type=Path)
    c = sub.add_parser("study", help="按需看手机构图、字级与同句干声和混音")
    c.add_argument("project", type=Path)
    c.add_argument("seconds", nargs="*", help="可指定秒数或 @原声标记名")
    c.add_argument("--span", type=float, default=3.0)
    c.add_argument("--against", help="同一工程中的试镜编号，比较相同原声的两种拍法与混音")
    c = sub.add_parser("sketch", help="在实际口播时间线上试剪几秒动态画面和声音")
    c.add_argument("project", type=Path)
    c.add_argument("seconds", nargs="+", help="成片秒数或 @原声标记名")
    c.add_argument("--span", type=float, default=3.0)
    c = sub.add_parser("keep", help="仅保存在本期笔记中")
    c.add_argument("project", type=Path)
    c.add_argument("revision")
    c.add_argument("methods", choices=tuple(compass.MOVES) + ("clear",), nargs="+")
    c = sub.add_parser("moves", help="按需查看技法，任选或自创")
    c.add_argument("keys", nargs="*")
    c = sub.add_parser("compass", help="可选视角，不载入历史反馈")
    c.add_argument("project", type=Path, nargs="?")
    c.add_argument("--mode", choices=compass.MODES)
    c = sub.add_parser("reel", help="分段取成片原速立体声和连续抽帧图，编号从 1 开始")
    c.add_argument("build", type=Path)
    c.add_argument("role", choices=("critic", "producer", "editor"))
    c.add_argument("part", type=int)
    for cmd in ("screen", "submit", "verdict", "upgrade-review"):
        c = sub.add_parser(cmd)
        c.add_argument("build", type=Path)
        if cmd in ("screen", "submit"):
            c.add_argument("role", choices=("critic", "producer", "editor"))
        if cmd == "submit":
            c.add_argument("form", type=Path)
    c = sub.add_parser("feedback", help="记在本期，不影响后续创作")
    c.add_argument("project", type=Path)
    c.add_argument("revision")
    c.add_argument("--mode", choices=compass.MODES, help="仅为旧版交付归类")
    c.add_argument("axes", nargs="+", choices=tuple(compass.AXES) + ("clear",))
    from . import music
    sub.add_parser("instruments", help="核对本地乐器单音、MIDI 音高与打击乐变奏")
    c = sub.add_parser("audition", help="保留干声，同一句原声试听曲目或本期音频。编号可加 @秒")
    c.add_argument("project", type=Path)
    c.add_argument("keys", nargs="+")
    c.add_argument("--at", type=float, required=True)
    c.add_argument("--span", type=float, default=10)
    c.add_argument("--compare", action="store_true", help="同一原声窗口逐曲生成干湿对照，按输入顺序返回")
    c.add_argument("--listen", action="store_true", help="返回可直接听的轻量 MP3，另保留原始试听 WAV")
    c = sub.add_parser("pitch", help="提交简短的宏观导演构想，等待本人确认")
    c.add_argument("project", type=Path)
    c.add_argument("vision", help="自然说明大命题、作者立场和叙事气质，可分段")
    c = sub.add_parser("confirm", help="本人明确回复认可后，登记本期提案编号")
    c.add_argument("project", type=Path)
    c.add_argument("token")
    c = sub.add_parser("go", help="原片导入或工程续跑至下一个创作、审片或交付节点")
    c.add_argument("target", type=Path)
    c.add_argument("--workspace", type=Path)
    c.add_argument("--asset", action="append", default=[])
    c.add_argument("--fps", type=int)
    c.add_argument("--language", default="zh")
    c.add_argument("--terms")
    c.add_argument("--form", type=Path)
    p = sub.add_parser("start")
    p.add_argument("video")
    p.add_argument("--asset", action="append", default=[])
    p.add_argument("--workspace", default=str(project.workspace()))
    p.add_argument("--fps", type=int)
    p.add_argument("--prepare-only", action="store_true")
    p.add_argument("--language", default="zh")
    p.add_argument("--terms")
    for c in (
        "anchor",
        "status",
        "analyze",
        "add",
        "remap",
        "check",
        "proof",
        "build",
        "release",
        "set",
    ):
        p = sub.add_parser(c)
        p.add_argument("project", type=Path)
        if c == "proof":
            p.add_argument("seconds", nargs="*", type=float)
            p.add_argument(
                "--beats",
                action="store_true",
                help="加入开头、过渡、每场、风险及指定锚点",
            )
        if c == "analyze":
            p.add_argument("--id", default="host")
            p.add_argument("--language", default="zh")
            p.add_argument("--terms")
        if c == "release":
            p.add_argument("revision")
        if c == "add":
            p.add_argument("id")
            p.add_argument("file")
            p.add_argument("--credit", required=True)
            p.add_argument("--url", default="")
            p.add_argument("--rights", required=True)
        if c == "set":
            p.add_argument("id")
            p.add_argument("kind", choices=["dial", "track", "scene"])
            p.add_argument("--rig")
            p.add_argument("--alpha", action="store_true")
            p.add_argument("--sampling", choices=["mesh", "keys"])
            p.add_argument("--grid", nargs=2, type=int, metavar=("ROWS", "COLS"))
            p.add_argument("--asset", action="append", default=[])
            p.add_argument("--frames", type=int, required=True)
            p.add_argument("--value", type=int)
            p.add_argument("--label", default="")
            p.add_argument("--note", default="")
            p.add_argument("--width", type=int, default=1080)
            p.add_argument("--samples", type=int, default=16)
            p.add_argument("--start", type=int, default=0)
            p.add_argument("--other")
    a = cli.parse_args()

    def emit(x):
        print(json.dumps(x, ensure_ascii=False, indent=2, default=str))

    try:
        if a.cmd == "version":
            return print(VERSION)
        if a.cmd == "root":
            return print(ROOT)
        if a.cmd == "sets":
            from .pipeline import sets
            p, _ = project.checked(a.project)
            sets(p)
            return emit([item["id"] for item in load(p / "edit.json").get("sets", [])])
        if a.cmd == "continuity":
            from .continuity import inspect
            return emit(inspect(a.project, a.details, a.listen, a.at, a.span))
        if a.cmd == "cuts":
            from .desk import cuts
            return emit(cuts(a.project))
        if a.cmd == "attention":
            from .attention import inspect

            return emit(inspect(a.build, a.details, a.replay))
        if a.cmd == "motion":
            from .motion import inspect
            result = dict(current=inspect(a.movie, a.at, a.span, a.roi))
            if a.against:
                result["against"] = inspect(a.against, a.at, a.span, a.roi)
            return emit(result)
        if a.cmd == "reuse":
            from .reuse import inspect
            return emit(inspect(a.project, a.keys, history=a.history, export=a.export, detail=True))
        if a.cmd == "plates":
            from .art import plates
            return emit(plates(a.project, a.keys, a.at, a.span, a.anchor))
        if a.cmd == "fonts":
            from .typekit import inventory
            return emit(inventory())
        if a.cmd == "sample":
            from .desk import sample
            return emit(sample(a.project, a.at, a.span))
        if a.cmd == "instruments":
            from .bank import inventory
            return emit(inventory(BASE / "runtime/4.1"))
        if a.cmd == "audition":
            files = music.audition(a.project, a.keys, a.at, a.span, listen=a.listen and not a.compare)
            if a.compare:
                from .desk import audition
                return emit(audition(files))
            return emit(files)
        if a.cmd == "pitch":
            return emit(pitch.propose(a.project, a.vision))
        if a.cmd == "confirm":
            return emit(dict(pitch.confirm(a.project, a.token),
                             root=ROOT, stage_api=ROOT / "studio/stage.py"))
        if a.cmd in {"study", "sketch", "set", "proof", "anchor"}:
            pitch.require(project.checked(a.project)[0])
        if a.cmd == "go":
            from . import pipeline

            return emit(
                pipeline.run(
                    a.target,
                    workspace=a.workspace,
                    assets=a.asset,
                    fps=a.fps,
                    language=a.language,
                    terms=a.terms,
                    form=a.form,
                )
            )
        if a.cmd == "review-scope":
            return emit(screening.review_scope(a.build))
        if a.cmd == "replay":
            from .contrast import replay

            return emit(replay(a.build, a.picks))
        if a.cmd == "study":
            from .intent import study

            return emit(study(a.project, a.seconds, a.span, a.against))
        if a.cmd == "sketch":
            from .reels import sketch

            return print(sketch(a.project, a.seconds, a.span))
        if a.cmd == "moves":
            return emit({k: compass.MOVES[k] for k in (a.keys or compass.MOVES)})
        if a.cmd == "keep":
            return emit(
                screening.observe(
                    a.project,
                    a.revision,
                    methods=[] if a.methods == ["clear"] else a.methods,
                )
            )
        if a.cmd == "compass":
            mode = a.mode
            if a.project and not mode:
                p, _ = project.checked(a.project)
                mode = load(p / "edit.json").get("profile")
            return emit(compass.compass(mode or "mixed"))
        if a.cmd == "anchor":
            return emit(screening.anchor(a.project))
        if a.cmd == "feedback":
            return emit(
                screening.observe(
                    a.project, a.revision, [] if a.axes == ["clear"] else a.axes, a.mode
                )
            )
        if a.cmd == "upgrade-review":
            from .light import upgrade

            return emit(upgrade(a.build))
        if a.cmd == "reel":
            from .inspection import reel
            return emit(reel(screening.run_review(a.build, a.role), a.part))
        if a.cmd in ("screen", "submit", "verdict"):
            return emit(
                screening.run_review(
                    a.build,
                    getattr(a, "role", None),
                    load(a.form) if a.cmd == "submit" else None,
                )
            )
        if a.cmd == "craft":
            from .craft import review

            return emit(review(a.build))

        if a.cmd == "doctor":
            return emit(doctor())
        if a.cmd == "compile":
            return build_native()
        if a.cmd == "start":
            p = project.new(a.workspace, a.video, a.asset, a.fps)
            print(p, flush=True)
            if not a.prepare_only:
                project.analyze(p, "host", a.language, a.terms)
            return
        p, d = project.checked(a.project)
        if a.cmd == "analyze":
            return print(project.analyze(p, a.id, a.language, a.terms))
        if a.cmd == "add":
            return print(project.add(p, a.id, a.file, a.credit, a.url, a.rights))
        if a.cmd == "remap":
            return print(project.remap(p))
        if a.cmd == "layout":
            from .picture import layout

            pitch.require(p)
            plan, cat, seq, _ = project.validate(p, preview=True, measure=True)
            result = layout(p, plan, cat, seq)
            result["unrendered"] = [k for k, src in cat.items() if src.get("pending_geometry")]
            return emit(result)
        if a.cmd == "status":
            runs = {
                f.name: next(
                    (
                        v
                        for v in ("released", "verified", "qc", "edit")
                        if (f / (v + ".json")).exists()
                    ),
                    "started",
                )
                for f in sorted((p / "builds").iterdir())
            }
            return emit(
                dict(
                    id=p.name,
                    director=pitch.state(p),
                    sources=list(load(p / "sources.json")),
                    analyzed=(p / "analysis/host/asr.json").exists(),
                    builds=runs,
                    screening=(
                        [
                            dict(
                                revision=r["revision"],
                                stage=screening.public(r)["stage"],
                            )
                            for r in screening.state(p)["rounds"]
                        ]
                        if (p / screening.LEDGER).exists()
                        else None
                    ),
                )
            )
        if a.cmd == "proof":
            from .picture import proof

            return print(proof(p, a.seconds, beats=a.beats))
        if a.cmd == "check":
            from .direction import record

            from .picture import preflight

            from .reuse import inspect as reuse
            from .motion import requests
            from .blocking import overview
            from .sequence import preparation

            plan, cat, seq, n = project.validate(p)
            box = preflight(plan, cat)
            report = record(p / "analysis", plan, cat, seq, project=p)
            return emit(
                dict(
                    safe_box=box,
                    safe_notch=safe.NOTCH,
                    center=safe.CENTER,
                    frames=n,
                    seconds=n / plan["fps"],
                    sources=list(cat),
                    scenes=len(plan["scenes"]),
                    continuity=report["continuity"],
                    reuse=reuse(p),
                    motion_probes=list(requests(plan, cat)),
                    staging=overview(plan),
                    sequence=preparation(plan, cat),
                    direction={
                        "report": p / "analysis/direction.json",
                        "notes": len(report["notes"]),
                        "missing": [
                            dict(
                                src=row["src"],
                                label=row["label"],
                                seconds=row["missing"],
                            )
                            for row in report["story"]
                            if row["missing"]
                        ],
                        "anchors": len(report["proof"]),
                    },
                    words=load(project.remap(p))["check_words"],
                )
            )
        if a.cmd == "set":
            from .sets import build_set

            if a.kind == "dial" and a.value is None:
                raise ValueError("请指定有依据的百分数 --value")
            return print(
                build_set(
                    p,
                    a.id,
                    a.kind,
                    a.frames,
                    a.value or 0,
                    a.label,
                    a.note,
                    a.width,
                    a.samples,
                    a.start,
                    a.other, rig=a.rig, alpha=a.alpha, assets=a.asset, grid=a.grid, sampling=a.sampling,
                )
            )
        from .delivery import build, release

        if a.cmd == "build":
            build(p)
        if a.cmd == "release":
            print(release(p, a.revision))
    except (ValueError, KeyError, FileNotFoundError, FileExistsError) as e:
        cli.error(str(e))
