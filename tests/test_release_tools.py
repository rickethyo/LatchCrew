"""One version owner: the version lives in three places that must agree, and set_version changes them together."""
import importlib.util
from pathlib import Path
import re
import shutil
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("set_version", ROOT / "tools" / "set_version.py")
set_version = importlib.util.module_from_spec(spec); spec.loader.exec_module(set_version)


def versions(root):
    app = re.search(r'VERSION = "([^"]+)"', (root / "app_version.py").read_text(encoding="utf-8")).group(1)
    iss = re.search(r'#define AppVersion "([^"]+)"', (root / "installer" / "latchcrew.iss").read_text(encoding="utf-8")).group(1)
    wn = re.search(r'CHANGES = \(\s*\("([^"]+)"', (root / "whats_new.py").read_text(encoding="utf-8")).group(1)
    return app, iss, wn


class ReleaseToolTests(unittest.TestCase):
    def test_versions_agree(self):
        app, iss, wn = versions(ROOT)
        self.assertEqual(app, iss, "app_version.py and installer/latchcrew.iss must match")
        self.assertEqual(app, wn, "whats_new.py needs an entry for this version")

    def copy(self):
        tmp = Path(tempfile.mkdtemp(prefix="latch-version-")); self.addCleanup(shutil.rmtree, tmp, True)
        (tmp / "installer").mkdir()
        for name in ("app_version.py", "whats_new.py", "installer/latchcrew.iss"): shutil.copy2(ROOT / name, tmp / name)
        return tmp

    def test_set_version_updates_all_three(self):
        tmp = self.copy()
        old = set_version.current(tmp)
        major, minor, patch = map(int, old.split("."))
        new = f"{major}.{minor}.{patch + 1}"
        self.assertEqual(set_version.set_version(new, ["Fixed a thing."], tmp), old)
        self.assertEqual(versions(tmp), (new, new, new))
        self.assertIn("'Fixed a thing.'", (tmp / "whats_new.py").read_text(encoding="utf-8"))
        compile((tmp / "whats_new.py").read_text(encoding="utf-8"), "whats_new.py", "exec")

    def test_set_version_refuses_bad_input(self):
        tmp = self.copy(); old = set_version.current(tmp)
        for v, notes in ((old, ["x"]), ("1.0.0", ["x"]), ("9.x", ["x"]), ("99.0.0", []), ("99.0.0", ["  "])):
            with self.assertRaises(ValueError): set_version.set_version(v, notes, tmp)
        self.assertEqual(versions(tmp)[0], old)

    def test_checklist_covers_the_walkthrough(self):
        text = (ROOT / "docs" / "RELEASE-CHECKLIST.md").read_text(encoding="utf-8")
        for words in ("SHA-256", "First install", "Upgrade", "Offline", "Update check", "sign-in", "answers an ask"):
            self.assertIn(words, text)


if __name__ == "__main__":
    unittest.main()
