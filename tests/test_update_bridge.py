import hashlib
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_bridge
import bridge as desktop_bridge


class InlineThread:
    def __init__(self, target, **kwargs): self.target = target
    def start(self): self.target()


class UpdateBridgeTests(unittest.TestCase):
    def setUp(self):
        self.fixture = test_bridge.BridgeTests(); self.fixture.setUp()
        self.bridge = self.fixture.bridge
        self.patch = patch.object(desktop_bridge.threading, "Thread", InlineThread); self.patch.start()

    def tearDown(self): self.patch.stop(); self.fixture.tearDown()

    def info(self):
        digest = hashlib.sha256(b"installer-fixture").hexdigest()
        return desktop_bridge.release_updater.UpdateInfo("99.0.0", "v99.0.0", "Release notes",
            "https://github.com/rickethyo/LatchCrew/releases/tag/v99.0.0", "LatchCrew-Setup.exe",
            "https://github.com/rickethyo/LatchCrew/releases/download/v99.0.0/LatchCrew-Setup.exe", 17, digest)

    def test_available_download_install_requires_explicit_confirmation(self):
        with patch.object(desktop_bridge.release_updater, "check_for_update", return_value=self.info()):
            self.assertTrue(self.bridge.check_updates()["ok"])
        self.assertEqual(self.bridge.get_snapshot()["updater"]["phase"], "available")
        path = self.fixture.tmp / "LatchCrew-Setup.exe"; path.write_bytes(b"installer-fixture")
        with patch.object(desktop_bridge.release_updater, "download_verified", return_value=path):
            self.assertTrue(self.bridge.download_update()["ok"])
        self.assertEqual(self.bridge.get_snapshot()["updater"]["phase"], "downloaded")
        with patch.object(desktop_bridge.release_updater, "install_update") as install:
            self.assertFalse(self.bridge.install_update()["ok"]); install.assert_not_called()
            self.assertTrue(self.bridge.install_update(True)["ok"])
            install.assert_called_once_with(path, confirmed=True)

    def test_modified_download_is_not_executed(self):
        self.bridge._update_info = self.info()
        path = self.fixture.tmp / "LatchCrew-Setup.exe"; path.write_bytes(b"tampered")
        self.bridge._update_file = path
        with patch.object(desktop_bridge.release_updater, "install_update") as install:
            self.bridge.install_update(True); install.assert_not_called()
        self.assertEqual(self.bridge.get_snapshot()["updater"]["phase"], "error")

    def test_readonly_does_not_check_download_or_install(self):
        self.bridge.readonly = True
        with patch.object(desktop_bridge.release_updater, "check_for_update") as check:
            self.assertFalse(self.bridge.check_updates()["ok"]); check.assert_not_called()
        self.assertFalse(self.bridge.download_update()["ok"])
        self.assertFalse(self.bridge.install_update(True)["ok"])

    def test_no_release_is_reported_without_an_available_installer(self):
        with patch.object(desktop_bridge.release_updater, "check_for_update", return_value=None):
            self.bridge.check_updates()
        state = self.bridge.get_snapshot()["updater"]
        self.assertEqual(state["phase"], "up_to_date")
        self.assertFalse(state["update_available"])


if __name__ == "__main__": unittest.main(verbosity=2)
