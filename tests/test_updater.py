"""Updater checks against a fake opener: no network, no real installer runs."""
import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock
import ssl
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "core"))
import updater
from updater import UpdateError

PAYLOAD = b"installer-bytes" * 1000
SHA = hashlib.sha256(PAYLOAD).hexdigest()
BASE = "https://github.com/rickethyo/LatchCrew/releases/download/v1.2.0/"


class Resp(io.BytesIO):
    def __enter__(self): return self
    def __exit__(self, *a): self.close()


def release(**kw):
    rel = {"tag_name": "v1.2.0", "html_url": "https://github.com/x", "body": "notes", "draft": False, "prerelease": False,
           "assets": [{"name": "LatchCrew-Setup.exe", "browser_download_url": BASE + "LatchCrew-Setup.exe", "size": len(PAYLOAD),
                       "digest": "sha256:" + SHA}]}
    rel.update(kw); return rel


def opener_for(rel, files=None, payload=PAYLOAD):
    files = files or {}
    def opener(url, headers=None):
        if url.endswith("/releases/latest"): return Resp(json.dumps(rel).encode())
        if url in files: return Resp(files[url])
        if url.endswith(".exe"): return Resp(payload)
        raise OSError("404")
    return opener


class UpdaterTests(unittest.TestCase):
    @unittest.skipUnless(sys.platform == "win32", "Windows native trust validation")
    def test_windows_uses_native_trust_with_hostname_and_chain_validation(self):
        import truststore
        context = updater._https_context()
        self.assertIsInstance(context, truststore.SSLContext)
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(context.check_hostname)

    def test_non_windows_uses_verified_default_context(self):
        with mock.patch.object(updater.sys, "platform", "linux"):
            context = updater._https_context()
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(context.check_hostname)

    def test_versions(self):
        self.assertTrue(updater.is_newer("v1.2.0", "1.1.9"))
        self.assertFalse(updater.is_newer("1.2", "1.2.0"))
        self.assertTrue(updater.is_newer("v2", "1.9.9"))
        with self.assertRaises(UpdateError): updater.parse_version("nightly")

    def test_malformed_version_suffix_rejected(self):
        for bad in ("1.2junk", "v1.2.0-beta", "1.2.", "1..2", "1.2 x"):
            with self.assertRaises(UpdateError, msg=bad): updater.parse_version(bad)
        self.assertEqual(updater.parse_version(" v1.2.3 "), (1, 2, 3))

    def test_latest_404_means_no_release(self):
        def opener(url, headers=None):
            raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
        self.assertIsNone(updater.check_for_update("1.0", opener=opener, platform="win32"))

    def test_other_http_errors_still_fail(self):
        def opener(url, headers=None):
            raise urllib.error.HTTPError(url, 500, "Boom", {}, None)
        with self.assertRaises(UpdateError): updater.check_for_update("1.0", opener=opener, platform="win32")

    def test_redirect_to_untrusted_host_refused(self):
        h = updater._TrustedRedirects()
        req = urllib.request.Request("https://github.com/a")
        with self.assertRaises(UpdateError):
            h.redirect_request(req, None, 302, "Found", {}, "https://evil.example/x.exe")
        with self.assertRaises(UpdateError):
            h.redirect_request(req, None, 302, "Found", {}, "http://github.com/x.exe")
        self.assertIsNotNone(h.redirect_request(req, None, 302, "Found", {}, "https://objects.githubusercontent.com/x.exe"))

    def test_up_to_date_and_prerelease(self):
        self.assertIsNone(updater.check_for_update("1.2.0", opener=opener_for(release()), platform="win32"))
        self.assertIsNone(updater.check_for_update("1.0", opener=opener_for(release(prerelease=True)), platform="win32"))

    def test_finds_asset_and_digest(self):
        info = updater.check_for_update("1.0", opener=opener_for(release()), platform="win32")
        self.assertEqual((info.version, info.asset_name, info.sha256), ("1.2.0", "LatchCrew-Setup.exe", SHA))

    def test_checksum_sidecar_file(self):
        rel = release()
        rel["assets"][0].pop("digest")
        rel["assets"].append({"name": "LatchCrew-Setup.exe.sha256", "browser_download_url": BASE + "s.sha256", "size": 70})
        info = updater.check_for_update("1.0", opener=opener_for(rel, {BASE + "s.sha256": f"{SHA}  LatchCrew-Setup.exe\n".encode()}), platform="win32")
        self.assertEqual(info.sha256, SHA)

    def test_no_installer_for_platform(self):
        with self.assertRaises(UpdateError): updater.check_for_update("1.0", opener=opener_for(release()), platform="darwin")

    def test_untrusted_url_refused(self):
        rel = release(); rel["assets"][0]["browser_download_url"] = "https://evil.example/x.exe"
        with self.assertRaises(UpdateError): updater.check_for_update("1.0", opener=opener_for(rel), platform="win32")
        with self.assertRaises(UpdateError): updater.check_for_update("1.0", repo="../x", opener=opener_for(release()))

    def test_download_verified(self):
        info = updater.check_for_update("1.0", opener=opener_for(release()), platform="win32")
        with tempfile.TemporaryDirectory() as d:
            seen = []
            p = updater.download_verified(info, d, opener_for(release()), progress=lambda a, b: seen.append(a))
            self.assertEqual(p.read_bytes(), PAYLOAD); self.assertTrue(seen)
            self.assertEqual([x.name for x in Path(d).iterdir()], ["LatchCrew-Setup.exe"])

    def test_bad_checksum_deletes_file(self):
        info = updater.check_for_update("1.0", opener=opener_for(release()), platform="win32")
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(UpdateError): updater.download_verified(info, d, opener_for(release(), payload=b"tampered"))
            self.assertEqual(list(Path(d).iterdir()), [])

    def test_missing_checksum_refused(self):
        rel = release(); rel["assets"][0].pop("digest")
        info = updater.check_for_update("1.0", opener=opener_for(rel), platform="win32")
        self.assertIsNone(info.sha256)
        with tempfile.TemporaryDirectory() as d, self.assertRaises(UpdateError):
            updater.download_verified(info, d, opener_for(rel))

    def test_install_needs_confirmation(self):
        calls = []
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "Setup.exe"; f.write_bytes(b"x")
            with self.assertRaises(UpdateError): updater.install_update(f, run=lambda *a, **k: calls.append(a))
            with self.assertRaises(UpdateError): updater.install_update(f, confirmed="yes", run=lambda *a, **k: calls.append(a))
            self.assertEqual(calls, [])
            updater.install_update(f, confirmed=True, silent=True, run=lambda c, **k: calls.append(c))
            self.assertEqual(calls, [[str(f), "/VERYSILENT", "/NORESTART"]])


if __name__ == "__main__":
    unittest.main()
