"""Keep the caller's environment out of the tests.

The suite is often run from inside an agent's own session. Such a session carries variables that change how the
code under test behaves: LATCHCREW_AGENT makes bus.py treat every command as that agent's, LATCHCREW_DISPATCH_IDS
limits a run to its assigned messages, and a host that injects GIT_CONFIG_COUNT/KEY/VALUE entries can make every
`git` call in a fixture fail. Importing this module removes them once, before any test runs. Tests that need one
of these variables set it themselves.
"""
import os

PREFIXES = ("LATCHCREW_", "AGENTBUS_", "GIT_CONFIG_")  # AGENTBUS_ is the pre-rename spelling bus.py still honours
EXACT = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR", "GIT_CONFIG_COUNT")  # set by git hooks


def scrub(environ=None):
    """Remove the inherited variables from environ (default os.environ) and return the sorted names removed."""
    environ = os.environ if environ is None else environ
    names = sorted(name for name in environ if name.upper().startswith(PREFIXES) or name.upper() in EXACT)
    for name in names: del environ[name]
    return names


scrub()
