"""No network, external projects, writing personal calibration or staged signatures."""

import tempfile
from pathlib import Path
import unittest
from link_fixture import link
import numpy as np
from studio import accelerate, acceptance, safe, moves


class Incremental(unittest.TestCase):
    def setUp(self):
        self.plan = dict(
            fps=50,
            cuts=[dict(src="host", start=0, stop=6)],
            music=[dict(src="bed", db=-27)],
            captions=[[0.5, 1.5, "原文"], [2, 4, "中段"]],
            scenes=[
                dict(at=0, end=2, base="host"),
                dict(at=2, end=4, base="stage", layers=[dict(src="plate")]),
                dict(at=4, end=6, base="stage", transition="push"),
            ],
        )
        self.seq = [dict(src="host", start=0, stop=6, frame=0, frames=300)]
        self.cat = dict(host="A", bed="B", plate="C")

    def compare(self, change):
        def graph():
            return accelerate.keys(self.plan, self.cat, self.seq, "engine", [])

        old, before = graph()
        change()
        new, after = graph()
        return old != new, [i for i, (a, b) in enumerate(zip(before, after)) if a != b]

    def test_separate_streams(self):
        self.assertEqual(
            self.compare(lambda: self.plan["music"][0].update(db=-32)), (True, [])
        )
        self.assertEqual(
            self.compare(lambda: self.plan["captions"][1].append({"size": 62})),
            (False, [1]),
        )
        self.assertEqual(
            self.compare(lambda: self.plan["captions"].append([3.8, 4.1, "跨场"])),
            (False, [1, 2]),
        )
        self.assertEqual(
            self.compare(lambda: self.cat.update(plate="D")), (False, [1, 2])
        )
        self.assertEqual(
            self.compare(lambda: self.cat.update(host="F")), (True, [0, 1, 2])
        )

    def test_custom_dependencies(self):
        self.plan["scenes"][0]["draw"] = "opening"
        self.assertEqual(self.compare(lambda: self.plan.update(lufs=-13)), (True, [0]))
        self.plan["draw_scope"] = "scene"
        self.assertEqual(self.compare(lambda: self.plan.update(lufs=-18)), (True, []))
        self.plan["score"] = "music"
        self.assertEqual(
            self.compare(lambda: self.plan.update(style={"font": "S"})),
            (True, [0, 1, 2]),
        )

    def test_reject_damage_or_redirect(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            f = root / "one"
            f.mkdir()
            (f / "data").write_bytes(b"test")
            accelerate.commit(f, root / "saved", ["data"])
            self.assertTrue(accelerate.valid(root / "saved", ["data"]))
            with self.subTest(check="redirect"):
                link(root / "link", root / "saved", directory=True)
                self.assertFalse(accelerate.valid(root / "link", ["data"]))
            (root / "saved/data").write_bytes(b"tEst")
            self.assertFalse(accelerate.valid(root / "saved", ["data"]))

    def test_delivery_pixels_not_overlay(self):
        frame = np.full((1920, 1080, 3), 90, dtype="uint8")
        framed = acceptance.guides(frame)
        self.assertEqual(tuple(framed[264, 132]), (173, 240, 133))
        self.assertTrue(
            np.array_equal(framed[400:1180, 192:779], frame[400:1180, 192:779])
        )
        self.assertEqual(int(frame.max()), 90)

    def test_bounded_picks_cover_a_short_host_window(self):
        shots = [
            dict(at=0, end=23, base="stage"),
            dict(at=23, end=24, base="host"),
            dict(at=24, end=180, base="stage"),
        ]
        plan = dict(fps=50, scenes=shots, captions=[[0, 180, "一句话"]])
        a = acceptance.select(plan, 9000)
        self.assertEqual(len(a), 9)
        self.assertTrue(any(23.1 < i / 50 < 23.99 for i in a))
        self.assertTrue(max(a) >= 8800 and min(a) < 150)
        self.assertEqual(len(acceptance.select(self.plan, 300)), 6)
        self.assertEqual(len(acceptance.select(self.plan, 2)), 2)

    def test_rendered_letters_and_reveal(self):
        from studio.stage import Stage

        stage = Stage(0)
        stage.rect(540, 960, 1080, 1920, "161e1e")
        stage.guard = safe.Guard(0)
        moves.kinetic(stage, "还年轻", 1.0, y=540, size=104, face="S", color="ffe2b8")
        self.assertGreater(stage.finish()[460:600, 180:780].max(), 170)
        x = np.zeros((40, 32, 3), dtype="uint8")
        y = x + 200
        reveal = moves.aperture(
            y, dict(previous=x, blend=0.5, scene=dict(pivot=(16, 20)))
        )
        self.assertGreater(reveal[20, 16, 0], 150)
        self.assertEqual(reveal[0, 0, 0], 0)

    def test_match_pose(self):
        params = moves.match(
            (0.5, 0.5), (386, 731), (482, 789), (240, 312), 1, zoom=1.1
        )
        self.assertEqual((params["x"], params["y"]), (482, 789))
        self.assertTrue(safe.inside(safe.projected(**params)))


if __name__ == "__main__":
    unittest.main()
