"""Installation-time agent configuration. Validates without launching any agent."""
import hashlib
import copy
import json
import math
import os
from pathlib import Path
import subprocess
import uuid

import agent_permissions
import agent_tools
import github_access
import party_names

SKIPS_GIT_CHECK = ("--dangerously-bypass-approvals-and-sandbox", "--yolo", "--skip-git-repo-check")


def validate_config(data, previous=None):
    problems = []
    if not isinstance(data, dict): return ["configuration must be an object"]
    agents = data.get("agents")
    if not isinstance(agents, dict) or not agents: return ["configure at least one agent"]
    agent_tools.refresh_path()   # a program installed since setup opened counts
    previous_agents = previous.get("agents", {}) if isinstance(previous, dict) else {}
    if not isinstance(previous_agents, dict): previous_agents = {}
    enabled = 0
    for letter, agent in agents.items():
        if letter not in party_names.AGENTS:
            problems.append(f"unknown agent ID: {letter}"); continue
        if not isinstance(agent, dict): problems.append(f"{letter}: agent must be an object"); continue
        if not isinstance(agent.get("enabled", True), bool): problems.append(f"{letter}: enabled must be true or false")
        if agent.get("enabled", True): enabled += 1
        argv = agent.get("cmd")
        if not isinstance(argv, list) or not argv or not all(isinstance(v, str) and "\x00" not in v for v in argv):
            problems.append(f"{letter}: command must be a nonempty argv array"); continue
        old = previous_agents.get(letter, {})
        if not isinstance(old, dict): old = {}
        old_argv = old.get("cmd") if isinstance(old.get("cmd"), list) else []
        activating = not old.get("enabled", True) and agent.get("enabled", True)
        executable = argv[0]
        if (not old_argv or old_argv[0] != executable or activating) and (not executable or not (agent_tools.executable(executable) or Path(executable).is_absolute() and Path(executable).is_file())):
            problems.append(f"{letter}: executable not found")
        local_adapter = letter == "L" and len(argv) > 1 and Path(argv[1]).name == "local_agent.py"
        if not local_adapter and not any("{prompt}" in v for v in argv): problems.append(f"{letter}: command must contain {{prompt}}")
        # A new or edited command must say what the agent may do; an untouched one is left alone.
        if agent_permissions.provider(argv) and argv != old_argv and agent_permissions.level_of(argv) == "default":
            problems.append(f"{letter}: choose a permission level")
        cwd = agent.get("cwd")
        # Only when this agent's own settings change, so it never blocks an edit to another agent.
        if (agent_permissions.provider(argv) == "codex" and agent.get("enabled", True) and isinstance(cwd, str)
                and (argv != old_argv or old.get("cwd") != cwd or activating)
                and Path(cwd).is_dir() and not agent_tools.in_git_repo(cwd) and not set(SKIPS_GIT_CHECK) & set(argv)):
            problems.append(f"{letter}: Codex only runs in a Git repository folder; use Make Git repository in agent setup")
        # A turned-off agent that was saved without a folder never runs, so it can't block saving other settings.
        unplaced = not agent.get("enabled", True) and not cwd and not old.get("cwd")
        if unplaced or (local_adapter and not cwd): pass
        elif not isinstance(cwd, str) or not Path(cwd).is_absolute() or ((old.get("cwd") != cwd or activating) and not Path(cwd).is_dir()):
            problems.append(f"{letter}: choose an existing absolute working folder")
        elif agent.get("branch") and (old.get("branch") != agent.get("branch") or old.get("cwd") != cwd or activating):
            result = subprocess.run(["git", "-C", cwd, "branch", "--show-current"], capture_output=True, text=True,
                                    timeout=10, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if result.returncode or result.stdout.strip() != agent["branch"]:
                problems.append(f"{letter}: selected folder is not on the configured Git branch {agent['branch']}, and no worktree "
                                "of it is; use Make worktree, choose a folder on that branch, or clear Git Branch")
        for key in ("max_runs_per_hour", "timeout_minutes"):
            value = agent.get(key, 1)
            if (isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value)
                    or (value < 0 if key == "max_runs_per_hour" else value <= 0)):
                requirement = "nonnegative" if key == "max_runs_per_hour" else "positive"
                problems.append(f"{letter}: {key} must be {requirement}")
    if not enabled: problems.append("enable at least one agent")
    problems += party_names.problems({**party_names.DEFAULTS, **config_names(data)})
    problems += party_names.prefix_problems(config_letters(data))
    github = data.get("github", {})
    if not isinstance(github, dict) or github.get("method", "gh") not in ("gh", "connector"):
        problems.append("choose GitHub CLI or an existing connector")
    elif github.get("repo") and not github_access.repository(github["repo"]):
        problems.append("enter the GitHub repository as owner/repo or a GitHub clone URL")
    for key in ("poll_seconds", "debounce_seconds", "live_minutes", "align_minutes", "retry_seconds", "approval_hours", "owner_reply_wait_seconds"):
        if key not in data: continue
        value = data[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0 or key == "approval_hours" and value == 0:
            problems.append(f"{key} must be a valid nonnegative number (approval_hours must be positive)")
    wait = data.get("owner_reply_wait_seconds", 180)
    if isinstance(wait, bool) or not isinstance(wait, (int, float)) or not 0 < wait <= 1800:
        problems.append("owner_reply_wait_seconds must be positive and at most 1800")
    return problems


def config_names(data):
    """Names carried in a setup form: {"owner": ..., "agents": {letter: {"name": ...}}}."""
    names = {}
    if isinstance(data.get("owner"), str) and data["owner"].strip(): names["R"] = data["owner"].strip()
    for letter, agent in (data.get("agents") or {}).items():
        if letter in party_names.AGENTS and isinstance(agent, dict) and isinstance(agent.get("name"), str) and agent["name"].strip():
            names[letter] = agent["name"].strip()
    return names


def config_letters(data):
    """Letters chosen in a setup form: {"letters": {"R": "U", "A": "C", ...}}. Blank ones keep the default."""
    raw = data.get("letters") if isinstance(data, dict) else None
    if not isinstance(raw, dict): return {}
    return {k: v.strip().upper() if isinstance(v, str) else v for k, v in raw.items()
            if k in party_names.EDITABLE and not (isinstance(v, str) and not v.strip())}


def read_config(bus_dir):
    path = Path(bus_dir) / "agents.json"
    if not path.exists(): return {"exists": False, "config": {"agents": {}}, "sha256": None}
    raw = path.read_bytes()
    data = json.loads(raw.decode("utf-8-sig"))
    if not isinstance(data, dict) or not isinstance(data.get("agents"), dict):
        raise ValueError("agents.json must contain an object with an agents object")
    return {"exists": True, "config": data, "sha256": hashlib.sha256(raw).hexdigest()}


def resolve_commands(data):
    data = copy.deepcopy(data)
    if isinstance(data, dict) and isinstance(data.get("agents"), dict):
        for agent in data["agents"].values():
            if isinstance(agent, dict) and isinstance(agent.get("cmd"), list):
                agent["cmd"] = agent_tools.resolve_command(agent["cmd"])
    return data


def save_config(bus_dir, data, replace=False, expected_sha256=None):
    data = resolve_commands(data)
    root = Path(bus_dir).resolve()
    try: previous = read_config(root)["config"]
    except (ValueError, OSError): previous = None
    problems = validate_config(data, previous)
    if problems: return {"ok": False, "problems": problems}
    root = Path(bus_dir).resolve()
    if not (root / "bus.py").is_file(): return {"ok": False, "problems": ["selected folder has no installed bus core"]}
    # Names live in names.json (the bus reads it); agents.json keeps only how to run each agent.
    found = party_names.save(root, config_names(data), config_letters(data))
    if found: return {"ok": False, "problems": found}
    data = {k: v for k, v in data.items() if k not in ("owner", "letters")}
    data["agents"] = {x: {k: v for k, v in a.items() if k != "name"} for x, a in data["agents"].items()}
    state = root / "state"; state.mkdir(exist_ok=True)
    path = root / "agents.json"
    lock = state / "agent-setup.lock"
    try: handle = lock.open("x")
    except FileExistsError: return {"ok": False, "problems": ["another setup is saving configuration"]}
    backup = None
    temporary = root / ("agents." + uuid.uuid4().hex + ".tmp")
    try:
        if path.exists():
            old = path.read_bytes()
            if not replace or not expected_sha256 or hashlib.sha256(old).hexdigest() != expected_sha256:
                return {"ok": False, "problems": ["existing configuration changed or replacement was not confirmed; reload it first"]}
            backups = state / "config-backups"; backups.mkdir(exist_ok=True)
            backup = backups / (uuid.uuid4().hex + ".json")
            backup.write_bytes(old)
        temporary.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n", encoding="utf-8")
        os.replace(temporary, path)
        return {"ok": True, "backup": str(backup) if backup else None, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
    finally:
        handle.close(); lock.unlink()
        if temporary.exists(): temporary.unlink()
