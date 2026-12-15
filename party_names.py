"""Display names for the bus parties, kept in <bus>/names.json.

The letters (A, S, G agents, R you, D dispatcher) are fixed IDs. Names are what people see and type after @.
Messages store names, so they can only change while the bus has no messages.
"""
import json
import os
import re

DEFAULTS = {"A": "Claude", "S": "Codex", "G": "Gemini", "R": "Owner", "D": "Dispatcher"}
EDITABLE = "ASGR"
RULE = "one word of 2 to 20 letters, digits, - or _, starting with a letter"
_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_-]{1,19}")
_RESERVED = {"all", "none", "last", "dispatcher"}


def problems(names):
    """Why these names can't be used, as a list of sentences."""
    out, seen = [], {}
    for letter in EDITABLE:
        name = names.get(letter, DEFAULTS[letter])
        who = "your name" if letter == "R" else f"agent {letter}'s name"
        if not isinstance(name, str) or not _NAME.fullmatch(name) or name.lower() in _RESERVED:
            out.append(f"{who} must be {RULE}")
        elif name.lower() in seen:
            out.append(f"{who} is the same as {seen[name.lower()]}")
        else:
            seen[name.lower()] = who
    return out


def load(root):
    """Effective names for a bus folder. Anything unreadable or invalid falls back to the defaults."""
    names = dict(DEFAULTS)
    try:
        with open(os.path.join(str(root), "names.json"), encoding="utf-8-sig") as f:
            saved = json.load(f)
        names.update({k: v for k, v in saved.items() if k in EDITABLE})
    except (OSError, ValueError, AttributeError):
        return names
    return dict(DEFAULTS) if problems(names) else names


def has_messages(root):
    folder = os.path.join(str(root), "msgs")
    return os.path.isdir(folder) and any(n.endswith(".md") for n in os.listdir(folder))


def save(root, names):
    """Write names.json. Returns a list of problems; empty means saved (or nothing to change)."""
    current = load(root)
    wanted = {**current, **{k: v.strip() for k, v in names.items() if k in EDITABLE and isinstance(v, str)}}
    found = problems(wanted)
    if found:
        return found
    if wanted == current:
        return []
    if has_messages(root):
        return ["names can't change after the first message: earlier messages are filed under the old names"]
    path = os.path.join(str(root), "names.json")
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump({k: wanted[k] for k in EDITABLE}, f, indent=2)
        f.write("\n")
    os.replace(path + ".tmp", path)
    return []
