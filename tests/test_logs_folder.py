"""Logs live in the bus folder's Logs subfolder; logs from before 8.8 move there from state on first write."""
import contextlib
import io
from pathlib import Path
import sys
import tempfile
import unittest
import test_receipts

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import lifecycle


class LogsFolderTests(unittest.TestCase):
    def setUp(self):
        self.fixture = test_receipts.ReceiptTests()
        self.fixture.setUp()
        self.bus, self.dispatch, self.root = self.fixture.bus, self.fixture.dispatch, self.fixture.root

    def tearDown(self): self.fixture.tearDown()

    def test_dispatcher_writes_into_logs(self):
        with contextlib.redirect_stdout(io.StringIO()): self.dispatch.log("hello")
        self.assertIn("hello", (self.root / "Logs" / "dispatch.log").read_text(encoding="utf-8"))
        self.assertFalse((self.root / "state" / "dispatch.log").exists())

    def test_old_log_moves_from_state_on_first_write(self):
        (self.root / "state" / "S.run.log").write_text("old run\n", encoding="utf-8")
        self.assertFalse((self.root / "Logs").exists())   # reading never creates anything
        self.assertEqual(self.bus.log_file("S.run.log", create=False), str(self.root / "Logs" / "S.run.log"))
        self.assertFalse((self.root / "Logs").exists())
        path = Path(self.bus.log_file("S.run.log"))
        self.assertEqual(path.read_text(encoding="utf-8"), "old run\n")
        self.assertFalse((self.root / "state" / "S.run.log").exists())

    def test_desktop_log_and_rotations_move(self):
        with tempfile.TemporaryDirectory() as d:
            state = Path(d) / "state"; state.mkdir()
            for n in ("desktop.log", "desktop.log.1"): (state / n).write_text(n)
            path = lifecycle.log_path(d, "desktop.log")
            self.assertEqual(path, Path(d) / "Logs" / "desktop.log")
            self.assertEqual((Path(d) / "Logs" / "desktop.log.1").read_text(), "desktop.log.1")
            self.assertEqual(list(state.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
