"""Session ownership and atomic dispatcher/interactive exclusion on isolated buses."""
import json
from pathlib import Path
import subprocess
import sys
import time
import unittest
from unittest.mock import patch
import test_receipts


class SessionGuardTests(unittest.TestCase):
    def setUp(self):
        self.fixture = test_receipts.ReceiptTests()
        self.fixture.setUp()
        self.bus, self.dispatch = self.fixture.bus, self.fixture.dispatch

    def tearDown(self): self.fixture.tearDown()

    def test_second_session_cannot_join_or_sign_off_owner(self):
        self.bus.reserve_session("S", "desktop", "remote")
        with self.assertRaises(SystemExit): self.bus.reserve_session("S", "cli", "cli")
        with self.assertRaises(SystemExit): self.bus.release_session("S", "cli")
        self.assertEqual(self.bus.active_session("S")["id"], "desktop")
        self.bus.release_session("S", "desktop")
        self.bus.reserve_session("S", "cli", "cli")
        self.assertEqual(self.bus.active_session("S")["id"], "cli")

    def test_reservation_beats_stale_presence_and_foreign_offline_marker(self):
        self.bus.reserve_session("S", "desktop", "remote")
        Path(self.bus.D["state"], "S.offline").write_text("old session")
        self.assertTrue(self.dispatch.live("S", 5, time.time()))
        with patch.object(self.bus, "RUN_ID", "desktop"):
            self.bus.guard_session("S")
        with patch.object(self.bus, "RUN_ID", "cli"):
            with self.assertRaises(SystemExit): self.bus.guard_session("S")

    def test_expired_reservation_can_be_recovered(self):
        self.bus.reserve_session("S", "abandoned", "remote")
        path = Path(self.bus.D["state"], "S.session.json")
        record = json.loads(path.read_text()); record["expires"] = time.time() - 1
        path.write_text(json.dumps(record))
        self.bus.reserve_session("S", "replacement", "remote")
        self.bus.release_session("S", pid=999)
        self.assertEqual(self.bus.active_session("S")["id"], "replacement")

    def test_two_concurrent_starts_have_one_winner(self):
        code = "import bus,sys; bus.reserve_session('S',sys.argv[1],'cli')"
        processes = [subprocess.Popen([sys.executable, "-c", code, run], cwd=self.fixture.root,
                     stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for run in ("one", "two")]
        results = [(p.communicate(timeout=15), p.returncode) for p in processes]
        self.assertEqual(sorted(code for _, code in results), [0, 1], results)
        self.assertIn(self.bus.active_session("S")["id"], ("one", "two"))

    def test_dispatcher_launch_is_blocked_before_spawning(self):
        self.bus.reserve_session("S", "desktop", "remote")
        with patch.object(self.dispatch.subprocess, "Popen") as spawn:
            with self.assertRaises(SystemExit): self.dispatch.launch("S", [], {"cmd": ["unused"]})
            spawn.assert_not_called()

    def test_failed_launch_releases_reservation(self):
        Path(self.fixture.root, "agents.json").write_text(json.dumps({"agents": {"S": {"cmd": ["unused"]}}}))
        with patch.object(self.dispatch.subprocess, "Popen", side_effect=OSError("not installed")):
            with self.assertRaises(OSError): self.dispatch.launch("S", [], {"cmd": ["unused"]})
        self.assertIsNone(self.bus.active_session("S"))
