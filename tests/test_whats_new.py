"""What's new opens once after an update, never on a fresh install, and stays available from About."""
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import whats_new
from app_version import VERSION


class WhatsNewTests(unittest.TestCase):
    def setUp(self):
        self.bus = Path(tempfile.mkdtemp(prefix="latch-whatsnew-"))

    def tearDown(self):
        shutil.rmtree(self.bus, ignore_errors=True)

    def test_this_version_has_notes(self):
        self.assertEqual(whats_new.CHANGES[0][0], VERSION)
        self.assertTrue(all(whats_new.CHANGES[0][1]))

    def test_fresh_install_does_not_pop_up(self):
        self.assertFalse(whats_new.status(self.bus, VERSION)["show"])

    def test_update_from_a_used_bus_pops_up_once(self):
        (self.bus / "msgs").mkdir()
        (self.bus / "msgs" / "A1.md").write_text("x", encoding="utf-8")
        first = whats_new.status(self.bus, VERSION)
        self.assertTrue(first["show"])
        self.assertEqual(first["entries"][0]["version"], VERSION)
        whats_new.mark_seen(self.bus, VERSION)
        self.assertFalse(whats_new.status(self.bus, VERSION)["show"])

    def test_a_newer_version_than_last_seen_pops_up(self):
        (self.bus / "state").mkdir()
        (self.bus / "state" / "whats-new.json").write_text(json.dumps({"seen": "8.7.0"}), encoding="utf-8")
        self.assertTrue(whats_new.status(self.bus, VERSION)["show"])
        self.assertFalse(whats_new.status(self.bus, "8.7.0")["show"])

    def test_bridge_readonly_never_pops_up_or_writes(self):
        from bridge import BusBridge
        from install_v8 import initialize_bus
        bus = self.bus / "bus"
        initialize_bus(bus, ROOT / "core", "Priya")
        (bus / "msgs" / "A1.md").write_text("x", encoding="utf-8")
        self.assertFalse(BusBridge(bus, readonly=True).get_whats_new()["show"])
        live = BusBridge(bus)
        self.assertTrue(live.get_whats_new()["show"])
        self.assertTrue(live.mark_whats_new_seen()["ok"])
        self.assertFalse(live.get_whats_new()["show"])


if __name__ == "__main__":
    unittest.main()
