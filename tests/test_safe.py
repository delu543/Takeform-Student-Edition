"""Exercise geometry, Metal and the mobile delivery contract without personal footage."""

import math
import unittest

import numpy as np
from studio import safe, picture
from studio.stage import Stage, words


def plan(*rows, **extra):
    return dict(
        fps=50,
        scenes=[dict(at=0, end=1, base="stage", layers=rows, **extra)],
        captions=[[0, 1, "第一句完整的话"]],
    )


class Mobile(unittest.TestCase):
    def test_motion_clearance_for_custom_draw_in_one_frame(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as tmp:
            p = Path(tmp).resolve()
            (p / "scenes").mkdir()
            (p / "scenes/draw.py").write_text(
                "def test(st, ctx):\n"
                "    y = 870 if ctx['frame'] == 28 else 812\n"
                "    st.rect(843, y, 10, 10, 'ffffff', rot=.785, bleed=False)\n"
            )
            edit = plan(draw="test", uses_host=False)
            stats = picture.layout(p, edit, {}, [])
            self.assertEqual(stats["outside"], 1)
            row, = stats["scenes"]
            self.assertEqual(row["frames"], 50)
            self.assertEqual(row["first_out_s"], .56)
            self.assertEqual(row["edge"], "rail_y")
            self.assertAlmostEqual(row["clearance_px"], -1.08, places=2)
            edit["scenes"][0]["uses_host"] = True
            self.assertIn("pixel_pass", picture.layout(p, edit, {}, [])["scenes"][0])

    def test_measurement_does_not_relax_guard(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as tmp:
            edit = plan(dict(bar="ffffff", core=True, pose=dict(x=843, y=871, w=10, h=12)))
            self.assertEqual(picture.layout(Path(tmp), edit, {}, [])["outside"], 1)
            with self.assertRaisesRegex(ValueError, "安全区"):
                picture.preflight(edit, {})

    def test_cover_intersection(self):
        self.assertEqual(safe.SIDES, {"20:9": 108, "19.5:9": 97, "16:9": 0})
        self.assertEqual(safe.PREVIEW, 240)
        l, t, r, b = safe.BOX
        for dx in safe.SIDES.values():
            for top, right, bottom in safe.UI.values():
                self.assertGreaterEqual(
                    min(l - dx, t - top, 1080 - dx - r, 1920 - bottom - b,
                        1080 - dx - right - safe.NOTCH[0]), 24
                )
        self.assertTrue(240 < t < b < 1680)

    def test_guard_is_strict_and_does_not_reframe(self):
        guard = safe.Guard(7.5)
        l, t, r, b = safe.BOX
        self.assertEqual(safe.CENTER, (l + r) / 2)
        self.assertEqual(safe.CENTER, 540)
        self.assertTrue(safe.inside((l, t, r, safe.NOTCH[1])))
        self.assertFalse(safe.inside((l, t, r, safe.NOTCH[1]+1)))
        full = (l, t, safe.NOTCH[0], b)
        guard.protect(full)
        self.assertTrue(guard.declared)
        for i, change in enumerate((-1, -1, 1, 1)):
            altered = list(full)
            altered[i] += change
            with self.assertRaisesRegex(ValueError, "7.500s"):
                guard(altered)
        for box in ([], None, [400, 400, 200, 700], [200, math.nan, 600, 700]):
            with self.assertRaises(ValueError):
                guard.protect(box)

    def test_explicit_pixels_and_presentation(self):
        v = dict(
            width=1080,
            height=1920,
            sample_aspect_ratio="1:1",
            display_aspect_ratio="9:16",
        )
        self.assertEqual(safe.check_format(v)["box"], list(safe.BOX))
        for patch in (
            dict(sample_aspect_ratio=None),
            dict(display_aspect_ratio="1:1"),
            dict(width=720),
            dict(side_data_list=[dict(rotation=90)]),
        ):
            with self.assertRaises(ValueError):
                safe.check_format({**v, **patch})

    def test_two_safe_labels_can_still_collide(self):
        st = Stage(0, dry=True)
        guard = st.guard = safe.Guard(0)
        words(st, "一句反问", 480, 1248, 100, shade=0.5)
        split = len(guard.type_boxes)
        self.assertEqual(split, 1)  # shadow layers are not labels
        words(st, "新的字幕", 480, 1280, 62)
        self.assertEqual(guard.caption_risk(split), "同镜")
        self.assertIsNone(guard.caption_risk(len(guard.type_boxes)))

    def test_a_wipe_carries_type_but_not_the_previous_subtitle(self):
        guard = safe.Guard(0)
        guard.type_boxes.append((250, 1230, 722, 1310))
        self.assertEqual(guard.caption_risk(0, [(260, 1180, 702, 1270)]), "转场")
        self.assertIsNone(guard.caption_risk(0, [(260, 1050, 702, 1150)]))
        self.assertIsNone(guard.caption_risk(0, [(160, 1230, 222, 1310)]))
        self.assertIsNone(guard.caption_risk(0))

    def test_text_contact_in_one_frame_is_a_review_cue(self):
        from studio.brief import alerts

        rows = [[2.12, 2.14, "同镜"]]
        video = dict(holds=[], flat=[], cadence=[], text_overlap=rows)
        self.assertEqual(alerts(dict(video=video, warnings=[])), {"text_overlap": rows})
        video["text_overlap"] = []
        self.assertEqual(alerts(dict(video=video, warnings=[])), {})

    def test_background_only_exemption(self):
        a = dict(bar="fafafa", pose=dict(w=1080, h=1920, y=960), bleed=True)
        picture.preflight(plan(a), {})
        for bad in (
            dict(a, bleed=False),
            dict(speaker="circle", bleed=True),
            dict(text="文字", bleed=True),
            dict(text="文字", pose=dict(bleed=True)),
            dict(text="边界", bleed=True),
        ):
            with self.assertRaises(ValueError):
                picture.preflight(plan(bad), {})
        safe.scene(dict(base="film", at=0))
        for shot in (
            dict(base="host", at=0, focus=[100, 520, 480, 970]),
        ):
            with self.assertRaises(ValueError):
                safe.scene(shot)

    def test_pixels_not_just_centres_and_endpoints(self):
        for row in (
            dict(speaker="circle", pose=dict(x=212)),
            dict(src="card", pose=dict(w=680)),
            dict(text="越界的副标题", pose=dict(x=720, size=54)),
            dict(bar="ffffff", pose=dict(w=602, h=470, rot=[0, math.pi / 2])),
            dict(bar="ffffff", pose=dict(w=160, h=230, x=[400, 818, 400])),
        ):
            with self.assertRaisesRegex(ValueError, "安全区"):
                picture.preflight(
                    plan(dict(row, core=True)), {"card": dict(kind="image", width=640, height=360)}
                )
        picture.preflight(
            plan(
                dict(text="迟些", at=0.52, end=1, cascade=0.3),
                dict(speaker="circle", pose=dict(x=330, y=510)),
            ),
            {},
        )

    def test_subtitle_modes_across_rates_and_overrides(self):
        for txt, style in [("观点为什么|会改变", {}), ("一个问题|值得回答", {"mode":"punch"})]:
            stage = Stage(.8, dry=True)
            guard = stage.guard = safe.Guard(.8)
            picture.title(stage, txt, 1, .8, style)
            self.assertEqual(len(guard.type_boxes), 2)
            for left, top, right, bottom in guard.type_boxes:
                self.assertFalse(safe.overlaps((left, top, right, bottom)))
                self.assertGreater(bottom-top, 45)
        for fps in [48, 50, 60]:
            p = plan()
            p["fps"] = fps
            p["captions"] = [
                [0, 0.5, "语气和结尾都是完整的"],
                [0.5, 1, "一个问题|值得回答", dict(mode="punch")],
            ]
            picture.preflight(p, {})
            p["captions"][1][3].update(y=1428)
            with self.assertRaisesRegex(ValueError, "字幕"):
                picture.preflight(p, {})
            p["captions"] = [[0, 1, "在这里"]]
            p["scenes"][0]["style"] = dict(x=951)
            with self.assertRaisesRegex(ValueError, "字幕"):
                picture.preflight(p, {})

    def test_full_bleed_is_independent_of_readable_subject(self):
        stage = Stage(0, dry=True)
        stage.guard = safe.Guard(0)
        pixels = np.broadcast_to(np.uint8(255), (1920, 1080, 3))
        stage.p(pixels, bleed=True)
        self.assertFalse(stage.guard.declared)
        with self.assertRaisesRegex(ValueError, "安全区"):
            stage.guard.protect([0, 0, 1080, 1920])
        stage.guard.protect([180, 375, 770, 953])
        self.assertTrue(stage.guard.declared)

    def test_projection_contains_real_metal_output(self):
        for opts in (
            dict(rot=0.27, ry=0.22, rx=-0.1),
            dict(rx=0.3, ry=0.48, bend=0.33, sway=24),
        ):
            stage = Stage(0.26)
            stage.rect(540, 960, 1080, 1920, "000000")
            stage.guard = safe.Guard(0.26)
            stage.rect(477, 850, 430, 345, "ffffff", **opts)
            y, x = np.nonzero(stage.finish()[:, :, 1] > 120)
            l, t, r, b = safe.projected(477, 850, 430, 345, t=0.26, **opts)
            self.assertTrue(
                l - 1 <= x.min()
                and r + 1 >= x.max()
                and t - 1 <= y.min()
                and b + 1 >= y.max()
            )

    def test_custom_draw_and_vision(self):
        stage = Stage(1.2)
        stage.bg()
        stage.guard = safe.Guard(1.2)
        with self.assertRaisesRegex(ValueError, "安全区"):
            words(stage, "动效", 924, 610, 90)
        with self.assertRaises(ValueError):
            words(stage, "动效", 866, 610, 90, bleed=True)
        detect = safe.detector()
        self.assertIsNotNone(detect(stage.finish()))
        self.assertFalse(safe.risks(0, [(True, [250, 440, 618, 950])], True))
        for item in (
            None,
            [],
            [(False, [750, 1260, 888, 1320])],
            [(True, [25, 500, 450, 1000])],
        ):
            self.assertTrue(safe.risks(0, item, True))
