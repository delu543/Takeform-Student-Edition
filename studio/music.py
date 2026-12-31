"""Compare registered local audio with the voice track. No web catalog."""
from pathlib import Path
import subprocess as sp
import tempfile
from . import project
from .runtime import digest, load, ff


def _preview_wav(master, dest):
    """Write a plain PCM preview. Keep the renderer's float mix untouched."""
    import wave

    import numpy as np
    from scipy.io import wavfile

    rate, samples = wavfile.read(master)
    # A 24-bit PCM (format 1) header also works with Python 3.9 wave.
    # Float WAV (3) and extensible WAV (65534) are not portable here.
    scale = 1 << 23
    pcm = np.clip(np.rint(samples * scale), -scale, scale - 1).astype("<i4")
    packed = pcm.view("u1").reshape(-1, 4)[:, :3].tobytes()
    tmp = master.with_name("preview.wav")
    with wave.open(str(tmp), "wb") as target:
        target.setparams((samples.shape[1], 3, rate, len(samples), "NONE", ""))
        target.writeframes(packed)
    tmp.replace(dest)


def audition(p, keys, at, span, *, listen=False):
    """The exact film mixer, same utterance and gain target, no edits to the source register."""
    from .sound import mix
    p, _ = project.checked(p)
    cat = load(p / "sources.json")
    host = cat["host"]
    if not 0 <= at <= host["duration"] - span or not 1 <= span <= 24:
        raise ValueError("请指定原声范围内的 1–24 秒窗口")
    choices = {}
    for spec in keys:
        key, sep, start = spec.partition("@")
        if key == "host" or cat.get(key, {}).get("kind") != "audio":
            raise ValueError("请用本期已登记的独立音源编号")
        source, offset = cat[key], 0
        project.public_credit(source["credit"], source["url"], source["rights"])
        if digest(source["path"]) != source["sha256"]:
            raise ValueError("音源已变化，请核实后重新登记")
        if sep:
            offset = float(start)
        if not 0 <= offset <= source["duration"] - span:
            raise ValueError("候选曲目内的起点越界")
        choices[spec] = (source, offset)
    seq = [dict(src="host", start=at, stop=at + span, at=0, end=span)]
    dest = Path(tempfile.mkdtemp(dir=p / "analysis", prefix="listen-"))
    files = {}
    with tempfile.TemporaryDirectory(dir=dest) as tmp:
        for i, (spec, (src, offset)) in enumerate([("干声", (None, 0)), *choices.items()]):
            cue = [dict(src="bed", at=0, end=span, offset=offset)] if src else []
            mix(dict(music=cue, effects=[], silence=[]), dict(host=host, bed=src), seq, Path(tmp))
            out = dest / f"{i}.wav"
            _preview_wav(Path(tmp) / "mix.wav", out)
            if listen:
                # Even the longest 24 s audition fits in one 540 kB audio transfer.
                compact = out.with_suffix(".mp3")
                sp.run(ff("-i", out, "-map", "0:a:0", "-map_metadata", "-1",
                          "-c:a", "libmp3lame", "-b:a", "160k", compact), check=True)
                out = compact
            files[spec] = str(out)
    return files
