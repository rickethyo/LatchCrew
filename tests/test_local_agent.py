import importlib.util
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

CORE = Path(__file__).resolve().parents[1] / "core"


class LocalAgentTests(unittest.TestCase):
    def test_remote_destinations_are_refused_before_network_access(self):
        spec = importlib.util.spec_from_file_location("local_agent", CORE / "local_agent.py")
        adapter = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {"bus": object()}):
            spec.loader.exec_module(adapter)
        with patch.object(adapter, "build_opener") as opener:
            for url in ("http://example.test/v1", "http://127.0.0.1@example.test/v1",
                        "http://127.0.0.1/v1?redirect=1"):
                with self.subTest(url=url), self.assertRaises(ValueError):
                    adapter.request(url, "example-key", "/models")
            opener.assert_not_called()
