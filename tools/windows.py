"""Windows x64 bootstrap. Only install may fetch dependencies. No system installs."""

import os
import shutil
import subprocess as sp
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]
from portable import BASE, dependencies, fetch, verify

RUNTIME = BASE / "runtime/4.1"
ASR = "https://huggingface.co/mobiuslabsgmbh/faster-whisper-large-v3-turbo/resolve/0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf/"
ZOOREV = "48b10fa505aeb51fbd127fc60a5c660040e823b7"
MEDIA = "https://github.com/eugeneware/ffmpeg-static/releases/download/b6.1.1/"
BLENDER = "https://download.blender.org/release/Blender4.5/blender-4.5.9-windows-x64.zip"


def resources():
    for sha, name in (
        ("04e1307997530f9cf2fe35cba2ca7e8875ca91da02f89d6c7243df819c94ad00", "ffmpeg"),
        ("3a7e2dc003dc2cd1472827e4c7c4f056ae1ae0ae7c5bbc580c99b49827351ba4", "ffprobe"),
    ):
        yield MEDIA + name + "-win32-x64", RUNTIME / "bin" / (name + ".exe"), sha
    for sha, name in (
        ("b0253ea6c0d3bea6b1e19e91a02acfd3b53f4467362efcb5a3e6b16c9b3a9b7e", "config.json"),
        ("7ccc62c6f2765af1f3b46c00c9b5894426835a05021c8b9c01eecb6dfb542711", "preprocessor_config.json"),
        ("297b13372ac43916285644fb9687add3cc62ee2a1adb60da3dc25cc94c1871fd", "tokenizer.json"),
        ("c69260f2ab26d659b7c398f9a2b2b48ed0df16c3b47d7326782fd9cba71690c1", "vocabulary.json"),
        ("e76620f83d5f5b69efd3d87e3dc180c1bd21df9fbebacfd4335e5e1efcc018da", "model.bin"),
    ):
        yield ASR + name, RUNTIME / "whisper" / name, sha
    for sha, family, name in (
        ("8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4",
         "face_detection_yunet", "face_detection_yunet_2023mar.onnx"),
        ("03f550c6b406fda8bf54bd8327815f6c7e2edd98cea02348c93d879254366587",
         "text_detection_ppocr", "text_detection_cn_ppocrv3_2023may.onnx"),
        ("c83b8120c50ccbd4c4f96edf53141bdd566ebb8f8e9227e415326aa1b1aba958",
         "face_detection_yunet", "LICENSE"),
        ("609aaac97719da6b71cd3ffd08b5de08b75f582e5c50a196fab522b6d5087714",
         "text_detection_ppocr", "LICENSE"),
    ):
        source = "raw.githubusercontent.com" if name == "LICENSE" else "media.githubusercontent.com/media"
        url = f"https://{source}/opencv/opencv_zoo/{ZOOREV}/models/{family}/{name}"
        dest = family + ".LICENSE" if name == "LICENSE" else name
        yield url, RUNTIME / "vision" / dest, sha


def renderer():
    dest = RUNTIME / "blender-4.5.9"
    if dest.resolve() != dest:
        raise ValueError("请使用独立的 Blender 目录")
    if not dest.exists():
        with tempfile.TemporaryDirectory(dir=RUNTIME) as folder:
            archive = Path(folder) / "blender.zip"
            fetch(BLENDER, archive, "41da973b9bf95bb312cbeff4d1982feb13259b43c821686b9bafea4dfe5477cf")
            with zipfile.ZipFile(archive) as bundle:
                for name in bundle.namelist():
                    if not (Path(folder) / name).resolve().is_relative_to(folder):
                        raise ValueError("无效的 Blender 路径")
                # Blender's embedded Python includes deeply nested modules.
                bundle.extractall("\\\\?\\" + folder)
            (Path(folder) / "blender-4.5.9-windows-x64").rename(dest)
    sp.run([dest / "blender.exe", "--version"], check=True, stdout=sp.DEVNULL)


def install():
    from studio.bank import provision
    from visuals import fonts
    if not RUNTIME.exists() and shutil.disk_usage(BASE).free < 8 << 30:
        raise ValueError("首次安装请预留 8 GiB，另给原片和渲染预留空间")
    dependencies(ROOT / "windows.lock")
    import wgpu
    print("WebGPU", [dict(a.info) for a in wgpu.gpu.enumerate_adapters_sync()], flush=True)
    for item in resources():
        fetch(*item)
    fonts(RUNTIME, fetch)
    provision(RUNTIME, fetch)
    renderer()
    print("依赖安装完成。", flush=True)


def main():
    if (os.name != "nt" or BASE.parent != ROOT.parent / ".tf-win"
            or Path(sys.prefix).name != "python"):
        raise ValueError("请从仓库运行 takeform.ps1")
    for key in ("HOME", "MODEL", "BLENDER", "FONT", "BOLD", "RENDERER"):
        os.environ.pop("TAKEFORM_" + key, None)
    os.environ.update(
        TAKEFORM_STUDENT_HOME=str(BASE), TAKEFORM_PYTHON=sys.executable,
        TAKEFORM_RUNTIME=str(RUNTIME), PATH=str(RUNTIME / "bin") + os.pathsep + os.environ["PATH"],
        HF_HUB_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1", HF_HOME=str(BASE / "hf"),
        HF_HUB_DISABLE_IMPLICIT_TOKEN="1", PYTHONUTF8="1", PYTHONNOUSERSITE="1",
        PYTHONDONTWRITEBYTECODE="1", OMP_NUM_THREADS=str(min(6, os.cpu_count() or 2)),
    )
    args = sys.argv[1:]
    if args == ["install"]:
        install()
        return
    if args and args[0] in ("ffmpeg", "ffprobe"):
        raise SystemExit(sp.call([RUNTIME / "bin" / (args[0] + ".exe"), *args[1:]]))
    if args == ["self-test"]:
        for command in (["-m", "unittest", "discover", "-s", "tests"], ["tests/physical.py"],
                        ["tests/smoke.py"], ["tools/check_skill.py"]):
            sp.run([sys.executable, "-B", "-X", "utf8", *command], cwd=ROOT, check=True)
        return
    if args == ["doctor"]:
        for _, path, sha in resources():
            verify(path, sha)
    from studio.main import main as studio
    studio()


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, RuntimeError, ImportError, sp.CalledProcessError) as exc:
        raise SystemExit(f"Takeform Windows 未完成。{exc}")
