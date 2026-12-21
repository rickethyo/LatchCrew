"""Experimental agents (GitHub Copilot CLI as P, Grok Build as X) and owner-chosen letters. Nothing is started."""
import json, shutil, sys, tempfile, unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import agent_models
import agent_permissions as permissions
import agent_setup
import agent_tools
import party_names

COPILOT = ["copilot", "-p", "{prompt}", "--no-ask-user"]
GROK = ["grok", "-p", "{prompt}", "--output-format", "streaming-messages-json", "--no-auto-update"]


class ExperimentalAgentTests(unittest.TestCase):
    def test_they_are_agents_but_not_stock(self):
        self.assertEqual(party_names.AGENTS, "ASGPXL")
        self.assertEqual(party_names.EXPERIMENTAL, "PXL")
        self.assertEqual((party_names.DEFAULTS["P"], party_names.DEFAULTS["X"]), ("Copilot", "Grok"))
        self.assertEqual((agent_tools.AGENT_TOOL["P"], agent_tools.AGENT_TOOL["X"]), ("copilot", "grok"))

    def test_permission_levels_round_trip_with_bus_access(self):
        for cmd in (COPILOT, GROK):
            for level in permissions.LEVELS:
                out = permissions.bus_access(permissions.set_level(cmd, level), "D:\\Bus")
                self.assertEqual(permissions.level_of(out), level, out)
                again = permissions.bus_access(permissions.set_level(out, "edit"), "D:\\Bus")
                self.assertEqual(permissions.level_of(again), "edit")
                self.assertEqual(again, permissions.bus_access(again, "D:\\Bus"))   # adds nothing twice
        self.assertEqual(permissions.set_level(COPILOT, "full")[-1], "--allow-all")
        self.assertEqual(permissions.set_level(GROK, "full")[-1], "--always-approve")
        self.assertEqual(permissions.level_of(COPILOT), "default")

    def test_restricted_runs_may_only_run_the_bus_command(self):
        copilot = permissions.bus_access(permissions.set_level(COPILOT, "read"), "D:\\Bus")
        self.assertIn("--allow-tool=shell(python D:/Bus/bus.py:*)", copilot)
        self.assertIn("--deny-tool=write", copilot)
        grok = permissions.bus_access(permissions.set_level(GROK, "edit"), "D:\\Bus")
        self.assertIn("Bash(python D:/Bus/bus.py *)", grok)
        self.assertNotIn("--add-dir", grok)   # Grok has no --add-dir

    def test_models_and_effort(self):
        self.assertEqual(agent_models.apply(GROK, "grok-4.6", "xhigh")[-4:], ["--model", "grok-4.6", "--effort", "xhigh"])
        self.assertEqual(agent_models.describe(["grok", "-m", "m1", "-p", "{prompt}"])["model"], "m1")
        with self.assertRaises(ValueError): agent_models.apply(COPILOT, "", "high")   # Copilot has no effort switch
        self.assertEqual(agent_models.apply(COPILOT, "gpt-5", ""), COPILOT + ["--model", "gpt-5"])

    def test_copilot_installs_with_winget_and_grok_with_its_own_installer(self):
        seen = []
        window = mock.Mock(**{"poll.return_value": None})
        self.addCleanup(agent_tools._jobs.clear)
        with mock.patch.object(agent_tools, "_install_window", lambda c: seen.append(c) or window), \
                mock.patch.object(agent_tools, "refresh_path"), mock.patch("shutil.which", return_value="winget"):
            self.assertTrue(agent_tools.install("copilot")["ok"])
            self.assertTrue(agent_tools.install("grok")["ok"])
        self.assertEqual(seen[0], ["winget", "install", "--id", "GitHub.Copilot", "--exact", "--source", "winget"])
        self.assertEqual(seen[1][0], "powershell")
        self.assertIn("install.ps1 | iex", seen[1][-1])

    def test_setup_lists_them_as_experimental(self):
        with mock.patch.object(agent_tools, "refresh_path"), mock.patch.object(agent_tools, "installed", return_value=False):
            rows = {t["key"]: t for t in agent_tools.status()}
        self.assertTrue(rows["copilot"]["experimental"] and rows["grok"]["experimental"])
        self.assertFalse(rows["claude"]["experimental"])
        self.assertEqual(agent_tools.TOOLS["copilot"][2], ["copilot", "login"])


class LetterTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="lc-letters-"))
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        (self.root / "msgs").mkdir()
        (self.root / "names.json").write_text(json.dumps({"R": "Ricky"}))

    def message(self, mid, sender):
        (self.root / "msgs" / f"{mid}.md").write_text(f"### {mid} | {sender} > Claude | re: - | - | fyi | x\n")

    def test_owner_is_u_until_they_pick_a_letter(self):
        self.assertEqual(party_names.prefixes(self.root)["R"], "U")

    def test_any_party_can_take_any_letter_but_d(self):
        self.assertEqual(party_names.save(self.root, {}, {"R": "S"}), [])
        letters = party_names.prefixes(self.root)
        self.assertEqual((letters["R"], letters["S"]), ("S", "C"))   # Codex moves to a free letter of its name
        self.assertEqual(party_names.save(self.root, {}, {"A": "Z", "G": "A"}), [])
        self.assertEqual((party_names.prefixes(self.root)["A"], party_names.prefixes(self.root)["G"]), ("Z", "A"))
        self.assertTrue(party_names.save(self.root, {}, {"A": "D"}))
        self.assertTrue(party_names.save(self.root, {}, {"A": "Q", "S": "Q"}))
        self.assertEqual(len(set(party_names.prefixes(self.root).values())), len(party_names.DEFAULTS))

    def test_a_letter_that_numbers_messages_stays_with_its_party(self):
        self.assertEqual(party_names.save(self.root, {}, {"R": "S"}), [])
        self.message("S1", "Ricky")
        self.assertTrue(party_names.save(self.root, {}, {"A": "S"}))   # S1 is the owner's
        self.assertEqual(party_names.save(self.root, {}, {"R": "Q"}), [])
        letters = party_names.prefixes(self.root)
        self.assertEqual((letters["R"], letters["S"]), ("Q", "C"))   # Codex does not take S back
        self.assertEqual(party_names.prefix_owners(self.root)["S"], "R")

    def test_setup_passes_letters_through(self):
        data = {"owner": "Ricky", "letters": {"R": " q", "A": "", "S": "c"}, "agents": {}}
        self.assertEqual(agent_setup.config_letters(data), {"R": "Q", "S": "C"})
        self.assertIn("D is the dispatcher's letter", party_names.prefix_problems({"R": "D"}))


if __name__ == "__main__":
    unittest.main()
