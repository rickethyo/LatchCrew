"""Installer release selection and handoff, with no network or real installs."""
import configparser
import hashlib
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import installer_preflight as preflight


class PreflightTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.binary = self.root / "setup.exe"
        self.binary.write_bytes(b"installer fixture")
        self.sha = hashlib.sha256(self.binary.read_bytes()).hexdigest()
        self.info = preflight.updater.UpdateInfo("2.0", "v2.0", "", "https://github.com/example/app/releases",
            "setup.exe", "https://github.com/example/app/releases/download/v2.0/setup.exe", 17, self.sha)

    def test_current_does_not_download_or_initialize_data(self):
        with mock.patch.object(preflight.updater, "check_for_update", return_value=None), \
                mock.patch.object(preflight.updater, "download_verified") as download:
            result = self.root / "result.ini"
            self.assertEqual(preflight.main(["--installer-preflight", "check", "--result", str(result)]), 0)
            data = configparser.ConfigParser(); data.read(result, encoding="utf-16")
            self.assertEqual(data["preflight"]["status"], "current")
            download.assert_not_called()
            self.assertEqual({p.name for p in self.root.iterdir()}, {"setup.exe", "result.ini"})

    def test_newer_offer_does_not_download_without_choice(self):
        with mock.patch.object(preflight.updater, "check_for_update", return_value=self.info), \
                mock.patch.object(preflight.updater, "download_verified") as download:
            self.assertEqual(preflight.check("1.0"), {"status": "available", "version": "2.0"})
            download.assert_not_called()

    def test_download_uses_shared_verified_updater(self):
        with mock.patch.object(preflight.updater, "check_for_update", return_value=self.info), \
                mock.patch.object(preflight.tempfile, "mkdtemp", return_value=str(self.root)), \
                mock.patch.object(preflight.updater, "download_verified", return_value=self.binary) as download:
            result = preflight.check("1.0", download=True)
            self.assertEqual(result["status"], "downloaded")
            self.assertEqual(result["sha256"], self.sha)
            download.assert_called_once_with(self.info, str(self.root))

    def test_unsigned_checksum_metadata_and_network_errors_are_reported(self):
        from dataclasses import replace
        for info, error in ((replace(self.info, sha256=None), None), (None, OSError("offline"))):
            with mock.patch.object(preflight.updater, "check_for_update", return_value=info, side_effect=error):
                result = self.root / "failure.ini"
                self.assertEqual(preflight.main(["--installer-preflight", "check", "--result", str(result)]), 1)
                data = configparser.ConfigParser(); data.read(result, encoding="utf-16")
                self.assertEqual(data["preflight"]["status"], "error")
                self.assertTrue(data["preflight"]["message"])

    def test_handoff_waits_for_old_installer_and_rechecks_payload(self):
        events = []
        def wait(pid, ready):
            self.assertEqual(pid, 123)
            ready(); events.append("parent exited")
            self.binary.with_suffix(".approved").write_text("approved", encoding="ascii")
        with mock.patch.object(preflight.subprocess, "Popen") as run:
            preflight.handoff(self.binary, self.sha, 123, lambda: events.append("ready"), wait=wait, run=run)
            self.assertEqual(events, ["ready", "parent exited"])
            self.assertEqual(run.call_args.args[0], [str(self.binary)])
            self.assertEqual(run.call_args.kwargs["env"]["PYINSTALLER_RESET_ENVIRONMENT"], "1")

    def test_handoff_refuses_changed_payload_or_missing_approval(self):
        with mock.patch.object(preflight.subprocess, "Popen") as run:
            with self.assertRaises(preflight.updater.UpdateError):
                preflight.handoff(self.binary, "0" * 64, 123, lambda: None, wait=lambda *a: None, run=run)
            with self.assertRaises(preflight.updater.UpdateError):
                preflight.handoff(self.binary, self.sha, 123, lambda: None, wait=lambda *a: None, run=run)
            def tamper(*args):
                self.binary.with_suffix(".approved").write_text("approved", encoding="ascii")
                self.binary.write_bytes(b"changed")
            with self.assertRaises(preflight.updater.UpdateError):
                preflight.handoff(self.binary, self.sha, 123, lambda: None, wait=tamper, run=run)
            run.assert_not_called()


if __name__ == "__main__": unittest.main()
