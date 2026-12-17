import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import github_access
from setup_bridge import SetupBridge


class GitHubAccessTests(unittest.TestCase):
    @patch("github_access.agent_tools.refresh_path")
    @patch("github_access.agent_tools.executable", return_value="gh")
    @patch("github_access.subprocess.run")
    def test_reports_repo_permission_with_a_read_only_request(self, run, executable, refresh):
        run.return_value.returncode = 0
        run.return_value.stdout = json.dumps({"permissions": {"push": True}, "archived": False})
        result = github_access.check("https://github.com/example/sample.git")
        self.assertTrue(result["readable"])
        self.assertTrue(result["writable"])
        self.assertEqual(run.call_args.args[0], ["gh", "api", "--hostname", "github.com", "repos/example/sample"])
        self.assertEqual(run.call_args.kwargs["env"]["GH_PROMPT_DISABLED"], "1")

    @patch("github_access._api")
    def test_failure_does_not_report_access(self, api):
        api.return_value = None, "GitHub denied access."
        self.assertFalse(github_access.check("example/sample")["readable"])
        api.assert_called_once_with("repos/example/sample")
        api.reset_mock()
        self.assertFalse(github_access.check("https://example.org/owner/repo")["ok"])
        api.assert_not_called()

    @patch("github_access._api", return_value=({"private": True}, ""))
    def test_permission_is_unknown_when_github_omits_it(self, api):
        result = github_access.check("example/sample")
        self.assertTrue(result["readable"])
        self.assertIsNone(result["writable"])

    def test_switching_to_local_only_clears_the_previous_connector(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            config = {"agents": {}, "github": {"method": "connector", "repo": "example/sample"}}
            (path / "agents.json").write_text(json.dumps(config))
            bridge = SetupBridge(path)
            bridge.inspect_bus_dir(tmp)
            merged = bridge._merge(tmp, {"agents": {}})
            self.assertNotIn("github", merged)
