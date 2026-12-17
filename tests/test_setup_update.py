"""Setup checks for a newer release when it opens and installs it only on the user's explicit yes."""
import hashlib
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import setup_bridge


class InlineThread:
    def __init__(self, target, **kwargs): self.target = target
    def start(self): self.target()


def info(sha=hashlib.sha256(b"installer-fixture").hexdigest()):
    return setup_bridge.release_updater.UpdateInfo("99.0.0", "v99.0.0", "Release notes",
        "https://github.com/rickethyo/LatchCrew/releases/tag/v99.0.0", "LatchCrew-v8-Setup.exe",
        "https://github.com/rickethyo/LatchCrew/releases/download/v99.0.0/LatchCrew-v8-Setup.exe", 17, sha)


class SetupUpdateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.bridge = setup_bridge.SetupBridge(self.tmp)
        self.thread = patch.object(setup_bridge.threading, "Thread", InlineThread); self.thread.start()

    def tearDown(self): self.thread.stop()

    def test_newer_release_is_offered(self):
        with patch.object(setup_bridge.release_updater, "check_for_update", return_value=info()) as check:
            self.assertTrue(self.bridge.check_updates()["ok"])
        check.assert_called_once_with(setup_bridge.VERSION)
        state = self.bridge.get_update_status()
        self.assertEqual((state["phase"], state["latest_version"], state["update_available"], state["can_install"]),
                         ("available", "99.0.0", True, True))

    def test_up_to_date_and_offline_let_setup_continue(self):
        with patch.object(setup_bridge.release_updater, "check_for_update", return_value=None):
            self.bridge.check_updates()
        self.assertEqual(self.bridge.get_update_status()["phase"], "up_to_date")
        with patch.object(setup_bridge.release_updater, "check_for_update",
                          side_effect=setup_bridge.release_updater.UpdateError("Could not reach api.github.com")):
            self.bridge.check_updates()
        state = self.bridge.get_update_status()
        self.assertEqual(state["phase"], "error"); self.assertIn("api.github.com", state["error"])

    def test_release_without_checksum_is_not_installable(self):
        with patch.object(setup_bridge.release_updater, "check_for_update", return_value=info(sha=None)):
            self.bridge.check_updates()
        self.assertFalse(self.bridge.get_update_status()["can_install"])

    def test_install_needs_confirmation_then_closes_setup(self):
        self.bridge._window = MagicMock()
        with patch.object(setup_bridge.release_updater, "check_for_update", return_value=info()):
            self.bridge.check_updates()
        path = self.tmp / "LatchCrew-v8-Setup.exe"; path.write_bytes(b"installer-fixture")
        with patch.object(setup_bridge.release_updater, "download_verified", return_value=path) as download:
            self.assertTrue(self.bridge.download_update()["ok"])
        self.assertEqual(download.call_args.args[1], self.tmp.resolve() / "state" / "updates")
        self.assertEqual(self.bridge.get_update_status()["phase"], "downloaded")
        with patch.object(setup_bridge.release_updater, "install_update") as install:
            self.assertFalse(self.bridge.install_update()["ok"]); install.assert_not_called()
            self.assertTrue(self.bridge.install_update(True)["ok"])
            install.assert_called_once_with(path, confirmed=True)
        self.assertEqual(self.bridge.get_update_status()["phase"], "installer_started")
        self.bridge._window.destroy.assert_called_once()

    def test_changed_installer_is_not_run(self):
        self.bridge._update_info = info()
        path = self.tmp / "LatchCrew-v8-Setup.exe"; path.write_bytes(b"tampered")
        self.bridge._update_file = path
        with patch.object(setup_bridge.release_updater, "install_update") as install:
            self.bridge.install_update(True); install.assert_not_called()
        self.assertEqual(self.bridge.get_update_status()["phase"], "error")

    def test_download_needs_a_checked_release(self):
        self.assertFalse(self.bridge.download_update()["ok"])
        self.assertFalse(self.bridge.install_update(True)["ok"])


if __name__ == "__main__": unittest.main(verbosity=2)
