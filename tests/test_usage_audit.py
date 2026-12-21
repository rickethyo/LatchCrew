"""History reads, dispatch retries and CLI-reported usage on a staged bus."""
import contextlib
from datetime import datetime, timezone
import io
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import test_receipts


class UsageAuditTests(unittest.TestCase):
    def setUp(self):
        fixture = test_receipts.ReceiptTests()
        fixture.setUp()
        self.addCleanup(fixture.tearDown)
        self.bus, self.dispatch = fixture.bus, fixture.dispatch

    def test_context_inbox_bounds_history_without_receipts(self):
        msgs = [SimpleNamespace(text=f"message {i}") for i in range(35)]
        for flags, start in (([], 5), (["--recent", "2"], 33), (["--recent", "50"], 0), (["--full"], 0)):
            with (
                self.subTest(flags=flags),
                patch.object(sys, "argv", ["bus.py", "inbox", "S", "--all", *flags]),
                patch.object(self.bus, "identify", return_value="S"),
                patch.object(self.bus, "load", return_value=msgs),
                patch.object(self.bus, "mark_read") as mark_read,
                contextlib.redirect_stdout(io.StringIO()) as out,
            ):
                self.bus.main()
                self.assertEqual(out.getvalue().split(), [w for m in msgs[start:] for w in m.text.split()])
                mark_read.assert_not_called()
                self.assertEqual(self.bus.taken_ids("S"), set())

    def test_recent_and_full_require_all_and_are_mutually_exclusive(self):
        for flags in (["--recent", "2"], ["--full"], ["--all", "--recent", "0"],
                      ["--all", "--recent", "-1"], ["--all", "--recent", "2", "--full"]):
            with (
                self.subTest(flags=flags),
                patch.object(sys, "argv", ["bus.py", "inbox", "S", *flags]),
                patch.object(self.bus, "touch") as touch,
                contextlib.redirect_stderr(io.StringIO()),
                self.assertRaises(SystemExit),
            ):
                self.bus.main()
            touch.assert_not_called()

    def test_prompt_directs_agent_to_its_assigned_ids(self):
        with patch.object(self.bus, "active_project", return_value=None):
            prompt = self.dispatch.prompt_for("S", ["R1"], {}, ["R2"])
        self.assertIn("show R1 --for S --card", prompt)
        self.assertIn("Assigned work IDs: R1.", prompt)
        self.assertIn("Owner context only: R2.", prompt)
        self.assertIn("show R2 --for S`", prompt)
        self.assertNotIn("show R1 R2", prompt)
        self.assertIn("Exit after bye succeeds.", prompt)
        self.assertIn("after at most three tool calls", prompt)
        self.assertIn('inbox S` immediately', prompt)
        self.assertIn("does not read them", prompt)
        self.assertIn("show <id> --for S", prompt)
        self.assertNotIn("inbox S --all", prompt)

    def test_handoff_is_exhausted_even_if_an_ask_or_new_handoff_wakes_agent(self):
        handoff = SimpleNamespace(id="R1", kind="handoff")
        ask = SimpleNamespace(id="R2", kind="ask")
        new_handoff = SimpleNamespace(id="R3", kind="handoff")
        approval = SimpleNamespace(id="R4", kind="approve")
        attempts = {"R1": 1, "R2": 1, "R4": 2}
        pending = [handoff, ask, new_handoff, approval]
        with patch.object(self.dispatch, "log") as log:
            self.assertEqual(self.dispatch.retryable("S", pending, attempts), [ask, new_handoff, approval])
            self.assertEqual(self.dispatch.retryable("S", pending, attempts), [ask, new_handoff, approval])
            log.assert_called_once()
            self.assertIn("R1 unanswered after 1 run", log.call_args.args[0])
            attempts.update(R2=3, R4=3)
            self.assertEqual(self.dispatch.retryable("S", pending, attempts), [new_handoff])

    def test_usage_from_result_events_keeps_provider_token_semantics(self):
        samples = (
            ({"type": "result", "total_cost_usd": 0,
              "usage": {"input_tokens": 9, "output_tokens": 2,
                        "cache_read_input_tokens": 34, "cache_creation_input_tokens": 5}},
             {"tokens": 50, "cost_usd": 0}),
            ({"type": "turn.completed", "usage": {"input_tokens": 20, "cached_input_tokens": 18,
                                                 "output_tokens": 10, "reasoning_output_tokens": 8}},
             {"tokens": 30}),
            ({"event": "result", "result": {"usage": {"total_tokens": 22, "cache_read_tokens": 30}}},
             {"tokens": 22}),
            ({"type": "session.shutdown", "data": {"totalNanoAiu": 550_000_000, "modelMetrics": {
                "model-a": {"usage": {"inputTokens": 26, "outputTokens": 10, "cacheReadTokens": 12}},
                "model-b": {"usage": {"inputTokens": 15, "outputTokens": 9, "reasoningTokens": 2}},
            }}}, {"tokens": 60, "ai_credits": 0.55}),
        )
        for event, expected in samples:
            with self.subTest(event=event):
                text = json.dumps(event) + '\n{"type": "assistant", "usage": {"input_tokens": 999}}\n{broken'
                self.assertEqual(self.dispatch.run_usage(text), expected)

    def test_usage_from_plain_cli_footers(self):
        codex = "finished\r\ntokens used\r\n17,412\r\nFinal reply\r\n"
        self.assertEqual(self.dispatch.run_usage(codex, "codex"), {"tokens": 17_412})
        self.assertEqual(self.dispatch.run_usage(codex, "agy"), {})
        copilot = ("finished\nAI Credits 0.83 (25s)\nTokens     ↑ 123.4k (89.3k cached) • ↓ 2.1k (1k reasoning)\n"
                   "Resume     copilot --resume=00000000-0000-4000-a000-000000000001\n")
        self.assertEqual(self.dispatch.run_usage(copilot, "copilot"),
                         {"tokens": 125_500, "approximate_tokens": True, "ai_credits": 0.83})
        self.assertEqual(self.dispatch.run_usage('{"type":"result","usage":{"input_tokens":true},'
                                                '"total_cost_usd":NaN}\ntokens used\n100\nmore text'), {})

    def test_reaped_run_logs_only_its_output_and_stats_reports_coverage(self):
        run_path = Path(self.bus.log_file("S.run.log"))
        previous = b'{"type":"result","usage":{"input_tokens":991},"total_cost_usd":50}\n'
        run_path.write_bytes(previous + b'{"type":"result","usage":{"input_tokens":11},"total_cost_usd":0.02}\n')
        log_path = Path(self.bus.log_file("dispatch.log"))
        log_path.write_text(
            '2026-01-01 01:00:00Z run usage {"tokens": 100, "cost_usd": 1}\n'
            '2026-01-02 01:00:00Z run usage {"tokens": null, "cost_usd": null}\n'
            '2026-01-02 01:00:00Z run usage {"tokens": 2000, "approximate_tokens": true, "ai_credits": 0.2}\n'
            '2026-01-02 01:00:00Z run usage {interrupted\n', encoding="utf-8")
        with patch.object(self.bus, "now", return_value="2026-01-02 01:01:00Z"):
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertFalse(self.dispatch.after_run("S", len(previous), 0, ("R1",), "claude"))
        log = log_path.read_text(encoding="utf-8")
        self.assertIn('"ids": ["R1"]', log)
        since = datetime(2026, 1, 2, tzinfo=timezone.utc)
        stats = self.bus.review_stats([], log, since)
        self.assertEqual((stats["tokens"], stats["token_runs"], stats["cost_usd"], stats["cost_runs"]),
                         (2011, 2, 0.02, 1))
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.bus.console_cmd("/stats 2026-01-02", None)
        self.assertIn("~2,011 tokens from 2 runs, $0.020000 USD from 1 run, 0.200 AI credits", out.getvalue())
