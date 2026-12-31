"""Offline checks for mixed-media landmarks, demonstrations, movement and provenance."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import json

from studio.images import imwrite
import cv2 as cv
import numpy as np

from studio import fusion, picture, motion, project, reuse, safe, art, spotlight
from studio.runtime import ff, run, save
from studio.stage import Stage


class Compositing(unittest.TestCase):
    def test_source_pin_matches_projection_during_crop(self):
        img = np.zeros((400, 800, 3), np.uint8)
        for dry in (True, False):
            stage = Stage(.3, dry=dry)
            stage.p(img, 420, 510, 400, 400, cx=.3, z=1.25, rot=.11, ry=.2,
                    pins={"physical": (.3, .5), "hidden": (.8, .3)})
            np.testing.assert_allclose(stage.pins["physical"], (420, 510))
            self.assertNotIn("hidden", stage.pins)
            stage.p(img, 420, 510, 400, 400, cx=.3, z=1.25, rot=.11, ry=.2,
                    pins={"handle": (.4, .5)})
            expected = safe.projected(420, 510, 400, 400, ry=.2, rot=.11,
                                      bounds=(.75, .5, .75, .5))
            np.testing.assert_allclose(stage.pins["handle"], expected[:2])

    def test_a_real_split_and_moving_landmark_on_dry_and_rendered_layers(self):
        src = dict(width=400, height=400, kind="image")
        layer = dict(src="photo", pins={"tip": [[.4,.6],.5]}, clip=[0,0,[0,1],1],
                     pose={"w":400,"h":400,"x":490,"y":710})
        img = np.full((400,400,3), 255, np.uint8)
        for i in (0, 49):
            for dry in (True, False):
                st = Stage(i/50, dry=dry)
                st.rect(540, 960, 1080, 1920, "000000")
                picture.material(layer, st, None, i/50, 0, 1, 0,
                                 {0: img}, {"photo": src}, 50)
                self.assertEqual("tip" in st.pins, i == 49)
                if i:
                    np.testing.assert_allclose(st.pins["tip"], (530, 710))
                if not dry:
                    self.assertEqual(bool(st.finish()[710,500].max() > 230), i == 49)

    def test_director_can_point_at_a_whole_change(self):
        shot = dict(at=0, end=14, base="stage", references=["local"], inspect=[.5, 2.5, 10.5])
        plan = dict(scenes=[shot], fps=50)
        self.assertEqual(spotlight.triptych(plan, None, []), [25, 125, 525])
        _, groups = spotlight.sampled(plan, None, {"local": {"kind":"image"}})
        self.assertEqual(groups["source"], [0])

    def test_no_undeclared_still(self):
        with self.assertRaises(ValueError):
            fusion.still(Stage(0, dry=True), {}, [], "other")

    def test_motion_compares_features_not_frame_count(self):
        rng = np.random.default_rng(16)
        card = rng.integers(0, 255, (134,220), dtype=np.uint8)
        def travel(path):
            return motion.measure((card[:,x:x+120].copy() for x in path), 50)
        smooth = travel(range(50))
        stepped = travel([i//5*5 for i in range(50)])
        self.assertEqual(smooth["measured"], 48)
        self.assertEqual(smooth["identical_pairs"], 0)
        self.assertGreater(stepped["identical_pairs"], 32)
        self.assertGreater(stepped["change_p90_px"], smooth["change_p90_px"] + 2)
        flat = motion.measure([np.zeros((100,100),np.uint8)]*6, 50)
        self.assertIn("note", flat)
        self.assertNotIn("change_p90_px", flat)

    def test_motion_roi_and_native_selection(self):
        layer = dict(src="item", part=0, pose=dict(x=500,y=610,w=320,view=[.1,.7]))
        scene = dict(at=1, end=4, layers=[layer])
        plan = dict(fps=50, scenes=[scene])
        cat = {"item": {"poses":{"mesh":"digest"}}}
        self.assertEqual(list(motion.requests(plan, cat))[0]["origin"], "mesh")
        scene["motion_probe"] = dict(at=2.5, span=1.1, roi=[270,370,655,770])
        self.assertEqual(list(motion.requests(plan, cat))[0]["origin"], "authored")
        scene["motion_probe"]["span"] = 3
        with self.assertRaises(ValueError):
            list(motion.requests(plan, cat))


class Catalog(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.current = self.episode("active")
        self.prior = self.episode("prior")
        self.other = self.episode("unused")
        self.a = self.prior / "print.jpg"
        self.b = self.current / "other.png"
        self.pic = np.zeros((256,288,3), np.uint8)
        cv.ellipse(self.pic,(87,76),(49,60),17,0,360,(230,104,58),-1)
        cv.rectangle(self.pic,(99,122),(258,193),(191,220,245),-1)
        imwrite(str(self.a), self.pic)
        imwrite(str(self.b), cv.resize(self.pic, (144,128)))
        self.first = project.source(self.a)
        self.second = project.source(self.b)
        self.folder = self.prior/"builds"/"r1"
        self.folder.mkdir(parents=True)
        save(self.folder/"sources.json", {"old": self.first})
        save(self.folder/"released.json", {"rounds":1})
        self.catalog = {"candidate":self.second}
        save(self.current/"sources.json", self.catalog)
        save(self.current/"edit.json", {"scenes":[{"references":["candidate"]}]})

    def episode(self, key):
        p = self.root/"work"/"takeform"/key
        p.mkdir(parents=True)
        save(p/"episode.json", dict(schema=1, id=key, workspace=str(self.root)))
        return p

    def test_jpeg_is_a_photo_and_can_be_anchored(self):
        self.assertEqual(self.first["kind"], "image")
        self.assertEqual(self.first["duration"], 0)
        save(self.current/"sources.json", dict(photo=self.first))
        (self.current/"analysis").mkdir()
        view = art.plates(self.current, ["photo"], anchor=.7)
        self.assertTrue(Path(view["photo"]["preview"]).is_file())
        st = Stage(.4)
        fusion.still(st, {"photo":self.first}, ["photo"], "photo", 410,650,300,300)
        self.assertGreater(int(st.finish()[550:790,285:540].max()), 120)

    def test_real_match_and_selected_only(self):
        findings = reuse.inspect(self.current)
        self.assertEqual(findings["matches"][0]["reason"], "similar_picture")
        cat = dict(option=self.first, poster=self.second,
                   obj=dict(recipe="r", derived=["poster"], kind="video"))
        plan = {"scenes":[dict(layers=[{"src":"obj"}])]}
        self.assertEqual(set(reuse.select(plan, cat)), {"poster"})
        save(self.current/"sources.json", {"candidate":self.first})
        self.assertEqual(reuse.inspect(self.current)["matches"][0]["reason"], "same_file")
        self.assertEqual(reuse.locator("https://mixkit.co/free-stock-video/new-83/?utm_source=a"),
                         reuse.locator("http://www.mixkit.co/free-stock-video/another-83/"))
        self.assertNotEqual(reuse.locator("https://example.net/watch?id=5"),
                            reuse.locator("https://example.net/watch?id=6"))

    def test_no_art_from_current_edits_or_unused_drafts(self):
        item = self.current/"builds"/"r1"
        item.mkdir(parents=True)
        save(item/"released.json", {})
        save(item/"sources.json", self.catalog)
        drafts = self.other/"builds"/"r2"
        drafts.mkdir(parents=True)
        save(drafts/"sources.json", self.catalog)
        save(self.folder/"sources.json", {"host":self.first})
        self.assertEqual(reuse.inspect(self.current)["earlier_assets"], 0)

    def test_history_portable_without_source_or_absolute_paths(self):
        export = self.root / "portable.json"
        reuse.inspect(self.current, export=export)
        for term in [str(self.root), "prior", "print.jpg", "candidate", "credit", "https:"]:
            self.assertNotIn(term, export.read_text())
        with self.assertRaises(FileExistsError):
            reuse.inspect(self.current, export=export)
        with patch.object(reuse, "released", return_value=({},0,0)):
            result = reuse.inspect(self.current, history=export)
            self.assertEqual(result["earlier_assets"], 1)
            self.assertEqual(result["match_count"], 1)
        self.assertEqual(set(json.loads(export.read_text())["records"][0]),
                         {"episode","sha","url","frames"})

    def test_video_after_transcode_and_real_encoded_measurement(self):
        a, b = self.root/"full.mp4", self.root/"scaled.mp4"
        run(*ff("-f", "lavfi", "-i", "testsrc2=s=320x180:r=25:d=3", "-c:v", "libx264", a))
        run(*ff("-i", a, "-vf", "scale=224:126", "-c:v", "libx264", "-crf", 26, b))
        self.assertGreaterEqual(reuse.similar(dict(frames=reuse.sample(a, 3)),
                                              dict(frames=reuse.sample(b, 3))), 3)
        out = motion.inspect(a, .5, 1, [62,40,217,139])
        self.assertEqual(out["frames"], 25)
        self.assertGreater(out["measured"], 6)

    def test_future_match_from_private_index_when_original_moves(self):
        save(self.prior / "edit.json", {"references": ["old"]})
        save(self.prior / "sources.json", {"old": dict(self.first)})
        reuse.inspect(self.prior, candidate=self.folder)
        self.a.rename(self.prior / "relocated.jpg")
        result = reuse.inspect(self.current)
        self.assertEqual(result["earlier_visual"], 1)
        self.assertEqual(result["matches"][0]["reason"], "similar_picture")

    def test_no_cross_episode_file_traversal(self):
        other = self.root/"not-in-episode.jpg"
        imwrite(str(other), self.pic)
        save(self.folder/"sources.json", {"unused":project.source(other)})
        with patch.object(reuse, "sample", return_value=[]) as sample:
            result = reuse.inspect(self.current)
            self.assertTrue(all(x.args[0] != other for x in sample.call_args_list))
        self.assertEqual(result["earlier_visual"], 0)
