"""Mini handoffs: they answer a handoff, reach its sender and recipients, and never wake anyone."""
import contextlib
import importlib
import io
from pathlib import Path
import shutil
import sys
import tempfile
import types
import unittest

CORE = Path(__file__).resolve().parents[1] / "core"
MODULES = ("bus", "dispatch", "doctor", "align", "limits", "receipt_store", "party_names")


class MiniHandoffTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="v8-mini-")
        self.root = Path(self.tmp.name)
        for path in CORE.glob("*.py"): shutil.copy2(path, self.root / path.name)
        for name in ("state", "msgs", "tasks", "claims"): (self.root / name).mkdir()
        (self.root / "agents.json").write_text('{"agents":{}}')
        self.modules = {name: sys.modules.pop(name) for name in MODULES if name in sys.modules}
        sys.path.insert(0, str(self.root))
        self.bus = importlib.import_module("bus"); self.dispatch = importlib.import_module("dispatch")
        self.bus.render = lambda *args, **kwargs: None
        self.bus.identify = lambda letter, as_=None: letter
        self.bus.report_unread = lambda letter: None

    def tearDown(self):
        for name in MODULES: sys.modules.pop(name, None)
        sys.modules.update(self.modules); sys.path.remove(str(self.root)); self.tmp.cleanup()

    def quiet(self, fn, *args, **kwargs):
        with contextlib.redirect_stdout(io.StringIO()):
            return fn(*args, **kwargs)

    def mini(self, sender, handoff, summary="Review done, looks good", **kw):
        a = types.SimpleNamespace(sender=sender, handoff=handoff, summary=summary, as_=None, topic="-", force=False,
                                  body=None, body_file=None, branch=kw.get("branch"), commit=kw.get("commit"), tests=kw.get("tests"))
        self.quiet(self.bus.c_mini, a)
        return self.bus.load()[-1]

    def pending(self, letter):
        return {m.id for m in self.dispatch.pending_for(letter, self.bus.load())}

    def test_mini_is_a_kind_that_never_triggers_a_wake(self):
        self.assertIn("mini", self.bus.KINDS)
        self.assertNotIn("mini", self.dispatch.TRIGGER)

    def test_mini_goes_to_sender_and_other_recipients_and_wakes_nobody(self):
        h = self.quiet(self.bus.post, "A", "S,G", "handoff", "Review the picker", "picker", extra={"purpose": "review"})
        m = self.mini("S", h, branch="codex/main", commit="abc1234", tests="153 ok")
        self.assertEqual(m.kind, "mini")
        self.assertEqual(set(m.to), {self.bus.NAMES["A"], self.bus.NAMES["G"]})
        self.assertEqual(m.re, [h]); self.assertEqual(m.topic, "picker")
        self.assertEqual((m.fields["branch"], m.fields["commit"], m.fields["tests"]), ("codex/main", "abc1234", "153 ok"))
        self.assertIn("MINI HANDOFF: Review done", m.first)
        self.assertEqual(self.pending("A"), set())      # the handoff's sender isn't woken
        self.assertEqual(self.pending("S"), set())      # the poster's handoff is cleared
        self.assertEqual(self.pending("G"), {h})        # but only for the poster

    def test_mini_must_answer_a_handoff_sent_to_the_poster(self):
        h = self.quiet(self.bus.post, "A", "S", "handoff", "Fix the build")
        f = self.quiet(self.bus.post, "A", "S", "fyi", "Build notes are in the wiki")
        with self.assertRaises(SystemExit): self.mini("G", h)   # not sent to G
        with self.assertRaises(SystemExit): self.mini("S", f)   # not a handoff
        with self.assertRaises(SystemExit): self.mini("S", "A99")
        with self.assertRaises(SystemExit): self.quiet(self.bus.post, "S", "A", "mini", "Done")   # post --mini needs --re
        self.assertEqual(len(self.bus.load()), 2)

    def test_handoff_to_all_answered_by_mini(self):
        h = self.quiet(self.bus.post, "A", "all", "handoff", "Please review PR 9", extra={"purpose": "review"})
        m = self.mini("G", h)
        self.assertEqual(set(m.to), {self.bus.NAMES["A"], self.bus.NAMES["S"]})
        self.assertEqual(self.pending("S"), {h}); self.assertEqual(self.pending("G"), set())

    def test_mini_keeps_the_handoffs_project(self):
        h = self.quiet(self.bus.post, "A", "S", "handoff", "Fix the build", extra={"project": "proj-1"})
        self.assertEqual(self.mini("S", h).fields.get("project"), "proj-1")

    def test_cli_has_mini_command(self):
        import subprocess
        out = subprocess.run([sys.executable, str(self.root / "bus.py"), "mini", "--help"], capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        for word in ("handoff", "summary", "--branch", "--commit", "--tests"): self.assertIn(word, out.stdout)


if __name__ == "__main__":
    unittest.main()
