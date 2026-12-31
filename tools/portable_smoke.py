"""System speech and a synthetic test pattern. No user footage or credentials."""

import os
import subprocess as sp
import tempfile
from pathlib import Path

from portable_edit import digest, load, require, run_ff, save


def example(w):
    video = w / "带 空格的原片.mp4"
    if os.name == "nt":
        speech = w / "test.wav"
        command = (
            "Add-Type -AssemblyName System.Speech; "
            "$s=New-Object System.Speech.Synthesis.SpeechSynthesizer; "
            "$s.SetOutputToWaveFile($env:TF_SPEECH); "
            "$s.Speak('The best part of a story is the moment we change our minds.'); "
            "$s.Dispose()"
        )
        sp.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
            env=dict(os.environ, TF_SPEECH=str(speech)),
            check=True,
        )
    else:
        speech = w / "test.aiff"
        sp.run(
            [
                "/usr/bin/say",
                "-v",
                "Samantha",
                "-o",
                speech,
                "The best part of a story is the moment we change our minds.",
            ],
            check=True,
        )
    run_ff(
        "-f",
        "lavfi",
        "-i",
        "testsrc2=size=360x640:rate=30",
        "-i",
        speech,
        "-filter_complex",
        "[1:a]asplit[a][b];[a]apad=pad_dur=2.3[c];[c][b]concat=n=2:v=0:a=1,apad=pad_dur=0.5[out]",
        "-map",
        "0:v",
        "-map",
        "[out]",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-ar",
        "48000",
        "-shortest",
        video,
    )
    return video


def test(base):
    from portable_edit import captions, dispatch

    phrasing = [(0, 0.8, "按一下，"), (1.1, 2, "看这里。"), (2.3, 3, "下一行。")]
    require(
        [x[2] for x in captions(phrasing, 3.2, 720, 1280)] == [x[2] for x in phrasing],
        "subtitles merged across a sentence break",
    )

    with tempfile.TemporaryDirectory(prefix="Takeform test ") as tmp:
        w = Path(tmp).resolve()
        video = example(w)
        before = digest(video)

        def call(*args):
            return dispatch(base, list(map(str, args)))

        def blocked(*args):
            try:
                call(*args)
            except ValueError:
                return
            raise RuntimeError("Expected the operation to be refused")

        first = call("go", video, "--workspace", w, "--language", "en")
        p = first["project"]
        require(first["stage"] == "listen" and first["source_view"].is_file(), "missing analysis")
        a = call("pitch", p, "一条合成语音的剪辑练习。")
        b = call("pitch", p, "把同一句话的前后节奏放在一起对照。")
        require(a["stage"] == b["stage"] == "await_confirmation", "approval state")
        blocked("render", p)
        blocked("confirm", p, a["token"])
        require(not list(p.rglob("film.mp4")), "rendered before approval")
        state = call("confirm", p, b["token"])
        blocked("confirm", p, b["token"])
        edit = load(state["edit"])
        require(len(edit["keep"]) >= 2, "long silence not detected")
        require(
            any(word[0] >= edit["keep"][1][0] for word in edit["words"]),
            "repeated sentence after the gap missing in ASR",
        )
        # Force a final frame count not aligned to loudnorm's 100 ms processing blocks.
        n = sum(round(b * 30) - round(a * 30) for a, b in edit["keep"])
        edit["keep"][-1][1] -= ((n - 1) % 3) / 30
        edit["words"][0][2] = "字幕核验"
        save(state["edit"], edit)
        report = call("render", p)
        require(report["stage"] == "review", str(report))
        files = report["files"]
        require("字幕核验" in files["captions.srt"].read_text(encoding="utf-8-sig"), "SRT")
        qc = report["qc"]
        require(
            qc["seconds"] < first["seconds"] - 0.4
            and qc["frames"] % 3 == 1
            and abs(qc["seconds"] - qc["audio_seconds"]) < 0.023
            and qc["decoded"]
            and qc["subtitles"] > 0
            and not qc["cut_alerts"],
            "output checks",
        )
        require(call("go", p)["revision"] == report["revision"], "lost candidate on resume")
        blocked("finish", p, "outdated", "fixture")
        release = call("finish", p, report["revision"], "仅自动化测试。合成片技术检查。")
        require(release["stage"] == "delivered" and digest(video) == before, "source protection")
        require(
            digest(release["files"]["film.mp4"]) == digest(files["film.mp4"]), "release integrity"
        )
        require(call("go", p)["stage"] == "delivered", "resume released project")
        return dict(
            result="PASS",
            input_s=first["seconds"],
            output_s=qc["seconds"],
            frames=qc["frames"],
            decoded=True,
            approval_gate=True,
            source_unchanged=True,
        )
