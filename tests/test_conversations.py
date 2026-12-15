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

    def test_missing_root_and_readonly_replies_are_refused(self):
        self.assertFalse(self.bridge.reply_in_thread("R99999", "S", "fyi", "A reply")["ok"])
        self.bridge.readonly = True
        root = self.bus.load()[0].id
        before = len(self.bus.load())
        self.assertFalse(self.bridge.reply_in_thread(root, "S", "fyi", "A reply")["ok"])
        self.assertEqual(len(self.bus.load()), before)


if __name__ == "__main__": unittest.main(verbosity=2)
