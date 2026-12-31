import unittest
from studio.direction import review_map
from studio.project import timeline


class DirectionTests(unittest.TestCase):
    def setUp(self):
        self.src = {
            k: dict(kind="video", audio=True, duration=60) for k in ("host", "b")
        }
        self.src["still"] = dict(kind="image", sha256="same")
        self.src["copy"] = dict(kind="image", sha256="same")
        self.p = dict(
            fps=50,
            cuts=[
                dict(src="host", start=0, stop=2),
                dict(src="host", start=8, stop=35),
            ],
            scenes=[
                dict(
                    at=0,
                    end=29,
                    base="host",
                    beat="问题",
                    why="保留眼神",
                    sound="独听人声",
                )
            ],
            captions=[[0, 0.42, "这行字应该复查"]],
            music=[],
            silence=[],
        )

    def inspect(self):
        return review_map(self.p, self.src, timeline(self.p, self.src)[0])

    def codes(self):
        return [q["code"] for q in self.inspect()["notes"]]

    def test_join_and_tail(self):
        r = self.inspect()
        self.assertEqual([j["frame"] for j in r["joins"]], [100])
        self.assertEqual(set(self.codes()), {"reading", "join"})
        self.assertTrue(
            {0, 99, 100, 150, 750, 1449} <= {q["frame"] for q in r["proof"]}
        )
        self.p["cuts"][1].update(start=2, stop=29)
        self.assertNotIn("join", self.codes())

    def test_intentional_refrain_is_not_a_fault(self):
        s = self.p["scenes"][0]
        for width in ([980, 980], [980, 1300]):
            s.update(base="stage", layers=[dict(src="still", end=2, pose={"w": width}),
                                           dict(src="copy", at=3)])
            self.assertFalse({"reuse", "still", "photo_motion"} & set(self.codes()))

    def test_single_track_is_a_creative_choice(self):
        self.p.update(
            captions=[[0, 1, "这行字应该复查"]], music=[dict(src="b", at=0, end=29)]
        )
        self.assertNotIn("bed", self.codes())
        self.assertNotIn("reading", self.codes())
        self.p["silence"] = [[3, 4]]
        self.assertNotIn("bed", self.codes())

    def test_short_shot_and_manual_anchors(self):
        self.p["cuts"] = [dict(src="host", start=0, stop=0.34)]
        s = self.p["scenes"][0]
        s.update(end=0.2)
        self.p["scenes"].append(
            dict(s, at=0.2, end=0.34, transition="push", duration=0.14, inspect=[0.24])
        )
        self.p["captions"] = [[0, 0.3, "好"]]
        r = self.inspect()
        self.assertEqual([q["frame"] for q in r["proof"]], [0, 4, 8, 9, 12, 13, 16])
        self.assertIn("director", r["proof"][4]["reasons"])
        for marker in (0.34, 0.1, "word", True, float("inf")):
            self.p["scenes"][1].update(inspect=[marker])
            with self.assertRaisesRegex(ValueError, "inspect"):
                self.inspect()

    def test_generated_frame_and_neighbours(self):
        self.src["b"]["rate"] = "25/1"
        self.p["scenes"][0].update(
            base="stage",
            draw="custom",
            inspect=[3.02],
            layers=[dict(src="b", at=1.02, motion="flow")],
        )
        report = self.inspect()
        self.assertIn("flow", self.codes())
        self.assertEqual(report["scenes"][0]["index"], 0)
        marked = {q["frame"] for q in report["proof"] if "motion" in q["reasons"]}
        self.assertIn(152, marked)
        self.assertTrue(all((i - 51) % 2 == 1 for i in marked))
        self.assertTrue({151, 152, 153} <= {q["frame"] for q in report["proof"]})
        self.src["b"]["rate"] = "50/1"
        self.assertNotIn("flow", self.codes())
