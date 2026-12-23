"""Branch maintenance must never overwrite divergent or concurrently updated work."""
import importlib.util
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("sync", ROOT / "tools" / "sync_agent_branches.py")
sync = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sync)


class MaintenanceTests(unittest.TestCase):
    def run_sync(self, statuses, update_error=None, missing=()):
        writes = []

        def request(path, method="GET", payload=None):
            if method == "PATCH":
                writes.append((path, payload))
                if update_error:
                    raise RuntimeError(update_error)
                return {}
            if path.endswith("heads/main"):
                return {"object": {"sha": "main-sha"}}
            if "/compare/" in path:
                return {"status": statuses[path.split("/compare/")[1].split("...")[0]]}
            branch = path.split("heads/")[1]
            if branch in missing:
                raise RuntimeError("HTTP 404: Not Found")
            return {"object": {"sha": branch}}

        return sync.synchronize("owner/repo", request), writes

    def test_allowlist_is_exactly_the_permanent_agent_branches(self):
        self.assertEqual(set(sync.BRANCHES), {"claude/main", "codex/main", "gemini/main",
                                              "copilot/main", "grok/main", "local/main"})

    def test_only_ancestor_is_updated_without_force(self):
        statuses = dict.fromkeys(sync.BRANCHES, "diverged")
        statuses["codex/main"] = "ahead"
        (_, rows), writes = self.run_sync(statuses)
        self.assertEqual(writes, [("repos/owner/repo/git/refs/heads/codex/main",
                                   {"sha": "main-sha", "force": False})])
        self.assertTrue(all("Diverged" in m for b, m in rows if b != "codex/main"))
        (_, rows), writes = self.run_sync(dict.fromkeys(sync.BRANCHES, "behind"))
        self.assertEqual(writes, [])
        self.assertTrue(all("preserved" in message for _, message in rows))

    def test_other_branches_stay_excluded_even_when_they_could_fast_forward(self):
        excluded = ("main", "codex/other", "feature/x", "legacy/gen1")
        statuses = dict.fromkeys((*sync.BRANCHES, *excluded), "ahead")
        (_, rows), writes = self.run_sync(statuses)
        allowed = set(sync.BRANCHES)
        self.assertEqual({branch for branch, _ in rows}, allowed)
        self.assertEqual({path for path, _ in writes},
                         {f"repos/owner/repo/git/refs/heads/{b}" for b in allowed})

    def test_identical_is_left_alone(self):
        self.assertEqual(self.run_sync(dict.fromkeys(sync.BRANCHES, "identical"))[1], [])

    def test_missing_branch_is_reported_and_never_recreated(self):
        statuses = dict.fromkeys(sync.BRANCHES, "ahead")
        (_, rows), writes = self.run_sync(statuses, missing=("local/main",))
        self.assertIn("Missing", dict(rows)["local/main"])
        self.assertNotIn("local/main", " ".join(path for path, _ in writes))
        self.assertEqual(len(writes), len(sync.BRANCHES) - 1)

    def test_concurrent_update_is_not_retried_or_forced(self):
        (_, rows), writes = self.run_sync(dict.fromkeys(sync.BRANCHES, "ahead"),
                                          update_error="HTTP 422: not a fast forward")
        self.assertEqual(len(writes), len(sync.BRANCHES))
        self.assertTrue(all(not payload["force"] for _, payload in writes))
        self.assertTrue(all("refused" in message for _, message in rows))

    def test_api_failure_fails_instead_of_claiming_success(self):
        with self.assertRaisesRegex(RuntimeError, "HTTP 403"):
            self.run_sync(dict.fromkeys(sync.BRANCHES, "ahead"),
                          update_error="HTTP 403: Forbidden")
        with self.assertRaisesRegex(RuntimeError, "HTTP 500"):
            def broken(path, method="GET", payload=None):
                raise RuntimeError("HTTP 500: boom")
            sync.synchronize("owner/repo", broken)

    def test_unknown_comparison_status_fails(self):
        with self.assertRaisesRegex(RuntimeError, "Unexpected"):
            self.run_sync(dict.fromkeys(sync.BRANCHES, "weird"))

    def test_workflow_is_serialized_and_runner_has_tools(self):
        text = (ROOT / ".github/workflows/agent-branches.yml").read_text()
        self.assertIn("cancel-in-progress: false", text)
        self.assertIn("group: agent-branch-maintenance", text)
        self.assertIn("runs-on: ubuntu-latest", text)
        self.assertNotIn("--force", text)


if __name__ == "__main__":
    unittest.main()
