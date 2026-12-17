"""Display names for the bus parties, kept in <bus>/names.json.

The letters (A, S, G agents, R you, D dispatcher) are fixed IDs. Names are what people see and type after @.
Historical names and prefixes stay associated with their original party.
Agent and dispatcher messages are numbered by their letter (A1, S1, D1). Your messages are numbered by a letter from
your own name (Mia posts M1, M2), so a new bus doesn't show someone else's initial.
"""
import json
import os
import re
import tempfile

DEFAULTS = {"A": "Claude", "S": "Codex", "G": "Gemini", "R": "Owner", "D": "Dispatcher"}
EDITABLE = "ASGR"
RULE = "one word of 2 to 20 letters, digits, - or _, starting with a letter"
_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_-]{1,19}")
_RESERVED = {"all", "none", "last", "dispatcher"}
ID_LETTERS_TAKEN = "ASGD"   # message ID prefixes the agents and the dispatcher always use
_OLD_OWNER_ID = re.compile(r"R\d+\.md")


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


def _read(root, name):
    """Read optional user settings without changing the on-disk file."""
    try:
        with open(os.path.join(str(root), name), encoding="utf-8-sig") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def default_prefixes(root, msgs_dir=None):
    return {letter: owner_id_prefix(root, msgs_dir) if letter == "R" else letter for letter in DEFAULTS}


def prefix_problems(mapping):
    if any(letter not in EDITABLE or not isinstance(prefix, str) or not re.fullmatch(r"[A-Z]", prefix)
           for letter, prefix in mapping.items()):
        return ["message prefixes must be one uppercase letter per party"]
    taken = {key: key for key in DEFAULTS}
    for letter, prefix in mapping.items():
        if prefix in taken and taken[prefix] != letter:
            return [f"message prefix {prefix} already belongs to another party"]
        taken[prefix] = letter
    return []


def prefixes(root, msgs_dir=None):
    """Resolve saved prefixes, including the separate file used by earlier local installations."""
    defaults = default_prefixes(root, msgs_dir)
    existing = _read(root, "message-prefixes.json")
    settings = _read(root, "names.json").get("prefixes", {})
    custom = {**existing, **(settings if isinstance(settings, dict) else {})}
    if prefix_problems(custom):
        return defaults
    result = {**defaults, **custom}
    return result if len(set(result.values())) == len(result) else defaults


def _history(root, key):
    value = _read(root, "names.json").get(key)
    if not isinstance(value, dict):
        return {}
    return {letter: [item for item in entries if isinstance(item, str)]
            for letter, entries in value.items() if letter in EDITABLE and isinstance(entries, list)}


def aliases(root, names=None):
    current = names if names is not None else load(root)
    result = {name.casefold(): letter for letter, name in current.items()}
    for letter, old in _history(root, "aliases").items():
        for name in old:
            result.setdefault(name.casefold(), letter)
    return result


def prefix_owners(root, msgs_dir=None):
    owners = {k: k for k in DEFAULTS}
    for letter, old in _history(root, "prefixHistory").items():
        for prefix in old:
            owners.setdefault(prefix, letter)
    for letter, prefix in prefixes(root, msgs_dir).items():
        owners.setdefault(prefix, letter)
    return owners


def label_problems(root, names, new_prefixes):
    wanted = {**load(root), **names}
    found = problems(wanted) + prefix_problems(new_prefixes)
    if found:
        return found
    known_names = aliases(root)
    known_prefixes = prefix_owners(root)
    for letter, name in wanted.items():
        if known_names.get(name.casefold(), letter) != letter:
            found.append(f"{name} is already used in another party's message history")
    active = {**prefixes(root), **new_prefixes}
    if len(set(active.values())) != len(active):
        found.append("each party needs a unique message prefix")
    for letter, prefix in new_prefixes.items():
        if known_prefixes.get(prefix, letter) != letter:
            found.append(f"message prefix {prefix} is already used in another party's message history")
    return found


def save(root, names, new_prefixes=None):
    """Save labels for future posts, retaining the names and prefixes used in existing messages."""
    names = {k: v.strip() for k, v in names.items() if k in EDITABLE and isinstance(v, str)}
    new_prefixes = {} if new_prefixes is None else new_prefixes
    found = label_problems(root, names, new_prefixes)
    if found:
        return found
    current = load(root)
    active_prefixes = prefixes(root)
    wanted = {**current, **names}
    if wanted == current and all(active_prefixes[k] == v for k, v in new_prefixes.items()):
        return []
    old_names = _history(root, "aliases")
    old_prefixes = _history(root, "prefixHistory")
    for letter in EDITABLE:
        if current[letter] != wanted[letter]:
            old_names[letter] = list(dict.fromkeys([*old_names.get(letter, []), current[letter]]))
        if letter in new_prefixes or current[letter] != wanted[letter]:
            old_prefixes[letter] = list(dict.fromkeys([*old_prefixes.get(letter, []), active_prefixes[letter]]))
    # Retain customized prefixes, plus the active owner prefix across future renames.
    custom = {**_read(root, "message-prefixes.json")}
    previous = _read(root, "names.json").get("prefixes")
    if isinstance(previous, dict):
        custom.update(previous)
    if prefix_problems(custom):
        custom = {}
    custom.update(new_prefixes)
    if "R" not in custom and wanted["R"] != current["R"] and has_messages(root):
        custom["R"] = active_prefixes["R"]
    target = {k: wanted[k] for k in EDITABLE}
    target.update(aliases=old_names, prefixes=custom, prefixHistory=old_prefixes)
    path = os.path.join(str(root), "names.json")
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=root, delete=False) as f:
        tmp = f.name
        json.dump(target, f, indent=2)
        f.write("\n")
    try:
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    return []



def owner_letter(name):
    """The letter that numbers your messages: the first letter of your name that no agent or the dispatcher uses
    (Mia -> M, Sam -> M, Alex -> L). R when none is free."""
    return next((c for c in str(name or "").upper() if "A" <= c <= "Z" and c not in ID_LETTERS_TAKEN), "R")


def owner_id_prefix(root, msgs_dir=None):
    """Prefix for your next message ID. A bus that already numbered your messages R1, R2 (before IDs followed your
    name) keeps R, so its numbering carries on."""
    folder = msgs_dir or os.path.join(str(root), "msgs")
    try:
        if any(_OLD_OWNER_ID.fullmatch(n) for n in os.listdir(folder)):
            return "R"
    except OSError:
        pass
    return owner_letter(load(root)["R"])
