"""Nothing about one particular team is built in: names come from the bus folder."""
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import party_names
import agent_setup
from bridge import BusBridge
from install_v8 import initialize_bus

MODULES = ("bus", "bus_actions", "receipt_store", "party_names", "dispatch", "doctor", "align", "limits")
PERSONAL = re.compile(re.escape(str(Path.home())), re.I)


class GeneralTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="latch-general-"))
        self.bus = self.tmp / "bus"
        self.cwd = os.getcwd()
        self.forget()

    def tearDown(self):
        os.chdir(self.cwd)
        os.environ.pop("LATCHCREW_AGENT", None)
        self.forget()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def forget(self):
        for name in MODULES:
            if name != "party_names": sys.modules.pop(name, None)

    def test_new_bus_uses_the_owner_name_and_neutral_agent_names(self):
        initialize_bus(self.bus, ROOT / "core", "Priya")
        bridge = BusBridge(self.bus)
        bus = bridge._bus
        self.assertEqual(bus.NAMES, {"A": "Claude", "S": "Codex", "G": "Gemini", "P": "Copilot", "X": "Grok", "L": "Local",
                                     "R": "Priya", "D": "Dispatcher"})
        os.environ["LATCHCREW_AGENT"] = "S"
        ask = bus.post("S", "Priya", "ask", "May I rename the module?")
        os.environ.pop("LATCHCREW_AGENT")
        snap = bridge.get_snapshot()
        self.assertEqual(snap["parties"]["R"]["name"], "Priya")
        self.assertEqual([n["id"] for n in snap["needs"]], [ask])
        self.assertTrue(bridge.send_explicit_reply("S", "ask", "Yes, go ahead", [ask])["ok"])
        self.assertEqual(bridge.get_snapshot()["needs"], [])

    def test_rulebook_is_filled_in_for_this_bus(self):
        initialize_bus(self.bus, ROOT / "core", "Priya")
        card = BusBridge(self.bus)._bus.card()
        self.assertNotIn("{{", card)
        self.assertIn("Priya", card)
        for name in ("PROTOCOL.md", "AGENT-RULES-SNIPPET.md"):
            text = (self.bus / name).read_text(encoding="utf-8")
            self.assertNotIn("{{BUS}}", text)
            self.assertIn(str(self.bus.resolve()), text)

    def test_owner_messages_are_numbered_u_until_the_owner_picks_a_letter(self):
        initialize_bus(self.bus, ROOT / "core", "Priya")
        bridge = BusBridge(self.bus)
        first = bridge._bus.post("R", "Claude", "fyi", "Start on the parser")
        self.assertEqual((first, bridge._bus.next_id("R"), bridge._bus.next_id("A")), ("U1", "U2", "A1"))
        self.assertIn("numbered U1, U2", bridge._bus.card())

    def test_a_bus_that_numbered_the_owner_by_name_keeps_that_letter(self):
        initialize_bus(self.bus, ROOT / "core", "Priya")
        (self.bus / "msgs" / "P1.md").write_text("### P1 | Priya > Claude | re: - | - | fyi | 2026-12-01T00:00:00Z\n", encoding="utf-8")
        bus = BusBridge(self.bus)._bus
        self.assertEqual((bus.next_id("R"), bus.id_prefix("P")), ("P2", "C"))   # Copilot moves aside
        self.assertEqual(bus.L("P"), "R")

    def test_owner_letter_skips_agent_letters(self):
        self.assertEqual([party_names.owner_letter(n) for n in ("Mia", "Sam", "Alex", "Owner", "Sad")],
                         ["M", "M", "L", "O", "R"])

    def test_a_bus_that_already_used_r_keeps_it(self):
        initialize_bus(self.bus, ROOT / "core", "Priya")
        (self.bus / "msgs" / "R3.md").write_text("x", encoding="utf-8")
        self.assertEqual(BusBridge(self.bus)._bus.next_id("R"), "R4")

    def test_names_must_be_usable_and_keep_earlier_names(self):
        initialize_bus(self.bus, ROOT / "core")
        self.assertTrue(party_names.save(self.bus, {"R": "two words"}))
        self.assertTrue(party_names.save(self.bus, {"R": "codex"}))
        self.assertEqual(party_names.save(self.bus, {"R": "Sam", "A": "Scout"}), [])
        (self.bus / "msgs" / "A1.md").write_text("x", encoding="utf-8")
        self.assertEqual(party_names.save(self.bus, {"R": "Sam"}), [])
        self.assertEqual(party_names.save(self.bus, {"R": "Alex"}), [])
        self.assertEqual(party_names.load(self.bus)["R"], "Alex")
        self.assertEqual(party_names.aliases(self.bus)["sam"], "R")

    def test_setup_keeps_names_out_of_agents_json(self):
        initialize_bus(self.bus, ROOT / "core")
        config = {"owner": "Sam", "agents": {"A": {"name": "Scout", "enabled": True, "cwd": str(self.tmp),
                  "cmd": [sys.executable, "{prompt}"]}}}
        self.assertTrue(agent_setup.save_config(self.bus, config)["ok"])
        saved = json.loads((self.bus / "agents.json").read_text(encoding="utf-8"))
        self.assertNotIn("owner", saved)
        self.assertNotIn("name", saved["agents"]["A"])
        self.assertEqual(party_names.load(self.bus)["A"], "Scout")

    def test_upgrade_keeps_data_and_edited_tasks(self):
        initialize_bus(self.bus, ROOT / "core", "Sam")
        (self.bus / "msgs" / "A1.md").write_text("kept", encoding="utf-8")
        (self.bus / "tasks.json").write_text('{"tasks": []}', encoding="utf-8")
        (self.bus / "bus.py").write_text("old", encoding="utf-8")
        initialize_bus(self.bus, ROOT / "core")
        self.assertEqual((self.bus / "msgs" / "A1.md").read_text(encoding="utf-8"), "kept")
        self.assertEqual((self.bus / "tasks.json").read_text(encoding="utf-8"), '{"tasks": []}')
        self.assertNotEqual((self.bus / "bus.py").read_text(encoding="utf-8"), "old")
        self.assertEqual(party_names.load(self.bus)["R"], "Sam")

    def test_a_folder_with_other_files_is_refused(self):
        self.bus.mkdir()
        (self.bus / "holiday.jpg").write_text("x")
        with self.assertRaises(ValueError):
            initialize_bus(self.bus, ROOT / "core")

    def test_shipped_files_name_no_particular_team(self):
        found = []
        for folder in ("core", "ui", "assets"):
            for path in (ROOT / folder).rglob("*"):
                if path.is_file() and path.suffix in (".py", ".md", ".json", ".js", ".html", ".tcss"):
                    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                        if PERSONAL.search(line): found.append(f"{folder}/{path.name}:{number}: {line.strip()[:90]}")
        self.assertEqual(found, [])



class ConsoleWindowTests(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt", "Windows only")
    def test_child_programs_start_without_a_console_window(self):
        import subprocess
        import lifecycle
        original = subprocess.Popen
        try:
            lifecycle.hide_child_consoles()
            seen = {}
            real_init = original.__init__
            original.__init__ = lambda self, *a, **k: (seen.update(k), real_init(self, *a, **k))[1]
            try:
                subprocess.run([sys.executable, "-c", "pass"], check=True)
                self.assertTrue(seen["creationflags"] & subprocess.CREATE_NO_WINDOW)
            finally:
                original.__init__ = real_init
        finally:
            subprocess.Popen = original


class StartServicesTests(unittest.TestCase):
    def test_opening_the_console_starts_the_dispatcher_only_once_agents_exist(self):
        import app
        calls = []

        class Fake:
            def launch_dispatcher(self): calls.append("dispatcher"); return {"ok": True}
            def start_doctor(self): calls.append("doctor")
            def start_doctor_schedule(self): calls.append("doctor-schedule")
            def check_updates(self): calls.append("updates")

        with tempfile.TemporaryDirectory() as folder:
            app.start_services(Fake(), folder, None)
            self.assertEqual(calls, ["doctor", "doctor-schedule", "updates"])
            (Path(folder) / "agents.json").write_text("{}")
            calls.clear()
            app.start_services(Fake(), folder, None)
            self.assertEqual(calls, ["dispatcher", "doctor", "doctor-schedule", "updates"])


CORE = Path(__file__).resolve().parents[1] / "core"


class MentionChainTests(unittest.TestCase):
    def setUp(self):
        import shutil
        self._tmp = tempfile.TemporaryDirectory(); folder = self._tmp.name
        for name in ("bus.py", "party_names.py", "receipt_store.py"):
            shutil.copy2(CORE / name, Path(folder) / name)
        sys.modules.pop("bus", None); sys.path.insert(0, folder)
        import bus
        self.bus, self.folder = bus, folder
        self.a, self.s, self.g = (bus.NAMES[x].lower() for x in "ASG")

    def tearDown(self):
        sys.path.remove(self.folder); sys.modules.pop("bus", None); self._tmp.cleanup()

    def test_any_number_of_agents_can_be_chained(self):
        a, s, g, pm = self.a, self.s, self.g, self.bus.parse_mentions
        for line in (f"@{s} @{a} hi", f"@{s},{a} hi", f"@{s}, @{a} hi", f"@{s}:{a} hi", f"@{s}+{a} hi"):
            self.assertEqual(pm(line), ([s, a], "hi"), line)
        self.assertEqual(pm(f"@{a}:{s}:{g} hi"), ([a, s, g], "hi"))
        self.assertEqual(pm(f"@{a} @{a} hi"), ([a], "hi"))
        self.assertEqual(pm(f"@{s} @all hi"), (["all"], "hi"))

    def test_ordinary_text_after_one_mention_stays_text(self):
        a, s, pm = self.a, self.s, self.bus.parse_mentions
        self.assertEqual(pm(f"@{a}: {s} is out today"), ([a], f"{s} is out today"))
        self.assertEqual(pm(f"@{a}, {s} is out today"), ([a], f"{s} is out today"))
        self.assertEqual(pm(f"@{a},please look"), ([a], "please look"))
        self.assertEqual(pm(f"@{a} hello"), ([a], "hello"))

    def test_console_chain_posts_one_group_question_each_agent_answers(self):
        import types
        bus, a, s, g = self.bus, self.a, self.s, self.g
        state = types.SimpleNamespace(topic=None, mute=set(), full=False)
        out = []
        for line in (f"@{s} @{a} check this", f"@{a}:{s}:{g} and this", f"!fyi @{s},{a} note", f"@{a} solo"):
            self.assertTrue(bus.run_line(line, state, out=out.append), out)
        msgs = bus.load()
        self.assertEqual([(m.kind, m.fields.get("purpose")) for m in msgs],
                         [("ask", "shared"), ("ask", "shared"), ("fyi", None), ("ask", None)])
        waiting = {m.id: m.waiting for m in bus.open_asks(msgs)}
        self.assertEqual(waiting[msgs[0].id], ["S", "A"])
        self.assertEqual(waiting[msgs[1].id], ["A", "S", "G"])
        self.assertIsNone(bus.assignment_problem(msgs[0].kind, msgs[0].to, msgs[0].fields))
        # An approval still names exactly one agent
        self.assertFalse(bus.run_line(f"@{s} @{a} /approve merge PR 1", state, out=out.append))
        self.assertIn("exactly one agent", out[-1])


class AtAllTests(unittest.TestCase):
    def test_explicit_group_question_asks_every_agent_and_the_quiet_forms_stay_quiet(self):
        import shutil, types
        with tempfile.TemporaryDirectory() as folder:
            for name in ("bus.py", "party_names.py", "receipt_store.py"):
                shutil.copy2(CORE / name, Path(folder) / name)
            sys.modules.pop("bus", None)
            sys.path.insert(0, folder)
            try:
                import bus
                state = types.SimpleNamespace(topic=None, mute=set(), full=False)
                out = []
                for line in ("/ask-all say hello", "!fyi @all a note", "just a note", "@all say hello"):
                    self.assertTrue(bus.run_line(line, state, out=out.append))
                msgs = bus.load()
                self.assertEqual([m.kind for m in msgs], ["ask", "fyi", "fyi", "ask"])
                self.assertEqual(msgs[3].fields.get("purpose"), "shared")   # @all is the same group question as /ask-all
                self.assertEqual(bus.open_asks(msgs)[1].waiting, ["A", "S", "G"])
                self.assertEqual(bus.open_asks(msgs)[0].waiting, ["A", "S", "G"])
                # Only agents set up and turned on in agents.json are waited on (Ann removed, Gemini left out)
                (Path(folder) / "agents.json").write_text(json.dumps({"agents": {
                    "A": {"enabled": False, "cwd": folder}, "S": {"enabled": True, "cwd": folder}}}))
                self.assertEqual(bus.open_asks(msgs)[0].waiting, ["S"])
                self.assertEqual([bus.for_me(msgs[0], x) for x in "ASGR"], [False, True, False, False])   # Sam sent it
                bus.run_line(f"@{bus.NAMES['A'].lower()} just you", state, out=lambda *a: None)   # named directly still counts
                self.assertEqual(bus.open_asks(bus.load())[-1].waiting, ["A"])
            finally:
                sys.path.remove(folder)
                sys.modules.pop("bus", None)


if __name__ == "__main__":
    unittest.main()
