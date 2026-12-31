"""Check the exact Git index before committing. No reading of episode files."""

import re, subprocess as sp
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def git(*args):
    return sp.check_output(["git", *args], cwd=ROOT)


def allowed(p):
    if p in {
        "takeform",
        "README.md",
        ".gitignore",
        "requirements.txt",
        "requirements.lock",
        "studio/fonts.json",
        "studio/instruments.json",
        "START.md",
        "TESTING.md",
        "portable.lock",
        "windows.lock",
        "takeform.ps1",
        ".github/workflows/windows.yml",
        ".github/workflows/portable.yml",
        ".gitattributes",
        "portable.sh",
        "portable.ps1",
        ".githooks/pre-commit",
    }:
        return True
    if p.startswith("skills/takeform/"):
        return p == "skills/takeform/scripts/takeform" or Path(p).suffix in {
            ".md",
            ".yaml",
        }
    return p.startswith(("tools/", "studio/", "tests/")) and Path(p).suffix in {
        ".py",
        ".mm",
        ".metal",
        ".wgsl",
        ".m",
        ".html",
        ".zsh",
    }


def inspect():
    count = 0
    size = 0
    patterns = [
        rb"/Us" + rb"ers/[^/]+/",
        rb"/var/fol" + rb"ders/",
        rb"/(?:private/)?tm" + rb"p/[^\s]+/",
        rb"/ho" + rb"me/[^/\s]+/",
        rb"[A-Za-z]:\\Us" + rb"ers\\[^\s\\]+\\",
        rb"gh[pousr]_[A-Za-z0-9]{25,}",
        rb"github_pat_[A-Za-z0-9_]{30,}",
        rb"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----",
        rb"sk-[A-Za-z0-9_-]{25,}",
        rb'(?i)(?:api_key|password|access_token)\s*=\s*["\x27][^"\x27]{8,}',
        rb"(?i)https?://[^/\s]+:[^/\s]+@",
        rb"data:(?:audio|image|video)/[^,]+;base64,[A-Za-z0-9+/]{100,}",
    ]
    for line in git("ls-files", "-s", "-z").split(b"\0"):
        if not line:
            continue
        entry, raw = line.split(b"\t", 1)
        mode, sha, stage = entry.split()
        name = raw.decode("utf-8")
        if stage != b"0" or mode not in (b"100644", b"100755") or not allowed(name):
            raise SystemExit("Blocked file type or mode: " + name)
        if int(git("cat-file", "-s", sha)) > 256 * 1024:
            raise SystemExit("Oversized file: " + name)
        content = git("cat-file", "blob", sha)
        content.decode("utf-8")
        if b"\0" in content or any(re.search(q, content) for q in patterns):
            raise SystemExit("Inspect for private data: " + name)
        count += 1
        size += len(content)
    if not count or size > 2 * 1024 * 1024:
        raise SystemExit("Inspect repository size.")
    print(f"Index checked: {count} text files, {size:,} bytes.")


if __name__ == "__main__":
    inspect()
