"""One audio clock. Process only dialogue, leave pre-mixed films in stereo."""

import subprocess as sp
import math, re
from math import cos
import numpy as np
from scipy import signal as sig, ndimage as ndi
from scipy.io import wavfile
from .runtime import ff, save, seek

R = 48000


def n(t):
    return round(t * R)


def db(x):
    return 20 * np.log10(np.maximum(0.0000001, x))


def amp(db):
    return 10 ** (db / 20)


def lp(x, f, kind="low", order=2):
    return sig.sosfiltfilt(
        sig.butter(order, f, kind, fs=R, output="sos"), x, axis=0
    ).astype("f")


def eq(x, f, q, d):
    w = 2 * np.pi * f / R
    z = math.sin(w) / (2 * q)
    h = amp(d / 2)
    return sig.lfilter(
        [1 + z * h, -2 * cos(w), 1 - z * h],
        [1 + z / h, -2 * cos(w), 1 - z / h],
        x,
        axis=0,
    ).astype("f")


def fade(x, front, back):
    for b, t in [(x, front), (x[::-1], back)]:
        l = min(len(x), n(t))
        if l:
            b[:l] *= np.sin(np.linspace(0, np.pi / 2, l, dtype="f")[:, None]) ** 2
    return x


def levels(x):
    l = len(x) // 960
    if not l:
        return np.array([float(db((x**2).mean() ** 0.5))])
    return db(np.sqrt(np.mean(x[: l * 960].reshape(l, -1) ** 2, axis=1)))


def follow(x, g):
    for a in range(0, len(x), 96000):
        b = min(len(x), a + 96000)
        k = np.interp((np.arange(a, b) + 0.5) / 960 - 0.5, np.arange(len(g)), g)
        x[a:b] *= amp(k).astype("f")[:, None]


def shape(x, marks):
    for (a, va), (b, vb) in zip(marks, marks[1:]):
        assert b >= a, (a, b)
        l = x[n(a) : n(b)]
        l *= amp(np.linspace(va, vb, len(l), endpoint=False, dtype="f"))[:, None]


def fetch(source, t, length):
    # Pad only the part before speech exists. Never subtract the delay again at each cut.
    first = source.get("start", 0)
    lead = min(length, max(0, n(first - t)))
    buf = np.zeros((length, 2), "f")
    if lead == length:
        return buf
    data = sp.check_output(
        ff(
            "-ss",
            seek(source, max(t, first)),
            "-i",
            source["path"],
            "-map",
            "0:a:0",
            "-t",
            (length - lead) / R,
            "-ac",
            2,
            "-ar",
            R,
            "-f",
            "f32le",
            "-",
        )
    )
    x = np.frombuffer(data, "<f").reshape(-1, 2)[: length - lead]
    if length - lead - len(x) > n(0.12):
        raise ValueError("音频缺失，请核实原始音视频偏移和尾帧")
    buf[lead : lead + len(x)] = x
    return buf


def level(x, target):
    env = ndi.gaussian_filter1d(ndi.maximum_filter1d(levels(x), 20), 10)
    ref = np.percentile(env, 74)
    if ref < -52:
        ref = np.max(env)
    if ref > -60:
        x *= amp(np.clip(target - ref, -25, 22))
        follow(x, np.clip((ref - env) * 0.49, -4, 2))
    return x


def rhythm(voice, bed):
    """Measure 100 ms windows before limiting. Rank listening points, never retime speech."""
    def windows(x):
        env = levels(x)
        return db(np.sqrt(ndi.uniform_filter1d(amp(env) ** 2, 5, mode="nearest")))

    dry, extra = windows(voice), windows(bed)
    audible = (dry > -38) & (extra > -46)
    relative = extra - dry
    candidates = np.flatnonzero(audible & (relative > -8))
    listen = []
    for i in candidates[np.argsort(-relative[candidates])]:
        if all(abs(i / 50 - t) >= 3 for t in listen):
            listen.append(float(i / 50))
            if len(listen) == 3:
                break
    # Report changes, not a required spread. Silence-only work has no false peaks.
    contrast = []
    if len(extra) >= 50:
        energy = ndi.uniform_filter1d(np.maximum(extra, -60), 25)
        change = energy[25:] - energy[:-25]
        # Opening/closing fades are expected. Surface interior jumps first.
        times = (np.arange(len(change)) + 12) / 50
        edge = (times < 1.) | (times > len(voice) / R - 1.)
        for i in np.lexsort((-abs(change), edge)):
            if len(contrast) == 3:
                break
            if abs(change[i]) < 8:
                continue
            at = (i + 12) / 50
            if all(abs(at - t) >= 3 for t, _ in contrast):
                contrast.append([float(at), round(float(change[i]), 1)])
    return dict(listen=listen, bed_change_db=contrast)


def mix(plan, cat, seq, folder, project=None):
    from .splices import REPORT, render

    length = n(seq[-1]["end"])
    reference = np.zeros(length, "f")
    voice, issues = render(seq, cat, 0, length, reference=reference)
    wavfile.write(folder / "reference.wav", R, reference)
    wavfile.write(folder / "voice.wav", R, voice)
    bed = np.zeros_like(voice)
    for role in ("music", "effects"):
        for item in plan[role]:
            a, b = n(item["at"]), n(item["end"])
            x = fetch(cat[item["src"]], item.get("offset", 0), b - a)
            if role == "music":
                x = lp(x, 38, "high")
                mid = x.mean(1)[:, None]
                x += eq(eq(mid, 1730, 0.67, -3.4), 410, 1, -1.55) - mid
                level(x, item.get("db", -25.8))
            else:
                x *= amp(np.clip(item.get("db", -23.0) - db(abs(x).max()), -48, 30))
            x *= np.sqrt(
                1 + np.array([-1, 1]) * np.clip(item.get("pan", 0), -0.99, 0.99)
            )
            if "gain" in item:
                shape(x, item["gain"])
            fade(
                x,
                item.get("fade_in", 0.24 if role == "music" else 0.002),
                item.get("fade_out", 0.6 if role == "music" else 0.025),
            )
            bed[a:b] += x
        if role == "music":
            pulse = ndi.gaussian_filter1d(ndi.maximum_filter1d(levels(voice), 10), 5)
            follow(bed, np.clip((-20 - pulse) * 0.63, -4.3, 2.5))
    sample_credits = []
    if plan.get("score"):
        from .arrange import Band
        from .bank import credits
        from .techniques import extension, beats

        if project is None:
            raise ValueError("自定义配乐需本期工程")
        ref = voice.view()
        ref.flags.writeable = False
        band = Band(bed, ref)
        extension(project, "score.py")[plan["score"]](
            bed,
            dict(
                rate=R,
                voice=ref,
                band=band,
                project=project,
                plan=plan,
                beats=beats(plan, cat, seq),
            ),
        )
        if bed.shape != voice.shape or not np.isfinite(bed).all():
            raise ValueError("自定义配乐损坏")
        sample_credits = credits(band.sources)
        del band
    from .blocking import gain

    gain(bed, R, plan.get("scenes", []))
    for start, stop in plan["silence"]:
        a, b = n(start), n(stop)
        fade(bed[max(0, a - n(0.09)) : a], 0, 0.09)
        bed[a:b] = 0
        fade(bed[b : b + n(0.12)], 0.12, 0)
    for s in seq:
        if not s.get("dialogue", s["src"] == "host") and s.get("clean", True):
            a, b = n(s["at"]), n(s["end"])
            fade(bed[max(0, a - n(0.09)) : a], 0, 0.09)
            bed[a:b] = 0
            fade(bed[b : b + n(0.09)], 0.09, 0)
    cues = rhythm(voice, bed)
    voice += bed
    del bed
    # Measure integrated programme loudness before a single conservative gain change.
    # Never rewrite the speaker's dynamics to hit a number.
    measure = sp.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-f",
            "f32le",
            "-ar",
            str(R),
            "-ac",
            "2",
            "-i",
            "-",
            "-af",
            "ebur128=framelog=verbose",
            "-f",
            "null",
            "-",
        ],
        input=memoryview(voice).cast("B"),
        stdout=sp.DEVNULL,
        stderr=sp.PIPE,
        check=True,
    )
    pre = float(
        re.search(
            r"I:\s+([\d.\-]+) LUFS", measure.stderr.decode().split("Summary:")[-1]
        )[1]
    )
    change = float(np.clip(plan.get("lufs", -16) - pre, -6, 5)) if pre > -55 else 0.0
    save(folder / "master.json", dict(before=pre, gain_db=change, rhythm=cues,
                                      sample_credits=sample_credits))
    voice *= amp(change)
    mx = ndi.maximum_filter1d(abs(voice).max(1), 683)
    voice *= ndi.uniform_filter1d(np.minimum(1, 0.775 / np.maximum(mx, 0.001)), 419)[
        :, None
    ]
    if not np.isfinite(voice).all():
        raise ValueError("混音错误")
    wavfile.write(folder / "mix.wav", R, voice)
    save(folder / REPORT, issues)
