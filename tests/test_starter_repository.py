"""Starter repository supports the no-checkout setup path without writing to GitHub."""
from pathlib import Path
import shutil
import tempfile
import unittest

import starter_repository


@unittest.skipUnless(shutil.which("git"), "Git is not installed")
class StarterRepositoryTests(unittest.TestCase):
    def test_create_and_open_a_new_local_checkout_without_a_git_identity(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp).resolve() / "My project"
            created = starter_repository.prepare("create", str(path))
            self.assertTrue(created["ok"], created)
            self.assertFalse(created["hasCommit"])
            self.assertEqual(Path(created["path"]), path)
            self.assertTrue((path / ".git").is_dir())
            opened = starter_repository.prepare("open", str(path))
            self.assertEqual(opened, created)
            self.assertFalse(starter_repository.prepare("create", str(path))["ok"])
