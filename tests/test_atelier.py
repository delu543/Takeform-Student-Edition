"""Synthetic edge cases for imagery, cadence, audio, installation and delivery."""

import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from studio.images import imwrite
import cv2 as cv
import numpy as np

from studio import arrange, bank, picture, props, safe, sound
from studio.stage import Stage
from studio.runtime import BASE


class Subjects(unittest.TestCase):
    def test_circle_uses_actual_rim(self):
        guard = safe.Guard(.38)
        guard.circle(530, 632, 345, pad=2)
        self.assertFalse(safe.inside([185, 287, 875, 977]))
        for radius in (390, 541, -1, math.nan):
            with self.assertRaises(ValueError):
                guard.circle(530, 632, radius)
        # Empty right-hand corner stays free. Moving a vertex into it must fail.
        triangle = [(530, 300), (902, 746), (540, 1030)]
        guard.contour(triangle)
        # At rail height the right edge crosses x=812 between y=825 and 826.
        guard.contour([(530, 300), (902, 825), (540, 1030)])
        with self.assertRaises(ValueError):
            guard.contour([(530, 300), (902, 826), (540, 1030)])

    def test_animated_source_crop_not_just_output_bounds(self):
        scene = dict(at=0, end=1.02, base="stage", layers=[
            dict(src="take", subject=[.42, .32, .55, .57],
                 pose=dict(cx=[.5, .75, .5])),
        ])
        plan = dict(fps=50, captions=[], scenes=[scene])
        cat = dict(take=dict(width=3840, height=2160, kind="video"))
        with TemporaryDirectory() as folder:
            row, = picture.layout(Path(folder), plan, cat, [])["scenes"]
            self.assertTrue(0 < row["source_crop_s"] < .51)
            with self.assertRaises(ValueError):
                picture.preflight(plan, cat)
            scene["layers"][0]["pose"]["cx"] = .5
            picture.preflight(plan, cat)
            scene["layers"][0]["subject"] = [.44, .33, [.54, .86, .56], .6]
            self.assertEqual(picture.layout(Path(folder), plan, cat, [])["outside"], 1)
            scene["layers"][0].pop("subject")
            picture.preflight(plan, cat)

    def test_subject_clip_and_perspective(self):
        img = np.zeros((220, 220, 4), np.uint8)
        for dry in (True, False):
            st = Stage(0, dry=dry)
            st.guard = safe.Guard(.3)
            st.p(img, 538, 681, w=500, ry=.4, rot=.2, subject=(.25, .25, .75, .75))
            with self.assertRaisesRegex(ValueError, "取景"):
                st.p(img, 538, 681, w=350, z=1.5, subject=(.02, .25, .75, .75))
            with self.assertRaisesRegex(ValueError, "取景"):
                st.p(img, 538, 681, w=350, clip=(0, 0, .6, 1),
                     subject=(.25, .25, .75, .75))
            with self.assertRaisesRegex(ValueError, "安全区"):
                st.p(img, 924, 681, w=350, rot=.5, subject=(.25, .25, .75, .75))

    def test_turntable_honours_alpha_rotation_and_integrity(self):
        with TemporaryDirectory() as name:
            d = Path(name)
            file = d / "shot00000.png"
            image = np.zeros((180, 100, 4), np.uint8)
            with self.assertRaises(ValueError):
                props.dimensions([2, 0])
            cv.rectangle(image, (10, 75), (89, 104), (51, 160, 191, 255), -1)
            imwrite(str(file), image)
            item = dict(path=str(d / "set.mov"), poses=props.index(d, [1, 1], 1))
            props.verify(item)
            s = Stage(0, dry=True)
            s.guard = safe.Guard(0)
            props.place(s, item, w=500, y=395)
            with self.assertRaisesRegex(ValueError, "安全区"):
                props.place(s, item, w=500, y=395, rot=math.pi/2)
            props.place(s, item, w=1400, core=False)
            image[:, 0, 3] = 255
            imwrite(str(file), image)
            with self.assertRaisesRegex(ValueError, "触边"):
                props.index(d, [1, 1], 1)
            with self.assertRaisesRegex(ValueError, "已变"):
                props.verify(item)

    def test_delivery_default(self):
        cmd = picture.encoder(60, "fixture.mp4")
        for name, value in (("-crf","18.6"), ("-maxrate","14M"), ("-bufsize","20M"),
                            ("-preset","fast"), ("-colorspace","bt709"), ("-r","60")):
            self.assertEqual(cmd[cmd.index(name) + 1], value)

    def test_perspective_depth_and_focus_are_independent_of_design(self):
        rendered = []
        def draw(key, **pose):
            rendered.append((key, pose))
        items = [dict(src="near", size=1, position=(0,0,1)),
                 dict(src="far", size=1, position=(0,0,-3))]
        props.space(dict(prop=draw), items, eye=(0,0,5), target=(0,0,0), focal=800,
                    focus=4, defocus=6)
        self.assertEqual([k for k, _ in rendered], ["far", "near"])
        self.assertEqual([o["w"] for _, o in rendered], [100, 200])
        self.assertEqual([o["blur"] for _, o in rendered], [3, 0])
        self.assertIn("position", items[0])


class Soundtrack(unittest.TestCase):
    def test_nonuniform_beat_grid_anchored_to_voice(self):
        at = arrange.phrase(2, 5, 6, drift=.3, swing=.62)
        self.assertEqual((at(0), at(6)), (2, 5))
        self.assertGreater(at(6) - at(5), at(1) - at(0))
        self.assertGreater(at(.5), (at(1)+at(0))/2)
        with self.assertRaises(ValueError):
            at(6.01)

    def test_real_samples_time_envelopes_duck_and_variation(self):
        def play(db, rr):
            bed = np.zeros((96000, 2), "f")
            voice = np.full_like(bed, sound.amp(db))
            band = arrange.Band(bed, voice)
            band.note("piano", 60, .25, .4, pan=.6)
            band.hit("kick", .8, variant=rr, duration=.4)
            self.assertFalse(np.any(bed[:12000]))
            self.assertFalse(np.any(bed[57600:]))
            self.assertEqual(len(band.sources), 2)
            self.assertGreater(np.linalg.norm(bed[:,1]), np.linalg.norm(bed[:,0]))
            self.assertTrue(np.isfinite(bed).all())
            self.assertTrue(np.all(voice == np.float32(sound.amp(db))))
            return bed

        quiet = play(-80, 1)
        loud = play(-10, 1)
        self.assertGreater(np.linalg.norm(quiet), np.linalg.norm(loud))
        np.testing.assert_array_equal(quiet, play(-80, 1))
        self.assertFalse(np.array_equal(quiet, play(-80, 2)))

    def test_catalog_uses_real_offline_files(self):
        root = BASE / "runtime/4.1"
        with patch("subprocess.run", side_effect=AssertionError("no installs")):
            data = bank.inventory(root)
        self.assertEqual(len(data), 12)
        self.assertEqual(len(data["piano"]), 15)
        with TemporaryDirectory() as tmp:
            row = bank.CATALOG["samples"][0]
            path = bank.location(Path(tmp), row)
            path.parent.mkdir(parents=True)
            path.write_bytes(b"unverified")
            with self.assertRaises(ValueError):
                bank.verified(Path(tmp), row)

    def test_mark_music_change_and_weak_word_without_cutting_voice(self):
        voice = np.full((48000*6, 2), .1, "f")
        bed = np.zeros_like(voice)
        bed[96000:144000] = .07
        report = sound.rhythm(voice, bed)
        self.assertTrue(2 <= report["listen"][0] <= 3)
        self.assertLess(abs(report["bed_change_db"][0][0]-2), .2)
        self.assertEqual(sound.rhythm(voice, bed*0), dict(listen=[], bed_change_db=[]))
