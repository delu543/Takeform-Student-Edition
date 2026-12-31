"""Verify the exact entry point used from the existing chat. No Codex profile writes."""

import os
import sys
import runpy
import subprocess as sp
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills/takeform"
CLI = ([sys.executable, "-I", "-B", "-X", "utf8", ROOT / "tools/windows.py"]
       if os.name == "nt" else [SKILL / "scripts/takeform"])
VERSION = runpy.run_path(str(ROOT / "studio/__init__.py"))["VERSION"]


def check():
    for name, terms in {
        "SKILL.md": ("references/screening.md", "首版即终稿", "fix_cuts", "cut-alerts.json"),
        "references/production.md": ("omissions", "fix_music", "rework"),
        "references/screening.md": ("reel", "judgment", "reasons", "coverage", "producer"),
        "api/visuals.md": ("within", "echoes"),
        "api/sound.md": ("same_file", "returns"),
    }.items():
        data = (SKILL / name).read_text(encoding="utf-8")
        if not all(term in data for term in terms):
            raise ValueError("缺少必要的工作流说明 " + name)
    with tempfile.TemporaryDirectory(prefix="TF 空白工作区 ") as folder:
        env = dict(
            os.environ,
            PATH=os.environ["PATH"] if os.name == "nt" else "/usr/bin:/bin:/usr/sbin:/sbin",
            TAKEFORM_HOME="unrelated",
            TAKEFORM_PYTHON="unrelated",
        )

        def run(*args):
            return sp.check_output([*CLI, *args], cwd=folder, text=True, env=env).strip()

        if run("version") != VERSION or Path(run("root")) != ROOT:
            raise ValueError("工作区与学员版本不匹配")
        for tool in ("ffmpeg", "ffprobe"):
            if not run(tool, "-version").startswith(tool + " version "):
                raise ValueError("媒体工具不可用 " + tool)
        for cmd in ("go", "pitch", "confirm", "screen", "submit", "reel"):
            run(cmd, "--help")
    print("PASS / workspace skill", VERSION, "and local media commands")


if __name__ == "__main__":
    check()
