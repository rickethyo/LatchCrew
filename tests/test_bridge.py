#!/usr/bin/env python3
"""Unit tests for the desktop bridge.py on an isolated copy of a live bus."""
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

DESKTOP_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(DESKTOP_DIR))

from bridge import BusBridge, resolve_bus_dir


class BridgeTests(unittest.TestCase):
    CORE = DESKTOP_DIR / "core"   # never the installed bus, which changes under the tests

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="busdesk-test-"))
        for f in ("bus.py", "dispatch.py", "doctor.py", "align.py", "limits.py", "receipt_store.py", "party_names.py",
                  "work_evidence.py", "tasks.json"):
            src = self.CORE / f
            if src.is_file():
                shutil.copy2(src, self.tmp / f)
        (self.tmp / "agents.json").write_text('{"agents": {}}', encoding="utf-8")
        (self.tmp / "names.json").write_text('{"A": "Ann", "S": "Ben", "G": "Gemini", "R": "Sam"}', encoding="utf-8")
        for d in ("msgs", "claims", "state", "tasks"):
            (self.tmp / d).mkdir()
        # Reset bus modules so bridge binds to self.tmp
        for mod in list(sys.modules):
            if mod in ("bus", "bus_actions", "receipt_store", "party_names", "dispatch", "doctor", "align", "limits"):
                del sys.modules[mod]
        self.bridge = BusBridge(self.tmp, readonly=False)
        os.environ["LATCHCREW_AGENT"] = "S"
        self.s1 = self.bridge._bus.post("S", "Sam", "ask", "Approve merge of PR 401?")
        self.s2 = self.bridge._bus.post("S", "Sam", "ask", "Keep ExampleProject bezel glow subtle?")
        os.environ.pop("LATCHCREW_AGENT")

    def tearDown(self):
        if str(self.tmp) in sys.path:
            sys.path.remove(str(self.tmp))
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_running_session_survives_dispatcher_restart(self):
        from unittest.mock import patch
        import time
        state = self.tmp / "state" / "G.session.json"
        for expires, alive, expected in [(time.time() + 60, True, True),
                                         (time.time() + 60, False, False),
                                         (0, True, False)]:
            state.write_text(json.dumps({"id": "surviving-run", "pid": 1234,
                                         "expires": expires}))
            with patch.object(self.bridge, "_dispatcher_on", return_value=True):
                with patch.object(self.bridge._dispatch, "alive", return_value=alive):
                    self.assertEqual(self.bridge._running_map()["G"], expected)

    def test_logged_run_checks_process_liveness(self):
        from unittest.mock import patch
        log = self.tmp / "logs" / "dispatch.log"
        log.parent.mkdir(exist_ok=True)
        log.write_text("2026-01-01 00:00:00Z started Gemini (pid 1234) for R1\n")
        for alive in (False, True):
            with patch.object(self.bridge, "_dispatcher_on", return_value=True), patch.object(self.bridge._dispatch, "alive", return_value=alive):
                self.assertEqual(self.bridge._running_map()["G"], alive)

    def test_work_running_state_follows_live_dispatch_ids(self):
        from unittest.mock import patch
        bus = self.bridge._bus
        first = bus.post("R", "Gemini", "handoff", "Work on the first report")
        second = bus.post("R", "Gemini", "handoff", "Work on the second report")
        third = bus.post("R", "Ann", "handoff", "Work on the third report")
        log = self.tmp / "logs" / "dispatch.log"
        log.parent.mkdir(exist_ok=True)
        log.write_text(f"2026-01-01 00:00:00Z started Gemini (pid 1234) for {second} [reactive]\n"
                       f"2026-01-01 00:00:01Z started Ann (pid 2345) for {third}\n", encoding="utf-8")

        with patch.object(self.bridge, "_dispatcher_on", return_value=True), \
                patch.object(self.bridge._dispatch, "alive", side_effect=lambda pid: pid == 1234):
            states = {i["id"]: i["state"] for i in self.bridge.get_snapshot()["workItems"]}
        self.assertEqual((states[first], states[second], states[third]), ("active", "running", "active"))

    def test_hidden_work_preserves_open_questions_and_history(self):
        bus = self.bridge._bus
        bus.post("R", "all", "fyi", "Closing request", re_=self.s1, closes=self.s1)
        hidden = self.tmp / "state" / "feed-hidden.json"
        hidden.write_text(json.dumps([self.s1, self.s2]))
        ids = {item["id"] for item in self.bridge.get_snapshot()["workItems"]}
        self.assertNotIn(self.s1, ids)
        self.assertIn(self.s2, ids)
        self.assertIn(self.s1, {m.id for m in bus.load()})
        hidden.write_text("[]")
        self.assertIn(self.s1, {item["id"] for item in self.bridge.get_snapshot()["workItems"]})

    def test_snapshot_exposes_sync_progress_and_detects_interrupted_run(self):
        from unittest.mock import patch
        path = self.tmp / "state" / "sync-progress.json"
        self.assertEqual(self.bridge.get_snapshot()["sync"], {})
        path.write_text(json.dumps({"phase": "running", "pid": 1234, "current": "repo-a",
                                    "completed": 1, "total": 2, "rows": []}))
        with patch.object(self.bridge._dispatch, "alive", return_value=True):
            self.assertEqual(self.bridge.get_snapshot()["sync"]["current"], "repo-a")
        with patch.object(self.bridge._dispatch, "alive", return_value=False):
            self.assertEqual(self.bridge.get_snapshot()["sync"]["phase"], "failed")
        for malformed in ("invalid", "[]"):
            path.write_text(malformed)
            self.assertEqual(self.bridge.get_snapshot()["sync"], {})

    def test_work_resolution_closes_questions_preserves_evidence_and_reopens(self):
        for outcome in ("released", "not_pursuing", "informational"):
            result = self.bridge.resolve_work(self.s1, outcome)
            self.assertTrue(result["ok"], result)
            item = next(i for i in self.bridge.get_snapshot()["workItems"] if i["id"] == self.s1)
            self.assertEqual(item["resolution"]["outcome"], outcome)
            self.assertEqual(item["openAsks"], [])
            self.assertNotEqual(item["released"], "verified")
            self.assertIn(self.s1, {m.id for m in self.bridge._bus.load()})
        self.assertTrue(self.bridge.resolve_work(self.s1, "")["ok"])
        item = next(i for i in self.bridge.get_snapshot()["workItems"] if i["id"] == self.s1)
        self.assertEqual(item["resolution"], {})
        self.assertFalse(self.bridge.resolve_work(self.s1, "invalid")["ok"])
        self.assertFalse(self.bridge.resolve_work("S999999", "released")["ok"])
        self.bridge.readonly = True
        self.assertFalse(self.bridge.resolve_work(self.s1, "released")["ok"])

    def test_new_open_question_resurfaces_resolved_work(self):
        self.assertTrue(self.bridge.resolve_work(self.s1, "informational")["ok"])
        self.bridge._bus.post("R", self.bridge._bus.NAMES["S"], "ask", "Follow up on this work", re_=self.s1)
        item = next(i for i in self.bridge.get_snapshot()["workItems"] if i["id"] == self.s1)
        self.assertTrue(item["openAsks"])
        self.assertEqual(item["resolution"], {})
        self.assertTrue(self.bridge.resolve_work(self.s1, "not_pursuing")["ok"])
        self.bridge._bus.post("R", self.bridge._bus.NAMES["S"], "handoff", "New work for this thread",
                              re_=self.s1, extra={"purpose": "work"})
        item = next(i for i in self.bridge.get_snapshot()["workItems"] if i["id"] == self.s1)
        self.assertEqual(item["resolution"], {})


    def test_assigning_work_creates_named_handoff_and_owner(self):
        from unittest.mock import patch
        with patch.object(self.bridge, "_configured_agents_map", return_value={"S": {"enabled": True}, "G": {"enabled": False}}):
            self.assertFalse(self.bridge.assign_work(self.s1, "G")["ok"])
            self.assertFalse(self.bridge.assign_work(self.s1, "R")["ok"])
            result = self.bridge.assign_work(self.s1, "S")
            self.assertTrue(result["ok"], result)
            item = next(i for i in self.bridge.get_snapshot()["workItems"] if i["id"] == self.s1)
            self.assertEqual(item["owner"], "S")
            agents = {a["letter"]: a for a in self.bridge.get_snapshot()["agents"]}
            self.assertTrue(agents["S"]["canLead"])
            self.assertFalse(agents["R"]["canLead"])
            self.assertEqual(item["openAsks"], [])
            handoff = next(m for m in reversed(self.bridge._bus.load()) if m.kind == "handoff")
            self.assertEqual(handoff.to, [self.bridge._bus.NAMES["S"]])
            self.assertEqual(handoff.fields["purpose"], "work")
            self.bridge.readonly = True
            self.assertFalse(self.bridge.assign_work(self.s1, "S")["ok"])

    def test_snapshot_is_json_serializable(self):
        snap = self.bridge.get_snapshot()
        encoded = json.dumps(snap)
        self.assertIn(self.s1, encoded)
        self.assertEqual(len(snap["agents"]), 4)
        self.assertEqual(len(snap["needs"]), 2)
        self.assertEqual(len(snap["messages"]), 2)

    def test_settings_menu_reads_and_guards_saves(self):
        data = self.bridge.get_settings()
        self.assertTrue(data["ok"])
        json.dumps(data)
        self.assertEqual(data["names"]["R"], "Sam")
        self.assertFalse(data["namesLocked"])
        self.assertEqual(data["sync"]["lastRun"], "")
        res = self.bridge.save_settings({"names": {"R": "Pat"}}, data["sha256"])
        self.assertTrue(res["ok"], res)
        self.assertEqual(self.bridge._bus.NAMES["R"], "Pat")
        self.assertEqual(self.bridge._bus.L("Sam"), "R")
        self.bridge.readonly = True
        self.assertFalse(self.bridge.save_settings({"timing": {"poll_seconds": 30}})["ok"])

    def test_reply_picker_and_explicit_close(self):
        chk = self.bridge.check_reply_needed("@ben yes, keep it subtle")
        self.assertTrue(chk["needsPicker"])
        self.assertEqual(len(chk["asks"]), 2)
        res = self.bridge.send_explicit_reply("S", "ask", "Yes, keep it subtle", [self.s2])
        self.assertTrue(res["ok"])
        snap = self.bridge.get_snapshot()
        self.assertEqual([n["id"] for n in snap["needs"]], [self.s1])

    def test_structured_approval_closes_matching_ask(self):
        ctx = self.bridge.approval_context("S")
        self.assertEqual(ctx["matchingAsk"]["S"]["id"], self.s1)
        res = self.bridge.send_approval("S", "merge", "PR 401", 8, self.s1)
        self.assertTrue(res["ok"])
        detail = self.bridge.get_detail(f"msg:{res['id']}")
        self.assertTrue(len(detail["history"]) >= 1)

    def last(self):
        return self.bridge._bus.load()[-1]

    def test_js_sees_only_the_api_methods(self):
        """pywebview exposes public attributes to JavaScript, so modules and paths must be private."""
        public = {n for n in vars(self.bridge) if not n.startswith("_")}
        self.assertEqual(public, {"readonly"})

    def test_chain_with_at_agent_does_not_open_the_picker(self):
        for line in ("@ben hold on ; /open", "@ben hold on && /open"):
            self.assertFalse(self.bridge.check_reply_needed(line)["needsPicker"], line)

    def test_typed_approval_is_scoped_and_closes_the_approval_ask(self):
        for line in ("/approve @ben merge PR 401", "@ben /approve merge PR 402"):
            res = self.bridge.run_command(line)
            self.assertTrue(res["ok"], res)
            m = self.last()
            self.assertEqual((m.kind, m.fields.get("action")), ("approve", "merge"))
            self.assertTrue(m.fields.get("target") and m.fields.get("expires"))
        self.assertEqual([n["id"] for n in self.bridge.get_snapshot()["needs"]], [self.s2])

    def test_vague_approval_posts_nothing(self):
        n = len(self.bridge._bus.load())
        for line in ("/approve @ben looks good", "/approve @ben", "/approve merge PR 1", "@ben /approve"):
            res = self.bridge.run_command(line)
            self.assertFalse(res["ok"], line)
            self.assertIn("openApprove", res)
        self.assertEqual(len(self.bridge._bus.load()), n)

    def test_failed_commands_report_failure(self):
        for line in ("/nonsense", "/close", "/reply A99 hi", "/nonsense && /open"):
            self.assertFalse(self.bridge.run_command(line)["ok"], line)
        self.assertTrue(self.bridge.run_command("/open")["ok"])

    def test_chain_runs_each_command(self):
        res = self.bridge.run_command(f"/close {self.s2} ; /open")
        self.assertTrue(res["ok"], res)
        self.assertEqual([n["id"] for n in self.bridge.get_snapshot()["needs"]], [self.s1])

    def test_dispatcher_buttons_use_the_controller(self):
        calls = []

        class Fake:
            def start(self): calls.append("start"); return {"ok": True}
            def toggle_pause(self): calls.append("pause"); return {"ok": True}

        self.bridge._lifecycle = Fake()
        self.bridge.launch_dispatcher()
        self.bridge.toggle_dispatcher_pause()
        self.bridge.readonly = True
        self.assertFalse(self.bridge.launch_dispatcher()["ok"])
        self.assertFalse(self.bridge.toggle_dispatcher_pause()["ok"])
        self.assertEqual(calls, ["start", "pause"])

    def test_pause_toggles_the_shared_flag(self):
        for paused in (True, False):
            self.assertEqual(self.bridge.toggle_dispatcher_pause()["paused"], paused)
            self.assertEqual(self.bridge.get_snapshot()["dispatcher"]["paused"], paused)

    def test_a_wrong_bus_dir_never_falls_back_to_the_live_bus(self):
        self.assertEqual(resolve_bus_dir(str(self.tmp)), self.tmp.resolve())
        with self.assertRaises(FileNotFoundError):
            resolve_bus_dir(str(self.tmp / "nope"))
        os.environ["LATCHCREW_DIR"] = str(self.tmp / "nope")
        try:
            with self.assertRaises(FileNotFoundError):
                resolve_bus_dir()
        finally:
            os.environ.pop("LATCHCREW_DIR")
        os.environ["AGENTBUS_DIR"] = str(self.tmp / "nope")   # name from before the LatchCrew rename
        try:
            with self.assertRaisesRegex(FileNotFoundError, "AGENTBUS_DIR"):
                resolve_bus_dir()
        finally:
            os.environ.pop("AGENTBUS_DIR")

    def configure(self):
        cwd = str(self.tmp)
        exe = sys.executable
        cfg = {"branches": ["master"], "poll_seconds": 15, "agents": {
            "A": {"enabled": True, "cwd": cwd, "cmd": [exe, "{prompt}"]},
            "S": {"enabled": True, "cwd": cwd, "cmd": [exe, "{prompt}"], "max_runs_per_hour": 4}}}
        # A stand-in program named like the CLI, so no real agent is needed or started.
        for x, name in (("A", "claude.exe"), ("S", "codex.exe")):
            fake = self.tmp / name
            fake.write_bytes(b"")
            cfg["agents"][x]["cmd"] = [str(fake), "exec", "{prompt}"] if x == "S" else [str(fake), "-p", "{prompt}"]
        (self.tmp / "agents.json").write_text(json.dumps(cfg), encoding="utf-8")

    def config(self):
        return json.loads((self.tmp / "agents.json").read_text(encoding="utf-8"))

    def test_permissions_change_one_agent_and_keep_the_rest(self):
        self.configure()
        before = self.config()
        refused = self.bridge.set_agent_permission("S", "edit")   # Codex below full access needs a Git folder
        self.assertFalse(refused["ok"])
        self.assertIn("Git repository", refused["output"])
        (Path(before["agents"]["S"]["cwd"]) / ".git").mkdir()
        self.assertTrue(self.bridge.set_agent_permission("S", "edit")["ok"])
        after = self.config()
        cmd = after["agents"]["S"]["cmd"]
        self.assertEqual(cmd[1:3] + cmd[4:], ["exec", "--add-dir", "--sandbox", "workspace-write", "{prompt}"])
        self.assertEqual(after["agents"]["A"], before["agents"]["A"])
        self.assertEqual((after["branches"], after["agents"]["S"]["max_runs_per_hour"]), (["master"], 4))
        levels = {a["letter"]: a["level"] for a in self.bridge.get_agent_permissions()["agents"]}
        self.assertEqual(levels, {"A": "default", "S": "edit"})

    def test_full_access_needs_confirmation(self):
        self.configure()
        res = self.bridge.set_agent_permission("A", "full")
        self.assertTrue(res["needsConfirm"])
        self.assertNotIn("--dangerously-skip-permissions", self.config()["agents"]["A"]["cmd"])
        self.assertTrue(self.bridge.set_agent_permission("A", "full", True)["ok"])
        self.assertIn("--dangerously-skip-permissions", self.config()["agents"]["A"]["cmd"])
        self.assertTrue(self.bridge.set_agent_permission("A", "read")["ok"])
        self.assertNotIn("--dangerously-skip-permissions", self.config()["agents"]["A"]["cmd"])

    def test_agents_can_be_removed_and_added_back(self):
        self.configure()
        self.assertTrue(self.bridge.set_agent_enabled("A", False)["ok"])
        self.assertFalse(self.config()["agents"]["A"]["enabled"])
        self.assertTrue(self.bridge.set_agent_enabled("A", True)["ok"])
        self.assertFalse(self.bridge.set_agent_enabled("G", True)["ok"])

    def test_main_view_hides_agents_that_are_not_set_up(self):
        snap = self.bridge.get_snapshot()   # nothing set up yet: every agent shows
        self.assertEqual(snap["shownAgents"], ["A", "S", "G"])
        self.configure()                    # Ann and Ben set up, Gemini left out
        snap = self.bridge.get_snapshot()
        self.assertEqual(snap["shownAgents"], ["A", "S"])
        self.assertEqual([a["letter"] for a in snap["agents"]], ["A", "S", "R"])
        self.assertEqual([a["letter"] for a in self.bridge.approval_context()["agents"]], ["A", "S"])
        self.assertTrue(self.bridge.set_agent_enabled("A", False)["ok"])
        self.assertEqual(self.bridge.get_snapshot()["shownAgents"], ["S"])
        self.assertTrue(self.bridge.set_agent_enabled("A", True)["ok"])
        self.assertEqual(self.bridge.get_snapshot()["shownAgents"], ["A", "S"])
        self.assertEqual(len(self.bridge.get_snapshot()["messages"]), 2)   # their messages still show

    def test_needs_you_and_doctor_skip_removed_agents(self):
        self.configure()                    # Ann and Ben set up, Gemini left out (removed)
        for x in ("A", "G"):
            (self.tmp / "state" / f"{x}.pause").write_text(
                json.dumps({"kind": "limit", "until": 4102444800, "reason": "x"}), encoding="utf-8")
        agent_keys = lambda: [n["key"] for n in self.bridge.get_snapshot()["needs"] if n["key"].startswith("agent:")]
        self.assertEqual(agent_keys(), ["agent:A"])
        import doctor
        lines, _ = doctor.run()
        self.assertTrue(any(l.startswith("warn Ann: usage limit") for l in lines))
        self.assertFalse(any("Gemini" in l for l in lines))
        self.assertTrue(self.bridge.set_agent_enabled("A", False)["ok"])   # removed in Settings: kept, turned off
        self.assertEqual(agent_keys(), [])
        lines, _ = doctor.run()
        self.assertFalse(any("Ann" in l for l in lines), lines)
        self.assertTrue(any(l.startswith("ok   Ben") or l.startswith("FAIL Ben") for l in lines), lines)

    def test_readonly_cannot_change_agents(self):
        self.configure()
        before = self.config()
        self.bridge.readonly = True
        self.assertFalse(self.bridge.set_agent_permission("A", "read")["ok"])
        self.assertFalse(self.bridge.set_agent_enabled("A", False)["ok"])
        self.assertEqual(self.config(), before)

    def test_readonly_blocks_mutations(self):
        self.bridge.readonly = True
        res = self.bridge.run_command("@ben hello")
        self.assertFalse(res["ok"])
        self.assertIn("Read-only", res["output"])
        ap = self.bridge.send_approval("S", "merge", "PR 401", 8, self.s1)
        self.assertFalse(ap["ok"])
        self.assertIn("Read-only", ap["output"])

    def card(self, i):
        return next(m for m in self.bridge.get_snapshot()["messages"] if m["id"] == i)

    def test_times_are_utc_iso(self):
        snap = self.bridge.get_snapshot()
        for row in snap["messages"]:
            self.assertRegex(row["when"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")

    def test_polling_marks_nothing_and_a_visible_ack_does(self):
        self.bridge.get_snapshot()
        self.bridge.get_detail(f"msg:{self.s1}")
        self.assertNotIn(self.s1, self.bridge._bus.read_ids("R"))
        self.assertTrue(self.bridge.mark_visible_read([self.s1, "S999"])["ok"])
        self.assertIn(self.s1, self.bridge._bus.read_ids("R"))
        self.assertNotIn(self.s2, self.bridge._bus.read_ids("R"))
        self.bridge.readonly = True
        self.assertFalse(self.bridge.mark_visible_read([self.s2])["ok"])


    def test_settings_opens_agent_setup_on_this_bus_folder(self):
        from unittest import mock
        import bridge as bridge_module
        with mock.patch.object(bridge_module.subprocess, "Popen") as popen:
            self.assertTrue(self.bridge.open_agent_setup()["ok"])
        argv = popen.call_args.args[0]
        self.assertEqual(argv[-3:-1], ["--setup", "--bus-dir"])
        self.assertEqual(Path(argv[-1]).resolve(), self.tmp.resolve())
        with mock.patch.object(bridge_module.subprocess, "Popen") as popen:
            self.assertFalse(BusBridge(self.tmp, readonly=True).open_agent_setup()["ok"])
        popen.assert_not_called()


class ReceiptBridgeTests(BridgeTests):
    """Every bridge test again, plus receipts."""

    def test_receipts_name_the_session_and_reading_is_not_taking(self):
        bus = self.bridge._bus
        os.environ["LATCHCREW_AGENT"] = "S"
        h = bus.post("S", "Ann", "handoff", "Bridge is yours")
        os.environ.pop("LATCHCREW_AGENT")
        self.assertTrue(self.card(h)["needsTake"])
        bus.mark_read("A", [h], how="inbox", session_id="run-1", session_kind="cli")
        card = self.card(h)
        self.assertEqual([(r["name"], r["session_id"], r["how"]) for r in card["receipts"]], [("Ann", "run-1", "inbox")])
        self.assertTrue(card["receipts"][0]["time"].endswith("Z"))
        self.assertEqual((card["taken"], card["needsTake"]), ([], True))
        bus.mark_taken("A", [h], session_id="run-2")
        card = self.card(h)
        self.assertEqual(([t["name"] for t in card["taken"]], card["needsTake"]), (["Ann"], False))

    def test_a_reply_counts_as_taken(self):
        os.environ["LATCHCREW_AGENT"] = "S"
        h = self.bridge._bus.post("S", "Ann", "handoff", "Please review")
        os.environ["LATCHCREW_AGENT"] = "A"
        self.bridge._bus.post("A", "Ben", "fyi", "Reviewed, all fine", re_=h)
        os.environ.pop("LATCHCREW_AGENT")
        self.assertFalse(self.card(h)["needsTake"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
