#!/usr/bin/env python3
"""Tests for console_settings.py, the Settings menu's model. Uses a temporary bus folder; nothing is started."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import console_settings as cs
import party_names


class SettingsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "bus.py").write_text("# bus core stand-in\n", encoding="utf-8")
        work = self.root / "work"; work.mkdir()
        self.cfg = {"poll_seconds": 20, "agents": {
            "A": {"cmd": ["python", "-c", "pass", "{prompt}"], "cwd": str(work)},
            "S": {"cmd": ["python", "-c", "pass", "{prompt}"], "cwd": str(work), "enabled": False, "max_runs_per_hour": 2}}}
        self.write(self.cfg)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, cfg):
        (self.root / "agents.json").write_text(json.dumps(cfg, indent=2), encoding="utf-8")

    def saved(self):
        return json.loads((self.root / "agents.json").read_text(encoding="utf-8"))

    def test_read_shows_saved_values_and_defaults(self):
        d = cs.read(self.root)
        timing = {f["key"]: f for f in d["timing"]}
        self.assertEqual(timing["poll_seconds"]["value"], 20)
        self.assertEqual(timing["debounce_seconds"]["value"], 45)
        self.assertEqual(timing["owner_reply_wait_seconds"]["max"], 1800)
        agents = {a["letter"]: a for a in d["agents"]}
        self.assertEqual({f["key"]: f["value"] for f in agents["S"]["limits"]}, {"max_runs_per_hour": 2, "timeout_minutes": 30})
        self.assertFalse(agents["S"]["enabled"])
        self.assertEqual(d["names"]["A"], party_names.DEFAULTS["A"])
        self.assertFalse(d["namesLocked"])
        self.assertTrue(d["configured"])

    def test_save_changes_only_what_was_asked_and_keeps_the_rest(self):
        sha = cs.read(self.root)["sha256"]
        r = cs.save(self.root, {"timing": {"debounce_seconds": "30"}, "agents": {"A": {"timeout_minutes": 45}}}, sha)
        self.assertTrue(r["ok"], r)
        cfg = self.saved()
        self.assertEqual(cfg["debounce_seconds"], 30)
        self.assertEqual(cfg["poll_seconds"], 20)
        self.assertEqual(cfg["agents"]["A"]["timeout_minutes"], 45)
        self.assertEqual(cfg["agents"]["S"], self.cfg["agents"]["S"])
        self.assertTrue(list((self.root / "state" / "config-backups").iterdir()))

    def test_a_turned_off_agent_without_a_folder_does_not_block_a_run_limit_change(self):
        self.cfg["agents"]["G"] = {"cmd": ["agy", "-p", "{prompt}"], "cwd": "", "enabled": False, "max_runs_per_hour": 4}
        self.write(self.cfg)
        r = cs.save(self.root, {"agents": {"A": {"max_runs_per_hour": 12}}}, cs.read(self.root)["sha256"])
        self.assertTrue(r["ok"], r)
        self.assertEqual(self.saved()["agents"]["A"]["max_runs_per_hour"], 12)

    def test_unchanged_values_write_nothing(self):
        before = (self.root / "agents.json").read_bytes()
        r = cs.save(self.root, {"timing": {"poll_seconds": 20, "live_minutes": 5}})
        self.assertTrue(r["ok"])
        self.assertEqual(r["saved"], [])
        self.assertEqual((self.root / "agents.json").read_bytes(), before)

    def test_out_of_range_and_unknown_values_are_refused(self):
        for changes in ({"timing": {"owner_reply_wait_seconds": 4000}}, {"timing": {"poll_seconds": "soon"}},
                        {"timing": {"poll_seconds": True}}, {"timing": {"cmd": 1}},
                        {"agents": {"A": {"max_runs_per_hour": -1}}}, {"agents": {"A": {"cwd": "C:/"}}}):
            r = cs.save(self.root, changes)
            self.assertFalse(r["ok"], changes)
        self.assertEqual(self.saved(), self.cfg)

    def test_zero_run_cap_is_unlimited(self):
        result = cs.save(self.root, {"agents": {"A": {"max_runs_per_hour": 0}}}, cs.read(self.root)["sha256"])
        self.assertTrue(result["ok"], result)
        self.assertEqual(self.saved()["agents"]["A"]["max_runs_per_hour"], 0)

    def test_an_edit_made_elsewhere_is_never_overwritten(self):
        sha = cs.read(self.root)["sha256"]
        self.write({**self.cfg, "poll_seconds": 25})
        r = cs.save(self.root, {"timing": {"poll_seconds": 30}}, sha)
        self.assertFalse(r["ok"])
        self.assertEqual(self.saved()["poll_seconds"], 25)

    def test_unknown_agent_is_refused(self):
        r = cs.save(self.root, {"agents": {"G": {"timeout_minutes": 10}}})
        self.assertFalse(r["ok"])

    def test_names_save_before_the_first_message(self):
        r = cs.save(self.root, {"names": {"R": "Ann", "A": "Ben"}})
        self.assertTrue(r["ok"], r)
        self.assertEqual(party_names.load(self.root)["R"], "Ann")
        self.assertEqual(party_names.load(self.root)["A"], "Ben")

    def test_valid_names_can_change_with_existing_messages(self):
        r = cs.save(self.root, {"names": {"A": "Codex"}, "timing": {"poll_seconds": 30}})   # same as agent S
        self.assertFalse(r["ok"])
        self.assertEqual(self.saved()["poll_seconds"], 20)
        (self.root / "msgs").mkdir()
        (self.root / "msgs" / "R1.md").write_text("hi", encoding="utf-8")
        r = cs.save(self.root, {"names": {"R": "Sam"}, "timing": {"poll_seconds": 30}})
        self.assertTrue(r["ok"], r)
        self.assertEqual(self.saved()["poll_seconds"], 30)
        self.assertFalse(cs.read(self.root)["namesLocked"])

    def test_without_agents_only_names_can_change(self):
        (self.root / "agents.json").unlink()
        self.assertFalse(cs.read(self.root)["configured"])
        self.assertFalse(cs.save(self.root, {"timing": {"poll_seconds": 30}})["ok"])
        self.assertTrue(cs.save(self.root, {"names": {"R": "Ann"}})["ok"])


if __name__ == "__main__":
    unittest.main()
