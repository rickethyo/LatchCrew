import importlib.util
import sys
import tempfile
from types import SimpleNamespace
import unittest
from pathlib import Path
from unittest.mock import patch

CORE = Path(__file__).resolve().parents[1] / "core"


class LocalAgentTests(unittest.TestCase):
    def adapter(self, root="not-the-workspace"):
        spec = importlib.util.spec_from_file_location("local_agent", CORE / "local_agent.py")
        adapter = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {"bus": SimpleNamespace(ROOT=root), "align": object()}):
            spec.loader.exec_module(adapter)
        return adapter

    def test_remote_destinations_are_refused_before_network_access(self):
        adapter = self.adapter()
        with patch.object(adapter, "build_opener") as opener:
            for url in ("http://example.test/v1", "http://127.0.0.1@example.test/v1",
                        "http://127.0.0.1/v1?redirect=1"):
                with self.subTest(url=url), self.assertRaises(ValueError):
                    adapter.request(url, "example-key", "/models")
            opener.assert_not_called()

    def test_workspace_blocks_paths_outside_checkout_and_secret_files(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            adapter = self.adapter(root / "bus")
            workspace = adapter.Workspace({"cwd": str(root)}, "R1")
            for path in ("../outside.txt", "secrets/key.txt", ".git/config", "bus/agents.json"):
                with self.subTest(path=path), self.assertRaises(ValueError):
                    workspace.path(path)
            (root / "README.md").write_text("example", encoding="utf-8")
            self.assertEqual(workspace.tool("read", {"path": "README.md"}), "example")

    def test_model_uses_workspace_and_explicitly_finishes(self):
        adapter = self.adapter()
        args = SimpleNamespace(base_url=adapter.DEFAULT_URL, model="sample-model")
        def reply(content):
            return {"choices": [{"message": {"content": content}}]}
        from unittest.mock import Mock
        workspace = Mock(root=None, checks={})
        workspace.tool.return_value = "document text"
        with patch.object(adapter, "request", side_effect=[
            reply('{"action":"read","args":{"path":"README.md"}}'),
            reply('{"action":"finish","complete":true,"summary":"Reviewed it."}'),
        ]) as request:
            self.assertEqual(adapter.work_on(args, "key", SimpleNamespace(text="Review it"), [], workspace),
                             ("Reviewed it.", True))
            workspace.tool.assert_called_once_with("read", {"path": "README.md"})
            self.assertIn("document text", request.call_args.args[3]["messages"][-1]["content"])

    def test_create_and_replace_claim_files_and_preserve_line_endings(self):
        from unittest.mock import Mock
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            adapter = self.adapter(root / "bus")
            adapter.bus.NAMES = {"L": "Local"}
            adapter.bus.c_claim = Mock()
            adapter.bus.c_release = Mock()
            adapter.align = SimpleNamespace(link_problem=lambda path: None, branch_problem=lambda path, branch: None)
            workspace = adapter.Workspace({"cwd": str(root), "branch": "local/main"}, "R1")
            workspace.tool("create", {"path": "note.txt", "content": "old\r\n"})
            workspace.tool("replace", {"path": "note.txt", "old": "old", "new": "new"})
            with self.assertRaises(FileExistsError):
                workspace.tool("create", {"path": "note.txt", "content": "overwrite"})
            self.assertEqual((root / "note.txt").read_bytes(), b"new\r\n")
            adapter.bus.c_claim.assert_called_once()
            workspace.release()
            adapter.bus.c_release.assert_called_once()
