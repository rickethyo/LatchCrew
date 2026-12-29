#!/usr/bin/env python3
"""Tests for bus_actions.py, the rules the terminal console and the desktop app share. No UI libraries needed."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

DESKTOP_DIR = Path(__file__).resolve().parent.parent


class ShippedCopyTests(unittest.TestCase):
    def test_root_and_core_copies_match(self):
        """build_exe.py copies root files over core/ ones, so a fix made only in core/ would never ship."""
        for source in sorted((DESKTOP_DIR / "core").iterdir()):
            root = DESKTOP_DIR / source.name
            if source.is_file() and root.is_file():
                with self.subTest(source.name):
                    self.assertEqual(root.read_text(encoding="utf-8"), source.read_text(encoding="utf-8"))


class ActionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="busact-"))
        for name in ("bus.py", "party_names.py", "receipt_store.py"):
            shutil.copy2(DESKTOP_DIR / "core" / name, self.tmp / name)
        (self.tmp / "names.json").write_text('{"A": "Ann", "S": "Ben", "G": "Gemini", "R": "Sam"}', encoding="utf-8")
        shutil.copy2(DESKTOP_DIR / "bus_actions.py", self.tmp / "bus_actions.py")
        (self.tmp / "agents.json").write_text('{"agents": {}}', encoding="utf-8")
        for d in ("msgs", "claims", "state", "tasks"):
            (self.tmp / d).mkdir()
        for k in ("bus", "bus_actions"):
            sys.modules.pop(k, None)
        sys.path.insert(0, str(self.tmp))
        import bus
        import bus_actions
        self.bus, self.acts = bus, bus_actions

    def tearDown(self):
        sys.path.remove(str(self.tmp))
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_imports_without_any_ui_library(self):
        code = "import sys; sys.modules['textual'] = sys.modules['rich'] = None; import bus_actions"
        r = subprocess.run([sys.executable, "-c", code], cwd=self.tmp, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_reply_line(self):
        p = self.acts.parse_reply_line
        self.assertEqual(p("@ben hi there"), ("S", "ask", "hi there"))
        self.assertEqual(p("!fyi @gemini note"), ("G", "fyi", "note"))
        for line in ("hello", "@all hi", "@sam hi", "@nobody hi", "@ben /approve merge PR 1", "@ben @gemini hi",
                     "@ben hi ; /open", "@ben hi && /open"):
            self.assertIsNone(p(line), line)

    def test_typed_approval(self):
        p = self.acts.parse_typed_approval
        self.assertEqual(p("/approve @ben merge PR 1"), ("S", "merge", "PR 1"))
        self.assertEqual(p("@ann /approve install ExampleProject 1101"), ("A", "install", "ExampleProject 1101"))
        self.assertEqual(p("/approve @ben looks good"), ("S", "", "looks good"))
        self.assertEqual(p("/approve"), (None, "", ""))
        self.assertEqual(p("/approve @sam merge PR 1"), (None, "merge", "PR 1"))
        for line in ("@ben approve this", "/approve @ben merge PR 1 ; /open", "/approved"):
            self.assertIsNone(p(line), line)

    def test_approval_is_scoped_and_expires(self):
        for args in (("S", "merge", "  "), ("S", "deploy", "PR 1"), ("R", "merge", "PR 1"), (None, "merge", "PR 1")):
            with self.assertRaises(ValueError):
                self.acts.send_approval(*args)
        i = self.acts.send_approval("S", "merge", "PR 1", hours=1)
        msgs = self.bus.load()
        self.assertIsNone(self.bus.approval_problem(i, "merge", msgs, "S", "PR 1"))
        self.assertIsNotNone(self.bus.approval_problem(i, "merge", msgs, "S", "PR 2"))
        m = next(m for m in msgs if m.id == i)
        left = datetime.strptime(m.fields["expires"], "%Y-%m-%d %H:%M:%SZ").replace(tzinfo=timezone.utc) - datetime.now(timezone.utc)
        self.assertTrue(3500 < left.total_seconds() <= 3600)

    def test_ordinary_permission_question_is_not_structured_approval(self):
        os.environ["LATCHCREW_AGENT"] = "S"
        try:
            question = self.bus.post("S", "Sam", "ask", "May I change to the required branch to fix the approval test?")
        finally:
            os.environ.pop("LATCHCREW_AGENT")
        self.assertIsNone(self.acts.approval_ask("S", self.bus.load()))
        self.acts.send_reply("S", "ask", "Yes, proceed", [question])
        self.assertEqual(self.acts.asks_waiting_on_owner("S", self.bus.load()), [])

    def test_reply_closes_only_what_was_picked(self):
        os.environ["LATCHCREW_AGENT"] = "S"
        try:
            a = self.bus.post("S", "Sam", "ask", "Approve merge of PR 2?")
            b = self.bus.post("S", "Sam", "ask", "Which colour for the header?")
        finally:
            os.environ.pop("LATCHCREW_AGENT")
        self.assertEqual(self.acts.approval_ask("S", self.bus.load()), a)
        self.acts.send_reply("S", "ask", "one moment")
        self.assertEqual({m.id for m in self.acts.asks_waiting_on_owner("S", self.bus.load())}, {a, b})
        self.acts.send_reply("S", "ask", "green", [b])
        self.assertEqual([m.id for m in self.acts.asks_waiting_on_owner("S", self.bus.load())], [a])


if __name__ == "__main__":
    unittest.main(verbosity=2)
