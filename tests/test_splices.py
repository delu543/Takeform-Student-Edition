"""Synthetic dialogue, candidate integrity, mix and clock tests. No personal media."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from link_fixture import link
from unittest.mock import patch

import numpy as np

from studio import brief, continuity, delivery, project, quality, sound, splices
from studio.runtime import save
from studio.sound import n, R
from studio.techniques import bed_curve


def two(**later):
    cat = {"host": dict(kind="video", audio=True, duration=4, path="host", sha256="ok")}
    cuts = [dict(src="host", start=.2, stop=1.2, fade_out=.016),
            dict(src="host", start=2.2, stop=3.2, fade_in=.009, **later)]
    seq, _ = project.timeline(dict(cuts=cuts, fps=60), cat)
    return seq, cat


class Dialogue(unittest.TestCase):
    def setUp(self):
        self.raw = np.zeros((R * 4, 2), "f")
        self.seq, self.cat = two()
        self.enterContext(patch("studio.sound.fetch", side_effect=lambda s, t, size:
                                self.raw[n(t):n(t) + size].copy()))

    def test_pre_gain_pre_fade_and_frame_quantized_stop(self):
        # Written stop lies in silence. The rounded picture extends into speech.
        cut = dict(src="host", start=.2, stop=1.192, db=-80, fade_out=.09,
                   voice_gain=[[0, -96], [1, -96]])
        seq, _ = project.timeline(dict(cuts=[cut], fps=60), self.cat)
        self.raw[n(1.193):n(1.2)] = .15
        rows = list(splices.inspect(seq, self.cat))
        self.assertAlmostEqual(rows[-1]["original"], 1.2)
        self.assertLessEqual(rows[-1]["quiet_ms"], 5)
        _, alerts = splices.render(seq, self.cat, 0, R)
        self.assertEqual(alerts, [rows[-1]["alert"]])
        self.assertIn("尾音", alerts[0])
        self.assertEqual(len(self.raw), 4 * R)

    def test_quiet_lengths_and_non_dialogue(self):
        self.raw[n(.25):n(1.135)] = .1
        self.raw[n(2.32):n(3.15)] = .1
        rows = list(splices.inspect(self.seq, self.cat))
        self.assertEqual([r['quiet_ms'] for r in rows], [50, 65, 120, 50])
        self.assertFalse(any(r["alert"] for r in rows))
        self.cat["film"] = self.cat["host"]
        self.seq[1].update(src="film", dialogue=False)
        self.assertEqual(len(list(splices.inspect(self.seq, self.cat))), 2)
        self.seq[1]["dialogue"] = True
        self.assertEqual(len(list(splices.inspect(self.seq, self.cat))), 4)

    def test_premixed_host_still_checks_raw_boundaries(self):
        self.seq[1]["dialogue"] = False
        self.raw[n(2.2):n(2.22)] = .2
        _, alerts = splices.render(self.seq, self.cat, 0, 2 * R)
        self.assertEqual(len(alerts), 1)
        self.assertIn("起音", alerts[0])
        self.assertEqual(alerts, [r["alert"] for r in splices.inspect(self.seq, self.cat)
                                  if r["alert"]])

    def test_crossfade_borrows_real_samples_without_retiming_or_dipping(self):
        seq, cat = two(crossfade=True)
        self.raw[:] = .008
        self.raw[n(2.66)] = .25
        ref = np.zeros(2 * R, "f")
        with patch("studio.sound.lp", side_effect=lambda x, *a: x), patch(
                "studio.sound.level", side_effect=lambda x, *a: x), patch(
                "studio.runtime.digest", return_value="ok"):
            x, issues = splices.render(seq, cat, 0, 2*R, reference=ref)
            self.assertEqual(issues, [])
            np.testing.assert_allclose(x[n(.9):n(1.1)], .008, atol=1e-7)
            self.assertEqual(np.argmax(ref), n(1.46))
            self.assertEqual(np.argmax(x[:, 0]), n(1.46))
            # A preview wholly to one side of the cut still includes both handles.
            start, excerpt = continuity.rehearse(seq, cat, .994, .008)
            np.testing.assert_array_equal(excerpt, x[n(start):n(start)+len(excerpt)])

    def test_rejected_discarded_syllable_and_missing_handles(self):
        seq, cat = two(crossfade=True)
        self.raw[n(2.186):n(2.194)] = .24
        rows = list(splices.inspect(seq, cat))
        self.assertIn("交叉淡化", rows[2]["alert"])
        self.assertEqual(rows[2]["borrowed_ms"], 16)
        self.assertFalse(any(r["alert"] for r in splices.inspect(self.seq, cat)))
        seq[1]['start'] = .008
        with self.assertRaisesRegex(ValueError, "余量"):
            splices.handles(seq, cat)
        for bad in [dict(crossfade="true"), dict(crossfade=True, dialogue=False)]:
            with self.assertRaises(ValueError):
                splices.handles(*two(**bad))

    def test_stop_click_cannot_hide_behind_a_clean_other_channel(self):
        self.raw[n(2.2):n(2.207), 1] = .09
        tip = list(splices.inspect(self.seq, self.cat))[2]
        self.assertIn("起音", tip["alert"])

    def test_zero_report_required_even_for_legacy_replay(self):
        with TemporaryDirectory() as tmp:
            f = Path(tmp)
            p = f / splices.REPORT
            for text in [None, "{", "{}", "null", "0", "false", '"[]"', '["x"]', '[null]']:
                if text is not None:
                    p.write_text(text)
                with self.subTest(text=text), self.assertRaisesRegex(ValueError, "cut-alerts"):
                    splices.check_report(f)
            save(p, [])
            seal = {"artifacts": {splices.REPORT: splices.check_report(f)}}
            delivery.check_cuts(f, f, seal)
            p.write_text("[] ")
            with self.assertRaisesRegex(ValueError, "验片版本"):
                delivery.check_cuts(f, f, seal)
            legacy = {"artifacts": {}}
            media = (None, self.cat, self.seq, 120)
            delivery.check_cuts(f, f, legacy, media)
            self.raw[n(.2):n(.22)] = .1
            with self.assertRaisesRegex(ValueError, "清零"):
                delivery.check_cuts(f, f, legacy, media)
            p.rename(f / "other")
            link(p, f / "other")
            with self.assertRaisesRegex(ValueError, "cut-alerts"):
                splices.check_report(f)


class SoundChecks(unittest.TestCase):
    def test_normalized_lag_with_loud_neighbour_and_silence(self):
        seq, _ = two()
        x = np.random.default_rng(3).normal(0, .002, 2 * R)
        # Nearby loud burst lies just outside the quiet comparison window.
        x[n(1.18):n(1.25)] *= 200
        master = np.column_stack((x, x))
        ok = quality.splice_sync(x, master, seq)
        self.assertEqual(ok["results"][0]["delay_ms"], 0)
        self.assertEqual(ok["listen"], [])
        late = quality.splice_sync(np.roll(x, n(.012)), master, seq)
        self.assertEqual(late["listen"], [1.])
        self.assertEqual(late["results"][0]["delay_ms"], 12.)
        self.assertEqual(quality.splice_sync(x*0, master*0, seq)["quiet"], 1)

    def test_smooth_db_curve_without_style_defaults_or_overshoot(self):
        for shape in ((3*R,), (3*R, 2)):
            x = np.ones(shape, "f")
            bed_curve(x, R, [[.5, 0], [1, -12], [1.5, -12], [2.5, 2]])
            np.testing.assert_allclose(x[:n(.5)], 1)
            np.testing.assert_allclose(x[R:n(1.5)], 10**(-12/20))
            self.assertLess(np.max(abs(np.diff(x, axis=0))), .0002)
            self.assertLessEqual(x.max(), 10**.1 + 1e-6)
            self.assertGreaterEqual(x.min(), 10**(-.6) - 1e-6)
            for bad in [[[0, 0], [0, -6]], [[.2, 0], [4, 0]], [[0, float('nan')], [1, 0]]]:
                with self.assertRaises(ValueError):
                    bed_curve(x, R, bad)

    def test_interior_change_beats_opening_fade_in_review(self):
        bed = np.zeros((10*R, 2), "f")
        bed[n(.45):5*R] = .1
        bed[5*R:n(9.55)] = .015
        cues = sound.rhythm(np.full_like(bed, .13), bed)
        self.assertLess(abs(cues["bed_change_db"][0][0]-5), .1)
        with TemporaryDirectory() as tmp:
            f = Path(tmp)
            save(f / "cut-alerts.json", [])
            save(f / "mapped.json", dict(check_words=[]))
            save(f / "master.json", dict(rhythm={"bed_change_db": [[17, -15]]}))
            times = brief.sound_cues(f, {"listen": [9, 45]}, [], 60,
                                     dict(audio=dict(suspect=[])),
                                     dict(quiet_bed=[], low_periodicity=[]))
            self.assertIn(17, times)
            self.assertLessEqual(len(times), 5)
