"""Adversarial cases at the workflow boundary. Test only synthetic and local files."""

import tempfile
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from studio import continuity, delivery, music, pipeline, pitch, project
from studio.runtime import digest, load, save


class Decision(TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.w = Path(folder).resolve()
        self.raw = self.w / "raw"
        self.raw.write_bytes(b"synthetic")
        self.host = dict(kind="video", audio=True, rate="25/1", duration=5,
                         path=str(self.raw), sha256=digest(self.raw), transfer=None, space=None,
                         credit="fixture", url="", rights="fixture")
        self.enterContext(patch.object(project, "source", return_value=self.host))
        self.p, self.q = self.create(), self.create()
        self.vision = "我想讲一个问题。\n\n我的立场来自这段经历。"

    def create(self):
        p = project.new(self.w, self.raw)
        folder = p / "analysis/host"
        (folder / "audio").mkdir(parents=True)
        (folder / "audio/1.mp3").write_text("synthetic")
        (folder / "listen.txt").write_text("原声")
        save(folder / "asr.json", dict(segments=[dict(start=0, end=3, text="示例")]))
        save(folder / "breaths.json", {})
        plan = load(p / "edit.json")
        plan["scenes"] = [dict(at=0, end=5, base="host")]
        plan["captions"] = [[0, 3, "示例"]]
        save(p / "edit.json", plan)
        return p

    def test_layout_does_not_render_or_register_pending_plates(self):
        plan = load(self.p / "edit.json")
        plan["sets"] = [dict(id="lens", kind="scene", rig="prism", frames=250)]
        plan["scenes"][0].update(base="stage", layers=[dict(src="lens")])
        save(self.p / "edit.json", plan)
        before = digest(self.p / "sources.json")
        _, cat, _, _ = project.validate(self.p, preview=True, measure=True)
        self.assertTrue(cat["lens"]["pending_geometry"])
        self.assertEqual(cat["lens"]["height"], 1920)
        self.assertEqual(digest(self.p / "sources.json"), before)
        self.assertFalse(list((self.p / "media").iterdir()))
        with self.assertRaises(KeyError):
            project.validate(self.p, preview=True)

    def test_prepopulated_plan_never_starts_render(self):
        with patch.object(pipeline, "sets") as sets, patch.object(delivery, "build") as build:
            self.assertEqual(pipeline.run(self.p)["stage"], "listen")
            state = pitch.propose(self.p, self.vision)
            self.assertEqual(pipeline.run(self.p)["stage"], "await_confirmation")
            self.assertEqual(pipeline.advance(self.p, None), state)
            sets.assert_not_called()
            build.assert_not_called()
        self.assertEqual(state["vision"], self.vision)
        self.assertNotIn("lines", state)
        self.assertEqual(state["message"], self.vision + "\n\n" + pitch.QUESTION)
        for bad in ("  ", "a\0b", pitch.QUESTION, ["a"] * 5):
            with self.assertRaises(ValueError):
                pitch.propose(self.p, bad)
        self.assertEqual(state, pitch.state(self.p))

    def test_natural_prose_and_question_round_trip(self):
        vision = "为什么此刻要讲？" + "这来自自己的实际选择。" * 7
        first = pitch.propose(self.p, vision)
        again = pitch.propose(self.p, first["message"])
        self.assertEqual(first["message"], again["message"])
        self.assertNotEqual(first["token"], again["token"])
        changed = load(self.p / pitch.FILE)
        changed["vision"] = "不同的立场"
        save(self.p / pitch.FILE, changed)
        with self.assertRaises(ValueError):
            pitch.confirm(self.p, again["token"])

    def test_legacy_approval_is_read_only_and_cannot_approve_a_new_pitch(self):
        import hashlib, json
        from studio.screening import original
        lines = ["旧稿"] * 5
        stored = dict(original=original(self.p), nonce="old", lines=lines)
        payload = [self.p.name, self.host["sha256"], stored["original"], "old", lines]
        code = hashlib.sha256(json.dumps(payload).encode()).hexdigest()[:16]
        save(self.p / pitch.FILE, dict(stored, token=code, confirmed=code))
        before = digest(self.p / pitch.FILE)
        pitch.require(self.p)
        self.assertEqual(before, digest(self.p / pitch.FILE))
        pitch.propose(self.p, self.vision)
        with self.assertRaises(ValueError):
            pitch.confirm(self.p, code)

    def test_replacement_and_replay(self):
        draft = pitch.propose(self.p, self.vision)
        code = draft["token"]
        pitch.propose(self.q, self.vision)
        for p, reply in [(self.q, code), (self.p, "yes"), (self.p, "")]:
            with self.assertRaises(ValueError):
                pitch.confirm(p, reply)
        pitch.confirm(self.p, code)
        pitch.require(self.p)
        before = delivery.intent(self.p)
        with self.assertRaises(ValueError):
            pitch.confirm(self.p, code)
        pitch.propose(self.p, self.vision)
        with self.assertRaises(ValueError):
            pitch.require(self.p)
        self.assertNotEqual(delivery.intent(self.p), before)

    def test_changed_take_recording_and_transcript(self):
        for p, changed in [(self.p, "analysis/host/listen.txt"), (self.q, "analysis/host/audio/1.mp3")]:
            code = pitch.propose(p, self.vision)["token"]
            (p / changed).write_text("edited")
            with self.assertRaises(ValueError):
                pitch.confirm(p, code)
        code = pitch.propose(self.p, self.vision)["token"]
        cat = load(self.p / "sources.json")
        cat["host"]["sha256"] = "another take"
        save(self.p / "sources.json", cat)
        with self.assertRaises(ValueError):
            pitch.confirm(self.p, code)

    def test_main_track_rehearsal_waits_for_confirmation(self):
        pitch.propose(self.p, self.vision)
        with self.assertRaisesRegex(ValueError, "确认"):
            continuity.inspect(self.p, audition=True)
        self.assertFalse(list((self.p / "analysis").glob("passage-*")))

    def test_source_replaced_on_disk(self):
        code = pitch.propose(self.p, self.vision)["token"]
        self.raw.write_text("different bytes")
        with self.assertRaisesRegex(ValueError, "原件已变化"):
            pitch.confirm(self.p, code)
        self.assertEqual("await_confirmation", pitch.state(self.p)["stage"])

    def test_only_used_sources_checked_including_derivatives(self):
        cat = load(self.p / "sources.json")
        cat["alias"] = dict(self.host, kind="audio", sha256="0"*64)
        cat["bed"] = dict(self.host, kind="audio", derived=["alias"])
        save(self.p / "sources.json", cat)
        project.validate(self.p)
        plan = load(self.p / "edit.json")
        for role in ("music", "effects"):
            changed = dict(plan, **{role: [dict(src="bed", at=0, end=1)]})
            save(self.p / "edit.json", changed)
            with self.assertRaisesRegex(ValueError, "原件已变化"):
                project.validate(self.p)

    def test_only_local_registered_audio(self):
        with self.assertRaisesRegex(ValueError, "本期已登记"):
            music.audition(self.p, ["external"], 0, 1)
        cat = load(self.p / "sources.json")
        cat["bed"] = dict(self.host, kind="audio", rights="")
        save(self.p / "sources.json", cat)
        with self.assertRaisesRegex(ValueError, "真实来源"):
            music.audition(self.p, ["bed"], 0, 1)
        cat["bed"].update(rights="test", sha256="0"*64)
        save(self.p / "sources.json", cat)
        with self.assertRaisesRegex(ValueError, "音源已变化"):
            music.audition(self.p, ["bed"], 0, 1)
