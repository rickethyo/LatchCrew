"""Real isolated dispatcher/Windows mutex checks, without touching the live bus."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from lifecycle import DispatcherController, SingleInstance


class LifecycleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="busdesk-lifecycle-")
        self.bus = Path(self.tmp.name).resolve()   # a CI temp folder can be a short 8.3 path
        for name in ("bus.py", "party_names.py", "receipt_store.py", "dispatch.py", "doctor.py", "align.py", "limits.py"):
            shutil.copy2(ROOT / "core" / name, self.bus / name)
        for name in ("msgs", "state", "claims", "tasks"): (self.bus / name).mkdir()
        (self.bus / "agents.json").write_text(json.dumps({"poll_seconds": 0.1, "agents": {"S": {"enabled": False, "cmd": ["python"]}}}))
        (self.bus / "state" / "dispatch.paused").write_text("test: never launch agents or align repositories")
        for name in ("bus", "dispatch", "doctor", "align", "limits"): sys.modules.pop(name, None)
        self.controller = DispatcherController(self.bus)
        self.pid = None

    def tearDown(self):
        if self.pid:
            if os.name == "nt": subprocess.run(["taskkill", "/F", "/PID", str(self.pid)], capture_output=True)
            else:
                try: os.kill(self.pid, 15)
                except ProcessLookupError: pass
        # taskkill returns before Windows closes the killed dispatcher's handle on its log, so retry briefly.
        deadline = time.monotonic() + 10
        while True:
            try:
                self.tmp.cleanup()
                return
            except PermissionError:
                if time.monotonic() > deadline: raise
                time.sleep(0.2)

    def test_readonly_never_mutates_or_starts(self):
        before = {str(p): p.read_bytes() for p in self.bus.rglob("*") if p.is_file()}
        readonly = DispatcherController(self.bus, readonly=True)
        self.assertFalse(readonly.start()["ok"])
        self.assertFalse(readonly.toggle_pause()["ok"])
        self.assertEqual(before, {str(p): p.read_bytes() for p in self.bus.rglob("*") if p.is_file()})

    def test_background_start_reuses_dispatcher_and_keeps_pause(self):
        first = self.controller.start()
        self.assertTrue(first["ok"], first)
        self.pid = first["pid"]
        self.assertTrue(first["paused"])
        second = self.controller.start()
        self.assertEqual(second["pid"], self.pid)
        self.assertEqual(self.controller.command()[-2:], ["--bus-dir", str(self.bus)])

    def test_pause_status_round_trip(self):
        self.assertTrue(self.controller.status()["paused"])
        self.assertFalse(self.controller.toggle_pause()["paused"])
        self.assertTrue(self.controller.toggle_pause()["paused"])

    @unittest.skipUnless(os.name == "nt", "Windows kernel mutex")
    def test_second_instance_exits_and_crash_releases_mutex(self):
        guard = SingleInstance(self.bus)
        self.assertTrue(guard.acquire())
        code = "from lifecycle import SingleInstance; import sys; g=SingleInstance(sys.argv[1]); print(g.acquire()); g.close()"
        try:
            result = subprocess.run([sys.executable, "-c", code, str(self.bus)], cwd=ROOT, capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.strip(), "False")
        finally: guard.close()
        other = SingleInstance(self.bus)
        try: self.assertTrue(other.acquire())
        finally: other.close()


if __name__ == "__main__": unittest.main(verbosity=2)
