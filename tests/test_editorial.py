"""Synthetics only. Exercise different evidentiary needs, never a prescribed look."""

from pathlib import Path
import json
import re
from tempfile import TemporaryDirectory
import unittest

from studio.images import imwrite
import cv2 as cv
import numpy as np
import skia

from studio import editorial, fusion, picture, safe, sequence, spotlight
from studio.attention import Meter
from studio.runtime import save
from studio.stage import Stage


class ImagePlane(unittest.TestCase):
    def test_shipped_skill_examples_on_real_frames(self):
        from studio.runtime import ROOT

        guide = (ROOT / "skills/takeform/api/editorial.md").read_text()
        layer = json.loads(re.search(r"```json\n(.*?)```", guide, re.S).group(1))
        ns = {}
        for example in re.findall(r"```python\n(.*?)```", guide, re.S):
            exec(compile(example, "api/editorial.md", "exec"), ns)
        plate = np.full((540, 960, 3), (92, 135, 116), np.uint8)
        cat = dict(valve=dict(kind="video", width=960, height=540))
        for i in (0, 12, 24):
            s = Stage(i/25)
            s.guard = safe.Guard(s.t)
            picture.material(layer, s, None, s.t, 0, 1, 0, {0: plate}, cat, 25)
            ctx = dict(pin=s.pins.get, protect=s.guard.protect, u=i/24)
            ns["follow"](s, ctx)
            ns["opening"](s, ctx)
            self.assertIn("video", s.media)
            self.assertGreater(s.finish().std(), 2)

    def test_rotate_at_an_off_centre_feature_without_uncovering_corners(self):
        rng = np.random.default_rng(81)
        for _ in range(240):
            u, v = rng.uniform(.12, .88, 2)
            x, y = rng.uniform(95, 930), rng.uniform(240, 1400)
            angle = rng.uniform(-2, 2)
            pose = editorial.cover_pose(rng.uniform(.4, 2.6), (u, v), x=x, y=y,
                                        z=rng.uniform(1., 1.4), rot=angle)
            del pose["uv"]
            box = safe.projected(**pose, bounds=(u, v, u, v))
            np.testing.assert_allclose(box[:2], [x, y])
            c, s = np.cos(angle), np.sin(angle)
            for a in (0, 1080):
                for b in (0, 1920):
                    i, j = a - pose["x"], b - pose["y"]
                    self.assertLess(abs(c*i+s*j), pose["w"]/2)
                    self.assertLess(abs(c*j-s*i), pose["h"]/2)
        with self.assertRaises(ValueError):
            editorial.cover_pose(1, [1, .3])
        with self.assertRaises(ValueError):
            editorial.cover_pose(1, [.5, .5], z=.95)

    def test_animated_camera_and_still_match_through_the_same_pin(self):
        with TemporaryDirectory() as tmp:
            file = Path(tmp) / "synthetic.png"
            raw = np.full((360, 640, 3), (28, 172, 221), np.uint8)
            self.assertTrue(imwrite(str(file), raw))
            cat = dict(site=dict(kind="image", width=640, height=360, sha256="test", path=str(file)))
            row = dict(src="site", cover=[.38, .4], pins={"wall": [.38, .4]},
                       pose=dict(rot=[-.27, .31], x=[311, 605], y=645, z=[1., 1.12]),
                       subject=[.37, .39, .39, .41])
            for i in (0, 11, 24):
                pose = {k: picture.anim(v, i/24) for k, v in row["pose"].items()}
                for dry in (True, False):
                    st = Stage(i/25, dry=dry)
                    st.guard = safe.Guard(st.t)
                    picture.material(row, st, None, st.t, 0, 1, 0, {0: raw}, cat, 25)
                    np.testing.assert_allclose(st.pins["wall"], (pose["x"], 645))
                    other = Stage(st.t, dry=dry)
                    fusion.still(other, cat, {"site"}, "site", cover=row["cover"],
                                 pins=row["pins"], **pose)
                    self.assertEqual(st.pins, other.pins)
                    if not dry:
                        img = st.finish()
                        self.assertGreater(int(img[:, :, 2].min()), 210)
                        np.testing.assert_array_equal(img, other.finish())
            for bad in (dict(core=True), dict(plane={}), dict(decode=[60, 60])):
                with self.assertRaises(ValueError):
                    safe.scene(dict(layers=[dict(row, **bad)]))
            row["subject"] = [0, .1, .9, .9]
            with self.assertRaises(ValueError):
                picture.preflight(dict(fps=25, captions=[], scenes=[
                    dict(at=0, end=1, base="stage", layers=[row])]), cat)

    def test_letter_window_tracks_ink_and_does_not_pollute_underplate(self):
        path = editorial.lettering("风 O", "sans:720", 218, 490, 580, tracking=4)
        for dry in (True, False):
            s = Stage(.4, dry=dry)
            s.guard = safe.Guard(s.t)
            s.rect(540, 960, 1080, 1920, "ffffff")
            editorial.window(s, path, "090909")
            self.assertEqual(s.guard.type_boxes, [tuple(path.computeTightBounds())])
            if not dry:
                self.assertEqual(s.media, {"vector", "type"})
                self.assertGreater(s.finish(lettering=False).min(), 250)
                image = s.finish()
                self.assertGreater((image[:, :, 0] > 210).sum(), 9000)
                self.assertLess(image[0, 0].max(), 13)
            with self.assertRaises(ValueError):
                editorial.window(s, editorial.lettering("风", "B", 175, 15, 300), "000000")

    def test_disconnected_contours_have_one_distance_clock(self):
        path = skia.Path().moveTo(0, 0).lineTo(10, 0).moveTo(4, 42).lineTo(4, 72)
        route, head = editorial.trim(path, .5)
        np.testing.assert_allclose(head, (4, 52))
        self.assertEqual(skia.PathMeasure(route, False).getLength(), 10)
        route, head = editorial.trim(path, .75, .5)
        np.testing.assert_allclose(head, (4, 62))
        self.assertEqual(skia.PathMeasure(route, False).getLength(), 10)
        self.assertIsNone(editorial.trim(path, 0)[1])
        with self.assertRaises(ValueError):
            editorial.trim(path, .2, .3)


class ContinuousReview(unittest.TestCase):
    def test_global_translation_zoom_and_an_independent_object(self):
        a = np.random.default_rng(5).integers(20, 210, (92, 81), dtype="uint8")
        self.assertEqual(sequence.change(a, a), "hold")
        for rot, z in [(0, 1), (.5, 1.025)]:
            m = cv.getRotationMatrix2D((41, 46), rot, z)
            m[0, 2] += 1
            b = cv.warpAffine(a, m, a.shape[::-1])
            self.assertEqual(sequence.change(a, b), "plane")
            b[33:62, 25:46] = 255
            self.assertEqual(sequence.change(a, b), "local")
        self.assertEqual(sequence.change(a*0, a), "unknown")

    def test_rainfall_map_and_witness_are_different_cases(self):
        cat = dict(rain=dict(kind="image"), model=dict(kind="video", rig="sensor"))
        draft = dict(captions=[[1, 2, "水去了哪里"]], fps=24, scenes=[
            dict(base="stage", at=i*3, end=(i+1)*3, references=["rain"]) for i in range(3)])
        self.assertEqual(sequence.preparation(draft, cat)["passages"], 1)
        self.assertEqual(sequence.declared(dict(references=["model"]), cat), ["spatial"])
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            save(folder / "sources.json", cat)
            rows = {str(i): ["image"] for i in range(0, 216, 6)}
            tile = np.random.default_rng(8).integers(20, 221, (240, 135), dtype=np.uint8)

            def read():
                save(folder / "media.json", rows)
                meter = Meter(folder, draft)
                for i in range(0, 216, 6):
                    meter.feed(i, tile)
                return meter.report()
            result = read()["summary"]["sequence"]
            self.assertEqual(result["recorded"], 3)
            self.assertEqual(result["study"][0]["kind"], "sequence")
            self.assertEqual(sequence.review(draft, result, []), [])
            local = sequence.review(draft, result, [[1.1, 1.2]])
            self.assertEqual((local[0]["inspect_at"], local[0]["line"]), (1.1, "水去了哪里"))
            # Unused photo references must not outweigh the actual submitted host.
            rows = {k: ["host"] for k in rows}
            self.assertEqual(read()["summary"]["sequence"]["study"], [])

    def test_colour_handoff_respects_the_director_and_delta_bounds(self):
        plan = dict(fps=50, scenes=[dict(base="stage", at=i*7, end=7*(i+1)) for i in range(2)])
        rows = [dict(scene=i, cast="off", peak=[310, 590], rival=.1, media=[medium])
                for i, medium in enumerate(("image", "vector"))]
        tones = {i: sequence.tone(np.full((60, 48, 3), i*181, "u1")) for i in range(2)}
        q, _ = sequence.passage(plan, {}, rows, tones)
        self.assertEqual(q["study"][0]["kind"], "bridge")
        actual = spotlight.triptych(plan, None, [], q["study"])
        self.assertTrue(actual[0] < 350 == actual[1] < actual[-1])
        self.assertTrue(all(k < 350 for k in spotlight.triptych(plan, [[0, 7]], [], q["study"])))
        plan["scenes"][1]["inspect"] = [8, 9, 11]
        self.assertEqual(spotlight.triptych(plan, None, [], q["study"]), [400, 450, 550])
