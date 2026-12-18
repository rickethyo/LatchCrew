import json, re, shutil, subprocess, sys, tempfile, unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import agent_permissions as permissions
import agent_setup
import agent_tools


class ToolTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="lc-tools-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def test_install_runs_winget_in_a_window_and_accepts_nothing_for_the_owner(self):
        seen = []
        window = mock.Mock(**{"poll.return_value": None})
        self.addCleanup(agent_tools._jobs.clear)
        with mock.patch.object(agent_tools, "_install_window", lambda c: seen.append(c) or window), \
                mock.patch("shutil.which", return_value="winget"):
            self.assertTrue(agent_tools.install("codex")["ok"])
            self.assertIn("still installing", agent_tools.install("codex")["message"])   # no second window
            self.assertFalse(agent_tools.install("anything else")["ok"])
        self.assertEqual(seen, [["winget", "install", "--id", "OpenAI.Codex", "--exact", "--source", "winget"]])

    def test_github_cli_installs_with_winget_and_signs_in_with_gh(self):
        seen = []
        self.addCleanup(agent_tools._jobs.clear)
        with mock.patch.object(agent_tools, "_install_window", lambda c: seen.append(c) or mock.Mock()), \
                mock.patch("shutil.which", return_value="winget"):
            self.assertTrue(agent_tools.install("gh")["ok"])
        self.assertEqual(seen, [["winget", "install", "--id", "GitHub.cli", "--exact", "--source", "winget"]])
        self.assertEqual(agent_tools.TOOLS["gh"][2], ["gh", "auth", "login"])
        with mock.patch.object(agent_tools, "installed", return_value=True), \
                mock.patch.object(agent_tools, "_in_window", seen.append):
            self.assertTrue(agent_tools.sign_in("gh")["ok"])
        self.assertEqual(seen[-1], ["gh", "auth", "login"])

    def test_programs_split_into_required_and_optional(self):
        def groups(have):
            with mock.patch.object(agent_tools, "installed", side_effect=lambda key: key in have):
                return {t["key"]: t["group"] for t in agent_tools.status()}
        fresh = groups(set())
        self.assertEqual({k for k, g in fresh.items() if g == "required"}, {"python", "git", "gh", "claude", "codex", "agy"})
        self.assertEqual({k for k, g in fresh.items() if g == "optional"}, set(agent_tools.EXPERIMENTAL))
        one = groups({"codex"})
        self.assertEqual({k for k, g in one.items() if g == "required"}, {"python", "git", "gh", "codex"})
        self.assertEqual(groups({"codex", "copilot"})["copilot"], "optional")   # experimental stays optional
        self.assertEqual(groups({"copilot"})["claude"], "required")   # an experimental agent doesn't count

    def test_sign_in_state_uses_each_programs_own_status_check(self):
        agent_tools._signed_in.clear(); self.addCleanup(agent_tools._signed_in.clear)
        runs = []
        def run(argv, **kwargs):
            runs.append(argv[1:])
            return mock.Mock(returncode=0 if argv[1:] == ["login", "status"] else 1)
        home = self.tmp / "home"
        (home / ".claude").mkdir(parents=True); (home / ".claude" / ".credentials.json").write_text("{}")
        with mock.patch.object(agent_tools, "executable", side_effect=lambda key: key), \
                mock.patch.object(agent_tools.subprocess, "run", side_effect=run), \
                mock.patch.object(agent_tools, "_windows_credential", return_value=False), \
                mock.patch.object(Path, "home", return_value=home), mock.patch.dict("os.environ", {}, clear=True):
            states = agent_tools.signed_in(["codex", "agy", "gh", "claude", "grok", "copilot"])
        self.assertEqual(states, {"codex": True, "agy": False, "gh": False, "claude": True, "grok": False, "copilot": None})
        self.assertIn(["login", "--status"], runs); self.assertIn(["auth", "status"], runs)
        with mock.patch.object(agent_tools, "_check_signed_in", return_value=False) as check:
            self.assertTrue(agent_tools.signed_in(["codex"])["codex"])   # kept for a minute
            self.assertFalse(agent_tools.signed_in(["codex"], force=True)["codex"])   # Check again asks now
        check.assert_called_once_with("codex")

    def test_closing_the_sign_in_window_rechecks_and_shows_signed_in(self):
        self.addCleanup(agent_tools._signed_in.clear); self.addCleanup(agent_tools._sign_ins.clear)
        window = mock.Mock(**{"poll.return_value": None})
        agent_tools._signed_in["codex"] = (agent_tools.time.monotonic(), False)
        with mock.patch.object(agent_tools, "installed", return_value=True), \
                mock.patch.object(agent_tools, "_in_window", return_value=window), \
                mock.patch.object(agent_tools, "_check_signed_in", side_effect=lambda key: key == "codex"):
            self.assertTrue(agent_tools.sign_in("codex")["ok"])
            self.assertIn("still open", agent_tools.sign_in("codex")["message"])   # no second window
            row = next(t for t in agent_tools.status() if t["key"] == "codex")
            self.assertTrue(row["signingIn"]); self.assertIsNone(row["signedIn"])
            window.poll.return_value = 0
            row = next(t for t in agent_tools.status() if t["key"] == "codex")
        self.assertFalse(row["signingIn"]); self.assertTrue(row["signedIn"])

    def test_setup_reports_how_an_install_ended(self):
        self.addCleanup(agent_tools._jobs.clear)
        for code, found, ok, words in ((None, False, None, None), (0, True, True, "is installed"),
                                       (0, False, False, "can't find"), (0x8A150011, False, False, "0x8A150011")):
            agent_tools._jobs["codex"] = {"process": mock.Mock(**{"poll.return_value": code})}
            with mock.patch.object(agent_tools, "installed", return_value=found):
                row = next(t for t in agent_tools.status() if t["key"] == "codex")
            self.assertEqual(row["installing"], code is None)
            if ok is None: self.assertIsNone(row["notice"]); continue
            self.assertEqual(row["notice"]["ok"], ok); self.assertIn(words, row["notice"]["message"])
            self.assertNotIn("codex", agent_tools._jobs)   # reported once

    def test_new_path_entries_go_ahead_of_the_store_placeholder(self):
        store = r"C:\Users\Ann\AppData\Local\Microsoft\WindowsApps"
        with mock.patch.dict("os.environ", {"PATH": rf"C:\Windows\system32;{store};C:\Tools"}):
            agent_tools._insert([r"C:\Users\Ann\AppData\Local\Programs\Python\Python312", "C:\\Windows\\System32\\",
                                 r"C:\Users\Ann\AppData\Local\Microsoft\WinGet\Links"])
            self.assertEqual(agent_tools.os.environ["PATH"].split(";"), [
                r"C:\Windows\system32", r"C:\Users\Ann\AppData\Local\Programs\Python\Python312",
                r"C:\Users\Ann\AppData\Local\Microsoft\WinGet\Links", store, r"C:\Tools"])
        with mock.patch.dict("os.environ", {"PATH": r"C:\Windows"}):
            agent_tools._insert([r"C:\Git\cmd"])
            self.assertEqual(agent_tools.os.environ["PATH"], r"C:\Windows;C:\Git\cmd")

    def test_the_store_python_placeholder_does_not_count(self):
        placeholder = r"C:\Users\Ann\AppData\Local\Microsoft\WindowsApps\python.exe"
        with mock.patch("shutil.which", return_value=placeholder), mock.patch.object(Path, "stat", side_effect=OSError):
            self.assertFalse(agent_tools.installed("python"))
            self.assertTrue(agent_tools.installed("codex"))
        with mock.patch("shutil.which", return_value=str(self.tmp / "python.exe")):
            self.assertTrue(agent_tools.installed("python"))

    def test_codex_without_winget_alias_is_detected_and_launchable(self):
        package = self.tmp / "Microsoft" / "WinGet" / "Packages" / "OpenAI.Codex_test"
        package.mkdir(parents=True)
        binary = package / "codex-x86_64-pc-windows-msvc.exe"
        binary.write_bytes(b"fixture")
        with mock.patch.dict("os.environ", {"LOCALAPPDATA": str(self.tmp), "PATH": ""}), \
                mock.patch.object(agent_tools.sys, "platform", "win32"), \
                mock.patch.object(agent_tools.platform, "machine", return_value="AMD64"), \
                mock.patch("shutil.which", return_value=None), \
                mock.patch.object(agent_tools, "_in_window") as launch:
            self.assertTrue(agent_tools.installed("codex"))
            self.assertTrue(agent_tools.sign_in("codex")["ok"])
            launch.assert_called_once_with([str(binary.resolve()), "login"])
            original = {"agents": {"S": {"cmd": ["codex", "exec", "{prompt}"]}}}
            resolved = agent_setup.resolve_commands(original)
            self.assertEqual(resolved["agents"]["S"]["cmd"], [str(binary.resolve()), "exec", "{prompt}"])
            self.assertEqual(original["agents"]["S"]["cmd"][0], "codex")
            self.assertEqual(permissions.provider(resolved["agents"]["S"]["cmd"]), "codex")
            self.assertEqual(permissions.level_of(permissions.set_level(resolved["agents"]["S"]["cmd"], "edit")), "edit")
        binary.unlink()
        with mock.patch.dict("os.environ", {"LOCALAPPDATA": str(self.tmp), "PATH": ""}), \
                mock.patch("shutil.which", return_value=None):
            self.assertFalse(agent_tools.installed("codex"))

    def test_codex_path_and_explicit_custom_commands_are_preserved(self):
        for command in (["codex", "exec", "{prompt}"], [str(self.tmp / "custom.exe"), "{prompt}"]):
            with mock.patch("shutil.which", return_value="existing"), \
                    mock.patch.object(agent_tools, "executable") as find:
                self.assertEqual(agent_tools.resolve_command(command), command)
                find.assert_not_called()

    @unittest.skipUnless(shutil.which("git"), "needs Git")
    def test_prepare_folder_creates_it_and_makes_a_repository_once(self):
        folder = self.tmp / "new" / "project"
        result = agent_tools.prepare_folder(folder, git_repo=True)
        self.assertTrue(result["ok"], result)
        self.assertTrue(agent_tools.in_git_repo(folder / "inner"))
        (folder / "keep.txt").write_text("x")
        result = agent_tools.prepare_folder(folder, git_repo=True)
        self.assertTrue(result["ok"], result)
        self.assertTrue((folder / "keep.txt").is_file())
        self.assertFalse(agent_tools.prepare_folder("relative\\path")["ok"])


class SetupRuleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="lc-rules-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def problems(self, letter, cmd):
        agent = {"enabled": True, "cwd": str(self.tmp), "cmd": cmd}
        with mock.patch("shutil.which", return_value="found"):
            return agent_setup.validate_config({"agents": {letter: agent}})

    def test_new_agent_needs_a_permission_level(self):
        self.assertIn("A: choose a permission level", self.problems("A", ["claude", "-p", "{prompt}"]))
        self.assertEqual(self.problems("A", ["claude", "-p", "{prompt}", "--permission-mode", "acceptEdits"]), [])

    def test_codex_needs_a_git_folder_unless_it_skips_the_check(self):
        sandboxed = ["codex", "exec", "--sandbox", "workspace-write", "{prompt}"]
        self.assertTrue(any("Git repository" in p for p in self.problems("S", sandboxed)))
        self.assertEqual(self.problems("S", ["codex", "exec", "--dangerously-bypass-approvals-and-sandbox", "{prompt}"]), [])
        (self.tmp / ".git").mkdir()
        self.assertEqual(self.problems("S", sandboxed), [])


class BusAccessTests(unittest.TestCase):
    BUS = r"C:\Users\Sam Lee\AppData\Local\LatchCrew\bus"

    def test_restricted_levels_reach_the_bus_and_full_is_left_alone(self):
        for cmd in (["claude", "-p", "{prompt}"], ["codex", "exec", "{prompt}"], ["agy", "-p", "{prompt}"]):
            edit = permissions.bus_access(permissions.set_level(cmd, "edit"), self.BUS)
            self.assertIn("--add-dir", edit)
            self.assertEqual(permissions.level_of(edit), "edit")
            self.assertEqual(permissions.bus_access(edit, self.BUS), edit)
            full = permissions.set_level(cmd, "full")
            self.assertEqual(permissions.bus_access(full, self.BUS), full)

    def test_gemini_rule_allows_only_the_bus_command(self):
        cmd = permissions.bus_access(permissions.set_level(["agy", "-p", "{prompt}"], "edit"), self.BUS)
        rule = json.loads(cmd[cmd.index("--settings") + 1])["permissions"]["allow"][0]
        pattern = rule[len("command(regex:"):-1]
        bus = self.BUS.replace("\\", "/") + "/bus.py"
        for good in (f'python "{bus}" whoami', f'Set-Location C:\\work; python "{bus}" check G',
                     f"python '{bus}' post G Sam --fyi 'done; ok'"):
            self.assertTrue(re.fullmatch(pattern, good), good)
        for bad in (f'python "{bus}" check G; del x', f'python "{bus}" check G && del x', f'python "{bus}" check G > y',
                    "python other.py", "Set-Location C:\\work"):
            self.assertFalse(re.fullmatch(pattern, bad), bad)


if __name__ == "__main__":
    unittest.main()


@unittest.skipUnless(shutil.which("git"), "needs Git")
class AgentWorktreeTests(unittest.TestCase):
    """An agent re-added in setup whose folder is the main checkout but whose branch has its own worktree."""
    def setUp(self):
        import setup_bridge
        self.tmp = Path(tempfile.mkdtemp(prefix="lc-worktree-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.repo = self.tmp / "app"
        git = lambda *a: subprocess.run(["git", "-C", str(self.repo), *a], check=True, capture_output=True)
        self.repo.mkdir()
        git("init", "-q", "-b", "main"); git("-c", "user.name=Ann", "-c", "user.email=ann@example.com", "commit", "-q", "--allow-empty", "-m", "first")
        git("worktree", "add", "-q", "-b", "copilot/main", str(self.tmp / "app-Copilot"))
        self.bridge = setup_bridge.SetupBridge(self.tmp)

    def test_an_agent_moves_to_the_worktree_on_its_branch(self):
        data = {"agents": {"P": {"cwd": str(self.repo), "branch": "copilot/main"},
                           "X": {"cwd": str(self.repo), "branch": "main"},
                           "S": {"cwd": str(self.repo), "branch": "grok/main", "enabled": False}}}
        moved = self.bridge._place(data)
        self.assertEqual(list(moved), ["P"])
        self.assertEqual(Path(data["agents"]["P"]["cwd"]).resolve(), (self.tmp / "app-Copilot").resolve())

    def test_make_worktree_creates_one_for_a_new_branch_and_reuses_an_existing_one(self):
        out = self.bridge.make_agent_worktree(str(self.repo), "grok/main", "Grok")
        self.assertTrue(out["ok"], out)
        self.assertEqual(Path(out["cwd"]).resolve(), (self.tmp / "app-Grok").resolve())
        current = subprocess.run(["git", "-C", out["cwd"], "branch", "--show-current"], capture_output=True, text=True).stdout.strip()
        self.assertEqual(current, "grok/main")
        again = self.bridge.make_agent_worktree(str(self.repo), "copilot/main", "Copilot")
        self.assertTrue(again["ok"])
        self.assertEqual(Path(again["cwd"]).resolve(), (self.tmp / "app-Copilot").resolve())
        self.assertFalse(self.bridge.make_agent_worktree(str(self.tmp), "grok/main")["ok"])   # not a repository

    def test_a_deleted_worktree_folder_is_ignored_and_made_again(self):
        shutil.rmtree(self.tmp / "app-Copilot")   # deleted by hand, still registered with git
        data = {"agents": {"P": {"cwd": str(self.repo), "branch": "copilot/main"}}}
        self.assertEqual(self.bridge._place(data), {})
        out = self.bridge.make_agent_worktree(str(self.repo), "copilot/main", "Copilot")
        self.assertTrue(out["ok"], out)
        self.assertTrue((self.tmp / "app-Copilot").is_dir())

    def test_include_layout_uses_project_prefix_even_from_a_linked_checkout(self):
        import projects
        root = self.tmp / "Example"
        root.mkdir()
        primary = root / "Include"
        self.repo.rename(primary)
        # Repair the existing link after moving the fixture's primary checkout.
        sibling = self.tmp / "app-Copilot"
        subprocess.run(["git", "-C", str(primary), "worktree", "repair", str(sibling)], check=True, capture_output=True)
        settings = {"path": str(primary), "layout": "worktrees", "branches": {"X": "grok/main"}}
        expected = root / "Example-Grok"
        planned = projects.plan(settings, {"X": {}}, {"X": "Grok"})
        self.assertEqual(Path(planned["X"]["cwd"]), expected)
        outcome = self.bridge.make_agent_worktree(str(sibling), "grok/main", "Grok")
        self.assertTrue(outcome["ok"], outcome)
        self.assertEqual(Path(outcome["cwd"]), expected)
