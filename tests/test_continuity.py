"""Only synthetic timelines. Counts inform editorial decisions, never ban them."""
from unittest import TestCase
from unittest.mock import patch

from studio import brief, continuity, project, spotlight


def inspect(cuts, shots=(), gaps=(), fps=50):
    plan = dict(fps=fps, scenes=shots, cuts=[
        dict(src=rest[0] if rest else "host", start=x, stop=y) for x, y, *rest in cuts])
    cat = {name: dict(kind="video", audio=True, duration=800) for name in ("host", "other")}
    seq, _ = project.timeline(plan, cat)
    return continuity.analyze(plan, seq, gaps)


class Continuity(TestCase):
    def test_source_order_is_distinct_from_time_and_visibility(self):
        report = inspect([(90, 93), (93, 95), (11, 12), (12, 16, "other")])
        self.assertEqual([r["kind"] for r in report["joins"]],
                         ["continuous", "return", "source"])
        self.assertIsNone(report["summary"]["exposed_joins"])
        self.assertEqual(report["summary"]["jumps_60s"], 1)
        self.assertEqual(report["summary"]["speech_runs"], 3)
        self.assertEqual(report["summary"]["runs_under_2s"], 1)
        self.assertEqual(report["cues"][0]["at"], 5)

    def test_quiet_trim_does_not_fragment_speech_but_can_jump_on_camera(self):
        report = inspect([(0, 1), (2, 3), (2.75, 4)], [dict(at=0, end=4, base="host")],
                         [[1.01, 1.9]])
        self.assertEqual([r["kind"] for r in report["joins"]], ["pause", "overlap"])
        self.assertEqual(report["summary"]["exposed_joins"], 2)
        self.assertEqual(report["summary"]["speech_runs"], 2)

    def test_two_sides_and_actual_insert_coverage(self):
        for layer in (dict(src="plate", at=1.6, end=2),
                      dict(src="plate", at=2, end=2.02)):
            row = dict(base="host", at=0, end=5, layers=[layer])
            self.assertFalse(inspect([(0, 2), (8, 11)], [row])["joins"][0]["exposed"])
        row["layers"] = [dict(src="plate", pose=dict(w=240, h=270))]
        self.assertTrue(inspect([(0, 2), (8, 11)], [row])["joins"][0]["exposed"])
        shots = [dict(base="stage", at=0, end=2), dict(base="host", at=2, end=5)]
        self.assertFalse(inspect([(0, 2), (8, 11)], shots)["joins"][0]["exposed"])
        shots[0]["layers"] = [dict(speaker="circle")]
        self.assertTrue(inspect([(0, 2), (8, 11)], shots)["joins"][0]["exposed"])
        shots[1]["transition"] = "push"
        self.assertFalse(inspect([(0, 2), (8, 11)], shots)["joins"][0]["exposed"])

    def test_flash_vs_two_parts_of_one_take(self):
        shots = [dict(at=0, end=.5, base="host"), dict(at=.5, end=5, base="host"),
                 dict(at=5, end=5.6, base="stage", draw="other"),
                 dict(at=5.6, end=12, base="host")]
        r = inspect([(0, 12)], shots)
        self.assertEqual(r["summary"]["scenes_under_2s"], 2)
        self.assertEqual(r["summary"]["flashes_under_1s"], 1)
        self.assertEqual(r["cues"][0]["at"], 5.3)
        self.assertFalse(continuity.highlights({}, r, [[7, 10]])["review"])

    def test_short_forward_edits_are_audible_before_any_picture(self):
        cuts = [(0, 15), (17, 18), (22, 23), (26, 28), (40, 178)]
        for shots in ([], [dict(at=0, end=157, base="stage", layers=[dict(src="long")])]):
            r = inspect(cuts, shots)
            self.assertEqual(r["summary"]["runs_under_2s"], 2)
            t = r["cues"][0]
            self.assertTrue(15 <= t["at"] <= 17)
            self.assertIn("密集删接原声", t["reasons"])
            self.assertIn("紧邻短语段", t["reasons"])
            self.assertNotIn("真人直切", t["reasons"])
        quiet = inspect(cuts, gaps=[[15, 17], [18, 22], [23, 26], [28, 40]])
        self.assertEqual(quiet["summary"]["pause_trims"], 4)
        self.assertFalse(quiet["cues"])

    def test_full_inserts_in_one_shot_and_see_through_props(self):
        layers = [dict(src="alpha3d", at=2, end=2.5), dict(src="tile", part=0, at=3, end=4),
                  dict(src="logo", pose=dict(w=100), at=5, end=5.1),
                  dict(src="bridge", at=20, end=20.5), dict(src="end", at=21, end=40)]
        plan = dict(fps=50, scenes=[dict(base="host", at=0, end=42, layers=layers)],
                    sets=[dict(id="alpha3d", alpha=True)])
        views = continuity.short_views(plan)
        self.assertEqual([(v["at"], v["seconds"], v["view"]) for v in views],
                         [(20, .5, "media"), (20.5, .5, "host")])
        seq = [dict(src="host", start=0, stop=2, frame=0, frames=100),
               dict(src="host", start=5, stop=45, frame=100, frames=2000)]
        self.assertTrue(continuity.analyze(plan, seq)["joins"][0]["exposed"])

    def test_listen_across_a_cluster_and_bind_observation_to_actual_sample(self):
        r = inspect([(0, 8), (84, 85), (91, 93), (22, 50)],
                    [dict(base="host", at=0, end=39)])
        p = dict(captions=[[9, 11, "因为"], [11, 14, "所以"]])
        focus = continuity.highlights(p, r)
        turn = focus["review"][0]
        self.assertIn("连续跳切", turn["reasons"])
        self.assertEqual([turn["before"], turn["after"]], ["因为", "所以"])
        windows = brief.passage_windows([0, 10, 18, 27, 39], 39, turn["at"])
        self.assertLessEqual(sum(b - a for a, b in windows), 25.001)
        with patch.object(brief, "still", side_effect=lambda m, i, fps: (i / fps, "image")):
            stills, prompts = brief.passage("film", focus, windows, 50, 1950)
        self.assertLess(stills[0][0], 11)
        self.assertGreater(stills[1][0], 11)
        self.assertEqual(prompts[0]["window"], [6.5, 15.5])
        spotlight.check({"continuity": prompts}, {"continuity": dict(at=11, evidence="转折接回了起因和代价")})
        with self.assertRaises(ValueError):
            spotlight.check({"continuity": prompts}, {"continuity": dict(at=30, evidence="落在了不同的段落")})

    def test_voice_rehearsal_spans_cut_and_preserves_envelopes(self):
        import numpy as np
        from studio.sound import R
        seq = [dict(src="host", start=i, stop=i+1, at=i, end=i+1, dialogue=False,
                    fade_in=0, fade_out=0, voice_gain=[[0, -6], [1, -6]]) for i in (0, 1)]
        cat = {"host": dict(path="fake", sha256="fixture")}
        def decode(source, t, length):
            return np.full((length, 2), .25 * (t + 1), dtype="f")
        with patch("studio.sound.fetch", side_effect=decode), patch(
                "studio.runtime.digest", return_value="fixture"):
            start, track = continuity.rehearse(seq, cat, 1, .5)
            self.assertAlmostEqual(start, .75)
            self.assertEqual(track.shape, (R // 2, 2))
            self.assertAlmostEqual(float(track[0, 0]), .25 * 10**(-.3))
            self.assertAlmostEqual(float(track[-1, 1]), .5 * 10**(-.3))
            with self.assertRaises(ValueError):
                continuity.rehearse(seq, cat, 4, .5)
