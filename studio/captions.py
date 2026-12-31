"""Keep editorial text separate from line layout. Compare against the current cut."""

from bisect import bisect_left, bisect_right
from difflib import SequenceMatcher
import unicodedata


def display(cue):
    """A break must belong to this very line. Never mutate the subtitle or SRT."""
    text = cue[2]
    if len(cue) < 4 or "break_after" not in cue[3]:
        return text  # Legacy inline | still works.
    prefix = cue[3]["break_after"]
    if (not isinstance(prefix, str) or not prefix or "|" in text
            or not text.startswith(prefix) or not text[len(prefix):].strip()):
        raise ValueError(f"{cue[0]:.3f}s 断行前缀不属于本条字幕「{text}」")
    return prefix + "|" + text[len(prefix):]


def key(text):
    return "".join(c for c in unicodedata.normalize("NFKC", text).casefold()
                   if c.isalnum())


def matches(a, b):
    return bool(a and b) and (a in b or b in a or
                              SequenceMatcher(None, a, b).ratio() >= .78)


def check(cues, mapped, *, partial=False, verified=()):
    """Flag isolated losses and adjacent overwrites, not arbitrary ASR differences."""
    for cue in cues:
        display(cue)
    if not cues or not mapped:
        return
    if not isinstance(verified, (list, tuple)) or any(
        not isinstance(v, (list, tuple)) or len(v) != 3
        or not isinstance(v[0], (float, int))
        or not all(isinstance(x, str) and x.strip() for x in v[1:])
        for v in verified
    ):
        raise ValueError("caption_verified 每条需要起秒、映射原文和回听依据")
    heard = {(t, raw) for t, raw, _ in verified}
    text = [key(c[2]) for c in cues]
    start, stop = [c[0] for c in cues], [c[1] for c in cues]
    aligned = []
    for a, b, raw in mapped:
        # Use the words in the middle of the spoken clause, not its ASR index.
        # A retimed cue often spills a few frames into the next phrase.
        lo = bisect_right(stop, a + (b - a) * .25)
        hi = bisect_left(start, b - (b - a) * .25)
        aligned.append((a, raw, key(raw), "".join(text[lo:hi]), lo, hi))

    problems = []
    for i, (at, raw, spoken, shown, lo, hi) in enumerate(aligned):
        if not spoken or matches(spoken, shown):
            continue
        if (at, raw) in heard:
            continue
        if hi == lo + 1 and any(
            0 <= j < len(text) and shown and text[j] == shown
            for j in (lo - 1, lo + 1)
        ):
            problems.append(f"{at:.3f}s 相邻字幕重复「{cues[lo][2]}」，原声候选「{raw}」")
        elif not partial and len(spoken) >= 2 and 0 < i < len(aligned) - 1:
            # Require BOTH neighbours to agree. Never force a 1:1 ASR segmentation.
            left, right = aligned[i - 1], aligned[i + 1]
            if (matches(left[2], left[3]) and matches(right[2], right[3])
                    and (not shown or shown in (left[3], right[3]))
                    and spoken not in "".join(text[left[4]:right[5]])):
                problems.append(f"{at:.3f}s 疑似漏句「{raw}」")
    if problems:
        raise ValueError("请回听并修正字幕。录音与转写不同时可逐句记录 caption_verified。"
                         + "；".join(problems[:8]))
