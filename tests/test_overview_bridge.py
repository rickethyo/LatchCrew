"""The app calls behind the Projects tab: rows from the live bus, the owner's notes, and what runs where."""
import json
import os
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_bridge

HEAD = "1a2b3c4d" * 5


class FakeEvidence:
    """Stands in for the GitHub and checkout facts, and remembers what was asked."""
    def __init__(self, facts): self.facts, self.asked = facts, []
    def read(self, listed, commits, force=False):
        self.asked.append(({p["id"] for p in listed}, commits, force))
        return self.facts
    def running(self): return False


class OverviewBridgeTests(unittest.TestCase):
    def setUp(self):
        self.fixture = test_bridge.BridgeTests(); self.fixture.setUp()
        self.bridge, self.bus, self.root = self.fixture.bridge, self.fixture.bridge._bus, self.fixture.tmp
        listed = [{"id": "aaaaaaaaaaaa", "name": "SampleApp", "path": str(self.root), "remote": "https://github.com/example/app.git"},
                  {"id": "bbbbbbbbbbbb", "name": "SampleSim", "path": str(self.root / "gone"), "remote": ""}]
        (self.root / "projects.json").write_text(json.dumps({"version": 1, "active": "aaaaaaaaaaaa", "projects": listed}), encoding="utf-8")
        (self.root / "agents.json").write_text(json.dumps({"agents": {}, "project": listed[0]}), encoding="utf-8")
        known = {"checkedAt": "2026-01-05T09:00:00Z", "problem": "", "github": True, "head": {"commit": HEAD, "at": "2026-01-05T08:00:00Z", "subject": ""},
                 "checks": {"state": "pass", "url": ""}, "merged": [], "open": [], "release": None, "checkouts": [],
                 "commits": {"88d0000": {"state": "behind", "pulls": [7], "count": 2}}}
        self.bridge._evidence = self.evidence = FakeEvidence({"aaaaaaaaaaaa": known, "bbbbbbbbbbbb": known})

    def tearDown(self):
        os.environ.pop("LATCHCREW_AGENT", None)
        self.fixture.tearDown()

    def rows(self, **kw):
        data = self.bridge.get_overview(**kw)
        json.dumps(data)      # everything crosses to the page as JSON
        return {r["id"]: r for r in data["rows"]}, data

    def test_every_project_on_the_list_has_a_row(self):
        rows, data = self.rows()
        self.assertEqual({r["name"]: (r["active"], r["found"]) for r in rows.values()}, {"SampleApp": (True, True), "SampleSim": (False, False)})
        self.assertEqual((data["active"], data["checking"], data["needs"]), ("aaaaaaaaaaaa", False, []))
        self.assertEqual(self.evidence.asked[-1], ({"aaaaaaaaaaaa", "bbbbbbbbbbbb"}, {"aaaaaaaaaaaa": [], "bbbbbbbbbbbb": []}, False))
        self.rows(force=True)
        self.assertTrue(self.evidence.asked[-1][2])

    def test_a_recorded_install_belongs_to_its_project_and_is_compared(self):
        result = self.bridge.record_running("bbbbbbbbbbbb", " Test  VM ", "88D0000")
        self.assertTrue(result["ok"], result)
        rows, data = self.rows()
        self.assertEqual(self.evidence.asked[-1][1], {"aaaaaaaaaaaa": [], "bbbbbbbbbbbb": ["88d0000"]})
        self.assertEqual(rows["aaaaaaaaaaaa"]["running"], [])
        place = rows["bbbbbbbbbbbb"]["running"][0]
        self.assertEqual((place["where"], place["commit"], place["state"], place["by"]), ("Test VM", "88d0000", "behind", "R"))
        self.assertEqual([(n["kind"], n["project"], n["text"]) for n in data["needs"]], [("deployment", "bbbbbbbbbbbb", "Update Test VM")])
        # An empty build says that nothing runs there any more.
        self.assertTrue(self.bridge.record_running("bbbbbbbbbbbb", "test vm", "")["ok"])
        rows, data = self.rows()
        self.assertEqual((rows["bbbbbbbbbbbb"]["running"], data["needs"]), ([], []))

    def test_a_version_is_kept_as_a_version(self):
        self.bridge.record_running("bbbbbbbbbbbb", "Tablet", "26122303")
        place = self.rows()[0]["bbbbbbbbbbbb"]["running"][0]
        self.assertEqual((place["version"], place["commit"]), ("26122303", ""))

    def test_digits_alone_are_a_commit_only_when_the_checkout_knows_it(self):
        from unittest.mock import patch
        for known, expected in ((0, ("1234567", "")), (128, ("", "1234567"))):
            with patch.object(test_bridge.sys.modules["bridge"], "run_quietly", return_value=(known, "")) as git:
                self.bridge.record_running("aaaaaaaaaaaa", "Tablet", "1234567")
            self.assertEqual(git.call_args[0][-1], "1234567^{commit}")
            place = self.rows()[0]["aaaaaaaaaaaa"]["running"][0]
            self.assertEqual((place["commit"], place["version"]), expected)

    def test_a_bad_record_posts_nothing(self):
        before = len(self.bus.load())
        for args in (("bbbbbbbbbbbb", "", "88d0000"), ("bbbbbbbbbbbb", "x" * 61, "88d0000"), ("bbbbbbbbbbbb", "VM", "two words"), ("cccccccccccc", "VM", "88d0000")):
            self.assertFalse(self.bridge.record_running(*args)["ok"], args)
        self.assertEqual(len(self.bus.load()), before)

    def test_notes_are_kept_for_each_project(self):
        self.assertTrue(self.bridge.save_project_note("aaaaaaaaaaaa", "note", "  Waiting on\nthe review ")["ok"])
        self.assertTrue(self.bridge.save_project_note("aaaaaaaaaaaa", "goal", "Ship the picker")["ok"])
        rows, _ = self.rows()
        self.assertEqual((rows["aaaaaaaaaaaa"]["note"]["text"], rows["aaaaaaaaaaaa"]["goal"]["text"], rows["aaaaaaaaaaaa"]["goal"]["source"]),
                         ("Waiting on the review", "Ship the picker", "you"))
        self.assertEqual(rows["bbbbbbbbbbbb"]["note"]["text"], "")
        self.bridge.save_project_note("aaaaaaaaaaaa", "note", "")
        rows, _ = self.rows()
        self.assertEqual((rows["aaaaaaaaaaaa"]["note"]["text"], rows["aaaaaaaaaaaa"]["goal"]["text"]), ("", "Ship the picker"))

    def test_a_note_that_cannot_be_kept_is_refused(self):
        for args in (("aaaaaaaaaaaa", "color", "x"), ("aaaaaaaaaaaa", "note", "x" * 201), ("cccccccccccc", "note", "x")):
            self.assertFalse(self.bridge.save_project_note(*args)["ok"], args)
        path = self.root / "state" / "project-notes.json"
        path.write_text("{broken", encoding="utf-8")
        self.assertEqual(self.rows()[0]["aaaaaaaaaaaa"]["note"]["text"], "")
        self.assertFalse(self.bridge.save_project_note("aaaaaaaaaaaa", "note", "x")["ok"])
        self.assertEqual(path.read_text(encoding="utf-8"), "{broken")      # the owner's notes are never overwritten blindly

    def test_a_preview_changes_nothing(self):
        self.bridge.readonly = True
        self.assertFalse(self.bridge.save_project_note("aaaaaaaaaaaa", "note", "x")["ok"])
        self.assertFalse(self.bridge.record_running("aaaaaaaaaaaa", "VM", "88d0000")["ok"])
        self.assertTrue(self.rows()[1]["readonly"])

    def test_the_rows_read_what_the_evidence_module_really_returns(self):
        """Both halves meet here: the pull request comes from the evidence module's own conversion, not from a made-up shape."""
        from core import project_evidence
        node = {"number": 9, "title": "Add a picker", "url": "https://example.test/pull/9", "updatedAt": "2026-01-05T08:30:00Z",
                "headRefName": "codex/main", "headRefOid": HEAD, "isDraft": False, "mergeable": "MERGEABLE", "reviewDecision": None}
        for state, expected in (("PENDING", "Wait for the checks of PR 9"), ("FAILURE", "Fix the failing checks of PR 9"), ("SUCCESS", "Review or merge PR 9")):
            pull = project_evidence._open({**node, "statusCheckRollup": {"state": state, "contexts": {"totalCount": 1}}})
            self.evidence.facts["aaaaaaaaaaaa"] = {**self.evidence.facts["aaaaaaaaaaaa"], "open": [pull]}
            self.assertEqual(self.rows()[0]["aaaaaaaaaaaa"]["next"]["text"], expected)

    def test_this_app_counts_as_running_only_for_its_own_repository(self):
        self.assertIsNone(self.bridge._running_app({"remote": "https://github.com/example/app.git"}))
        self.assertIsNone(self.bridge._running_app({"remote": ""}))
        from core import updater
        self.assertEqual(self.bridge._running_app({"remote": f"https://github.com/{updater.DEFAULT_REPO}.git"})["source"], "app")


if __name__ == "__main__": unittest.main()
