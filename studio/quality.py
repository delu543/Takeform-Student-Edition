"""Verify the muxed output, not the working previews."""

import math, re, subprocess as sp
from concurrent.futures import ThreadPoolExecutor
from time import monotonic
from fractions import Fraction
import numpy as np
from .scan import scan
from scipy.io import wavfile
from scipy import signal
from .runtime import ff, save, load, probe, digest, write
from .sound import n, R


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def sync(ref, mix, seq):
    checks = []
    suspect = []
    for s in seq:
        for t in np.arange(s["at"] + 0.045, s["end"] - 0.10, 1.13):
            d = min(n(0.57), n(s["end"] - t - 0.015))
            i = n(t)
            margin = min(i, n(0.08), len(mix) - i - d)
            if margin <= 0:
                continue
            a = ref[i : i + d : 4].astype(float)
            if a.std() < 0.001:
                continue
            b = mix[i - margin : i + d + margin : 4].astype(float)
            if b.std() < 1.0e-7:
                raise ValueError("主轨丢声")
            k = int(np.argmax(signal.correlate(b, a, mode="valid", method="fft")))
            offset = round((4 * k - margin) / 48, 3)
            corr = float(np.corrcoef(a, b[k : k + len(a)])[0, 1])
            row = [
                round(float(t), 3),
                offset,
                round(corr, 4) if math.isfinite(corr) else 0,
            ]
            checks.append(row)
            if abs(offset) > 5 or row[2] < 0.5:
                suspect.append(row)
    return checks, suspect


def confirm_sync(ref, encoded, suspects, seq):
    """Recheck short low-energy windows against speech within the same edit."""
    result = []
    filt = signal.butter(4, [500, 6000], fs=R, btype="bandpass", output="sos")
    for row in suspects:
        t = row[0]
        cut = next(v for v in seq if v["at"] <= t < v["end"])
        margin = n(0.11)
        i = max(margin, n(max(cut["at"], min(t - 0.78, cut["end"] - 1.92))))
        j = min(len(encoded) - margin, n(cut["end"]), i + n(1.92))
        if j <= i:
            result.append(row)
            continue
        x = signal.sosfilt(filt, ref[i:j])
        if x.std() < 0.00045 and not cut.get("dialogue", True):
            continue
        y = signal.sosfilt(filt, encoded[i - margin : j + margin])
        k = int(np.argmax(signal.correlate(y, x, mode="valid", method="fft")))
        r = (
            float(np.corrcoef(x, y[k : k + len(x)])[0, 1])
            if x.std() and y.std()
            else 0.0
        )
        if abs(k - margin) > n(0.005) or not r >= 0.5:
            result.append(row)
    return result


def splice_sync(decoded, master, seq):
    """Compare every edit to its encoded mix, including low level breaths.

    Normalise each candidate window independently. A loud adjacent syllable
    otherwise wins the correlation on a quiet cut. Silence has no measurable lag.
    """
    rows = []
    span, search = n(.18), n(.08)
    end = min(len(decoded), len(master))
    for cut in seq[1:]:
        t = cut["at"]
        at = n(t)
        a, b = max(0, at - span), min(end, at + span)
        margin = min(search, a, end - b)
        x = master[a:b].mean(axis=1).astype(float)
        row = dict(at=round(t, 6), delay_ms=None, correlation=None)
        rows.append(row)
        if not len(x) or x.std() < .0005:
            continue
        y = decoded[a-margin:b+margin].astype(float)
        energy = np.cumsum(np.r_[0., y*y])
        scale = np.sqrt(np.maximum(energy[len(x):] - energy[:-len(x)], 1e-16) * np.dot(x, x))
        score = signal.correlate(y, x, mode="valid", method="fft") / scale
        # Periodic accompaniment has alternate peaks. Prefer the true clock
        # if it already agrees within AAC loss.
        k = margin if score[margin] >= .95 else int(np.argmax(score))
        row.update(delay_ms=round((k - margin) * 1000 / R, 3),
                   correlation=round(float(score[k]), 4))
    issues = [r["at"] for r in rows if r["delay_ms"] is not None and
              (abs(r["delay_ms"]) > 5 or r["correlation"] < .78)]
    return dict(total=len(rows), quiet=sum(r["delay_ms"] is None for r in rows),
                listen=issues, results=rows)


def verify_master(decoded, master):
    """Check low energy, both join sides and the last partial window as well."""
    for i in range(0, len(master), R // 2):
        a = master[i : i + R // 2].mean(axis=1)
        b = decoded[i : i + len(a)]
        a = a[: len(b)]
        if len(a) < 256 or np.std(a) < 0.0005:
            continue
        c = float(np.sum(a * b) / max(1.0e-12, np.sqrt(np.sum(a * a) * np.sum(b * b))))
        require(c >= 0.78, f"AAC 与混音母带不符 {i/R:.2f}s")


def audio(folder, seq, warnings, target):
    movie = folder / "film.mp4"
    v = sp.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-i",
            movie,
            "-map",
            "0:a",
            "-af",
            "ebur128=peak=true:framelog=verbose",
            "-f",
            "null",
            "-",
        ],
        stderr=sp.PIPE,
        check=True,
    ).stderr.decode()
    txt = v.split("Summary:")[-1]
    write(target / "levels.txt", txt)
    integrated = float(re.search(r"I:\s+([\d.\-]+) LUFS", txt)[1])
    peak = float(re.search(r"Peak:\s+([\d.\-]+) dBFS", txt)[1])
    require(-50 < integrated and peak < 0, "成片静音、过低或削波")
    if not -19 <= integrated <= -13 or peak > -0.95:
        warnings.append(f"响度需复核 {integrated} LUFS, {peak} dBTP")
    stereo = np.frombuffer(
        sp.check_output(
            ff("-i", movie, "-map", "0:a:0", "-ac", 2, "-ar", R, "-f", "f32le", "-")
        ),
        "<f",
    ).reshape(-1, 2)
    x = stereo.mean(axis=1)
    ref = wavfile.read(folder / "reference.wav", mmap=True)[1]
    require(abs(len(ref) - len(x)) < 0.04 * R, "解码后的主轨长度不一致")
    checks, bad = sync(ref, x, seq)
    require(checks, "未找到有效的有声区")
    save(target / "sync.json", checks)
    bad = confirm_sync(ref, x, bad, seq)
    master = wavfile.read(folder / "mix.wav", mmap=True)[1]
    require(len(master) == len(ref), "混音时钟不符")
    verify_master(x, master)
    splices = splice_sync(x, master, seq)
    if splices["listen"]:
        warnings.append(f'AAC 剪口待复听 {len(splices["listen"])} 处，首处 {splices["listen"][0]:.3f}s')
    # Tiny fingerprint of the actual delivered PCM, never a listening copy.
    import hashlib

    save(
        target / "audio-hashes.json",
        [
            hashlib.sha256(stereo[i : min(i + R // 10, len(master))]).hexdigest()[:24]
            for i in range(0, len(master), R // 10)
        ],
    )
    if bad:
        warnings.append(f"{len(bad)} 处待核对的声轨时码，首处 {bad[0][0]:.3f}s")
    if sum(abs(t[1]) > 14 and t[2] > 0.65 for t in checks) > max(1, len(checks) * 0.12):
        raise ValueError("主轨存在持续偏移")
    return dict(lufs=integrated, true_peak=peak, checks=len(checks), suspect=bad, splices=splices)


def runs(x, length, fps):
    ids = np.flatnonzero(x)
    return [
        [round(g[0].item() / fps, 3), len(g)]
        for g in np.split(ids, np.where(np.diff(ids) > 1)[0] + 1)
        if len(g) >= length
    ]


def cadence(delta, fps):
    """Group repeated frames that alternate with motion on a continuous timestamp grid.

    A warning, never retime footage. Low-rate source media may be intentional.
    delta[i] compares decoded frames i-1 and i. Ignore low-contrast stills.
    """
    samples = np.asarray(delta, dtype=float)
    if len(samples) < 3:
        return []
    diffs = samples[1:-1]
    hits = 1 + np.flatnonzero(
        (diffs <= 0.16) & (samples[:-2] >= 1.25) & (samples[2:] >= 1.25)
    )
    out = []
    for cluster in np.split(hits, 1 + np.flatnonzero(np.diff(hits) > 4)):
        if len(cluster) < max(5, round(fps * 0.12)):
            continue
        lo, hi = int(cluster[0]) - 1, int(cluster[-1]) + 2
        if len(cluster) * 3.1 < hi - lo:
            continue
        out.append(
            dict(
                at=round(lo / fps, 4),
                end=round(hi / fps, 4),
                pairs=len(cluster),
                frame=int(cluster[len(cluster) // 2]),
            )
        )
    return out


def audit(folder, plan, seq, total, target=None):
    start = monotonic()
    target = target or folder
    f = folder / "film.mp4"
    v = probe(f, ("-show_chapters",))
    streams = v["streams"]
    video = next(s for s in streams if s["codec_type"] == "video")
    a = next(s for s in streams if s["codec_type"] == "audio")
    fps = plan["fps"]
    from .safe import check_format

    display = check_format(video)
    # Retain only the measured fields the producer needs. Tags may contain private data.
    media = dict(
        width=video["width"], height=video["height"],
        frames=int(video["nb_frames"]), fps=video["avg_frame_rate"],
        video=video.get("codec_name"), audio=a.get("codec_name"),
        sample_rate=int(a["sample_rate"]), channels=a["channels"],
        duration=float(v["format"]["duration"]), sar=display["sar"], dar=display["dar"],
        bytes=f.stat().st_size, video_bps=int(video.get("bit_rate", 0)),
        audio_bps=int(a.get("bit_rate", 0)),
        mb_per_min=round(f.stat().st_size * 60 * fps / total / 1e6, 2),
    )
    require(
        (
            video["width"],
            video["height"],
            int(video["nb_frames"]),
            Fraction(video["avg_frame_rate"]),
        )
        == (1080, 1920, total, fps),
        "输出规格不符",
    )
    require(
        a["channels"] == 2
        and a["sample_rate"] == "48000"
        and abs(float(a["duration"]) - total / fps) < 0.03,
        "声音时长或格式异常",
    )
    require(abs(float(a.get("start_time", 0))) < 0.005, "声轨起点偏移")
    require(len(v["chapters"]) == len(plan["scenes"]), "章节数量错误")
    pts = np.fromstring(
        sp.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_entries",
                "packet=pts",
                "-of",
                "csv=p=0",
                f,
            ]
        ),
        sep="\n",
    )
    require(
        len(pts) == total
        and max(
            abs(
                np.sort(pts) * float(Fraction(video["time_base"]))
                - np.arange(total) / fps
            )
        )
        < 0.0002,
        "画面时间戳不连续",
    )
    # Detect a timestamp discontinuity even if it was compensated at the tail.
    stamps = np.fromstring(
        sp.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "a:0",
                "-show_entries",
                "packet=pts",
                "-of",
                "default=nw=1:nk=1",
                f,
            ]
        ),
        sep="\n",
    )
    require(
        len(stamps) > 1
        and np.all(
            np.abs(np.diff(stamps) * float(Fraction(a["time_base"])) - 1024 / R) < 1 / R
        ),
        "AAC 时间戳不连续",
    )
    # Keep ASR word margins as candidates for listening, not hard errors.
    vw, aw = [], []
    with ThreadPoolExecutor(3) as pool:
        sound = pool.submit(audio, folder, seq, aw, target)
        sha = pool.submit(digest, f)
        video = scan(folder, plan, total, vw, target)
        if (folder / "overlap.json").is_file():
            video["text_overlap"] = load(folder / "overlap.json")
        data = dict(
            video=video,
            media=media,
            display=display,
            audio=sound.result(),
            warnings=vw + aw,
            sha256=sha.result(),
            seconds=round(monotonic() - start, 3),
        )
    save(target / "qc.json", data)
    return data
