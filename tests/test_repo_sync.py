"""The repo sync behind /sync: fast-forwards only what is safe, keeps backup clones level, and never loses work."""
import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "core"))
import repo_sync

GIT_ENV = dict(os.environ, GIT_AUTHOR_NAME="Ann", GIT_AUTHOR_EMAIL="ann@example.com", GIT_COMMITTER_NAME="Ann",
               GIT_COMMITTER_EMAIL="ann@example.com", GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")


def git(cwd, *args):
    p = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, env=GIT_ENV)
    if p.returncode: raise AssertionError(f"git {' '.join(args)}: {p.stderr}")
    return p.stdout.strip()


@unittest.skipUnless(shutil.which("git"), "git is not installed")
class RepoSyncTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="latch-sync-"))
        self.env = dict(os.environ)
        os.environ.update({k: v for k, v in GIT_ENV.items() if k.startswith("GIT_")})
        self.bus = self.tmp / "bus"; self.bus.mkdir()
        self.origin = self.tmp / "origin.git"
        git(self.tmp, "init", "--bare", "-b", "main", str(self.origin))
        self.work = self.tmp / "author"
        git(self.tmp, "clone", "-q", str(self.origin), str(self.work))
        (self.work / "keep").mkdir(); (self.work / "keep" / "data.txt").write_text("local data\n")
        (self.work / "readme.txt").write_text("one\n")
        git(self.work, "add", "."); git(self.work, "commit", "-qm", "one"); git(self.work, "push", "-q", "origin", "main")
        self.drive = self.tmp / "drive"; self.server = self.tmp / "server"
        self.primary = self.drive / "Work" / "app"
        git(self.tmp, "clone", "-q", str(self.origin), str(self.primary))

    def tearDown(self):
        os.environ.clear(); os.environ.update(self.env)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def push(self, name="two", delete=None):
        if delete: git(self.work, "rm", "-q", "-r", delete)
        else: (self.work / f"{name}.txt").write_text(name + "\n"); git(self.work, "add", ".")
        git(self.work, "commit", "-qm", name); git(self.work, "push", "-q", "origin", "main")

    def cfg(self, **kw):
        cfg, bad = repo_sync.check({"roots": [str(self.drive)], **kw})
        self.assertIsNone(bad)
        return cfg

    def run_sync(self, **kw):
        return repo_sync.run(self.cfg(**kw), out=lambda s: None, bus_root=str(self.bus))

    def status(self, receipt, repo):
        return next(r for r in receipt["rows"] if repo_sync.same(r["repo"], repo))

    def test_a_clean_checkout_is_fast_forwarded_and_the_receipt_keeps_both_commits(self):
        before = git(self.primary, "rev-parse", "--short", "HEAD")
        self.push()
        r = self.status(self.run_sync(), self.primary)
        self.assertEqual(r["status"], "UPDATED")
        self.assertEqual(r["before"], before)
        self.assertEqual(r["after"], git(self.primary, "rev-parse", "--short", "HEAD"))
        last = repo_sync.last(str(self.bus))
        self.assertEqual(last["counts"]["UPDATED"], 1)
        self.assertEqual(len(list((self.bus / "state" / "sync").glob("2*.json"))), 1)

    def test_uncommitted_work_and_local_commits_are_never_touched(self):
        self.push()
        (self.primary / "readme.txt").write_text("my edit\n")
        r = self.status(self.run_sync(), self.primary)
        self.assertEqual(r["status"], "SKIPPED")
        self.assertIn("uncommitted", r["result"])
        self.assertEqual((self.primary / "readme.txt").read_text(), "my edit\n")
        git(self.primary, "commit", "-qam", "mine")
        r = self.status(self.run_sync(), self.primary)
        self.assertEqual(r["status"], "SKIPPED")
        self.assertIn("diverged", r["result"])

    def test_an_update_that_deletes_a_protected_path_is_left_for_a_person(self):
        self.push("drop", delete="keep")
        r = self.status(self.run_sync(protected_paths=["keep"]), self.primary)
        self.assertEqual(r["status"], "SKIPPED")
        self.assertTrue((self.primary / "keep" / "data.txt").exists())
        self.assertEqual(self.status(self.run_sync(), self.primary)["status"], "UPDATED")

    def test_backup_clones_are_kept_level_and_an_offline_backup_is_not_a_failure(self):
        backup = self.server / "Work" / "app"
        git(self.tmp, "clone", "-q", str(self.origin), str(backup))
        self.push()
        receipt = self.run_sync(backups=[{"path": str(self.server), "of": str(self.drive)},
                                         str(self.tmp / "unplugged")])
        self.assertEqual(self.status(receipt, backup)["status"], "UPDATED")
        self.assertEqual(self.status(receipt, backup)["role"], "backup")
        self.assertEqual(self.status(receipt, self.tmp / "unplugged")["status"], "OFFLINE")
        self.assertEqual(receipt["counts"]["FAILED"], 0)
        self.assertIn("backup offline", repo_sync.summary(receipt))

    def test_mirroring_clones_a_missing_backup_once_and_never_over_an_existing_folder(self):
        self.server.mkdir()
        receipt = self.run_sync(backups=[{"path": str(self.server), "of": str(self.drive)}], mirror_missing=True)
        target = self.server / "Work" / "app"
        self.assertEqual(self.status(receipt, target)["status"], "MIRRORED")
        self.assertFalse((target / ".git" / "objects" / "info" / "alternates").exists())   # its own copy
        again = self.run_sync(backups=[{"path": str(self.server), "of": str(self.drive)}], mirror_missing=True)
        self.assertEqual(again["counts"]["MIRRORED"], 0)
        off = self.run_sync(backups=[{"path": str(self.server), "of": str(self.drive)}])
        self.assertEqual(off["counts"]["MIRRORED"], 0)

    def test_mirroring_leaves_an_unrelated_folder_in_the_way_alone(self):
        (self.server / "Work" / "app").mkdir(parents=True)
        (self.server / "Work" / "app" / "notes.txt").write_text("not a repo\n")
        receipt = self.run_sync(backups=[{"path": str(self.server), "of": str(self.drive)}], mirror_missing=True)
        self.assertEqual(receipt["counts"]["MIRRORED"], 0)
        self.assertEqual((self.server / "Work" / "app" / "notes.txt").read_text(), "not a repo\n")

    def test_a_checkout_without_a_remote_is_reported_not_failed(self):
        local = self.drive / "scratch"; local.mkdir(parents=True)
        git(local, "init", "-q", "-b", "main")
        self.assertEqual(self.status(self.run_sync(), local)["status"], "NO REMOTE")

    def test_without_settings_the_projects_and_agent_folders_are_synced(self):
        (self.bus / "agents.json").write_text(json.dumps({"agents": {"A": {"cwd": str(self.primary)}}}))
        (self.bus / "projects.json").write_text(json.dumps({"projects": [{"path": str(self.primary)}]}))
        self.assertEqual(repo_sync.default_roots(str(self.bus)), [str(self.primary)])
        self.push()
        cfg, _ = repo_sync.load(str(self.bus / "sync.json"))
        receipt = repo_sync.run(cfg, out=lambda s: None, bus_root=str(self.bus))
        self.assertEqual([r["status"] for r in receipt["rows"]], ["UPDATED"])

    def test_an_older_bus_folders_own_script_keeps_working_until_settings_are_saved(self):
        cfg, _ = repo_sync.load(str(self.bus / "sync.json"))
        self.assertEqual(repo_sync.legacy_script(cfg, False, str(self.bus)), "")
        (self.bus / "sync.cmd").write_text("@echo off\n")
        self.assertTrue(repo_sync.legacy_script(cfg, False, str(self.bus)).endswith("sync.cmd"))
        self.assertEqual(repo_sync.legacy_script(cfg, True, str(self.bus)), "")

    def test_settings_are_checked(self):
        self.assertIsNotNone(repo_sync.check({"roots": ["relative"]})[1])
        self.assertIsNotNone(repo_sync.check({"backups": [{"path": "x"}]})[1])
        self.assertIsNotNone(repo_sync.check({"depth": 20})[1])
        self.assertIsNotNone(repo_sync.check({"mirror_missing": "yes"})[1])
        cfg = repo_sync.save({"roots": [str(self.drive)], "backups": [str(self.server)]}, str(self.bus / "sync.json"))
        self.assertEqual(cfg["backups"], [{"path": str(self.server), "of": ""}])
        self.assertEqual(repo_sync.load(str(self.bus / "sync.json"))[0]["roots"], [str(self.drive)])


@unittest.skipUnless(shutil.which("git"), "git is not installed")
class SyncCommandTests(unittest.TestCase):
    """/sync settings commands through the bus, in a fresh bus folder."""
    def setUp(self):
        from install_v8 import initialize_bus
        self.tmp = Path(tempfile.mkdtemp(prefix="latch-synccmd-"))
        self.bus_dir = self.tmp / "bus"
        initialize_bus(self.bus_dir, ROOT / "core", "Ann")
        for name in ("bus", "repo_sync", "party_names"): sys.modules.pop(name, None)
        self.path = list(sys.path)
        sys.path.insert(0, str(self.bus_dir))
        import bus
        self.bus = bus
        self.quiet = contextlib.redirect_stdout(io.StringIO()); self.quiet.__enter__()

    def tearDown(self):
        self.quiet.__exit__(None, None, None)
        sys.path[:] = self.path
        for name in ("bus", "repo_sync", "party_names"): sys.modules.pop(name, None)
        sys.path.insert(0, str(ROOT / "core"))
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_folders_backups_and_mirroring_are_set_from_the_console(self):
        work, server = str(self.tmp / "Work"), str(self.tmp / "Server")
        self.bus.sync_command(f"add {work}")
        self.bus.sync_command(f"backup {server} for {work}")
        self.bus.sync_command("mirror on")
        saved = json.loads((self.bus_dir / "sync.json").read_text())
        self.assertEqual(saved["roots"], [work])
        self.assertEqual(saved["backups"], [{"path": server, "of": work}])
        self.assertTrue(saved["mirror_missing"])
        with self.assertRaises(SystemExit): self.bus.sync_command("add relative\\path")
        self.bus.sync_command(f"remove {server}")
        self.assertEqual(json.loads((self.bus_dir / "sync.json").read_text())["backups"], [])

    def test_a_sync_run_posts_its_summary_and_respects_the_cooldown(self):
        empty = self.tmp / "Empty"; empty.mkdir()
        self.bus.sync_command(f"add {empty}")
        self.bus.sync_command("", background=False)
        last = self.bus.load()[-1]
        self.assertEqual((last.kind, last.topic), ("fyi", "sync"))
        self.assertIn("Sync:", last.text)
        with self.assertRaises(SystemExit): self.bus.sync_command("", background=False)

    def test_the_bus_installs_the_sync_module(self):
        self.assertTrue((self.bus_dir / "repo_sync.py").is_file())


if __name__ == "__main__":
    unittest.main()
