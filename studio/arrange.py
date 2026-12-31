"""Episode scoring. Recorded notes, no chord progressions or genre presets."""

from functools import lru_cache
import math
import subprocess

import numpy as np
from scipy import ndimage, signal

from . import bank
from .runtime import BASE, ff
from .sound import R, amp, levels, n


def phrase(start, end, beats, *, swing=.5, drift=0):
    """Map fractional beats to speech time, anchored at both ends.

    Positive drift lengthens beats near the end. Swing delays the offbeat.
    """
    if not (0 <= start < end and type(beats) is int and beats > 0 and
            0 < swing < 1 and -1 < drift < 1):
        raise ValueError("检查乐句的起止秒、拍数、摆动和速度变化")

    def at(beat):
        if not 0 <= beat <= beats:
            raise ValueError("超出本段乐句")
        whole = math.floor(beat)
        part = beat - whole
        fraction = (whole + np.interp(part, (0, .5, 1), (0, swing, 1))) / beats
        return float(start + (end - start) * fraction * (1 + drift * (fraction - 1)))

    return at


@lru_cache(maxsize=24)
def _recording(path):
    data = subprocess.check_output(ff(
        "-i", path, "-t", 7, "-ac", 1, "-ar", R, "-f", "f32le", "-",
    ))
    mono = np.frombuffer(data, "<f4")
    peak = np.max(np.abs(mono))
    if not np.isfinite(peak) or peak <= 1e-7:
        raise ValueError("采样无有效信号")
    first = int(np.argmax(np.abs(mono) > .035 * peak))
    return mono[max(0, first - n(.003)):]


@lru_cache(maxsize=48)
def _tone(path, semitones):
    raw = _recording(path)
    ratio = 2 ** (-semitones / 12)
    if ratio != 1:
        # Polyphase resampling avoids aliasing on upward transposition.
        from fractions import Fraction
        q = Fraction(ratio).limit_denominator(256)
        raw = signal.resample_poly(raw, q.numerator, q.denominator)
    peak = np.sqrt(ndimage.uniform_filter1d(raw * raw, n(.05)).max())
    return raw / max(1e-6, peak)


class Band:
    """Mix only into the extra bed. Each instance owns its score and mic envelope."""

    def __init__(self, bed, voice):
        self.bed = bed
        self.voice = voice
        self.sources = set()
        self._files = {}
        self._duck = None

    def _play(self, name, key, at, duration, db, pan, release, drum):
        if not (0 <= at < len(self.bed) / R and 0 < duration and -1 <= pan <= 1
                and release > 0 and math.isfinite(db)):
            raise ValueError("检查起音、长度、声像和音量")
        options = [row for row in bank.CATALOG["samples"]
                   if row[1] == name and name != "license" and (row[2] <= 2) == drum]
        if not options or not 0 <= key <= 127:
            raise ValueError("检查乐器与音高，运行 takeform instruments")
        row = min(options, key=lambda v: abs(v[2] - key))
        if drum and key != row[2]:
            raise ValueError("请选择已有打击乐变奏")
        if row[4] not in self._files:
            self._files[row[4]] = bank.verified(BASE / "runtime/4.1", row)
        wave = _tone(self._files[row[4]], 0 if drum else key - row[2])
        start = n(at)
        count = min(len(wave), n(duration), len(self.bed) - start)
        if count < 3:
            return
        self.sources.add(row[0])
        if self._duck is None:
            env = ndimage.gaussian_filter1d(ndimage.maximum_filter1d(levels(self.voice), 10), 5)
            self._duck = np.clip((-20 - env) * .63, -4.3, 0)
        # Leave consonants room without cutting the resonant tail at a picture edit.
        t = (start + np.arange(count) + .5) / 960 - .5
        gain = amp(db + np.interp(t, np.arange(len(self._duck)), self._duck))
        x = wave[:count] * gain.astype("f")
        front, tail = min(count, n(.001)), min(count, max(2, n(release)))
        x[:front] *= np.linspace(0, 1, front)
        x[-tail:] *= np.cos(np.linspace(0, np.pi / 2, tail)) ** 2
        self.bed[start:start + count] += x[:, None] * np.sqrt([1 - pan, 1 + pan])

    def note(self, name, key, at, duration, db=-34, pan=0, release=.12):
        self._play(name, key, at, duration, db, pan, release, False)

    def hit(self, name, at, db=-33, pan=0, variant=1, duration=2, release=.12):
        self._play(name, variant, at, duration, db, pan, release, True)
