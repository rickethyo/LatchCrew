"""The suite must not depend on the environment of whoever runs it (see hermetic.py)."""
import os
from pathlib import Path
import subprocess
import sys
import unittest

try: import hermetic                   # python -m unittest discover -s tests
except ImportError: from tests import hermetic  # python -m unittest tests.test_environment

ROOT = Path(__file__).resolve().parents[1]


class ScrubTests(unittest.TestCase):
    def test_removes_agent_dispatch_and_git_config_variables(self):
        env = {"LATCHCREW_AGENT": "A", "AGENTBUS_AGENT": "A", "latchcrew_run_id": "x", "LATCHCREW_DISPATCH_IDS": "R1",
               "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "a.b", "GIT_CONFIG_VALUE_0": "", "GIT_DIR": ".git",
               "PATH": "/bin", "GIT_PAGER": "cat", "HOME": "/home/ann"}
        removed = hermetic.scrub(env)
        self.assertEqual(env, {"PATH": "/bin", "GIT_PAGER": "cat", "HOME": "/home/ann"})
        self.assertEqual(len(removed), 8)

    def test_nothing_to_remove_is_a_no_op(self):
        env = {"PATH": "/bin"}
        self.assertEqual(hermetic.scrub(env), [])
        self.assertEqual(env, {"PATH": "/bin"})

    def test_importing_the_module_cleans_the_real_environment(self):
        code = ("import os, sys; sys.path.insert(0, sys.argv[1]); import hermetic; "
                "print(sorted(k for k in os.environ if k.startswith(('LATCHCREW_', 'AGENTBUS_', 'GIT_CONFIG_'))))")
        env = {**os.environ, "LATCHCREW_AGENT": "A", "AGENTBUS_SESSION": "cli", "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_VALUE_0": ""}
        out = subprocess.run([sys.executable, "-I", "-c", code, str(Path(__file__).parent)], env=env,
                             capture_output=True, text=True, check=True)
        self.assertEqual(out.stdout.strip(), "[]")


if __name__ == "__main__":
    unittest.main()
