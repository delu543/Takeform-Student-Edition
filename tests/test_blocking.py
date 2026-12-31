"""Choreography behaves identically on random seeks, exports, and isolated projects."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from studio.accelerate import span_us
from studio.attention import Meter, inspect, summarize, visual
from studio.blocking import Cast, Lens, Track, auto_position, gain, overview
from studio.runtime import save
from studio.safe import Guard
from studio.stage import Stage


def scene(**kw):
    return dict(at=0.0, end=4.0, base="stage", **kw)


class Motion(unittest.TestCase):
    def test_arc_holds_eases_seek_and_rack(self):
        keys = [
            dict(eye=[160, 700], lead="hand", aperture=6),
            dict(
                at=3.0,
                eye=[840, 700],
                arc=[0, -220],
                lead="print",
                move=2.0,
                camera=[20, -60, 1.15],
                focus=1.0,
                energy=0.6,
            ),
        ]
        q = Track(scene(blocking=keys))
        self.assertEqual(q.sample(1.0)["eye"], (160, 700))
        mid = q.sample(2.0)
        self.assertEqual(mid["eye"], (500, 480))
        self.assertEqual(q.sample(4.0)["lead"], "print")
        self.assertEqual(mid, q.sample(2.0))
        lens = Lens(q, 3.0)
        self.assertEqual(lens.plane(540, 960, 100, 200, depth=1)["blur"], 0)
        p = lens.plane(540, 960, 100, 200, depth=0)
        self.assertEqual((p["x"], p["y"], p["blur"]), (520, 1020, 6))
        self.assertEqual(Lens(q, 4.0).response(), (0.0, 0.0))
        self.assertNotEqual(Lens(q, 2.0).response(), (0.0, 0.0))

    def test_malformed(self):
        for keys in [
            [dict(eye=[1])],
            [dict(at=12)],
            [dict(camera=[0, 0, 0])],
            [dict(move=-1)],
            [dict(at=2.0), dict(at=1.0)],
            [dict(light=float("nan"))],
        ]:
            with self.assertRaises(ValueError):
                Track(scene(blocking=keys))
        for spec in [
            dict(mode="lost"),
            dict(mode="circle", width=0),
            dict(mode="circle", rim=-2),
            dict(mode="close", enter=2, leave=3),
        ]:
            with self.assertRaises(ValueError):
                Cast(scene(cast=spec))

    def test_auto_dock_avoids_the_whole_subject_path(self):
        s = scene(blocking=[dict(eye=[200, 980]), dict(at=4, eye=[210, 470])])
        x, y = auto_position(s, 254, 254)
        self.assertGreater(x, 550)
        self.assertGreater(y, 260)
        t = Cast(
            dict(
                s,
                cast=dict(
                    mode="circle",
                    width=254,
                    enter=0.5,
                    leave=0.5,
                    **{"from": "full", "to": "close"},
                ),
            )
        )
        self.assertEqual(t.at(0)[2:4], (1080.0, 1920.0))
        self.assertEqual(t.at(2)[:2], (x, y))
        self.assertEqual(t.at(4)[5], 1.2)
        self.assertTrue(254 < t.at(0.22)[2] < 1080)

    def test_cast_modes_and_geometry(self):
        for mode in ("full", "close", "circle", "split", "inset", "off"):
            s = Stage(0.2, dry=True)
            s.guard = Guard(0.2)
            Cast(scene(cast=mode)).paint(s, None, 0.2)
        s = Stage(0.2, dry=True)
        s.guard = Guard(0.2)
        with self.assertRaises(ValueError):
            Cast(scene(cast=dict(mode="circle", center=[957, 945]))).paint(s, None, 0.2)

    def test_frame_rounding_at_an_instant_cut(self):
        direct = Cast(dict(scene(), at=1.216667, end=2.416666, cast="close"))
        self.assertEqual(direct.at(73 / 60), direct.pose)
        self.assertEqual(direct.at(145 / 60), direct.pose)
        moving = Cast(
            dict(
                scene(),
                at=1.216667,
                end=2.416666,
                cast=dict(mode="inset", enter=0.2, leave=0.2),
            )
        )
        self.assertEqual(moving.at(73 / 60)[-1], 0)
        self.assertEqual(moving.at(145 / 60)[-1], 0)

    def test_sound_cues_only_change_bed(self):
        a = np.ones((8000, 2), dtype="f")
        gain(a, 2000, [scene()])
        self.assertTrue((a == 1).all())
        gain(a, 2000, [scene(blocking=[dict(bed_db=0), dict(at=2, bed_db=-6)])])
        self.assertAlmostEqual(float(a[0, 0]), 1, places=3)
        self.assertAlmostEqual(float(a[-1, 1]), 10 ** (-0.3), places=4)
        self.assertTrue(np.max(np.abs(np.diff(a, axis=0))) < 0.002)

    def test_study(self):
        s = scene(blocking=[dict(lead="a"), dict(at=2, eye=[30, 700], lead="b")])
        r = overview(dict(scenes=[s, dict(s, at=4, end=5, blocking=[], cast="close")]))
        self.assertEqual(
            (r["cues"], r["cast_changes"], r["study"][0]["lead"]), (2, 1, "b")
        )

    def test_gain_invalidates_only_relevant_sound_inputs(self):
        from studio.accelerate import keys

        s = scene(blocking=[dict(bed_db=-1)])
        plan = dict(scenes=[s], fps=60, captions=[])

        def token():
            return keys(plan, {}, [], "engine", "draw")[0]

        a = token()
        s["blocking"][0]["eye"] = [10, 20]
        self.assertEqual(a, token())
        s["blocking"][0]["bed_db"] = -3
        self.assertNotEqual(a, token())

    def test_concat_rounds_boundaries_not_durations(self):
        for fps in (24, 30, 48, 50, 60):
            starts = np.cumsum([0] + [137, 257, 184, 233, 415, 177] * 32).tolist()
            result = 0
            for a, b in zip(starts, starts[1:]):
                result += span_us(a, b, fps)
                self.assertEqual(round(result * fps / 1000), b * 1000)

    def test_metal_light_and_refraction(self):
        im = np.zeros((256, 256, 3), np.uint8)
        im[:, ::3] = 255
        stage = Stage(0.23)
        stage.rect(540, 960, 1080, 1920, "444444")
        stage.field(234, 414, 320, "FFFFFF", "111111", 0.64, 0.41, pattern=0.4)
        stage.glass(im, 540, 1050, 411, 404, r=86, glint=0.13, edge=43, frost=1.7)
        pixels = stage.finish()
        self.assertGreater(pixels[414, 234, 0], pixels[1521, 900, 0])
        self.assertGreater(float(pixels[950:1130, 370:682].std()), 5)


class Evidence(unittest.TestCase):
    def test_no_false_gaze_on_silence(self):
        y = np.zeros((240, 135), "uint8")
        _, r = visual(y, None)
        self.assertIsNone(r["peak"])

    def test_two_separated_peaks(self):
        y = np.zeros((240, 135), "uint8")
        for x in (12, 101):
            y[50:98:2, x : x + 18] = 245
        _, r = visual(y, None)
        self.assertTrue(r["rival"] > 0.75 and abs(r["peak"][0] - r["other"][0]) > 400)

    def test_no_style_quota(self):
        rows = [
            dict(
                at=i / 4, cast="circle", actor=[205, 1030], peak=[400, 600], motion=0.1
            )
            for i in range(60)
        ]
        q = summarize(rows, 0.25)
        self.assertIn("fixed", {r["kind"] for r in q["review"]})
        self.assertNotIn(
            "fixed", {r["kind"] for r in summarize(rows[:6], 0.25)["review"]}
        )

    def test_sample_cache_and_legacy(self):
        with TemporaryDirectory() as tmp:
            p = Path(tmp)
            save(p / "placements.json", {"0": [["circle", 240, 1000, 230, 230, 1.0]]})
            m = Meter(p, dict(fps=60, scenes=[scene()]))
            for i in range(60):
                m.feed(i, np.zeros((240, 135), "uint8"))
            q = m.finish(p)
            self.assertEqual(q["cast_s"], {"circle": 0.25, "off": 0.75})
            self.assertEqual(inspect(p), q)
            self.assertEqual(len(inspect(p, True)["samples"]), 4)

    def test_old_export_has_unknown_positions(self):
        with TemporaryDirectory() as tmp:
            p = Path(tmp)
            save(p / "edit.json", dict(fps=60, scenes=[scene()]))
            np.save(p / "trace.npy", np.zeros((60, 48, 27), "uint8"))
            self.assertEqual(inspect(p)["cast_s"], {"unknown": 1.0})
