"""Diagnostics bundle: allowlisted facts only, scrubbed, previewed before it is saved, and never sent anywhere."""
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import diagnostics


class DiagnosticsTests(unittest.TestCase):
    def setUp(self):
        self.bus = Path(tempfile.mkdtemp(prefix="latch-diag-"))
        self.addCleanup(shutil.rmtree, self.bus, True)
        for d in ("state", "msgs", "Logs"): (self.bus / d).mkdir()
        (self.bus / "msgs" / "A1.md").write_text("### A1 | Alder > Ann | private words\n", encoding="utf-8")
        (self.bus / "names.json").write_text(json.dumps({"R": "Benjamin"}), encoding="utf-8")
        (self.bus / "agents.json").write_text(json.dumps({"live_minutes": 5, "agents": {"S": {
            "cmd": [r"C:\Users\benjamin\AppData\Local\codex.exe", "exec", "--token", "ghp_abcdefghijklmnopqrstuvwxyz0123"],
            "cwd": r"D:\Work\Secret-Client", "branch": "codex/main", "max_runs_per_hour": 12, "enabled": True}}}), encoding="utf-8")
        (self.bus / "Logs" / "dispatch.log").write_text(
            "2026-12-18 01:00:00Z started Sable (pid 1) for A1\n"
            r"2026-12-18 01:00:01Z checkout D:\Work\Secret-Client: on main, should be codex/main" "\n"
            "2026-12-18 01:00:02Z Benjamin's key sk-abcdefghijklmnop1234 for ann@example.com\n"
            "2026-12-18 01:00:03Z read /home/benjamin/.config/gh/hosts.yml\n", encoding="utf-8")
        (self.bus / "Logs" / "S.run.log").write_text("model output that must never be included", encoding="utf-8")
        (self.bus / "state" / "S.pause").write_text(json.dumps({"kind": "limit", "until": 1, "reason": "x", "manual": True}))

    def test_bundle_is_allowlisted_and_scrubbed(self):
        files = diagnostics.build(self.bus, "9.9.9")
        self.assertEqual(set(files), {"summary.json", "agents.json", "logs/dispatch.log"})
        text = "\n".join(files.values())
        for leaked in ("Secret-Client", "benjamin", "Benjamin", "ghp_", "sk-abc", "ann@example.com", "exec", "--token",
                       "private words", "model output", "hosts.yml"):
            self.assertNotIn(leaked, text)
        agents = json.loads(files["agents.json"])
        s = agents["agents"]["S"]
        self.assertEqual((s["program"], s["arguments"], s["branch"], s["max_runs_per_hour"]), ("codex.exe", 3, "codex/main", 12))
        self.assertTrue(s["has_folder"])
        summary = json.loads(files["summary.json"])
        self.assertEqual((summary["latchcrew"], summary["messages"]), ("9.9.9", 1))
        self.assertEqual(summary["pauses"]["S"]["kind"], "limit")
        self.assertIn("started Sable", files["logs/dispatch.log"])
        self.assertIn("<path>", files["logs/dispatch.log"])

    def test_preview_writes_nothing_and_export_saves_a_zip_in_logs(self):
        before = sorted(p.name for p in (self.bus / "Logs").iterdir())
        self.assertIn("===== summary.json =====", diagnostics.preview(self.bus, "9.9.9"))
        self.assertEqual(sorted(p.name for p in (self.bus / "Logs").iterdir()), before)
        path = diagnostics.export(self.bus, "9.9.9")
        self.assertEqual(path.parent, self.bus / "Logs")
        with zipfile.ZipFile(path) as z:
            self.assertEqual(set(z.namelist()), {"summary.json", "agents.json", "logs/dispatch.log", "README.txt"})

    def test_missing_files_are_fine(self):
        empty = Path(tempfile.mkdtemp(prefix="latch-diag-empty-")); self.addCleanup(shutil.rmtree, empty, True)
        files = diagnostics.build(empty, "9.9.9")
        self.assertEqual(json.loads(files["agents.json"]), {"agents.json": "missing"})

    def test_settings_about_has_the_buttons(self):
        html = (ROOT / "ui" / "index.html").read_text(encoding="utf-8")
        js = (ROOT / "ui" / "app.js").read_text(encoding="utf-8")
        for i in ("btn-settings-diag-preview", "btn-settings-diag-save", "settings-diag"): self.assertIn(f'id="{i}"', html)
        self.assertIn("preview_diagnostics", js); self.assertIn("export_diagnostics", js)


if __name__ == "__main__":
    unittest.main()
