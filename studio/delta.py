"""Bound a local recheck with packet hashes, not the editor's claims."""

from collections import defaultdict
from fractions import Fraction
import json
import math
import subprocess


def packets(path):
    # Preserve decoding order. Include time bases, colour, extradata and packet timing.
    data = json.loads(
        subprocess.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_streams",
                "-show_packets",
                "-show_data_hash",
                "sha256",
                "-show_entries",
                "packet=stream_index,pts,dts,duration,flags,data_hash",
                "-of",
                "json",
                path,
            ],
            timeout=90,
        )
    )
    streams = [s for s in data["streams"] if s["codec_type"] in ("video", "audio")]
    if len(streams) != 2 or {s["codec_type"] for s in streams} != {"video", "audio"}:
        raise ValueError("音画流数量异常")
    rows = defaultdict(list)
    for packet in data["packets"]:
        rows[packet["stream_index"]].append(packet)
    result = {}
    for s in streams:
        values = rows[s["index"]]
        if (
            not values
            or not s.get("extradata_hash")
            or any(
                not v.get("data_hash") or not {"pts", "dts", "duration"} <= v.keys()
                for v in values
            )
        ):
            raise ValueError("缺少压缩流指纹或时序")
        # Rate varies with local complexity. Stream configuration must stay fixed.
        s.pop("bit_rate", None)
        result[s["codec_type"]] = (s, values)
    return result


def diff(before, after, fps, total):
    if before["audio"] != after["audio"]:
        raise ValueError("音轨或同步关系变化")
    return video_diff(before["video"], after["video"], fps, total)


def video_diff(before, after, fps, total):
    a, left = before
    b, right = after
    if a != b or len(left) != total or len(right) != total:
        raise ValueError("视频参数或帧数变化")
    unit = Fraction(a["time_base"]) * fps
    dirty, boundaries = [], [0]
    for i, (v, w) in enumerate(zip(left, right)):
        if i and "K" in v["flags"] and v == w:
            boundaries.append(i)
        if v != w:
            dirty.append(i)
    if not dirty:
        raise ValueError("未发现画面改动")
    # A changed reference can affect later B and P pictures. Review each touched
    # group in full through the next shared random access point.
    touched = set(dirty)
    ranges = []
    for lo, hi in zip(boundaries, boundaries[1:] + [total]):
        if touched.isdisjoint(range(lo, hi)):
            continue
        pts = [int(v["pts"]) * unit for part in (left, right) for v in part[lo:hi]]
        if min(pts) < 0 or max(pts) >= total:
            raise ValueError("帧时序异常")
        ranges.append([math.floor(min(pts)), math.ceil(max(pts)) + 1])
    return len(dirty), merge(ranges)


def merge(ranges):
    result = []
    for x, y in sorted(ranges):
        if result and x <= result[-1][1]:
            result[-1][1] = max(y, result[-1][1])
        else:
            result.append([x, y])
    return result


def listening(previous, current, seconds):
    """Compare actual decoder output too. Matching compressed packets after
    an edit need not yield identical samples in a stateful AAC decoder.
    """

    def prints(path):
        text = subprocess.check_output(
            [
                "ffmpeg",
                "-nostdin",
                "-v",
                "error",
                "-i",
                path / "film.mp4",
                "-map",
                "0:a:0",
                "-ac",
                "2",
                "-af",
                "aresample=48000,asetnsamples=n=24000:p=0",
                "-c:a",
                "pcm_f32le",
                "-f",
                "framehash",
                "-",
            ],
            text=True,
            timeout=90,
        )
        return [row for row in text.splitlines() if row and not row.startswith("#")]

    left, right = prints(previous), prints(current)
    if len(left) != len(right) or len(left) < math.floor(seconds * 2):
        return [[0, seconds]]
    return merge(
        [
            [max(0, i / 2 - 1), min(seconds, i / 2 + 1.5)]
            for i, (a, b) in enumerate(zip(left, right))
            if a != b
        ]
    )
