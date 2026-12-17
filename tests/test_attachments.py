import contextlib, io, os, shutil, subprocess, sys, tempfile, types, unittest
from pathlib import Path

CORE = Path(__file__).resolve().parents[1] / "core"


class AttachmentTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="lc-att-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.bus_dir = self.tmp / "bus"
        for d in ("msgs", "claims", "state", "tasks"): (self.bus_dir / d).mkdir(parents=True)
        for name in ("bus.py", "party_names.py", "receipt_store.py"): shutil.copy2(CORE / name, self.bus_dir / name)
        (self.bus_dir / "names.json").write_text('{"A": "Ann", "S": "Ben", "G": "Cy", "R": "Sam"}', encoding="utf-8")
        (self.bus_dir / "agents.json").write_text('{"agents": {}}', encoding="utf-8")
        for k in ("bus", "party_names", "receipt_store"): sys.modules.pop(k, None)
        sys.path.insert(0, str(self.bus_dir))
        import bus
        self.bus = bus
        self.addCleanup(lambda: (sys.path.remove(str(self.bus_dir)), sys.modules.pop("bus", None)))
        self.photo = self.tmp / "my photo (1).png"; self.photo.write_bytes(b"\x89PNG fake")
        self.sound = self.tmp / "memo.MP3"; self.sound.write_bytes(b"ID3 fake")

    def post(self, *args, **kwargs):
        with contextlib.redirect_stdout(io.StringIO()): return self.bus.post(*args, **kwargs)

    def test_files_are_stored_with_the_message_and_listed_for_agents(self):
        mid = self.post("R", "Ann", "ask", "what is this?", attach=[self.photo, self.sound])
        msg = next(m for m in self.bus.load() if m.id == mid)
        self.assertEqual(self.bus.attachments_of(msg), ["my photo _1_.png", "memo.mp3"])
        self.assertEqual(Path(self.bus.attachment_path(mid, "memo.mp3")).read_bytes(), b"ID3 fake")
        out = io.StringIO()
        with contextlib.redirect_stdout(out): self.bus.c_show(types.SimpleNamespace(ids=[mid], reader=None, as_=None, card=False))
        self.assertIn("attachment: " + str(self.bus_dir / "attachments" / mid / "memo.mp3"), out.getvalue())
        self.assertEqual(os.listdir(self.bus_dir / "attachments"), [mid])   # no staging folder left behind

    def test_refusals_leave_nothing_behind(self):
        script = self.tmp / "run.bat"; script.write_text("echo hi")
        big = self.tmp / "big.png"; big.write_bytes(b"0" * (10 * 1024 * 1024 + 1))
        for bad, why in ((script, "not allowed"), (big, "too big"), (self.tmp / "none.png", "not found"),
                         ([self.photo] * 6, "too many")):
            with self.assertRaises(SystemExit) as caught: self.post("R", "Ann", "fyi", "x", attach=bad if isinstance(bad, list) else [bad])
            self.assertIn(why, str(caught.exception))
        self.assertEqual(self.bus.load(), [])
        self.assertEqual(os.listdir(self.bus_dir / "attachments"), [])

    def test_the_apps_attach_context_applies_once_and_path_tricks_fail(self):
        with self.bus.with_attachments([self.photo]):
            first = self.post("R", "Ann", "fyi", "one"); second = self.post("R", "Ann", "fyi", "two")
        by = {m.id: m for m in self.bus.load()}
        self.assertEqual(len(self.bus.attachments_of(by[first])), 1)
        self.assertEqual(self.bus.attachments_of(by[second]), [])
        self.assertIsNone(self.bus.attachment_path(first, "..\\..\\bus.py"))
        self.assertIsNone(self.bus.attachment_path("..", "x.png"))

    def test_cli_post_accepts_attach(self):
        r = subprocess.run([sys.executable, "-B", str(self.bus_dir / "bus.py"), "post", "A", "R", "--fyi", "see this",
                            "--attach", str(self.photo)], capture_output=True, text=True, cwd=self.bus_dir,
                           env={**os.environ, "LATCHCREW_AGENT": "A"})
        self.assertIn("posted A1", r.stdout, r.stdout + r.stderr)
        self.assertTrue((self.bus_dir / "attachments" / "A1").is_dir())


if __name__ == "__main__":
    unittest.main()


class BridgeAttachmentTests(unittest.TestCase):
    def test_app_send_shows_media_in_snapshot_and_reads_it_back(self):
        sys.path.insert(0, str(CORE.parent))
        from bridge import BusBridge
        tmp = Path(tempfile.mkdtemp(prefix="lc-attb-")).resolve()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        for name in ("bus.py", "party_names.py", "receipt_store.py", "dispatch.py", "doctor.py", "align.py", "limits.py"):
            if (CORE / name).is_file(): shutil.copy2(CORE / name, tmp / name)
        for d in ("msgs", "claims", "state", "tasks"): (tmp / d).mkdir()
        (tmp / "names.json").write_text('{"A": "Ann", "S": "Ben", "G": "Cy", "R": "Sam"}', encoding="utf-8")
        (tmp / "agents.json").write_text('{"agents": {}}', encoding="utf-8")
        for k in ("bus", "bus_actions", "receipt_store", "party_names", "dispatch", "doctor", "align", "limits"): sys.modules.pop(k, None)
        bridge = BusBridge(tmp, readonly=False)
        pic = tmp / "shot.png"; pic.write_bytes(b"\x89PNG fake")
        res = bridge.run_command("@ben look at this", [str(pic)])
        self.assertTrue(res["ok"], res)
        msg = next(m for m in bridge.get_snapshot()["messages"] if m["attachments"])
        self.assertEqual(msg["attachments"], [{"name": "shot.png", "kind": "image"}])
        got = bridge.get_attachment(msg["id"], "shot.png")
        self.assertTrue(got["ok"] and got["uri"].startswith("data:image/png;base64,"))
        self.assertFalse(bridge.get_attachment(msg["id"], "..\\bus.py")["ok"])
