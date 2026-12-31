"""Counterexamples for content choices, visual variety, score freshness and full passes."""

from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import numpy as np

from studio import art, inspection, omissions, project, repertoire, reuse
from studio.runtime import save
from screen_fixture import synthetic_pass


class Source(TestCase):
    def test_reordering_is_not_deletion(self):
        plan = dict(fps=30, cuts=[dict(src="host", start=a, stop=b)
                                 for a, b in [(10, 18), (2, 5), (5, 10), (14, 17)]])
        seq, _ = project.timeline(plan, dict(host=dict(audio=True, kind="video", duration=20)))
        gaps = list(omissions.uncovered(seq, 30, 20))
        self.assertEqual(gaps, [(0., 2, None, 8.), (18, 20, 8., None)])

    def test_first_last_and_mid_word(self):
        plan = dict(fps=50, captions=[[0, 2, "前文"], [2, 5, "后文"]],
                    cuts=[dict(src="host", start=2, stop=4), dict(src="host", start=7, stop=10)])
        seq, _ = project.timeline(plan, dict(host=dict(audio=True, kind="video", duration=11)))
        rows = [dict(start=3, end=8, text="甲乙丙", words=[
            dict(start=x, end=x+.25, word=word) for x, word in zip((3, 5, 7), "甲乙丙")])]
        left, center, right = omissions.compare(plan, seq, 11, rows, [[0, 2], [4, 7], [10, 11]])
        self.assertTrue(left["pause"] and right["pause"])
        self.assertEqual(center["text"], "乙")
        self.assertFalse(center["pause"])
        self.assertEqual((center["before"], center["after"]), ("前文", "后文"))

    def test_keep_short_omissions_and_restore_source_time(self):
        with TemporaryDirectory() as folder:
            p = Path(folder)
            plan = dict(fps=50, cuts=[dict(src="host", start=x, stop=y)
                                     for x, y in [(0, 1), (1.2, 2), (4, 6), (11, 12)]])
            seq, _ = project.timeline(plan, dict(host=dict(audio=True, kind="video", duration=12)))
            save(p / "analysis/host/asr.json", dict(segments=[
                dict(start=x, end=x+.3, text="detail") for x in (2.5, 3.5, 9)]))
            r = omissions.report(p, plan, seq, 12)
            self.assertEqual(r["focus"], [1, 2])
            self.assertAlmostEqual(r["gaps"][0]["seconds"], .2)
            self.assertEqual(r["gaps"][1]["whole"], 2)
            self.assertEqual(omissions.summary(r)["inspect"][0]["source"], [6, 11])


class Image(TestCase):
    def test_recurrence_across_scenes_not_layers(self):
        a = "sample-name-longer-than-a-token"
        photo = dict(sha="first", url="", frames=["abcd4321efabcdef"])
        model = dict(recipe="draw", sha256="second", derived=["new"])
        cat = {a: {}, "new": {}, "model": model}
        refs = {a: photo, "new": dict(photo, sha="alias")}
        plan = dict(scenes=[dict(at=1, references=[a], layers=[dict(src=a)]),
                            dict(at=4, references=["host"]), dict(at=5, references=["model"])])
        result = reuse.within(plan, cat, refs)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["reason"], "similar_picture")
        self.assertEqual(result[0]["previous"], 1)

    def test_phase_comparison_ignores_subtitles_and_plain_portraits(self):
        plan = dict(fps=10, scenes=[dict(at=i, end=i+1) for i in range(5)])
        plan["scenes"][2]["base"] = "host"
        rng = np.random.default_rng(33)
        x = rng.integers(45, 176, size=(50, 48, 27), dtype="uint8")
        x[20:30] = x[:10]
        x[30:40, :31] = x[:10, :31]
        x[40:] = 100
        matches = art.echoes(plan, x)
        self.assertEqual([(v["other"], v["scene"]) for v in matches], [(0, 3)])


class Score(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.p = Path(tmp.name).resolve() / "new"
        self.p.mkdir()
        self.prior = self.p.parent / "old/builds/release"
        self.track = dict(kind="audio", sha256="d"*64, url="https://example.net/recording")
        self.cat = {"alias": self.track, "other": dict(self.track, sha256="f"*64)}
        self.plan = dict(music=[dict(src="alias", at=0, end=3)])
        save(self.prior / "edit.json", dict(music=[dict(src="old")], effects=[dict(src="fx")]))
        save(self.prior / "sources.json", {"old": self.track, "fx": self.cat["other"]})

    def test_only_released_music_not_drafts_foley_or_this_episode(self):
        save(self.p / "builds/earlier/released.json", {})
        self.assertFalse(repertoire.inspect(self.p, self.plan, self.cat)["blocked"])
        save(self.prior / "released.json", {})
        out = repertoire.inspect(self.p, self.plan, self.cat)
        self.assertEqual(out["blocked"], ["alias"])
        with self.assertRaisesRegex(ValueError, "配乐"):
            repertoire.require_fresh(out)
        page = repertoire.inspect(self.p, self.plan, self.cat, keys=["other"])
        repertoire.require_fresh(page)
        self.assertEqual(page["matches"][0]["reason"], "same_page")

    def test_continuation_is_not_looping(self):
        self.plan["music"].extend([dict(at=3, end=6, offset=3, src="alias"),
                                   dict(at=7, end=9, offset=0, src="alias")])
        out = repertoire.inspect(self.p, self.plan, self.cat)
        self.assertEqual([v["at"] for v in out["returns"]], [7])

    def test_portable_fingerprints_no_names_or_urls(self):
        save(self.prior / "released.json", {})
        bundle = {"schema": "takeform-plates-1"}
        repertoire.inspect(self.p, self.plan, self.cat, export=bundle)
        self.assertNotIn("old", json.dumps(bundle))
        self.assertNotIn("https", json.dumps(bundle))
        other = self.p / "nested/new"
        save(other.parent / "previous-media.json", bundle)
        self.assertEqual(repertoire.inspect(other, self.plan, self.cat)["blocked"], ["alias"])
        bundle["music"][0] = ["not a token", "track", "x", ""]
        save(other.parent / "previous-media.json", bundle)
        with self.assertRaises(ValueError):
            repertoire.inspect(other, self.plan, self.cat)


class FullPass(TestCase):
    def test_no_duration_goal_and_no_missing_tail(self):
        for seconds in (.01, 81, 180, 1000.3):
            spans = inspection.intervals(seconds)
            self.assertEqual((spans[0][0], spans[-1][1]), (0, seconds))
            self.assertTrue(all(s[1] == t[0] for s,t in zip(spans, spans[1:])))

    def test_no_fabricated_blank_or_duplicate_evidence(self):
        flags = {"fragment": {}, "omission": {}}
        form = synthetic_pass(inspection.form(240, flags), "test")
        inspection.check(form, 240, flags)
        for change in (
            lambda d: d["judgment"].pop("score"),
            lambda d: d["judgment"]["craft"].update(at=240),
            lambda d: d["reasons"].pop("omission"),
            lambda d: d["coverage"].update(view=""),
            lambda d: d["coverage"].update(audio="sample"),
            lambda d: d["coverage"]["spans"].pop(),
            lambda d: d["coverage"]["spans"][0].update(end=22),
            lambda d: d["coverage"]["spans"][1].update(at=1),
            lambda d: d["coverage"]["spans"][-1].update(picture=""),
            lambda d: d["coverage"]["spans"][-1].update(sound=d["reasons"]["fragment"]),
        ):
            attempt = deepcopy(form)
            change(attempt)
            with self.assertRaises(ValueError):
                inspection.check(attempt, 240, flags)
