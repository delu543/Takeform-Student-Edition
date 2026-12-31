"""A resumable local entry point. Only editorial decisions can move a gate."""

import contextlib
import io
import time
from pathlib import Path

from . import delivery, project, screening, pitch
from .runtime import digest, load


def intake(source, workspace, assets, fps, language, terms):
    p = project.new(workspace, source, assets, fps)
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            project.analyze(p, "host", language, terms)
    except Exception as exc:
        raise ValueError(f"导入未完成，续跑 go {p}。{exc}") from exc
    return p


def packet(p):
    d = p / "analysis" / "host"
    host = load(p / "sources.json")["host"]
    sheet = d / "source-view.jpg"
    return dict(
        **pitch.state(p),
        seconds=round(host["duration"], 3),
        source_view=str(sheet) if sheet.is_file() else None,
        transcript=str(d / "listen.txt"),
        speech=str(d / "speech.txt") if (d / "speech.txt").is_file() else str(d / "listen.txt"),
        analysis=load(d / "desk.json")["summary"] if (d / "desk.json").is_file() else None,
        pauses=str(d / "breaths.json"),
        edit=str(p / "edit.json"),
    )


def run(
    target, *, workspace=None, assets=(), fps=None, language="zh", terms=None, form=None
):
    start = time.monotonic()
    target = Path(target).expanduser().resolve(strict=True)
    if target.is_file():
        if form:
            raise ValueError("复核只接受本期工程目录")
        p = intake(
            target, workspace or project.workspace(), assets, fps, language, terms
        )
        result = packet(p)
    else:
        if assets or fps or workspace:
            raise ValueError("导入选项只用于新原片")
        p, _ = project.checked(target)
        d = p / "analysis" / "host"
        legacy = (d / "audio").is_dir()
        inputs = ["asr.json", "listen.txt", "breaths.json"]
        if not legacy:
            inputs.extend(["raw.wav", "desk.json", "speech.txt", "source-view.jpg"])
        if not all((d / name).exists() for name in inputs):
            with contextlib.redirect_stdout(io.StringIO()):
                project.analyze(p, "host", language, terms)
        plan = load(p / "edit.json")
        if pitch.state(p)["stage"] != "direct" or (not plan.get("scenes") and not form):
            result = packet(p)
        else:
            result = advance(p, form)
    return dict(**result, elapsed_s=round(time.monotonic() - start, 3))


def sets(p):
    # Use authored scene code only, never files from the media catalog.
    pitch.require(p)
    from .sets import build_set

    plan = load(p / "edit.json")
    for item in plan.get("sets", []):
        if item["kind"] == "dial" and "value" not in item:
            raise ValueError("仪表需要有依据的 value")
        build_set(
            p,
            item["id"],
            item["kind"],
            item["frames"],
            item.get("value", 0),
            item.get("label", ""),
            item.get("note", ""),
            item.get("width", 1080),
            item.get("samples", 16),
            item.get("start", 0),
            item.get("other"),
            rig=item.get("rig"), alpha=item.get("alpha", False),
            data=item.get("data"), assets=item.get("assets", []),
            grid=item.get("grid"), sampling=item.get("sampling"),
        )


def files(folder):
    """Only files that exist at this stage. A candidate has no release receipt."""
    return {name: str(folder / name) for name in
            ("film.mp4", "captions.srt", "sources.txt", "review.html", "qc.json")
            if (folder / name).is_file()}


def preview(folder):
    """Producer handoff from the encoded candidate, without another tool search."""
    qc = load(folder / "qc.json")
    captions = (folder / "captions.srt").read_text(encoding="utf-8-sig")
    lines = ["".join(row.splitlines()[2:]) for row in captions.strip().split("\n\n")]
    notes = (folder / "sources.txt").read_text().strip()
    master = folder / "master.json"
    direction = folder / "direction.json"
    manifest = folder / "brief/manifest.json"
    splices = qc["audio"].get("splices", {})
    probes = load(folder/"motion.json") if (folder/"motion.json").is_file() else []
    return dict(
        finish=load(manifest).get("finish") if manifest.is_file() else None,
        continuity=load(direction).get("continuity") if direction.is_file() else None,
        rhythm=load(master).get("rhythm", {}) if master.is_file() else {},
        reuse=load(folder / "reuse.json")
        if (folder / "reuse.json").is_file()
        else None,
        motion=dict(count=len(probes), sample=probes[:4]),
        media=qc.get("media"),
        lufs=qc["audio"]["lufs"],
        peak=qc["audio"]["true_peak"],
        warnings=qc["warnings"][:4],
        warning_count=len(qc["warnings"]),
        overview=str(folder / "overview.jpg")
        if (folder / "overview.jpg").exists()
        else None,
        frames_dir=str(folder / "acceptance"),
        sync_checks=qc["audio"]["checks"],
        sync_suspects=len(qc["audio"]["suspect"]),
        joins=len(load(folder / "cut-alerts.json")),
        splices=dict(total=splices.get("total"), quiet=splices.get("quiet"),
                     listen=splices.get("listen", [])[:4]),
        art=qc["video"].get("art", {}),
        attention=qc["video"].get("attention", {}),
        subtitles=len(lines),
        text=lines if len(captions) <= 1800 else None,
        credits=notes if len(notes) <= 600 else None,
    )


def advance(p, form):
    """Do not mark a first cut approved, sign on behalf of a reviewer, or rebuild
    the same film merely because a chat was closed during review."""
    stage = pitch.state(p)
    if stage["stage"] != "direct":
        return stage
    f = None
    if (p / screening.LEDGER).exists():
        rounds = screening.state(p)["rounds"]
        if rounds:
            f = p / "builds" / rounds[-1]["revision"]
            if f.resolve() != f or f.parent != p / "builds":
                raise ValueError("候选路径无效")
            state = screening.run_review(f)
            if delivery.intent(p) != load(f / "verified.json")["input"]:
                if state["stage"] == "review":
                    raise ValueError(f"上个候选仍待复核，先处理 {f}")
                f = None
    if f is None:
        if form:
            raise ValueError("复核与当前工程不匹配")
        from .desk import cuts
        from . import repertoire

        report = cuts(p)
        if report["cut_alerts"]:
            return dict(stage="fix_cuts", project=str(p), cuts=report,
                        next="原声剪点未清零。按原声时码重选点，remap 后用 continuity --listen 复听，再跑 go。")
        music = repertoire.inspect(p, load(p / "edit.json"), load(p / "sources.json"))
        if music["blocked"]:
            return dict(stage="fix_music", project=str(p), music=music,
                        next="配乐与其他期交付音源重复，先换曲再按本期原声重新编排。")
        with contextlib.redirect_stdout(io.StringIO()):
            sets(p)
            f = delivery.build(p)
        state = screening.run_review(f)
    if form:
        if state.get("role") not in ("producer", "editor"):
            raise ValueError("仅制作者终审或改版可随 go 提交意见")
        screening.run_review(f, state["role"], load(form))
        state = screening.run_review(f)
    if state["stage"] == "clear":
        if (f / "released.json").is_file():
            _, owner = project.checked(p)
            out = Path(owner["workspace"]) / "outputs" / owner["id"] / f.name
            verified = load(f / "verified.json")
            seal = verified["artifacts"]
            if out.resolve() != out or any(
                digest(out / name) != seal[name]
                for name in ("film.mp4", "review.html", "sources.txt", "captions.srt")
            ):
                raise ValueError("历史交付已改变，请核实")
            delivery.check_cuts(p, f, verified)
        else:
            with contextlib.redirect_stdout(io.StringIO()):
                out = delivery.release(p, f.name)
        return dict(stage="delivered", output=str(out), files=files(out),
                    next="本机交付已完成，直接用 files 原路径链接，看片页与视频保持同目录。")
    timing = load(f / "timing.json") if (f / "timing.json").exists() else {}
    return dict(build=str(f), **state, render=timing, files=files(f), preview=preview(f),
                next="本机候选，按当前阶段复核或改片。交付由 go 自动落盘，无需寻找上传目录。")
