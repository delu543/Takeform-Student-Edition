"""Provision a workspace-local runtime for the current Codex window. CLT Python 3.9+."""

import argparse
import hashlib
import os
from pathlib import Path
import platform
import shutil
import subprocess as sp
import tempfile
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed

ROOT = Path(__file__).resolve().parents[1]
PYTHON = "https://github.com/astral-sh/python-build-standalone/releases/download/20261211/cpython-3.12.16%2B20261211-aarch64-apple-darwin-install_only_stripped.tar.gz"
PY_SHA = "3bd0bed8be496ce15ab7cd4e6d0426a43d72c238c3e101a618f078b8204ce937"
PY_SIZE = 22738866
FF = "https://github.com/eugeneware/ffmpeg-static/releases/download/b6.1.1/"
FF_SHA = dict(
    ffmpeg="a90e3db6a3fd35f6074b013f948b1aa45b31c6375489d39e572bea3f18336584",
    ffprobe="bb2db6f5d8cef919da12fbf592119a987202a8c060a886f3cab091f9cab90b64",
)
FF_SIZE = dict(ffmpeg=45568216, ffprobe=45528808)
MODEL = "https://huggingface.co/mlx-community/whisper-large-v3-turbo/resolve/a4aaeec0636e6fef84abdcbe3544cb2bf7e9f6fb/"
CONFIG_SHA = "b34fc29e4e11e0a25e812775dd67f4dd16fc2c8eb43d28ae25ff7d660ecb6379"
WEIGHTS_SHA = "951ed3fc1203e6a62467abb2144a96ce7eafca8fa77e3704fdb8635ff3e7f8a6"
WEIGHTS_SIZE = 1613977612


def digest(file):
    sha = hashlib.sha256()
    with file.open("rb") as src:
        for block in iter(lambda: src.read(4 << 20), b""):
            sha.update(block)
    return sha.hexdigest()


def download(url, out, *options):
    sp.run(
        [
            "/usr/bin/curl",
            "-q",
            "-fsSL",
            "--proto",
            "=https",
            "--proto-redir",
            "=https",
            "--connect-timeout",
            "20",
            "--retry",
            "3",
            "--retry-all-errors",
            "--speed-time",
            "60",
            "--speed-limit",
            "1024",
            *options,
            "-o",
            out,
            url,
        ],
        check=True,
    )


def ranged(url, out, size, chunk=4 << 20):
    # A dropped stream should cost one small block, not the entire model or DMG.
    parts = out.with_suffix(".pieces")
    parts.mkdir(exist_ok=True, mode=0o700)
    if parts.is_symlink():
        raise ValueError("下载分块目录不能是链接")

    def piece(start):
        n = min(size - start, chunk)
        file = parts / str(start)
        if file.is_symlink():
            raise ValueError("下载分块不能是链接")
        if not file.exists() or file.stat().st_size != n:
            download(
                url, file, "--range", f"{start}-{start+n-1}", "--max-filesize", str(n),
                "--http1.1"
            )
        if file.stat().st_size != n:
            raise ValueError("下载不完整，请重新运行安装")
        return file

    try:
        piece(0)
    except sp.CalledProcessError as err:
        if err.returncode != 63:
            raise
        # Some CDNs ignore ranges. Accept a full transfer only with the pinned SHA.
        return download(url, out)
    workers = 8 if size >= 1 << 30 else 4
    starts = range(0, size, chunk)
    with ThreadPoolExecutor(workers) as pool:
        jobs = [pool.submit(piece, start) for start in starts[1:]]
        try:
            for i, job in enumerate(as_completed(jobs), 2):
                job.result()
                if size >= 128 << 20 and (i % workers == 0 or i == len(starts)):
                    print(f"{out.name} {i*100//len(starts)}%", flush=True)
        finally:
            for job in jobs:
                job.cancel()
    with out.open("wb") as dst:
        for start in starts:
            with (parts / str(start)).open("rb") as src:
                shutil.copyfileobj(src, dst, 1 << 20)


def fetch(url, dest, sha, size=None):
    if dest.exists() or dest.is_symlink():
        if dest.is_symlink() or digest(dest) != sha:
            raise ValueError(
                f"{dest.name} 的校验值不符，原件保留。请检查来源或使用新的 TAKEFORM_STUDENT_HOME"
            )
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name("." + dest.name + ".partial")
    if size:
        ranged(url, part, size)
    else:
        download(url, part)
    pieces = part.with_suffix(".pieces")
    if digest(part) != sha:
        if size and pieces.exists():
            pieces.rename(
                pieces.with_name(pieces.name + ".unverified-" + os.urandom(4).hex())
            )
        raise ValueError(f"下载的 {dest.name} 校验失败，未启用。重跑安装即可重试")
    part.replace(dest)
    if size and pieces.is_dir():
        for file in pieces.iterdir():
            if file.name.isdigit():
                file.unlink()
        pieces.rmdir()


def language(root):
    model = root / "whisper"
    print("正在核验本地语音模型，首次下载约 1.6 GB", flush=True)
    fetch(MODEL + "config.json", model / "config.json", CONFIG_SHA)
    fetch(
        MODEL + "weights.safetensors",
        model / "weights.safetensors",
        WEIGHTS_SHA,
        WEIGHTS_SIZE,
    )


def runtime(root):
    print("正在准备 Python、FFmpeg 和已锁定的依赖", flush=True)
    for tool, sha in FF_SHA.items():
        path = root / "bin" / tool
        fetch(FF + tool + "-darwin-arm64", path, sha, FF_SIZE[tool])
        path.chmod(0o700)
    py = root / "python/bin/python3.12"
    if not py.exists():
        with tempfile.TemporaryDirectory(dir=root) as work:
            archive = Path(work) / "python.tar.gz"
            fetch(PYTHON, archive, PY_SHA, PY_SIZE)
            sp.run(["/usr/bin/tar", "-xzf", archive, "-C", work], check=True)
            (Path(work) / "python").rename(root / "python")
    lock = ROOT / "requirements.lock"
    pins = [s.split()[0].casefold() for s in lock.read_text().splitlines() if s.strip()]
    cmd = [py, "-I", "-B", "-m", "pip", "--isolated", "--disable-pip-version-check"]
    env = dict(os.environ, PIP_CONFIG_FILE=os.devnull)

    def matches():
        actual = sp.check_output([*cmd, "freeze"], env=env, text=True)
        return sorted(actual.casefold().splitlines()) == sorted(pins)

    if not matches():
        sp.run(
            [
                *cmd,
                "install",
                "--no-cache-dir",
                "--only-binary=:all:",
                "--require-hashes",
                "--timeout",
                "90",
                "--index-url",
                "https://pypi.org/simple",
                "-r",
                lock,
            ],
            env=env,
            check=True,
        )
    sp.run([*cmd, "check"], env=env, check=True)
    if not matches():
        raise ValueError("运行环境与仓库的依赖清单不一致")


def main():
    import fcntl
    sys.path.insert(0, str(ROOT / "tools"))
    import visuals
    sys.path.insert(0, str(ROOT))
    from studio.bank import provision

    parser = argparse.ArgumentParser(description="为当前工作区安装 Takeform 学员版本")
    parser.add_argument("--check", action="store_true", help="只读预检系统、SDK 和工作目录")
    args = parser.parse_args()
    root = Path(os.environ["TAKEFORM_RUNTIME"])
    if not root.is_absolute() or root.resolve().is_relative_to(ROOT):
        raise ValueError("请选择仓库以外的独立运行目录")
    if root.resolve() != root or (root.exists() and not root.is_dir()):
        raise ValueError("运行目录被占用或指向其他位置，请更换独立目录")
    if platform.machine() != "arm64" or tuple(
        map(int, platform.mac_ver()[0].split(".")[:2])
    ) < (15, 4):
        raise ValueError("需要原生 Apple Silicon 和 macOS 15.4 以上")
    sdk = sp.check_output(["xcrun", "--sdk", "macosx", "--show-sdk-version"], text=True)
    if tuple(map(int, sdk.strip().split(".")[:2])) < (15, 4):
        raise ValueError("请更新 Xcode 命令行工具，需 macOS SDK 15.4 以上")
    parent = next(p for p in [root, *root.parents] if p.exists())
    if not os.access(parent, os.W_OK):
        raise ValueError("运行目录不可写，请使用可写的本地工作区")
    if not (root / "whisper/weights.safetensors").exists() and shutil.disk_usage(parent).free < 10 << 30:
        raise ValueError("首次安装请保留至少 10 GiB 空间")
    print("平台和 SDK 预检通过。学员版运行目录", root, flush=True)
    if args.check:
        return
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (root / "install.lock").open("a") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        with ThreadPoolExecutor(2) as pool:
            model = pool.submit(language, root)
            runtime(root)
            visuals.fonts(root, fetch)
            visuals.renderer(root, fetch)
            provision(root, fetch)
            model.result()
        sp.run([ROOT / "takeform", "compile"], check=True)
        sp.run([ROOT / "takeform", "doctor"], check=True)
        sp.run([sys.executable, "-I", "-B", ROOT / "tools/check_skill.py"], check=True)
    print("学员版本已就绪。在当前窗口从原工作目录执行 skills/takeform/scripts/takeform go 原片路径。")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, sp.CalledProcessError) as error:
        raise SystemExit(f"安装未完成。{error}")
