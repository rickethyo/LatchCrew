"""Messages carry the active project; wakes and launches only happen for the project agents work in now."""
import contextlib
import io
import json
from pathlib import Path
import os
import unittest
from unittest.mock import patch
import test_receipts


class ProjectScopingTests(unittest.TestCase):
    def setUp(self):
        self.fixture = test_receipts.ReceiptTests()
        self.fixture.setUp()
        self.bus, self.dispatch, self.root = self.fixture.bus, self.fixture.dispatch, self.fixture.root
        self.cfg = {"agents": {"S": {"cmd": ["unused", "{prompt}"], "cwd": str(self.root)},
                               "A": {"cmd": ["unused", "{prompt}"], "cwd": str(self.root / "ann")}}}

    def tearDown(self): self.fixture.tearDown()

    def activate(self, pid):
        self.cfg["project"] = {"id": pid, "name": pid, "path": str(self.root), "allowed_branches": ["main", "codex/main"]}
        (self.root / "agents.json").write_text(json.dumps(self.cfg))

    def post(self, who="R", to="S", kind="ask", **kw):
        with contextlib.redirect_stdout(io.StringIO()):
            return self.bus.post(who, to, kind, "Please look at the scoped task", **kw)

    def project(self, mid):
        return next(m for m in self.bus.load() if m.id == mid).fields.get("project", "")

    def test_posts_are_tagged_with_active_project_and_replies_inherit(self):
        untagged = self.post()
        self.assertEqual(self.project(untagged), "")
        self.activate("alpha")
        ask = self.post()
        self.assertEqual(self.project(ask), "alpha")
        self.activate("beta")
        reply = self.post("S", "R", "fyi", re_=ask)
        self.assertEqual(self.project(reply), "alpha")   # the thread it answers wins over the active project
        with patch.dict(os.environ, {"LATCHCREW_PROJECT": "gamma"}):
            self.assertEqual(self.project(self.post("S", "R", "fyi")), "gamma")   # a pinned run keeps its project

    def test_dispatcher_only_wakes_for_active_project(self):
        legacy = self.post()
        self.assertEqual({m.id for m in self.dispatch.pending_for("S", self.bus.load())}, {legacy})   # no project yet
        self.activate("alpha")
        alpha = self.post()
        self.activate("beta")
        self.assertEqual(self.dispatch.pending_for("S", self.bus.load()), [])   # alpha's ask waits; the old one starts nobody
        self.activate("alpha")
        self.assertEqual({m.id for m in self.dispatch.pending_for("S", self.bus.load())}, {alpha})

    def test_scope_gives_old_messages_to_active_project(self):
        legacy = self.post()
        self.activate("alpha")
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.bus.run_line("/scope", self.bus_state())
        self.assertIn(legacy, out.getvalue())
        with contextlib.redirect_stdout(io.StringIO()):
            self.bus.run_line(f"/scope {legacy}", self.bus_state())
        self.assertEqual(self.project(legacy), "alpha")
        self.assertEqual({m.id for m in self.dispatch.pending_for("S", self.bus.load())}, {legacy})

    def bus_state(self):
        import types
        return types.SimpleNamespace(topic=None, mute=set(), full=False)

    def list_projects(self, *names):
        (self.root / "projects.json").write_text(json.dumps({"version": 1, "projects": [
            {"id": n.lower() + "-id", "name": n, "path": str(self.root / n)} for n in names]}))

    def test_explicit_project_beats_active_project_and_thread(self):
        self.list_projects("Alpha", "Beta")
        self.activate("alpha-id")
        ask = self.post()
        with contextlib.redirect_stderr(io.StringIO()) as err:
            mid = self.post("S", "all", "handoff", extra={"project": self.bus.resolve_project("beta"), "purpose": "review"})
            reply = self.post("S", "R", "fyi", re_=ask, extra={"project": self.bus.resolve_project("Beta")})
        self.assertEqual(self.project(mid), "beta-id")
        self.assertEqual(self.project(reply), "beta-id")   # named project wins over the thread's
        self.assertIn("isn't the active project", err.getvalue())
        self.assertNotIn(mid, {m.id for m in self.dispatch.pending_for("A", self.bus.load())})   # waits for Beta
        self.activate("beta-id")
        self.assertIn(mid, {m.id for m in self.dispatch.pending_for("A", self.bus.load())})

    def test_project_none_falls_back_to_usual_tag(self):
        self.activate("alpha-id")
        self.assertEqual(self.project(self.post(extra={"project": None})), "alpha-id")

    def test_unknown_project_is_refused_with_known_names(self):
        self.list_projects("Alpha")
        with self.assertRaises(SystemExit) as e: self.bus.find_project("Gamma")
        self.assertIn("Alpha", str(e.exception.code))
        self.assertEqual(self.bus.find_project("ALPHA")["id"], "alpha-id")
        self.assertEqual(self.bus.find_project("alpha-id")["name"], "Alpha")

    def test_cli_handoff_takes_project_flag(self):
        self.list_projects("Alpha", "Beta")
        self.activate("alpha-id")
        argv = ["bus.py", "handoff", "S", "all", "Review the change", "--review", "--as", "S", "--project", "Beta"]
        with patch.object(self.bus.sys, "argv", argv), patch.object(self.bus, "identify", lambda x, a=None: x), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.bus.main()
        h = [m for m in self.bus.load() if m.kind == "handoff"][-1]
        self.assertEqual(h.fields.get("project"), "beta-id")

    def test_scope_moves_mis_tagged_message_to_named_project(self):
        self.list_projects("Alpha", "Beta")
        self.activate("alpha-id")
        wrong = self.post()
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.bus.run_line(f"/scope {wrong} in Beta", self.bus_state())
        self.assertIn("Beta", out.getvalue())
        self.assertEqual(self.project(wrong), "beta-id")
        self.assertEqual(self.dispatch.pending_for("S", self.bus.load()), [])

    def test_launch_refuses_when_agents_json_changed_after_planning(self):
        self.activate("alpha")
        planned = dict(self.cfg["agents"]["S"])
        self.cfg["agents"]["S"]["cwd"] = str(self.root / "elsewhere")
        (self.root / "agents.json").write_text(json.dumps(self.cfg))
        with patch.object(self.dispatch.subprocess, "Popen") as spawn:
            with self.assertRaises(self.dispatch.Switched): self.dispatch.launch("S", [], planned, project="alpha")
            spawn.assert_not_called()
        self.assertIsNone(self.bus.active_session("S"))   # the reservation was given back

    def test_launch_refuses_when_project_changed_on_same_checkout(self):
        self.activate("alpha")
        ask = self.post()
        planned = dict(self.cfg["agents"]["S"])
        self.activate("beta")   # same cwd and branch, other project
        with patch.object(self.dispatch.subprocess, "Popen") as spawn:
            with self.assertRaises(self.dispatch.Switched): self.dispatch.launch("S", [ask], planned, project="alpha")
            spawn.assert_not_called()
        self.activate("alpha")
        self.cfg["agents"]["S"]["edit_roots"] = [str(self.root)]   # any other launch setting counts too
        (self.root / "agents.json").write_text(json.dumps(self.cfg))
        with patch.object(self.dispatch.subprocess, "Popen") as spawn:
            with self.assertRaises(self.dispatch.Switched): self.dispatch.launch("S", [ask], planned, project="alpha")
            spawn.assert_not_called()

    def test_launch_refuses_when_agents_json_is_unreadable(self):
        self.activate("alpha")
        planned = dict(self.cfg["agents"]["S"])
        (self.root / "agents.json").write_text("{ half written")
        with patch.object(self.dispatch.subprocess, "Popen") as spawn:
            with self.assertRaises(self.dispatch.Switched): self.dispatch.launch("S", [], planned, project="alpha")
            spawn.assert_not_called()
        self.assertIsNone(self.bus.active_session("S"))

    def test_prompt_names_project_and_allowed_branches(self):
        self.activate("alpha")
        text = self.dispatch.prompt_for("S", ["S1"], self.cfg["agents"]["S"])
        self.assertIn("Project: alpha", text)
        self.assertIn("main, codex/main", text)

    def test_prompt_asks_for_frequent_checks_claims_and_project_awareness(self):
        self.activate("alpha")
        text = self.dispatch.prompt_for("S", ["S1"], self.cfg["agents"]["S"])
        self.assertIn("after at most two tool calls", text)
        self.assertIn("claim S <slug>", text)
        self.assertIn("release S <slug>", text)
        self.assertIn("Projects: work only in the project", text)

    def test_dispatched_signoff_leaves_other_work_and_can_read_the_bus(self):
        self.activate("alpha")
        assigned = self.post()
        backlog = self.post()
        other_agent = self.post(to="A")
        run = self.dispatch.run_env("S", self.bus.RUN_ID, "alpha", [assigned])
        args = type("Args", (), {"who": "S", "as_": "S", "all": True, "peek": False})()
        with patch.dict(os.environ, run), contextlib.redirect_stdout(io.StringIO()) as out:
            self.bus.c_inbox(args)
            self.assertIn(other_agent, out.getvalue())
            self.assertEqual(set(), self.bus.read_ids("S"))
            with self.assertRaisesRegex(ValueError, "outside this dispatched run"):
                self.bus.mark_taken("S", [backlog])
            self.bus.mark_read("S", [assigned])
            self.post("S", "R", "fyi", re_=assigned, closes=assigned)
            self.bus.reserve_session("S")
            self.bus.set_status("S", "Assigned ask answered", "cli")
            self.bus.c_bye(args)
            self.assertIsNone(self.bus.active_session("S"))
            self.assertNotIn(backlog, self.bus.read_ids("S"))
        self.assertIn(backlog, {m.id for m in self.dispatch.pending_for("S", self.bus.load())})

    def test_dispatched_run_can_see_owner_reply_to_its_new_ask(self):
        self.activate("alpha")
        assigned = self.post()
        other = self.post()
        with patch.dict(os.environ, self.dispatch.run_env("S", self.bus.RUN_ID, "alpha", [assigned])):
            question = self.post("S", "R")
            reply = self.post("R", "S", "fyi", re_=question, closes=question)
            nested = self.post("R", "S", "fyi", re_=reply)
            outside = self.post("R", "S", "fyi", re_=other)
            unread = {m.id for m in self.bus.unread("S")}
            self.assertIn(reply, unread)
            self.assertIn(nested, unread)
            self.assertNotIn(outside, unread)
            self.assertNotIn(other, {m.id for m in self.bus.unread("S")})


if __name__ == "__main__":
    unittest.main()
