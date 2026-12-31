"""Portable first run. All network responses here are local fixtures."""

from pathlib import Path
from tempfile import TemporaryDirectory
import hashlib
import os
import re
import unittest
from unittest.mock import patch

from tools import bootstrap
from studio import runtime


class FirstRun(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()

    def test_model_never_guessed_from_another_home_cache(self):
        fake = (
            self.root
            / ".cache/huggingface/hub/models--mlx-community--whisper-large-v3-turbo/snapshots/old"
        )
        fake.mkdir(parents=True)
        for name in ("model.bin" if os.name == "nt" else "weights.npz", "config.json"):
            (fake / name).write_bytes(b"placeholder")
        with patch.dict(os.environ, {}, clear=True), patch.object(
            runtime, "BASE", self.root
        ), patch.object(Path, "home", return_value=self.root):
            with self.assertRaises(ValueError):
                runtime.model()
            os.environ["TAKEFORM_MODEL"] = str(fake)
            self.assertEqual(runtime.model(), fake)

    def test_opening_inside_checkout_has_a_private_workspace(self):
        from studio import project

        with patch.object(Path, "home", return_value=self.root), patch.object(
            Path, "cwd", return_value=runtime.ROOT
        ):
            self.assertEqual(project.workspace(), self.root / "Movies/Takeform-Student")

    def test_unverified_payload_never_enabled(self):
        path = self.root / "weights"
        sha = hashlib.sha256(b"good").hexdigest()
        with patch.object(
            bootstrap, "download", side_effect=lambda _, out: out.write_bytes(b"bad")
        ):
            with self.assertRaises(ValueError):
                bootstrap.fetch("mock", path, sha)
        self.assertFalse(path.exists())
        path.write_bytes(b"local")
        with self.assertRaises(ValueError):
            bootstrap.fetch("mock", path, sha)
        self.assertEqual(path.read_bytes(), b"local")

    def test_resumed_chunks_assemble_in_order(self):
        path = self.root / "payload.partial"
        parts = path.with_suffix(".pieces")
        parts.mkdir()
        (parts / "4").write_bytes(b"efgh")
        original = b"abcdefghij"

        def get(_, out, option, span, *args):
            start, end = map(int, span.split("-"))
            self.assertNotEqual(start, 4)
            out.write_bytes(original[start : end + 1])

        with patch.object(bootstrap, "download", side_effect=get) as request:
            bootstrap.ranged("mock", path, len(original), 4)
            self.assertEqual(request.call_count, 2)
        self.assertEqual(path.read_bytes(), original)

    def test_short_transfer_does_not_enable_or_truncate_the_target(self):
        dest = self.root / "portable"
        def interrupted(url, path, *options):
            path.write_bytes(b"x")
        with patch.object(bootstrap, "download", side_effect=interrupted):
            with self.assertRaisesRegex(ValueError, "不完整"):
                bootstrap.fetch("synthetic", dest, hashlib.sha256(b"x").hexdigest(), size=4)
        self.assertFalse(dest.exists())

    def test_ignored_range_still_requires_whole_file_hash(self):
        import subprocess
        def ignore_range(url, path, *options):
            if options:
                raise subprocess.CalledProcessError(63, "synthetic")
            path.write_bytes(b"payload")
        with patch.object(bootstrap, "download", side_effect=ignore_range):
            good, bad = self.root / "good", self.root / "bad"
            bootstrap.fetch("synthetic", good, hashlib.sha256(b"payload").hexdigest(), 7)
            self.assertEqual(good.read_bytes(), b"payload")
            with self.assertRaisesRegex(ValueError, "校验"):
                bootstrap.fetch("synthetic", bad, hashlib.sha256(b"failure").hexdigest(), 7)
            self.assertFalse(bad.exists())

    def test_lockfile_and_skill_are_self_contained(self):
        for pin in (runtime.ROOT / "requirements.lock").read_text().splitlines():
            self.assertRegex(pin, r"^[\w.-]+==[\w.]+(?: --hash=sha256:[a-f0-9]{64})+$")
        for p in [
            runtime.ROOT / "README.md",
            runtime.ROOT / "START.md",
            runtime.ROOT / "TESTING.md",
            *(runtime.ROOT / "skills/takeform").rglob("*.md"),
        ]:
            prose = re.sub(r"`{3}.*?`{3}|`[^`]*`", "", p.read_text(), flags=re.S)
            for link in re.findall(r"\]\(([^)]+)\)", prose):
                if "://" in link:
                    continue
                target = (p.parent / link.split("#")[0]).resolve()
                self.assertTrue(
                    target.is_relative_to(runtime.ROOT) and target.exists(), link
                )

    def test_skill_code_works_on_a_blank_episode(self):
        # Run the published examples so documentation cannot drift from the renderer.
        from studio.stage import Stage
        import numpy as np

        functions = {}
        for name in ("edit", "sound"):
            path = runtime.ROOT / "skills/takeform/api" / (name + ".md")
            for snippet in re.findall(r"```python\n(.*?)```", path.read_text(), re.S):
                exec(compile(snippet, name, "exec"), functions)
        c = dict(
            scene=dict(
                cue="转念",
                copy="转念",
                left=100,
                y=850,
                size=112,
                ink="eeefe7",
                width=750,
            ),
            beats={"转念": [1.0]},
            rate=48000,
        )

        def plate(t):
            stage = Stage(0)
            stage.rect(540, 960, 1080, 1920, "17191c")
            functions["surface"](stage, dict(c, time=t))
            return stage.finish()

        before, after = plate(0.75), plate(1.6)
        self.assertGreater(np.count_nonzero(before != after), 1000)
        overlay = functions["cross"](after, dict(c, previous=before, blend=1))
        np.testing.assert_array_equal(overlay, after)
        bed = np.ones((96000, 2), dtype="f")
        functions["space"](bed, c)
        self.assertEqual(bed[0, 0], 1)
        self.assertAlmostEqual(float(bed[48000, 1]), 10 ** (-9 / 20), places=5)
        from studio.arrange import Band
        bed.fill(0)
        c.update(band=Band(bed, np.zeros_like(bed)), beats={"转念": [.12, 1.92]})
        c["plan"] = {"notes": [["piano", 62, -30], ["cello", 49, -34]]}
        functions["answer"](bed, c)
        self.assertGreater(float(abs(bed).max()), .001)
        self.assertFalse(bed[:5760].any())
        self.assertFalse(bed[92160:].any())
