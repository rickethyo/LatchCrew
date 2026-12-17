import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from build_exe import digest, verify_manifest


class PackagingTests(unittest.TestCase):
    def test_manifest_rejects_tampering_extra_files_and_path_escape(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            exe = root / "LatchCrew.exe"; exe.write_bytes(b"fixture")
            data = {"format": 1, "entry": "LatchCrew.exe", "files": {"LatchCrew.exe": digest(exe)}}
            manifest = root / "manifest.json"
            manifest.write_text(json.dumps(data))
            self.assertEqual(verify_manifest(root)["entry"], "LatchCrew.exe")
            exe.write_bytes(b"modified")
            with self.assertRaises(ValueError): verify_manifest(root)
            exe.write_bytes(b"fixture")
            extra = root / "extra.dll"; extra.write_bytes(b"unexpected")
            with self.assertRaises(ValueError): verify_manifest(root)
            extra.unlink()
            data["files"] = {"../outside.exe": digest(exe)}; manifest.write_text(json.dumps(data))
            with self.assertRaises(ValueError): verify_manifest(root)


class FreshInstallTests(unittest.TestCase):
    def test_archive_is_complete_and_fresh_bus_has_no_old_state(self):
        from install_v8 import CORE_FILES, archive_and_replace, inventory
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); core=root/'core';core.mkdir()
            for name in CORE_FILES:(core/name).write_text('# fixture '+name)
            live=root/'latchcrew';live.mkdir();(live/'bus.py').write_text('old core')
            (live/'msgs').mkdir();(live/'msgs'/'R1.md').write_text('keep this message')
            (live/'agents.json').write_text('old configuration')
            before=inventory(live)
            receipt=archive_and_replace(live,core)
            self.assertEqual(inventory(Path(receipt['archive'])),before)
            self.assertFalse((live/'agents.json').exists())
            self.assertEqual(list((live/'msgs').iterdir()),[])
            self.assertTrue((live/'bus.py').is_file())

    def test_failed_switch_restores_original_bus(self):
        from install_v8 import CORE_FILES, archive_and_replace, inventory
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);core=root/'core';core.mkdir()
            for name in CORE_FILES:(core/name).write_text('# fixture')
            live=root/'latchcrew';live.mkdir();(live/'bus.py').write_text('original')
            before=inventory(live);rename=Path.rename
            def fail_prepared(path,target):
                if '.new-' in path.name: raise OSError('simulated switching failure')
                return rename(path,target)
            with patch.object(Path,'rename',fail_prepared):
                with self.assertRaises(OSError):archive_and_replace(live,core)
            self.assertEqual(inventory(live),before)

if __name__ == "__main__": unittest.main(verbosity=2)
