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
        branches = {t["branch"] for t in projects.worktrees(self.repo)}
        self.assertTrue({"main", "claude/main", "codex/main"} <= branches)
        self.assertEqual(projects.recent(self.bus)["active"], p["id"])
        # Activating again reuses the worktrees instead of failing.
        self.assertTrue(projects.activate(self.bus, p["id"])["ok"])
        self.assertEqual(projects.plan(p, cfg["agents"], {})["A"]["action"], "reuse")

    def test_switch_creates_branch_and_worktree_for_agent_without_one(self):
        p = projects.add(self.bus, str(self.repo), self.config["agents"])
        self.config["agents"]["P"] = {"enabled": True, "cwd": str(self.repo.parent), "cmd": ["copilot", "-p", "{prompt}"]}
        (self.bus / "agents.json").write_text(json.dumps(self.config))
        self.assertEqual(projects.plan(p, self.config["agents"], {})["P"]["action"], "create")
        self.assertTrue(projects.activate(self.bus, p["id"])["ok"])
        self.assertIn("copilot/main", {t["branch"] for t in projects.worktrees(self.repo)})
        saved = projects.load(self.bus)["projects"][0]
        self.assertEqual(saved["branches"]["P"], "copilot/main")
        self.assertIn("copilot/main", saved["allowedBranches"])

    def test_activate_refuses_while_an_agent_works(self):
        p = projects.add(self.bus, str(self.repo), self.config["agents"])
        result = projects.activate(self.bus, p["id"], busy=lambda x: "session" if x == "S" else None)
        self.assertFalse(result["ok"]); self.assertEqual(result["busy"], ["S"])
        self.assertIn("has an active session", result["message"])
        self.assertNotIn("project", agent_setup.read_config(self.bus)["config"])

    def test_activate_describes_recent_activity_separately_from_an_active_session(self):
        p = projects.add(self.bus, str(self.repo), self.config["agents"])
        result = projects.activate(self.bus, p["id"], busy=lambda x: "recent" if x == "A" else None)
        self.assertEqual(result["busy"], ["A"])
        self.assertTrue(result["retry"])
        self.assertIn("recently used the bus", result["message"])
        self.assertTrue(projects.activate(self.bus, p["id"])["ok"])

    def test_switch_holds_every_session_lock_and_rechecks_inside(self):
        p = projects.add(self.bus, str(self.repo), self.config["agents"])
        held, calls = [], []
        import contextlib
        @contextlib.contextmanager
        def lock(letter):
            held.append(letter); yield; held.remove(letter)
        def busy(letter):
            calls.append((letter, list(held)))
            return "session" if len(calls) > 2 and letter == "S" else None
        result = projects.activate(self.bus, p["id"], busy=busy, lock=lock)
        self.assertFalse(result["ok"]); self.assertTrue(result["retry"])
        self.assertEqual(calls[-1], ("S", ["A", "S"]))   # the second check ran with every lock held
        self.assertNotIn("project", agent_setup.read_config(self.bus)["config"])

    def test_two_agents_cannot_share_a_branch_or_folder(self):
        p = projects.add(self.bus, str(self.repo), self.config["agents"])
        with self.assertRaises(ValueError):
            projects.update(self.bus, p["id"], {"branches": {"A": "main", "S": "main"}})
        data = projects.load(self.bus); data["projects"][0]["branches"] = {"A": "main", "S": "main"}; projects.save(self.bus, data)
        result = projects.activate(self.bus, p["id"])
        self.assertFalse(result["ok"])
        self.assertNotIn("project", agent_setup.read_config(self.bus)["config"])

    @unittest.skipIf(sys.platform == "win32", "symlinks need extra rights on Windows; realpath also resolves junctions")
    def test_linked_folder_counts_as_the_same_folder(self):
        p = projects.add(self.bus, str(self.repo), self.config["agents"])
        self.assertTrue(projects.activate(self.bus, p["id"])["ok"])
        link = self.repo.parent / "link-to-claude"
        link.symlink_to(self.repo.parent / "app-Claude", target_is_directory=True)
        projects.update(self.bus, p["id"], {"folders": {"S": str(link)}})
        result = projects.activate(self.bus, p["id"])
        self.assertFalse(result["ok"])
        self.assertIn("share one folder", " ".join(result["problems"]))

    def test_new_agent_branch_does_not_track_main(self):
        remote = self.repo.parent / "remote.git"
        git(self.repo.parent, "clone", "-q", "--bare", str(self.repo), str(remote))
        git(self.repo, "remote", "add", "origin", str(remote)); git(self.repo, "fetch", "-q", "origin")
        git(self.repo, "remote", "set-head", "origin", "main")
        p = projects.add(self.bus, str(self.repo), self.config["agents"])
        self.assertTrue(projects.activate(self.bus, p["id"])["ok"])
        ok, upstream = projects._git(self.repo, "config", "--get", "branch.claude/main.merge")
        self.assertFalse(ok, upstream)   # no upstream at all, so nothing points a push at main

    def test_edit_roots_stay_unless_project_sets_them(self):
        cfg = json.loads((self.bus / "agents.json").read_text())
        cfg["agents"]["A"]["edit_roots"] = [str(self.bus)]
        (self.bus / "agents.json").write_text(json.dumps(cfg))
        p = projects.add(self.bus, str(self.repo), self.config["agents"])
        self.assertTrue(projects.activate(self.bus, p["id"])["ok"])
        self.assertEqual(agent_setup.read_config(self.bus)["config"]["agents"]["A"]["edit_roots"], [str(self.bus)])
        projects.update(self.bus, p["id"], {"editRoots": {"A": [str(self.repo)]}})
        self.assertTrue(projects.activate(self.bus, p["id"])["ok"])
        self.assertEqual(agent_setup.read_config(self.bus)["config"]["agents"]["A"]["edit_roots"], [str(self.repo)])

    def test_active_project_cannot_be_forgotten(self):
        p = projects.add(self.bus, str(self.repo), self.config["agents"])
        self.assertTrue(projects.activate(self.bus, p["id"])["ok"])
        with self.assertRaises(ValueError): projects.forget(self.bus, p["id"])

    def test_relocate_keeps_entry_and_settings(self):
        p = projects.add(self.bus, str(self.repo), self.config["agents"])
        projects.update(self.bus, p["id"], {"pinned": True})
        moved = self.repo.parent / "moved"
        self.repo.rename(moved)
        q = projects.relocate(self.bus, p["id"], str(moved))
        self.assertEqual((q["id"], q["pinned"], Path(q["path"])), (p["id"], True, moved))
        self.assertEqual(len(projects.load(self.bus)["projects"]), 1)

    def test_shared_layout_and_forget_keeps_files(self):
        p = projects.add(self.bus, str(self.repo), self.config["agents"])
        projects.update(self.bus, p["id"], {"layout": "shared"})
        self.assertTrue(projects.activate(self.bus, p["id"])["ok"])
        cfg = agent_setup.read_config(self.bus)["config"]
        self.assertEqual(Path(cfg["agents"]["A"]["cwd"]), self.repo)
        self.assertNotIn("branch", cfg["agents"]["A"])
        other = self.repo.parent / "other"; other.mkdir(); git(other, "init", "-q", "-b", "main")
        q = projects.add(self.bus, str(other), self.config["agents"])
        self.assertIn("no commits yet", projects.activate(self.bus, q["id"])["problems"][0])
        projects.update(self.bus, q["id"], {"layout": "shared"})
        r = projects.activate(self.bus, q["id"]); self.assertTrue(r["ok"], r)
        projects.forget(self.bus, p["id"])
        self.assertEqual([x["id"] for x in projects.recent(self.bus)["projects"]], [q["id"]])
        self.assertTrue(self.repo.is_dir())

    def test_missing_folder_is_flagged(self):
        p = projects.add(self.bus, str(self.repo), self.config["agents"])
        data = projects.load(self.bus); data["projects"][0]["path"] = str(self.repo) + "-gone"; projects.save(self.bus, data)
        self.assertFalse(projects.recent(self.bus)["projects"][0]["found"])
        self.assertFalse(projects.activate(self.bus, p["id"])["ok"])


if __name__ == "__main__":
    unittest.main()
