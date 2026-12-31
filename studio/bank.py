"""Shared, content-pinned acoustic recordings. Also imported by CLT Python 3.9."""

from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
from urllib.parse import quote

INDEX = Path(__file__).with_name("instruments.json")
CATALOG = json.loads(INDEX.read_text())


def location(root, row):
    source, voice, _, path, sha = row
    name = "LICENSE" if voice == "license" else Path(path).name
    return root / "instruments" / source / sha / name


def provision(root, fetch):
    def install(row):
        meta = CATALOG["sources"][row[0]]
        url = "https://raw.githubusercontent.com/{repo}/{rev}/".format(**meta)
        fetch(url + quote(row[3]), location(root, row), row[4])

    with ThreadPoolExecutor(5) as pool:
        list(pool.map(install, CATALOG["samples"]))
    print("已核验乐器单音与许可", len(CATALOG["samples"]), flush=True)


def verified(root, row):
    file = location(root, row)
    if not file.is_file() or file.is_symlink() or sha256(file.read_bytes()).hexdigest() != row[4]:
        raise ValueError(f"采样缺失或已变 {file.name}，请核对运行库并重跑安装")
    return file


def inventory(root):
    notes = {}
    for row in CATALOG["samples"]:
        verified(root, row)
        if row[1] != "license":
            notes.setdefault(row[1], []).append(row[2])
    return notes


def credits(sources):
    return [
        "{title} · {license} · https://github.com/{repo}/tree/{rev}".format(
            **CATALOG["sources"][key]
        )
        for key in sorted(sources)
    ]
