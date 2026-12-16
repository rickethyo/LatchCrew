import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import agent_setup
import projects


def git(cwd, *args):
    subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True,
                   env={"GIT_CONFIG_GLOBAL": "/dev/null" if sys.platform != "win32" else "NUL", "PATH": __import__("os").environ["PATH"],
                        "GIT_AUTHOR_NAME": "Ann", "GIT_AUTHOR_EMAIL": "ann@example.com",
                        "GIT_COMMITTER_NAME": "Ann", "GIT_COMMITTER_EMAIL": "ann@example.com",
                        **({"SYSTEMROOT": __import__("os").environ.get("SYSTEMROOT", "")} if sys.platform == "win32" else {})})


class ProjectTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name).resolve()
        self.bus = base / "bus"; self.bus.mkdir()
        (self.bus / "bus.py").write_text("# fixture")
        self.repo = base / "app"; self.repo.mkdir()
        git(self.repo, "init", "-q", "-b", "main")
        (self.repo / "README.md").write_text("app\n")
        git(self.repo, "add", "README.md"); git(self.repo, "commit", "-qm", "first")
        self.config = {"agents": {
            "A": {"enabled": True, "cwd": str(base), "cmd": ["claude", "-p", "{prompt}"]},
            "S": {"enabled": True, "cwd": str(base), "cmd": ["codex", "exec", "{prompt}"]}}}
        (self.bus / "agents.json").write_text(json.dumps(self.config))

    def tearDown(self): self.tmp.cleanup()

    def test_clean_url_drops_credentials(self):
        self.assertEqual(projects.clean_url("https://ann:secret@example.com/a/b.git"), "https://example.com/a/b.git")
        self.assertEqual(projects.clean_url("git@example.com:a/b.git"), "git@example.com:a/b.git")

    def test_add_uses_repository_top_and_default_branches(self):
        sub = self.repo / "src"; sub.mkdir()
        p = projects.add(self.bus, str(sub), self.config["agents"])
        self.assertEqual(Path(p["path"]), self.repo)
        self.assertEqual(p["branches"], {"A": "claude/main", "S": "codex/main"})
        self.assertEqual(p["allowedBranches"], ["main", "claude/main", "codex/main"])
        self.assertEqual(p["layout"], "worktrees")
        again = projects.add(self.bus, str(self.repo), self.config["agents"])
        self.assertEqual(len(projects.load(self.bus)["projects"]), 1)
        self.assertEqual(again["id"], p["id"])

    def test_branch_outside_allowed_list_is_refused(self):
        p = projects.add(self.bus, str(self.repo), self.config["agents"])
        with self.assertRaises(ValueError):
            projects.update(self.bus, p["id"], {"branches": {"A": "feature/x", "S": "codex/main"}})
        self.assertIn("not on this project's allowed", projects.make_worktree(p, str(self.repo.parent / "x"), "feature/x"))

    def test_activate_creates_worktrees_and_writes_agents_json(self):
        p = projects.add(self.bus, str(self.repo), self.config["agents"])
        result = projects.activate(self.bus, p["id"])
        self.assertTrue(result["ok"], result)
        cfg = agent_setup.read_config(self.bus)["config"]
        self.assertEqual(Path(cfg["agents"]["A"]["cwd"]), self.repo.parent / "app-Claude")
        self.assertEqual(cfg["agents"]["S"]["branch"], "codex/main")
        self.assertEqual(cfg["project"]["id"], p["id"])
        self.assertEqual(cfg["project"]["legacy_id"], p["id"])   # the first project owns pre-project messages
        branches = {t["branch"] for t in projects.worktrees(self.repo)}
        self.assertTrue({"main", "claude/main", "codex/main"} <= branches)
        self.assertEqual(projects.recent(self.bus)["active"], p["id"])
        # Activating again reuses the worktrees instead of failing.
        self.assertTrue(projects.activate(self.bus, p["id"])["ok"])
        self.assertEqual(projects.plan(p, cfg["agents"], {})["A"]["action"], "reuse")

    def test_activate_refuses_while_an_agent_works(self):
        p = projects.add(self.bus, str(self.repo), self.config["agents"])
        result = projects.activate(self.bus, p["id"], busy=lambda x: x == "S")
        self.assertFalse(result["ok"]); self.assertEqual(result["busy"], ["S"])
        self.assertNotIn("project", agent_setup.read_config(self.bus)["config"])

    def test_switch_holds_every_session_lock_and_rechecks_inside(self):
        p = projects.add(self.bus, str(self.repo), self.config["agents"])
        held, calls = [], []
        import contextlib
        @contextlib.contextmanager
        def lock(letter):
            held.append(letter); yield; held.remove(letter)
        def busy(letter):
            calls.append((letter, list(held)))
            return len(calls) > 2 and letter == "S"   # S reserves a run while the worktrees are being made
        result = projects.activate(self.bus, p["id"], busy=busy, lock=lock)
        self.assertFalse(result["ok"]); self.assertTrue(result["retry"])
        self.assertEqual(calls[-1], ("S", ["A", "S"]))   # the second check ran with every lock held
        self.assertNotIn("project", agent_setup.read_config(self.bus)["config"])

    def test_shared_layout_and_forget_keeps_files(self):
        p = projects.add(self.bus, str(self.repo), self.config["agents"])
        projects.update(self.bus, p["id"], {"layout": "shared"})
        self.assertTrue(projects.activate(self.bus, p["id"])["ok"])
        cfg = agent_setup.read_config(self.bus)["config"]
        self.assertEqual(Path(cfg["agents"]["A"]["cwd"]), self.repo)
        self.assertNotIn("branch", cfg["agents"]["A"])
        projects.forget(self.bus, p["id"])
        self.assertEqual(projects.recent(self.bus)["projects"], [])
        self.assertTrue(self.repo.is_dir())

    def test_missing_folder_is_flagged(self):
        p = projects.add(self.bus, str(self.repo), self.config["agents"])
        data = projects.load(self.bus); data["projects"][0]["path"] = str(self.repo) + "-gone"; projects.save(self.bus, data)
        self.assertFalse(projects.recent(self.bus)["projects"][0]["found"])
        self.assertFalse(projects.activate(self.bus, p["id"])["ok"])


if __name__ == "__main__":
    unittest.main()
