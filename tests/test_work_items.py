from pathlib import Path
from contextlib import redirect_stdout
import io
import os
import sys
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import test_bridge
import work_items
from core import work_evidence, work_stages


class WorkItemTests(unittest.TestCase):
    def setUp(self):
        self.fixture = test_bridge.BridgeTests(); self.fixture.setUp()
        self.bridge, self.bus = self.fixture.bridge, self.fixture.bridge._bus

    def tearDown(self): self.fixture.tearDown()

    def post(self, who, *a, **kw):
        os.environ["LATCHCREW_AGENT"] = who
        try: mid = self.bus.post(who, *a, **kw)
        finally: os.environ.pop("LATCHCREW_AGENT", None)
        # Two posts can fall on one tick of the Windows clock; their file times must still tell which came first.
        self.written = max(getattr(self, "written", 0) + 0.001, time.time())
        if mid: os.utime(self.fixture.tmp / "msgs" / f"{mid}.md", (self.written, self.written))
        return mid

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

    def test_unlinked_followup_naming_one_message_joins_its_thread(self):
        h = self.post("S", "Ann", "handoff", "Work", extra={"purpose": "work"})
        f = self.post("A", "Ben", "fyi", f"{h} received, starting", force=True)
        other = self.post("A", "Ben", "fyi", f"Unrelated {h} and {self.fixture.s1} both", force=True)
        items = self.items()
        self.assertIn(f, items[h]["messageIds"])
        self.assertNotIn(other, items[h]["messageIds"])

    def test_merged_note_does_not_mark_merged_and_failed_note_blocks(self):
        h = self.post("S", "Ann", "handoff", "Work", extra={"purpose": "work"})
        self.post("A", "Ben", "fyi", "PR #9 merged", re_=h, force=True)
        self.assertEqual(self.items()[h]["merged"], "unknown")
        self.assertEqual(self.items()[h]["stage"], "pr")
        self.post("A", "Ben", "fyi", "PR #9 failed: CI", re_=h, force=True)
        self.assertEqual(self.items()[h]["state"], "blocked")

    def test_mini_finishes_work_and_open_asks_keep_it_waiting(self):
        h = self.post("R", "Ann", "handoff", "Prepare the report")
        q = self.post("A", "Ben", "ask", "Can you check the wording?", re_=h)
        self.post("A", "Sam", "mini", "Report prepared", re_=h)
        self.assertEqual(self.items()[h]["state"], "waiting")
        self.post("S", "Ann", "fyi", "Wording checked", closes=q)
        self.post("R", "Ann", "fyi", "Thanks for the report", re_=h, force=True)
        item = self.items()[h]
        self.assertEqual((item["state"], item["owner"], item["stage"]), ("done", "A", "working"))
        self.post("R", "Ann", "ask", "Include the dates too", re_=h)
        self.assertEqual(self.items()[h]["state"], "waiting")

    def test_late_mini_does_not_complete_new_handoff(self):
        h = self.post("R", "Ann", "handoff", "Prepare the first draft")
        newer = self.post("R", "Ben", "handoff", "Take over the draft", re_=h)
        self.post("A", "Sam", "mini", "First draft finished", re_=h)
        item = self.items()[h]
        self.assertEqual((item["state"], item["owner"]), ("active", "S"))
        self.post("S", "Sam", "done", "Finished the draft", re_=newer)
        item = self.items()[h]
        self.assertEqual((item["state"], item["owner"]), ("done", "S"))

    def test_completion_credits_the_actual_author_of_legacy_group_work(self):
        with patch.object(self.bus, "assignment_problem", return_value=None):
            h = self.post("R", "Ann,Ben", "handoff", "Prepare a report")
        self.assertEqual(self.items()[h]["owner"], "")
        self.post("S", "Sam", "mini", "Report finished", re_=h)
        item = self.items()[h]
        self.assertEqual((item["state"], item["owner"]), ("done", "S"))

    def test_review_mini_leaves_the_implementation_owner_in_place(self):
        h = self.post("R", "Ann", "handoff", "Build the report")
        r = self.post("A", "Ben", "handoff", "Review the report", re_=h, extra={"purpose": "review"})
        self.post("A", "Sam", "mini", "Report built", re_=h)
        self.assertEqual(self.items()[h]["state"], "active")
        self.post("S", "Ann", "mini", "Report reviewed", re_=r)
        item = self.items()[h]
        self.assertEqual((item["state"], item["owner"]), ("done", "A"))

    def handoff_cli(self, *args):
        with patch.object(sys, "argv", ["bus.py", *args]), redirect_stdout(io.StringIO()), \
                patch.object(self.bus, "identify", side_effect=lambda letter, _: letter), \
                patch.object(self.bus, "warn_coverage"), patch.object(self.bus, "report_unread"):
            self.bus.main()
        return self.bus.load()[-1]

    def test_late_review_mini_preserves_new_head_and_marks_old_evidence_stale(self):
        old, current = "a" * 40, "b" * 40
        with patch.object(self.bus, "active_project", return_value={"id": "sample"}):
            review = self.handoff_cli("handoff", "S", "A", "Review", "--review", "--pr", "4", "--commit", old)
            self.handoff_cli("handoff", "S", "A", "Review the revision", "--review", "--pr", "5",
                             "--commit", current, "--re", review.id)
            late = self.handoff_cli("mini", "A", review.id, "Old review finished", "--pr", "4",
                                    "--commit", old, "--tests", "all checks passed", "--evidence", "tests=pass")
        item = self.items()[review.id]
        self.assertEqual((item["pr"], item["commit"]), (5, current))
        self.assertEqual(item["evidence"]["tests"],
                         {"status": "stale", "reportedStatus": "pass", "project": "sample", "commit": old,
                          "messageId": late.id})
        self.assertEqual(item["evidence"]["ci"], {"status": "unknown"})

    def test_cli_evidence_is_validated_and_installer_results_match_the_digest(self):
        commit, digest = "a" * 40, "b" * 64
        with patch.object(self.bus, "active_project", return_value={"id": "sample"}):
            options = ("handoff", "S", "A", "Build", "--commit", commit)
            for evidence in ("ci=pass", "fresh-pc=pass", "webview2=probably"):
                with self.subTest(evidence=evidence), self.assertRaises(SystemExit):
                    self.handoff_cli(*options, "--evidence", evidence)
            msg = self.handoff_cli(*options, "--evidence", "frozen=pass", "--installer-sha256", digest,
                                   "--evidence", "ci=not-run", "--evidence-run", "Windows source")
        self.assertEqual(self.items()[msg.id]["evidence"]["frozen"]["status"], "unknown")
        self.assertEqual(self.items()[msg.id]["evidence"]["ci"]["run"], "Windows source")
        self.assertEqual(work_evidence.roll_up([msg], "sample", commit, digest)["frozen"]["status"], "pass")
        self.assertEqual(work_evidence.roll_up([msg], "sample", commit, "c" * 64)["frozen"]["status"], "stale")
        self.assertEqual(work_evidence.roll_up([msg], "other", commit, digest)["frozen"]["status"], "unknown")

    def test_snapshot_uses_verification_for_the_scoped_commit_and_explicit_pr(self):
        commit = "a" * 40
        path = str(Path(__file__).resolve().parent)
        project = {"id": "sample", "path": path, "remote": "https://github.com/example/sample"}
        handoff = self.post("S", "Ann", "handoff", "Mention the unrelated PR #19", extra={
            "commit": commit, "project": "sample", "pr": "4"
        })
        self.post("A", "Ben", "fyi", "PR #9 merged", re_=handoff, extra={"project": "other"}, force=True)
        subject = work_stages.Subject(path, "example/sample", 4, commit)
        result = {**work_stages.unknown(), "merged": "verified", "released": "verified",
                  "release": {"version": "2.0.0"}, "source": "online"}
        with patch.object(self.bus, "known_projects", return_value=[project]), \
                patch.object(self.bridge._work_stages, "read", return_value={subject: result}) as stage_read:
            item = self.items()[handoff]
            self.assertEqual(list(stage_read.call_args.args[0]), [subject])
        self.assertEqual((item["pr"], item["stage"]), (4, "released"))
        self.assertEqual(item["stageVerification"]["release"]["version"], "2.0.0")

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

    def test_work_item_waiting_on_participants_review_pending_and_handoffs(self):
        h = self.post("R", "Ann", "ask", "Implement graphical Work overview")
        item = self.items()[h]
        self.assertEqual(item["waitingOn"], ["A"])
        self.assertEqual(item["participants"], ["R", "A"])
        self.assertEqual(item["reviewPending"], [])
        self.assertEqual(item["handoffs"], [])

        # Ann hands off PR for review to Ben
        r = self.post("A", "Ben", "handoff", "Please review PR #18", re_=h, extra={"purpose": "review", "pr": "18"})
        item = self.items()[h]
        self.assertEqual(item["stage"], "review")
        self.assertEqual(item["reviewPending"], ["S"])
        self.assertEqual(item["reviewedBy"], [])
        self.assertEqual(item["participants"], ["R", "A", "S"])
        self.assertEqual(len(item["handoffs"]), 1)
        self.assertEqual((item["handoffs"][0]["id"], item["handoffs"][0]["from"], item["handoffs"][0]["to"], item["handoffs"][0]["purpose"]),
                         (r, "A", ["S"], "review"))

        # Ben posts a progress FYI -> must NOT clear reviewPending or mark Ben as reviewed
        self.post("S", "Ann", "fyi", "Will review PR #18 after my build finishes", re_=r, force=True)
        item = self.items()[h]
        self.assertEqual(item["reviewedBy"], [])
        self.assertEqual(item["reviewPending"], ["S"])

        # Ben posts an actual review mini -> reviewedBy includes S and reviewPending clears
        self.post("S", "Ann", "mini", "Reviewed PR #18, looks solid", re_=r, force=True)
        item = self.items()[h]
        self.assertEqual(item["reviewedBy"], ["S"])
        self.assertEqual(item["reviewPending"], [])
        self.assertEqual(item["participants"], ["R", "A", "S"])

    def test_review_all_tracks_latest_round_responders_only(self):
        c1, c2 = "1" * 40, "2" * 40
        h = self.post("R", "Ann", "ask", "Ship multi-round review tracking")
        r1 = self.post("A", "all", "handoff", "Review PR #22 round 1", re_=h,
                       extra={"purpose": "review", "pr": "22", "commit": c1})
        item = self.items()[h]
        self.assertEqual(item["reviewPending"], ["all"])
        self.assertEqual(item["reviewedBy"], [])

        # Progress FYI from Ben does not count as completing the review
        self.post("S", "Ann", "fyi", "Taking a look shortly", re_=r1, force=True)
        self.assertEqual(self.items()[h]["reviewedBy"], [])

        # Ben responds to round 1 with findings handoff -> counts as actual review response
        self.post("S", "Ann", "handoff", "Round 1 findings", re_=r1,
                  extra={"purpose": "work", "commit": c1}, force=True)
        item = self.items()[h]
        self.assertEqual(item["reviewPending"], ["all"])
        self.assertEqual(item["reviewedBy"], ["S"])

        # Ann starts round 2 review-all on a new commit -> Ben must not stay in reviewedBy
        r2 = self.post("A", "all", "handoff", "Review PR #22 round 2", re_=h,
                       extra={"purpose": "review", "pr": "22", "commit": c2})
        item = self.items()[h]
        self.assertEqual(item["reviewPending"], ["all"])
        self.assertEqual(item["reviewedBy"], [])

        # Review author posting a follow-up note on r2 does not count as an external reviewer
        self.post("A", "all", "fyi", "Pushed CI re-run", re_=r2, force=True)
        self.assertEqual(self.items()[h]["reviewedBy"], [])

        # Sam responds to round 2 with a mini -> only Sam is in reviewedBy, Ben is still pending
        self.post("G", "Ann", "mini", "Round 2 looks good", re_=r2, extra={"commit": c2}, force=True)
        item = self.items()[h]
        self.assertEqual(item["reviewPending"], ["all"])
        self.assertEqual(item["reviewedBy"], ["G"])

        # Ben responds to round 2 with a review ask -> both Sam and Ben are in reviewedBy
        self.post("S", "Ann", "ask", "Can round 2 also guard empty input?", re_=r2, force=True)
        self.assertEqual(self.items()[h]["reviewedBy"], ["G", "S"])

    def test_snapshot_claims_include_owner_letter_and_since(self):
        self.handoff_cli("claim", "A", "work-ui", "--repo", "SampleRepo", "ui/app.js", "ui/style.css")
        claims = self.bridge.get_snapshot()["claims"]
        self.assertEqual(len(claims), 1)
        self.assertEqual(claims[0]["slug"], "work-ui")
        self.assertEqual(claims[0]["repo"], "SampleRepo")
        self.assertEqual(claims[0]["ownerLetter"], "A")
        self.assertTrue(bool(claims[0]["since"]))
        self.assertEqual(claims[0]["paths"], ["ui/app.js", "ui/style.css"])


if __name__ == "__main__": unittest.main(verbosity=2)
