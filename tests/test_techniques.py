"""Exercise reusable moves independently of any episode or artistic treatment."""

import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from link_fixture import link

import numpy as np

from studio import brief, picture
from studio.techniques import phase, register, project, reveal, dip, beats, extension


class Tools(unittest.TestCase):
    def test_phase_is_smooth_at_rest(self):
        self.assertEqual([phase(t, 2, 6) for t in (-1, 2, 4, 6, 9)], [0, 0, 0.5, 1, 1])
        self.assertLess(phase(0.001, 0, 1), 1e-8)
        self.assertLess(1 - phase(0.999, 0, 1), 1e-8)
        with self.assertRaises(ValueError):
            phase(0, 2, 2)

    def test_registration_with_rotation(self):
        # Right edge rotates down by a quarter turn and lands on a known point.
        np.testing.assert_allclose(
            register((1, 0.5), (800, 100), (80, 20), math.pi / 2), (800, 60)
        )
        self.assertEqual(register((0.1, 0.3), (800, 100), (100, 50)), (840, 110))

    def test_camera_parallax(self):
        p = project([[0, 0, 0], [1, 1, 0], [1, 1, -5]], (0, 0, 5), (0, 0, 0), 500)
        np.testing.assert_allclose(p, [[540, 960, 5], [640, 860, 5], [590, 910, 10]])

    def test_bad_camera(self):
        for target in [(0, 0, 0), (0, 1, 0), (0, 0, -1)]:
            with self.assertRaises(ValueError):
                project([[0, 0, 2]], (0, 0, 0), target, 500)

    def test_linear_light_and_hold(self):
        x = np.zeros((1, 3, 3), dtype=np.uint8)
        y = x + 255
        z = np.array([[0, 0.5, 1]])
        middle = reveal(x, y, z, 0.5, 0.25)
        self.assertEqual(middle[0, :, 0].tolist(), [255, 180, 0])
        np.testing.assert_array_equal(reveal(x, y, z, 0, 0.25), x)
        np.testing.assert_array_equal(reveal(x, y, z, 1, 0.25), y)
        with self.assertRaises(ValueError):
            reveal(x, y, z.T, 0.5, 0.25)
        self.assertFalse(x.any())

    def test_mix_preserves_channel_balance_and_handles(self):
        bed = np.ones((1000, 2), dtype="f")
        bed[:, 1] *= -0.6
        dip(bed, 1000, 0.3, 0.5, 20 * math.log10(0.5), 0.2, 0.4)
        np.testing.assert_allclose(
            bed[[0, 100, 200, 300, 500, 700, 900, 999], 0],
            [1, 1, 0.75, 0.5, 0.5, 0.75, 1, 1],
        )
        np.testing.assert_allclose(bed[:, 1], bed[:, 0] * -0.6, atol=1e-7)
        with self.assertRaises(ValueError):
            dip(bed, 1000, 0.5, 1.5, -5, 0.2, 0.2)

    def test_handles_chain(self):
        plan = dict(
            fps=50,
            scenes=[
                dict(at=0),
                dict(at=1, transition="push", duration=0.2),
                dict(at=1.2, transition="custom", duration=0.4),
            ],
        )
        self.assertEqual(picture.handles(plan, {63, 64}), {49, 59, 63, 64})
        self.assertEqual(picture.handles(plan, {80}), {80})

    def test_remap_moved_and_repeated_lines(self):
        plan = dict(fps=50, story=[dict(label="word", marks=[5.21, 2.8])])
        seq = [
            dict(src="host", frame=i * 50, frames=50, start=t, stop=t + 1)
            for i, t in enumerate([5, 2, 5])
        ]
        result = beats(plan, {"host": dict(duration=10, audio=True)}, seq)
        self.assertEqual(result, {"word": (0.2, 1.8, 2.2)})
        seq[1]["dialogue"] = False
        self.assertEqual(
            beats(plan, {"host": dict(duration=10, audio=True)}, seq)["word"],
            (0.2, 2.2),
        )

    def test_directed_listening_stays_bounded(self):
        def cues(marks):
            return brief.sound_cues(None, dict(listen=marks), None, 10, {}, None)

        self.assertEqual(cues([8, 1.2, 1.2]), [0, 1.2, 8, 10])
        self.assertEqual(len(cues([1, 2, 3, 4, 5, 6])), 5)
        with self.assertRaises(ValueError):
            cues([10])

    def test_linked_episode_code_blocked(self):
        with TemporaryDirectory() as d:
            root = Path(d).resolve()
            (root / "scenes").mkdir()
            (root / "outside.py").write_text("raise AssertionError()")
            link(root / "scenes" / "draw.py", root / "outside.py")
            with self.assertRaises(ValueError):
                extension(root, "draw.py")
