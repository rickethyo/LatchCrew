"""Upgrade and live label checks with a temporary bus and real message references."""
import json
import unittest

import test_receipts
from install_v8 import initialize_bus


class LiveLabelsTests(unittest.TestCase):
    def setUp(self):
        self.fixture = test_receipts.ReceiptTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)
        self.root = self.fixture.root
        self.bus = self.fixture.bus
        self.doctor = self.fixture.dispatch.doctor

    def test_stock_update_and_live_rename_keep_existing_custom_ids_and_replies(self):
        names = self.root / "names.json"
        names.write_text(json.dumps({"R": "Morgan", "S": "Nora", "G": "Lee"}))
        legacy = self.root / "message-prefixes.json"
        legacy.write_text(json.dumps({"R": "M", "S": "N", "G": "L"}))
        # A fresh stock update replaces program files. Existing configuration and messages stay.
        self.assertEqual(self.bus.post("S", "R", "fyi", "Existing preparation"), "N1")
        ask = self.bus.post("R", "S", "ask", "Review the parser")
        self.bus.mark_read("S", [ask], session_id="before-update")
        old = self.root / "msgs" / f"{ask}.md"
        original = old.read_bytes()
        original_sidecar = legacy.read_bytes()
        initialize_bus(self.root, test_receipts.CORE)
        self.assertEqual(old.read_bytes(), original)
        self.assertEqual(legacy.read_bytes(), original_sidecar)
        self.assertEqual(self.doctor.message_problems(), [])

        self.assertEqual(self.bus.party_names.save(self.root, {"S": "Val"}, {"S": "V"}), [])
        self.assertEqual(self.bus.L("Nora"), "S")
        self.assertEqual(self.bus.L("Val"), "S")
        pending = self.fixture.dispatch.pending_for("S", self.bus.load())
        self.assertEqual([message.id for message in pending], [ask])
        reply = self.bus.post("S", "R", "fyi", "Parser reviewed", closes=ask, re_=ask)
        self.assertEqual(reply, "V1")
        self.assertFalse(self.bus.open_asks(self.bus.load()))
        self.assertIn(ask, self.bus.read_ids("S"))
        self.assertEqual(self.doctor.message_problems(), [])
        self.assertEqual(old.read_bytes(), original)
        self.assertTrue(self.bus.party_names.save(self.root, {"A": "Nora"}))
        self.assertTrue(self.bus.party_names.save(self.root, {}, {"A": "N"}))

    def test_doctor_distinguishes_custom_owner_prefix_from_wrong_sender(self):
        (self.root / "names.json").write_text(json.dumps({"R": "Morgan", "prefixes": {"R": "M"}}))
        self.assertEqual(self.bus.post("R", "S", "fyi", "Start on the parser"), "M1")
        self.assertEqual(self.doctor.message_problems(), [])
        msg = self.root / "msgs" / "M1.md"
        msg.write_text(msg.read_text().replace("Morgan >", "Codex >"))
        self.assertEqual(len(self.doctor.message_problems()), 1)
