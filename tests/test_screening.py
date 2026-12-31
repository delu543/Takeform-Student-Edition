"""Negative release tests and a whole synthetic multi-round review."""

from pathlib import Path
from tempfile import TemporaryDirectory
import os
import unittest
from unittest.mock import patch
from studio import compass, project, light, screening as gate
from studio.runtime import digest, load, save
from screen_fixture import voice, answer, synthetic_pass


class Review(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.enterContext(voice("maker"))
        self.enterContext(
            patch.object(
                project,
                "source",
                return_value=dict(
                    audio=True, duration=54, kind="video", rate="25/1", sha256="master"
                ),
            )
        )
        self.p = p = project.new(root, "mock")
        save(p / "analysis/host/listen.txt", [])
        for i in range(3):
            save(p / f"analysis/host/audio/{i:04d}.mp3", [])
        self.cat = load(p / "sources.json")
        self.plan = load(p / "edit.json")
        self.plan.update(
            story=[dict(label="a turning point", marks=[4.2, 51.0])],
            profile="experience",
        )
        save(p / "edit.json", self.plan)
        gate.anchor(p)
        self.plan.update(
            cuts=[dict(src="host", start=2, stop=54)],
            scenes=[dict(at=0, end=14), dict(at=14, end=36), dict(at=36, end=52)],
        )
        self.f = self.register("first")

    def checked(self):
        seq, n = project.timeline(self.plan, self.cat)
        return gate.preflight(self.p, self.plan, seq, n)

    def register(self, name):
        s, r = self.checked()
        f = self.p / "builds" / name
        save(f / "film.mp4", name)
        save(f / "edit.json", self.plan)
        save(f / "mapped.json", {})
        save(f / "verified.json", dict(episode=self.p.name, revision=name))
        for file in (
            "craft.json",
            "qc.json",
            "layout.json",
            "trace.npy",
            "audio-hashes.json",
            "portraits-score.json",
            "sync.json",
            "levels.txt",
            "sources.json",
            "direction.json",
        ):
            save(f / file, {})
        save(
            f / "brief/manifest.json",
            dict(audio=[], changed=[[3, 3.5]], exceptions={}, cues={}),
        )
        parent = s["rounds"][-1]["seal"] if s["rounds"] else None
        r.update(
            revision=name,
            seal=gate.evidence(f),
            film=digest(f / "film.mp4"),
            counts={},
            mode="first" if not parent else "edit",
            media_seal=light.seal(f),
            parent=parent,
        )
        s["rounds"].append(r)
        save(self.p / gate.LEDGER, s)
        return f

    def sign(self, problems=()):
        with voice("critic-a"):
            pack = gate.run_review(self.f, "critic")
            return gate.run_review(self.f, "critic", answer(pack, issues=problems))

    def finished_contract(self):
        ledger = gate.state(self.p)
        path = self.f / "brief/manifest.json"
        save(path, dict(load(path), finish=dict(flags={"omission_0": {"at": 0}})))
        save(self.f / "brief/inspection.json", {})
        save(self.f / "sources.json", self.cat)
        ledger["rounds"][-1].update(finish=True, seal=gate.evidence(self.f),
                                    media_seal=light.seal(self.f))
        save(self.p / gate.LEDGER, ledger)
        with voice("separate"):
            pack = gate.run_review(self.f, "critic")
            with self.assertRaises(ValueError):
                gate.run_review(self.f, "critic", answer(pack))
            result = gate.run_review(self.f, "critic", synthetic_pass(answer(pack), "independent"))
            self.assertEqual(result["role"], "producer")
            with self.assertRaises(ValueError):
                gate.run_review(self.f, "producer")
        with self.assertRaisesRegex(ValueError, "全片"):
            gate.authorize(self.p, self.f)
        return gate.run_review(self.f, "producer")

    def test_cannot_release_without_two_complete_passes(self):
        pack = self.finished_contract()
        data = synthetic_pass(answer(pack), "producer")
        result = gate.run_review(self.f, "producer", data)
        self.assertEqual(result["stage"], "clear")
        ledger = gate.authorize(self.p, self.f)
        self.assertEqual(gate.receipt(ledger)["coverage"]["seconds"], 52)
        row = ledger["rounds"][-1]
        self.assertFalse(light.reopen(row, [], []))
        self.assertTrue(light.reopen(row, [], [dict(src="host", start=1, frames=4, stop=2)]))
        row["producer"]["review"]["coverage"]["spans"].clear()
        with self.assertRaises(ValueError):
            gate.history(ledger)

    def test_producer_can_still_reject_a_cleared_cut(self):
        pack = self.finished_contract()
        issue = dict(axis="story", at=4, source=1.5, evidence="lost context", change="restore")
        out = gate.run_review(self.f, "producer", answer(pack, issues=[issue]))
        self.assertEqual(out["stage"], "rework")
        self.assertEqual(next(iter(out["issues"].values()))["source"], 1.5)
        with self.assertRaises(ValueError):
            gate.authorize(self.p, self.f)

    def test_missing_locked_cannot_remove_from_plan(self):
        self.plan.update(
            story=[dict(label="remaining", marks=[51])],
            cuts=[dict(src="host", start=6, stop=54)],
        )
        with self.assertRaisesRegex(ValueError, "锚点"):
            self.checked()

    def test_subject_is_not_a_lock(self):
        self.sign()
        self.plan["profile"] = "reflection"
        self.checked()

    def test_owner_and_unsigned_file(self):
        with self.assertRaises(ValueError):
            gate.authorize(self.p, self.f)
        with self.assertRaises(ValueError):
            gate.run_review(self.f, "critic")
        with self.assertRaises(ValueError):
            gate.run_review(self.f, "viewer")

    def test_reviewer_cannot_deliver_or_sign_again(self):
        self.sign()
        with voice("critic-a"):
            with self.assertRaises(ValueError):
                gate.authorize(self.p, self.f)
            with self.assertRaises(ValueError):
                gate.run_review(self.f, "critic")
            with self.assertRaises(ValueError):
                self.checked()

    def test_original_and_ticket(self):
        with voice("critic-a"):
            form = answer(gate.run_review(self.f, "critic"))
        with voice("critic-b"), self.assertRaises(ValueError):
            gate.run_review(self.f, "critic", form)
        save(self.p / "analysis/host/listen.txt", "changed")
        with self.assertRaises(ValueError):
            self.sign()

    def test_seal_guards_every_round(self):
        self.sign()
        with self.assertRaises(ValueError):
            save(self.f / "brief/board-0.jpg", "different")
            gate.authorize(self.p, self.f)

    def test_extra_frames_share_working_folder_but_not_seal(self):
        with voice("critic-a"):
            pack = gate.run_review(self.f, "critic")
            dest = Path(pack["folder"])
            self.assertNotEqual(dest, self.f / "brief")
            self.assertEqual(dest, Path(pack["opinion"]).parent)
            before = light.seal(self.f)
            save(dest / "crit-01.jpg", "extra")
            save(Path(pack["opinion"]), answer(pack))
            self.assertEqual(light.seal(self.f), before)
            self.assertEqual(gate.run_review(self.f, "critic"), pack)
            self.assertEqual(gate.run_review(self.f, "critic", answer(pack))["stage"], "clear")

    def test_review_copy_cannot_be_substituted(self):
        with voice("critic-a"):
            pack = gate.run_review(self.f, "critic")
            save(Path(pack["folder"]) / "manifest.json", "edited")
            with self.assertRaisesRegex(ValueError, "工作副本"):
                gate.run_review(self.f, "critic", answer(pack))

    def test_protected_pack_still_rejects_unlisted_files(self):
        with voice("critic-a"):
            pack = gate.run_review(self.f, "critic")
            save(self.f / "brief/extra.jpg", "edited")
            with self.assertRaisesRegex(ValueError, "验片结果"):
                gate.run_review(self.f, "critic", answer(pack))

    def test_change_after_clear_stays_local(self):
        self.sign()
        second = self.register("again")
        self.assertEqual(gate.run_review(second)["mode"], "edit")
        with voice("critic-a"), self.assertRaises(ValueError):
            gate.run_review(second, "editor")
        pack = gate.run_review(second, "editor")
        with self.assertRaises(ValueError):
            gate.run_review(second, "editor", dict(answer(pack), at=40))
        gate.run_review(second, "editor", answer(pack))
        gate.authorize(self.p, second)
        with self.assertRaises(ValueError):
            gate.authorize(self.p, self.f)

    def test_unresolved_and_tampered(self):
        verdict = self.sign(
            [
                dict(
                    axis="sound",
                    at=3.15,
                    evidence="last word clipped",
                    change="restore end",
                )
            ]
        )
        with self.assertRaises(ValueError):
            self.checked()
        with self.assertRaises(ValueError):
            gate.authorize(self.p, self.f)
        self.plan["repairs"] = {
            k: dict(at=3.25, change="restore original") for k in verdict["issues"]
        }
        self.checked()
        ledger = gate.state(self.p)
        ledger["rounds"][-1]["review"]["issues"].clear()
        with self.assertRaises(ValueError):
            gate.history(ledger)

    def test_unreleased_does_not_train(self):
        with self.assertRaises(ValueError):
            gate.observe(self.p, self.f.name, methods=["air"])
        self.assertFalse((self.p / "analysis/notes.json").exists())

    def test_methods_local_only(self):
        compass.learn(self.p, "reflection", methods=["air", "air"])
        notes = compass.learn(self.p, "experience", feedback=["sound"])
        self.assertEqual(notes["methods"], ["air"])
        self.assertEqual(notes["feedback"], ["sound"])
        self.assertNotIn("approved", compass.compass())
        self.assertNotIn("revisit", compass.compass())
        with self.assertRaises(ValueError):
            compass.learn(self.p, "reflection", methods=["a new private story"])


class Identity(unittest.TestCase):
    def test_no_guessed_identity(self):
        with patch.dict(os.environ, CODEX_THREAD_ID=""), self.assertRaises(ValueError):
            gate.actor()
