"""Portable bootstrap and dispatcher. Only the explicit install command uses the network."""

import hashlib
import json
import os
import shutil
import subprocess as sp
import sys
import tempfile
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
BASE = Path(sys.prefix).resolve().parent
LOCK = ROOT / "portable.lock"
MODEL = "https://huggingface.co/Systran/faster-whisper-small/resolve/536b0662742c02347bc0e980a01041f333bce120/"
# SHA-256, filename for the pinned public model revision.
WEIGHTS = (
    ("b55496ac7940a7ae47d2c01eab40edfd8701feec1229d9cce3b40014383fb828", "config.json"),
    ("3e305921506d8872816023e4c273e75d2419fb89b24da97b4fe7bce14170d671", "model.bin"),
    ("fb7b63191e9bb045082c79fd742a3106a12c99513ab30df4a0d47fa6cb6fd0ab", "tokenizer.json"),
    ("34ce3fe1c5041027b3f8d42912270993f986dbc4bb34cf27f951e34a1e453913", "vocabulary.txt"),
)


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def files():
    for value, name in WEIGHTS:
        yield MODEL + name, BASE / "whisper" / name, value
    manifest = json.loads((ROOT / "studio/fonts.json").read_bytes())
    source = "https://raw.githubusercontent.com/google/fonts/" + manifest["revision"] + "/ofl/"
    sans = manifest["families"]["sans"]
    yield source + quote(sans["path"]), BASE / "fonts/noto.ttf", sans["font"]
    yield source + "notosanssc/OFL.txt", BASE / "fonts/OFL.txt", sans["license"]


def verify(path, expected):
    if path.is_symlink() or not path.is_file() or sha(path) != expected:
        raise ValueError(f"{path.name} 缺失或校验失败，保留原文件，未启用。")


def fetch(url, path, expected):
    # A parallel font installer can create ancestors while resolve() is walking
    # a missing directory. Create and inspect each component from the trusted root.
    relative = path.relative_to(BASE)
    if ".." in relative.parts or path.is_symlink():
        raise ValueError("请使用没有重定向的运行目录")
    folder = BASE
    for part in relative.parts[:-1]:
        folder = folder / part
        folder.mkdir(exist_ok=True)
        if folder.is_symlink() or folder.is_junction() or folder.resolve(strict=True) != folder:
            raise ValueError(f"目录被重定向，已停止 {part}")
    if not path.exists():
        curl = (
            Path(os.environ["SystemRoot"]) / "System32/curl.exe"
            if os.name == "nt"
            else Path("/usr/bin/curl")
        )
        print("准备并核验", path.name, flush=True)
        with tempfile.TemporaryDirectory(dir=BASE) as tmp:
            target = Path(tmp) / "download"
            sp.run(
                [
                    curl,
                    "-qfsSL",
                    "--proto",
                    "=https",
                    "--proto-redir",
                    "=https",
                    "--retry",
                    "3",
                    "--connect-timeout",
                    "20",
                    "--speed-time",
                    "90",
                    "--speed-limit",
                    "1024",
                    "-o",
                    target,
                    url,
                ],
                check=True,
            )
            verify(target, expected)
            if not os.path.lexists(path):
                target.rename(path)
    verify(path, expected)


def doctor():
    import av
    import faster_whisper
    from PIL import ImageFont
    from portable_edit import ffmpeg

    for _, path, expected in files():
        verify(path, expected)
    ImageFont.truetype(str(BASE / "fonts/noto.ttf"), 48)
    ff = ffmpeg()
    for opt, names in {
        "-encoders": ("libx264", "aac"),
        "-filters": ("overlay", "select", "loudnorm"),
    }.items():
        report = sp.check_output([ff, "-hide_banner", opt], text=True, errors="replace")
        if any(k not in report for k in names):
            raise ValueError("媒体工具缺少必要功能")
    return dict(
        edition="Takeform 学员版本",
        mode="portable",
        root=str(ROOT),
        version="9.3.0",
        av=av.__version__,
        asr=faster_whisper.__version__,
        python=sys.version.split()[0],
        ffmpeg=ff,
    )


def install():
    if not (BASE / "whisper/model.bin").exists() and shutil.disk_usage(BASE).free < 3 << 30:
        raise ValueError("首次安装通用模式请预留 3 GiB，加上原片和成片所需空间")
    dependencies(LOCK)
    for args in files():
        fetch(*args)
    return doctor()


def dependencies(lock):
    pip = [sys.executable, "-I", "-B", "-X", "utf8", "-m", "pip", "--isolated", "--disable-pip-version-check"]
    env = dict(os.environ, PIP_CONFIG_FILE=os.devnull)
    sp.run(
        [
            *pip,
            "install",
            "--only-binary=:all:",
            "--require-hashes",
            "--no-cache-dir",
            "--index-url",
            "https://pypi.org/simple",
            "--timeout",
            "90",
            "-r",
            lock,
        ],
        env=env,
        check=True,
    )
    sp.run([*pip, "check"], env=env, check=True)


def main():
    if BASE.parent != ROOT.parent / ".tf-portable" or Path(sys.prefix).name != "python":
        raise ValueError("请使用仓库中的 portable.ps1 或 portable.sh，避免改动其他 Python 环境")
    sys.path.insert(0, str(ROOT / "tools"))
    os.environ.update(
        HF_HUB_OFFLINE="1",
        HF_HUB_DISABLE_TELEMETRY="1",
        HF_HOME=str(BASE / "hf"),
        HF_HUB_DISABLE_IMPLICIT_TOKEN="1",
    )
    os.environ.pop("IMAGEIO_FFMPEG_EXE", None)
    if sys.argv[1:] == ["install"]:
        return install()
    if sys.argv[1:] == ["doctor"]:
        return doctor()
    from portable_edit import dispatch

    return dispatch(BASE, sys.argv[1:])


if __name__ == "__main__":
    try:
        if os.name != "nt":
            os.umask(0o077)
        print(json.dumps(main(), ensure_ascii=False, indent=2, default=str))
    except (ValueError, OSError, RuntimeError, ImportError, sp.CalledProcessError) as e:
        raise SystemExit(f"Takeform 通用模式未完成。{e}")
