import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_bridge


class ConversationTests(unittest.TestCase):
    def setUp(self):
        self.fixture = test_bridge.BridgeTests(); self.fixture.setUp()
        self.bridge, self.bus = self.fixture.bridge, self.fixture.bridge._bus

    def tearDown(self): self.fixture.tearDown()

    def test_related_replies_nest_without_closing_the_root_ask(self):
        root = self.bus.load()[0].id
        reply = self.bridge.reply_in_thread(root, "S", "fyi", "Working through this question")
        self.assertTrue(reply["ok"], reply)
        snapshot = self.bridge.get_snapshot()
        thread = next(t for t in snapshot["threads"] if t["id"] == root)
        self.assertEqual(thread["reply_count"], 1)
        self.assertEqual(thread["open_count"], 1)
        self.assertEqual({m["thread_id"] for m in thread["messages"]}, {root})
        self.assertIn(root, {m.id for m in self.bus.open_asks(self.bus.load())})

    def test_explicit_close_is_preserved_inside_conversation(self):
        root = self.bus.load()[0].id
        self.assertTrue(self.bridge.reply_in_thread(root, "S", "fyi", "Approved the wording", [root])["ok"])
        self.assertNotIn(root, {m.id for m in self.bus.open_asks(self.bus.load())})
        thread = next(t for t in self.bridge.get_snapshot()["threads"] if t["id"] == root)
        self.assertEqual(thread["open_count"], 0)

    def test_unrelated_items_do_not_merge_just_because_topics_match(self):
        snapshot = self.bridge.get_snapshot()
        self.assertEqual(len(snapshot["threads"]), len(snapshot["messages"]))

    def test_project_switch_changes_the_recent_window_and_thread_history(self):
        def activate(project):
            (self.fixture.tmp / "agents.json").write_text(json.dumps({
                "agents": {}, "project": {"id": project, "name": project.title()}}), encoding="utf-8")

        activate("alpha")
        alpha = self.bus.post("R", "S", "ask", "Plan the alpha work", topic="alpha")
        reply = self.bus.post("S", "R", "fyi", "Alpha progress", topic="alpha", re_=alpha)
        activate("beta")
        beta = self.bus.post("R", "S", "ask", "Plan the beta work", topic="beta")
        cross_link = self.bus.post("R", "all", "fyi", "Beta reference", re_=alpha, extra={"project": "beta"})

        snap = self.bridge.get_snapshot(limit=1)
        self.assertEqual(snap["activeProject"]["id"], "beta")
        self.assertEqual(snap["totalMessages"], 2)
        self.assertEqual([m["id"] for m in snap["messages"]], [cross_link])
        self.assertEqual([t["id"] for t in snap["threads"]], [cross_link])
        self.assertEqual([m["id"] for m in self.bridge.get_detail(f"msg:{alpha}")["history"]], [alpha, reply])

        all_projects = self.bridge.get_snapshot(all_projects_for="beta")
        self.assertTrue(all_projects["conversationAllProjects"])
        self.assertEqual({t["id"] for t in all_projects["threads"]},
                         {self.fixture.s1, self.fixture.s2, alpha, beta, cross_link})

        activate("empty")
        snap = self.bridge.get_snapshot(all_projects_for="beta")
        self.assertFalse(snap["conversationAllProjects"])
        self.assertEqual(snap["messages"], [])
        self.assertEqual(snap["threads"], [])

        activate("alpha")
        snap = self.bridge.get_snapshot(limit=1)
        self.assertEqual(snap["topics"], ["alpha"])
        self.assertEqual([m["id"] for m in snap["messages"]], [reply])
        self.assertEqual(snap["threads"][0]["root"]["id"], alpha)
        self.assertEqual(snap["threads"][0]["reply_count"], 1)

    def test_missing_root_and_readonly_replies_are_refused(self):
        self.assertFalse(self.bridge.reply_in_thread("R99999", "S", "fyi", "A reply")["ok"])
        self.bridge.readonly = True
        root = self.bus.load()[0].id
        before = len(self.bus.load())
        self.assertFalse(self.bridge.reply_in_thread(root, "S", "fyi", "A reply")["ok"])
        self.assertEqual(len(self.bus.load()), before)

    def test_thread_handoff_and_broadcast_routing(self):
        root = self.bus.load()[0].id

        # Single-agent work handoff links to root and records kind=handoff, purpose=work
        handoff = self.bridge.reply_in_thread(root, "S", "handoff", "Take over the inspector fix")
        self.assertTrue(handoff["ok"], handoff)
        msgs = {m.id: m for m in self.bus.load()}
        hm = msgs[handoff["id"]]
        self.assertEqual(hm.kind, "handoff")
        self.assertEqual(hm.to, [self.bus.NAMES["S"]])
        self.assertEqual(hm.re, [root])
        self.assertEqual(hm.fields.get("purpose"), "work")
        self.assertEqual(hm.first, "HANDOFF: Take over the inspector fix")

        # Broadcast FYI links to root cleanly without literal (re ...) text
        fyi_all = self.bridge.reply_in_thread(root, "all", "fyi", "Holding merge until CI passes")
        self.assertTrue(fyi_all["ok"], fyi_all)
        fm = {m.id: m for m in self.bus.load()}[fyi_all["id"]]
        self.assertEqual(fm.kind, "fyi")
        self.assertEqual(fm.to, ["all"])
        self.assertEqual(fm.re, [root])
        self.assertEqual(fm.first, "FYI: Holding merge until CI passes")

        # Unscoped broadcast ask and broadcast work handoff are refused; explicit shared/review succeed
        before = len(self.bus.load())
        self.assertFalse(self.bridge.reply_in_thread(root, "all", "ask", "Everyone fix this")["ok"])
        self.assertFalse(self.bridge.reply_in_thread(root, "all", "handoff", "Everyone take this")["ok"])
        self.assertFalse(self.bridge.reply_in_thread(root, "all", "handoff", "Everyone take this", [], "work")["ok"])
        self.assertFalse(self.bridge.reply_in_thread(root, "S", "handoff", "Close ask", [root])["ok"])
        self.assertFalse(self.bridge.reply_in_thread(root, "S", "fyi", "Bad purpose", [], "shared")["ok"])
        self.assertEqual(len(self.bus.load()), before)

        ask_all = self.bridge.reply_in_thread(root, "all", "ask", "What did each of you observe?", [], "shared")
        self.assertTrue(ask_all["ok"], ask_all)
        am = {m.id: m for m in self.bus.load()}[ask_all["id"]]
        self.assertEqual(am.kind, "ask")
        self.assertEqual(am.to, ["all"])
        self.assertEqual(am.re, [root])
        self.assertEqual(am.fields.get("purpose"), "shared")

        rev_all = self.bridge.reply_in_thread(root, "all", "handoff", "Please review PR #14", [], "review")
        self.assertTrue(rev_all["ok"], rev_all)
        rm = {m.id: m for m in self.bus.load()}[rev_all["id"]]
        self.assertEqual(rm.kind, "handoff")
        self.assertEqual(rm.to, ["all"])
        self.assertEqual(rm.re, [root])
        self.assertEqual(rm.fields.get("purpose"), "review")

        # All four threaded posts belong to the root conversation
        snapshot = self.bridge.get_snapshot()
        thread = next(t for t in snapshot["threads"] if t["id"] == root)
        self.assertEqual(thread["reply_count"], 4)
        self.assertTrue({handoff["id"], fyi_all["id"], ask_all["id"], rev_all["id"]}.issubset(
            {m["id"] for m in thread["messages"]}))


if __name__ == "__main__": unittest.main(verbosity=2)
