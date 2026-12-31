"""Adversarial cases for source selection, whole-film coverage and timing."""

import unittest
import tempfile
import subprocess
from pathlib import Path
from studio import contrast, reels
from studio.runtime import ff, run, digest, save
from studio.project import timeline


class Contrast(unittest.TestCase):
    def setUp(self):
        self.cat = {"host": dict(kind="video", audio=True, duration=22)}
        self.plan = dict(
            fps=50,
            cuts=[
                dict(src="host", start=7, stop=13),
                dict(src="host", start=0, stop=1),
            ],
        )
        self.seq = timeline(self.plan, self.cat)[0]
        self.picks = dict(
            action=dict(at=7.2, evidence="live action"),
            contrast=dict(at=13, evidence="turning point"),
            transfer=dict(at=0.3, evidence="transfer"),
        )

    def test_present_point_missing_setup_and_exclusive_end(self):
        row = contrast.compare(self.seq, 50, 22, self.picks)
        self.assertEqual(row["points"]["action"]["at"], [0.2])
        self.assertEqual(row["points"]["action"]["context"], [[1, 7]])
        self.assertEqual(row["absent"], ["contrast"])
        self.assertEqual(row["long_cuts"], {"0": [1, 7], "1": [13, 22]})
        self.assertEqual(row["points"]["transfer"]["at"], [6.3])

    def test_replay_cannot_backfill_or_mutate_reviews(self):
        with tempfile.TemporaryDirectory() as t:
            f = Path(t)
            for name, body in (
                ("edit", self.plan),
                ("sources", self.cat),
                ("mapped", dict(sequence=self.seq)),
                ("picks", self.picks),
            ):
                save(f / (name + ".json"), body)
            (f / "film.mp4").write_bytes(b"does not contain media")
            save(
                f / "verified.json",
                dict(revision="sample", artifacts={"film.mp4": digest(f / "film.mp4")}),
            )
            before = {x: digest(x) for x in f.iterdir()}
            self.assertEqual(
                contrast.replay(f, [f / "picks.json"])["picks"][0]["absent"],
                ["contrast"],
            )
            self.assertEqual(before, {x: digest(x) for x in f.iterdir()})
            (f / "film.mp4").write_bytes(b"stale")
            with self.assertRaises(ValueError):
                contrast.replay(f, [f / "picks.json"])

    def test_dialogue_only(self):
        self.seq[0]["dialogue"] = False
        self.assertFalse(contrast.kept(self.seq, 50, 22, 9))
        self.assertEqual(contrast.windows(12, 12), {"0": 12})
        self.assertIn("12", contrast.windows(12.02, 12))

    def test_each_excerpt_is_a_standalone_decode_with_overlap_and_protection(self):
        import numpy as np

        with tempfile.TemporaryDirectory() as t:
            f = Path(t)
            test = f / "probe.wav"
            run(
                *ff(
                    "-f",
                    "lavfi",
                    "-i",
                    "sine=frequency=700:duration=12.7:sample_rate=24000",
                    test,
                )
            )
            self.assertEqual(
                reels.listen(test, f / "reel", 12.7), [[0, 12.25], [11.75, 12.7]]
            )
            for i, n in enumerate([12.25, 0.95]):
                data = subprocess.check_output(
                    [
                        "ffmpeg",
                        "-v",
                        "error",
                        "-i",
                        f / f"reel/a{i:04d}.mp3",
                        "-f",
                        "f32le",
                        "-",
                    ]
                )
                wave = np.frombuffer(data, dtype="<f4")
                self.assertAlmostEqual(len(wave) / 24000, n + 0.5, places=3)
                self.assertLess(float(np.max(np.abs(wave[:4800]))), 0.001)
                self.assertLess(float(np.max(np.abs(wave[-4800:]))), 0.001)
                self.assertGreater(float(np.max(np.abs(wave[6000:6240]))), 0.08)
                self.assertGreater(float(np.max(np.abs(wave[-6240:-6000]))), 0.08)

    def test_seeking_stays_on_the_first_picture_clock(self):
        import numpy as np
        from studio import picture, sound
        from studio.runtime import info

        with tempfile.TemporaryDirectory() as td:
            for video, audio in ((0, 0), (0, 0.4), (0.4, 0)):
                path = Path(td) / f"offset-{video}-{audio}.mov"
                run(
                    *ff(
                        "-itsoffset",
                        video,
                        "-f",
                        "lavfi",
                        "-i",
                        "testsrc2=s=144x256:r=50:d=3",
                        "-itsoffset",
                        audio,
                        "-f",
                        "lavfi",
                        "-i",
                        "anoisesrc=sample_rate=48000:duration=4:seed=23",
                        "-c:v",
                        "libx264",
                        "-fps_mode",
                        "passthrough",
                        "-c:a",
                        "pcm_s16le",
                        path,
                    )
                )
                source = info(path)
                self.assertEqual(source["duration"], 3)
                raw = subprocess.check_output(
                    ff("-i", path, "-map", "0:a:0", "-ac", 2, "-f", "f32le", "-")
                )
                dry = np.frombuffer(raw, "<f").reshape(-1, 2)
                for at in (0, 0.25, 1.0):
                    x = sound.fetch(source, at, 48000)
                    pos = round((at + video - audio) * 48000)
                    skip = max(0, -pos)
                    self.assertFalse(np.any(x[:skip]))
                    np.testing.assert_array_equal(
                        x[skip:], dry[pos + skip : pos + 48000]
                    )
                reader = picture.Frames(source, 1, 50, width=144, height=256, frames=1)
                try:
                    frame = reader.read(0)
                    if not video and not audio:
                        expected = frame
                    np.testing.assert_array_equal(frame, expected)
                finally:
                    reader.close()

    def test_every_rate_preserves_partial_tail(self):
        for fps in (24, 25, 30, 48, 50, 60):
            count = 4 * fps + 1
            self.assertEqual(
                list(reels.windows([0, 4], 1, fps, count)),
                [(0, fps), (count - fps, count)],
            )
            with self.assertRaises(ValueError):
                list(reels.windows([5], 1, fps, count))
