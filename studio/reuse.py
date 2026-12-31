"""Find previous uses of a plate without sharing episodes, pictures or creative choices."""

from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
from urllib.parse import urlsplit, parse_qsl, urlencode

from .images import imread
import cv2 as cv
import numpy as np

from .project import checked
from .runtime import digest, ff, load, save


def token(value):
    return sha256(value.encode()).hexdigest()


def locator(url):
    if not url:
        return ""
    page = urlsplit(url)
    domain = (page.hostname or "").lower().removeprefix("www.")
    path = page.path.rstrip("/")
    if not domain or (not path and not page.query):
        return ""
    # Stable numeric media IDs survive a translated slug. Keep identity-bearing query keys.
    if domain == "mixkit.co" and (match := re.fullmatch(r"/free-stock-video/[^/]+-(\d+)", path)):
        return token("mixkit/video/" + match[1])
    query = sorted((k, v) for k, v in parse_qsl(page.query, keep_blank_values=True)
                   if not k.lower().startswith("utm_") and k.lower() not in ("fbclid", "gclid"))
    return token(domain + path + "?" + urlencode(query))


def visual(frame):
    if frame.std() < 8:
        return ""
    transform = cv.dct(frame.astype(np.float32))[:8, :8].ravel()[1:]
    return np.packbits(transform > np.median(transform)).tobytes().hex()


def sample(path, duration):
    """Downscale inside the decoder. A few evenly spaced reads bound long media work."""
    def decode(offset, filters, count):
        args = ff("-threads", 2, "-protocol_whitelist", "file,pipe", "-ss", offset,
                  "-i", path, "-an", "-vf", filters + "scale=32:32:flags=area,format=gray",
                  "-frames:v", count, "-f", "rawvideo", "pipe:1")
        data = subprocess.check_output(args, stderr=subprocess.DEVNULL, timeout=25)
        return [visual(x) for x in np.frombuffer(data, np.uint8).reshape(-1, 32, 32)]

    if path.suffix.lower() == ".svg":
        # Only simple, local path art. No scripts, references or outside resources.
        from .vector import svg
        markup = path.read_text()
        if re.search(r"<!DOCTYPE|href|url\(|<script|<image|<foreignObject", markup, re.I):
            return []
        try:
            pic = svg(markup, 128, 128)
        except (RuntimeError, ValueError):
            return []
        # The silhouette also carries information when all fills are the same.
        gray = cv.cvtColor(pic, cv.COLOR_BGRA2GRAY).astype("f")
        gray = 255 - (255-gray) * (pic[:, :, 3]/255)
        values = [visual(cv.resize(gray, (32, 32), interpolation=cv.INTER_AREA))]
    elif duration <= .1:
        pic = imread(str(path), cv.IMREAD_REDUCED_GRAYSCALE_2)
        values = [visual(cv.resize(pic, (32, 32), interpolation=cv.INTER_AREA))] if pic is not None else []
    elif duration <= 75:
        rate = min(2, 28/duration)
        values = decode(0, f"fps={rate:.6f}:round=up,", 28)
    else:
        values = [h for i in range(12) for h in decode(duration*(i+.5)/12, "", 1)]
    return list(dict.fromkeys(h for h in values if h))


def select(plan, cat, keys=()):
    """Follow printed/derived inputs, exclude the presenter, music and unpicked options."""
    todo = list(keys)
    if not todo:
        todo.extend(r["src"] for s in plan.get("scenes", []) for r in s.get("layers", [])
                    if "src" in r)
        todo.extend(r["src"] for r in plan.get("cuts", []))
        todo.extend(plan.get("references", []))
        todo.extend(k for s in plan.get("scenes", []) for k in s.get("references", []))
    sets = {s["id"]: s for s in plan.get("sets", [])}
    picked, seen = {}, set()
    while todo:
        key = todo.pop()
        if key == "host" or key in seen:
            continue
        seen.add(key)
        if key in sets:
            todo.extend(sets[key].get("assets", []))
            if key not in cat:
                continue
        row = cat[key]
        todo.extend(row.get("derived", []))
        if (row["kind"] in ("video", "image") and not row.get("recipe")
                and row["sha256"] != cat.get("host", {}).get("sha256")):
            picked[key] = row
    return picked


def describe(row, cache, *, within=None):
    sha = row["sha256"]
    path = Path(row["path"])
    if not re.fullmatch("[0-9a-f]{64}", sha):
        raise ValueError("无效的素材摘要")
    entry = dict(sha=sha, url=locator(row.get("url")), frames=[])
    if cache.get(sha):
        entry["frames"] = cache[sha]
    elif (path.is_absolute() and (within is None or path.is_relative_to(within))
          and path.resolve() == path and path.is_file()
          and not row.get("recipe") and digest(path) == sha):
        try:
            entry["frames"] = cache[sha] = sample(path, row.get("duration", 0))
        except (subprocess.SubprocessError, ValueError, OSError):
            pass
    return entry


def released(p, cache, skip):
    """Only sealed selections count. Never crawl a sibling's raw footage or drafts."""
    lost = 0
    history = {}
    releases = 0
    for marker in sorted(p.parent.glob("*/builds/*/released.json")):
        folder, episode = marker.parent, marker.parents[2]
        if episode == skip or marker.resolve() != marker:
            continue
        try:
            file = folder / "sources.json"
            if file.resolve() != file:
                raise ValueError("历史目录重定向")
            sources = load(file)
            # delivery._build stores only the recursively resolved, actually used catalog.
            rows = select({}, sources, sources.keys())
            saved = folder / "plate-index.json"
            if saved.is_file() and saved.resolve() == saved:
                for record in read_history(saved):
                    if record["episode"] == token(episode.name) and record["frames"]:
                        cache.setdefault(record["sha"], record["frames"])
            batch = []
            for row in rows.values():
                record = describe(row, cache, within=episode)
                batch.append(dict(episode=token(episode.name), **record))
            releases += 1
            for record in batch:
                history[identity(record)] = record
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            lost += 1
    return history, releases, lost


def identity(row):
    return row["episode"], row["sha"], row["url"]


def read_history(file):
    copied = load(file)
    if copied.get("schema") != "takeform-plates-1":
        raise ValueError("请使用 reuse 导出的指纹文件")
    records = copied["records"]
    for r in records:
        if (set(r) != {"episode", "sha", "url", "frames"}
                or not all(re.fullmatch("[0-9a-f]{64}", r[k]) for k in ("episode", "sha"))
                or (r["url"] and not re.fullmatch("[0-9a-f]{64}", r["url"]))
                or len(r["frames"]) > 28
                or not all(re.fullmatch("[0-9a-f]{16}", h) for h in r["frames"])):
            raise ValueError("请核实素材指纹版本与完整性")
    return records


def similar(now, old):
    """Multiple *ordered* hits for footage. A single still needs a tighter match."""
    a, b = now["frames"], old["frames"]
    if not a or not b:
        return 0
    if min(len(a), len(b)) == 1:
        return int(any((int(i, 16) ^ int(j, 16)).bit_count() <= 4 for i in a for j in b))
    cursor = hits = 0
    for left in a:
        for pos in range(cursor, len(b)):
            if (int(left, 16) ^ int(b[pos], 16)).bit_count() <= 8:
                hits += 1
                cursor = pos+1
                break
    return hits if hits >= min(3, len(a), len(b)) else 0


def compare(current, history, *, local=False):
    for key, row in current.items():
        for other in history:
            reason, evidence = "", 0
            if row["sha"] == other["sha"]:
                reason = "same_file"
            elif row["url"] and row["url"] == other["url"]:
                reason = "same_source"
            elif (evidence := similar(row, other)):
                reason = "similar_picture"
            if reason:
                yield dict(src=key, reason=reason, earlier=other["episode"] if local else other["episode"][:12],
                           frames_matched=evidence)


def within(plan, cat, current):
    """Track repeated assets across scenes, including aliases and derived inputs."""
    seen, warnings = {}, []
    for i, scene in enumerate(plan.get("scenes", [])):
        if "at" not in scene:
            continue
        refs = list(scene.get("references", []))
        refs.extend(layer["src"] for layer in scene.get("layers", []) if "src" in layer)
        # A reference and its rendered layer are a single use. Never infer a
        # time for an unplaced global reference or a mere catalog alternative.
        todo = refs[:]
        visited = set()
        while todo:
            key = todo.pop()
            if key in visited or key == "host":
                continue
            visited.add(key)
            todo.extend(cat.get(key, {}).get("derived", []))
            if key not in current and not cat.get(key, {}).get("recipe"):
                continue
            item = current.get(key) or dict(sha=cat[key]["sha256"], url="", frames=[])
            match = next(compare({key: item}, reversed(seen.values()), local=True), None)
            if match:
                last = seen[match["earlier"]]
                if last["scene"] != i:
                    warnings.append(dict(at=scene["at"], previous=last["at"],
                                         src=key, other=last["src"], reason=match["reason"]))
            seen[key] = dict(item, at=scene["at"], scene=i, src=key, episode=key)
    return warnings


def inspect(project, keys=(), *, history=None, export=None, detail=False, candidate=None):
    p, _ = checked(project)
    cache_file = p / "cache" / "plate-prints-v1.json"
    try:
        cache = load(cache_file)
    except (OSError, ValueError):
        cache = {}
    if not isinstance(cache, dict):
        cache = {}
    before = cache.copy()
    archive, releases, lost = released(p, cache, None if export else p)
    history_file = history or p.parent / "previous-media.json"
    if history or history_file.is_file():
        for row in read_history(history_file):
            if row["episode"] != token(p.name) or export:
                archive.setdefault(identity(row), row)
    from . import repertoire

    plan, cat = load(p / "edit.json"), load(p / "sources.json")
    bundle = dict(schema="takeform-plates-1", records=list(archive.values())) if export else None
    music = repertoire.inspect(p, plan, cat, history=history, export=bundle, keys=keys)
    if export:
        # Never overwrite an existing file and never write a project/media path.
        with Path(export).open("x", encoding="utf-8") as f:
            json.dump(bundle, f)
    chosen = select(plan, cat, keys)
    current = {key: describe(row, cache) for key, row in chosen.items()}
    if candidate is not None:
        save(candidate / "plate-index.json", dict(schema="takeform-plates-1",
             records=[dict(episode=token(p.name), **entry) for entry in current.values()]))
    if cache != before:
        save(cache_file, cache)
    prior = [r for r in archive.values() if r["episode"] != token(p.name)]
    matches = list(compare(current, prior))
    repeats = within(plan, cat, current) if not keys else []
    return dict(selected=len(current), releases=releases, skipped_releases=lost,
                music=music, within=repeats if detail or candidate else repeats[:8],
                within_count=len(repeats),
                earlier_episodes=len({r["episode"] for r in prior}), earlier_assets=len(prior),
                earlier_visual=sum(bool(r["frames"]) for r in prior),
                current_without_frames=[k for k, v in current.items() if not v["frames"]],
                matches=matches if detail or candidate else matches[:8], match_count=len(matches),
                **({"exported": len(archive)} if export else {}))
