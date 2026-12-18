"""Permission levels for the headless CLI agents (Alder). Pure: reads and rewrites an agents.json command list.
The dispatcher rereads agents.json when it changes, so a new level applies from an agent's next run."""
import json
import re

LEVELS = ("read", "edit", "full")
LABELS = {"read": "Read only", "edit": "Edit files", "full": "Full access",
          "default": "CLI default", "custom": "Custom (set by hand)"}
FLAGS = {   # provider -> level -> flags
    "claude": {"read": ["--permission-mode", "plan"], "edit": ["--permission-mode", "acceptEdits"],
               "full": ["--dangerously-skip-permissions"]},
    "codex": {"read": ["--sandbox", "read-only"], "edit": ["--sandbox", "workspace-write"],
              "full": ["--dangerously-bypass-approvals-and-sandbox"]},
    "agy": {"read": ["--mode", "plan"], "edit": ["--mode", "accept-edits"],
            "full": ["--dangerously-skip-permissions"]},
    # Experimental. Copilot refuses unapproved tools in a -p run, so "read" only has to stop file writes.
    "copilot": {"read": ["--deny-tool=write"], "edit": ["--allow-tool=write"], "full": ["--allow-all"]},
    "grok": {"read": ["--permission-mode", "dontAsk"], "edit": ["--permission-mode", "acceptEdits"],
             "full": ["--always-approve"]},
}
# Every permission switch a level replaces. True: the switch takes a value.
SWITCHES = {
    "claude": {"--permission-mode": True, "--dangerously-skip-permissions": False,
               "--allow-dangerously-skip-permissions": False},
    "codex": {"--sandbox": True, "-s": True, "--dangerously-bypass-approvals-and-sandbox": False,
              "--approve-for-me": False, "--full-auto": False},
    "agy": {"--mode": True, "--dangerously-skip-permissions": False},
    "copilot": {"--allow-tool": True, "--deny-tool": True, "--allow-all-tools": False, "--allow-all": False,
                "--yolo": False, "--allow-all-paths": False},
    "grok": {"--permission-mode": True, "--always-approve": False, "--yolo": False},
}
NOTES = {
    "read": "Looks but changes nothing. It may be unable to post on the bus, so it may not reply.",
    "edit": "Can change files; commands that need approval are refused. It may be unable to post on the bus.",
    "full": "No permission prompts and no sandbox: it can run any command on this computer.",
}


# What we saw each program do when started unattended at a level (8.1 testing).
PROVIDER_NOTES = {
    ("claude", "read"): "Looks but changes nothing. It cannot post on the bus, so it never replies.",
    ("codex", "read"): "Looks but changes nothing. It cannot post on the bus, so it never replies.",
    ("agy", "read"): "Changes nothing. It can reply, but stops if it tries any other command.",
    ("claude", "edit"): "Can change files and reply. Other commands, such as tests, are refused unless you have allowed them.",
    ("codex", "edit"): "Can change files, run commands inside its sandbox, and reply.",
    ("agy", "edit"): "Stops as soon as it tries any command except posting on the bus, so real work often fails.",
    ("copilot", "read"): "Experimental, not yet tried unattended. Reads files and may post on the bus; other commands are refused.",
    ("copilot", "edit"): "Experimental, not yet tried unattended. Can change files and post on the bus; other commands are refused.",
    ("grok", "read"): "Experimental, not yet tried unattended. Reads files and may post on the bus; other commands are refused.",
    ("grok", "edit"): "Experimental, not yet tried unattended. Can change files and post on the bus; other commands are refused.",
}


def note(level, who):
    return PROVIDER_NOTES.get((who, level)) or NOTES.get(level, "")


def provider(cmd):
    """'claude', 'codex', 'agy', 'copilot', 'grok' or None, from the program name (codex-headless.cmd counts as codex)."""
    if not cmd: return None
    name = re.split(r"[\\/]", cmd[0])[-1].lower()
    name = re.sub(r"(-headless)?(\.(exe|cmd|bat|ps1))?$", "", name)
    if name in ("codex-x86_64-pc-windows-msvc", "codex-aarch64-pc-windows-msvc"): return "codex"
    return name if name in FLAGS else None


def _split(cmd):
    """(command without permission switches, [the switches found, each with its value])."""
    switches = SWITCHES[provider(cmd)]
    kept, found, i = [cmd[0]], [], 1
    while i < len(cmd):
        name, eq, value = cmd[i].partition("=")
        if _bus_rule(cmd, i): kept.append(cmd[i])   # bus_access's own rule is not a level
        elif name in switches:
            if switches[name]:
                if not eq and i + 1 < len(cmd): value, i = cmd[i + 1], i + 1
                found += [name, value]
            else: found.append(name)
        else: kept.append(cmd[i])
        i += 1
    return kept, found


def level_of(cmd):
    """'read', 'edit', 'full', 'default' (no switches) or 'custom' (anything we would not have written)."""
    who = provider(cmd)
    if not who: return "custom"
    found = _split(cmd)[1]
    if not found: return "default"
    return next((level for level, flags in FLAGS[who].items() if _split([cmd[0], *flags])[1] == found), "custom")


def _copilot_bus_rule(bus): return f"--allow-tool=shell(python {bus}/bus.py:*)"


def _grok_bus_rules(bus): return ["--allow", f"Bash(python {bus}/bus.py *)", "--allow", f'Bash(python "{bus}/bus.py" *)']


def _bus_rule(cmd, i):
    """True for the bus-command rule bus_access adds to a Copilot command."""
    return provider(cmd) == "copilot" and cmd[i].startswith("--allow-tool=shell(python ") and "/bus.py:*)" in cmd[i]


def bus_command_rule(bus_dir):
    """Antigravity allow rule for the bus command only: one or more `python <bus>/bus.py ...` joined with ;.
    Redirection, pipes, && and $ outside single quotes do not match."""
    parts = [re.sub(r"([.^$*+?{}()|\[\]])", r"\\\1", p) for p in re.split(r"[\\/]+", str(bus_dir)) if p]
    path = r"[/\\]+".join(parts + [r"bus\.py"])
    one = "python3? [\"']?" + path + "[\"']?" + r""" (?:"[^"`$\r\n]*"|'[^'\r\n]*'|[^&|;<>`$"'\r\n])*"""
    move = r"""(?:Set-Location|cd) (?:"[^"`$\r\n]*"|'[^'\r\n]*'|[^&|;<>`$"'\r\n])+; *"""   # agents often do this first
    return f"command(regex:(?:{move})?{one}(?:; *{one})*)"


def bus_access(cmd, bus_dir):
    """Let a restricted agent reach the message folder, which is outside its working folder. Without this it
    cannot reply. Claude also needs the bus command pre-approved, since nobody is there to approve it."""
    who = provider(cmd)
    if not who or not bus_dir or level_of(cmd) == "full": return list(cmd)
    out, bus = list(cmd), str(bus_dir).replace("\\", "/")
    extra = []
    if who != "grok" and not any(str(a).replace("\\", "/").rstrip("/").casefold() == bus.casefold() for a in out):
        extra += ["--add-dir", bus]   # Grok has no --add-dir; its rules below cover the bus command
    if who == "claude" and "--allowedTools" not in out:
        extra += ["--allowedTools", f"Bash(python {bus}/bus.py:*)", f"PowerShell(python {bus}/bus.py:*)"]
    if who == "copilot" and not any(_bus_rule(out, i) for i in range(len(out))):
        extra.append(_copilot_bus_rule(bus))
    if who == "grok" and "--allow" not in out:
        extra += _grok_bus_rules(bus)
    if who == "agy" and "--settings" not in out:
        extra += ["--settings", json.dumps({"permissions": {"allow": [bus_command_rule(bus_dir)]}})]
    at = out.index("exec") + 1 if who == "codex" and "exec" in out else len(out)
    return out[:at] + extra + out[at:]


def set_level(cmd, level):
    """A new command with this level; every other argument stays."""
    who = provider(cmd)
    if not who: raise ValueError("permissions for this program must be set in its command by hand")
    if level not in LEVELS: raise ValueError(f"pick a permission level: {', '.join(LEVELS)}")
    kept = _split(cmd)[0]
    at = kept.index("exec") + 1 if who == "codex" and "exec" in kept else len(kept)
    return kept[:at] + FLAGS[who][level] + kept[at:]
