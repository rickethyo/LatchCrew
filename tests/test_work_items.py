from pathlib import Path
import os
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import test_bridge
import work_items


class WorkItemTests(unittest.TestCase):
    def setUp(self):
        self.fixture = test_bridge.BridgeTests(); self.fixture.setUp()
        self.bridge, self.bus = self.fixture.bridge, self.fixture.bridge._bus

    def tearDown(self): self.fixture.tearDown()

    def post(self, who, *a, **kw):
        os.environ["LATCHCREW_AGENT"] = who
        try: return self.bus.post(who, *a, **kw)
        finally: os.environ.pop("LATCHCREW_AGENT", None)

    def items(self): return {i["id"]: i for i in self.bridge.get_snapshot()["workItems"]}

    def test_open_ask_is_an_asked_item_waiting_on_the_owner(self):
        item = self.items()[self.fixture.s1]
        self.assertEqual((item["stage"], item["state"], item["originAsk"]), ("asked", "waiting_on_you", self.fixture.s1))
        self.assertEqual(item["title"], "Approve merge of PR 401?")
        self.assertEqual((item["merged"], item["released"]), ("unknown", "unknown"))

    def test_handoff_pr_note_and_review_advance_the_stage(self):
        h = self.post("S", "Ann", "handoff", "Build the bridge field", extra={"branch": "b1", "commit": "abc1234", "purpose": "work"})
        item = self.items()[h]
        self.assertEqual((item["stage"], item["owner"], item["branch"], item["commit"]), ("working", "A", "b1", "abc1234"))
        self.post("A", "Ben", "fyi", "PR #7 ready", re_=h, force=True)
        item = self.items()[h]
        self.assertEqual((item["stage"], item["pr"], item["prReported"]), ("pr", 7, "ready"))
        self.assertEqual(item["merged"], "unknown")
        r = self.post("A", "Ben", "handoff", "Review please", re_=h, extra={"purpose": "review"})
        item = self.items()[h]
        self.assertEqual(item["stage"], "review")
        self.assertEqual(item["messageIds"][-1], r)

    def test_merged_note_does_not_mark_merged_and_failed_note_blocks(self):
        h = self.post("S", "Ann", "handoff", "Work", extra={"purpose": "work"})
        self.post("A", "Ben", "fyi", "PR #9 merged", re_=h, force=True)
        self.assertEqual(self.items()[h]["merged"], "unknown")
        self.assertEqual(self.items()[h]["stage"], "pr")
        self.post("A", "Ben", "fyi", "PR #9 failed: CI", re_=h, force=True)
        self.assertEqual(self.items()[h]["state"], "blocked")

    def test_dispatcher_only_threads_are_not_work(self):
        self.post("D", "Ann", "ask", "your branch is 1 ahead", force=True)
        ids = set(self.items())
        self.assertEqual(len(ids), 2)   # only the two fixture asks

    def test_derived_not_stored_and_serializable(self):
        import json
        json.dumps(self.bridge.get_snapshot()["workItems"])
        self.assertFalse(any("work" in p.name.lower() for p in (self.bridge._bus_dir / "state").iterdir()))

    def test_branch_status_parses_align_lines(self):
        f = work_items.branch_status
        self.assertEqual(f("2026-12-18T10:00:00Z | AHEAD: claude/main is 27 ahead, 3 behind the main branch")["ahead"], 27)
        self.assertEqual(f("t | AHEAD: claude/main is 27 ahead, 3 behind the main branch")["behind"], 3)
        lvl = f("t | LEVEL: claude/main is at abcd1234")
        self.assertEqual((lvl["branch"], lvl["ahead"], lvl["behind"]), ("claude/main", 0, 0))
        self.assertEqual(f("t | UPDATED: x/main moved 2 commit(s) to ab12")["behind"], 0)
        bad = f("t | SKIPPED: x/main has 3 uncommitted item(s)")
        self.assertEqual((bad["ahead"], bad["behind"], bad["result"]), (None, None, "SKIPPED"))
        self.assertIsNone(f("")["ahead"])

    def test_agents_carry_branch_status(self):
        (self.bridge._bus_dir / "state" / "A.align").write_text("t | AHEAD: claude/main is 2 ahead, 1 behind the main branch\n")
        agents = {a["letter"]: a for a in self.bridge.get_snapshot()["agents"]}
        self.assertEqual(agents["A"]["branchStatus"]["ahead"], 2)
        self.assertIsNone(agents["R"]["branchStatus"])


if __name__ == "__main__": unittest.main(verbosity=2)
