"""Doctor's PR reconciliation reports evidence without changing bus decisions."""
import json
import subprocess
import sys
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_bridge


class MergeWatchTests(unittest.TestCase):
    def setUp(self):
        self.fixture = test_bridge.BridgeTests()
        self.fixture.setUp()
        self.bridge = self.fixture.bridge
        self.doctor = self.bridge._doctor
        self.bus = self.bridge._bus
        self.project = {"id": "example", "path": str(self.fixture.tmp),
                        "remote": "https://github.com/example/project.git"}
        self.doctor._PR_CACHE.clear()

    def tearDown(self):
        self.bridge.stop_doctor_schedule()
        self.fixture.tearDown()

    def ask(self, text, project="example", **fields):
        return SimpleNamespace(id="S20", first=text, fields={"project": project, **fields},
                               kind="ask", frm=self.bus.NAMES["S"], to=[self.bus.NAMES["R"]], closes=[])

    def check(self, msgs, run, clock=lambda: 0):
        return self.doctor.merged_ask_checks(msgs, self.project, run, clock)

    def response(self, **states):
        return SimpleNamespace(returncode=0, stdout=json.dumps({"data": {"repository": {
            key: {"state": state} for key, state in states.items()}}}))

    def test_batches_prs_and_keeps_decisions_and_messages_unchanged(self):
        ask = self.ask("ASK: Confirm merge order for PRs #48, #47 and #49?")
        run = Mock(return_value=self.response(p48="MERGED", p47="CLOSED", p49="OPEN"))
        lines = self.check([ask], run)
        self.assertEqual(len(lines), 1)
        self.assertIn("PR #48 merged", lines[0][1])
        self.assertIn("PR #47 closed", lines[0][1])
        self.assertNotIn("PR #49", lines[0][1])
        self.assertEqual(self.bus.open_asks([ask]), [ask])
        self.assertEqual(ask.closes, [])
        self.assertEqual(run.call_count, 1)
        command = run.call_args.args[0]
        self.assertEqual(command[:3], ["gh", "api", "graphql"])
        self.assertIn("pullRequest(number:49)", " ".join(command))
        self.check([ask], run)
        self.assertEqual(run.call_count, 1)
        self.check([ask], run, lambda: 301)
        self.assertEqual(run.call_count, 2)

    def test_ignores_other_projects_closed_asks_and_unreferenced_work(self):
        ask = self.ask("ASK: Review PR #9", project="other")
        run = Mock()
        self.assertEqual(self.check([ask], run), [])
        ask.fields["project"] = "example"
        closer = SimpleNamespace(id="R2", kind="fyi", frm=self.bus.NAMES["R"], closes=[ask.id])
        self.assertEqual(self.check([ask, closer], run), [])
        self.assertEqual(self.check([self.ask("ASK: What next?")], run), [])
        run.assert_not_called()

    def test_structured_work_pr_and_open_state(self):
        ask = self.ask("ASK: Can I proceed?", work="A2")
        work = SimpleNamespace(id="A2", fields={"pr": "12", "project": "example"}, kind="handoff", closes=[])
        run = Mock(return_value=self.response(p12="OPEN"))
        self.assertEqual(self.check([ask, work], run), [])
        run.assert_called_once()

    def test_invalid_remote_and_foreign_work_are_not_queried(self):
        run = Mock()
        self.project["remote"] = None
        self.assertEqual(self.check([self.ask("ASK: PR #9?")], run), [])
        self.project["remote"] = "git@github.com:example/project.git"
        work = SimpleNamespace(id="A2", fields={"pr": "9", "project": "other"}, kind="handoff", closes=[])
        self.assertEqual(self.check([self.ask("ASK: Proceed?", work="A2"), work], run), [])
        run.assert_not_called()

    def test_failure_is_cached_and_never_reuses_previous_success(self):
        ask = self.ask("ASK: Merge PR #9?")
        run = Mock(return_value=self.response(p9="MERGED"))
        self.assertIn("PR #9 merged", self.check([ask], run)[0][1])
        run.side_effect = subprocess.TimeoutExpired("gh", 15)
        lines = self.check([ask], run, lambda: 301)
        self.assertIn("unavailable", lines[0][1])
        self.assertNotIn("merged", lines[0][1])
        self.check([ask], run, lambda: 302)
        self.assertEqual(run.call_count, 2)

    def test_partial_graphql_errors_are_not_evidence(self):
        run = Mock(return_value=SimpleNamespace(returncode=0, stdout=json.dumps({
            "data": {"repository": {"p9": {"state": "MERGED"}}}, "errors": [{"message": "denied"}]})))
        self.assertIn("unavailable", self.check([self.ask("ASK: PR #9?")], run)[0][1])

    def test_periodic_schedule_is_single_and_stoppable_and_readonly_does_not_start(self):
        called = threading.Event()
        with patch.object(self.bridge, "start_doctor", side_effect=called.set) as start:
            self.bridge.start_doctor_schedule(0.01)
            original = self.bridge._doctor_timer
            self.bridge.start_doctor_schedule(0.01)
            self.assertIs(self.bridge._doctor_timer, original)
            self.assertTrue(called.wait(2))
            self.bridge.stop_doctor_schedule()
            self.assertTrue(original.is_set())
            self.assertGreaterEqual(start.call_count, 1)
        self.bridge.readonly = True
        self.bridge.start_doctor_schedule(0.01)
        self.assertIsNone(self.bridge._doctor_timer)

    def test_doctor_does_not_launch_overlapping_workers(self):
        self.bridge._doctor_running = True
        with patch("bridge.threading.Thread") as thread:
            self.assertEqual(self.bridge.start_doctor(), {"started": False})
            thread.assert_not_called()
