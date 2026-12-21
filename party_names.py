"""Display names for the bus parties, kept in <bus>/names.json.

The keys (A, S, G agents, P, X and L experimental agents, R you, D dispatcher) are fixed internal IDs. What people see
is each party's name (typed after @) and letter (it numbers their messages, A1, and names them in bus commands).
Letters default to the key, and U for you; the owner can give any party any letter except D, the dispatcher's.
Historical names and letters stay associated with their original party.
"""
import json
import os
import re
import tempfile

DEFAULTS = {"A": "Claude", "S": "Codex", "G": "Gemini", "P": "Copilot", "X": "Grok", "L": "Local", "R": "Owner", "D": "Dispatcher"}
AGENTS = "ASGPXL"   # every agent seat, in display order
EXPERIMENTAL = "PXL"   # optional seats, off until configured
EDITABLE = AGENTS + "R"
RULE = "one word of 2 to 20 letters, digits, - or _, starting with a letter"
_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_-]{1,19}")
_RESERVED = {"all", "none", "last", "dispatcher"}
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
    owner = owner_id_prefix(root, msgs_dir)
    return _resolve({letter: owner if letter == "R" else letter for letter in DEFAULTS}, {})


def _resolve(defaults, custom, history=None):
    """Every party's letter: the ones the owner chose, then the defaults. A party whose default letter someone else
    has (the owner picked S, or Pat numbered P1 before Copilot existed) moves to a free letter of its name
    (Codex -> C), else the first free letter."""
    history = history or {}
    result, used = dict(custom), set(custom.values())
    free = lambda c, letter: c not in used and history.get(c, letter) == letter   # not another party's earlier letter
    for letter in ("D", "R", *AGENTS):
        if letter in result: continue
        prefix = defaults[letter]
        if not free(prefix, letter):
            prefix = next(c for c in DEFAULTS[letter].upper() + "".join(map(chr, range(65, 91)))
                          if "A" <= c <= "Z" and free(c, letter) and c not in defaults.values())
        result[letter] = prefix
        used.add(prefix)
    return result


def prefix_problems(mapping):
    """Any letter A to Z except D (the dispatcher's), one per party."""
    if any(letter not in EDITABLE or not isinstance(prefix, str) or not re.fullmatch(r"[A-Z]", prefix)
           for letter, prefix in mapping.items()):
        return ["each letter must be one letter from A to Z"]
    if "D" in mapping.values():
        return ["D is the dispatcher's letter"]
    if len(set(mapping.values())) != len(mapping):
        return ["each party needs its own letter"]
    return []


def _custom(root):
    existing = _read(root, "message-prefixes.json")
    settings = _read(root, "names.json").get("prefixes", {})
    custom = {**existing, **(settings if isinstance(settings, dict) else {})}
    return {} if prefix_problems(custom) else custom


def prefixes(root, msgs_dir=None):
    """Every party's letter (it numbers their messages and names them in bus commands): the owner's choices first,
    including the separate file used by earlier local installations, then the defaults."""
    owner = owner_id_prefix(root, msgs_dir)
    history = {}
    for letter, old in _history(root, "prefixHistory").items():
        for prefix in old: history.setdefault(prefix, letter)
    return _resolve({letter: owner if letter == "R" else letter for letter in DEFAULTS}, _custom(root), history)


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
    """Which party wrote messages numbered with each letter: today's letters, then earlier ones, then the defaults
    (messages from before letters could change)."""
    owners = {prefix: letter for letter, prefix in prefixes(root, msgs_dir).items()}
    for letter, old in _history(root, "prefixHistory").items():
        for prefix in old:
            owners.setdefault(prefix, letter)
    for k in DEFAULTS:
        owners.setdefault(k, k)
    return owners


def _numbered(root, prefix):
    folder = os.path.join(str(root), "msgs")
    try: return any(re.fullmatch(prefix + r"\d+\.md", n) for n in os.listdir(folder))
    except OSError: return False


def label_problems(root, names, new_prefixes):
    wanted = {**load(root), **names}
    found = problems(wanted) + prefix_problems(new_prefixes)
    if found:
        return found
    known_names = aliases(root)
    for letter, name in wanted.items():
        if known_names.get(name.casefold(), letter) != letter:
            found.append(f"{name} is already used in another party's message history")
    # A letter is free unless another party's messages are already numbered with it.
    history = {}
    for letter, old in _history(root, "prefixHistory").items():
        for prefix in old: history.setdefault(prefix, letter)
    current = {prefix: letter for letter, prefix in prefixes(root).items()}
    for letter, prefix in new_prefixes.items():
        other = history.get(prefix) or current.get(prefix)
        if other and other != letter and _numbered(root, prefix):
            found.append(f"letter {prefix} already numbers another party's messages")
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
        if (letter in new_prefixes or current[letter] != wanted[letter]) and _numbered(root, active_prefixes[letter]):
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
    # A letter the owner now uses is the owner's choice; a party it pushed aside moves (Codex -> C). Keep the
    # chosen ones unique by dropping older choices that clash with the new ones.
    custom = {k: v for k, v in custom.items() if k in new_prefixes or v not in new_prefixes.values()}
    target = {k: wanted[k] for k in EDITABLE}
    target.update(aliases=old_names, prefixes=custom, prefixHistory=old_prefixes)
    _write(root, target)
    # Remember every letter that changed, including parties moved aside, so their messages stay theirs.
    after = prefixes(root)
    if has_messages(root) and after != active_prefixes:
        for letter in EDITABLE:
            if after[letter] != active_prefixes[letter] and _numbered(root, active_prefixes[letter]):
                old_prefixes[letter] = list(dict.fromkeys([*old_prefixes.get(letter, []), active_prefixes[letter]]))
        target.update(prefixHistory=old_prefixes)
        _write(root, target)
    return []


def _write(root, target):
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



OWNER_DEFAULT = "U"   # the owner's letter (U for user) until they pick one


def owner_letter(name, taken="ASGD"):
    """The letter 9.0 gave the owner: the first letter of their name that no agent or the dispatcher used
    (Mia -> M, Sam -> M, Alex -> L), R when none was free. Kept only so those buses keep numbering the same way."""
    return next((c for c in str(name or "").upper() if "A" <= c <= "Z" and c not in taken), "R")


def owner_id_prefix(root, msgs_dir=None):
    """Your letter when you have not picked one: U. A bus that already numbered your messages keeps that letter,
    so its numbering carries on: R1, R2 (before IDs followed your name) or the letter from your name (Mia: M1)."""
    folder = msgs_dir or os.path.join(str(root), "msgs")
    try:
        files = os.listdir(folder)
    except OSError:
        return OWNER_DEFAULT
    if any(_OLD_OWNER_ID.fullmatch(n) for n in files):
        return "R"
    mine = {n.casefold() for n, letter in aliases(root).items() if letter == "R"}
    for name in dict.fromkeys([load(root)["R"], *_history(root, "aliases").get("R", [])]):
        earlier = owner_letter(name)
        first = next((n for n in sorted(files) if re.fullmatch(earlier + r"\d+\.md", n)), None)
        if first and _sender(os.path.join(folder, first)) in mine:
            return earlier
    return OWNER_DEFAULT


def _sender(path):
    try:
        with open(path, encoding="utf-8-sig") as f: head = f.readline()
    except OSError:
        return ""
    m = re.match(r"^### \w+ \| (.+?) > ", head)
    return m.group(1).strip().casefold() if m else ""
