"""Every message says which piece of work it belongs to, from facts only: a name, a link, or the one open handoff."""
import contextlib
import io
import json
import os
import subprocess
import sys
import unittest
from unittest.mock import patch
import test_receipts


class WorkTagTests(unittest.TestCase):
    def setUp(self):
        self.fixture = test_receipts.ReceiptTests()
        self.fixture.setUp()
        self.bus, self.root = self.fixture.bus, self.fixture.root
        self.said = ""

    def tearDown(self): self.fixture.tearDown()

    def activate(self, pid):
        (self.root / "agents.json").write_text(json.dumps({"agents": {}, "project": {"id": pid, "name": pid, "path": str(self.root)}}))

    def post(self, who, to, kind="fyi", line="The scoped tests pass now", **kw):
        with contextlib.redirect_stdout(io.StringIO()) as out: mid = self.bus.post(who, to, kind, line, **kw)
        self.said = out.getvalue()
        return self.message(mid)

    def message(self, mid): return next(m for m in self.bus.load() if m.id == mid)
    def tag(self, m): return m.fields.get("work", "")
    def handoff(self, who="A", to="S", **kw): return self.post(who, to, "handoff", "Build the picker", **kw)
    def take(self, letter, m, **kw): self.bus.mark_taken(letter, [m.id], **kw)

    def test_a_handoff_is_its_own_work_and_names_where_it_came_from(self):
        first = self.handoff("R", "A")
        self.assertEqual((self.tag(first), first.fields.get("from-work")), (first.id, None))
        self.take("A", first)
        second = self.handoff("A", "S", extra={"step": "Build picker"})
        self.assertEqual((self.tag(second), second.fields["from-work"], second.fields["step"]), (second.id, first.id, "Build picker"))

    def test_notes_and_asks_get_the_one_open_handoff(self):
        work = self.handoff(); self.take("S", work)
        self.assertEqual(self.tag(self.post("S", "A")), work.id)
        self.assertEqual(self.tag(self.post("S", "R", "ask", "Which color should it be?")), work.id)

    def test_replies_follow_the_thread_over_the_senders_own_work(self):
        mine, other = self.handoff("A", "S"), self.handoff("A", "G")
        self.take("S", mine); self.take("G", other)
        ask = self.post("G", "S", "ask", "Is the data shape final?")
        self.assertEqual(self.tag(self.post("S", "G", re_=ask.id, closes=ask.id)), other.id)

    def test_two_open_handoffs_give_no_tag_and_say_so(self):
        one, two = self.handoff(), self.handoff()
        self.take("S", one); self.take("S", two)
        self.assertEqual(self.tag(self.post("S", "A")), "")
        self.assertIn(one.id, self.said); self.assertIn(two.id, self.said); self.assertIn("--work", self.said)
        self.assertEqual(self.tag(self.post("S", "A", extra={"work": two.id})), two.id)

    def test_links_to_different_work_give_no_tag(self):
        one, two = self.handoff(), self.handoff()
        self.assertEqual(self.tag(self.post("S", "A", re_=f"{one.id} {two.id}")), "")

    def test_a_mini_ends_the_work_for_later_notes(self):
        work = self.handoff(); self.take("S", work)
        mini = self.post("S", "A", "mini", "Picker is done", re_=work.id)
        self.assertEqual(self.tag(mini), work.id)
        self.assertEqual(self.tag(self.post("S", "A")), "")

    def test_work_the_owner_resolved_is_no_longer_open(self):
        released, current = self.handoff(), self.handoff()
        self.take("S", released); self.take("S", current)
        (self.root / "state" / "work-resolutions.json").write_text(
            json.dumps({released.id: {"outcome": "released", "messageIds": [released.id]}}))
        self.assertEqual(self.tag(self.post("S", "A")), current.id)

    def test_this_sessions_work_wins_and_old_work_is_ignored(self):
        old, new = self.handoff(), self.handoff()
        self.take("S", old, session_id="earlier-run"); self.take("S", new)
        self.assertEqual(self.tag(self.post("S", "A")), new.id)
        self.take("G", self.handoff("A", "G"), session_id="earlier-run")
        rows = self.root / "state" / "taken-receipts.jsonl"
        lines = [json.loads(line) for line in rows.read_text().splitlines()]
        for row in lines: row["time"] = "2020-01-01 00:00:00Z"
        rows.write_text("".join(json.dumps(row) + "\n" for row in lines))
        self.assertEqual(self.tag(self.post("G", "A")), "")

    def test_explicit_work_accepts_any_message_of_it_and_none_opts_out(self):
        work = self.handoff(); self.take("S", work)
        note = self.post("S", "A")
        self.assertEqual(self.tag(self.post("G", "A", extra={"work": note.id})), work.id)
        self.assertEqual(self.tag(self.post("S", "A", extra={"work": "none"})), "")
        self.assertNotIn("no work tag", self.said)
        before = len(self.bus.load())
        with self.assertRaises(SystemExit): self.post("S", "A", extra={"work": "A999"})
        self.assertEqual(len(self.bus.load()), before)

    def test_work_keeps_a_note_in_its_own_project(self):
        self.activate("alpha")
        work = self.handoff(); self.take("S", work)
        self.activate("beta")
        self.assertEqual(self.post("S", "A").fields["project"], "alpha")
        other = self.post("S", "A", extra={"project": "beta"})
        self.assertEqual((other.fields["project"], self.tag(other)), ("beta", ""))
        with self.assertRaises(SystemExit): self.post("S", "A", extra={"project": "beta", "work": work.id})
        with patch.dict(os.environ, {"LATCHCREW_PROJECT": "beta"}):
            pinned = self.post("S", "A")
            self.assertEqual((pinned.fields["project"], self.tag(pinned)), ("beta", ""))

    def test_a_new_handoff_goes_to_the_active_project_not_the_open_works(self):
        self.activate("alpha")
        work = self.handoff("R", "S"); self.take("S", work)
        self.activate("beta")
        new = self.handoff("S", "G")
        self.assertEqual((new.fields["project"], new.fields.get("from-work")), ("beta", None))
        named = self.handoff("S", "G", extra={"work": work.id})
        self.assertEqual((named.fields["project"], named.fields["from-work"]), ("alpha", work.id))

    def test_an_ask_outside_any_work_starts_its_own(self):
        ask = self.post("R", "S", "ask", "Please look at the logs")
        self.assertEqual(self.tag(ask), ask.id)
        self.assertEqual(self.tag(self.post("S", "R", re_=ask.id)), ask.id)

    def test_messages_from_before_tags_are_followed_through_their_thread(self):
        work = self.handoff()
        path = self.root / "msgs" / f"{work.id}.md"
        path.write_text("\n".join(l for l in path.read_text().splitlines() if not l.startswith("work:")) + "\n\n")
        self.assertEqual(self.tag(self.post("S", "A", re_=work.id)), work.id)

    def test_step_names_are_short_and_for_handoffs_only(self):
        with self.assertRaises(SystemExit): self.handoff(extra={"step": "x" * 41})
        with self.assertRaises(SystemExit): self.post("S", "A", extra={"step": "Build"})

    def test_commands_offer_the_options(self):
        for command, words in (("post", ["--work"]), ("handoff", ["--work", "--step"]), ("pr", ["--work"])):
            out = subprocess.run([sys.executable, str(self.root / "bus.py"), command, "--help"], capture_output=True, text=True)
            self.assertEqual(out.returncode, 0, out.stderr)
            for word in words: self.assertIn(word, out.stdout)


if __name__ == "__main__":
    unittest.main()
