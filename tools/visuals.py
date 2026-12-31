"""Pinned visual dependencies. Uses only CLT Python 3.9 and the bootstrap fetcher."""

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import subprocess as sp
import tempfile
from urllib.parse import quote

INDEX = Path(__file__).resolve().parents[1] / "studio/fonts.json"
BLENDER = (
    "https://download.blender.org/release/Blender4.5/blender-4.5.9-macos-arm64.dmg"
)
SHA = "e3a3d7aac381fb4e4d05197f99cd8899484d7e8bc4497c134066e6733f372238"
EXE = "Blender.app/Contents/MacOS/Blender"


def fonts(root, fetch):
    manifest = json.loads(INDEX.read_text())
    rev = manifest["revision"]
    source = "https://raw.githubusercontent.com/google/fonts/" + rev + "/ofl/"

    def family(row):
        folder, name = row["path"].split("/")
        dest = root / "fonts" / rev / name
        fetch(
            source + folder + "/OFL.txt",
            dest.parent / (folder + "-OFL.txt"),
            row["license"],
        )
        fetch(source + quote(row["path"]), dest, row["font"])

    with ThreadPoolExecutor(3) as pool:
        list(pool.map(family, manifest["families"].values()))
    print("已核验字体及逐家族 OFL 文本", len(manifest["families"]), flush=True)


def renderer(root, fetch):
    bundle = root / "blender-4.5.9"
    binary = bundle / EXE
    if not binary.is_file():
        # Keep the user's /Applications and Blender preferences untouched.
        print("正在安装独立 Blender 4.5.9 LTS", flush=True)
        with tempfile.TemporaryDirectory(dir=root) as folder:
            folder = Path(folder)
            mount = folder / "vol"
            dmg = folder / "blender.dmg"
            fetch(BLENDER, dmg, SHA, 308250229)
            sp.run(
                [
                    "/usr/bin/hdiutil",
                    "attach",
                    "-readonly",
                    "-nobrowse",
                    "-quiet",
                    "-mountpoint",
                    mount,
                    dmg,
                ],
                check=True,
            )
            try:
                sp.run(
                    [
                        "/usr/bin/ditto",
                        mount / "Blender.app",
                        folder / "bundle/Blender.app",
                    ],
                    check=True,
                )
            finally:
                sp.run(["/usr/bin/hdiutil", "detach", "-quiet", mount], check=True)
            (folder / "bundle").rename(bundle)
    version = sp.check_output([binary, "--version"], text=True).splitlines()[0]
    if not version.startswith("Blender 4.5.9 "):
        raise ValueError("本地 Blender 版本与清单不符，保留原件")
    print(version, flush=True)
