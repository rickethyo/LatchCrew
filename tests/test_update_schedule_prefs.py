"""Hourly update check while the console is open, and look-and-feel preferences that survive updates."""
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_bridge
import bridge as desktop_bridge
import setup_bridge
import ui_prefs

ROOT = Path(__file__).resolve().parents[1]


def info(version="99.0.0"):
    digest = hashlib.sha256(b"installer-fixture").hexdigest()
    return desktop_bridge.release_updater.UpdateInfo(version, "v" + version, "Release notes",
        f"https://github.com/rickethyo/LatchCrew/releases/tag/v{version}", "LatchCrew-Setup.exe",
        f"https://github.com/rickethyo/LatchCrew/releases/download/v{version}/LatchCrew-Setup.exe", 17, digest)


class UiPrefsFileTests(unittest.TestCase):
    def setUp(self): self.tmp = Path(tempfile.mkdtemp(prefix="uiprefs-"))
    def tearDown(self): shutil.rmtree(self.tmp, ignore_errors=True)

    def test_save_merges_removes_and_rereads(self):
        self.assertEqual(ui_prefs.read(self.tmp), {})
        self.assertTrue(ui_prefs.save(self.tmp, {"latchcrew.theme": "light", "latchcrew.density": "compact"})["ok"])
        self.assertTrue(ui_prefs.save(self.tmp, {"latchcrew.density": None, "latchcrew.splitPct": "60"})["ok"])
        self.assertEqual(ui_prefs.read(self.tmp), {"latchcrew.theme": "light", "latchcrew.splitPct": "60"})
        self.assertTrue((self.tmp / "state" / "ui-prefs.json").is_file())

    def test_rejects_foreign_keys_and_long_values(self):
        self.assertFalse(ui_prefs.save(self.tmp, {"other.key": "x"})["ok"])
        self.assertFalse(ui_prefs.save(self.tmp, {"latchcrew.theme": "x" * 1000})["ok"])
        self.assertFalse(ui_prefs.save(self.tmp, {"latchcrew.theme": {"a": 1}})["ok"])
        self.assertEqual(ui_prefs.read(self.tmp), {})

    def test_corrupt_file_reads_as_empty(self):
        (self.tmp / "state").mkdir(); (self.tmp / "state" / "ui-prefs.json").write_text("{nope", encoding="utf-8")
        self.assertEqual(ui_prefs.read(self.tmp), {})
        self.assertTrue(ui_prefs.save(self.tmp, {"latchcrew.theme": "xp"})["ok"])
        self.assertEqual(ui_prefs.read(self.tmp), {"latchcrew.theme": "xp"})


class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.fixture = test_bridge.BridgeTests(); self.fixture.setUp()
        self.bridge = self.fixture.bridge

    def tearDown(self): self.bridge.stop_update_schedule(); self.fixture.tearDown()

    def test_console_and_setup_share_the_prefs_file(self):
        self.assertTrue(self.bridge.save_ui_prefs({"latchcrew.theme": "light"})["ok"])
        setup = setup_bridge.SetupBridge(self.fixture.tmp)
        self.assertEqual(setup.get_ui_prefs()["prefs"], {"latchcrew.theme": "light"})
        self.assertTrue(setup.save_ui_prefs({"latchcrew.theme": "xp"})["ok"])
        self.assertEqual(self.bridge.get_ui_prefs()["prefs"]["latchcrew.theme"], "xp")

    def test_readonly_does_not_save_prefs_or_schedule(self):
        self.bridge.readonly = True
        self.assertFalse(self.bridge.save_ui_prefs({"latchcrew.theme": "light"})["ok"])
        self.bridge.start_update_schedule(0.01)
        self.assertIsNone(self.bridge._update_timer)

    def test_background_check_finds_new_version_and_calls_back_once(self):
        found = []
        self.bridge._on_update_found = found.append
        with patch.object(desktop_bridge.release_updater, "check_for_update", return_value=info()):
            self.assertTrue(self.bridge.background_update_check())
            self.assertFalse(self.bridge.background_update_check())   # same version: no second notice
        self.assertEqual(found, ["99.0.0"])
        self.assertEqual(self.bridge.get_snapshot()["updater"]["phase"], "available")
        with patch.object(desktop_bridge.release_updater, "check_for_update", return_value=info("99.1.0")):
            self.assertTrue(self.bridge.background_update_check())
        self.assertEqual(found, ["99.0.0", "99.1.0"])

    def test_background_check_stays_quiet_offline_and_leaves_downloads_alone(self):
        with patch.object(desktop_bridge.release_updater, "check_for_update", side_effect=OSError("offline")):
            self.assertFalse(self.bridge.background_update_check())
        self.assertEqual(self.bridge.get_snapshot()["updater"]["phase"], "idle")
        self.bridge._update["phase"] = "downloaded"
        with patch.object(desktop_bridge.release_updater, "check_for_update") as check:
            self.assertFalse(self.bridge.background_update_check()); check.assert_not_called()

    def test_schedule_runs_repeatedly_until_stopped(self):
        calls = threading.Event(); count = []
        def fake(*_a, **_k):
            count.append(1)
            if len(count) >= 2: calls.set()
            return None
        with patch.object(desktop_bridge.release_updater, "check_for_update", side_effect=fake):
            self.bridge.start_update_schedule(0.01)
            self.assertTrue(calls.wait(5))
            self.bridge.stop_update_schedule()
        self.assertGreaterEqual(len(count), 2)
        self.assertEqual(desktop_bridge.BusBridge.UPDATE_CHECK_SECONDS, 3600)


NODE_PREFS = r"""
const fs = require("fs"); const vm = require("vm");
const store = new Map(Object.entries(JSON.parse(process.argv[3])));
const localStorage = { getItem: (k) => store.has(k) ? store.get(k) : null, setItem: (k, v) => store.set(k, String(v)),
  removeItem: (k) => store.delete(k), key: (i) => [...store.keys()][i] ?? null, get length() { return store.size; } };
const saved = [];
const file = JSON.parse(process.argv[4]);
const api = { get_ui_prefs: async () => ({ ok: true, prefs: file }), save_ui_prefs: async (c) => { saved.push(c); return { ok: true }; } };
const window = { pywebview: { api }, addEventListener() {} };
vm.runInNewContext(fs.readFileSync(process.argv[2], "utf8"), { window, localStorage, setTimeout, clearTimeout, Promise, Object, String });
(async () => {
  await window.LatchPrefs.load();
  const afterLoad = Object.fromEntries(store);
  window.LatchPrefs.set("latchcrew.density", "compact");
  window.LatchPrefs.remove("latchcrew.splitPct");
  window.LatchPrefs.flush();
  console.log(JSON.stringify({ afterLoad, saved }));
})();
"""


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class PrefsScriptTests(unittest.TestCase):
    def run_prefs(self, local, file):
        with tempfile.TemporaryDirectory() as tmp:
            harness = Path(tmp) / "h.js"; harness.write_text(NODE_PREFS, encoding="utf-8")
            out = subprocess.run(["node", str(harness), str(ROOT / "ui" / "prefs.js"), json.dumps(local), json.dumps(file)],
                                 capture_output=True, text=True, timeout=30, check=True).stdout
        return json.loads(out)

    def test_file_wins_and_changes_are_mirrored(self):
        res = self.run_prefs({"latchcrew.theme": "mardi_gras", "latchcrew.splitPct": "60"}, {"latchcrew.theme": "light"})
        self.assertEqual(res["afterLoad"]["latchcrew.theme"], "light")   # an empty, reset localStorage gets the file's copy
        merged = {}
        for change in res["saved"]: merged.update(change)
        self.assertEqual(merged["latchcrew.density"], "compact")
        self.assertIsNone(merged["latchcrew.splitPct"])
        self.assertNotIn("latchcrew.theme", merged)   # already in the file, nothing to upload

    def test_both_screens_load_prefs_before_their_scripts(self):
        for page in ("index.html", "setup.html"):
            html = (ROOT / "ui" / page).read_text(encoding="utf-8")
            self.assertLess(html.index('src="prefs.js"'), html.index('src="turnhub-ambient.js"'), page)
        for script in ("app.js", "setup.js"):
            self.assertIn("LatchPrefs.load()", (ROOT / "ui" / script).read_text(encoding="utf-8"), script)
        self.assertNotIn("localStorage.setItem(\"latchcrew.", (ROOT / "ui" / "app.js").read_text(encoding="utf-8"))


if __name__ == "__main__": unittest.main(verbosity=2)
