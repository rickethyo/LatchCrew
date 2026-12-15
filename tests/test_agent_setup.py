import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import agent_setup
from setup_bridge import SetupBridge


class AgentSetupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "bus.py").write_text("# fixture")
        self.config = {"agents": {"S": {"enabled": True, "cwd": str(self.root), "cmd": [sys.executable, "{prompt}"]}}}

    def tearDown(self): self.tmp.cleanup()

    def test_invalid_config_cannot_create_or_overwrite(self):
        invalid = copy.deepcopy(self.config); invalid["agents"]["S"]["cmd"] = "shell command"
        self.assertFalse(agent_setup.save_config(self.root, invalid)["ok"])
        self.assertFalse((self.root / "agents.json").exists())
        invalid = copy.deepcopy(self.config); invalid["agents"]["S"]["cwd"] = "relative"
        self.assertTrue(agent_setup.validate_config(invalid))

    def test_replace_needs_confirmation_and_version_and_keeps_backup(self):
        self.assertTrue(agent_setup.save_config(self.root, self.config)["ok"])
        original = (self.root / "agents.json").read_bytes()
        state = agent_setup.read_config(self.root)
        modified = copy.deepcopy(self.config); modified["poll_seconds"] = 10
        self.assertFalse(agent_setup.save_config(self.root, modified)["ok"])
        self.assertFalse(agent_setup.save_config(self.root, modified, True, "stale")["ok"])
        result = agent_setup.save_config(self.root, modified, True, state["sha256"])
        self.assertTrue(result["ok"])
        self.assertEqual(Path(result["backup"]).read_bytes(), original)
        self.assertEqual(json.loads((self.root / "agents.json").read_text())["poll_seconds"], 10)

    def test_setup_bridge_detects_concurrent_config_change(self):
        agent_setup.save_config(self.root, self.config)
        bridge = SetupBridge(self.root); state = bridge.get_initial_state()
        self.assertTrue(state["hasExistingConfig"])
        path = self.root / "agents.json"; path.write_text(json.dumps(self.config) + "\n\n")
        before = path.read_bytes()
        self.assertFalse(bridge.save_config(str(self.root), self.config, True)["ok"])
        self.assertEqual(path.read_bytes(), before)

    def test_edit_preserves_advanced_settings_and_warns_on_permission_flags(self):
        initial=copy.deepcopy(self.config)
        initial['branches']=['master','codex/master']
        initial['agents']['S']['prompt']='advanced prompt'
        initial['agents']['S']['cmd'].append('--dangerously-example')
        agent_setup.save_config(self.root,initial)
        bridge=SetupBridge(self.root)
        state=bridge.get_initial_state()
        self.assertTrue(state['warnings'])
        requested=copy.deepcopy(self.config)
        result=bridge.save_config(str(self.root),requested,True)
        self.assertTrue(result['ok'])
        saved=json.loads((self.root/'agents.json').read_text())
        self.assertEqual(saved['branches'],initial['branches'])
        self.assertEqual(saved['agents']['S']['prompt'],'advanced prompt')
        self.assertNotIn('--dangerously-example',saved['agents']['S']['cmd'])

    def test_unchanged_unavailable_cli_does_not_block_lowering_permissions(self):
        original=copy.deepcopy(self.config)
        original['agents']['S']['cmd']=['missing-agent-tool-test','--dangerously-example','{prompt}']
        (self.root/'agents.json').write_text(json.dumps(original))
        state=agent_setup.read_config(self.root)
        lowered=copy.deepcopy(original);lowered['agents']['S']['cmd'].remove('--dangerously-example')
        self.assertTrue(agent_setup.save_config(self.root,lowered,True,state['sha256'])['ok'])
        changed=copy.deepcopy(lowered);changed['agents']['S']['cmd'][0]='different-missing-tool'
        state=agent_setup.read_config(self.root)
        self.assertFalse(agent_setup.save_config(self.root,changed,True,state['sha256'])['ok'])

    def test_cancel_unconfigured_setup_does_not_create_config_or_launch(self):
        from unittest.mock import Mock, patch
        bridge=SetupBridge(self.root);bridge._window=Mock()
        with patch('setup_bridge.subprocess.Popen') as spawn:
            self.assertTrue(bridge.finish_setup(False)['ok'])
            spawn.assert_not_called()
        bridge._window.destroy.assert_called_once()
        self.assertFalse((self.root/'agents.json').exists())

    def test_non_object_existing_config_is_an_error_and_never_overwritten(self):
        for invalid in ([],None,12,{'agents':None}):
            path=self.root/'agents.json';path.write_text(json.dumps(invalid))
            before=path.read_bytes();bridge=SetupBridge(self.root)
            self.assertFalse(bridge.get_initial_state()['ok'])
            self.assertFalse(bridge.save_config(str(self.root),self.config,True)['ok'])
            self.assertFalse(bridge.finish_setup(True)['ok'])
            self.assertEqual(path.read_bytes(),before)

    def test_launch_reused_config_allows_unchanged_unavailable_agent(self):
        from unittest.mock import Mock,patch
        reused=copy.deepcopy(self.config);reused['agents']['S']['cmd']=['missing-existing-agent','{prompt}']
        (self.root/'agents.json').write_text(json.dumps(reused))
        bridge=SetupBridge(self.root);bridge.get_initial_state();bridge._window=Mock()
        with patch('setup_bridge.subprocess.Popen') as spawn:
            self.assertTrue(bridge.finish_setup(True)['ok'])
            spawn.assert_called_once()
            self.assertEqual(spawn.call_args.kwargs['env']['PYINSTALLER_RESET_ENVIRONMENT'],'1')
        bridge._window.destroy.assert_called_once()

    def test_launch_requires_saved_configuration(self):
        from unittest.mock import patch
        bridge=SetupBridge(self.root)
        with patch('setup_bridge.subprocess.Popen') as spawn:
            self.assertFalse(bridge.finish_setup(True)['ok']);spawn.assert_not_called()

    def test_corrupt_existing_config_is_preserved(self):
        path = self.root / "agents.json"; path.write_text("broken")
        bridge = SetupBridge(self.root)
        self.assertFalse(bridge.get_initial_state()["ok"])
        self.assertFalse(bridge.save_config(str(self.root), self.config, True)["ok"])
        self.assertEqual(path.read_text(), "broken")


if __name__ == "__main__": unittest.main(verbosity=2)
