"""get_flow reads the live bus: the active project's work as a graph, with only the messages the open run needs."""
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_bridge


class FlowBridgeTests(unittest.TestCase):
    def setUp(self):
        self.fixture = test_bridge.BridgeTests(); self.fixture.setUp()
        self.bridge, self.bus, self.root = self.fixture.bridge, self.fixture.bridge._bus, self.fixture.tmp
        self.work = self.post("A", "Ben", "handoff", "Build the picker", topic="picker")

    def tearDown(self): self.fixture.tearDown()

    def post(self, who, to, kind, line, **kw):
        import contextlib, io, os
        os.environ["LATCHCREW_AGENT"] = who
        try:
            with contextlib.redirect_stdout(io.StringIO()): return self.bus.post(who, to, kind, line, **kw)
        finally: os.environ.pop("LATCHCREW_AGENT")

    def box(self, flow, key): return next(b for lane in flow["run"]["lanes"] for b in lane["boxes"] if b["key"] == key)

    def test_the_chosen_run_comes_with_its_messages_only(self):
        flow = self.bridge.get_flow(self.work)
        self.assertEqual((flow["run"]["id"], set(flow["messages"])), (self.work, {self.work}))
        self.assertEqual(flow["messages"][self.work]["subject"], "Build the picker")
        self.assertGreater(len(flow["runs"]), 1)
        json.dumps(flow)      # everything crosses to the page as JSON

    def test_taking_work_and_asking_the_owner_change_the_box(self):
        key = f"work{self.work}-work-S"
        self.assertEqual(self.box(self.bridge.get_flow(self.work), key)["label"], "Not started")
        self.bus.mark_taken("S", [self.work])
        self.assertEqual(self.box(self.bridge.get_flow(self.work), key)["state"], "live")
        ask = self.post("S", "Sam", "ask", "Which color should it be?", extra={"work": self.work})
        box = self.box(self.bridge.get_flow(self.work), key)
        self.assertEqual((box["state"], box["asks"]), ("you", [ask]))
        self.assertTrue(self.bridge.reply_in_thread(self.work, "S", "fyi", "Blue", [ask])["ok"])
        flow = self.bridge.get_flow(self.work)
        self.assertEqual(self.box(flow, key)["asks"], [])
        self.assertEqual({m["box"] for m in flow["run"]["messages"]}, {key})

    def test_only_the_active_project_is_shown(self):
        (self.root / "agents.json").write_text(json.dumps(
            {"agents": {}, "project": {"id": "aaaaaaaaaaaa", "name": "Example", "path": str(self.root)}}), encoding="utf-8")
        flow = self.bridge.get_flow()
        self.assertEqual((flow["runs"], flow["run"], flow["project"]["name"]), ([], None, "Example"))
        new = self.post("A", "Ben", "handoff", "Example work")
        self.assertEqual([r["id"] for r in self.bridge.get_flow()["runs"]], [new])

    def test_messages_since_the_owner_last_looked_are_counted(self):
        self.assertEqual(self.bridge.get_flow(self.work, "2020-01-01T00:00:00Z")["run"]["new"], 1)
        self.assertEqual(self.bridge.get_flow(self.work, "2999-01-01T00:00:00Z")["run"]["new"], 0)
        for bad in ("", "yesterday", "2020-01-01"): self.assertIsNotNone(self.bridge.get_flow(self.work, bad)["run"])

    def test_merges_github_confirmed_reach_the_graph(self):
        review = self.post("S", "Gemini", "handoff", "Review PR 7", extra={"purpose": "review", "pr": "7", "from-work": self.work})
        self.bus.mark_taken("S", [self.work]); self.bus.mark_taken("G", [review])
        self.post("S", "Ann", "mini", "The picker is in PR 7", re_=self.work, extra={"tests": "All pass"})
        self.post("G", "Ben", "mini", "No findings in PR 7", re_=review, extra={"tests": "All pass"})
        self.assertEqual(self.box(self.bridge.get_flow(self.work), "pr7-merge-R")["state"], "you")
        self.bridge._merges_known = False
        self.assertEqual(self.box(self.bridge.get_flow(self.work), "pr7-merge-R")["label"], "Checking")
        self.bridge._merges_known = True; self.bridge._merged_prs.add(("", 7))
        self.assertEqual(self.box(self.bridge.get_flow(self.work), "pr7-merge-R")["label"], "Merged")

    def test_reading_the_flow_changes_nothing_on_the_bus(self):
        def files(): return {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file() and "__pycache__" not in p.parts}
        before = files()
        self.bridge.get_flow(self.work); self.bridge.get_flow("notes")
        self.assertEqual(files(), before)


if __name__ == "__main__":
    unittest.main()
