import unittest

from studio.direction import review_map
from studio.project import timeline
from studio.narrative import trace_story, visual_subjects


class NarrativeTests(unittest.TestCase):
    def setUp(self):
        self.sources = {
            name: dict(kind="video", audio=True, duration=30, sha256=name)
            for name in ("host", "b")
        }
        self.plan = dict(
            fps=50,
            captions=[],
            music=[],
            silence=[],
            cuts=[
                dict(src="host", start=5.0, stop=6.0),
                dict(src="host", start=0, stop=1.0),
            ],
            scenes=[
                dict(
                    at=i,
                    end=i + 1,
                    base="stage",
                    beat="说明",
                    why="展示关系",
                    sound="独听",
                    draw=draw,
                    layers=[dict(src=src)],
                )
                for i, draw, src in [(0, "first", "host"), (1, "second", "b")]
            ],
        )

    def report(self):
        return review_map(self.plan, self.sources, timeline(self.plan, self.sources)[0])

    def test_compatibility(self):
        report = self.report()
        self.assertFalse(report["story"] or report["motifs"] or report["notes"])
        self.assertFalse(any("story" in p["reasons"] for p in report["proof"]))

    def test_partial_and_complete_loss_are_visible(self):
        self.plan.update(
            story=[
                dict(label="转折", marks=[0, 2.6, 5.88]),
                dict(label="代价", marks=[7.3]),
            ]
        )
        report = self.report()
        self.assertEqual([g["missing"] for g in report["story"]], [[2.6], [7.3]])
        self.assertEqual(
            len([n for n in report["notes"] if n["code"] == "omission"]), 2
        )
        self.assertEqual(report["story"][0]["points"][0]["at"], [1.0])
        self.assertEqual(
            {p["frame"] for p in report["proof"] if "story" in p["reasons"]}, {44, 50}
        )
        self.plan["cuts"] = [dict(src="host", start=0, stop=9)]
        self.assertTrue(all(not row["missing"] for row in self.report()["story"]))

    def test_exclusive_out_room_tone_and_replay(self):
        self.plan["cuts"] += [
            dict(src="host", start=6, stop=7, dialogue=False),
            dict(src="host", start=0, stop=1),
        ]
        self.plan.update(story=[dict(label="条件", marks=[0, 1, 6, 6.2])])
        group = self.report()["story"][0]
        self.assertEqual(group["points"][0]["frames"], [50, 150])
        self.assertEqual(group["missing"], [1, 6, 6.2])

    def test_frame_rounding(self):
        self.plan["cuts"] = [
            dict(src="host", start=0, stop=1.008),
            dict(src="host", start=2, stop=2.994),
        ]
        self.plan.update(story=[dict(label="转折", marks=[0.999, 1.001, 2.993, 2.995])])
        self.assertEqual(self.report()["story"][0]["missing"], [1.001, 2.995])

    def test_non_host_context(self):
        self.plan.update(story=[dict(label="证人", src="b", marks=[0.25])])
        self.assertEqual(self.report()["story"][0]["missing"], [0.25])
        selected = {"host": self.sources["host"]}
        seq = timeline(self.plan, self.sources)[0]
        self.assertEqual(
            trace_story(self.plan, selected, seq, selected_only=True)[0]["missing"],
            [0.25],
        )
        self.plan["cuts"][1].update(src="b", dialogue=True)
        self.assertEqual(self.report()["story"][0]["points"][0]["at"], [1.24])

    def test_changed_art_same_object(self):
        a, b = self.plan["scenes"]
        a.update(motif="台灯 A")
        b.update(motif=" 台灯  ａ ")
        r = self.report()
        self.assertFalse(r["notes"])
        self.assertEqual(r["motifs"][0]["frames"], 100)
        b.update(callback="从熄灭到点亮，说明有人回来")
        r = self.report()
        self.assertFalse(r["notes"])
        self.assertEqual(len(r["motifs"][0]["uses"]), 2)
        self.assertTrue(any("motif" in p["reasons"] for p in r["proof"]))

    def test_bad_contract(self):
        for item in [
            None,
            123,
            dict(label="x", src="z", marks=[0]),
            dict(label=" ", marks=[0]),
        ] + [
            dict(label="x", marks=m)
            for m in [[], [False], [1, 1], [-1], [30], [float("nan")], ["1"], [{}]]
        ]:
            self.plan["story"] = [item]
            with self.assertRaisesRegex(ValueError, "story"):
                trace_story(self.plan, self.sources, [])
        self.plan["story"] = []
        for data in [
            dict(callback="a"),
            dict(motif=""),
            dict(motif="x", callback=True),
        ]:
            with self.assertRaises(ValueError):
                visual_subjects(dict(fps=50, scenes=[dict(at=0, end=1, **data)]))
