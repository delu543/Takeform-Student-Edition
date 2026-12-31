"""No personal episode. Exercise the same font, vector, sound and frame paths as the CLI."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from studio.images import imwrite
import cv2 as cv
import numpy as np
import skia
from studio import safe, art, picture, desk, spotlight, typekit
from studio.runtime import load, save
from studio.stage import Stage, ink
from studio.vector import svg


class Visuals(TestCase):
    def test_tail_noise_cannot_consume_the_only_interior_audition(self):
        lines = [
            dict(at=0, end=2.1, level=-18, text="还是上次的答案。"),
            dict(at=3.7, end=4.4, level=-19, text="真的？"),
            dict(at=6.5, end=8.6, level=-18, text="我当时也是这么想的。"),
            dict(at=15, end=15.1, level=None, text=""),
        ]
        gaps = [(8.7, 15), (4.5, 6.6), (2.1, 3.8)]
        start = desk.passage(lines, gaps)
        self.assertLess(start, 2.1)
        self.assertGreater(start + 5, 4.4)
        self.assertIsNone(desk.passage(lines, gaps[:1]))

    def test_runnable_vector_example(self):
        import re
        from studio.runtime import ROOT

        doc = (ROOT / "skills/takeform/api/visuals.md").read_text()
        examples = re.findall(r"```python\n(.*?)```", doc, re.S)
        self.assertTrue(examples)
        ns = {}
        for example in examples:
            exec(example, ns)
        st = Stage(0.5)
        ns["trace"](st, {"u": 0.5})
        self.assertGreater(st.finish().std(), 1)
        seen = []
        for i in range(51):
            ns["depth"](st, dict(u=i/50, prop=lambda k, **o: seen.append((k, o))))
        st = Stage(.4)
        ns["detail"](st, dict(u=.65, pin=lambda name: (400, 560)))
        self.assertGreater(st.finish().std(), .1)
        self.assertEqual(len(seen), 102)
        self.assertTrue(all(k == "parts" and 0 <= o["view"] <= 1 for k, o in seen))

    def test_licenses_and_variable_outlines(self):
        catalog = typekit.inventory()
        self.assertGreaterEqual(len(catalog), 9)
        self.assertIn("wght", catalog["serif"]["axes"])
        for key in catalog:
            self.assertIn("Version 1.1", Path(catalog[key]["license"]).read_text())
            self.assertGreater(typekit.font(key, 72).path("我 42").countPoints(), 20)
        self.assertGreater(
            ink("字", 88, "sans:850")[:, :, 3].sum(),
            ink("字", 88, "sans:300")[:, :, 3].sum() * 1.6,
        )

    def test_kerning_tracking_and_fallback(self):
        f = typekit.font("grotesk:650+serif:720", 92)
        self.assertEqual(typekit.pick(f.chain, "我"), "serif:720")
        self.assertEqual(typekit.pick(f.chain, "7"), "grotesk:650")
        self.assertLess(f.getlength("AV"), f.getlength("A") + f.getlength("V"))
        self.assertAlmostEqual(f.getlength("我42", 2) - f.getlength("我42"), 4)
        self.assertFalse(f.path("我42").isEmpty())

    def test_svg_alpha_and_raster_cache(self):
        doc = '<svg viewBox="0 0 100 100"><circle cx="50" cy="50" r="22" fill="#dd8030"/></svg>'
        a = svg(doc, 100, 100)
        self.assertIs(a, svg(doc, 100, 100))
        self.assertEqual(a[0, 0, 3], 0)
        self.assertEqual(tuple(a[50, 50]), (48, 128, 221, 255))
        plan = dict(
            fps=25,
            captions=[],
            scenes=[
                dict(
                    base="stage",
                    at=0,
                    end=0.12,
                    layers=[dict(svg=doc, pose=dict(rot=[0.0, 0.3]))],
                )
            ],
        )
        picture.preflight(plan, {})

    def test_vector_pass_uses_clock_and_straight_alpha(self):
        def layer(stage):
            def draw(canvas):
                canvas.drawCircle(
                    40 + stage.t * 70, 72, 21, skia.Paint(Color=skia.ColorRED)
                )

            stage.rect(540, 960, 1080, 1920, "003375")
            stage.vector(draw, w=150, h=150)

        a, b = Stage(0), Stage(1)
        layer(a)
        layer(b)
        first, last = a.finish(), b.finish()
        self.assertGreater(first[960, 505, 2], 215)
        self.assertGreater(last[960, 575, 2], 215)
        self.assertLess(last[960, 505, 2], 15)

    def test_lane_by_height_and_width(self):
        self.assertEqual(safe.lane(600), (540, 804))
        self.assertEqual(safe.lane(1250), (472, 668))
        for text, centered in [("短问", True), ("一句话里有八个字", False)]:
            st = Stage(0, dry=True)
            st.guard = safe.Guard(0.5)
            picture.title(st, text, 1, 0.5, {})
            (box,) = st.guard.type_boxes
            self.assertFalse(safe.overlaps(box))
            if centered:
                self.assertEqual((box[0] + box[2]) / 2, 540)
            else:
                self.assertGreater(box[2] - box[0], 600)
        self.assertEqual(safe.overlaps((132, 264, 948, 876)), [])
        self.assertTrue(safe.overlaps((132, 264, 948, 877)))

    def test_ui_only_blocks_meaning(self):
        st = Stage(0, dry=True)
        st.guard = safe.Guard(0)
        st.p(np.zeros((5, 5, 3), np.uint8), w=1080, h=1920)
        st.rect(1024, 1400, 180, 220)
        with self.assertRaises(ValueError):
            st.p(ink("重要", 88), x=1024, y=1300, bleed=True)
        with self.assertRaises(ValueError):
            st.vector(lambda canvas: None, core=True)
        st.guard.protect((140, 280, 800, 1380))

    def test_data_cut_does_not_shrink_wide_source_to_608p(self):
        from unittest.mock import patch

        row = dict(src="plate")
        cat = dict(plate=dict(kind="video", width=3840, height=2160))
        with patch.object(picture, "Frames") as reader:
            reader.return_value.read.return_value = np.zeros((32, 54, 3), np.uint8)
            stage = Stage(0)
            picture.material(row, stage, None, 0, 0, 1, 1, {}, cat, 50)
            opts = reader.call_args.kwargs
            self.assertEqual((opts["width"], opts["height"]), (1080, 1920))

    def test_review_targets_mismatched_test_plate(self):
        plan = dict(
            fps=50,
            scenes=[
                dict(
                    at=0, end=16, base="stage", layers=[dict(src="plate", at=3, end=5)]
                )
            ],
            captions=[[3, 5, "你真用过它吗？"]],
        )
        with TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "review").mkdir()
            imwrite(
                str(d / "review/scene0.jpg"), np.full((480, 270, 3), 24, np.uint8)
            )
            catalog = dict(plate=dict(kind="image", path="原声停顿测试波形图.png"))
            save(d / "sources.json", catalog)
            audit = art.inspect(plan, catalog, d)
            self.assertEqual(audit["dark_sample_pct"], 100)
            (at,) = audit["inspect"]
            self.assertTrue(3 < at < 5)
            (first,) = load(d / "art.json")
            self.assertIn("你真用过", first["line"])
            self.assertIn("测试", first["notes"][0])
            self.assertEqual(spotlight.sampled(plan, d, catalog)[1], {"source": [0]})

    def test_voice_relative_music_and_quiet(self):
        x = np.random.default_rng(35).normal(size=(24000, 2)).astype("f")
        a = np.roll(x, 850, axis=0)
        soft = desk.relative(x, x + a * 0.05, 24000)
        loud = desk.relative(x, x + a * 0.5, 24000)
        self.assertAlmostEqual(loud["bed_p90_db"] - soft["bed_p90_db"], 20, delta=0.2)
        self.assertEqual(desk.relative(0 * x, x, 24000), dict(active=0))

    def test_long_recording_output_is_bounded(self):
        from unittest.mock import patch
        from json import dumps

        with TemporaryDirectory() as tmp:
            d = Path(tmp)
            lines = [dict(start=i, end=i + 1, text="完整的一句话") for i in range(1800)]
            save(d / "asr.json", dict(segments=lines))
            save(
                d / "breaths.json",
                dict(intervals=[[i + 0.7, i + 0.95] for i in range(1800)]),
            )
            with patch.object(
                desk, "levels", return_value=dict(lufs=-21, true_peak=-2)
            ):
                desk.analyze(
                    d,
                    dict(path="speech", start=0, duration=1800),
                    np.full(180000, -24.0),
                    -45,
                )
            record = load(d / "desk.json")
            self.assertEqual(record["summary"]["hops"], 180000)
            self.assertLess(len(dumps(record["summary"])), 800)
            self.assertEqual((d / "speech.txt").read_text().count("完整"), 1800)
            self.assertFalse(list(d.glob("*.mp3")))
