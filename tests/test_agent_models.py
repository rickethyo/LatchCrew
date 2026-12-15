import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import agent_models as models
import agent_permissions


class ModelTests(unittest.TestCase):
    def test_round_trip_keeps_other_arguments_and_can_clear(self):
        for cmd in (["claude", "-p", "{prompt}", "--verbose"], ["codex", "exec", "-c", "other=1", "{prompt}"],
                    ["agy", "-p", "{prompt}"]):
            full = agent_permissions.set_level(cmd, "full")
            changed = models.apply(full, "some-model", "high")
            self.assertEqual((models.describe(changed)["model"], models.describe(changed)["effort"]), ("some-model", "high"))
            self.assertEqual(models.apply(changed, "", ""), full)
            self.assertEqual(agent_permissions.level_of(changed), "full")

    def test_codex_uses_its_config_key_and_bad_values_are_refused(self):
        changed = models.apply(["codex", "exec", "{prompt}"], "", "low")
        self.assertEqual(changed, ["codex", "exec", "-c", "model_reasoning_effort=low", "{prompt}"])
        for model, effort in (("two words", ""), ("--yolo", ""), ("", "max")):
            with self.assertRaises(ValueError): models.apply(changed, model, effort)
        self.assertFalse(models.describe(["python", "x.py"])["supported"])


if __name__ == "__main__":
    unittest.main()
