"""Bus changes from the learnings report: limited marker, commit coverage, review/work handoffs, attachments on
handoffs, branch-policy check in doctor, and review stats."""
import contextlib
import importlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import types
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

CORE = Path(__file__).resolve().parents[1] / "core"
MODULES = ("bus", "dispatch", "doctor", "align", "limits", "receipt_store", "party_names")


class LearningsBusTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="v8-learn-")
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

    def run_quiet(self, fn, *args, **kwargs):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            result = fn(*args, **kwargs)
        return result, out.getvalue(), err.getvalue()

    def handoff(self, sender, to, summary="Fix the build", **kw):
        a = types.SimpleNamespace(sender=sender, to=to, summary=summary, as_=None, topic="-", re=None, force=False,
                                  body=None, body_file=None, branch=kw.get("branch"), commit=kw.get("commit"),
                                  tests=None, project=None, review=kw.get("review", False), attach=kw.get("attach"))
        _, _, err = self.run_quiet(self.bus.c_handoff, a)
        return self.bus.load()[-1], err

    # rec 4
    def test_limit_marker_pauses_until_time_and_resume_clears_it(self):
        until = self.bus.mark_limited("S", 30, "R")
        p = self.bus.pause_of("S")
        self.assertEqual(p["kind"], "limit"); self.assertTrue(p["manual"])
        self.assertAlmostEqual(p["until"], time.time() + 1800, delta=5); self.assertEqual(p["until"], until)
        self.assertTrue(self.dispatch.paused_agent("S"))
        self.assertTrue(self.bus.resume("S")); self.assertFalse(self.dispatch.paused_agent("S"))

    def test_expired_manual_limit_lets_the_agent_start(self):
        self.bus.mark_limited("G", 1, "R")
        path = self.root / "state" / "G.pause"
        data = json.loads(path.read_text()); data["until"] = time.time() - 1; path.write_text(json.dumps(data))
        self.assertFalse(self.dispatch.paused_agent("G")); self.assertFalse(path.exists())

    def test_agent_may_mark_only_itself(self):
        self.bus.real_letter = lambda: ("S", "folder")
        a = types.SimpleNamespace(who="G", by=None, as_=None, minutes=10, reason=None)
        with self.assertRaises(SystemExit): self.run_quiet(self.bus.c_limit, a)
        a.who = "S"; self.run_quiet(self.bus.c_limit, a)
        self.assertEqual(self.bus.pause_of("S")["kind"], "limit")

    def test_console_limit_command(self):
        st = types.SimpleNamespace(full=False, topic=None, mute=set())
        self.bus.real_letter = lambda: (None, None)
        self.run_quiet(self.bus.console_cmd, f"/limit {self.bus.NAMES['S'].lower()} 45", st)
        self.assertAlmostEqual(self.bus.pause_of("S")["until"], time.time() + 2700, delta=5)

    # rec 7
    def test_work_handoff_requires_one_recipient_and_review_can_fan_out(self):
        m, err = self.handoff("A", "all", review=True)
        self.assertEqual(m.fields["purpose"], "review"); self.assertNotIn("warning", err)
        self.assertIn(m.id, {msg.id for msg in self.dispatch.pending_for("S", self.bus.load())})
        self.assertIn(m.id, {msg.id for msg in self.dispatch.pending_for("G", self.bus.load())})
        for recipients in ("all", "S,G"):
            with self.assertRaisesRegex(SystemExit, "Name one recipient"):
                self.handoff("A", recipients)
        self.assertEqual(len(self.bus.load()), 1)
        m, err = self.handoff("A", "S")
        self.assertEqual(m.fields["purpose"], "work"); self.assertNotIn("warning", err)
        self.assertIn(m.id, {msg.id for msg in self.dispatch.pending_for("S", self.bus.load())})
        self.assertNotIn(m.id, {msg.id for msg in self.dispatch.pending_for("G", self.bus.load())})

    def test_cli_group_ask_requires_shared(self):
        for recipients in ("all", "S,G"):
            with self.subTest(recipients=recipients):
                args = ["bus.py", "post", "R", recipients, "--ask", "What did you each observe?"]
                with patch.object(sys, "argv", args), self.assertRaisesRegex(SystemExit, "Name one recipient"):
                    self.run_quiet(self.bus.main)
                with patch.object(sys, "argv", [*args, "--shared"]):
                    self.run_quiet(self.bus.main)
        msgs = self.bus.load()
        self.assertEqual([m.fields.get("purpose") for m in msgs], ["shared", "shared"])
        self.assertEqual(self.dispatch.pending_for("S", msgs), msgs)
        self.assertEqual(self.dispatch.pending_for("G", msgs), msgs)

    def test_legacy_group_work_stays_in_history_without_dispatch_or_take(self):
        owner = self.bus.OWNER
        sender = self.bus.NAMES["A"]
        now = self.bus.now()
        for mid, frm, kind, metadata in (
            ("R1", owner, "ask", ""),
            ("R2", owner, "ask", "job: 10\n"),
            ("A1", sender, "handoff", "purpose: work\n"),
        ):
            (self.root / "msgs" / f"{mid}.md").write_text(
                f"### {mid} | {frm} > all | re: - | - | {kind} | {now}\n"
                f"Work request\n{metadata}\n", encoding="utf-8")
        msgs = self.bus.load()
        self.assertEqual({m.id for m in msgs}, {"R1", "R2", "A1"})
        self.assertEqual([m.id for m in self.dispatch.pending_for("S", msgs)], ["R2"])
        self.assertEqual([m.id for m in self.dispatch.pending_for("G", msgs)], ["R2"])
        for mid in ("R1", "A1"):
            with self.assertRaisesRegex(ValueError, "Name one recipient"):
                self.bus.mark_taken("S", [mid])
        self.assertEqual(self.bus.taken_ids("S"), set())

    # rec 9
    def test_handoff_and_mini_take_attachments(self):
        doc = self.root / "report.md"; doc.write_text("# Report\n")
        h, _ = self.handoff("A", "S", "Review the report", review=True, attach=[str(doc)])
        self.assertEqual(h.fields.get("attachments"), "report.md")
        a = types.SimpleNamespace(sender="S", handoff=h.id, summary="Looks good", as_=None, topic="-", force=False,
                                  body=None, body_file=None, branch=None, commit=None, tests=None, attach=[str(doc)])
        self.run_quiet(self.bus.c_mini, a)
        self.assertEqual(self.bus.load()[-1].fields.get("attachments"), "report.md")

    # rec 3
    def git(self, cwd, *args):
        return subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True).stdout.strip()

    def test_commit_coverage(self):
        if not shutil.which("git"): self.skipTest("git not installed")
        origin = self.root / "origin.git"; work = self.root / "work"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
        subprocess.run(["git", "clone", "-q", str(origin), str(work)], check=True, capture_output=True)
        for k, v in (("user.name", "Ann"), ("user.email", "ann@example.com")): self.git(work, "config", k, v)
        (work / "a.txt").write_text("1"); self.git(work, "add", "."); self.git(work, "commit", "-qm", "one")
        self.git(work, "push", "-q", "origin", "HEAD:main"); self.git(work, "fetch", "-q")
        on_main = self.git(work, "rev-parse", "HEAD")
        (work / "a.txt").write_text("2"); self.git(work, "commit", "-qam", "two")
        late = self.git(work, "rev-parse", "HEAD")
        (self.root / "agents.json").write_text(json.dumps({"agents": {"S": {"cmd": ["x"], "cwd": str(work)}}}))
        align = importlib.import_module("align")
        align.has_open_pr = lambda cwd, branch: False
        self.assertTrue(self.bus.commit_coverage("S", on_main)[0])
        ok, note = self.bus.commit_coverage("S", late, "codex/main")
        self.assertFalse(ok); self.assertIn("isn't on", note)
        self.git(work, "push", "-q", "origin", "HEAD:codex/main"); self.git(work, "fetch", "-q")
        ok, note = self.bus.commit_coverage("S", late, "codex/main")
        self.assertFalse(ok); self.assertIn("no open PR", note)
        align.has_open_pr = lambda cwd, branch: True
        self.assertTrue(self.bus.commit_coverage("S", late, "codex/main")[0])
        self.assertFalse(self.bus.commit_coverage("S", "0" * 40)[0])

    def test_coverage_checks_the_current_remote_head_not_a_stale_ref(self):
        if not shutil.which("git"): self.skipTest("git not installed")
        origin = self.root / "origin.git"; work = self.root / "work"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
        subprocess.run(["git", "clone", "-q", str(origin), str(work)], check=True, capture_output=True)
        for k, v in (("user.name", "Ann"), ("user.email", "ann@example.com")): self.git(work, "config", k, v)
        (work / "a.txt").write_text("1"); self.git(work, "add", "."); self.git(work, "commit", "-qm", "one")
        self.git(work, "push", "-q", "origin", "HEAD:main"); self.git(work, "fetch", "-q")
        self.git(work, "checkout", "-q", "-b", "t"); (work / "a.txt").write_text("2"); self.git(work, "commit", "-qam", "c")
        stale = self.git(work, "rev-parse", "HEAD")
        self.git(work, "push", "-q", "origin", "HEAD:codex/main"); self.git(work, "fetch", "-q")
        # replace the remote head with a different descendant of main; local origin/codex/main stays stale
        other = self.root / "other"
        subprocess.run(["git", "clone", "-q", str(origin), str(other)], check=True, capture_output=True)
        for k, v in (("user.name", "Bo"), ("user.email", "bo@example.com")): self.git(other, "config", k, v)
        (other / "b.txt").write_text("x"); self.git(other, "add", "."); self.git(other, "commit", "-qm", "d")
        self.git(other, "push", "-q", "-f", "origin", "HEAD:codex/main")
        self.assertEqual(self.git(work, "rev-parse", "origin/codex/main"), stale)
        (self.root / "agents.json").write_text(json.dumps({"agents": {"S": {"cmd": ["x"], "cwd": str(work)}}}))
        align = importlib.import_module("align"); align.has_open_pr = lambda cwd, branch: True
        ok, note = self.bus.commit_coverage("S", stale, "codex/main")
        self.assertFalse(ok, note)
        self.assertTrue(self.bus.commit_coverage("S", self.git(other, "rev-parse", "HEAD"), "codex/main")[0])

    def test_coverage_problem_warns_but_still_posts(self):
        self.bus.commit_coverage = lambda letter, commit, branch=None: (False, "commit abc isn't on origin/main")
        m, err = self.handoff("S", "A", commit="abc", branch="codex/main")
        self.assertEqual(m.fields["commit"], "abc"); self.assertIn("isn't on origin/main", err)

    # rec 6
    def test_doctor_flags_a_branch_off_the_written_policy(self):
        doctor = importlib.import_module("doctor")
        self.bus.active_project = lambda: {"allowed_branches": ["main", "claude/main", "codex/main"]}
        self.assertIsNone(doctor.branch_policy_problem({}, {"branch": "codex/main"}))
        self.assertIn("isn't on the authorized list", doctor.branch_policy_problem({}, {"branch": "codex/topic-1"}))
        self.bus.active_project = lambda: None
        self.assertIsNone(doctor.branch_policy_problem({}, {"branch": "anything"}))       # no written policy
        self.assertIn("authorized", doctor.branch_policy_problem({"branches": ["main"]}, {"branch": "x"}))

    # rec 8
    def test_review_stats(self):
        ask = self.run_quiet(self.bus.post, "R", "S", "ask", "Can you fix the build?")[0]
        self.run_quiet(self.bus.post, "S", "R", "fyi", "Fixed in PR 3", re_=ask, closes=ask)
        self.run_quiet(self.bus.post, "R", "G", "ask", "Still open?")
        log = ("2026-12-18 01:00:00Z started Sable (pid 1) for R1\n2026-12-18 01:01:00Z Sable exited (0)\n"
               "2026-12-18 01:02:00Z started Leo (pid 2) for R3\n2026-12-18 01:03:00Z Leo exited (1)\n")
        s = self.bus.review_stats(self.bus.load(), log)
        self.assertEqual((s["messages"], s["asks"], s["asks_closed"]), (3, 2, 1))
        self.assertIsNotNone(s["median_close_minutes"])
        self.assertEqual((s["wakes"], s["exits"], s["clean_exits"]), (2, 2, 1))
        later = datetime(2030, 1, 1, tzinfo=timezone.utc)
        self.assertEqual(self.bus.review_stats(self.bus.load(), log, since=later)["messages"], 0)

    def test_review_stats_counts_a_multi_recipient_ask_closed_only_when_all_answer(self):
        self.bus.active_agents = lambda: ["A", "S"]
        ask = self.run_quiet(self.bus.post, "R", "A,S", "ask", "Both of you: status?", extra={"purpose": "shared"})[0]
        self.run_quiet(self.bus.post, "A", "R", "fyi", "mine is fine", re_=ask, closes=ask)
        s = self.bus.review_stats(self.bus.load())
        self.assertEqual((s["asks"], s["asks_closed"], s["median_close_minutes"]), (1, 0, None))
        self.assertEqual([m.id for m in self.bus.open_asks(self.bus.load())], [ask])
        self.run_quiet(self.bus.post, "S", "R", "fyi", "mine too", re_=ask, closes=ask)
        s = self.bus.review_stats(self.bus.load())
        self.assertEqual(s["asks_closed"], 1); self.assertFalse(self.bus.open_asks(self.bus.load()))
        # the sender closing it closes it for everyone
        ask2 = self.run_quiet(self.bus.post, "R", "A,S", "ask", "Second?", extra={"purpose": "shared"})[0]
        self.run_quiet(self.bus.post, "R", "A,S", "fyi", "never mind", re_=ask2, closes=ask2)
        self.assertEqual(self.bus.review_stats(self.bus.load())["asks_closed"], 2)

    def test_cli_has_new_commands(self):
        for cmd, words in (("limit", ("--minutes", "--by")), ("stats", ("--since",)), ("handoff", ("--review", "--attach"))):
            out = subprocess.run([sys.executable, str(self.root / "bus.py"), cmd, "--help"], capture_output=True, text=True)
            self.assertEqual(out.returncode, 0, out.stderr)
            for w in words: self.assertIn(w, out.stdout)


if __name__ == "__main__":
    unittest.main()
