"""Synthetic tests for local review anchors. No episode material."""

import json
import tempfile
import unittest
from pathlib import Path

from studio.images import imwrite
import cv2 as cv
import numpy as np
from scipy.io import wavfile

from studio import craft, music


class CraftTest(unittest.TestCase):
    def test_audition_pcm_preserves_timing_channels_and_float_master(self):
        import wave

        with tempfile.TemporaryDirectory() as tmp:
            master = Path(tmp) / "mix.wav"
            preview = Path(tmp) / "heard.wav"
            samples = np.random.default_rng(5).uniform(-0.9, 0.9, (4801, 2)).astype("f")
            wavfile.write(master, 48000, samples)
            before = master.read_bytes()
            music._preview_wav(master, preview)
            self.assertEqual(master.read_bytes(), before)
            with wave.open(str(preview), "rb") as clip:
                self.assertEqual(clip.getparams()[:4], (2, 3, 48000, 4801))
            rate, pcm = wavfile.read(preview)
            self.assertEqual(rate, 48000)
            np.testing.assert_allclose(pcm / (1 << 31), samples, rtol=0, atol=2**-24)

    def test_consistent_frame_is_a_valid_choice(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "review").mkdir()
            (root / "direction.json").write_text(json.dumps(dict(
                fps=50, frames=300, scenes=[{}, {}, {}, {}]
            )))
            scenes = [
                dict(base="host", end=2),
                dict(base="stage", end=3),
                dict(base="stage", end=4),
                dict(base="stage", draw="projection", end=6),
            ]
            (root / "edit.json").write_text(json.dumps(dict(scenes=scenes)))
            tile = np.random.default_rng(192).integers(0, 240, (242, 126), dtype=np.uint8)
            sheets = np.tile(tile, (5, 8))
            imwrite(str(root / "review/sheet0000.jpg"), sheets)
            self.assertEqual(craft.picture(root), {"dark_bands": []})

    def test_periodic_or_sparse(self):
        x = np.zeros(600)
        x[::25] = 0.1
        self.assertTrue(craft.pulse(x))
        self.assertFalse(craft.pulse(x[:600] * 0.005))
        self.assertFalse(craft.pulse(np.ones(600)))
        self.assertFalse(craft.pulse(np.random.default_rng(3).random(600)))

    def test_master_and_layout(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            with self.assertRaises(ValueError):
                craft.review(p)
            for k, v in dict(
                master=dict(gain_db=20 * np.log10(2)),
                direction=dict(fps=50, frames=51),
                edit=dict(fps=50, captions=[]),
                verified={},
            ).items():
                (p / (k + ".json")).write_text(json.dumps(v))
            x = np.full((48000, 2), 0.15, dtype="f")
            wavfile.write(p / "voice.wav", 48000, x)
            wavfile.write(p / "mix.wav", 48000, 2 * x)
            (p / "review").mkdir()
            grid = np.zeros((242, 1008), dtype=np.uint8)
            grid[40:180, : 3 * 126] = 77
            grid[224:] = 245
            imwrite(str(p / "review/sheet0000.jpg"), grid)
            r = craft.review(p)
            # JPEG padding, timecode and samples beyond the end must not count.
            self.assertEqual(r["dark_bands"], [[0, 1.02]])
            self.assertEqual(r["quiet_bed"], [[0, 1]])
            wavfile.write(p / "mix.wav", 48000, x[:33000])
            with self.assertRaises(ValueError):
                craft.sound(p)

    def test_texture_is_not_a_field(self):
        rng = np.random.default_rng(39)
        texture = rng.integers(32, 155, (224, 126))
        self.assertEqual(list(craft.layout(texture)), [])
        self.assertEqual(list(craft.layout(texture * 0 + 202)), [])
        self.assertEqual(list(craft.layout(texture * 0 + 10)), [])

    def test_only_custom_captions(self):
        plan = dict(
            fps=50,
            captions=[
                [0, 0.12, "x"],
                [0.12, 0.14, "y", {"mode": "off"}],
                [0.14, 0.28, "z", {"mode": "off"}],
            ],
        )
        self.assertEqual(list(craft.lettering(plan)), [[0.12], [0.14, 0.2, 0.26]])

    def test_disjoint(self):
        self.assertEqual(craft.spans([(3, 4), (0, 0.1), (4, 5), (5.5, 6)], 1), [[3, 5]])
