#!/usr/bin/env python3
"""Tests for first-gen agent usage tracking (agent_usage.py, bridge integration, and UI)."""
from __future__ import annotations

import io
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import agent_usage
from bridge import BusBridge

COPILOT_SAMPLE = {"quotaSnapshots": {
    "chat": {"entitlementRequests": 200, "usedRequests": 40, "remainingPercentage": 80,
             "resetDate": "2027-01-01T00:00:00.000Z", "tokenBasedBilling": True},
    "completions": {"entitlementRequests": 2000, "usedRequests": 1000, "remainingPercentage": 50},
    "premium_interactions": {"entitlementRequests": 0, "usedRequests": 0, "remainingPercentage": 0},
}}

AGY_SAMPLE = json.dumps({
    "status": "SUCCESS",
    "num_turns": 0,
    "usage": {"total_tokens": 0},
    "command": {
        "name": "usage",
        "data": {
            "groups": [
                {
                    "name": "Gemini Models",
                    "description": "Models: Gemini Pro, Gemini Flash",
                    "buckets": [
                        {
                            "id": "gemini-weekly",
                            "name": "Weekly Limit Remaining",
                            "window": "weekly",
                            "remaining_fraction": 0.946,
                            "reset_time": "2026-12-25T00:04:47Z",
                        },
                        {
                            "id": "gemini-5h",
                            "name": "Five Hour Limit Remaining",
                            "window": "5h",
                            "remaining_fraction": 0.62,
                            "reset_time": "2026-12-18T05:45:31Z",
                        },
                    ],
                },
                {
                    "name": "Claude and GPT models",
                    "description": "Models: Claude Sonnet, Claude Opus",
                    "buckets": [
                        {
                            "id": "3p-5h",
                            "name": "Five Hour Limit Remaining",
                            "window": "5h",
                            "remaining_fraction": 0.25,
                            "reset_time": "2026-12-18T06:00:00Z",
                        },
                    ],
                },
            ],
        },
    },
})

CODEX_RPC_SAMPLE = {
    "id": 2,
    "result": {
        "ordinaryUsageAllowed": True,
        "accountId": "acct-should-not-leak",
        "rateLimits": {
            "limitId": "codex",
            "limitName": None,
            "primary": {"usedPercent": 80, "windowDurationMins": 300, "resetsAt": 1797572606},
            "secondary": {"usedPercent": 100, "windowDurationMins": 10080, "resetsAt": 1797970758},
            "credits": {"hasCredits": False, "unlimited": False, "balance": "0"},
            "planType": "plus",
        },
        "rateLimitsByLimitId": {
            "codex": {
                "limitId": "codex",
                "limitName": None,
                "primary": {"usedPercent": 80, "windowDurationMins": 300, "resetsAt": 1797572606},
                "secondary": {"usedPercent": 100, "windowDurationMins": 10080, "resetsAt": 1797970758},
                "credits": {"hasCredits": False, "unlimited": False, "balance": "0"},
                "planType": "plus",
            },
        },
    },
}

CLAUDE_STREAM_SAMPLE = "\n".join([
    json.dumps({"type": "system", "subtype": "init", "session_id": "sess-test-1"}),
    json.dumps({
        "type": "assistant",
        "message": {
            "role": "assistant",
            "content": [{"type": "text", "text": "You are currently using your subscription\n\nCurrent session: 85% used"}],
        },
        "usage_report": {
            "session": {"total_cost_usd": 0, "total_api_duration_ms": 0},
            "rate_limits": {
                "limits": [
                    {
                        "kind": "session",
                        "group": "session",
                        "percent": 85,
                        "resets_at": "2026-12-18T05:30:00+00:00",
                        "scope": None,
                    },
                    {
                        "kind": "weekly_all",
                        "group": "weekly",
                        "percent": 40,
                        "resets_at": "2026-12-21T21:00:00+00:00",
                        "scope": None,
                    },
                    {
                        "kind": "weekly_sonnet",
                        "group": "weekly",
                        "percent": 95,
                        "resets_at": "2026-12-21T21:00:00+00:00",
                        "scope": "Sonnet",
                    },
                ],
                "extra_usage": {
                    "is_enabled": True,
                    "monthly_limit": 5000,
                    "used_credits": 1200,
                    "utilization": 24,
                    "currency": "USD",
                },
            },
        },
    }),
    json.dumps({
        "type": "result",
        "subtype": "success",
        "is_error": False,
        "local_command": "usage",
        "result": (
            "You are currently using your subscription to power your Claude Code usage\n\n"
            "Current session: 85% used · 3h of 5h · resets Dec 18, 12:30am\n"
            "Top MCP servers: private-mcp-should-not-leak 25%"
        ),
    }),
])


class UsageParserTests(unittest.TestCase):
    def test_parse_agy_usage_normalizes_buckets_and_matches_model_group(self):
        obs = agent_usage.parse_agy_usage(AGY_SAMPLE, observed_at="2026-12-18T02:00:00Z")
        self.assertEqual(obs["status"], "ok")
        self.assertEqual(obs["selectedGroup"], "Gemini Models")
        self.assertEqual(obs["primary"]["id"], "gemini-5h")
        self.assertEqual(obs["primary"]["remainingPct"], 62)
        self.assertEqual(obs["primary"]["usedPct"], 38)
        self.assertEqual(obs["primary"]["label"], "5h")
        self.assertEqual([b["label"] for b in obs["buckets"]], ["5h", "7d"])
        self.assertEqual(len(obs["groups"]), 2)

        obs_3p = agent_usage.parse_agy_usage(AGY_SAMPLE, model="claude-sonnet", observed_at="2026-12-18T02:00:00Z")
        self.assertEqual(obs_3p["selectedGroup"], "Claude and GPT models")
        self.assertEqual(obs_3p["primary"]["remainingPct"], 25)

    def test_parse_agy_usage_degrades_to_summary_for_payg_or_workspace(self):
        payg = json.dumps({
            "status": "SUCCESS",
            "command": {"name": "usage", "data": {"summary": "Pay-as-you-go billing active.", "groups": []}},
        })
        obs = agent_usage.parse_agy_usage(payg, observed_at="2026-12-18T02:00:00Z")
        self.assertEqual(obs["status"], "summary")
        self.assertIn("Pay-as-you-go", obs["summary"])

    def test_parse_agy_usage_sanitizes_errors_and_paths(self):
        err = json.dumps({"status": "ERROR", "error": r"Auth failed reading C:\Users\ann\.agy\token.json"})
        obs = agent_usage.parse_agy_usage(err)
        self.assertEqual(obs["status"], "unavailable")
        self.assertNotIn("C:\\Users\\ann", obs["note"])
        self.assertIn("<path>", obs["note"])

    def test_parse_codex_rate_limits_extracts_windows_and_drops_account_id(self):
        obs = agent_usage.parse_codex_rate_limits(CODEX_RPC_SAMPLE, observed_at="2026-12-18T02:00:00Z")
        self.assertEqual(obs["status"], "ok")
        self.assertEqual(obs["plan"], "Plus")
        self.assertEqual(obs["primary"]["label"], "5h")
        self.assertEqual(obs["primary"]["remainingPct"], 20)
        self.assertEqual(obs["primary"]["usedPct"], 80)
        self.assertEqual([b["remainingPct"] for b in obs["buckets"]], [20, 0])
        self.assertTrue(obs["primary"]["resetsAt"].endswith("Z"))
        self.assertNotIn("acct-should-not-leak", json.dumps(obs))

    def test_percent_split_never_hides_recent_use_or_a_last_sliver(self):
        self.assertEqual(agent_usage._split_used(0), (100, 0))
        self.assertEqual(agent_usage._split_used(0.3), (99, 1))
        self.assertEqual(agent_usage._split_used(21.4), (79, 21))
        self.assertEqual(agent_usage._split_used(77), (23, 77))
        self.assertEqual(agent_usage._split_used(99.8), (1, 99))
        self.assertEqual(agent_usage._split_used(100), (0, 100))
        self.assertEqual(agent_usage._split_remaining(99.7), (99, 1))
        with self.assertRaises(ValueError):
            agent_usage._split_used(float("nan"))
        obs = agent_usage.parse_codex_rate_limits({"rateLimits": {
            "limitId": "codex",
            "primary": {"usedPercent": 0.4, "windowDurationMins": 300, "resetsAt": 1766000000},
            "secondary": {"usedPercent": 49, "windowDurationMins": 10080, "resetsAt": 1766400000},
        }})
        by_label = {b["label"]: b for b in obs["buckets"]}
        self.assertEqual(by_label["5h"]["remainingPct"], 99)
        self.assertEqual(by_label["7d"]["remainingPct"], 51)
        self.assertEqual(obs["primary"]["label"], "5h")

    def test_parse_codex_unlimited_credits_and_rpc_error(self):
        unlimited = {
            "id": 2,
            "result": {"rateLimits": {"planType": "enterprise", "credits": {"hasCredits": True, "unlimited": True, "balance": "0"}}},
        }
        obs = agent_usage.parse_codex_rate_limits(unlimited)
        self.assertEqual(obs["status"], "summary")
        self.assertIn("Unlimited", obs["summary"])

        err = agent_usage.parse_codex_rate_limits({"id": 2, "error": {"code": -32000, "message": "Not signed in"}})
        self.assertEqual(err["status"], "unavailable")
        self.assertIn("Not signed in", err["note"])

    def test_parse_claude_usage_stream_json_normalizes_limits_and_respects_model_scope(self):
        obs = agent_usage.parse_claude_usage(CLAUDE_STREAM_SAMPLE, observed_at="2026-12-18T03:50:00Z")
        self.assertEqual(obs["status"], "ok")
        self.assertEqual(obs["provider"], "claude")
        self.assertEqual(obs["source"], "claude -p /usage")
        self.assertEqual([b["id"] for b in obs["buckets"]], ["claude-session", "claude-weekly-all", "claude-weekly-sonnet"])
        # The card leads with the shortest window (5h), even when a weekly one is tighter.
        self.assertEqual(obs["primary"]["id"], "claude-session")
        self.assertEqual(obs["primary"]["remainingPct"], 15)
        self.assertEqual(obs["buckets"][0]["remainingPct"], 15)
        self.assertEqual(obs["buckets"][0]["resetsAt"], "2026-12-18T05:30:00Z")
        self.assertEqual(obs["credits"], {"hasCredits": True, "unlimited": False, "balance": "Extra usage: 24% used"})
        self.assertNotIn("private-mcp-should-not-leak", json.dumps(obs))

        obs_opus = agent_usage.parse_claude_usage(CLAUDE_STREAM_SAMPLE, model="opus", observed_at="2026-12-18T03:50:00Z")
        self.assertEqual(obs_opus["primary"]["id"], "claude-session")
        self.assertEqual(obs_opus["primary"]["remainingPct"], 15)

        obs_sonnet = agent_usage.parse_claude_usage(CLAUDE_STREAM_SAMPLE, model="claude-sonnet-4", observed_at="2026-12-18T03:50:00Z")
        self.assertEqual(obs_sonnet["primary"]["id"], "claude-session")
        self.assertEqual(obs_sonnet["primary"]["remainingPct"], 15)

    def test_parse_claude_usage_text_fallback_summary_and_errors(self):
        json_text_only = json.dumps({
            "type": "result",
            "subtype": "success",
            "is_error": False,
            "result": (
                "You are currently using your subscription to power your Claude Code usage\n\n"
                "Current session: 100% used · 3h 20m of 5h · resets Dec 18, 12:30am (UTC)\n"
                "Current week (all models): 75% used · day 4 of 7 · resets Dec 21, 4pm (UTC)\n"
            ),
        })
        obs = agent_usage.parse_claude_usage(json_text_only, observed_at="2026-12-18T03:50:00Z")
        self.assertEqual(obs["status"], "ok")
        self.assertEqual(obs["primary"]["id"], "claude-session")
        self.assertEqual(obs["primary"]["remainingPct"], 0)
        self.assertEqual(obs["buckets"][1]["remainingPct"], 25)

        api_key_summary = json.dumps({
            "type": "result",
            "subtype": "success",
            "is_error": False,
            "result": "You are using an Anthropic API key for billing.\nExtra lines ignored.",
        })
        summary = agent_usage.parse_claude_usage(api_key_summary)
        self.assertEqual(summary["status"], "summary")
        self.assertEqual(summary["summary"], "You are using an Anthropic API key for billing.")

        err_payload = json.dumps({
            "type": "result",
            "is_error": True,
            "result": r"Auth failed reading C:\Users\ann\.claude\.credentials.json",
        })
        err = agent_usage.parse_claude_usage(err_payload)
        self.assertEqual(err["status"], "unavailable")
        self.assertNotIn("C:\\Users\\ann", err["note"])
        self.assertIn("<path>", err["note"])

        logged_out = agent_usage.parse_claude_usage("Not logged in. Please run /login first.")
        self.assertEqual(logged_out["status"], "unavailable")
        self.assertIn("/login", logged_out["note"])


class UsageProbeTests(unittest.TestCase):
    def test_copilot_quota_selects_cli_entitlement_and_keeps_other_groups(self):
        obs = agent_usage.parse_copilot_quota(COPILOT_SAMPLE, observed_at="2026-12-18T05:00:00Z")
        self.assertEqual(obs["status"], "ok")
        self.assertEqual(obs["primary"]["remainingPct"], 80)
        self.assertEqual(obs["selectedGroup"], "Chat")
        self.assertEqual(obs["primary"]["resetsAt"], "2027-01-01T00:00:00Z")
        self.assertIn("40/200 AI credits used", obs["primary"]["description"])
        self.assertEqual([g["name"] for g in obs["groups"]], ["Chat", "Completions"])
        self.assertEqual(obs["observedAt"], "2026-12-18T05:00:00Z")

    def test_copilot_legacy_exhaustion_overage_and_unlimited(self):
        data = json.loads(json.dumps(COPILOT_SAMPLE))
        data["quotaSnapshots"]["premium_interactions"] = {
            "entitlementRequests": 300, "usedRequests": 310, "remainingPercentage": 0,
            "overageAllowedWithExhaustedQuota": True,
        }
        obs = agent_usage.parse_copilot_quota(data)
        self.assertEqual(obs["primary"]["id"], "copilot-premium_interactions")
        self.assertEqual(obs["primary"]["remainingPct"], 0)
        self.assertIn("additional usage allowed", obs["primary"]["description"])
        data["quotaSnapshots"]["chat"] = {"isUnlimitedEntitlement": True, "entitlementRequests": -1}
        del data["quotaSnapshots"]["premium_interactions"]
        obs = agent_usage.parse_copilot_quota(data)
        self.assertEqual(obs["status"], "summary")
        self.assertIn("Unlimited", obs["summary"])
        self.assertIsNone(obs["primary"])

    def test_copilot_rejects_run_statistics_errors_and_malformed_quotas(self):
        for payload in ({"totalPremiumRequestCost": 1, "tokenDetails": {}},
                        {"error": {"message": "private account details"}}, [], None):
            obs = agent_usage.parse_copilot_quota(payload)
            self.assertEqual(obs["status"], "unavailable")
            self.assertNotIn("private", json.dumps(obs))
        for value in (True, None, "80", float("nan"), float("inf")):
            obs = agent_usage.parse_copilot_quota({"quotaSnapshots": {"chat": {
                "entitlementRequests": 200, "remainingPercentage": value}}})
            self.assertEqual(obs["status"], "unavailable")

    def test_copilot_sdk_probe_uses_framed_rpc_without_prompts_and_cleans_up(self):
        def frame(obj):
            raw = json.dumps(obj).encode()
            return f"Content-Length: {len(raw)}\r\n\r\n".encode() + raw

        class ShortRead(io.BytesIO):
            def read(self, n=-1):
                return super().read(min(n, 7))

        class RecordingInput(io.BytesIO):
            def close(self):
                self.recorded = self.getvalue()
                super().close()

        sent = RecordingInput()
        proc = mock.Mock(stdin=sent, stdout=ShortRead(
            frame({"method": "notification", "params": {}}) +
            frame({"id": 1, "result": COPILOT_SAMPLE})))
        proc.poll.return_value = None
        with mock.patch.object(agent_usage, "_resolve_executable", return_value="copilot.exe"), \
             mock.patch.object(agent_usage.subprocess, "Popen", return_value=proc) as popen, \
             mock.patch.dict(os.environ, {"LATCHCREW_AGENT": "S", "AGENTBUS_DIR": "example"}):
            obs = agent_usage.probe_provider("copilot", ["copilot", "--allow-all", "-p", "{prompt}"])
        self.assertEqual(obs["status"], "ok")
        self.assertEqual(popen.call_args.args[0], ["copilot.exe", "--headless", "--stdio", "--no-auto-update"])
        request = json.loads(sent.recorded.split(b"\r\n\r\n")[1])
        self.assertEqual(request["method"], "account.getQuota")
        self.assertEqual(request["params"], {})
        self.assertNotIn("LATCHCREW_AGENT", popen.call_args.kwargs["env"])
        self.assertNotIn("AGENTBUS_DIR", popen.call_args.kwargs["env"])
        proc.terminate.assert_called_once()
        self.assertTrue(proc.stdout.closed)
        self.assertTrue(sent.closed)

    def test_copilot_probe_failure_missing_cli_bad_frames_and_timeout(self):
        with mock.patch.object(agent_usage, "_resolve_executable", return_value=None):
            self.assertEqual(agent_usage.probe_copilot()["status"], "unavailable")
        for raw in (b"", b"Content-Length: 10000000\r\n\r\n", b"Content-Length: 5\r\n\r\n{}"):
            proc = mock.Mock(stdin=io.BytesIO(), stdout=io.BytesIO(raw))
            proc.poll.return_value = None
            with mock.patch.object(agent_usage, "_resolve_executable", return_value="copilot.exe"), \
                 mock.patch.object(agent_usage.subprocess, "Popen", return_value=proc):
                self.assertEqual(agent_usage.probe_copilot()["status"], "unavailable")
            proc.terminate.assert_called_once()
        original_popen = subprocess.Popen
        # An older CLI can exit before reading stdin; cleanup must still close both pipes.
        exited = []

        def fast_exit(*args, **kw):
            proc = original_popen([sys.executable, "-c", "raise SystemExit(2)"], **kw)
            proc.wait(timeout=5)
            exited.append(proc)
            return proc

        with mock.patch.object(agent_usage, "_resolve_executable", return_value=sys.executable), \
             mock.patch.object(agent_usage.subprocess, "Popen", side_effect=fast_exit):
            obs = agent_usage.probe_copilot()
        self.assertEqual(obs["status"], "unavailable")
        self.assertEqual(obs["note"], "Copilot account quota unavailable; check CLI sign-in and version.")
        self.assertTrue(exited[0].stdin.closed)
        self.assertTrue(exited[0].stdout.closed)

        # A hanging executable must be killed by the deadline without running a model.
        with mock.patch.object(agent_usage, "_resolve_executable", return_value=sys.executable), \
             mock.patch.object(agent_usage.subprocess, "Popen", wraps=subprocess.Popen) as popen:
            popen.side_effect = lambda *args, **kw: original_popen(
                [sys.executable, "-c", "import time; time.sleep(60)"], **kw)
            start = time.monotonic()
            obs = agent_usage.probe_copilot(timeout=0.1)
        self.assertIn("timed out", obs["note"])
        self.assertLess(time.monotonic() - start, 5)

    def test_probe_agy_runs_json_subcommand_hidden(self):
        fake = subprocess.CompletedProcess(["agy", "usage", "--json"], 0, stdout=AGY_SAMPLE, stderr="")
        with mock.patch.object(agent_usage.agent_tools, "executable", return_value="agy.exe"), \
             mock.patch.object(agent_usage.subprocess, "run", return_value=fake) as run:
            obs = agent_usage.probe_agy()
        self.assertEqual(obs["status"], "ok")
        self.assertEqual(run.call_args.args[0], ["agy.exe", "usage", "--json"])
        self.assertEqual(run.call_args.kwargs["stdin"], subprocess.DEVNULL)

    def test_probe_codex_performs_stdio_rpc_handshake_and_skips_notifications(self):
        lines = [
            json.dumps({"id": 1, "result": {"userAgent": "Codex/0.1"}}) + "\n",
            json.dumps({"method": "skills/changed", "params": {}}) + "\n",
            json.dumps(CODEX_RPC_SAMPLE) + "\n",
        ]
        written = []

        class RecordingStdin(io.StringIO):
            def write(self, s):
                written.append(s)
                return super().write(s)

        sent = RecordingStdin()

        class FakeProc:
            def __init__(self):
                self.stdin = sent
                self.stdout = io.StringIO("".join(lines))
                self.terminated = False

            def poll(self):
                return 0 if self.terminated else None

            def terminate(self):
                self.terminated = True

            def kill(self):
                self.terminated = True

            def wait(self, timeout=None):
                return 0

        proc = FakeProc()
        with mock.patch.object(agent_usage.agent_tools, "executable", return_value="codex.exe"), \
             mock.patch.object(agent_usage.subprocess, "Popen", return_value=proc) as popen:
            obs = agent_usage.probe_codex()
        self.assertEqual(obs["status"], "ok")
        self.assertEqual(obs["primary"]["remainingPct"], 20)
        self.assertEqual(popen.call_args.args[0], ["codex.exe", "app-server", "--stdio"])
        self.assertTrue(proc.terminated)
        methods = [json.loads(line)["method"] for line in "".join(written).splitlines() if line.strip()]
        self.assertEqual(methods, ["initialize", "initialized", "account/rateLimits/read"])

    def test_probe_claude_runs_safe_stream_json_and_strips_nesting_env(self):
        fake = subprocess.CompletedProcess(["claude"], 0, stdout=CLAUDE_STREAM_SAMPLE, stderr="")
        fake_env = {
            "PATH": "C:\\Tools",
            "CLAUDECODE": "1",
            "CLAUDE_CODE_ENTRYPOINT": "cli",
            "CLAUDE_CODE_OAUTH_TOKEN": "keep-oauth",
            "LATCHCREW_AGENT": "G",
        }
        with mock.patch.dict(os.environ, fake_env, clear=True), \
             mock.patch.object(agent_usage.agent_tools, "executable", return_value="claude.exe"), \
             mock.patch.object(agent_usage.subprocess, "run", return_value=fake) as run:
            obs = agent_usage.probe_claude()
        self.assertEqual(obs["status"], "ok")
        self.assertEqual(obs["buckets"][0]["remainingPct"], 15)
        self.assertEqual(
            run.call_args.args[0],
            ["claude.exe", "-p", "/usage", "--no-session-persistence", "--safe-mode", "--output-format", "stream-json", "--verbose"],
        )
        self.assertEqual(run.call_args.kwargs["stdin"], subprocess.DEVNULL)
        passed_env = run.call_args.kwargs["env"]
        self.assertNotIn("CLAUDECODE", passed_env)
        self.assertNotIn("CLAUDE_CODE_ENTRYPOINT", passed_env)
        self.assertNotIn("LATCHCREW_AGENT", passed_env)
        self.assertEqual(passed_env.get("CLAUDE_CODE_OAUTH_TOKEN"), "keep-oauth")

    def test_probe_claude_retries_without_safe_mode_on_older_cli(self):
        bad = subprocess.CompletedProcess(["claude"], 1, stdout="", stderr="error: unknown option '--safe-mode'")
        good = subprocess.CompletedProcess(["claude"], 0, stdout=CLAUDE_STREAM_SAMPLE, stderr="")
        with mock.patch.object(agent_usage.agent_tools, "executable", return_value="claude.exe"), \
             mock.patch.object(agent_usage.subprocess, "run", side_effect=[bad, good]) as run:
            obs = agent_usage.probe_claude()
        self.assertEqual(obs["status"], "ok")
        self.assertEqual(run.call_count, 2)
        self.assertIn("--safe-mode", run.call_args_list[0].args[0])
        self.assertNotIn("--safe-mode", run.call_args_list[1].args[0])


class UsageTrackerTests(unittest.TestCase):
    def test_tracker_caches_per_provider_and_preserves_stale_data_on_refresh_failure(self):
        now = [100.0]
        calls = []

        def fake_probe(provider, cmd):
            calls.append(provider)
            if len(calls) == 1:
                return agent_usage.parse_agy_usage(AGY_SAMPLE, observed_at="2026-12-18T02:00:00Z")
            return agent_usage._unavailable(provider, "agy usage --json", "2026-12-18T02:10:00Z", "Temporary network error")

        tracker = agent_usage.UsageTracker(
            probe_fn=fake_probe,
            ttl_seconds=60,
            stale_seconds=120,
            clock=lambda: now[0],
        )

        # Cold start with auto off never spawns a probe synchronously.
        cold = tracker.snapshot_for_agent("G", ["agy", "-p", "{prompt}"])
        self.assertEqual(cold["status"], "unavailable")
        self.assertEqual(calls, [])

        # Unsupported provider never probes.
        grok = tracker.snapshot_for_agent("X", ["grok", "-p", "{prompt}"])
        self.assertEqual(grok["status"], "unsupported")
        self.assertEqual(calls, [])

        # Supported Claude seat cold start reports claude -p /usage source without synchronous probe.
        claude_cold = tracker.snapshot_for_agent("A", ["claude", "--model", "opus", "-p", "{prompt}"])
        self.assertEqual(claude_cold["status"], "unavailable")
        self.assertEqual(claude_cold["source"], "claude -p /usage")
        self.assertEqual(calls, [])

        # Refresh populates cache.
        started = tracker.refresh({"agy": ["agy", "-p", "{prompt}"]}, force=True)
        self.assertEqual(started, ["agy"])
        deadline = time.time() + 3
        while tracker.is_refreshing() and time.time() < deadline:
            time.sleep(0.01)

        fresh = tracker.snapshot_for_agent("G", ["agy", "--model", "claude-opus", "-p", "{prompt}"])
        self.assertEqual(fresh["status"], "ok")
        self.assertFalse(fresh["stale"])
        self.assertEqual(fresh["selectedGroup"], "Claude and GPT models")
        self.assertEqual(fresh["primary"]["remainingPct"], 25)

        # Second refresh fails -> keeps cached buckets but marks stale with error note.
        now[0] += 70
        tracker.refresh({"agy": ["agy", "-p", "{prompt}"]}, force=True)
        deadline = time.time() + 3
        while tracker.is_refreshing() and time.time() < deadline:
            time.sleep(0.01)
        stale = tracker.snapshot_for_agent("G", ["agy", "-p", "{prompt}"])
        self.assertEqual(stale["status"], "ok")
        self.assertTrue(stale["stale"])
        self.assertIn("Temporary network error", stale["note"])
        self.assertEqual(stale["primary"]["remainingPct"], 62)


class BridgeUsageIntegrationTests(unittest.TestCase):
    CORE = ROOT / "core"

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="lc-usage-bridge-"))
        for f in ("bus.py", "dispatch.py", "doctor.py", "align.py", "limits.py", "receipt_store.py", "party_names.py", "tasks.json"):
            src = self.CORE / f
            if src.is_file():
                shutil.copy2(src, self.tmp / f)
        (self.tmp / "names.json").write_text('{"A": "Ann", "S": "Ben", "G": "Gem", "R": "Sam"}', encoding="utf-8")
        cfg = {
            "agents": {
                "A": {"enabled": True, "cwd": str(self.tmp), "cmd": ["claude", "--model", "opus", "-p", "{prompt}"], "max_runs_per_hour": 10, "timeout_minutes": 25},
                "S": {"enabled": True, "cwd": str(self.tmp), "cmd": ["codex", "exec", "{prompt}"], "max_runs_per_hour": 6, "timeout_minutes": 20},
                "G": {"enabled": True, "cwd": str(self.tmp), "cmd": ["agy", "--model", "claude-sonnet", "-p", "{prompt}"], "max_runs_per_hour": 8, "timeout_minutes": 30},
                "P": {"enabled": True, "cwd": str(self.tmp), "cmd": ["copilot", "-p", "{prompt}"], "max_runs_per_hour": 4, "timeout_minutes": 15},
            }
        }
        (self.tmp / "agents.json").write_text(json.dumps(cfg), encoding="utf-8")
        for d in ("msgs", "claims", "state", "tasks", "Logs"):
            (self.tmp / d).mkdir()
        for mod in ("bus", "bus_actions", "receipt_store", "party_names", "dispatch", "doctor", "align", "limits"):
            sys.modules.pop(mod, None)
        self.bridge = BusBridge(self.tmp, readonly=False)

    def tearDown(self):
        if str(self.tmp) in sys.path:
            sys.path.remove(str(self.tmp))
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_snapshot_separates_provider_quota_run_cap_and_cooldown(self):
        now_str = time.strftime("%Y-%m-%d %H:%M:%SZ", time.gmtime(time.time() - 120))
        old_str = time.strftime("%Y-%m-%d %H:%M:%SZ", time.gmtime(time.time() - 7200))
        (self.tmp / "Logs" / "dispatch.log").write_text(
            f"{old_str} started Ben (pid 1) for U1\n"
            f"{now_str} started Ben (pid 2) for U2\n"
            f"{now_str} started Ben (pid 3) for U3\n"
            f"{now_str} started Gem (pid 4) for U4\n",
            encoding="utf-8",
        )
        until = time.time() + 1800
        (self.tmp / "state" / "A.pause").write_text(
            json.dumps({"kind": "limit", "until": until, "reason": "Rate limit hit"}),
            encoding="utf-8",
        )

        def fake_probe(provider, cmd):
            if provider == "claude":
                return agent_usage.parse_claude_usage(CLAUDE_STREAM_SAMPLE, observed_at="2026-12-18T03:50:00Z")
            if provider == "codex":
                return agent_usage.parse_codex_rate_limits(CODEX_RPC_SAMPLE, observed_at="2026-12-18T02:00:00Z")
            if provider == "agy":
                return agent_usage.parse_agy_usage(AGY_SAMPLE, observed_at="2026-12-18T02:00:00Z")
            if provider == "copilot":
                return agent_usage.parse_copilot_quota(COPILOT_SAMPLE, observed_at="2026-12-18T05:00:00Z")
            return agent_usage._unsupported(provider)

        self.bridge._usage = agent_usage.UsageTracker(probe_fn=fake_probe)
        res = self.bridge.refresh_usage(force=True)
        self.assertTrue(res["ok"])
        deadline = time.time() + 3
        while self.bridge._usage.is_refreshing() and time.time() < deadline:
            time.sleep(0.01)

        snap = self.bridge.get_snapshot()
        by_letter = {a["letter"]: a for a in snap["agents"]}
        self.assertIsNone(by_letter["R"]["usage"])

        # Claude: live quota via /usage (--model opus selects 5h 15% over Sonnet-only 5%), with cooldown & run cap separate.
        ann = by_letter["A"]["usage"]
        self.assertEqual(ann["status"], "ok")
        self.assertEqual(ann["source"], "claude -p /usage")
        self.assertEqual(ann["primary"]["id"], "claude-session")
        self.assertEqual(ann["primary"]["remainingPct"], 15)
        self.assertTrue(ann["cooldown"]["active"])
        self.assertEqual(ann["cooldown"]["kind"], "limit")
        self.assertEqual(ann["runCap"], {"used": 0, "limit": 10, "timeoutMinutes": 25, "reached": False})

        # Copilot: account entitlement from SDK, with a separate LatchCrew run cap.
        cop = by_letter["P"]["usage"]
        self.assertEqual(cop["status"], "ok")
        self.assertEqual(cop["primary"]["remainingPct"], 80)
        self.assertEqual(cop["source"], "copilot account.getQuota")
        self.assertEqual(cop["runCap"], {"used": 0, "limit": 4, "timeoutMinutes": 15, "reached": False})

        # Codex: 0% remaining quota is advisory only — no state/S.pause file created!
        ben = by_letter["S"]["usage"]
        self.assertEqual(ben["status"], "ok")
        self.assertEqual(ben["primary"]["remainingPct"], 20)
        self.assertEqual(min(b["remainingPct"] for b in ben["buckets"]), 0)
        self.assertEqual(ben["runCap"], {"used": 2, "limit": 6, "timeoutMinutes": 20, "reached": False})
        self.assertFalse(ben["cooldown"]["active"])
        self.assertFalse((self.tmp / "state" / "S.pause").exists())

        # Antigravity: model --model claude-sonnet matched 3P group (25%).
        gem = by_letter["G"]["usage"]
        self.assertEqual(gem["status"], "ok")
        self.assertEqual(gem["selectedGroup"], "Claude and GPT models")
        self.assertEqual(gem["primary"]["remainingPct"], 25)
        self.assertEqual(gem["runCap"]["used"], 1)

    def test_auto_refresh_runs_after_headless_agent_exits(self):
        probes = []

        def fake_probe(provider, cmd):
            probes.append(provider)
            return agent_usage.parse_agy_usage(AGY_SAMPLE, observed_at="2026-12-18T02:00:00Z")

        self.bridge._usage = agent_usage.UsageTracker(probe_fn=fake_probe)
        self.bridge._usage.enable_auto(True)
        self.bridge._prev_running = {"A": False, "S": False, "G": True, "P": False, "X": False}

        with mock.patch.object(self.bridge, "_running_map", return_value={"A": False, "S": False, "G": False, "P": False, "X": False}):
            self.bridge.get_snapshot()

        deadline = time.time() + 3
        while self.bridge._usage.is_refreshing() and time.time() < deadline:
            time.sleep(0.01)
        self.assertIn("agy", probes)

    def test_local_seat_stats_merge_api_probe_dispatch_log_and_unlimited_cap(self):
        key_file = self.tmp / "local.key"
        secret = "fixture-secret-token-should-never-leak"
        key_file.write_text(secret + "\n", encoding="utf-8")
        cfg_path = self.tmp / "agents.json"
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        cfg["agents"]["L"] = {
            "enabled": True,
            "cwd": str(self.tmp),
            "cmd": [
                "python",
                "core/local_agent.py",
                "--base-url",
                "http://127.0.0.1:8080/v1",
                "--key-file",
                str(key_file),
                "--model",
                "local/test-model-9b",
            ],
            "max_runs_per_hour": 0,
            "timeout_minutes": 15,
        }
        cfg_path.write_text(json.dumps(cfg), encoding="utf-8")

        now_ts = time.time()
        t_start = time.strftime("%Y-%m-%d %H:%M:%SZ", time.gmtime(now_ts - 90))
        t_exit = time.strftime("%Y-%m-%d %H:%M:%SZ", time.gmtime(now_ts - 45))
        (self.tmp / "logs" / "dispatch.log").write_text(
            f"{t_start} started Local (pid 101) for R1\n"
            f"{t_exit} Local exited (0)\n"
            f'{t_exit} run usage {{"agent": "Local", "ids": ["R1"], "tokens": 1420, "prompt_tokens": 980, "completion_tokens": 440, "tokens_per_second": 41.2, "request_ms": 620, "cost_usd": null}}\n',
            encoding="utf-8",
        )

        def fake_probe(provider, cmd):
            if provider == "local":
                return agent_usage.parse_local_api_status(
                    {"data": [{"id": "local/test-model-9b", "owned_by": "Local Engine"}, {"id": "local/other-7b", "owned_by": "Local Engine"}]},
                    {"ok": True, "lanes": {"local": {"label": "Local Engine", "loaded": "local/test-model-9b", "models": 2}}},
                    model="local/test-model-9b",
                    latency_ms=135.4,
                    observed_at="2026-12-18T05:00:00Z",
                )
            return agent_usage._unsupported(provider)

        self.bridge._usage = agent_usage.UsageTracker(probe_fn=fake_probe)
        res = self.bridge.refresh_usage("L", force=True)
        self.assertTrue(res["ok"])
        self.assertEqual(res["started"], ["local"])
        deadline = time.time() + 3
        while self.bridge._usage.is_refreshing() and time.time() < deadline:
            time.sleep(0.01)

        snap = self.bridge.get_snapshot()
        raw_snap = json.dumps(snap)
        self.assertNotIn(secret, raw_snap)
        self.assertNotIn(str(key_file), raw_snap)

        by_letter = {a["letter"]: a for a in snap["agents"]}
        loc = by_letter["L"]["usage"]
        self.assertEqual(loc["provider"], "local")
        self.assertEqual(loc["status"], "ok")
        self.assertEqual(loc["runCap"], {"used": 1, "limit": 0, "timeoutMinutes": 15, "reached": False})
        ls = loc["localStats"]
        self.assertTrue(ls["reachable"])
        self.assertEqual(ls["model"], "local/test-model-9b")
        self.assertEqual(ls["modelShort"], "test-model-9b")
        self.assertTrue(ls["modelAvailable"])
        self.assertTrue(ls["modelLoaded"])
        self.assertEqual(ls["modelCount"], 2)
        self.assertEqual(ls["backend"], "Local Engine")
        self.assertEqual(ls["pingMs"], 135)
        self.assertEqual(ls["lastRunMs"], 45000)
        self.assertEqual(ls["lastTokens"], 1420)
        self.assertEqual(ls["promptTokens"], 980)
        self.assertEqual(ls["completionTokens"], 440)
        self.assertEqual(ls["tokensLastHour"], 1420)
        self.assertEqual(ls["tokensPerSecond"], 41.2)
        self.assertEqual(ls["requestMs"], 620)

        # Adapter snapshot file (state/L.metrics.json) surfaces cached tokens and drops reasoning/secret fields.
        (self.tmp / "state" / "L.metrics.json").write_text(
            json.dumps({
                "observed_at": "2026-12-18T05:01:00Z",
                "model": "local/test-model-9b",
                "prompt_tokens": 1100,
                "completion_tokens": 500,
                "total_tokens": 1600,
                "prompt_tokens_details": {"cached_tokens": 256},
                "request_ms": 840,
                "tokens_per_second": 48.5,
                "requests": 3,
                "reasoning_content": "private-chain-of-thought-never-expose",
                "api_key": "never-expose-this-key",
            }),
            encoding="utf-8",
        )
        snap2 = self.bridge.get_snapshot()
        raw_snap2 = json.dumps(snap2)
        self.assertNotIn("private-chain-of-thought-never-expose", raw_snap2)
        self.assertNotIn("never-expose-this-key", raw_snap2)
        ls2 = {a["letter"]: a for a in snap2["agents"]}["L"]["usage"]["localStats"]
        self.assertEqual(ls2["lastTokens"], 1600)
        self.assertEqual(ls2["promptTokens"], 1100)
        self.assertEqual(ls2["completionTokens"], 500)
        self.assertEqual(ls2["cachedTokens"], 256)
        self.assertEqual(ls2["requestMs"], 840)
        self.assertEqual(ls2["tokensPerSecond"], 48.5)
        self.assertEqual(ls2["requests"], 3)
        self.assertEqual(ls2["lastRunMs"], 45000)

        # Zero cached tokens are omitted so UI never renders noisy "0 cached" pills.
        (self.tmp / "state" / "L.metrics.json").write_text(
            json.dumps({"observed_at": "2026-12-18T05:02:00Z", "total_tokens": 900, "cached_tokens": 0}),
            encoding="utf-8",
        )
        snap3 = self.bridge.get_snapshot()
        ls3 = {a["letter"]: a for a in snap3["agents"]}["L"]["usage"]["localStats"]
        self.assertEqual(ls3["lastTokens"], 900)
        self.assertNotIn("cachedTokens", ls3)


class LocalApiProbeTests(unittest.TestCase):
    def test_parse_local_api_status_generic_models_and_health_variants(self):
        generic = agent_usage.parse_local_api_status(
            {"data": [{"id": "local/test-model-9b", "owned_by": "OpenAI-Compat", "context_length": 32768}]},
            None,
            model="local/test-model-9b",
            latency_ms=42.7,
            observed_at="2026-12-18T05:00:00Z",
        )
        self.assertEqual(generic["status"], "ok")
        self.assertEqual(generic["source"], "local API /models")
        ls = generic["localStats"]
        self.assertTrue(ls["reachable"])
        self.assertTrue(ls["modelAvailable"])
        self.assertNotIn("modelLoaded", ls)
        self.assertEqual(ls["contextLength"], 32768)
        self.assertEqual(ls["pingMs"], 43)

        standby = agent_usage.parse_local_api_status(
            {"data": [{"id": "local/test-model-9b"}, {"id": "local/other-7b"}]},
            {"ok": True, "lanes": {"local": {"label": "Local Engine", "loaded": "local/other-7b", "models": 2}}},
            model="local/test-model-9b",
            latency_ms=110,
            observed_at="2026-12-18T05:00:00Z",
        )
        self.assertEqual(standby["source"], "local API /models + /lu/v1/health")
        self.assertFalse(standby["localStats"]["modelLoaded"])
        self.assertEqual(standby["localStats"]["loadedModel"], "local/other-7b")

        missing = agent_usage.parse_local_api_status(
            {"data": [{"id": "local/other-7b"}]},
            None,
            model="local/test-model-9b",
            observed_at="2026-12-18T05:00:00Z",
        )
        self.assertFalse(missing["localStats"]["modelAvailable"])
        self.assertIn("not returned by /models", missing["note"])

    def test_probe_local_loopback_auth_health_and_secret_redaction(self):
        secret = "unit-test-bearer-secret-999"
        seen_auth: list[str] = []
        state = {"require_auth": True, "serve_health": True}

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                pass

            def do_GET(self):
                auth = self.headers.get("Authorization", "")
                seen_auth.append(auth)
                if state["require_auth"] and auth != f"Bearer {secret}":
                    self.send_response(401)
                    self.end_headers()
                    self.wfile.write(b'{"error":{"message":"invalid_api_key"}}')
                    return
                if self.path == "/v1/models":
                    payload = {"object": "list", "data": [{"id": "local/test-model-9b", "owned_by": "Local Engine"}]}
                    body = json.dumps(payload).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if self.path == "/lu/v1/health" and state["serve_health"]:
                    payload = {"ok": True, "lanes": {"local": {"label": "Local Engine", "loaded": "local/test-model-9b", "models": 1}}}
                    body = json.dumps(payload).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(body)
                    return
                self.send_response(404)
                self.end_headers()
                self.wfile.write(b'{"error":{"message":"not found"}}')

        server = HTTPServer(("127.0.0.1", 0), Handler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with tempfile.TemporaryDirectory() as tmpdir:
                key_path = Path(tmpdir) / "api.key"
                key_path.write_text(secret + "\n", encoding="utf-8")
                cmd = [
                    "python", "core/local_agent.py",
                    "--base-url", f"http://127.0.0.1:{port}/v1",
                    "--key-file", str(key_path),
                    "--model", "local/test-model-9b",
                ]
                obs = agent_usage.probe_local(cmd, timeout=5)
                raw = json.dumps(obs)
                self.assertEqual(obs["status"], "ok")
                self.assertTrue(obs["localStats"]["modelLoaded"])
                self.assertEqual(obs["localStats"]["modelCount"], 1)
                self.assertNotIn(secret, raw)
                self.assertNotIn(str(key_path), raw)
                self.assertTrue(all(h == f"Bearer {secret}" for h in seen_auth))

                # Generic OpenAI-compatible server without /lu/v1/health still succeeds.
                state["serve_health"] = False
                obs_generic = agent_usage.probe_local(cmd, timeout=5)
                self.assertEqual(obs_generic["status"], "ok")
                self.assertEqual(obs_generic["source"], "local API /models")
                self.assertNotIn("modelLoaded", obs_generic["localStats"])

                # Auth failure never leaks key or key-file path.
                bad_key = Path(tmpdir) / "bad.key"
                bad_key.write_text("wrong-secret-token\n", encoding="utf-8")
                bad_cmd = [
                    "python", "core/local_agent.py",
                    "--base-url", f"http://127.0.0.1:{port}/v1",
                    "--key-file", str(bad_key),
                    "--model", "local/test-model-9b",
                ]
                obs_401 = agent_usage.probe_local(bad_cmd, timeout=5)
                raw_401 = json.dumps(obs_401)
                self.assertEqual(obs_401["status"], "unavailable")
                self.assertIn("401", obs_401["note"])
                self.assertNotIn("wrong-secret-token", raw_401)
                self.assertNotIn(str(bad_key), raw_401)

                # Non-loopback URL is rejected before any HTTP call.
                remote_obs = agent_usage.probe_local([
                    "python", "core/local_agent.py",
                    "--base-url", "http://example.com/v1",
                    "--key-file", str(key_path),
                    "--model", "local/test-model-9b",
                ], timeout=5)
                self.assertEqual(remote_obs["status"], "unavailable")
                self.assertIn("loopback", remote_obs["note"].lower())
                self.assertNotIn(secret, json.dumps(remote_obs))
        finally:
            server.shutdown()
            server.server_close()


NODE_USAGE_HARNESS = r"""
const fs = require("fs");
const vm = require("vm");

const [appJsPath, htmlPath] = process.argv.slice(-2);
const html = fs.readFileSync(htmlPath, "utf8");
const appCode = fs.readFileSync(appJsPath, "utf8");

function makeClassList(initial = "") {
  const set = new Set(String(initial || "").split(/\s+/).filter(Boolean));
  return {
    add(...cls) { cls.forEach((c) => { if (c) set.add(c); }); },
    remove(...cls) { cls.forEach((c) => set.delete(c)); },
    toggle(c, force) {
      if (force === undefined) {
        if (set.has(c)) { set.delete(c); return false; }
        set.add(c); return true;
      }
      if (force) set.add(c); else set.delete(c);
      return Boolean(force);
    },
    contains(c) { return set.has(c); },
    toString() { return Array.from(set).join(" "); },
  };
}

function makeEl(id = "", tag = "div", initClass = "", hidden = false) {
  const listeners = {};
  const classList = makeClassList(initClass);
  const el = {
    id,
    tagName: tag.toUpperCase(),
    hidden: Boolean(hidden),
    disabled: false,
    textContent: "",
    innerHTML: "",
    value: "",
    title: "",
    placeholder: "",
    dataset: {},
    style: {},
    classList,
    get className() { return classList.toString(); },
    set className(v) { el.classList = makeClassList(v); },
    setAttribute() {},
    getAttribute() { return ""; },
    addEventListener(ev, fn) { (listeners[ev] = listeners[ev] || []).push(fn); },
    dispatch(ev, extra = {}) {
      const event = { target: el, preventDefault() {}, stopPropagation() {}, ...extra };
      for (const fn of (listeners[ev] || [])) fn(event);
    },
    click() { if (!el.disabled) el.dispatch("click"); },
    focus() {},
    select() {},
    scrollIntoView() {},
    querySelectorAll() { return []; },
    querySelector() { return null; },
    closest() { return null; },
  };
  return el;
}

const elements = new Map();
const idRe = /<([a-z0-9]+)([^>]*\bid="([^"]+)"[^>]*)>/gi;
let m;
while ((m = idRe.exec(html)) !== null) {
  const clsMatch = /\bclass="([^"]*)"/i.exec(m[2]);
  const isHidden = /\bhidden\b/i.test(m[2]);
  elements.set(m[3], makeEl(m[3], m[1], clsMatch ? clsMatch[1] : "", isHidden));
}

const staticSnap = {
  busDir: "C:/Example/bus",
  readonly: false,
  dispatcher: { running: true, paused: false, warn: "" },
  updater: { configured: true, current_version: "9.1.1", phase: "up_to_date" },
  usageMeta: { refreshing: false, auto: true, supportedProviders: ["claude", "codex", "agy", "copilot", "local"] },
  shownAgents: ["A", "S", "G", "P", "L"],
  parties: {
    A: { name: "Ann", color: "#F59E0B", icon: "◆" },
    S: { name: "Ben", color: "#38BDF8", icon: "▲" },
    G: { name: "Gem", color: "#A855F7", icon: "●" },
    P: { name: "Copilot", color: "#EC4899", icon: "■" },
    X: { name: "Grok", color: "#64748B", icon: "✚" },
    L: { name: "Local", color: "#64748B", icon: "◉" },
    R: { name: "Sam", color: "#22C55E", icon: "★" },
    D: { name: "Dispatcher", color: "#94A3B8", icon: "◇" },
  },
  agents: [
    {
      letter: "A", name: "Ann", role: "Claude Code", color: "#F59E0B", icon: "◆",
      running: false, state: "limited", stateLabel: "LIMITED 12:30 AM", session: "cli",
      status: "", alert: "Usage limit until 12:30 AM", alertKind: "warn", minsAgo: 4,
      usage: {
        provider: "claude", status: "ok", source: "claude -p /usage", observedAt: "2026-12-18T03:50:00Z", stale: false, refreshing: false,
        plan: "", selectedGroup: "Claude Code",
        primary: { id: "claude-session", label: "5h", name: "Current Session", window: "5h", remainingPct: 15, usedPct: 85, resetsAt: "2026-12-18T05:30:00Z" },
        buckets: [
          { id: "claude-session", label: "5h", name: "Current Session", window: "5h", remainingPct: 15, usedPct: 85, resetsAt: "2026-12-18T05:30:00Z" },
          { id: "claude-weekly-all", label: "7d", name: "Weekly (All Models)", window: "weekly", remainingPct: 60, usedPct: 40, resetsAt: "2026-12-21T21:00:00Z" },
        ],
        groups: [{ name: "Claude Code", buckets: [
          { id: "claude-session", label: "5h", name: "Current Session", window: "5h", remainingPct: 15, usedPct: 85, resetsAt: "2026-12-18T05:30:00Z" },
        ] }],
        runCap: { used: 3, limit: 12, timeoutMinutes: 30, reached: false },
        cooldown: { active: true, kind: "limit", until: "2026-12-18T05:30:00Z", untilLocal: "12:30 AM", reason: "limit hit" },
      },
    },
    {
      letter: "S", name: "Ben", role: "Codex", color: "#38BDF8", icon: "▲",
      running: false, state: "idle", stateLabel: "SEEN 2m", session: "cli",
      status: "Ready", alert: "", alertKind: "", minsAgo: 2,
      usage: {
        provider: "codex", status: "ok", source: "codex app-server", observedAt: "2026-12-18T02:00:00Z",
        stale: true, refreshing: false, plan: "Plus", selectedGroup: "Codex",
        primary: { id: "codex-secondary", label: "7d", name: "Weekly Window", window: "weekly", remainingPct: 0, usedPct: 100, resetsAt: "2026-12-22T20:19:18Z" },
        buckets: [
          { id: "codex-primary", label: "5h", name: "5h Window", window: "5h", remainingPct: 4, usedPct: 96, resetsAt: "2026-12-18T05:43:26Z" },
          { id: "codex-secondary", label: "7d", name: "Weekly Window", window: "weekly", remainingPct: 0, usedPct: 100, resetsAt: "2026-12-22T20:19:18Z" },
        ],
        groups: [{ name: "Codex", buckets: [{ id: "codex-secondary", label: "7d", name: "Weekly Window", window: "weekly", remainingPct: 0, usedPct: 100, resetsAt: "2026-12-22T20:19:18Z" }] }],
        runCap: { used: 6, limit: 6, timeoutMinutes: 20, reached: true },
        cooldown: { active: false, kind: "", until: "", untilLocal: "", reason: "" },
      },
    },
    {
      letter: "G", name: "Gem", role: "Antigravity", color: "#A855F7", icon: "●",
      running: true, state: "running", stateLabel: "RUNNING", session: "cli",
      status: "Working", alert: "", alertKind: "", minsAgo: 0,
      usage: {
        provider: "agy", status: "ok", source: "agy usage --json", observedAt: "2026-12-18T02:00:00Z",
        stale: false, refreshing: false, plan: "", selectedGroup: "Gemini Models",
        primary: { id: "gemini-5h", label: "5h", name: "Five Hour Limit Remaining", window: "5h", remainingPct: 89, usedPct: 11, resetsAt: "2026-12-18T05:45:31Z" },
        buckets: [
          { id: "gemini-5h", label: "5h", name: "Five Hour Limit Remaining", window: "5h", remainingPct: 89, usedPct: 11, resetsAt: "2026-12-18T05:45:31Z" },
          { id: "gemini-weekly", label: "7d", name: "Weekly Limit Remaining", window: "weekly", remainingPct: 94, usedPct: 6, resetsAt: "2026-12-25T00:04:47Z" },
        ],
        groups: [{ name: "Gemini Models", buckets: [{ id: "gemini-5h", label: "5h", name: "Five Hour Limit Remaining", window: "5h", remainingPct: 89, usedPct: 11, resetsAt: "2026-12-18T05:45:31Z" }] }],
        runCap: { used: 1, limit: 12, timeoutMinutes: 30, reached: false },
        cooldown: { active: false, kind: "", until: "", untilLocal: "", reason: "" },
      },
    },
    {
      letter: "P", name: "Copilot", role: "GitHub Copilot", color: "#EC4899", icon: "■",
      running: false, state: "idle", stateLabel: "SEEN 5m", session: "cli",
      status: "Ready", alert: "", alertKind: "", minsAgo: 5,
      usage: {
        provider: "copilot", status: "ok", source: "copilot account.getQuota", observedAt: "2026-12-18T05:00:00Z", stale: false, refreshing: false,
        selectedGroup: "Chat", summary: "", note: "Account entitlement only.",
        primary: { id: "copilot-chat", label: "plan", name: "Chat plan quota", window: "plan", remainingPct: 80, usedPct: 20, resetsAt: "2027-01-01T00:00:00Z" },
        buckets: [{ id: "copilot-chat", label: "plan", name: "Chat plan quota", window: "plan", remainingPct: 80, usedPct: 20, resetsAt: "2027-01-01T00:00:00Z" }],
        groups: [{ name: "Chat", buckets: [{ id: "copilot-chat", label: "plan", name: "Chat plan quota", window: "plan", remainingPct: 80, usedPct: 20, resetsAt: "2027-01-01T00:00:00Z", description: "40/200 AI credits used" }] }],
        runCap: { used: 0, limit: 12, timeoutMinutes: 30, reached: false },
        cooldown: { active: false, kind: "", until: "", untilLocal: "", reason: "" },
      },
    },
    {
      letter: "L", name: "Local", role: "Local API (experimental)", color: "#64748B", icon: "◉",
      running: false, state: "idle", stateLabel: "SEEN 3m", session: "cli",
      status: "Answered 1 of 1 assigned items", alert: "", alertKind: "", minsAgo: 3,
      usage: {
        provider: "local", status: "ok", source: "local API /models + /lu/v1/health",
        observedAt: "2026-12-18T05:00:00Z", stale: false, refreshing: false,
        model: "local/test-model-9b", selectedGroup: "Local Engine",
        primary: null, buckets: [], groups: [],
        summary: "test-model-9b loaded · 6 models", note: "",
        localStats: {
          reachable: true, model: "local/test-model-9b", modelShort: "test-model-9b",
          modelAvailable: true, modelLoaded: true, loadedModel: "local/test-model-9b",
          modelCount: 6, backend: "Local Engine", pingMs: 140,
          lastRunMs: 45000, lastTokens: 1420, promptTokens: 980, completionTokens: 440,
          cachedTokens: 256, tokensLastHour: 2800, tokensPerSecond: 41.2, requests: 2,
        },
        runCap: { used: 6, limit: 0, timeoutMinutes: 15, reached: false },
        cooldown: { active: false, kind: "", until: "", untilLocal: "", reason: "" },
      },
    },
    {
      letter: "R", name: "Sam", role: "Owner", color: "#22C55E", icon: "★",
      running: false, state: "live", stateLabel: "LIVE · 0m", session: "", status: "", alert: "", alertKind: "", minsAgo: 0,
      usage: null,
    },
  ],
  needs: [], openAsks: [], checklists: [], claims: [], tasks: [], topics: [], messages: [], threads: [], totalMessages: 0,
  runs: { A: [], S: [], G: [], P: [], X: [] },
  doctor: { running: false, ran: false, lines: [] },
};

const document = {
  hidden: false,
  documentElement: { dataset: {} },
  getElementById(id) {
    if (!elements.has(id)) elements.set(id, makeEl(id));
    return elements.get(id);
  },
  querySelector(sel) {
    if (sel === ".quick-bar") return makeEl("quick-bar");
    return null;
  },
  querySelectorAll() { return []; },
  addEventListener() {},
};

const sandbox = {
  window: { __STATIC_SNAPSHOT__: staticSnap, addEventListener() {} },
  document,
  localStorage: { getItem() { return null; }, setItem() {} },
  Intl,
  Date,
  setTimeout,
  clearTimeout,
  setInterval() { return 1; },
  clearInterval() {},
  console,
  Promise,
  Set,
  Map,
  Array,
  Object,
  Number,
  String,
  Boolean,
  JSON,
  Math,
  RegExp,
};
sandbox.globalThis = sandbox;
vm.runInNewContext(appCode, sandbox, { filename: appJsPath });

const gridHtml = elements.get("agent-grid").innerHTML;
elements.get("btn-usage-open").click();
const modalHidden = elements.get("usage-modal").hidden;
const modalHtml = elements.get("usage-modal-body").innerHTML;

console.log(JSON.stringify({ gridHtml, modalHidden, modalHtml }));
"""


class UsageUiTests(unittest.TestCase):
    def test_usage_ui_markup_and_theme_parity(self):
        html = (ROOT / "ui" / "index.html").read_text(encoding="utf-8")
        css = (ROOT / "ui" / "style.css").read_text(encoding="utf-8")
        for el_id in ("btn-usage-open", "btn-usage-refresh", "usage-modal", "usage-modal-body", "btn-usage-modal-refresh"):
            self.assertIn(f'id="{el_id}"', html)
        self.assertIn('html[data-theme="light"] .seat-usage', css)
        self.assertIn('html[data-theme="xp"] .seat-usage', css)
        self.assertIn("font-variant-numeric: tabular-nums", css)

    @unittest.skipUnless(shutil.which("node"), "Node.js not installed")
    def test_app_js_renders_seat_usage_runcap_and_modal(self):
        res = subprocess.run(
            ["node", "-e", NODE_USAGE_HARNESS, str(ROOT / "ui" / "app.js"), str(ROOT / "ui" / "index.html")],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
            timeout=15,
        )
        data = json.loads(res.stdout)
        grid = data["gridHtml"]
        self.assertIn("80% left", grid)
        self.assertIn("15% left", grid)
        self.assertIn("7d 60% left", grid)
        self.assertIn("usage-sec is-low", grid)
        self.assertIn("89%", grid)
        self.assertIn("stale", grid)
        self.assertIn("6/6h", grid)
        self.assertIn("is-reached", grid)
        self.assertIn("3/12h", grid)
        # Local card shows compact API-backed stats and renders zero run cap as unlimited.
        self.assertIn("test-model-9b", grid)
        self.assertIn("local-stat-tag is-ok\">loaded<", grid)
        self.assertIn("1.4k tok", grid)
        self.assertIn("256 cached", grid)
        self.assertIn("~41.2 tok/s", grid)
        self.assertIn("last 45s", grid)
        self.assertIn("6/∞h", grid)
        self.assertIn("is-unlimited", grid)

        self.assertFalse(data["modalHidden"])
        modal = data["modalHtml"]
        self.assertIn("Provider Quota", modal)
        self.assertIn("Local API", modal)
        self.assertIn("Reachable · model loaded", modal)
        self.assertIn("Local Engine", modal)
        self.assertIn("256 cached", modal)
        self.assertIn("~41.2 tok/s", modal)
        self.assertIn("6 runs · unlimited", modal)
        self.assertIn("LatchCrew Run Cap", modal)
        self.assertIn("Dispatcher Cooldown", modal)
        self.assertIn("Plus", modal)
        self.assertIn("claude -p /usage", modal)
        self.assertIn("Limited until 12:30 AM", modal)
        self.assertIn("copilot account.getQuota", modal)
        self.assertIn("Chat plan quota", modal)
        self.assertIn("40/200 AI credits used", modal)


if __name__ == "__main__":
    unittest.main(verbosity=2)
