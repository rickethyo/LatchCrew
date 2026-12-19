"""Tests for R147 + R150: live-install guardrails, update-surviving customization storage,
verifiable privacy & zero-telemetry checks, local mod snapshots/briefs, and the premade Reapply flow.
"""
import importlib
import json
import os
import shutil
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import install_v8
import local_mods
import ui_prefs


class LocalModsCoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="latch-local-mods-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.bus = self.tmp / "bus"
        self.core = ROOT / "core"
        self.fake_app = self.tmp / "installed-app"
        (self.fake_app / "ui").mkdir(parents=True)
        (self.fake_app / "core").mkdir(parents=True)
        (self.fake_app / "ui" / "app.js").write_text("const greeting = 'hello';\n", encoding="utf-8")
        (self.fake_app / "core" / "bus.py").write_text("# official\n", encoding="utf-8")

        install_v8.initialize_bus(self.bus, self.core, owner_name="Ann")
        (self.bus / "msgs" / "A1.md").write_text("### A1 | Alder > Ann | super secret bus chatter\n", encoding="utf-8")
        (self.bus / "Logs" / "A.run.log").write_text("private model transcript\n", encoding="utf-8")
        (self.bus / "agents.json").write_text(json.dumps({
            "poll_seconds": 15,
            "live_minutes": 5,
            "agents": {
                "A": {
                    "enabled": True,
                    "branch": "claude/main",
                    "cwd": r"D:\Work\PrivateProject",
                    "cmd": [r"C:\Users\ann\bin\claude.exe", "--token", "ghp_1234567890abcdefghijklmno", "{prompt}"],
                    "max_runs_per_hour": 10,
                    "timeout_minutes": 25,
                }
            }
        }), encoding="utf-8")
        ui_prefs.save(self.bus, {"latchcrew.theme": "obsidian", "latchcrew.density": "compact"})

    def test_baseline_and_drift_distinguish_overwritable_vs_user_editable(self):
        local_mods.record_baseline(self.bus, core_dir=self.core, app_root=self.fake_app, version="10.2.1")
        clean = local_mods.scan_drift(self.bus, core_dir=self.core, app_root=self.fake_app, version="10.2.1")
        self.assertFalse(clean["hasChanges"])
        self.assertFalse(clean["hasOverwritableChanges"])
        self.assertEqual(clean["driftHash"], "")

        # Editing user-editable tasks.json shows as a customization, NOT an overwritable warning
        tasks = self.bus / "tasks.json"
        tasks.write_text(tasks.read_text(encoding="utf-8") + "\n", encoding="utf-8")
        custom_only = local_mods.scan_drift(self.bus, core_dir=self.core, app_root=self.fake_app, version="10.2.1")
        self.assertTrue(custom_only["hasChanges"])
        self.assertFalse(custom_only["hasOverwritableChanges"])
        self.assertEqual(custom_only["userEditableCount"], 1)

        # Editing shipped bus file and installed app UI file flags overwritable drift
        bus_py = self.bus / "bus.py"
        bus_py.write_text(bus_py.read_text(encoding="utf-8") + "\n# local tweak by agent\n", encoding="utf-8")
        (self.fake_app / "ui" / "app.js").write_text("const greeting = 'custom';\n", encoding="utf-8")
        drifted = local_mods.scan_drift(self.bus, core_dir=self.core, app_root=self.fake_app, version="10.2.1")
        self.assertTrue(drifted["hasOverwritableChanges"])
        self.assertEqual(drifted["overwritableCount"], 2)
        self.assertTrue(drifted["driftHash"])
        scopes = {(c["scope"], c["path"]) for c in drifted["files"]}
        self.assertIn(("bus", "bus.py"), scopes)
        self.assertIn(("app", "ui/app.js"), scopes)

    def test_persistent_prefs_validate_and_survive(self):
        self.assertTrue(local_mods.read_prefs(self.bus)["guard_live_install"])
        bad = local_mods.save_prefs(self.bus, {"guard_live_install": "yes"})
        self.assertFalse(bad["ok"])
        bad_key = local_mods.save_prefs(self.bus, {"unknown_key": True})
        self.assertFalse(bad_key["ok"])
        ok = local_mods.save_prefs(self.bus, {
            "guard_live_install": False,
            "auto_snapshot_on_update": True,
            "default_note": "Keep dark compact layout",
            "dismissed_drift_hash": "abcdef123456",
        })
        self.assertTrue(ok["ok"])
        reloaded = local_mods.read_prefs(self.bus)
        self.assertFalse(reloaded["guard_live_install"])
        self.assertEqual(reloaded["default_note"], "Keep dark compact layout")
        self.assertEqual(reloaded["dismissed_drift_hash"], "abcdef123456")

    def test_privacy_audit_detects_leaks_and_forbidden_files(self):
        clean = local_mods.privacy_audit(self.bus, {"BRIEF.md": "Safe summary text\n", "changes.diff.txt": "+# tweak\n"})
        self.assertTrue(clean["ok"], clean)

        leaked_secret = local_mods.privacy_audit(self.bus, {
            "BRIEF.md": "token ghp_1234567890abcdefghijklmnop for ann@example.com in C:\\Users\\ann\\proj\n",
        })
        self.assertFalse(leaked_secret["ok"])
        pii_check = next(c for c in leaked_secret["checks"] if c["id"] == "bundle_pii_scan")
        self.assertFalse(pii_check["ok"])

        forbidden = local_mods.privacy_audit(self.bus, {"msgs/A1.md": "private", "names.json": "{}"})
        self.assertFalse(forbidden["ok"])
        allow_check = next(c for c in forbidden["checks"] if c["id"] == "bundle_allowlist")
        self.assertFalse(allow_check["ok"])

    def test_preview_save_and_export_scrub_pii_and_generate_diffs(self):
        local_mods.record_baseline(self.bus, core_dir=self.core, app_root=self.fake_app, version="10.2.1")
        (self.fake_app / "ui" / "app.js").write_text(
            "const banner = 'channel'; // edited by Ann at ann@example.com in C:\\Users\\ann\\repo\n",
            encoding="utf-8",
        )
        before_snaps = local_mods.list_snapshots(self.bus)
        self.assertEqual(before_snaps, [])

        prev = local_mods.preview_snapshot(
            self.bus, version="10.2.1",
            note="Custom header tweak by Ann (sk-1234567890abcdefghij) from D:\\Work\\PrivateProject",
            core_dir=self.core, app_root=self.fake_app,
        )
        self.assertTrue(prev["ok"])
        self.assertTrue(prev["privacy"]["ok"], prev["privacy"])
        self.assertEqual(local_mods.list_snapshots(self.bus), [])  # preview writes nothing
        combined = prev["brief"] + "\n" + prev["diff"] + "\n" + json.dumps(prev["settings"])
        for secret in ("ghp_1234567890", "sk-1234567890", "ann@example.com", "PrivateProject", "super secret bus chatter", "private model transcript"):
            self.assertNotIn(secret, combined)
        # Whole-word name scrubbing preserves code identifiers containing "ann" (like banner/channel)
        self.assertIn("const banner = 'channel';", prev["diff"])
        self.assertIn("edited by <name>", prev["diff"])
        self.assertIn("official/app/ui/app.js", prev["diff"])
        self.assertIn("local/app/ui/app.js", prev["diff"])
        self.assertEqual(prev["settings"]["ui_prefs"]["latchcrew.theme"], "obsidian")

        saved = local_mods.save_snapshot(
            self.bus, version="10.2.1", note="Custom greeting",
            core_dir=self.core, app_root=self.fake_app,
        )
        self.assertTrue(saved["ok"])
        snaps = local_mods.list_snapshots(self.bus)
        self.assertEqual(len(snaps), 1)
        self.assertEqual(snaps[0]["id"], saved["id"])

        exported = local_mods.export_snapshot(
            self.bus, version="10.2.1", snapshot_id=saved["id"],
            core_dir=self.core, app_root=self.fake_app,
        )
        self.assertTrue(exported["ok"])
        zpath = Path(exported["path"])
        self.assertTrue(zpath.is_file())
        with zipfile.ZipFile(zpath) as zf:
            names = set(zf.namelist())
            self.assertTrue({"BRIEF.md", "changes.diff.txt", "settings-snapshot.json", "manifest.json", "README.txt"} <= names)

    def test_upgrade_auto_snapshots_before_overwriting_modified_bus_files(self):
        # Modify a shipped bus file after initial install
        bus_py = self.bus / "bus.py"
        bus_py.write_text(bus_py.read_text(encoding="utf-8") + "\n# local customization before upgrade\n", encoding="utf-8")
        # Re-run initialize_bus (simulating an installer upgrade)
        install_v8.initialize_bus(self.bus, self.core)
        snaps = local_mods.list_snapshots(self.bus)
        self.assertEqual(len(snaps), 1)
        self.assertEqual(snaps[0]["trigger"], "pre_update")
        # Live bus.py was updated to official copy and baseline now matches cleanly
        drift_after = local_mods.scan_drift(self.bus, core_dir=self.core, app_root=self.fake_app)
        self.assertFalse(drift_after["hasOverwritableChanges"])
        # Saved pre-update snapshot still preserves the diff of the old local tweak
        sdir, _ = local_mods.resolve_snapshot_dir(self.bus, snaps[0]["id"])
        self.assertIn("local customization before upgrade", (sdir / "changes.diff.txt").read_text(encoding="utf-8"))

    def test_lf_markdown_sources_match_copied_bus_baseline(self):
        # Simulate CI checkouts where core/*.md files use LF line endings on Windows.
        lf_core = self.tmp / "lf-core"
        lf_core.mkdir()
        for name in install_v8.CORE_FILES:
            src = self.core / name
            if name.endswith(".md"):
                (lf_core / name).write_bytes(src.read_bytes().replace(b"\r\n", b"\n"))
            else:
                shutil.copy2(src, lf_core / name)
        lf_bus = self.tmp / "lf-bus"
        install_v8.initialize_bus(lf_bus, lf_core)
        drift = local_mods.scan_drift(lf_bus, core_dir=lf_core, app_root=self.fake_app)
        self.assertFalse(drift["hasChanges"], drift["files"])
        self.assertFalse(drift["hasOverwritableChanges"], drift["files"])


class GuardrailsAndReapplyBridgeTests(unittest.TestCase):
    def setUp(self):
        import test_bridge
        self.fixture = test_bridge.BridgeTests()
        self.fixture.setUp()
        self.bridge = self.fixture.bridge
        self.bus = self.fixture.tmp

    def tearDown(self):
        self.bridge.stop_update_schedule()
        self.fixture.tearDown()

    def test_dispatch_prompt_includes_and_respects_live_install_guardrail(self):
        prompt_on = self.bridge._dispatch.prompt_for("S", ["R1"], {"cwd": str(self.bus.parent)})
        self.assertIn("Live-install guardrail:", prompt_on)
        self.assertIn("updates may overwrite them", prompt_on)

        self.assertTrue(self.bridge.save_local_mods_prefs({"guard_live_install": False})["ok"])
        prompt_off = self.bridge._dispatch.prompt_for("S", ["R1"], {"cwd": str(self.bus.parent)})
        self.assertNotIn("Live-install guardrail:", prompt_off)

    def test_doctor_warns_on_drifted_live_bus_and_bus_cwd(self):
        install_v8.copy_core(ROOT / "core", self.bus)
        local_mods.record_baseline(self.bus, core_dir=ROOT / "core", app_root=ROOT, version="10.2.1")
        checks_ok = self.bridge._doctor.live_install_checks({"S": {"cwd": str(self.bus.parent)}})
        self.assertTrue(any(lvl == "ok" and "match" in txt for lvl, txt in checks_ok), checks_ok)

        # Drift a shipped bus file and point an agent cwd at the live bus root
        (self.bus / "bus.py").write_text((self.bus / "bus.py").read_text(encoding="utf-8") + "\n# custom\n", encoding="utf-8")
        checks_warn = self.bridge._doctor.live_install_checks({"S": {"cwd": str(self.bus)}})
        self.assertTrue(any(lvl == "warn" and "working folder points at the live LatchCrew bus" in txt for lvl, txt in checks_warn), checks_warn)
        self.assertTrue(any(lvl == "warn" and "local modification(s)" in txt for lvl, txt in checks_warn), checks_warn)

    def test_premade_reapply_flow_posts_ask_with_attachments_and_form_function_first(self):
        local_mods.record_baseline(self.bus, core_dir=ROOT / "core", app_root=ROOT, version="10.2.1")
        (self.bus / "bus.py").write_text((self.bus / "bus.py").read_text(encoding="utf-8") + "\n# local edit\n", encoding="utf-8")
        saved = self.bridge.save_local_mods_snapshot("Keep my custom bus helper")
        self.assertTrue(saved["ok"], saved)

        # Ensure agent S is configured & enabled
        work = self.bus / "work-s"; work.mkdir(exist_ok=True)
        (self.bus / "agents.json").write_text(json.dumps({
            "agents": {"S": {"enabled": True, "cwd": str(work), "cmd": ["python", "-c", "pass", "{prompt}"]}}
        }), encoding="utf-8")

        preview = self.bridge.preview_reapply_flow("S", saved["id"])
        self.assertTrue(preview["ok"], preview)
        self.assertIn("FORM & FUNCTION FIRST", preview["body"])
        self.assertEqual(len(preview["attachments"]), 3)

        started = self.bridge.start_reapply_flow("S", saved["id"])
        self.assertTrue(started["ok"], started)
        mid = started["id"]
        msgs = self.bridge._bus.load()
        posted = next(m for m in msgs if m.id == mid)
        self.assertEqual(posted.kind, "ask")
        self.assertEqual(posted.topic, "reapply-mods")
        self.assertIn(self.bridge._bus.NAMES["S"], posted.to)
        open_asks = self.bridge._bus.open_asks(msgs)
        open_posted = next(m for m in open_asks if m.id == mid)
        self.assertIn("S", open_posted.waiting)
        attached = set(self.bridge._bus.attachments_of(posted))
        self.assertEqual(attached, {"BRIEF.md", "changes.diff.txt", "settings-snapshot.json"})

        # Read-only mode blocks starting the flow
        self.bridge.readonly = True
        self.assertFalse(self.bridge.start_reapply_flow("S", saved["id"])["ok"])

    def test_task_16_reapply_exists_and_fits_limits(self):
        tasks_data = json.loads((ROOT / "core" / "tasks.json").read_text(encoding="utf-8"))
        t16 = next((t for t in tasks_data["tasks"] if t["n"] == 16), None)
        self.assertIsNotNone(t16)
        self.assertIn("Reapply", t16["name"])
        sample = t16["steps"][0]["text"].format(snapshot="20261219-013000-pre_update-v10.2.1")
        self.assertLessEqual(len(sample), 200)
        self.assertIn("form and function first", sample.lower())

    def test_ui_wiring_has_banner_settings_pane_and_reapply_controls(self):
        html = (ROOT / "ui" / "index.html").read_text(encoding="utf-8")
        js = (ROOT / "ui" / "app.js").read_text(encoding="utf-8")
        for el_id in (
            "local-mods-banner", "btn-lm-banner-open", "btn-lm-banner-dismiss",
            "lm-privacy-checks", "lm-drift-list", "lm-guard-toggle", "lm-auto-snap-toggle",
            "lm-brief-note", "btn-lm-preview", "btn-lm-save-snap", "btn-lm-export-zip",
            "lm-reapply-snapshot", "lm-reapply-agent", "btn-lm-reapply-start", "upd-local-mods-note",
        ):
            self.assertIn(f'id="{el_id}"', html)
        for fn in (
            "get_local_mods", "save_local_mods_prefs", "preview_local_mods_snapshot",
            "save_local_mods_snapshot", "export_local_mods_bundle", "preview_reapply_flow", "start_reapply_flow",
        ):
            self.assertIn(fn, js)


if __name__ == "__main__":
    unittest.main(verbosity=2)
