"""Compare music decisions locally. Never share tracks, prompts, or edit plans."""

import re
from pathlib import Path
from .runtime import digest, load
from .reuse import token, locator


def track(item):
    if not re.fullmatch(r"[0-9a-f]{64}", item["sha256"]):
        raise ValueError("无效的音源摘要")
    return dict(sha=item["sha256"], url=locator(item.get("url")))


def records(p, skip, history):
    """Read only released cue lists and catalog fingerprints. Never open older audio."""
    saved, missed, releases = set(), 0, 0
    for marker in sorted(p.parent.glob("*/builds/*/released.json")):
        episode, folder = marker.parents[2], marker.parent
        if episode == skip or marker.resolve() != marker:
            continue
        try:
            edition = token(episode.name)
            paths = [folder / k for k in ("edit.json", "sources.json")]
            if any(f.resolve() != f for f in paths):
                raise ValueError("历史目录重定向")
            plan, cat = map(load, paths)
            uses = [track(cat[c["src"]]) for c in plan.get("music", [])]
            script = folder / "score.py"
            if plan.get("score") and script.is_file() and script.resolve() == script:
                saved.add((edition, "script", digest(script), ""))
            saved.update((edition, "track", v["sha"], v["url"]) for v in uses)
            releases += 1
        except (OSError, KeyError, AttributeError, TypeError, ValueError):
            missed += 1
    if history:
        data = load(history)
        if (not isinstance(data, dict) or data.get("schema") != "takeform-plates-1"
                or not isinstance(data.get("music", []), list)):
            raise ValueError("请使用 reuse 导出的指纹文件")
        for r in data.get("music", []):
            if (not isinstance(r, list) or len(r) != 4 or r[1] not in ("track", "script")
                    or not all(isinstance(v, str) for v in r)
                    or not all(re.fullmatch("[0-9a-f]{64}", v) for v in (r[0], r[2]))
                    or r[3] and not re.fullmatch("[0-9a-f]{64}", r[3])):
                raise ValueError("历史配乐指纹不完整")
            saved.add(tuple(r))
    return sorted(saved), releases, missed


def inspect(p, plan, cat, *, history=None, export=None, keys=()):
    history = Path(history) if history else p.parent / "previous-media.json"
    rows, seen, lost = records(p, None if export is not None else p,
                               history if history.exists() else None)
    if export is not None:
        export["music"] = rows
    prior = [r for r in rows if r[0] != token(p.name)]
    # Optional auditions do not become part of the next delivery or its index.
    cues = ([dict(src=k, at=None) for k in keys if cat[k]["kind"] == "audio"]
            if keys else sorted(plan.get("music", []), key=lambda v: v["at"]))
    matches, returns, played = [], [], {}
    for cue in cues:
        src, at = cue["src"], cue["at"]
        item = track(cat[src])
        for other, kind, sha, url in prior:
            if kind != "track":
                continue
            if sha == item["sha"]:
                reason = "same_file"
            elif url and url == item["url"]:
                reason = "same_page"
            else:
                continue
            matches.append(dict(src=src, at=at, earlier=other[:12], reason=reason))
        if keys:
            continue
        last = played.get(item["sha"])
        if last is not None:
            # A contiguous extension with a continuous source clock isn't a restart.
            jump = last.get("offset", 0) + last["end"] - last["at"] - cue.get("offset", 0)
            if abs(at-last["end"]) > .001 or abs(jump) > .001:
                returns.append(dict(src=src, at=at, previous=last["at"],
                                    source_jump=round(jump, 3)))
        played[item["sha"]] = cue
    score = p / "scenes/score.py"
    if not keys and plan.get("score") and score.is_file() and score.resolve() == score:
        sha = digest(score)
        for other, kind, value, _ in prior:
            if kind == "script" and value == sha:
                matches.append(dict(at=0., earlier=other[:12], reason="same_script"))
    return dict(cues=len(cues), earlier=len(prior), releases=seen, skipped_releases=lost,
                matches=matches, returns=returns,
                blocked=sorted({q["src"] for q in matches if q["reason"] == "same_file"}))


def require_fresh(report):
    if report["blocked"]:
        raise ValueError("配乐与其他期已交付的音源完全相同，请换曲后再构建 " +
                         ", ".join(report["blocked"]))
