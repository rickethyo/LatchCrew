"""v8 receipt invariants against an isolated staged bus (never live state)."""
import contextlib
import importlib
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

CORE = Path(__file__).resolve().parents[1] / "core"
MODULES = ("bus", "dispatch", "doctor", "align", "limits", "receipt_store")


class ReceiptTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="v8-receipts-")
        self.root = Path(self.tmp.name)
        for path in CORE.glob("*.py"): shutil.copy2(path, self.root / path.name)
        for name in ("state", "msgs", "tasks", "claims"): (self.root / name).mkdir()
        (self.root / "agents.json").write_text('{"agents":{}}')
        self.modules = {name: sys.modules.pop(name) for name in MODULES if name in sys.modules}
        sys.path.insert(0, str(self.root))
        self.bus = importlib.import_module("bus"); self.dispatch = importlib.import_module("dispatch")
        self.bus.render = lambda *args, **kwargs: None

    def tearDown(self):
        for name in MODULES: sys.modules.pop(name, None)
        sys.modules.update(self.modules); sys.path.remove(str(self.root)); self.tmp.cleanup()

    def post(self, kind="handoff"):
        with contextlib.redirect_stdout(io.StringIO()):
            return self.bus.post("R", "S", kind, "Work on the scoped task")

    def test_two_sessions_keep_independent_receipts_and_deduplicate_poll_repeats(self):
        mid = self.post()
        self.bus.mark_read("S", [mid], session_id="run-1", session_kind="cli")
        self.bus.mark_read("S", [mid], session_id="run-2", session_kind="ide")
        self.bus.mark_read("S", [mid], session_id="run-1", session_kind="cli")
        rows = self.bus.receipts_for(mid)
        self.assertEqual({r["session_id"] for r in rows}, {"run-1", "run-2"})
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(r["time"] and r["how"] == "show" for r in rows))

    def test_side_effect_read_does_not_take_handoff_or_approval(self):
        handoff = self.post()
        with contextlib.redirect_stdout(io.StringIO()):
            approval = self.bus.post("R", "S", "approve", "merge PR 123")
        self.bus.mark_read("S", [handoff, approval], how="post", session_id="run-1")
        self.assertEqual({m.id for m in self.dispatch.pending_for("S", self.bus.load())}, {handoff, approval})
        self.bus.mark_taken("S", [handoff])
        self.assertEqual([m.id for m in self.dispatch.pending_for("S", self.bus.load())], [approval])
        self.assertEqual(self.bus.taken_ids("S"), {handoff})

    def test_reply_handles_handoff_without_an_explicit_take(self):
        mid = self.post()
        with contextlib.redirect_stdout(io.StringIO()): self.bus.post("S", "R", "fyi", "review completed", re_=mid)
        self.assertEqual(self.dispatch.pending_for("S", self.bus.load()), [])

    def test_legacy_read_migrates_once_as_read_and_taken(self):
        old = self.post()
        (self.root / "state" / "S.read").write_text(old + "\n")
        new = self.post()
        self.bus.mark_read("S", [new], how="inbox", session_id="new-run")
        self.assertEqual(self.bus.taken_ids("S"), {old})
        self.assertEqual(self.bus.read_ids("S"), {old, new})
        # Legacy readers writing later cannot silently take new work.
        (self.root / "state" / "S.read").write_text(old + "\n" + new + "\n")
        self.assertEqual(self.bus.taken_ids("S"), {old})

    def test_ricky_polling_does_not_count_as_visible_read(self):
        mid = self.post()
        self.bus.mark_read("R", [mid], how="console")
        self.assertEqual(self.bus.read_ids("R"), set())
        self.bus.mark_read("R", [mid], how="console", visible=True, session_id="window-1")
        self.assertEqual(self.bus.read_ids("R"), {mid})

    def test_take_cannot_claim_another_agents_work(self):
        mid = self.post()
        with self.assertRaises(ValueError): self.bus.mark_taken("G", [mid])
        with self.assertRaises(ValueError): self.bus.mark_taken("S", ["R999"])

    def test_declared_host_kind_overrides_folder_heuristic(self):
        import os
        from unittest.mock import patch
        for kind in ('remote','cli','ide'):
            with patch.dict(os.environ,{'LATCHCREW_SESSION':kind}):
                self.assertEqual(self.bus.session(),kind)
        mid=self.post()
        result=subprocess.run([sys.executable,str(self.root/'bus.py'),'show',mid,'--for','S',
            '--session-id','remote-run','--session-kind','remote'],capture_output=True,text=True,
            env={**os.environ,'LATCHCREW_AGENT':'S','LATCHCREW_SESSION':'ide'})
        self.assertEqual(result.returncode,0,result.stderr)
        receipt=self.bus.receipts_for(mid)[0]
        self.assertEqual((receipt['session_id'],receipt['session_kind']),('remote-run','remote'))

    def test_completed_record_without_newline_is_preserved_on_append(self):
        mid=self.post();self.bus.mark_read('S',[mid],session_id='first')
        path=self.root/'state'/'read-receipts.jsonl'
        path.write_bytes(path.read_bytes().rstrip(b'\n'))
        self.bus.mark_read('S',[mid],session_id='second')
        self.assertEqual({r['session_id'] for r in self.bus.receipts_for(mid)},{'first','second'})

    def test_competing_process_receipts_are_not_lost(self):
        import os
        mid=self.post();env={**os.environ,'LATCHCREW_AGENT':'S'}
        commands=[[sys.executable,str(self.root/'bus.py'),'show',mid,'--for','S','--session-id',run] for run in ('parallel-1','parallel-2')]
        processes=[subprocess.Popen(c,stdout=subprocess.PIPE,stderr=subprocess.PIPE,env=env) for c in commands]
        results=[p.communicate(timeout=15) for p in processes]
        self.assertEqual([p.returncode for p in processes],[0,0],results)
        self.assertEqual({r['session_id'] for r in self.bus.receipts_for(mid)},{'parallel-1','parallel-2'})

    def test_cli_session_flag_and_take_command(self):
        mid = self.post()
        command = [sys.executable, str(self.root / "bus.py")]
        result = subprocess.run(command + ["show", mid, "--for", "S", "--session-id", "one-run"],
            capture_output=True, text=True, env={**__import__('os').environ, "LATCHCREW_AGENT": "S"})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.bus.receipts_for(mid)[0]["session_id"], "one-run")
        result = subprocess.run(command + ["take", "S", mid, "--session-id", "one-run"],
            capture_output=True, text=True, env={**__import__('os').environ, "LATCHCREW_AGENT": "S"})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(mid, self.bus.taken_ids("S"))


if __name__ == "__main__": unittest.main(verbosity=2)
