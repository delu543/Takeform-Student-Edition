"""Synthetic desktop integration test. No user content, network requests or shared projects."""

import os, sys, tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.update(HF_HUB_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1")
from studio import delivery, project, screening, pitch, pipeline
from screen_fixture import voice, synthetic_pass
from studio.runtime import ff, run, load, save, write, read, digest


def sanity(root):
    raw = root / "试剪 原始视频.mov"
    aiff = root / "prompt.aiff"
    import subprocess

    zh = os.name != "nt" and "Tingting" in subprocess.check_output(["say", "-v", "?"], text=True)
    line = (
        "做视频，最贵的是哪一步？是拍摄吗？我觉得，最贵的是返工。方向选错了，做得越快，浪费的时间就越多。"
        if zh
        else "What costs the most when you make a film? Is it the camera? I think it's going back and starting over again. The faster you go in the wrong direction, the more time you lose."
    )
    if os.name == "nt":
        aiff = root / "prompt.wav"
        subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
             "Add-Type -AssemblyName System.Speech; "
             "$s=New-Object System.Speech.Synthesis.SpeechSynthesizer; "
             "$s.Rate=2; $s.SetOutputToWaveFile($env:TF_SPEECH); "
             "$s.Speak($env:TF_TEXT); $s.Dispose()"],
            env=dict(os.environ, TF_SPEECH=str(aiff), TF_TEXT=line), check=True,
        )
    else:
        run("say", *(["-v", "Tingting"] if zh else []), "-r", "202", "-o", aiff, line)
    run(
        *ff(
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=1080x1920:r=50",
            "-i",
            aiff,
            "-map",
            "0:v",
            "-map",
            "1:a",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-crf",
            15,
            "-pix_fmt",
            "yuv420p",
            "-threads",
            5,
            "-colorspace",
            "bt709",
            "-color_primaries",
            "bt709",
            "-color_trc",
            "bt709",
            "-c:a",
            "aac",
            "-ar",
            48000,
            "-shortest",
            raw,
        )
    )
    tone = root / "tone.wav"
    run(*ff("-f", "lavfi", "-i", "sine=frequency=150:duration=3", tone))
    image = root / "marker.png"
    run(*ff("-f", "lavfi", "-i", "testsrc2=size=640x360:rate=1", "-frames:v", 1, image))
    # Exercise the shipped skill entry point from an unrelated, empty cwd.
    from studio.runtime import ROOT

    cli = ([sys.executable, "-I", "-B", "-X", "utf8", ROOT / "tools/windows.py"]
           if os.name == "nt" else [ROOT / "skills/takeform/scripts/takeform"])
    env = dict(
        os.environ, TAKEFORM_HOME=str(root / "isolated"), TAKEFORM_PYTHON=sys.executable,
        CODEX_THREAD_ID="isolated-smoke-test-producer",
    )
    # Simulate stale, unreadable 6.x global settings without using real user data.
    home = root / "isolated"
    home.mkdir()
    for name in ("preferences.json", "calibration.json"):
        (home / name).write_text("retired data, never read")
    opened = subprocess.check_output(
        [*cli, "start", raw, "--prepare-only"], cwd=root, env=env, text=True
    )
    p = Path(opened.strip())
    assert p.parent == root / "work/takeform"
    assert not {"preferences","calibration"} & load(p / "episode.json").keys()
    assert "revisit" not in subprocess.check_output(
        [*cli, "compass", p], cwd=root, env=env, text=True
    )

    second = project.new(root, raw, [image, tone])
    assert (
        p != second
        and set(load(p / "sources.json")) == {"host"}
        and set(load(second / "sources.json")) == {"host", "a1", "a2"}
    )
    intro = pipeline.run(p, language="zh" if zh else "en")
    print('PASS / speech and source import', flush=True)
    assert intro["stage"] == "listen"
    assert "audio" not in intro and not (p / "analysis/host/audio").exists()
    assert intro["analysis"]["hops"] > 100 and intro["analysis"]["lufs"] < 0
    assert intro["analysis"]["true_peak"] is not None
    assert Path(intro["speech"]).is_file()
    sheet = Path(intro["source_view"])
    assert sheet.parent == p / "analysis/host" and not sheet.is_symlink()
    from PIL import Image as Sheet
    with Sheet.open(sheet) as still:
        assert still.format == "JPEG" and still.width <= 776 and still.height <= 336
        assert still.width > 256  # Multiple actual frames, not just the first image.
        still.verify()
    vision = "拍片最贵的是什么？从我反复返工的经历，聊聊先辨方向的价值。"
    def call(*args):
        import json
        return json.loads(subprocess.check_output([*cli, *args], cwd=root, env=env, text=True))
    cue = call("sample", p, "--at", "0.54", "--span", "1")
    assert Path(cue["audio"]).stat().st_size < 20000
    assert call("cuts", p)["edges"] == 2
    initial = call("pitch", p, vision)
    assert initial["stage"] == "await_confirmation"
    assert initial["message"] == vision + "\n\n" + pitch.QUESTION
    assert call("continuity", p)["summary"]["clips"] == 1
    assert not call("continuity", p, "--details")["joins"]
    assert call("go", p)["token"] == initial["token"]
    for command in ("build", "study", "proof", "anchor"):
        result = subprocess.run([*cli, command, p], cwd=root, env=env, text=True, capture_output=True)
        assert result.returncode and "等待本人明确确认" in result.stderr, result.stderr
    assert pipeline.run(p)["stage"] == "await_confirmation"
    for attempt in [lambda: delivery.build(p), lambda: pitch.confirm(second, initial["token"])]:
        try:
            attempt()
        except ValueError:
            pass
        else:
            raise AssertionError("Unexpected pre-approval action")
    assert not list((p / "builds").iterdir())
    refreshed = call("pitch", p, vision)
    try:
        pitch.confirm(p, initial["token"])
    except ValueError:
        pass
    else:
        raise AssertionError("Accepted expired pitch")
    assert call("confirm", p, refreshed["token"])["stage"] == "direct"
    sample = call("continuity", p, "--listen", "--at", "2", "--span", "1.5")
    assert sample["listen"]["start"] == 1.25 and sample["listen"]["seconds"] == 1.5
    assert Path(sample["listen"]["audio"]).is_file()
    assert pipeline.run(p)["stage"] == "direct"
    assert pipeline.run(p)["project"] == str(p)
    draft = load(p / "analysis/mapped.json")
    assert draft["captions"]
    plan = load(p / "edit.json")
    plan["brief"] = "技术测试"
    plan["title"] = "Runtime <fixture> & review"
    plan["captions"] = draft["captions"]
    total = draft["sequence"][-1]["end"]
    assert total > 6
    plan["scenes"] = [
        dict(at=0, end=3, base="host", beat="提问", why="测试原声和颜色"),
        dict(
            at=3,
            end=5.5,
            base="stage",
            beat="返工",
            blocking=[dict(lead="host", eye=[315, 500]), dict(
                at=4.7, eye=[525, 860], move=0.72, bed_db=-3, light=0.05)],
            lighting=dict(color="FFFFD0", pattern=0.2),
            motion_probe=dict(at=3.35, span=1, roi=[246,426,388,572]),
            why="测试覆盖与渲染",
            transition="shutter",
            draw="pulse",
            layers=[
                dict(text="返工", pose=dict(size=224, ry=[-0.2, 0], th=9, be=4)),
                dict(speaker="circle", core=True, pose=dict(x=316, y=500, sh=0.35)),
            ],
        ),
        dict(
            at=5.5,
            end=total,
            base="host",
            beat="后果",
            why="验证转回净画面",
            transition="push",
        ),
    ]
    write(
        p / "scenes/draw.py",
        """def pulse(stage,ctx):
    stage.rect(540,1160,510*ctx['u'],12,'adefda',r=6)
""",
    )
    save(p / "edit.json", plan)
    from studio.picture import proof, Frames

    # An isolated take starts at the exact full-render frame, even after pre-roll.
    src = load(p / "sources.json")["host"]

    def decoded(start):
        reader = Frames(
            src, 0.121, 50, width=108, height=192, frames=168, start_frame=start
        )
        try:
            return reader.read(165)
        finally:
            reader.close()

    assert (decoded(0) == decoded(159)).all()
    from studio.direction import review_map

    plan["scenes"][1]["inspect"] = [4.38]
    plan["story"] = [dict(label="提出与回应", marks=[0.7, 4.38])]
    plan["scenes"][0]["motif"] = "同一份原件"
    plan["scenes"][1].update(motif="同一份原件", callback="给出操作后的变化")
    plan["cuts"][0]["voice_gain"] = [[0, 0], [0.52, -2], [1, 0], [total, 0]]
    save(p / "edit.json", plan)
    proof_dir = proof(p, [0.64], beats=True)
    report = review_map(plan, load(p / "sources.json"), draft["sequence"])
    requested = {r["frame"] for r in report["proof"]} | {32}
    assert 219 in requested and requested == set(
        load(proof_dir / "samples.json")["requested"]
    )
    assert all((proof_dir / f"{i:08d}.png").is_file() for i in requested)
    # Exercise user-defined transitions, colour compositing, timing and score.
    from studio.reels import sketch
    from studio.runtime import probe, verify

    write(
        p / "scenes/draw.py",
        read(p / "scenes/draw.py")
        + """
from studio.techniques import reveal
import numpy as np
def boundary(img,c):
    assert not c["host"].flags.writeable
    c["protect"]([170,350,802,1250])
    assert c['beats']['提出与回应'][1]==4.38
    if c['previous'] is None: return img
    depth=np.broadcast_to(np.linspace(0,1,img.shape[1],dtype='f'),img.shape[:2])
    return reveal(c['previous'],img,depth,c['blend'],.16)
""",
    )
    write(
        p / "scenes/score.py",
        """
from studio.techniques import dip
def score(bed,c):
    assert not c["voice"].flags.writeable
    hit=c['beats']['提出与回应'][0]
    c['band'].note('harp', 64, hit, .45, db=-38)
    c['band'].hit('rim', hit+.2, db=-40, variant=2)
    dip(bed,c['rate'],hit,hit+.12,-8,.07,.18)
""",
    )
    plan["score"] = "score"
    plan["scenes"][1].update(render="boundary", transition="custom", duration=0.22)
    for s in plan["scenes"]:
        s.pop("beat", None)
        s.pop("why", None)
    plan["listen"] = [3.05, 4.38]
    save(p / "edit.json", plan)
    # A single scene can be tested before captions and surrounding scenes exist.
    draft_only = dict(plan, scenes=plan["scenes"][1:2], captions=[])
    save(p / "edit.json", draft_only)
    from studio.intent import study
    from scipy.io import wavfile
    rehearsal = study(p, [3.12], 0.2)
    assert Path(rehearsal["overview"]).is_file() and "sound_check" in rehearsal["takes"][0]
    where = Path(rehearsal["folder"])
    assert rehearsal["stage"] == "study"
    assert (where/"study-0.jpg").is_file() and (where/"take-1.mp4").is_file()
    rate,wav = wavfile.read(where/rehearsal["takes"][0]["sound"])
    assert rate == 48000 and wav.shape == (int(.62*rate),2)
    assert not wav[9600:20160].any()
    assert (where/"under-0.jpg").is_file()
    from studio.stage import Stage, ink
    import numpy as arrays
    g=Stage(0)
    g.p(ink("别让文字代替内容",80),480,760)
    assert arrays.mean(g.finish()) > arrays.mean(g.finish(lettering=False))
    recast=study(p,[3.12],0.2,rehearsal["id"])
    assert recast["compare"]==["ab-1.wav","ab-study-0.jpg"]
    assert (Path(recast["folder"])/"ab-study-0.jpg").is_file()
    assert wavfile.read(Path(recast["folder"])/"ab-1.wav")[1].shape==wav.shape
    assert load(p/"edit.json") == draft_only
    assert not list((p/"builds").iterdir())
    trial = sketch(p, [3.12, "@提出与回应"], 0.16)
    assert len(load(trial / "takes.json")["frames"]) == 3
    assert load(p / "edit.json") == draft_only
    try:
        project.validate(p)
    except ValueError:
        pass
    else:
        raise AssertionError("Preview placeholders must not ship")
    sample = trial / "take-1.mp4"
    verify(sample)
    assert int(probe(sample)["streams"][0]["nb_frames"]) == 8
    from studio.safe import check_format, BOX

    check_format(probe(sample)["streams"][0])
    assert not (p / screening.LEDGER).exists()
    plan["scenes"][0].update(
        roi=[108, 275, 972, 1190],
        layers=[dict(text="test", pose=dict(y=1250, size=32))],
    )
    plan["profile"] = "experience"
    plan["constraints"] = ["测试泛化表达"]
    save(p / "edit.json", plan)
    # A complete timeline may go straight to build without an extra ceremony.
    checked, sources, seq, _ = project.validate(p)
    report = review_map(checked, sources, seq)
    # Neither the CLI nor a direct build may accept an offscreen animated card.
    import json

    cmd = [*cli, "check", str(p)]
    preparation = json.loads(subprocess.check_output(cmd, cwd=root))
    assert preparation["safe_box"] == list(BOX)
    assert preparation["sequence"]["study"]
    plan["scenes"][1]["layers"][1]["pose"]["x"] = [316, 890, 316]
    save(p / "edit.json", plan)
    fail = subprocess.run(cmd, cwd=root, capture_output=True, text=True)
    assert fail.returncode and "安全区" in fail.stderr + fail.stdout
    try:
        delivery.build(p)
    except ValueError as err:
        assert "安全区" in str(err)
    else:
        raise AssertionError("Unsafe composition got past the renderer")
    assert not list((p / "builds").iterdir())
    plan["scenes"][1]["layers"][1]["pose"]["x"] = 316
    # A loud syllable is still a real cut alert with the entire cut muted.
    import numpy as np
    from studio import sound
    pcm = sound.fetch(load(p / "sources.json")["host"], 0, 3 * sound.R)
    at = int(np.argmax(np.mean(pcm.reshape(-1, 384, 2)**2, axis=(1, 2)))) * .008
    loud = dict(src="host", start=at, stop=at + 1, voice_gain=[[0, -96], [1, -96]])
    save(p / "edit.json", dict(plan, cuts=[loud]))
    blocked = call("go", p)
    assert blocked["stage"] == "fix_cuts" and blocked["cuts"]["cut_alerts"]
    assert not list((p / "builds").iterdir())
    save(p / "edit.json", plan)
    print('PASS / pitch, cuts and audiovisual studies. Rendering first master.', flush=True)
    state = pipeline.run(p)
    assert state["stage"] == "review" and state["role"] == "critic"
    print("PASS / first master and frame audit", flush=True)
    dry = Path(state["build"])
    assert state["files"]["qc.json"] == str(dry / "qc.json")
    assert all(Path(src).is_file() for src in state["files"].values())
    preview = state["preview"]
    assert preview["attention"]["cast_s"]["circle"] >= 2
    assert preview["attention"]["cast_s"]["full"] >= 2.5
    assert preview["attention"]["sequence"]["recorded"] == len(plan["scenes"])
    recorded = load(dry / "attention.json")["scenes"]
    assert recorded[-1]["submitted"] == ["host"]  # Captions do not count as authored graphics.
    assert {"host", "type"} <= set(recorded[1]["submitted"])
    assert all(s["lab"] is not None and s["pairs"] > 0 for s in recorded)
    assert load(dry / "media.json")
    assert "mix_db" in load(dry / "attention.json")["samples"][0]
    assert preview["motion"]["count"] == 1
    assert preview["motion"]["sample"][0]["frames"] == 50
    assert preview["reuse"]["earlier_episodes"] == 0
    assert preview["media"]["frames"] == int(probe(dry / "film.mp4")["streams"][0]["nb_frames"])
    assert preview["media"]["sar"] == "1:1" and preview["media"]["dar"] == "9:16"
    assert preview["media"]["bytes"] == (dry / "film.mp4").stat().st_size
    assert 0 < preview["media"]["video_bps"] < 18_000_000
    assert 0 < preview["media"]["audio_bps"] < 275_000
    assert 0 < preview["media"]["mb_per_min"] < 145
    assert "bed_change_db" in preview["rhythm"]
    assert "VSCO 2 CE" in preview["credits"] and "Virtuosity Drums" in preview["credits"]
    assert preview["credits"] == (dry / "sources.txt").read_text().strip()
    assert preview["subtitles"] == len(plan["captions"])
    assert Path(preview["frames_dir"]) == dry / "acceptance"
    with Sheet.open(preview["overview"]) as thumb:
        assert thumb.width <= 918 and thumb.height <= 272
    assert preview["continuity"]["summary"]["clips"] == 1
    assert preview["sync_checks"] > 0 and "frames" not in preview
    assert preview["joins"] == 0 and preview["splices"]["total"] == 0
    assert digest(dry / "cut-alerts.json") == load(dry / "verified.json")["artifacts"]["cut-alerts.json"]
    assert pipeline.run(p)["build"] == str(dry)
    assert 6 <= len(list((dry / "acceptance").glob("*.jpg"))) <= 9
    assert state["boards"] == 1
    assert load(dry / "timing.json")["rebuilt"] == len(plan["scenes"])
    assert not (dry / "neutral").exists() and not (dry / "overview").exists()
    assert (dry / "brief/board-0.jpg").exists()
    actual = load(dry / "direction.json")
    assert actual["continuity"].pop("omissions") == preview["finish"]["omissions"]
    assert actual == report
    assert load(dry / "mapped.json")["story"] == report["story"]
    assert not report["story"][0]["missing"]
    assert len(report["motifs"][0]["uses"]) == 2
    assert "cadence" in load(dry / "qc.json")["video"]
    assert load(dry / "qc.json")["video"]["text_overlap"] == load(dry / "overlap.json")
    check_format(probe(dry / "film.mp4")["streams"][0])
    assert load(dry / "qc.json")["display"]["box"] == list(BOX)
    assert not list((dry / "review").glob("sheet*.jpg"))
    assert not list((dry / "review").glob("pins*.jpg"))
    assert load(dry / "qc.json")["video"]["comparisons"] >= 2
    assert any(int(i) < 150 for i in load(dry / "portraits.json"))
    from studio.craft import review as review_craft

    assert "manual_type" in review_craft(dry)

    assert load(dry / "qc.json")["audio"]["checks"] > 0
    html = read(dry / "review.html")
    assert "%%" not in html
    assert all(
        key in html
        for key in (
            'id="guide"',
            'id="nextRisk"',
            "3:4 预览",
            "视频号",
            "小红书",
            "抖音",
        )
    )
    assert load(dry / "qc.json")["video"]["mobile"]["probes"] >= len(plan["scenes"])
    assert "&lt;fixture&gt;" in read(dry / "review.html")

    def examine(folder, role, fail=False):
        pack = screening.run_review(folder, role)
        assert len(pack["boards"]) <= 3 and len(pack["listen"]) <= 5
        data = pack["form"]
        data["at"] = 0 if fail else 3.2
        data["best"] = "type"
        data["evidence"] = "Temporary test fixture with an action"
        data["exceptions"] = {
            k: "Synthetic exception resolved" for k in data["exceptions"]
        }
        assert Path(pack["finish"]["report"]).is_file()
        if not fail:
            synthetic_pass(data, role)
        if fail:
            data["issues"] = [
                dict(
                    axis=k,
                    at=3,
                    evidence="Missing synthetic " + k,
                    change="Insert test sample",
                )
                for k in ("sound", "picture")
            ]
        return screening.run_review(folder, role, data)

    for fn in (lambda: delivery.release(p, dry.name), lambda: examine(dry, "critic")):
        try:
            fn()
        except ValueError:
            pass
        else:
            raise AssertionError("Self-approved first review")
    with voice("test-critic"):
        assert examine(dry, "critic", True)["stage"] == "rework"
    verdict = screening.run_review(dry)
    assert verdict["stage"] == "rework" and len(verdict["issues"]) == 2
    try:
        delivery.release(p, dry.name)
    except ValueError as e:
        assert "返工" in str(e)
    else:
        raise AssertionError("First cut escaped")
    plan["repairs"] = {
        k: dict(at=3, change="add a new layer and audio cue " + k)
        for k in verdict["issues"]
    }
    assert not list((second / "builds").iterdir())
    # Exercise the same render path with media registered after ingest.
    project.add(p, "sample", image, "Test image", "", "Test")
    plates = call("plates", p, "host", "sample")
    assert Path(plates["host"]["preview"]).is_file() and plates["sample"]["height"] == 360
    take = call("plates", p, "host", "--at", ".1", "--span", "1", "--anchor", ".35")
    assert take["host"]["range_s"] == [.1, 1.1] and take["host"]["anchor"] == .35
    assert take["host"]["preview"] != plates["host"]["preview"]
    project.add(p, "tone", tone, "Test tone", "", "Test")
    sources_before = digest(p / "sources.json")
    heard = call("audition", p, "tone@0", "--at", "1", "--span", "1")
    assert digest(p / "sources.json") == sources_before
    assert set(heard) == {"干声", "tone@0"} and len({digest(f) for f in heard.values()}) == 2
    import wave
    for path in heard.values():
        with wave.open(path, "rb") as clip:
            assert clip.getparams()[:4] == (2, 3, 48000, 48000)
            assert len(clip.readframes(48000)) == 48000 * 2 * 3
    pair = call("audition", p, "tone@0", "--at", "1", "--span", "1", "--compare")
    assert pair["sample"] == "tone@0" and Path(pair["pair"]).stat().st_size > 1000
    comparison = call("audition", p, "tone@1", "tone@0", "--at", "1", "--span", "1", "--compare")
    assert list(comparison["pairs"]) == ["tone@1", "tone@0"]
    assert all(Path(x).stat().st_size > 1000 for x in comparison["pairs"].values())
    ready = call("audition", p, "tone@0", "--at", "1", "--span", "1", "--listen")
    assert ready.keys() == heard.keys() and digest(p / "sources.json") == sources_before
    for key, path in ready.items():
        assert path.endswith(".mp3") and Path(path).stat().st_size < 540000
        assert digest(Path(path).with_suffix(".wav")) == digest(heard[key])
        pcm = subprocess.check_output(ff("-i", path, "-f", "s16le", "-"))
        assert len(pcm) == 48000 * 2 * 2
    plan["scenes"][1].update(
        cast=dict(mode="inset", center=[620, 500], width=241, enter=0.25, leave=0.3))
    plan["scenes"][1]["layers"].insert(
        0, dict(src="sample", pose=dict(w=[500, 630], y=620, r=55))
    )
    plan["music"] = [
        dict(src="tone", at=1, end=3, db=-33, why="测电平", gain=[[0, -5], [2, 0]])
    ]
    plan["effects"] = [dict(src="tone", at=3, end=3.14, why="测瞬态")]
    plan["silence"] = [[2.1, 2.6]]
    save(p / "edit.json", plan)
    try:
        delivery.release(p, dry.name)
    except ValueError as e:
        assert "重建" in str(e)
    else:
        raise AssertionError("Stale release")
    with tempfile.TemporaryDirectory(dir=p.parent) as other:
        prior = Path(other) / "builds/other"
        save(prior / "sources.json", {"alias": load(p / "sources.json")["tone"]})
        save(prior / "edit.json", dict(music=[dict(src="alias")]))
        save(prior / "released.json", {})
        stale = pipeline.run(p)
        assert stale["stage"] == "fix_music" and stale["music"]["blocked"] == ["tone"]
        assert len(list((p / "builds").iterdir())) == 1
    print("PASS / revision request. Rendering second master.", flush=True)
    version = Path(pipeline.run(p)["build"])
    times = load(version / "timing.json")
    assert 0 < times["rebuilt"] < times["scenes"]
    assert not times["mix_reused"]
    places = load(version / "attention.json")["summary"]["cast_s"]
    assert load(version / "attention.json")["summary"]["sequence"]["recorded"] == times["scenes"]
    assert places["full"] >= 2.5 and places["inset"] >= 1.5
    assert version != dry and read(dry / "sources.txt") != read(version / "sources.txt")
    assert digest(raw) == load(p / "sources.json")["host"]["sha256"]
    assert screening.run_review(version)["mode"] == "edit"
    assert screening.run_review(version)["role"] == "critic"
    with voice("new-test-critic"):
        assert examine(version, "critic")["role"] == "editor"
    assert pipeline.run(p)["stage"] == "review"
    try:
        delivery.release(p, version.name)
    except ValueError as error:
        assert "全片" in str(error)
    else:
        raise AssertionError("Delivery bypassed the final pass")
    reel = call("reel", version, "editor", "1")
    assert reel["clips"][0]["start"] == 0 and reel["view"] == "frames"
    assert Path(reel["clips"][0]["frames"]).is_file()
    assert probe(reel["clips"][0]["audio"])["streams"][0]["channels"] == 2
    assert pipeline.run(p)["role"] == "editor"
    with voice("test-critic"):
        try:
            examine(version, "editor")
        except ValueError:
            pass
        else:
            raise AssertionError("Critic must not handle producer edits")
    assert examine(version, "editor")["stage"] == "clear"
    report = version / "cut-alerts.json"
    pristine = report.read_bytes()
    def must_block(fn):
        try:
            fn()
        except ValueError as exc:
            assert "cut-alerts.json" in str(exc), str(exc)
        else:
            raise AssertionError("Delivery accepted a changed cut report")

    save(report, ["synthetic tail"])
    must_block(lambda: delivery.release(p, version.name))
    must_block(lambda: pipeline.run(p))
    assert not (version / "released.json").exists()
    report.write_bytes(pristine)
    out = Path(pipeline.run(p)["output"])
    # Returning the cached release must not bypass the same check.
    report.write_text("[]  ")
    must_block(lambda: pipeline.run(p))
    report.write_bytes(pristine)
    assert pipeline.run(p)["output"] == str(out)
    assert pipeline.run(p)["files"] == {n.name: str(n) for n in out.iterdir()}
    assert set(x.name for x in out.iterdir()) == {
        "film.mp4",
        "captions.srt",
        "review.html",
        "sources.txt",
    }
    assert str(root) not in read(out / "review.html")
    assert digest(out / "film.mp4") == load(version / "qc.json")["sha256"]
    assert sorted(load(version / "released.json")["focus"]) == ["picture", "sound"]
    assert load(version / "released.json")["coverage"]["audio"] == "full"
    assert not (p / "analysis/notes.json").exists()
    assert all(
        x not in read(out / "sources.txt") for x in (str(root), str(Path.home()))
    )
    screening.observe(p, version.name, methods=["compare", "match"])
    assert load(p / "analysis/notes.json")["methods"] == ["compare", "match"]
    assert not (dry / "released.json").exists()
    try:
        delivery.release(p, version.name)
    except FileExistsError:
        pass
    else:
        raise AssertionError("Output was replaced")
    print(
        "PASS / speech, two renders, soundtrack, isolation, review and immutable delivery"
    )


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run tests without -O")
    from watch import progress
    with tempfile.TemporaryDirectory(prefix="TF 学员-") as d, progress(Path(d)):
        with voice("maker"):
            sanity(Path(d).resolve())
