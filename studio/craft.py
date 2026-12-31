"""Read-only diagnostics for a finished Takeform build. No media or transcript export."""

from pathlib import Path
import json

from .images import imread
import cv2 as cv
import numpy as np
from scipy import signal
from scipy.io import wavfile


def spans(events, minimum=0.0):
    """Merge touching half-open windows, keeping the original sample clock."""
    result = []
    for a, b in sorted(events):
        if result and a <= result[-1][1] + 1e-6:
            result[-1][1] = max(result[-1][1], b)
        else:
            result.append([a, b])
    return [[round(x, 3), round(y, 3)] for x, y in result if y - x >= minimum - 1e-6]


def pulse(x):
    """Seek repeated low attacks over several beats, not just a high level."""
    x = np.maximum(0, np.diff(x.astype(float)))
    if np.count_nonzero(x > 0.002) < 12:
        return False
    x -= x.mean()
    if x @ x < 1e-8:
        return False
    corr = np.correlate(x, x, "full")[len(x) - 1 :]
    corr /= corr[0]
    return any(
        corr[j] > 0.42 and max(corr[2 * j - 1 : 2 * j + 2]) > 0.32
        for j in range(14, 51)
    )


def sound(folder):
    """Estimate added sound from the two pre-encode masters in bounded memory.

    Limiter action can leave a small dialogue residual in the difference.
    This never identifies instrumentation or replaces listening to the AAC.
    """
    gain = 10 ** (read(folder, "master")["gain_db"] / 20)
    rate, voice = wavfile.read(folder / "voice.wav", mmap=True)
    sr, mix = wavfile.read(folder / "mix.wav", mmap=True)
    if rate != 48000 or rate != sr or voice.shape != mix.shape or voice.ndim != 2:
        raise ValueError("主轨与混音时钟、声道或长度不匹配")
    step = sr // 50
    sos = signal.butter(3, 155, fs=sr, output="sos")
    state = np.zeros((len(sos), 2, voice.shape[1]))
    levels, low = [], []
    for i in range(0, len(mix), sr * 15):
        rem = mix[i : i + sr * 15] / gain - voice[i : i + sr * 15]
        bass, state = signal.sosfilt(sos, rem, axis=0, zi=state)
        for dest, z in ((levels, rem), (low, bass)):
            z = z[: len(z) // step * step].reshape(-1, step, z.shape[1])
            dest.extend(np.sqrt(np.mean(z * z, axis=(1, 2))))
    low = np.asarray(low)
    windows = [
        (i / 50, (i + 600) / 50)
        for i in range(0, len(low) - 599, 200)
        if pulse(low[i : i + 600])
    ]
    gaps = spans(
        ((i / 50, (i + 1) / 50) for i, level in enumerate(levels) if level < 0.001), 0.6
    )
    return {"low_periodicity": spans(windows), "quiet_bed": gaps}


def read(folder, name):
    return json.loads((folder / (name + ".json")).read_text(encoding="utf-8"))


def layout(gray):
    # The strip with burnt-in timecodes is deliberately excluded by the caller.
    if (max(np.percentile(y, 95) for y in (gray[:24], gray[-24:])) < 14
            and np.percentile(gray[24:-24], 95) > 44):
        yield "dark_bands"


def picture(folder, samples=None):
    if samples is None and (folder / "layout.json").is_file():
        return read(folder, "layout")
    run = read(folder, "direction")
    fps, count = run["fps"], run["frames"]
    step = max(1, round(fps / 2))
    events = dict(dark_bands=[])
    for j, i in enumerate(range(0, count, step)):
        if samples is not None:
            tile = samples[j]
        else:
            if j % 40 == 0:
                name = folder / "review" / f"sheet{j//40:04d}.jpg"
                sheet = imread(str(name), cv.IMREAD_GRAYSCALE)
                if sheet is None or sheet.shape[1] != 1008:
                    raise ValueError("请检查本次构建的半秒图板")
            row, col = divmod(j % 40, 8)
            y, x = 242 * row, 126 * col
            tile = sheet[y : y + 224, x : x + 126]
        if tile.shape != (224, 126):
            raise ValueError("复核图板缺少预期画面")
        for code in layout(tile):
            events[code].append((i / fps, min(i + step, count) / fps))
    return {key: spans(value, 0.9) for key, value in events.items()}


def lettering(plan):
    """Find timing handles where the compositor relies on custom lettering."""
    fps = plan["fps"]
    for lo, hi, msg, *opt in plan["captions"]:
        if not opt or opt[0].get("mode") != "off":
            continue
        start, last = round(lo * fps), max(round(lo * fps), round(hi * fps) - 1)
        frames = sorted({start, (start + last) // 2, last})
        yield [round(f / fps, 4) for f in frames]


def review(build):
    folder = Path(build)
    if not (folder / "verified.json").is_file():
        raise ValueError("请指定已完成技术复核的构建目录")
    plan = read(folder, "edit")
    return dict(
        **sound(folder),
        **picture(folder),
        manual_type=list(lettering(plan)),
    )
