"""The Settings menu's model: what it shows and how a change is saved.

Every value lives where LatchCrew already keeps it, so the bus and dispatcher need no change:
timing and per-agent limits in agents.json (saved through agent_setup with a backup), names in names.json.
The theme stays in the console's own storage.
"""
import math
import os
from pathlib import Path

import agent_setup
import party_names

# key, label, unit, default, lowest, highest, what it does. Defaults match core/dispatch.py and core/bus.py.
TIMING = (
    ("poll_seconds", "Check the bus every", "seconds", 15, 1, 3600,
     "How often the dispatcher looks for new messages."),
    ("debounce_seconds", "Wait after the last message", "seconds", 45, 0, 3600,
     "Lets a burst of messages settle before an agent is started."),
    ("live_minutes", "Treat an agent as live for", "minutes", 5, 1, 1440,
     "An agent that posted this recently counts as working, so it isn't started twice."),
    ("align_minutes", "Check agent branches every", "minutes", 10, 1, 1440,
     "How often the dispatcher checks that each agent's folder is on its branch."),
    ("retry_seconds", "Retry a finished agent after", "seconds", 600, 0, 86400,
     "The shortest gap before an agent is started again for the same work."),
    ("approval_hours", "Longest approval", "hours", 24, 1, 168,
     "The longest an approval can stay valid."),
    ("owner_reply_wait_seconds", "Wait for your reply for", "seconds", 180, 1, 1800,
     "How long an agent stays available after asking you a question."),
)
AGENT_LIMITS = (
    ("max_runs_per_hour", "Runs per hour", 12, 1, 60),
    ("timeout_minutes", "Stop a run after (minutes)", 30, 1, 1440),
)
_TIMING = {row[0]: row for row in TIMING}
_LIMITS = {row[0]: row for row in AGENT_LIMITS}


def _number(value):
    """A finite int or float, or None. Strings from form fields count when they hold a number."""
    if isinstance(value, bool): return None
    if isinstance(value, str):
        try: value = float(value.strip())
        except ValueError: return None
    if not isinstance(value, (int, float)) or not math.isfinite(value): return None
    return int(value) if float(value).is_integer() else value


def read(bus_dir):
    """Everything the Settings menu shows for this bus folder."""
    root = Path(bus_dir)
    state = agent_setup.read_config(root)
    cfg = state["config"]
    names = party_names.load(root)
    agents = []
    for letter, agent in cfg.get("agents", {}).items():
        if not isinstance(agent, dict): continue
        agents.append({"letter": letter, "name": names.get(letter, letter), "enabled": agent.get("enabled", True),
                       "cwd": agent.get("cwd") or "", "branch": agent.get("branch") or "",
                       "limits": [{"key": k, "label": label, "value": agent.get(k, default), "default": default,
                                   "min": lo, "max": hi} for k, label, default, lo, hi in AGENT_LIMITS]})
    return {
        "ok": True,
        "configured": state["exists"],
        "sha256": state["sha256"],
        "busDir": str(root),
        "timing": [{"key": k, "label": label, "unit": unit, "value": cfg.get(k, default), "default": default,
                    "min": lo, "max": hi, "help": note} for k, label, unit, default, lo, hi, note in TIMING],
        "agents": agents,
        "names": {letter: names[letter] for letter in party_names.EDITABLE},
        "namesLocked": False,
        "prefixes": party_names.prefixes(root),
        "nameRule": party_names.RULE,
        "sync": {"script": (root / "sync.py").is_file(), "builtin": True, "config": (root / "sync.json").is_file()},
    }


def problems(changes):
    """Why these changes can't be saved, before anything is read or written."""
    out = []
    if not isinstance(changes, dict): return ["settings must be an object"]
    for key, value in (changes.get("timing") or {}).items():
        row = _TIMING.get(key)
        if not row: out.append(f"unknown setting {key}"); continue
        n = _number(value)
        if n is None or not row[4] <= n <= row[5]:
            out.append(f"{row[1]}: enter a number from {row[4]} to {row[5]} {row[2]}")
    for letter, limits in (changes.get("agents") or {}).items():
        if not isinstance(limits, dict): out.append(f"agent {letter}: limits must be an object"); continue
        for key, value in limits.items():
            row = _LIMITS.get(key)
            if not row: out.append(f"agent {letter}: unknown setting {key}"); continue
            n = _number(value)
            if n is None or not row[3] <= n <= row[4]:
                out.append(f"agent {letter}: {row[1].lower()} must be a number from {row[3]} to {row[4]}")
    names = changes.get("names")
    if names is not None and not isinstance(names, dict): out.append("names must be an object")
    prefixes = changes.get("prefixes")
    if prefixes is not None and not isinstance(prefixes, dict): out.append("prefixes must be an object")
    return out


def save(bus_dir, changes, expected_sha256=None):
    """Apply {"timing": {key: n}, "agents": {letter: {key: n}}, "names": {letter: name}}.

    Values equal to what's saved are skipped. agents.json is only rewritten when something in it changes, and only if
    it still matches expected_sha256 (when given), so an edit made elsewhere since the menu opened is never overwritten.
    """
    found = problems(changes)
    if found: return {"ok": False, "problems": found}
    root = Path(bus_dir)
    saved = []
    names = {k: v for k, v in (changes.get("names") or {}).items() if k in party_names.EDITABLE and isinstance(v, str)}
    current_names = party_names.load(root)
    names = {k: v.strip() for k, v in names.items() if v.strip() != current_names.get(k)}
    prefixes = changes.get("prefixes") or {}
    if names or prefixes:
        bad = party_names.label_problems(root, names, prefixes)
        if bad: return {"ok": False, "problems": bad}

    state = agent_setup.read_config(root)
    if not state["exists"]:
        if changes.get("timing") or changes.get("agents"):
            return {"ok": False, "problems": ["no agents are set up yet; run Setup first"]}
        if names or prefixes:
            bad = party_names.save(root, names, prefixes)
            if bad: return {"ok": False, "problems": bad}
            saved.append("names")
        return {"ok": True, "saved": saved, "output": _summary(saved)}
    if expected_sha256 and state["sha256"] != expected_sha256:
        return {"ok": False, "problems": ["agents.json changed since Settings opened; reopen Settings and try again"]}
    cfg = state["config"]
    changed = False
    for key, value in (changes.get("timing") or {}).items():
        n = _number(value)
        if cfg.get(key, _TIMING[key][3]) != n:
            cfg[key] = n; changed = True
    agents = cfg.get("agents", {})
    for letter, limits in (changes.get("agents") or {}).items():
        agent = agents.get(letter)
        if not isinstance(agent, dict): return {"ok": False, "problems": [f"no agent {letter} is configured"]}
        for key, value in limits.items():
            n = _number(value)
            # Written even when it equals today's default: a dispatcher from an older version may assume another one.
            if key not in agent or agent[key] != n:
                agent[key] = n; changed = True
    if changed:
        result = agent_setup.save_config(root, cfg, True, state["sha256"])
        if not result["ok"]: return {"ok": False, "problems": result["problems"], "saved": saved}
        saved.append("agents.json")
    if names or prefixes:
        bad = party_names.save(root, names, prefixes)
        if bad: return {"ok": False, "problems": bad, "saved": saved}
        saved.append("names")
    return {"ok": True, "saved": saved, "output": _summary(saved)}


def _summary(saved):
    if not saved: return "Nothing changed."
    parts = {"names": "names", "agents.json": "dispatcher and agent settings"}
    return "Saved " + " and ".join(parts[s] for s in saved) + ". The dispatcher picks them up on its next check."


def open_folder(path):
    """Open a folder in the file manager (Windows only; elsewhere report the path)."""
    if not os.path.isdir(path): return {"ok": False, "output": f"Folder not found: {path}"}
    if os.name != "nt": return {"ok": True, "output": path}
    os.startfile(path)   # noqa: S606 - a folder the user configured, opened in Explorer
    return {"ok": True, "output": f"Opened {path}"}
