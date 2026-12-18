"""Console rules shared by every LatchCrew front end: replies, approvals, message filter.
No UI imports, so the terminal console (busui_actions.py) and the desktop app (bridge.py) use one copy.
Everything posts through bus.post. A reply closes only the asks the owner picked."""
import re
from datetime import datetime, timezone, timedelta
import bus

AGENTS = bus.AGENTS
EXPIRY = (("1 hour", 1), ("8 hours", 8), ("24 hours", 24))   # the core refuses more than agents.json approval_hours (24)
DEFAULT_EXPIRY_H = 24
APPROVAL_WORDS = re.compile(r"\b(?:merge|push|install)\b", re.I)

def is_chain(line):
    """True for 'a ; b' and 'a && b'. Chains always go through bus.run_line, command by command."""
    return len(bus.split_chain(line)[0]) > 1

# ---------- replies ----------
def asks_waiting_on_owner(letter, msgs):
    """Open asks agent `letter` sent that still wait on the owner, newest first."""
    return [m for m in reversed(bus.open_asks(msgs)) if m.frm == bus.NAMES[letter] and "R" in m.waiting]

def parse_reply_line(line):
    """'@codex text' -> ('S', 'ask', 'text'); '!fyi @codex text' -> ('S', 'fyi', 'text'). None for anything else:
    chains, several agents, @all, commands, or text without an @agent go through the normal console path."""
    if is_chain(line): return None
    kind = "ask"
    if line.lower().startswith("!fyi "): kind, line = "fyi", line[5:].strip()
    m = re.match(r"^@(\w+)\s+(.+)$", line, re.S)
    if not m: return None
    who, text = m.group(1).lower(), m.group(2).strip()
    if who not in bus.LETTER or bus.LETTER[who] not in AGENTS or text.startswith(("/", "@")): return None
    return bus.LETTER[who], kind, text

def send_reply(letter, kind, text, close_ids=()):
    """Post the owner's message to one agent. It replies to and closes exactly close_ids (possibly none)."""
    ids = " ".join(close_ids) or None
    return bus.post("R", bus.NAMES[letter], kind, text, re_=ids, closes=ids)

# ---------- approvals ----------
def approval_ask(letter, msgs):
    """Id of the newest ask from this agent that an approval answers, or None."""
    return next((m.id for m in asks_waiting_on_owner(letter, msgs) if APPROVAL_WORDS.search(m.first)), None)

def parse_typed_approval(line):
    """'/approve @codex merge PR 1' or '@codex /approve merge PR 1' -> (letter or None, action or '', target).
    None if the line is not an approval (or is a chain). A missing action means: ask for it, never approve."""
    if is_chain(line): return None
    cmd, _, rest = line.strip().partition(" "); rest = rest.strip()
    if cmd.startswith("@") and (rest == "/approve" or rest.startswith("/approve ")):
        cmd, rest = "/approve", f"{cmd} {rest[len('/approve'):].strip()}"
    if cmd != "/approve": return None
    m = re.match(r"^@(\w+)\s*(.*)$", rest)
    letter = bus.LETTER.get(m.group(1).lower()) if m else None
    words = (m.group(2) if m else rest).split()
    action = words.pop(0).lower() if words and words[0].lower() in bus.ACTIONS else ""
    return (letter if letter and letter in AGENTS else None), action, " ".join(words)

def expiry_iso(hours, now=None):
    t = (now or datetime.now(timezone.utc)) + timedelta(hours=hours)
    return t.strftime("%Y-%m-%d %H:%M:%SZ")

def approval_problem_text(letter, action, target):
    if not letter or letter not in AGENTS: return "pick one agent"
    if action not in bus.ACTIONS: return f"pick an action: {', '.join(bus.ACTIONS)}"
    if not target.strip(): return "say what it covers: a PR number, a commit or the devices/build"
    return None

def send_approval(letter, action, target, hours=DEFAULT_EXPIRY_H, answers=None):
    """One approval for one agent, one action and one target, with an expiry. The text starts with the action, so older
    agents already read it as that action only; target and expires are fields for bus.approval_problem."""
    bad = approval_problem_text(letter, action, target)
    if bad: raise ValueError(bad)
    target = " ".join(target.split())
    extra = {"action": action, "target": target, "expires": expiry_iso(hours)}
    return bus.post("R", bus.NAMES[letter], "approve", f"{action} {target}", re_=answers, closes=answers, extra=extra)

# ---------- filter ----------
def parse_filter(spec):
    """'from:codex kind:ask topic:v7 some words' -> dict. Empty or 'off' clears it."""
    f = {}
    words = []
    for w in (spec or "").split():
        k, sep, v = w.partition(":")
        if sep and k.lower() in ("from", "to", "kind", "topic") and v: f[k.lower()] = v.lower()
        else: words.append(w.lower())
    if words and words != ["off"]: f["text"] = " ".join(words)
    return f

def matches(m, f):
    if not f: return True
    if "from" in f and not (m.frm.lower().startswith(f["from"]) or bus.LETTER.get(m.frm.lower(), "").lower() == f["from"]): return False
    if "to" in f and not any(t.lower().startswith(f["to"]) for t in m.to): return False
    if "kind" in f and m.kind != f["kind"]: return False
    if "topic" in f and m.topic.lower() != f["topic"]: return False
    if "text" in f and f["text"] not in m.text.lower(): return False
    return True

def describe_filter(f):
    return " ".join(f"{k}:{v}" for k, v in f.items() if k != "text") + (f' "{f["text"]}"' if "text" in f else "") if f else "off"
