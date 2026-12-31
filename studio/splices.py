"""Dialogue on the 48 kHz picture clock. Read the unprocessed edit before any fades."""

import hashlib
import json

import numpy as np

from . import runtime, sound
from .sound import R, n

REPORT = "cut-alerts.json"
EDGE = n(.008)
LIMIT = -32


def dialogue(cut):
    return cut.get("dialogue", cut["src"] == "host")


def check_edges(cut):
    # Dialogue processing may be disabled on a premixed host. The recorded
    # host edges still need checking, independently of the mix decision.
    return cut["src"] == "host" or dialogue(cut)


def handles(seq, cat):
    """Extra source samples outside the EDL. Never pull later dialogue forward."""
    margins = [[0, 0] for _ in seq]
    for i, right in enumerate(seq):
        if type(right.get("crossfade", False)) is not bool:
            raise ValueError("crossfade 在后段写 true 或 false")
        if not right.get("crossfade"):
            continue
        if not i or not dialogue(right) or not dialogue(seq[i - 1]):
            raise ValueError("crossfade 只放在相邻两段对白的后段")
        left = seq[i - 1]
        pre, post = n(left.get("fade_out", .006)), n(right.get("fade_in", .004))
        start = right["start"] - pre / R
        stop = left["start"] + (n(left["end"]) - n(left["at"]) + post) / R
        if (min(pre, post) < 1
                or start < max(0, cat[right["src"]].get("start", 0)) - 1e-8
                or stop > cat[left["src"]]["duration"] + 1e-8):
            raise ValueError(f'{right["at"]:.3f}s 交叉淡化缺少两侧原声余量，请缩短淡化或重选点')
        margins[i - 1][1], margins[i][0] = post, pre
    for cut, (pre, post) in zip(seq, margins):
        if pre or post:
            width = n(cut.get("fade_in", .004)) + n(cut.get("fade_out", .006))
            if width > n(cut["end"]) - n(cut["at"]):
                raise ValueError("交叉淡化侵入相邻剪口，请缩短淡化")
    return margins


def rms_db(x):
    return float(sound.db(np.sqrt(np.mean(x * x))))


def edges(x, cut, pre, post):
    """Same test in cuts, rehearsal and final mix. x includes both borrowed handles."""
    src = cut["src"]
    size = len(x) - pre - post
    for first in (True, False):
        cursor = pre if first else pre + size
        core = x[cursor:cursor + EDGE] if first else x[cursor - EDGE:cursor]
        extra = x[:pre] if first else x[cursor:]
        # A consonant in a borrowed handle can reintroduce the discarded take.
        hot = any(rms_db(extra[i:i + EDGE]) > LIMIT for i in range(0, len(extra), EDGE))
        db = rms_db(core)
        t = cut["start"] + (0 if first else size / R)
        label = "起音" if first else "尾音"
        why = "靠近有声区" if db > LIMIT else "交叉淡化带入有声区" if hot else ""
        # Quiet time on the retained side only, bounded to one second. This is
        # a listening cue, not an automatic rule about how long a pause should be.
        part = x[cursor:cursor + min(size, R)] if first else x[cursor - min(size, R):cursor][::-1]
        step = n(.005)
        ms = 0
        for i in range(0, len(part) - step + 1, step):
            if rms_db(part[i:i + step]) > -35:
                break
            ms += 5
        yield dict(at=cut["at" if first else "end"], src=src,
                   edge="start" if first else "stop", original=t,
                   edge_dbfs=round(db, 2), quiet_ms=ms, borrowed_ms=round(len(extra)*1000/R, 3),
                   alert=f"{src} {t:.3f}s {label}{why}，听原声前后余量" if why else None)


def read(source, cut, pre, post):
    length = n(cut["end"]) - n(cut["at"])
    x = sound.fetch(source, cut["start"] - pre / R, length + pre + post)
    if not np.isfinite(x).all():
        raise ValueError("对白采样无效")
    return x


def inspect(seq, cat):
    for cut, (pre, post) in zip(seq, handles(seq, cat)):
        if check_edges(cut):
            samples = read(cat[cut["src"]], cut, pre, post)
            yield from edges(samples, cut, pre, post)
            del samples


def render(seq, cat, start, stop, *, reference=None, verify=False):
    """One renderer for continuity, study and master, including fades crossing the window."""
    track = np.zeros((stop - start, 2), "f")
    issues, heard = [], set()
    for cut, (pre, post) in zip(seq, handles(seq, cat)):
        a, b = n(cut["at"]), n(cut["end"])
        lo, hi = a - pre, b + post
        left, right = max(start, lo), min(stop, hi)
        if right <= left:
            continue
        key = cut["src"]
        source = cat[key]
        if verify and key not in heard:
            if runtime.digest(source["path"]) != source["sha256"]:
                raise ValueError(f"原件已变化，请核对 {key}")
            heard.add(key)
        x = read(source, cut, pre, post)
        if reference is not None:
            reference[a:b] = x[pre:pre + b - a].mean(1)
        if check_edges(cut):
            issues.extend(r["alert"] for r in edges(x, cut, pre, post) if r["alert"])
        if dialogue(cut):
            x = sound.level(sound.lp(x, 54, "high"), -16.8)
        gain = cut.get("voice_gain")
        if gain:
            sound.shape(x[pre:pre + b - a], gain)
            x[:pre] *= sound.amp(gain[0][1])
            x[pre + b - a:] *= sound.amp(gain[-1][1])
        x *= sound.amp(cut.get("db", 0))
        # Complementary raised cosines across exactly the same span on both clips.
        sound.fade(x, cut.get("fade_in", .004) + pre/R, cut.get("fade_out", .006) + post/R)
        track[left-start:right-start] += x[left-lo:right-lo]
        del x
    return track, issues


def require_clear(alerts):
    if not isinstance(alerts, list):
        raise ValueError(f"{REPORT} 格式无效，请重新构建")
    if alerts:
        raise ValueError(f"{REPORT} 还有 {len(alerts)} 条告警。{str(alerts[0])[:120]}。"
                         "请用 cuts 重选原声剪点、复听并重建，清零后再交付")


def check_report(folder, seal=None):
    """A missing, redirected, malformed or changed report never means zero alerts."""
    path = folder / REPORT
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"缺少有效的 {REPORT}，请重新构建")
    try:
        content = path.read_bytes()
        alerts = json.loads(content.decode("utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"无法读取 {REPORT}，请重新构建") from exc
    require_clear(alerts)
    stamp = hashlib.sha256(content).hexdigest()
    if seal is not None and REPORT in seal["artifacts"] and seal["artifacts"][REPORT] != stamp:
        raise ValueError(f"{REPORT} 与验片版本不同，请重新构建")
    return stamp
