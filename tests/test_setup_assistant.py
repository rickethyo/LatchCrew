import shutil, sys, tempfile, time, unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import agent_tools
import setup_assistant as helper
from setup_bridge import SetupBridge

DANGEROUS = ("--dangerously-skip-permissions", "--dangerously-bypass-approvals-and-sandbox", "--yolo", "--full-auto",
             "bypassPermissions", "acceptEdits", "workspace-write", "accept-edits", "--allow-all-tools")


def wait(assistant, seconds=20):
    end = time.time() + seconds
    while assistant.status()["phase"] == "running" and time.time() < end: time.sleep(0.05)
    return assistant.status()


class CommandTests(unittest.TestCase):
    def test_every_helper_runs_look_only_and_outside_a_git_folder(self):
        for key in helper.PROVIDERS:
            with self.subTest(key=key):
                cmd = helper.PROVIDERS[key]("PROMPT", Path("out.txt"))
                self.assertIn("PROMPT", cmd)
                self.assertFalse([a for a in cmd if any(d in a for d in DANGEROUS)])
        codex = helper.PROVIDERS["codex"]("P", Path("out.txt"))
        self.assertEqual(codex[:2], ["codex", "exec"])
        self.assertIn("--skip-git-repo-check", codex)
        self.assertEqual(codex[codex.index("--sandbox") + 1], "read-only")
        claude = helper.PROVIDERS["claude"]("P", Path("out.txt"))
        self.assertEqual(claude[claude.index("--permission-mode") + 1], "dontAsk")
        rules = claude[claude.index("--allowedTools") + 1:]
        self.assertIn("Bash(where:*)", rules)
        self.assertFalse([r for r in rules if r.startswith(("Edit", "Write", "Bash(winget install", "Bash(rm"))])
        agy = helper.PROVIDERS["agy"]("P", Path("out.txt"))
        self.assertEqual(agy[agy.index("--mode") + 1], "plan")

    def test_only_installed_programs_setup_knows_are_offered(self):
        with mock.patch.object(agent_tools, "installed", side_effect=lambda k: k == "codex"):
            rows = {r["key"]: r for r in helper.choices()}
        self.assertTrue(rows["codex"]["ready"])
        self.assertFalse(rows["claude"]["ready"])
        self.assertNotIn("python", rows)
        for key in rows: self.assertIn(key, agent_tools.TOOLS)

    def test_answer_actions_are_limited_to_setup_buttons(self):
        text, actions = helper.parse_answer("Python is missing.\nACTION: install python\nACTION: install evil\n"
                                            "ACTION: sign-in git\nACTION: sign-in codex\nACTION: check\nACTION: check")
        self.assertEqual(text, "Python is missing.")
        self.assertEqual([(a["kind"], a["key"]) for a in actions], [("install", "python"), ("sign-in", "codex"), ("check", "")])

    def test_context_carries_question_screen_history_and_no_dangerous_rules(self):
        facts = {"os": "Windows-11", "latchcrew": "9", "tools": ["- python: not found"], "versions": {"git --version": "git 2"},
                 "path": [r"C:\Tools"], "wingetLog": "0x8A150011"}
        text = helper.context_text("Why no Python?", facts, {"Programs on this PC": "Python  Not installed"},
                                   [{"question": "hi", "answer": "hello"}])
        for words in ("Why no Python?", "Not installed", "hello", "0x8A150011", r"C:\Tools", "look-only", "ACTION: install"):
            self.assertIn(words, text)


class RunTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="lc-helper-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.assistant = helper.Assistant(self.tmp)
        patches = [mock.patch.object(agent_tools, "installed", return_value=True),
                   mock.patch.object(helper, "gather", return_value={"os": "x", "latchcrew": "9", "tools": [], "versions": {}, "path": []})]
        for p in patches: p.start(); self.addCleanup(p.stop)

    def fake(self, script):
        """Stand in for an agent program: a Python one-liner run in the helper's folder."""
        return mock.patch.dict(helper.PROVIDERS, {"claude": lambda prompt, out: [sys.executable, "-c", script]})

    def test_answer_comes_back_with_buttons_and_context_file_is_written(self):
        script = ("import pathlib; t = pathlib.Path('SETUP-HELP.md').read_text(); "
                  "print('Saw question' if 'Is git ok?' in t else 'no'); print('ACTION: install git')")
        with self.fake(script):
            self.assertTrue(self.assistant.ask("claude", "Is git ok?", {"Validation": "fine"})["ok"])
            self.assertFalse(self.assistant.ask("claude", "again")["ok"])   # one at a time
            state = wait(self.assistant)
        self.assertEqual(state["phase"], "done", state)
        self.assertEqual(state["answer"], "Saw question")
        self.assertEqual(state["actions"][0]["key"], "git")
        self.assertTrue((self.tmp / "setup-assistant" / "SETUP-HELP.md").is_file())

    def test_follow_up_sees_the_earlier_turn_and_switching_helper_forgets_it(self):
        with self.fake("print('first answer')"):
            self.assistant.ask("claude", "one"); wait(self.assistant)
        with self.fake("import pathlib; print('remembers' if 'first answer' in pathlib.Path('SETUP-HELP.md').read_text() else 'forgot')"):
            self.assistant.ask("claude", "two"); self.assertEqual(wait(self.assistant)["answer"], "remembers")
        with mock.patch.dict(helper.PROVIDERS, {"codex": lambda prompt, out: [sys.executable, "-c",
                "import pathlib; print('remembers' if 'first answer' in pathlib.Path('SETUP-HELP.md').read_text() else 'forgot')"]}):
            self.assistant.ask("codex", "three"); self.assertEqual(wait(self.assistant)["answer"], "forgot")

    def test_signed_out_program_offers_sign_in(self):
        with self.fake("import sys; print('Error: not logged in'); sys.exit(1)"):
            self.assistant.ask("claude", "help"); state = wait(self.assistant)
        self.assertEqual(state["phase"], "error")
        self.assertIn("isn't signed in", state["error"])
        self.assertEqual(state["signInKey"], "claude")

    def test_stop_ends_a_long_run(self):
        with self.fake("import time; time.sleep(30)"):
            self.assistant.ask("claude", "slow"); time.sleep(0.5)
            self.assertTrue(self.assistant.cancel()["ok"])
            state = wait(self.assistant, 5)
        self.assertEqual(state["phase"], "cancelled")

    def test_refuses_unknown_or_missing_programs(self):
        self.assertFalse(self.assistant.ask("python", "hi")["ok"])
        self.assertFalse(self.assistant.ask("claude", "  ")["ok"])
        with mock.patch.object(agent_tools, "installed", return_value=False):
            self.assertIn("Install", self.assistant.ask("claude", "hi")["message"])

    def test_bridge_uses_the_bus_state_folder_once_the_core_is_installed(self):
        (self.tmp / "bus.py").write_text("# fixture")
        bridge = SetupBridge(self.tmp)
        with self.fake("print('ok')"):
            self.assertTrue(bridge.ask_assistant("claude", "hi")["ok"]); wait(bridge._assistant())
        self.assertTrue((self.tmp / "state" / "setup-assistant" / "SETUP-HELP.md").is_file())
        self.assertEqual(bridge.assistant_status()["answer"], "ok")


if __name__ == "__main__":
    unittest.main()
