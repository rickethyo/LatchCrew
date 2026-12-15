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
        with mock.patch.object(agent_tools, "_in_window", seen.append), mock.patch("shutil.which", return_value="winget"):
            self.assertTrue(agent_tools.install("codex")["ok"])
            self.assertFalse(agent_tools.install("anything else")["ok"])
        self.assertEqual(seen, [["winget", "install", "--id", "OpenAI.Codex", "--exact", "--source", "winget"]])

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
