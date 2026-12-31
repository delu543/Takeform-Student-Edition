"""Optional physical sets. For other metaphors, author a new scene in this episode."""

import os, re, shutil, subprocess, uuid
from .project import checked, add
from .runtime import ROOT, BASE, load, save, ff, run, seek, digest, signature


def blender():
    if os.name == "nt":
        return str(BASE / "runtime/4.1/blender-4.5.9/blender.exe")
    private = BASE / "runtime/4.1/blender-4.5.9/Blender.app/Contents/MacOS/Blender"
    return str(private)


def build_set(p, key, kind, frames, value, label, note, width, samples, start, other,
              *, rig=None, alpha=False, data=None, assets=(), grid=None, sampling=None):
    from . import props
    if grid is not None:
        props.dimensions(grid)
        if not alpha:
            raise ValueError("物件分格需要 alpha 透明渲染")
    if sampling not in (None, "keys", "mesh"):
        raise ValueError("sampling 可选 mesh 或 keys")
    if sampling == "mesh" and (not grid or frames < 2):
        raise ValueError("连续几何需要至少两个透明分格姿态")
    mesh = grid is not None and frames >= 2 and sampling != "keys"
    p, _ = checked(p)
    if not shutil.which(blender()):
        raise ValueError(
            "请重新执行 tools/install.zsh，核实学员版独立的 Blender 安装。"
        )
    cat = load(p / "sources.json")
    fps = load(p / "edit.json")["fps"]
    from .accelerate import stamp

    custom = kind == "scene"
    script = None
    if custom:
        if not rig or not re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_]*", rig):
            raise ValueError("请用 rig 指定本期 scenes 下的 Python 文件名，不带后缀")
        script = p / "scenes" / (rig + ".py")
        if not script.is_file() or script.resolve() != script:
            raise ValueError(f"需要本期本地制作的三维脚本 {script}")
    if kind not in ("dial", "track", "scene") or samples < 1 or (alpha and not custom):
        raise ValueError("请核对布景和采样数")
    deps = ["host", other] if kind == "track" else list(assets)
    if any(k not in cat or digest(cat[k]["path"]) != cat[k]["sha256"] for k in deps):
        raise ValueError("三维镜头引用的素材缺失或已变")
    inputs = (
        subprocess.check_output([blender(), "--version"], text=True).splitlines()[0],
        digest(script) if script else None, data, alpha, rig,
        kind,
        frames,
        value,
        label,
        note,
        width,
        samples,
        start,
        fps,
        [cat[k] for k in deps],
    )
    files = list((ROOT / "studio/blender").glob("*.py"))
    if grid is not None:
        files.append(ROOT / "studio/props.py")
        inputs += (grid,)
    recipe = stamp(signature(files), *inputs, mesh)
    if key in cat:
        cached = cat[key]
        if (
            cached.get("recipe") == recipe
            and digest(cached["path"]) == cached["sha256"]
        ):
            if grid is not None:
                props.verify(cached)
            return key
        raise ValueError("已有同名素材，请换编号以保留原镜头")

    if not 0 <= value <= 100 or frames < 1 or width < 90 or width % 18:
        raise ValueError("检查素材名、比例值、画幅和帧数")
    d = p / "media" / ("set-" + uuid.uuid4().hex[:10])
    d.mkdir()
    cfg = dict(
        kind=kind, mesh=mesh,
        frames=frames,
        value=value,
        label=label,
        note=note,
        width=width,
        samples=samples,
        seconds=int(start),
        script=str(script) if script else None, alpha=alpha, data=data or {},
        assets={k: cat[k]["path"] for k in deps},
        fps=fps,
    )
    if kind == "track":
        import numpy as np
        from scipy.io import wavfile

        if start < 0 or start + 7.5 > cat["host"]["duration"] or int(start) != start:
            raise ValueError("时间轴需要从整秒开始的 7.5 秒原声")
        rate, raw = wavfile.read(p / "analysis/host/raw.wav", mmap=True)
        begin = round(rate * (start - cat["host"]["start"]))
        audio = np.zeros(round(rate * 7.5))
        lo, hi = max(0, begin), min(len(raw), begin + len(audio))
        if lo < hi:
            audio[lo - begin : hi - begin] = raw[lo:hi]
        envelope = np.array([abs(k).max() for k in np.array_split(audio, 405)])
        save(d / "wave.json", (envelope / max(1, envelope.max())).tolist())
        # Upper and lower filmstrips must both be explicitly chosen for the current episode.
        if not other or other == "host" or cat[other]["kind"] != "video":
            raise ValueError("为上轨指定本期另一条素材 --other")
        from fractions import Fraction

        for i in range(30):
            src = cat[other if i < 15 else "host"]
            t = (
                (i + 0.5) * src["duration"] / 15
                if i < 15
                else start + (i - 15 + 0.5) * 0.5
            )
            # Accurate seek returns the next PTS. Snap to a real frame even for a six-frame animation.
            hz = float(Fraction(src["rate"]))
            t = max(0, min(int(t * hz), int(src["duration"] * hz) - 1) / hz - 0.00001)
            run(
                *ff(
                    "-ss",
                    seek(src, t),
                    "-i",
                    src["path"],
                    "-frames:v",
                    1,
                    "-vf",
                    "scale=528:858:force_original_aspect_ratio=increase,crop=528:858",
                    "-q:v",
                    2,
                    d / f"tile{i}.jpg",
                )
            )
            if not (d / f"tile{i}.jpg").exists():
                raise ValueError("取帧失败，请检查可用视频区间")
        cfg["upstream"] = other
    save(d / "set.json", cfg)

    log = d / "blender.log"
    with log.open("w") as output:
        proc = subprocess.run(
            [
                blender(),
                "-b",
                "--factory-startup",
                "-t",
                "5",
                "--python-exit-code",
                "1",
                "-P",
                ROOT / "studio/blender" / ("custom.py" if custom else "studio.py"),
                "--",
                d / "set.json",
            ],
            stdout=output,
            stderr=subprocess.STDOUT,
        )
    if proc.returncode:
        raise ValueError(f"三维布景 {key} 失败，见 {log}")
    suffix = "png" if custom else "jpg"
    if len(list(d.glob("shot*." + suffix))) != frames:
        raise ValueError("三维镜头不完整")
    poses = props.index(d, grid, frames) if grid is not None else None
    if mesh:
        from .surface import geometry
        checksum = digest(d / "geometry.npz")
        geometry(d / "geometry.npz", checksum, frames)
        poses["mesh"] = checksum
    movie = d / ("set.mov" if alpha else "set.mp4")
    encoding = (["-c:v", "png", "-pix_fmt", "rgba"] if alpha else
                ["-vf", "scale=out_color_matrix=bt709,format=yuv420p",
                 "-c:v", "libx264", "-crf", 11, "-color_primaries", "bt709",
                 "-color_trc", "bt709", "-colorspace", "bt709"])
    run(*ff("-framerate", fps, "-i", d / ("shot%05d." + suffix), *encoding, movie))
    add(p, key, movie, "Blender · 本期自建", "", "演示，引用的素材沿用原授权")
    cat = load(p / "sources.json")
    cat[key].update(recipe=recipe, derived=deps, alpha=alpha, rig=rig or kind)
    if poses:
        cat[key]["poses"] = poses
    save(p / "sources.json", cat)
    return key
