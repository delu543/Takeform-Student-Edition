"""Decisions that must survive any new subject or art direction."""

from pathlib import Path
from unittest import TestCase, mock
from tempfile import TemporaryDirectory
import json
from studio import delivery, project as ed
from studio.runtime import load, save, digest, ROOT


class Production(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.w = Path(temp.name).resolve()
        self.host = self.w / "素材 同名"
        self.host.write_text("local test data")
        self.asset = dict(
            kind="video",
            path=str(self.host),
            sha256=digest(self.host),
            audio=True,
            rate="25/1",
            duration=10,
            credit="test",
            url="",
            rights="test",
            transfer=None,
            space=None,
        )
        for obj, opts in [
            ("source", dict(return_value=self.asset)),
        ]:
            patch = mock.patch.object(ed, obj, **opts)
            patch.start()
            self.addCleanup(patch.stop)
        self.p = ed.new(self.w, self.host)
        self.plan = load(self.p / "edit.json")
        self.plan.update(
            brief={k: "test" for k in self.plan["brief"]},
            scenes=[dict(at=0, end=10, base="host", beat="试验", why="test")],
            captions=[[0.2, 1, "一"], [3, 4, "二"]],
        )
        save(self.p / "edit.json", self.plan)
        save(
            self.p / "analysis/host/asr.json",
            dict(
                segments=[
                    dict(
                        words=[
                            dict(start=0.2, end=1, word="一"),
                            dict(start=3, end=4, word="二"),
                        ]
                    )
                ]
            ),
        )
        self.cat = load(self.p / "sources.json")

    def test_overwrite_rejected_before_build_even_with_stale_map(self):
        self.plan["captions"][1][2] = "一"
        save(self.p / "edit.json", self.plan)
        save(self.p / "analysis/mapped.json", dict(captions=self.plan["captions"]))
        for preview in (True, False):
            with self.assertRaisesRegex(ValueError, "相邻字幕重复"):
                ed.validate(self.p, preview=preview)

    def test_mapped_captions_fit_the_last_frame(self):
        save(
            self.p / "analysis/host/asr.json",
            dict(segments=[dict(start=0.4, end=1.09, text="原声")]),
        )
        for fps in (48, 50, 60):
            end = (fps + 1) / fps
            self.plan.update(
                fps=fps,
                cuts=[dict(src="host", start=0, stop=round(end, 3))],
                scenes=[dict(at=0, end=end, base="host")],
            )
            save(self.p / "edit.json", self.plan)
            mapped = load(ed.remap(self.p))
            self.assertTrue(mapped["check_words"])
            self.assertEqual(mapped["captions"], [[0.4, end, "原声"]])
            self.plan["captions"] = mapped["captions"]
            save(self.p / "edit.json", self.plan)
            ed.validate(self.p)

    def test_fresh_episode(self):
        another = ed.new(self.w, self.host, [self.host])
        self.assertNotEqual(self.p, another)
        for p in (self.p, another):
            self.assertFalse({"calibration", "preferences"} & load(p / "episode.json").keys())
        self.assertNotIn("a1", load(self.p / "sources.json"))
        self.assertIn("a1", load(another / "sources.json"))
        with self.assertRaises(ValueError):
            ed.new(ROOT, self.host)

    def test_sketch_does_not_commit_placeholder_shots(self):
        partial = dict(self.plan, scenes=[dict(at=3, end=4, base="host")], captions=[])
        save(self.p / "edit.json", partial)
        probe = ed.validate(self.p, preview=True)[0]
        self.assertEqual(
            [(x["at"], x["end"]) for x in probe["scenes"]], [(0, 3), (3, 4), (4, 10)]
        )
        self.assertEqual(load(self.p / "edit.json"), partial)
        with self.assertRaises(ValueError):
            ed.validate(self.p)
        partial["scenes"].append(dict(at=3.9, end=5, base="host"))
        save(self.p / "edit.json", partial)
        with self.assertRaises(ValueError):
            ed.validate(self.p, preview=True)

    def test_only_the_cut_matters(self):
        plan = {
            k: v
            for k, v in self.plan.items()
            if k not in {"brief", "music", "silence", "effects", "accent"}
        }
        plan["scenes"] = [dict(at=0, end=10, base="stage", render="custom_frame")]
        save(self.p / "edit.json", plan)
        probe = ed.validate(self.p)[0]
        self.assertEqual(probe["scenes"][0]["beat"], "一")
        self.assertEqual(load(self.p / "edit.json"), plan)

    def test_exact_frames(self):
        self.assertEqual(ed.validate(self.p)[3], 500)
        self.plan["cuts"] = [
            dict(src="host", start=3, stop=5),
            dict(src="host", start=0, stop=0.71),
        ]
        save(self.p / "edit.json", self.plan)
        v = load(ed.remap(self.p))
        self.assertEqual([q[2] for q in v["captions"]], ["二", "一"])
        self.assertEqual(v["captions"][1][0], 2.2)
        self.assertEqual(v["check_words"][0][-1], "一")
        self.assertEqual(len(load(self.p / "edit.json")["captions"]), 2)

    def test_stale_or_tampered_episode(self):
        self.host.write_text("changed")
        with self.assertRaisesRegex(ValueError, "原件"):
            ed.validate(self.p)
        with self.assertRaisesRegex(ValueError, "编号"):
            delivery.release(self.p, "../../unrelated")
        meta = load(self.p / "episode.json")
        save(self.p / "episode.json", {**meta, "workspace": "/"})
        with self.assertRaises(ValueError):
            ed.checked(self.p)

    def test_empty_or_unmotivated(self):
        for edit in [
            dict(fps=37),
            dict(captions=[]),
            dict(cuts=[]),
            dict(captions=[[0, 2, "甲"], [1, 3, "乙"]]),
            dict(scenes=[dict(at=0, end=10, base="stage", beat="test", why="test")]),
            dict(scenes=[dict(at=0, end=10, base="film", transition="custom")]),
            dict(scenes=[dict(at=0.5, end=10, base="host", beat="test", why="test")]),
            dict(
                music=[
                    dict(src="host", at=1, end=3, why="test", gain=[[1, 0], [2, -2]])
                ]
            ),
        ]:
            with self.subTest(edit=edit):
                save(self.p / "edit.json", {**self.plan, **edit})
                with self.assertRaises(ValueError):
                    ed.validate(self.p)

    def test_full_frame_does_not_need_a_defence(self):
        self.plan.pop("brief", None)
        self.plan.update(
            scenes=[dict(at=0, end=10, base="film")],
            music=[dict(src="host", at=0, end=2)],
        )
        save(self.p / "edit.json", self.plan)
        plan = ed.validate(self.p)[0]
        self.assertTrue(plan["scenes"][0]["beat"])
        self.assertNotIn("brief", load(self.p / "edit.json"))

    def test_unapproved_media_or_portrait(self):
        with self.assertRaises(ValueError):
            ed.add(self.p, "host", self.host, "x", "", "x")
        with self.assertRaises(ValueError):
            ed.add(self.p, "extra", self.host, "x", "", "")
        for layer in [
            dict(speaker="circle", pose=dict(blur=23)),
            dict(src="host", motion="flow"),
        ]:
            self.plan["scenes"][0]["layers"] = [layer]
            save(self.p / "edit.json", self.plan)
            with self.assertRaises(ValueError):
                ed.validate(self.p)

    def test_changes_make_a_new_intent(self):
        h = delivery.intent(self.p)
        (self.p / "scenes/draw.py").write_text("# test")
        self.assertNotEqual(h, delivery.intent(self.p))

    def test_cadence(self):
        from studio.quality import cadence

        # Timestamps and steady-shot checks alone miss a 25 fps interlude at 50.
        burst = [0] + [2.1, 0.02] * 14 + [2.4, 2.6, 2.3]
        self.assertEqual(
            cadence(burst, 50), [dict(at=0.02, end=0.6, pairs=14, frame=16)]
        )
        for samples in (
            [],
            [0],
            [0] * 31,
            [0.14, 0.08] * 18,
            [1.36, 1.28] * 16,
            [3, 0, 0, 3] * 18,
            [0.01, 4] * 3,
        ):
            self.assertEqual(cadence(samples, 50), [])
        both = cadence(burst + [0.5] * 18 + burst, 50)
        self.assertEqual(len(both), 2)
        self.assertLess(both[0]["end"], both[1]["at"])

    def test_voice_envelope(self):
        from studio.sound import shape, R
        import numpy as np

        good = [[0, 0], [0.11, -9], [0.28, -9], [0.39, 0], [10, 0]]
        self.plan["cuts"][0]["voice_gain"] = good
        seq, n = ed.timeline(self.plan, self.cat)
        self.assertEqual(n, 500)
        x = np.ones((10 * R, 2), "f")
        shape(x, seq[0]["voice_gain"])
        self.assertAlmostEqual(float(x[R // 5, 1]), 10 ** (-9 / 20), places=5)
        self.assertTrue(np.all(x[R:] == 1))
        for bad in [
            [[0.1, 0], [10, 0]],
            [[0, 0], [9, 0]],
            [[0, 0], [10, 0], [10, 0]],
            [[0, 0], [0, 0], [10, 0]],
            [[0, "dB"], [10, 0]],
            [[0, float("nan")], [10, 0]],
            [[0, 0], [10, 720]],
            None,
        ]:
            with self.subTest(bad=bad), self.assertRaisesRegex(
                ValueError, "voice_gain"
            ):
                ed.validate_voice_gain(bad, 10)

    def test_credit_privacy(self):
        ed.public_credit("source", "https://example.org/item?article=1", "test")
        for url in (
            "https://example.org/item?access_token=example",
            "file:///local",
            "https://example@example.org/path",
        ):
            with self.assertRaises(ValueError):
                ed.public_credit("source", url, "test")

    def test_skill_example(self):
        path = ROOT / "skills/takeform/api/edit.md"
        example = json.loads(path.read_text().split("```json")[1].split("```")[0])
        save(self.p / "edit.json", example)
        plan, cat, seq, frames = ed.validate(self.p)
        self.assertEqual(frames, 300)
        from studio.techniques import beats

        self.assertEqual(beats(plan, cat, seq), {"转念": (3.0,)})
