"""Counterexamples for the bounded protocol. No real media and no actual signoffs."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import numpy as np

from studio import brief, light, scan, screening, quality, contrast
from studio.runtime import load, save


class TestLocalReview(unittest.TestCase):
    def test_overview_and_audition_budget(self):
        self.assertEqual(len(brief.spread(range(2200), brief.FIRST)), 9)
        self.assertLessEqual(
            len(
                brief.changed_samples(
                    [[a, a + 1] for a in range(0, 300, 2)],
                    50,
                    15000,
                    {str(i): {"at": i} for i in range(300)},
                )
            ),
            12,
        )
        for length in (1.2, 7.0, 79.0, 900.0):
            times = brief.ear_windows(np.linspace(0, length, 5), length, 5)
            self.assertLessEqual(sum(b - a for a, b in times), 25.001)
            self.assertTrue(all(0 <= a < b <= length for a, b in times))

    def test_ripple_delete_maps_to_join(self):
        old = [dict(src="host", frame=0, start=0, frames=350)]
        new = [
            dict(src="host", frame=0, start=0, frames=100),
            dict(src="host", frame=100, start=3, frames=200),
        ]
        ids = brief.alignment(old, new, 50, 50, 300)
        x = np.arange(350).astype("uint8")[:, None, None]
        self.assertEqual(brief.visual_diff(x, x[ids], ids, 50), [[2.0, 2.02]])
        self.assertEqual(ids[-1], 349)

    def test_identical_half_frame_origins_and_trimmed_intro(self):
        for fps in (48, 50, 60):
            old = [dict(src="host", frame=0, start=0.5 / fps, frames=500)]
            ids = brief.alignment(old, old, fps, fps, 500)
            np.testing.assert_array_equal(ids, np.arange(500))

        from scipy.io import wavfile

        with tempfile.TemporaryDirectory() as td:
            a, b = Path(td) / "a", Path(td) / "b"
            audio = np.arange(96000, dtype="int16")
            for folder, start in ((a, 0), (b, 1)):
                count = (2 - start) * 50
                shot = dict(src="host", frame=0, start=start, frames=count)
                save(
                    folder / "edit.json",
                    dict(fps=50, scenes=[dict(at=0, end=count / 50)]),
                )
                save(folder / "mapped.json", dict(sequence=[shot]))
                save(folder / "audio-hashes.json", [])
                np.save(folder / "trace.npy", np.zeros((count, 2, 2), np.uint8))
                wavfile.write(folder / "mix.wav", 48000, audio[start * 48000 :])
            self.assertEqual(brief.differences(a, a, b, b), ([[0, 0.02]], [[0, 0.02]]))

    def test_one_frame_edit_and_continuity(self):
        x = np.zeros((300, 48, 27), np.uint8)
        y = x.copy()
        y[150, 3, 2] = 20
        change = brief.visual_diff(x, y, np.arange(len(x)), 50)
        self.assertEqual(brief.changed_samples(change, 50, len(y), {}), [149, 150, 151])
        self.assertFalse(brief.visual_diff(x, x + np.uint8(0), np.arange(len(x)), 50))

    def test_same_luma_colour_edit(self):
        y = np.zeros((100, 48, 27), np.uint8)
        a = np.zeros(100, np.uint32)
        b = a.copy()
        b[5] = 123
        self.assertEqual(
            brief.visual_diff(y, y, np.arange(100), 50, (a, b)), [[0.1, 0.12]]
        )

    def test_audio_only(self):
        with tempfile.TemporaryDirectory() as td:
            a, b = Path(td) / "a", Path(td) / "b"
            for path in (a, b):
                save(path / "edit.json", dict(fps=50, scenes=[dict(at=0, end=10)]))
                save(
                    path / "mapped.json",
                    dict(sequence=[dict(src="host", frame=0, start=0, frames=500)]),
                )
                np.save(path / "trace.npy", np.zeros((500, 48, 27), np.uint8))
                save(
                    path / "audio-hashes.json",
                    ["a"] * 40 + ["a" if path == a else "b"] * 3 + ["a"] * 57,
                )
            picture, windows = brief.differences(a, a, b, b)
            self.assertFalse(picture)
            self.assertEqual(windows, [[4.0, 4.3]])
            self.assertEqual(brief.ear_windows([4.15], 10.0, 4.0), [[2.15, 6.15]])

    def test_source_or_master_drift(self):
        rng = np.random.default_rng(21)
        x = rng.normal(0, 0.2, 96000).astype("f")
        y = np.roll(x, 1440)
        seq = [dict(at=0, end=2)]
        _, suspects = quality.sync(x, y, seq)
        self.assertTrue(quality.confirm_sync(x, y, suspects, seq))
        self.assertFalse(quality.confirm_sync(x, x, [[0.41, -70, 0.31]], seq))
        with self.assertRaises(ValueError):
            quality.verify_master(y, np.stack((x, x), axis=1))

    def test_face_colour_and_focus(self):
        im = np.random.default_rng(8).integers(40, 160, (50, 40, 3), dtype=np.uint8)
        self.assertGreater(scan.score(im, im, 0)[1], 34)
        self.assertGreater(max(scan.score(im, im + 10, 0)[3]), 4)
        self.assertLess(scan.score(im, np.full_like(im, 130), 0)[2], 0.8)

    def test_black_and_frozen_region(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            save(d / "portraits.json", {})
            y = np.random.default_rng(30).integers(70, 150, (240, 135), dtype=np.uint8)
            yuv = [(i, y if i != 4 else y * 0 + 16, None) for i in range(60)]
            with patch.object(scan, "frames", return_value=yuv), patch(
                "studio.craft.picture", return_value={}
            ):
                q = scan.scan(d, dict(fps=50, scenes=[]), 60, [])
            self.assertEqual(q["black"], [[0.08, 1]])
            self.assertEqual(len(q["holds"]), 1)
            self.assertEqual(q["sheets"], 0)

    def test_no_new_full_pass_after_approved_version(self):
        record = dict(
            revision="rev",
            mode="edit",
            roles={},
            parent="abc",
            by="producer",
            protocol=3,
            review={"issues": []},
            pending={},
            repairs={},
            first=True,
        )
        record["receipt"] = light.proof(record)
        self.assertEqual(light.history(record, dict(seal="abc"), set()), {})
        self.assertEqual(light.public(record)["stage"], "clear")
        record["mode"] = "first"
        with self.assertRaises(ValueError):
            light.history(record, dict(seal="abc"), set())

    def test_archive_veto_and_tamper(self):
        veto = dict(
            axis="picture", at=2.0, decision="revise", change="redo weak gesture"
        )
        r = dict(
            revision="rev",
            protocol=3,
            mode="edit",
            carry_veto=[veto],
            review={"issues": []},
        )
        r["receipt"] = light.proof(r)
        self.assertEqual(screening.public(r)["stage"], "rework")
        r["carry_veto"].clear()
        with self.assertRaises(ValueError):
            screening.public(r)

    def test_keep_previous_source_repair(self):
        r = dict(
            protocol=3,
            roles={},
            pending={"point": {"source": 8}},
            repairs={"point": dict(at=1)},
        )
        seq = [dict(at=0, src="host", start=0, frames=50, stop=1)]
        with self.assertRaises(ValueError):
            contrast.protect_repairs([r], {}, seq, 50, 15)

    def test_first_cut_cannot_be_self_signed(self):
        with patch.object(light, "ensure"):
            with self.assertRaisesRegex(ValueError, "独立"):
                light.review(
                    Path("."),
                    dict(owner="maker"),
                    dict(mode="first", author="maker"),
                    "maker",
                    "critic",
                    None,
                )
            with self.assertRaisesRegex(ValueError, "角色"):
                light.review(Path("."), {}, dict(mode="edit"), "other", "critic", None)
