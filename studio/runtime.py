"""Only code and stateless compiled libraries are shared across episodes."""

import hashlib, json, os, subprocess as sp, tempfile
from pathlib import Path
from . import VERSION

ROOT = Path(__file__).resolve().parents[1]
BASE = Path(
    os.environ.get("TAKEFORM_STUDENT_HOME", ROOT.parent / ".takeform-student-runtime")
).resolve()
NATIVE = ROOT / "studio/native"
WEBGPU = os.name == "nt" or os.environ.get("TAKEFORM_RENDERER") == "webgpu"


def digest(path):
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def signature(files):
    m = hashlib.sha256()
    for p in sorted(files):
        m.update(p.name.encode())
        m.update(digest(p).encode())
    return m.hexdigest()


def code_id():
    return signature(
        list((ROOT / "studio").rglob("*.py"))
        + list(NATIVE.glob("*.*"))
        + [
            ROOT / "tools/native.zsh",
            ROOT / "studio/viewer.html",
            ROOT / "requirements.lock",
            ROOT / "windows.lock",
            ROOT / "portable.lock",
            ROOT / "studio/fonts.json",
            ROOT / "studio/instruments.json",
        ]
    )


def libs():
    return (
        BASE
        / "build"
        / signature([*(p for p in NATIVE.glob("*.*") if p.suffix != ".wgsl"), ROOT / "tools/native.zsh"])[:16]
    )


def build_native():
    if WEBGPU:
        from .gpu import renderer
        renderer()
        return
    sp.run(["/bin/zsh", "-f", ROOT / "tools/native.zsh", libs()], check=True)


def model():
    p = Path(
        os.environ.get("TAKEFORM_MODEL", BASE / "runtime/4.1/whisper")
    ).expanduser()
    weights = ("model.bin",) if os.name == "nt" else ("weights.safetensors", "weights.npz")
    if (p / "config.json").is_file() and any((p / name).is_file() for name in weights):
        return p
    raise ValueError("本地模型不完整，请按 START.md 对当前平台重跑安装。")


def read(p):
    return Path(p).read_text(encoding="utf-8")


def load(p):
    return json.loads(read(p))


def write(p, s):
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", dir=p.parent, delete=False
    ) as f:
        f.write(s)
    os.replace(f.name, p)


def save(p, x):
    write(p, json.dumps(x, ensure_ascii=False, indent=2, allow_nan=False) + "\n")


def run(*args):
    return sp.run(args, check=True)


def probe(f, extra=()):
    return json.loads(
        sp.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_streams",
                "-show_format",
                "-of",
                "json",
                *extra,
                f,
            ]
        )
    )


def info(f):
    f = Path(f).expanduser().resolve(strict=True)
    if not f.is_file():
        raise ValueError(str(f))
    meta = probe(f)
    streams = meta["streams"]
    v = next(
        (
            t
            for t in streams
            if t["codec_type"] == "video"
            and not t.get("disposition", {}).get("attached_pic")
        ),
        None,
    )
    a = next((t for t in streams if t["codec_type"] == "audio"), None)
    # All edit points are relative to the first visible frame. Input -ss is
    # instead relative to the container, which may contain audio pre-roll.
    track = v or a or {}
    first = float(track.get("start_time", 0))
    origin = max(0.0, first - float(meta["format"].get("start_time", first)))
    dur = float(track.get("duration", 0)) or max(
        0.0, float(meta["format"].get("duration", 0)) - origin
    )
    if (v and not a and meta["format"].get("format_name") == "image2"
            and f.suffix.lower() in (".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff")):
        # FFmpeg's image2 demuxer also presents one JPEG as a 1/25 second movie.
        dur = 0
    if v:
        rotation = next(
            (
                s.get("rotation", 0)
                for s in v.get("side_data_list", [])
                if "rotation" in s
            ),
            0,
        )
        w, h = v["width"], v["height"]
        if abs(rotation) % 180 == 90:
            w, h = h, w
    if not v and not a:
        raise ValueError("无法读取素材")
    return dict(
        path=str(f),
        sha256=digest(f),
        duration=dur,
        kind=("image" if not dur else "video") if v else "audio",
        audio=bool(a),
        width=w if v else 0,
        height=h if v else 0,
        rate=v.get("avg_frame_rate") if v else None,
        transfer=v.get("color_transfer") if v else None,
        space=v.get("color_space") if v else None,
        origin=round(origin, 6),
        start=round(float((a or {}).get("start_time", first)) - first, 6),
    )


def seek(source, at):
    # Earlier catalogs only recorded the difference between the two tracks.
    return at + source.get("origin", max(0, -source.get("start", 0)))


def clock(t, sep="."):
    h, r = divmod(round(t * 1000), 3600000)
    m, r = divmod(r, 60000)
    s, r = divmod(r, 1000)
    return f"{h:02}:{m:02}:{s:02}{sep}{r:03}"


def ff(*args):
    # Time arguments do not accept exponential notation, even for a valid zero seek.
    result = ["ffmpeg", "-v", "error", "-nostdin", "-n"]
    for arg in args:
        if result[-1] in ("-ss", "-to", "-t") and isinstance(arg, float):
            result.append(f"{arg:.9f}")
        else:
            result.append(str(arg))
    return result


def verify(f):
    run(*ff("-xerror", "-i", f, "-map", "0:v", "-map", "0:a", "-f", "null", "-"))
