"""Makes `python -m unittest tests.test_x` scrub the environment too; `discover -s tests` uses test_environment.py."""
from . import hermetic  # noqa: F401
