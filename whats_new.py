"""What changed in each LatchCrew release, shown once after an update and any time from Settings > About.

Add an entry at the top for every release. Keep each line short and written for the person using the app.
"""
import json
from pathlib import Path

CHANGES = (
    ("9.0.1", (
        "Changing an agent's runs per hour in Settings is no longer refused because of a turned-off agent with no folder.",
        "The dispatcher log says which run limit it applied when an agent waits for the hourly limit.",
    )),
    ("9.0.0", (
        "What's new: this window opens once after each update. Find it again any time under Settings > About.",
        "Your messages are numbered with a letter from your name (Mia: M1, M2). Buses that already use R keep it.",
        "Agents may run headless up to 12 times an hour by default (was 4). Change it under Settings > Agents.",
        "The main view hides agents that aren't set up.",
        "Setup finds Python and Codex right after installing them, and says when an install fails.",
        "A message can name its own project (--project on post, /scope in the console).",
        "Every log now goes to one Logs folder in the data folder.",
        "Releases are built locally and carry a SHA-256 checksum.",
    )),
    ("8.7.0", (
        "A Settings menu (⚙ or Ctrl+,) gathers theme, agents, dispatcher timing, names, projects, sync and updates.",
        "Setup checks for a newer LatchCrew when it opens.",
    )),
)
SEEN_FILE = ("state", "whats-new.json")


def _version(text):
    try:
        return tuple(int(x) for x in str(text).split("."))
    except ValueError:
        return ()


def entries():
    return [{"version": v, "items": list(items)} for v, items in CHANGES]


def _seen_path(bus_dir):
    return Path(bus_dir).joinpath(*SEEN_FILE)


def _has_history(bus_dir):
    """A bus that already has messages was in use before this version, so this start follows an update."""
    msgs = Path(bus_dir) / "msgs"
    return msgs.is_dir() and any(p.suffix == ".md" for p in msgs.iterdir())


def status(bus_dir, version):
    """What the console needs: the notes, and whether to open them now (once per version, after an update)."""
    try:
        seen = json.loads(_seen_path(bus_dir).read_text(encoding="utf-8")).get("seen")
    except (OSError, ValueError, AttributeError):
        seen = None
    if seen is None:
        show = _has_history(bus_dir)   # a brand-new bus is a fresh install, not an update
    else:
        show = _version(seen) < _version(version)
    return {"ok": True, "version": version, "show": bool(show) and any(v == version for v, _ in CHANGES),
            "entries": entries()}


def mark_seen(bus_dir, version):
    path = _seen_path(bus_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"seen": version}) + "\n", encoding="utf-8")
    tmp.replace(path)
    return {"ok": True}
