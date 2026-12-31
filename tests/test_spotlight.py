"""Creative preparation and risk-driven comparisons independent of episode identity."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from studio.images import imwrite
import cv2 as cv
import numpy as np
from studio import acceptance, brief, intent, spotlight
from studio.runtime import save


def test_plan():
    shots = [
        dict(base="stage", at=i * 4, end=(i + 1) * 4, layers=[dict(src=f"v{i}")])
        for i in range(12)
    ]
    return dict(
        fps=50,
        scenes=shots,
        captions=[[4 * i, 4 * i + 4, str(i)] for i in range(12)],
        direction=dict(turns=[2.6, 15.4, 36.6]),
    )


class QualityFirst(unittest.TestCase):
    def test_song_seek_at_zero(self):
        from studio.moves import cue
        from studio.runtime import ff
        row = cue("move", 1.2, event=0.06, at=5.34, start=5.28, end=5.84, db=-28)
        self.assertEqual(row["offset"], 0)
        args = ff("-ss", 3.885780586188048e-16, "-t", 1 / 48000)
        self.assertEqual(args[-3], "0.000000000")
        self.assertEqual(args[-1], "0.000020833")

    def test_real_depth_and_musical_onset(self):
        from studio.moves import shoot, cue
        from unittest.mock import Mock

        g = Mock()
        a = np.zeros((3, 4, 3), "u1")
        planes = [dict(image=a, at=(2, 1, z), width=2) for z in [3, 5]]
        shoot(g, planes, (1, 1, 1), focus=3, focal=600, iris=20)
        far, near = g.p.call_args_list
        self.assertEqual(far.args[1:], (690, 960))
        self.assertEqual(far.kwargs["blur"], 5)
        self.assertEqual(near.kwargs["w"], 600)
        self.assertEqual(near.kwargs["blur"], 0)
        bed = cue("band", 5, event=1.5, at=6, start=0, end=20, db=-25)
        self.assertEqual((bed["at"], bed["end"]), (4.5, 9.5))
        fx = cue("sync", 3, event=1.8, at=6, start=5, end=7, db=-25)
        self.assertAlmostEqual(fx["offset"] + 6 - fx["at"], 1.8)
        with self.assertRaises(ValueError):
            cue("sync", 3, event=4, at=6, start=5, end=7, db=-25)

    def test_limit_comparison_to_same_material(self):
        with TemporaryDirectory() as d:
            root = Path(d)
            with self.assertRaises(ValueError):
                intent.alternative(root, "../other")
            save(
                root / "takes.json",
                dict(frames=[[5, 6]], fps=50, takes=[{"voice": "a"}]),
            )
            with self.assertRaises(ValueError):
                intent.compare(
                    root, root, dict(frames=[[5, 6]], fps=50, takes=[{"voice": "b"}])
                )

    def test_plan_chooses_story_and_permits_free_choices(self):
        a = test_plan()
        self.assertEqual(intent.choose(a, 48), [2.6, 15.4, 36.6])
        self.assertEqual(intent.utterance(a, 15.4), "3")
        self.assertIn(770, acceptance.select(a, 2400))
        self.assertEqual(len(acceptance.select(a, 2400)), 6)
        for invalid in ([-1], [48], [True], ["2"], "3.0", [float("nan")]):
            a["direction"]["turns"] = invalid
            with self.assertRaises(ValueError):
                intent.choose(a, 48)

    def test_similar_object_different_clips_and_credit(self):
        plan = test_plan()
        with TemporaryDirectory() as d:
            p = Path(d)
            (p / "review").mkdir()
            for i, shot in enumerate(plan["scenes"]):
                img = np.full((480, 270, 3), 225, "u1")
                if i in (0, 4, 10):
                    img[:] = [24, 21, 19]
                    cv.ellipse(
                        img, (110 + i, 200), (50, 35), i * 7, 0, 360, (57, 116, 198), -1
                    )
                imwrite(str(p / f"review/scene{i}.jpg"), img)
            cat = {
                f"v{i}": dict(kind="video", url="local-test", sha256=str(i))
                for i in range(9)
            }
            ticks, found = spotlight.sampled(plan, p, cat)
            self.assertEqual(set(found), {"source"})
            self.assertEqual(len(found["source"]), 3)
            self.assertEqual(ticks[0], 116)
            _, delta = spotlight.sampled(plan, p, cat, [[8, 39]])
            self.assertNotIn("return", delta)
            self.assertTrue(all(2 <= i <= 9 for group in delta.values() for i in group))

    def test_coverage_changes_only_and_no_self_expansion(self):
        plan = test_plan()
        self.assertEqual(
            spotlight.evidence(None, None, plan, [[14, 14.02]], []), ([], {})
        )
        self.assertEqual(spotlight.evidence(None, None, plan, [], []), ([], {}))
        self.assertFalse(spotlight.voice(plan, [[5, 6]], 48, []))
        self.assertTrue(spotlight.wide([[0, 21], [26, 46]], 48))
        marks = spotlight.triptych(plan, [[11.5, 17]], [])
        self.assertEqual(len(marks), 3)
        self.assertEqual(marks[1], 770)
        self.assertTrue(all(575 <= k < 850 for k in marks))

    def test_request_does_not_displace_a_suspect_cut(self):
        plan = test_plan()
        plan["listen"] = [4, 9, 18, 40]
        with TemporaryDirectory() as d:
            p = Path(d)
            save(p / "cut-alerts.json", [])
            save(p / "mapped.json", dict(check_words=[]))
            cues = brief.sound_cues(
                p,
                plan,
                [],
                48,
                dict(audio=dict(suspect=[[25.6, 0]])),
                dict(quiet_bed=[], low_periodicity=[]),
            )
            self.assertIn(25.6, cues)
            self.assertIn(0, cues)
            self.assertIn(48, cues)
            self.assertLessEqual(len(cues), 5)

    def test_observations_must_refer_to_presented_material(self):
        plan = test_plan()
        prompts = dict(
            action=[dict(at=7.23)], sound=spotlight.voice(plan, [[12, 14]], 48)
        )
        good = dict(
            action=dict(at=7.23, evidence="移焦之后才看清手里的票根。"),
            sound=dict(at=12.3, evidence="呼吸先于开门的声音，句尾仍清楚。"),
        )
        spotlight.check(prompts, good)
        for e in (
            {},
            dict(good, action=dict(at=7.89, evidence="这是错误的时码")),
            dict(good, sound=dict(at=14, evidence="试听窗之外的信息")),
            dict(good, sound=dict(at=12, evidence=good["action"]["evidence"])),
            dict(good, action=dict(at=True, evidence="没有实际观看的点")),
        ):
            with self.assertRaises(ValueError):
                spotlight.check(prompts, e)
