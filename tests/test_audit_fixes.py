"""Regressions found by the 10.4 audit, against an isolated staged bus (never live state)."""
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
from unittest.mock import patch

import projects

CORE = Path(__file__).resolve().parents[1] / "core"
MODULES = ("bus", "dispatch", "doctor", "align", "limits", "receipt_store", "party_names", "local_agent", "bus_actions")


class StagedBus(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="audit-fixes-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve() / "bus"
        self.root.mkdir()
        for path in CORE.glob("*.py"): shutil.copy2(path, self.root / path.name)
        for name in ("state", "msgs", "tasks", "claims"): (self.root / name).mkdir()
        (self.root / "agents.json").write_text('{"agents":{}}')
        saved = {name: sys.modules.pop(name) for name in MODULES if name in sys.modules}
        sys.path.insert(0, str(self.root))
        self.addCleanup(self.restore, saved)
        self.bus = importlib.import_module("bus")

    def restore(self, saved):
        for name in MODULES: sys.modules.pop(name, None)
        sys.modules.update(saved); sys.path.remove(str(self.root))

    def quiet(self, action, *args, **kwargs):
        with contextlib.redirect_stdout(io.StringIO()): return action(*args, **kwargs)


class RenderTests(StagedBus):
    def test_receipts_are_read_once_however_many_messages_wait_for_the_owner(self):
        agent = self.bus.NAMES["A"]
        for n in range(5):
            (self.root / "msgs" / f"A{n + 1}.md").write_text(
                f"### A{n + 1} | {agent} > {self.bus.OWNER} | re: - | t | fyi | 2026-01-0{n + 1} 00:00:00Z\nFYI: note {n}\nsession: cli\n",
                encoding="utf-8")
        with patch.object(self.bus, "read_ids", return_value={"A1"}) as read:
            self.bus.render(quiet=True)
        self.assertEqual(read.call_count, 1)
        waiting = (self.root / "THREAD.md").read_text(encoding="utf-8").split("## Open checklists")[0]
        self.assertNotIn("**A1**", waiting)
        for n in range(2, 6): self.assertIn(f"**A{n}**", waiting)


class ChainTests(StagedBus):
    def test_separators_inside_a_message_are_text(self):
        split = self.bus.split_chain
        for line in ("@ben run npm install && npm test and report", "@ben try a ; b ; c", "just a note && more",
                     "!fyi @ben build && deploy", "? why a ; b", "/ask-all run a && b", "/reply A1 yes ; go on",
                     "@ben run it && /usr/bin/check now", "@ben npm i a && @scope/pkg is next"):
            self.assertEqual(split(line), ([line], []), line)

    def test_a_command_after_a_separator_still_chains(self):
        split = self.bus.split_chain
        self.assertEqual(split("@ben hold on ; /open"), (["@ben hold on", "/open"], [";"]))
        self.assertEqual(split("@ben a && b && @ann c"), (["@ben a && b", "@ann c"], ["&&"]))
        self.assertEqual(split("note ; !fyi @ben hi ; ? all good"), (["note", "!fyi @ben hi", "? all good"], [";", ";"]))
        self.assertEqual(split("/approve @ben merge PR 1 ; /open"), (["/approve @ben merge PR 1", "/open"], [";"]))
        self.assertEqual(split("/open ; hello everyone"), (["/open", "hello everyone"], [";"]))

    def test_one_agent_gets_the_whole_message(self):
        state = types.SimpleNamespace(topic=None, mute=set(), full=False)
        line = f"@{self.bus.NAMES['S'].lower()} please run npm install && npm test"
        self.assertTrue(self.quiet(self.bus.run_line, line, state, out=lambda *a: None))
        msgs = self.bus.load()
        self.assertEqual([(m.kind, m.to) for m in msgs], [("ask", [self.bus.NAMES["S"]])])
        self.assertIn("npm install && npm test", msgs[0].first)


class LockTests(StagedBus):
    def lock(self, content, age, name="posts.lock"):
        path = self.root / "state" / name
        path.write_text(content, encoding="utf-8")
        then = time.time() - age
        os.utime(path, (then, then))
        return path

    def test_an_old_unreadable_lock_is_recovered(self):
        for content in ("", "{", "[]", '{"token": "x"}', '{"pid": "soon"}'):
            path = self.lock(content, 600)
            with self.bus.file_lock("posts", timeout=1): self.assertTrue(path.exists())
            self.assertFalse(path.exists(), content)

    def test_a_new_unreadable_lock_is_respected(self):
        path = self.lock("", 0)
        with self.assertRaises(SystemExit):
            with self.bus.file_lock("posts", timeout=0.2): pass
        self.assertTrue(path.exists())

    def test_an_old_lock_with_a_live_owner_is_respected(self):
        path = self.lock(json.dumps({"pid": os.getpid(), "token": "x"}), 600)
        dispatch = importlib.import_module("dispatch")
        with patch.object(dispatch, "alive", return_value=True), self.assertRaises(SystemExit):
            with self.bus.file_lock("posts", timeout=0.2): pass
        self.assertTrue(path.exists())

    def test_doctor_reports_leftover_locks_only(self):
        doctor, dispatch = importlib.import_module("doctor"), importlib.import_module("dispatch")
        self.lock("", 600)
        self.lock(json.dumps({"pid": 4242, "token": "x"}), 600, "claims.lock")
        self.lock("", 600, "agent-setup.lock")
        self.lock("", 5, "receipts.lock")
        self.lock("1 1", 600, "dispatch.lock")
        with patch.object(dispatch, "alive", return_value=True): lines = doctor.lock_problems()
        self.assertEqual(len(lines), 3, lines)
        self.assertIn("agent-setup.lock", lines[0]); self.assertIn("delete it", lines[0])
        self.assertIn("claims.lock has been held", lines[1]); self.assertIn("4242", lines[1])
        self.assertIn("posts.lock was left behind", lines[2])


class GitTests(StagedBus):
    def git(self, folder, *args):
        subprocess.run(["git", "-C", str(folder), "-c", "user.name=Sam", "-c", "user.email=sam@example.com", *args],
                       check=True, capture_output=True)

    def setUp(self):
        super().setUp()
        self.repo = self.root.parent / "repo"; self.repo.mkdir()
        self.git(self.repo, "init", "-q", "-b", "master")
        self.git(self.repo, "commit", "-q", "--allow-empty", "-m", "start")

    def test_a_master_repository_without_a_recorded_default_uses_origin_master(self):
        align = importlib.import_module("align")
        self.assertEqual(align.base_ref(str(self.repo)), "origin/main")   # nothing fetched yet
        self.git(self.repo, "update-ref", "refs/remotes/origin/master", "HEAD")
        self.assertEqual(align.base_ref(str(self.repo)), "origin/master")

    def test_local_agent_git_status_is_readable(self):
        local = importlib.import_module("local_agent")
        (self.repo / "new.txt").write_text("x")
        workspace = types.SimpleNamespace(root=self.repo, path=lambda p: self.repo)
        text = local.Workspace.tool(workspace, "git_status", {})
        self.assertEqual(text.splitlines(), ["## master", "?? new.txt"])


class ProjectListTests(unittest.TestCase):
    def test_a_damaged_list_is_reported_and_never_replaced(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(projects.load(folder)["projects"], [])   # none saved yet
            path = Path(folder) / projects.FILE
            for damaged in ('{"projects": [{"id": "a"', '{"projects": 3}', "[]"):
                path.write_text(damaged, encoding="utf-8")
                for action in (lambda: projects.recent(folder), lambda: projects.add(folder, folder, {}),
                               lambda: projects.forget(folder, "a")):
                    with self.assertRaisesRegex(ValueError, "can't be read"): action()
                self.assertEqual(path.read_text(encoding="utf-8"), damaged)


if __name__ == "__main__":
    unittest.main()
