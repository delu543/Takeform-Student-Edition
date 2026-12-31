import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from studio.runtime import save
from tools.review_time import estimate


class Clock(unittest.TestCase):
    def test_parallel_and_unfinished(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            rev = "20230101-000000-abcdef"
            ready = dict(viewer=dict(final={}), director=dict(final={}))
            ledger = {
                "rounds": [dict(revision=rev, roles=ready, delta=dict(groups=[1, 2]))]
            }
            save(p / "analysis/screening.json", ledger)
            self.assertFalse(estimate(p)["review"])
            start = datetime(2023, 1, 1).timestamp()
            folders = {
                "film.mp4": 45,
                "neutral/manifest.json": 55,
                "overview/timing.json": 60,
                "viewer-challenge.json": 80,
                "director-challenge.json": 90,
            }
            for name, dt in folders.items():
                path = p / "builds" / rev / name
                save(path, dict(audio=10))
                os.utime(path, (start + dt, start + dt))
            result = estimate(p)
            self.assertEqual(result["review"]["local"]["total_s"], 30)
            self.assertEqual(result["rounds"][0]["groups"], 2)
            del ready["director"]
            save(p / "analysis/screening.json", ledger)
            self.assertFalse(estimate(p)["review"])
