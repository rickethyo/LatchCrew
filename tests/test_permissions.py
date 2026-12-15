#!/usr/bin/env python3
"""Tests for agent_permissions.py: command lists in, command lists out. Nothing is started."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import agent_permissions as p

CLAUDE = ["claude", "-p", "{prompt}", "--verbose", "--dangerously-skip-permissions", "--add-dir", "D:\\Bus"]
CODEX = ["D:\\x\\codex-headless.cmd", "exec", "--dangerously-bypass-approvals-and-sandbox", "--add-dir", "D:\\Bus", "{prompt}"]
AGY = ["C:/y/agy-headless.cmd", "-p", "{prompt}", "--dangerously-skip-permissions"]


class PermissionTests(unittest.TestCase):
    def test_provider(self):
        self.assertEqual([p.provider(c) for c in (CLAUDE, CODEX, AGY, ["python", "x.py"], [], None)],
                         ["claude", "codex", "agy", None, None, None])

    def test_todays_commands_read_as_full_access(self):
        for cmd in (CLAUDE, CODEX, AGY):
            self.assertEqual(p.level_of(cmd), "full")

    def test_every_level_round_trips_and_keeps_other_arguments(self):
        for cmd in (CLAUDE, CODEX, AGY):
            rest = [a for a in cmd if not a.startswith("--dangerously")]
            for level in p.LEVELS:
                new = p.set_level(cmd, level)
                self.assertEqual(p.level_of(new), level)
                self.assertEqual([a for a in new if a not in p.FLAGS[p.provider(cmd)][level]], rest)
                self.assertEqual(p.set_level(new, level), new)

    def test_lowering_removes_every_bypass(self):
        cmd = ["claude", "--permission-mode=bypassPermissions", "--dangerously-skip-permissions",
               "--allow-dangerously-skip-permissions", "-p", "{prompt}"]
        self.assertEqual(p.level_of(cmd), "custom")
        self.assertEqual(p.set_level(cmd, "read"), ["claude", "-p", "{prompt}", "--permission-mode", "plan"])
        self.assertEqual(p.set_level(["codex", "exec", "-s", "danger-full-access", "--full-auto", "{prompt}"], "read"),
                         ["codex", "exec", "--sandbox", "read-only", "{prompt}"])

    def test_unknown_program_or_level_is_refused(self):
        self.assertEqual(p.level_of(["python", "agent.py"]), "custom")
        with self.assertRaises(ValueError):
            p.set_level(["python", "agent.py"], "read")
        with self.assertRaises(ValueError):
            p.set_level(CLAUDE, "everything")


if __name__ == "__main__":
    unittest.main(verbosity=2)
