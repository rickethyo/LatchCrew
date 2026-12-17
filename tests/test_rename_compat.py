"""The LatchCrew rename keeps buses and agent scripts from before it working (AGENTBUS_* names, agentbus folders)."""
import os
import unittest
from unittest.mock import patch
import test_receipts


class RenameCompatTests(unittest.TestCase):
    def setUp(self):
        self.fixture = test_receipts.ReceiptTests()
        self.fixture.setUp()
        self.bus, self.dispatch = self.fixture.bus, self.fixture.dispatch

    def tearDown(self): self.fixture.tearDown()

    def test_new_name_wins_and_old_name_still_works(self):
        clean = {k: v for k, v in os.environ.items() if not k.startswith(("LATCHCREW_", "AGENTBUS_"))}
        with patch.dict(os.environ, clean, clear=True):
            self.assertEqual(self.bus.env("AGENT"), "")
            os.environ["AGENTBUS_AGENT"] = "G"
            self.assertEqual(self.bus.env("AGENT"), "G")
            os.environ["LATCHCREW_AGENT"] = "S"
            self.assertEqual(self.bus.env("AGENT"), "S")

    def test_headless_runs_get_both_names(self):
        env = self.dispatch.run_env("S", "run-1", "alpha")
        for prefix in ("LATCHCREW", "AGENTBUS"):
            self.assertEqual((env[prefix + "_AGENT"], env[prefix + "_SESSION"], env[prefix + "_RUN_ID"], env[prefix + "_PROJECT"]),
                             ("S", "cli", "run-1", "alpha"))


if __name__ == "__main__":
    unittest.main()
