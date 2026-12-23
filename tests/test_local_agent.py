import contextlib
import importlib.util
import io
import json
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
        for call in request.call_args_list:
            self.assertEqual(set(call.args[3]), {"model", "messages"})
            self.assertEqual(call.kwargs, {"timeout": None})

    def test_more_than_twelve_tools_can_finish(self):
        from unittest.mock import Mock
        adapter = self.adapter()
        args = SimpleNamespace(base_url=adapter.DEFAULT_URL, model="sample-model")
        workspace = Mock(root=None, checks={})
        workspace.tool.return_value = "ok"
        replies = [{"choices": [{"message": {"content": json.dumps({"action": "git_status"})}}]} for _ in range(15)]
        replies.append({"choices": [{"message": {"content": json.dumps({"action": "finish", "summary": "Done", "complete": True})}}]})
        with patch.object(adapter, "request", side_effect=replies):
            self.assertEqual(adapter.work_on(args, "key", SimpleNamespace(text="Review"), [], workspace), ("Done", True))
        self.assertEqual(workspace.tool.call_count, 15)

    def test_request_history_stays_bounded_and_does_not_replay_reasoning_or_edits(self):
        from unittest.mock import Mock
        adapter = self.adapter()
        args = SimpleNamespace(base_url=adapter.DEFAULT_URL, model="sample-model")
        workspace = Mock(root=None, checks={})
        workspace.tool.return_value = "file-output " * 3000
        seen = []
        def request(base, key, route, payload, **kwargs):
            # Capture each actual serialized request before returning the next step.
            seen.append(json.loads(json.dumps(payload)))
            if len(seen) <= 25:
                content = json.dumps({"action": "replace", "args": {
                    "path": "example.py", "old": "old-edit-body" * 1000,
                    "new": "new-edit-body" * 1000}, "reasoning": "extra-private-field"})
            else:
                content = json.dumps({"action": "finish", "summary": "Done", "complete": True})
            return {"choices": [{"message": {"content": content,
                                             "reasoning_content": "separate-private-reasoning"}}]}
        with patch.object(adapter, "request", side_effect=request):
            self.assertEqual(adapter.work_on(args, "key", SimpleNamespace(text="Keep this assignment"), [], workspace),
                             ("Done", True))
        self.assertEqual(workspace.tool.call_count, 25)
        for payload in seen:
            encoded = json.dumps(payload["messages"], ensure_ascii=False).encode("utf-8")
            self.assertLessEqual(len(encoded), adapter.REQUEST_CONTEXT_BYTES)
            self.assertIn(b"Keep this assignment", encoded)
            for forbidden in (b"old-edit-body", b"new-edit-body", b"extra-private-field", b"separate-private-reasoning"):
                self.assertNotIn(forbidden, encoded)
        self.assertIn("new-edit-body", workspace.tool.call_args.args[1]["new"])
        self.assertIn("truncated", seen[-1]["messages"][-1]["content"])

    def test_invalid_json_recovers_without_executing_embedded_action(self):
        from unittest.mock import Mock
        adapter = self.adapter()
        workspace = Mock(root=None, checks={})
        workspace.tool.return_value = "ok"
        contents = ['invalid-output-marker {"action":"replace"}', '{"action":"git_status"}',
                    '{"action":"finish","summary":"Done","complete":true}']
        replies = [{"choices": [{"message": {"content": c}}]} for c in contents]
        with patch.object(adapter, "request", side_effect=replies) as request:
            self.assertEqual(adapter.work_on(SimpleNamespace(base_url=adapter.DEFAULT_URL, model="sample-model"),
                "key", SimpleNamespace(text="Review"), [], workspace), ("Done", True))
            workspace.tool.assert_called_once_with("git_status", {})
            self.assertNotIn("invalid-output-marker", json.dumps(request.call_args.args[3]))

    def test_valid_action_resets_the_consecutive_format_retry_budget(self):
        from unittest.mock import Mock
        adapter = self.adapter()
        workspace = Mock(root=None, checks={})
        contents = ['bad', '[]', '{"action":"git_status"}', 'bad again', '[]',
                    '{"action":"finish","summary":"Done","complete":true}']
        replies = [{"choices": [{"message": {"content": c}}]} for c in contents]
        with patch.object(adapter, "request", side_effect=replies):
            self.assertEqual(adapter.work_on(SimpleNamespace(base_url=adapter.DEFAULT_URL, model="sample-model"),
                "key", SimpleNamespace(text="Review"), [], workspace), ("Done", True))
            workspace.tool.assert_called_once_with("git_status", {})

    def test_invalid_json_retries_are_bounded_including_reply_only(self):
        from unittest.mock import Mock
        for assignment in ("Review", "No tools needed. Identify yourself."):
            for content in ("malformed", "[]", '"text"', "```json\n{}\n```"):
                adapter = self.adapter()
                workspace = Mock(root=None, checks={})
                reply = {"choices": [{"message": {"content": content}}]}
                with patch.object(adapter, "request", return_value=reply) as request:
                    result, complete = adapter.work_on(SimpleNamespace(base_url=adapter.DEFAULT_URL, model="sample-model"),
                        "key", SimpleNamespace(text=assignment), [], workspace)
                    self.assertFalse(complete)
                    self.assertEqual(request.call_count, 3)
                    workspace.tool.assert_not_called()
                    self.assertIn("sample-model", request.call_args.args[3]["messages"][0]["content"])
                    self.assertIn("two corrective retries", result)

    def test_api_wait_progress_stops_after_success_or_error(self):
        import time
        adapter = self.adapter()
        for fail in (False, True):
            output = io.StringIO()
            with patch.object(adapter, "WAIT_PROGRESS_SECONDS", 0.01), contextlib.redirect_stdout(output):
                try:
                    with adapter.api_progress(True):
                        time.sleep(0.03)
                        if fail:
                            raise ValueError("fixture error")
                except ValueError:
                    pass
                finished = output.getvalue()
                time.sleep(0.03)
                self.assertEqual(output.getvalue(), finished)
            self.assertIn("Local API request started", finished)
            self.assertIn("Local API waiting:", finished)
            self.assertIn("Local API request ended:", finished)
            self.assertNotIn("fixture error", finished)

    def test_tool_progress_does_not_log_contents(self):
        from unittest.mock import Mock
        adapter = self.adapter()
        workspace = Mock(root=None, checks={})
        workspace.tool.return_value = "private-file-output"
        replies = [{"choices": [{"message": {"content": c}}]} for c in (
            '{"action":"read","args":{"path":"README.md"}}',
            '{"action":"finish","summary":"Done","complete":true}')]
        output = io.StringIO()
        with patch.object(adapter, "request", side_effect=replies), contextlib.redirect_stdout(output):
            adapter.work_on(SimpleNamespace(base_url=adapter.DEFAULT_URL, model="sample-model"),
                "key", SimpleNamespace(text="Review"), [], workspace)
        self.assertIn("Local tool started: read", output.getvalue())
        self.assertIn("Local tool completed: read", output.getvalue())
        self.assertNotIn("private-file-output", output.getvalue())

    @contextlib.contextmanager
    def publishing_workspace(self):
        import subprocess
        from unittest.mock import Mock
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            checkout, remote = root / "checkout", root / "remote.git"
            def git(*args, cwd=checkout):
                return subprocess.check_output(["git", *args], cwd=cwd, stderr=subprocess.DEVNULL, text=True).strip()
            git("init", "--bare", str(remote), cwd=root)
            git("init", "-b", "local/main", str(checkout), cwd=root)
            git("config", "user.name", "Test Agent")
            git("config", "user.email", "test@example.invalid")
            (checkout / "note.txt").write_text("before")
            git("add", "note.txt")
            git("commit", "-m", "baseline")
            git("remote", "add", "origin", str(remote))
            git("push", "-u", "origin", "local/main")
            adapter = self.adapter(root / "bus")
            adapter.bus.NAMES = {"L": "Local"}
            adapter.bus.c_claim = Mock()
            adapter.bus.c_release = Mock()
            adapter.align = SimpleNamespace(link_problem=lambda path: None, branch_problem=lambda path, branch: None)
            workspace = adapter.Workspace({"cwd": str(checkout), "branch": "local/main"}, "R1")
            yield workspace, git, checkout

    def test_guidance_reuses_reads_and_checks_but_refreshes_after_changes(self):
        with self.publishing_workspace() as (workspace, git, checkout):
            workspace.assignment = "Edit note then run docs"
            original = workspace.tool
            calls = []
            def tool(action, args):
                calls.append(action)
                if action == "check":
                    workspace.check_results["docs"] = {"revision": workspace.revision,
                        "status": "passed", "exit_code": 0}
                    return "Exit code: 0"
                return original(action, args)
            with patch.object(workspace, "tool", side_effect=tool):
                workspace.guided_tool("read", {"path": "note.txt"})
                repeated = workspace.guided_tool("read", {"path": "note.txt"})
                self.assertIn("Cached unchanged read", repeated)
                self.assertIn("Repeated identical action", repeated)
                self.assertEqual(calls.count("read"), 1)
                workspace.guided_tool("check", {"name": "docs"})
                self.assertIn("Reused actual passing", workspace.guided_tool("check", {"name": "docs"}))
                self.assertEqual(calls.count("check"), 1)
                workspace.guided_tool("replace", {"path": "note.txt", "old": "before", "new": "after"})
                workspace.guided_tool("read", {"path": "note.txt"})
                workspace.guided_tool("check", {"name": "docs"})
                self.assertEqual(calls.count("read"), 2)
                self.assertEqual(calls.count("check"), 2)
                self.assertIn("Publish checked edits", workspace.next_step())
                (checkout / "note.txt").write_text("external change")
                workspace.guided_tool("read", {"path": "note.txt"})
                workspace.guided_tool("check", {"name": "docs"})
                self.assertEqual(calls.count("read"), 3)
                self.assertEqual(calls.count("check"), 3)
                workspace.guided_tool("check", {"name": "docs", "fresh": True})
                self.assertEqual(calls.count("check"), 4)

    def test_git_publish_checks_commits_and_verifies_remote(self):
        with self.publishing_workspace() as (workspace, git, checkout):
            workspace.tool("replace", {"path": "note.txt", "old": "before", "new": "after"})
            with self.assertRaisesRegex(ValueError, "passing"):
                workspace.tool("git_publish", {"message": "Update note"})
            workspace.check_results["docs"] = {"revision": 1, "status": "passed", "exit_code": 0}
            self.assertIn("push", workspace.completion_evidence("Edit note"))
            result = workspace.tool("git_publish", {"message": "Update note"})
            self.assertIn("remote reachability verified", result)
            self.assertEqual(git("rev-parse", "HEAD"), git("rev-parse", "origin/local/main"))
            self.assertEqual(workspace.completion_evidence("Edit note"), "")
            self.assertEqual(git("status", "--porcelain"), "")
            self.assertIn("Already pushed", workspace.tool("git_publish", {"message": "Update note"}))

    def test_git_publish_refuses_preexisting_edits_unrelated_staging_and_external_changes(self):
        for reason in ("preexisting", "staged", "external", "branch"):
            with self.subTest(reason=reason), self.publishing_workspace() as (workspace, git, checkout):
                baseline = git("rev-parse", "HEAD")
                if reason == "preexisting":
                    (checkout / "note.txt").write_text("before unrelated")
                workspace.tool("replace", {"path": "note.txt", "old": "before", "new": "after"})
                workspace.check_results["docs"] = {"revision": 1, "status": "passed", "exit_code": 0}
                if reason == "staged":
                    (checkout / "other.txt").write_text("someone else")
                    git("add", "other.txt")
                elif reason == "external":
                    (checkout / "note.txt").write_text("someone else edited it")
                elif reason == "branch":
                    workspace.branch = "master"
                with self.assertRaises(ValueError):
                    workspace.tool("git_publish", {"message": "Update note"})
                self.assertEqual(git("rev-parse", "origin/local/main"), baseline)

    def test_owner_handoff_can_resume_only_exact_reviewed_contents(self):
        import hashlib
        for changed in (False, True):
            with self.subTest(changed=changed), self.publishing_workspace() as (workspace, git, checkout):
                (checkout / "note.txt").write_text("prior Local edit")
                workspace.config["local_publish_handoff"] = {
                    "assignment": "R1", "branch": "local/main", "head": git("rev-parse", "HEAD"),
                    "files": {"note.txt": hashlib.sha256((checkout / "note.txt").read_bytes()).hexdigest()}}
                workspace.check_results["docs"] = {"revision": 0, "status": "passed", "exit_code": 0}
                self.assertIn("push", workspace.completion_evidence("Resume"))
                if changed:
                    (checkout / "note.txt").write_text("unexpected edit")
                    with self.assertRaisesRegex(ValueError, "contents changed"):
                        workspace.tool("git_publish", {"message": "Resume edit"})
                else:
                    workspace.tool("git_publish", {"message": "Resume edit"})
                    self.assertEqual(git("rev-parse", "HEAD"), git("rev-parse", "origin/local/main"))

    def test_git_publish_can_retry_rejected_push_without_another_commit(self):
        with self.publishing_workspace() as (workspace, git, checkout):
            workspace.tool("replace", {"path": "note.txt", "old": "before", "new": "after"})
            workspace.check_results["docs"] = {"revision": 1, "status": "passed", "exit_code": 0}
            original = workspace.git
            def reject_push(*args):
                if args[0] == "push":
                    raise ValueError("Push rejected")
                return original(*args)
            with patch.object(workspace, "git", side_effect=reject_push), self.assertRaisesRegex(ValueError, "rejected"):
                workspace.tool("git_publish", {"message": "Update note"})
            commit = git("rev-parse", "HEAD")
            self.assertIn("push", workspace.completion_evidence("Edit note"))
            workspace.tool("git_publish", {"message": "Update note"})
            self.assertEqual(git("rev-parse", "HEAD"), commit)
            self.assertEqual(git("rev-parse", "origin/local/main"), commit)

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
            workspace.tool("replace", {"path": "note.txt", "old": "new\n", "new": "updated\n\n"})
            self.assertEqual((root / "note.txt").read_bytes(), b"updated\r\n\r\n")
            adapter.bus.c_claim.assert_called_once()
            workspace.release()
            adapter.bus.c_release.assert_called_once()

    def test_actual_check_results_gate_named_verification_and_stale_edits(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            adapter = self.adapter(root / "bus")
            adapter.align = SimpleNamespace(link_problem=lambda path: None, branch_problem=lambda path, branch: None)
            workspace = adapter.Workspace({"cwd": str(root), "branch": "local/main", "local_checks": {
                "docs": [sys.executable, "-c", "print('test output')"],
                "unit": [sys.executable, "-c", "raise SystemExit(3)"],
            }}, "R1")
            log = io.StringIO()
            with contextlib.redirect_stdout(log):
                self.assertIn("Exit code: 0", workspace.tool("check", {"name": "docs"}))
                self.assertEqual(workspace.completion_evidence("Run the configured docs check."), "")
                self.assertIn("unit", workspace.completion_evidence("Run the unit check."))
                self.assertIn("Exit code: 3", workspace.tool("check", {"name": "unit"}))
                self.assertIn("unit", workspace.completion_evidence("Run the configured docs check."))
                workspace.revision += 1
                self.assertIn("docs", workspace.completion_evidence("Run the configured docs check."))
                self.assertIn("passing", workspace.completion_evidence("Update the file."))
                workspace.tool("check", {"name": "docs"})
                self.assertEqual(workspace.completion_evidence("Run the docs check."), "")
            events = [json.loads(line.removeprefix("Local check: ")) for line in log.getvalue().splitlines()]
            self.assertEqual([(r["check"], r["exit_code"], r["revision"]) for r in events],
                             [("docs", 0, 0), ("unit", 3, 0), ("docs", 0, 1)])
            self.assertNotIn("test output", log.getvalue())
            self.assertIn("before last edit", workspace.check_summary())

    def test_model_claim_alone_leaves_verification_ask_open(self):
        from unittest.mock import Mock
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            adapter = self.adapter(root)
            (root / "agents.json").write_text('{"agents":{"L":{}}}', encoding="utf-8")
            message = SimpleNamespace(id="R1", kind="ask", frm="Sam", waiting=["L"], re=[], closes=[],
                                      text="Run the tests and report the result.")
            env = {"AGENT": "L", "RUN_ID": "fixture", "DISPATCH_IDS": "R1", "PROJECT": ""}
            adapter.bus = Mock(ROOT=root)
            adapter.bus.env.side_effect = env.get
            adapter.bus.ids_in.return_value = ["R1"]
            adapter.bus.load.return_value = [message]
            adapter.bus.history.return_value = []
            adapter.bus.open_asks.return_value = [message]
            with patch.object(adapter, "read_key", return_value="fixture-key"), patch.object(
                    adapter, "work_on", return_value=("Everything passed.", True)):
                adapter.run(SimpleNamespace(key_file="fixture"))
                self.assertIsNone(adapter.bus.post.call_args.kwargs["closes"])
                self.assertIn("Left open for verification", adapter.bus.post.call_args.kwargs["body"])
                message.text = "Summarize this discussion."
                adapter.run(SimpleNamespace(key_file="fixture"))
                self.assertEqual(adapter.bus.post.call_args.kwargs["closes"], "R1")
                message.kind = "handoff"
                adapter.run(SimpleNamespace(key_file="fixture"))
                self.assertEqual(adapter.bus.post.call_args.args[2], "mini")
                self.assertIn("completed", adapter.bus.post.call_args.args[3])

    def test_reply_only_uses_server_generation_budget_and_never_calls_tools(self):
        from unittest.mock import Mock
        adapter = self.adapter()
        args = SimpleNamespace(base_url=adapter.DEFAULT_URL, model="sample-model")
        message = SimpleNamespace(text="Summarize the findings. No tools needed.")
        workspace = Mock(root=None, checks={})
        responses = [
            {"choices": [{"message": {"content": '{"action":"finish","summary":"Done","complete":true}'}}]},
        ]
        with patch.object(adapter, "request", side_effect=responses) as request:
            self.assertEqual(adapter.work_on(args, "key", message, [], workspace), ("Done", True))
        request.assert_called_once()
        self.assertEqual(set(request.call_args.args[3]), {"model", "messages"})
        self.assertEqual(request.call_args.kwargs, {"timeout": None})
        workspace.tool.assert_not_called()

    def test_server_length_stop_cannot_trigger_a_tool(self):
        from unittest.mock import Mock
        adapter = self.adapter()
        args = SimpleNamespace(base_url=adapter.DEFAULT_URL, model="sample-model")
        workspace = Mock(root=None, checks={})
        response = {"choices": [{"finish_reason": "length", "message": {
            "content": '{"action":"read","args":{"path":"README.md"}}',
        }}]}
        with patch.object(adapter, "request", return_value=response):
            with self.assertRaisesRegex(ValueError, "generation or context limit"):
                adapter.work_on(args, "key", SimpleNamespace(text="Review it"), [], workspace)
        workspace.tool.assert_not_called()

    def test_context_prioritizes_explicit_evidence_within_budget(self):
        adapter = self.adapter()
        assignment = SimpleNamespace(re=["A1"], closes=[])
        related = [SimpleNamespace(id="A1", text="evidence" * 500)]
        related.extend(SimpleNamespace(id=f"R{i}", text="x" * 3000) for i in range(15))
        context = adapter.thread_context(assignment, related)
        self.assertTrue(any("evidence" in part for part in context))
        self.assertLessEqual(sum(map(len, context)), 8000)

    def test_metrics_store_only_counts_model_and_timing(self):
        from unittest.mock import Mock
        adapter = self.adapter()
        adapter.bus = Mock()
        adapter.bus.env.return_value = "L"
        adapter.bus.D = {"state": "state"}
        adapter.bus.rd.return_value = '{"requests":2}'
        adapter.bus.file_lock.return_value = contextlib.nullcontext()
        adapter.record_api_metrics({"model":"sample-model", "messages":[{"content":"private prompt"}]},
                                   {"usage":{"total_tokens":30,"prompt_tokens":10,"completion_tokens":20,
                                             "prompt_tokens_details":{"cached_tokens":4}},
                                    "choices":[{"message":{"reasoning_content":"private reasoning"}}]}, 2.0)
        saved = json.loads(adapter.bus.wr.call_args.args[1])
        self.assertEqual(saved["requests"], 3)
        self.assertEqual(saved["request_ms"], 2000)
        self.assertEqual(saved["tokens_per_second"], 10.0)
        self.assertEqual(saved["cached_tokens"], 4)
        self.assertNotIn("private", adapter.bus.wr.call_args.args[1])
