"""Built-in /sync (core/sync.py) and the fixes from a second PC's report: lock reuse, PATH, PR base, gh check."""
import importlib, json, os, shutil, subprocess, sys, tempfile, unittest
from pathlib import Path
from unittest.mock import patch

CORE = Path(__file__).resolve().parents[1] / "core"
MODULES = ("bus", "dispatch", "doctor", "align", "limits", "receipt_store", "party_names", "sync")


def git(cwd, *args):
    subprocess.run(["git", "-C", str(cwd), "-c", "user.name=Ann", "-c", "user.email=ann@example.com", *args],
                   check=True, capture_output=True)


class CoreCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="v10-sync-")
        self.root = Path(self.tmp.name) / "bus"; self.root.mkdir()
        for path in CORE.glob("*.py"): shutil.copy2(path, self.root / path.name)
        for name in ("state", "msgs", "tasks", "claims"): (self.root / name).mkdir()
        (self.root / "agents.json").write_text('{"agents":{}}')
        self.saved = {n: sys.modules.pop(n) for n in MODULES if n in sys.modules}
        sys.path.insert(0, str(self.root))
        self.bus = importlib.import_module("bus"); self.dispatch = importlib.import_module("dispatch")
        self.sync = importlib.import_module("sync")

    def tearDown(self):
        for n in MODULES: sys.modules.pop(n, None)
        sys.modules.update(self.saved); sys.path.remove(str(self.root)); self.tmp.cleanup()


class SyncTests(CoreCase):
    def make_pair(self):
        base = Path(self.tmp.name)
        origin, clone = base / "origin.git", base / "clone"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
        subprocess.run(["git", "clone", "-q", str(origin), str(clone)], check=True, capture_output=True)
        (clone / "a.txt").write_text("1"); git(clone, "add", "."); git(clone, "commit", "-qm", "one"); git(clone, "push", "-q", "-u", "origin", "HEAD:main")
        git(clone, "branch", "--set-upstream-to=origin/main")
        other = base / "other"
        subprocess.run(["git", "clone", "-q", str(origin), str(other)], check=True, capture_output=True)
        (other / "a.txt").write_text("2"); git(other, "commit", "-qam", "two"); git(other, "push", "-q")
        return clone

    def test_clean_checkout_is_fast_forwarded(self):
        clone = self.make_pair()
        status, branch, text = self.sync.sync_checkout(str(clone))
        self.assertEqual((status, branch), ("UPDATED", "main")); self.assertEqual((clone / "a.txt").read_text(), "2")

    def test_dirty_checkout_is_left_alone(self):
        clone = self.make_pair(); (clone / "a.txt").write_text("mine")
        status, _, text = self.sync.sync_checkout(str(clone))
        self.assertEqual(status, "SKIPPED"); self.assertIn("uncommitted", text); self.assertEqual((clone / "a.txt").read_text(), "mine")

    def test_protected_deletion_is_not_pulled(self):
        base = Path(self.tmp.name); clone = self.make_pair()
        other = base / "other"; (other / "keep").mkdir(); (other / "keep" / "x").write_text("x")
        git(other, "add", "."); git(other, "commit", "-qm", "add"); git(other, "push", "-q")
        git(clone, "pull", "-q"); git(other, "rm", "-rq", "keep"); git(other, "commit", "-qm", "rm"); git(other, "push", "-q")
        status, _, text = self.sync.sync_checkout(str(clone), ["keep"])
        self.assertEqual(status, "SKIPPED"); self.assertIn("protected", text)

    def test_targets_include_agent_checkouts_and_roots_once(self):
        clone = self.make_pair()
        (self.root / "agents.json").write_text(json.dumps({"agents": {"A": {"cwd": str(clone)}}}))
        found, missing = self.sync.targets(str(self.root), [str(clone.parent), str(clone.parent / "missing")], 3)
        self.assertEqual(sum(1 for c in found if Path(c).name == "clone"), 1)
        self.assertEqual([Path(m).name for m in missing], ["missing"])
        only, _ = self.sync.targets(str(self.root), [str(clone.parent)], 3, include_known=False)
        self.assertIn("clone", [Path(c).name for c in only])

    def test_dry_run_lists_without_running_git(self):
        clone = self.make_pair()
        with patch.object(self.sync, "git", side_effect=AssertionError("git ran")):
            rows = self.sync.run(str(self.root), roots=[str(clone.parent)], include_known=False, dry_run=True)
        self.assertEqual([r[3] for r in rows if Path(r[0]).name == "clone"], ["would sync"])

    def test_plain_words_become_an_ask_to_an_agent(self):
        (self.root / "agents.json").write_text(json.dumps({"agents": {"S": {"enabled": True}}}))
        self.bus.ask_sync_agent("my work folders on D:")
        ask = [m for m in self.bus.load() if m.kind == "ask"][-1]
        self.assertIn("my work folders on D:", ask.text); self.assertIn("--dry-run", ask.text)

    def test_missing_remote_and_summary(self):
        solo = Path(self.tmp.name) / "solo"; solo.mkdir(); subprocess.run(["git", "init", "-q", str(solo)], check=True)
        rows = [(str(solo), *self.sync.sync_checkout(str(solo))[:1], "main", "x")]
        self.assertEqual(self.sync.sync_checkout(str(solo))[0], "NO REMOTE")
        self.assertIn("1 checkout(s)", self.sync.summary([(str(solo), "NO REMOTE", "main", "x")]))

    def test_progress_records_current_repository_results_and_failure(self):
        observed = []
        path = self.root / "state" / "sync-progress.json"
        def run(root, progress, starting, **options):
            starting("repo-a", 0, 2)
            observed.append(json.loads(path.read_text()))
            progress(("repo-a", "UPDATED", "main", "pulled"))
            starting("repo-b", 1, 2)
            observed.append(json.loads(path.read_text()))
            progress(("repo-b", "FAILED", "main", "offline"))
            return [("repo-a", "UPDATED", "main", "pulled"), ("repo-b", "FAILED", "main", "offline")]
        with patch.object(self.sync, "run", side_effect=run):
            self.bus.run_sync_tracked()
        self.assertEqual(observed[0]["current"], "repo-a")
        self.assertEqual(observed[1]["completed"], 1)
        result = json.loads(path.read_text())
        self.assertEqual(result["phase"], "failed")
        self.assertEqual(result["total"], 2)
        self.assertEqual(len(result["rows"]), 2)
        with patch.object(self.sync, "run", side_effect=RuntimeError("scan failed")):
            with self.assertRaises(RuntimeError): self.bus.run_sync_tracked()
        self.assertEqual(json.loads(path.read_text())["error"], "scan failed")

    def test_sync_command_posts_summary_and_respects_cooldown(self):
        with patch.object(self.sync, "run", return_value=[("r", "UPDATED", "main", "pulled 1 commit(s)")]):
            self.bus.start_sync()
            for t in __import__("threading").enumerate():
                if t.name == "sync-all-repos": t.join(30)
        self.assertTrue(any("Sync All Repos" in m.text for m in self.bus.load()))
        with self.assertRaises(SystemExit): self.bus.start_sync()


class SyncPanelTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "Node.js is needed for UI behavior tests")
    def test_progress_panel(self):
        subprocess.run([shutil.which("node"), "tests/test_sync_progress_ui.js"],
                       cwd=CORE.parent, check=True, capture_output=True, text=True)


class WorkResolutionDispatchTests(CoreCase):
    def test_resolved_handoff_stays_out_of_queue_but_new_work_is_dispatched(self):
        name = self.bus.NAMES["S"]
        old = self.bus.post("R", name, "handoff", "Implement sample task", extra={"purpose": "work"})
        path = self.root / "state" / "work-resolutions.json"
        path.write_text(json.dumps({old: {"outcome": "not_pursuing", "messageIds": [old]}}))
        self.assertNotIn(old, {m.id for m in self.dispatch.pending_for("S", self.bus.load())})
        new = self.bus.post("R", name, "handoff", "Implement new sample task", re_=old, extra={"purpose": "work"})
        self.assertIn(new, {m.id for m in self.dispatch.pending_for("S", self.bus.load())})


class LearningTests(CoreCase):
    def test_reused_pid_does_not_count_as_a_running_dispatcher(self):
        me = os.getpid(); mine = self.dispatch.started(me)
        self.bus.wr(self.dispatch.LOCK, f"{me} {mine}")
        self.assertEqual(self.dispatch.lock_pid(), me)
        if mine is not None:
            self.bus.wr(self.dispatch.LOCK, f"{me} {mine + 12345}")
            self.assertIsNone(self.dispatch.lock_pid())
        self.bus.wr(self.dispatch.LOCK, str(me)); self.assertEqual(self.dispatch.lock_pid(), me)   # old format

    def test_take_lock_replaces_a_stale_lock_and_writes_start_time(self):
        self.bus.wr(self.dispatch.LOCK, "99999999 1")
        self.dispatch.take_lock()
        self.assertTrue(self.dispatch.own_lock())

    def test_take_lock_waits_while_another_process_reads_the_stale_lock(self):
        self.bus.wr(self.dispatch.LOCK, "99999999 1")
        remove, tries = os.remove, []
        def busy(path):
            tries.append(path)
            if len(tries) < 3: raise PermissionError(13, "in use by another process")
            remove(path)
        with patch.object(self.dispatch.os, "remove", busy): self.dispatch.take_lock()
        self.assertEqual(len(tries), 3)
        self.assertTrue(self.dispatch.own_lock())

    def test_take_lock_leaves_a_dispatcher_that_started_during_the_wait_alone(self):
        self.bus.wr(self.dispatch.LOCK, "99999999 1")
        def other_wins(path):
            with open(self.dispatch.LOCK, "w", encoding="utf-8") as f: f.write(str(os.getppid()))
            raise PermissionError(13, "in use by another process")
        with patch.object(self.dispatch.os, "remove", other_wins), self.assertRaises(SystemExit):
            self.dispatch.take_lock()
        self.assertEqual(self.bus.rd(self.dispatch.LOCK), str(os.getppid()))

    def test_prompt_names_checkout_branch_and_pr_base(self):
        cfg = {"branch": "claude/main", "cwd": str(self.root)}
        text = self.dispatch.branch_note(cfg, {"id": "p", "base_branch": "main"})
        self.assertIn("claude/main", text); self.assertIn("gh pr create --base main --head claude/main", text)

    def test_refresh_path_adds_new_registry_folders(self):
        with patch.object(self.dispatch, "registry_path", return_value=["Z:\\NewTool"]), patch.dict(os.environ, {"PATH": "A"}), \
             patch("shutil.which", return_value="gh"):
            self.assertEqual(self.dispatch.refresh_path(), ["Z:\\NewTool"])
            self.assertIn("Z:\\NewTool", os.environ["PATH"]); self.assertEqual(self.dispatch.refresh_path(), [])

    def test_doctor_flags_missing_gh_scope(self):
        doctor = importlib.import_module("doctor")
        out = subprocess.CompletedProcess([], 0, "  - Logged in to github.com account ann (keyring)\n  - Token scopes: 'gist', 'repo'\n", "")
        with patch("shutil.which", return_value="gh"), patch("subprocess.run", return_value=out):
            level, text = doctor.github_cli_problem({})
        self.assertEqual(level, "warn"); self.assertIn("read:org", text)
        self.assertIsNone(doctor.github_cli_problem({"github": {"method": "connector"}}))


if __name__ == "__main__":
    unittest.main()
