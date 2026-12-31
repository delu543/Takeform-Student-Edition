"""Regression tests for a copy/paste error that survived geometric checks."""
from unittest import TestCase

from studio.captions import check, display


class Captions(TestCase):
    def setUp(self):
        self.map = [[0, 1.95, "我还以为会下雨。"], [2, 2.46, "结果，"],
                    [2.6, 4, "那把伞"], [4.2, 4.8, "忘带了。"], [5, 6, "后来呢"]]

    def test_layout_is_local_and_lossless(self):
        cue = [0, 2, "我还以为会下雨", {"break_after": "我还以为"}]
        self.assertEqual(display(cue), "我还以为|会下雨")
        self.assertEqual(cue[2], "我还以为会下雨")
        with self.assertRaisesRegex(ValueError, "前缀"):
            check([[2, 2.4, "结果", cue[3]]], self.map)

    def test_multiple_wrapped_duplicates_before_render(self):
        bad = self.map.copy()
        bad[1] = [2.1, 2.5, "我还以为|会下雨"]
        bad[3] = [4.2, 4.9, "那 把|伞"]
        for partial in (False, True):
            with self.assertRaisesRegex(ValueError, "2.000s.*结果.*4.200s.*忘带了"):
                check(bad, self.map, partial=partial)

    def test_uncovered_gap_and_verified_asr(self):
        gap = self.map[:1] + self.map[2:]
        with self.assertRaisesRegex(ValueError, "漏句"):
            check(gap, self.map)
        check(gap, self.map, partial=True)
        check(gap, self.map, verified=[[2, "结果，", "实听只有换气"]])

    def test_real_repetitions_and_resegmentation(self):
        spoken = [[0, 1, "等等，"], [1, 2, "等等。"], [2, 3, "雨停了"]]
        check([[0, 1, "等|等"], [1, 2, "等等"], [2, 3, "雨停了"]], spoken)
        check([[0, 2.5, "我还以为|会下雨，结果"], [2.5, 5, "那把伞忘带了"],
               [5, 6, "后来呢"]], self.map)
        check([[0, 1, "重复"], [1, 2, "重复"]], [[0, 2, "重复重复"]])
