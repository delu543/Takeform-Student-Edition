"""Regression checks for packet-bounded picture revisions."""

from pathlib import Path
import unittest
from unittest.mock import patch
from studio import delta


def fake_packets():
    return dict(
        audio=({}, [1, 5, 7]),
        video=(
            {"time_base": "1/50"},
            [
                dict(pts=i, flags=("K" if i % 100 == 0 else "_"), data_hash=str(i))
                for i in range(1200)
            ],
        ),
    )


class VisualDelta(unittest.TestCase):
    def test_references_extend_to_random_access(self):
        a, b = fake_packets(), fake_packets()
        b["video"][1][119]["data_hash"] = "modified"
        b["video"][1][238]["data_hash"] = "changed"
        count, area = delta.diff(a, b, 50, 1200)
        self.assertEqual((count, area), (2, [[100, 300]]))
        b["video"][1][138]["pts"] = 85
        self.assertEqual(delta.diff(a, b, 50, 1200)[1], [[85, 300]])

    def test_no_packet_no_shortcut(self):
        a, b = fake_packets(), fake_packets()
        with self.assertRaises(ValueError):
            delta.diff(a, b, 50, 1200)
        b["video"][0]["color_range"] = "pc"
        with self.assertRaisesRegex(ValueError, "参数"):
            delta.diff(a, b, 50, 1200)

    def test_audio_or_time_change_needs_separate_comparison(self):
        a, b = fake_packets(), fake_packets()
        b["audio"][1].reverse()
        with self.assertRaisesRegex(ValueError, "音轨"):
            delta.diff(a, b, 50, 1200)


class VoiceEdge(unittest.TestCase):
    def test_decoder_state_may_extend_beyond_changed_packets(self):
        left = ["same"] * 24
        right = left.copy()
        right[4] = right[5] = right[21] = "different"
        with patch(
            "studio.delta.subprocess.check_output",
            side_effect=["\n".join(x) for x in (left, right)],
        ):
            self.assertEqual(
                delta.listening(Path("a"), Path("b"), 12), [[1, 4], [9.5, 12]]
            )
        with patch("studio.delta.subprocess.check_output", return_value="incomplete"):
            self.assertEqual(delta.listening(Path("a"), Path("b"), 12), [[0, 12]])
