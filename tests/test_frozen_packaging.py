"""Opt-in real executables: RUN_FROZEN_PACKAGING=1 python -m unittest discover -s tests -p test_frozen_packaging.py -v"""
import json
import configparser
import os
from pathlib import Path
import statistics
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import build_exe


@unittest.skipUnless(os.name == "nt" and os.environ.get("RUN_FROZEN_PACKAGING") == "1", "opt-in frozen Windows verification")
class FrozenPackagingTests(unittest.TestCase):
    def test_installer_preflight_checks_github_without_initializing_app_data(self):
        result = self.root / "preflight.ini"
        profile = self.root / "unused-profile"
        subprocess.run([str(self.entry), "--installer-preflight", "check", "--result", str(result)],
            cwd=self.root, env=dict(os.environ, LOCALAPPDATA=str(profile)), check=True, timeout=60)
        data = configparser.ConfigParser(); data.read(result, encoding="utf-16")
        self.assertIn(data["preflight"]["status"], ("current", "available"))
        self.assertFalse(profile.exists())

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="v8-frozen-test-")
        self.root = Path(self.tmp.name)
        self.bus = self.root / "bus"
        self.onefile = ROOT / "dist" / "v8-onefile"
        self.onedir = ROOT / "dist" / "v8-onedir"
        self.entry = self.onefile / build_exe.verify_manifest(self.onefile)["entry"]
        subprocess.run([str(self.entry), "--initialize-bus", "--bus-dir", str(self.bus)], cwd=self.root, check=True, timeout=30)

    def tearDown(self): self.tmp.cleanup()

    def configure_paused_fixture(self):
        (self.bus / "agents.json").write_text(json.dumps({"poll_seconds": 0.1, "agents": {"S": {
            "enabled": False, "cmd": [sys.executable, "{prompt}"], "cwd": str(self.bus)}}}))
        (self.bus / "state" / "dispatch.paused").write_text("isolated test: never launch agents")

    def test_startup_comparison_from_unrelated_working_directory(self):
        self.configure_paused_fixture()
        result = {}
        for mode, payload in (("onedir", self.onedir), ("onefile", self.onefile)):
            samples = build_exe.benchmark(payload, self.bus)
            result[mode] = {"median_window_loaded_seconds": statistics.median(v["process_to_window_loaded_seconds"] for v in samples), "samples": samples}
        (ROOT / "build" / "v8-startup-comparison.json").write_text(json.dumps(result, indent=2))
        print(json.dumps(result), flush=True)

    def test_setup_opens_on_fresh_bus_without_starting_dispatcher(self):
        report = self.root / "setup.json"
        subprocess.run([str(self.entry), "--setup", "--bus-dir", str(self.bus), "--startup-report", str(report), "--smoke-launch"],
                       cwd=self.root, check=True, timeout=30)
        self.assertTrue(report.exists())
        self.assertFalse((self.bus / "agents.json").exists())
        self.assertFalse((self.bus / "state" / "dispatch.lock").exists())

    def test_onefile_dispatcher_outlives_parent_with_independent_runtime(self):
        self.configure_paused_fixture()
        report = self.root / "lifetime.json"
        pid, runtime = None, None
        try:
            subprocess.run([str(self.entry), "--bus-dir", str(self.bus), "--lifecycle-probe", "--startup-report", str(report)],
                           cwd=self.root, check=True, timeout=30)
            state = json.loads(report.read_text()); pid = state.get("pid")
            self.assertTrue(state["ok"], state)
            time.sleep(1)
            child = json.loads((self.bus / "state" / "desktop-dispatch-runtime.json").read_text())
            runtime = Path(child["runtime"])
            self.assertNotEqual(str(runtime), state["parent_runtime"])
            self.assertTrue(runtime.is_dir(), "child runtime disappeared when the parent exited")
            self.assertEqual(child["pid"], pid)
        finally:
            if pid:
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True)
                # Wait for the onefile bootloader to release its inherited log handle.
                deadline = time.monotonic() + 8
                while runtime and runtime.exists() and time.monotonic() < deadline: time.sleep(0.1)


if __name__ == "__main__": unittest.main(verbosity=2)
