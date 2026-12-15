import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_bridge


class FeedCleanupTests(unittest.TestCase):
    def test_hidden_resolved_messages_retain_history_and_open_work_stays_visible(self):
        fixture = test_bridge.BridgeTests()
        fixture.setUp()
        try:
            bus = fixture.bridge._bus
            messages = bus.load()
            ids = [m.id for m in messages]
            state = Path(bus.D["state"])
            (state / "feed-hidden.json").write_text(json.dumps(ids))
            # All fixture asks are open: hiding cannot conceal unanswered work.
            self.assertEqual({m["id"] for m in fixture.bridge.get_snapshot()["messages"]}, set(ids))
            first = ids[0]
            bus.post("R", "S", "fyi", "Answered", closes=first)
            shown = {m["id"] for m in fixture.bridge.get_snapshot()["messages"]}
            self.assertNotIn(first, shown)
            self.assertIn(first, {m.id for m in bus.load()})
            self.assertIn(first, {m["id"] for m in fixture.bridge.get_detail("msg:" + first)["history"]})
        finally: fixture.tearDown()


if __name__ == "__main__": unittest.main(verbosity=2)
