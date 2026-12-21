"""Sign-off waits only for recent questions to the owner, bounded by configuration."""
import contextlib
from datetime import datetime, timedelta, timezone
import importlib
import io
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

CORE = Path(__file__).resolve().parents[1] / "core"
MODULES = ("bus", "dispatch", "doctor", "align", "limits", "receipt_store", "party_names")


class ReplyWaitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        for path in CORE.glob("*.py"): shutil.copy2(path, self.root / path.name)
        for folder in ("msgs", "claims", "state", "tasks"): (self.root / folder).mkdir()
        (self.root / "agents.json").write_text(json.dumps({"agents": {}, "owner_reply_wait_seconds": 30}))
        self.saved = {m: sys.modules.pop(m) for m in MODULES if m in sys.modules}
        sys.path.insert(0, str(self.root)); self.bus = importlib.import_module("bus")
        self.bus.render = lambda *args, **kwargs: None

    def tearDown(self):
        for name in MODULES: sys.modules.pop(name, None)
        sys.modules.update(self.saved); sys.path.remove(str(self.root)); self.tmp.cleanup()

    def ask(self, destination="R"):
        with contextlib.redirect_stdout(io.StringIO()):
            mid = self.bus.post("S", destination, "ask", "Please choose the hosted repository")
        return mid

    def test_recent_owner_question_waits_and_timeout_keeps_it_open(self):
        mid = self.ask()
        class Clock(datetime):
            time = datetime.now(timezone.utc)
            @classmethod
            def now(cls, tz=None): return cls.time
        def advance(seconds): Clock.time += timedelta(seconds=seconds)
        with patch.object(self.bus, "datetime", Clock), patch.object(self.bus.time, "sleep", side_effect=advance) as sleep:
            self.bus.wait_for_owner_before_idle("S")
        self.assertTrue(sleep.called)
        self.assertEqual([m.id for m in self.bus.open_asks(self.bus.load())], [mid])

    def test_closed_question_does_not_wait(self):
        mid = self.ask()
        with contextlib.redirect_stdout(io.StringIO()): self.bus.post("R", "S", "fyi", "Selected the repository", closes=mid)
        with patch.object(self.bus.time, "sleep") as sleep:
            self.bus.wait_for_owner_before_idle("S")
        sleep.assert_not_called()

    def test_reply_interrupts_signoff_for_agent_to_handle(self):
        mid = self.ask()
        def reply(_):
            with contextlib.redirect_stdout(io.StringIO()): self.bus.post("R", "S", "ask", "Which release channel?", re_="unrelated")
        with patch.object(self.bus.time, "sleep", side_effect=reply), contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(SystemExit, "handle them"):
                self.bus.wait_for_owner_before_idle("S")

    def test_nested_owner_reply_ends_the_wait(self):
        mid = self.ask()
        with contextlib.redirect_stdout(io.StringIO()):
            follow_up = self.bus.post("S", "R", "fyi", "Both options build successfully", re_=mid)
            self.bus.post("R", "S", "fyi", "Use the first option", re_=follow_up)
        with patch.object(self.bus.time, "sleep") as sleep:
            self.bus.wait_for_owner_before_idle("S")
        sleep.assert_not_called()

    def test_other_agent_question_does_not_block_idle(self):
        self.ask("A")
        with patch.object(self.bus.time, "sleep") as sleep: self.bus.wait_for_owner_before_idle("S")
        sleep.assert_not_called()

    def test_invalid_and_unbounded_timeouts_are_refused(self):
        for value in (0, -1, 1801, True, "forever", float("nan")):
            (self.root / "agents.json").write_text(json.dumps({"owner_reply_wait_seconds": value}))
            with self.assertRaises(SystemExit): self.bus.owner_reply_wait_seconds()


if __name__ == "__main__": unittest.main(verbosity=2)
