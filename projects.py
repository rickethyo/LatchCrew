"""Projects: the repository the agents work in, picked like VS Code's recent list.

A project is a Git repository (or plain folder) plus where each agent works in it. One project is active at a
time; activating it writes each agent's cwd and branch into agents.json, so dispatch, align and doctor keep
working unchanged. The list lives in the bus folder's projects.json (runtime data, never in the repository).

Layouts: "worktrees" gives every agent its own Git worktree next to the main checkout, on its own branch;
"shared" puts every agent in the main checkout. A branch is only ever created if the project's allowed list
names it, and an existing worktree on the agent's branch is reused rather than duplicated.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import time
import uuid

import agent_permissions
import agent_setup
import party_names

FILE = "projects.json"
RECENT_LIMIT = 30
PREFIX = {"claude": "claude", "codex": "codex", "agy": "gemini"}   # branch prefix per agent program


# ---------- git ----------
def _git(cwd, *args, timeout=60):
    try:
        p = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=timeout, stdin=subprocess.DEVNULL,
                           env=dict(os.environ, GIT_TERMINAL_PROMPT="0"),
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return p.returncode == 0, (p.stdout if p.returncode == 0 else p.stderr or p.stdout).strip()
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, str(e)


def clean_url(url):
    """A remote URL without any user:password, so nothing secret is stored or shown."""
    return re.sub(r"^(\w+://)[^/@]*@", r"\1", str(url or "").strip())


def _same(a, b):
    return os.path.normcase(os.path.abspath(str(a))).rstrip("\\/") == os.path.normcase(os.path.abspath(str(b))).rstrip("\\/")


def describe(path):
    """What a folder is: exists, git, top-level folder, current branch, remote and default branch."""
    folder = Path(str(path or "").strip())
    info = {"path": str(folder), "exists": folder.is_absolute() and folder.is_dir(), "git": False,
            "top": "", "branch": "", "remote": "", "defaultBranch": ""}
    if not info["exists"]: return info
    ok, top = _git(folder, "rev-parse", "--show-toplevel")
    if not ok: return info
    info.update(git=True, top=str(Path(top)))
    ok, branch = _git(folder, "symbolic-ref", "--short", "-q", "HEAD")
    info["branch"] = branch if ok else ""
    ok, remote = _git(folder, "remote", "get-url", "origin")
    info["remote"] = clean_url(remote) if ok else ""
    ok, head = _git(folder, "symbolic-ref", "--short", "-q", "refs/remotes/origin/HEAD")
    info["defaultBranch"] = head.split("/", 1)[1] if ok and "/" in head else (info["branch"] or "main")
    return info


def worktrees(repo):
    """[{path, branch}] for every worktree of the repository (branch "" when detached)."""
    ok, out = _git(repo, "worktree", "list", "--porcelain")
    if not ok: return []
    found, cur = [], None
    for line in out.splitlines():
        if line.startswith("worktree "):
            cur = {"path": str(Path(line[9:])), "branch": ""}; found.append(cur)
        elif line.startswith("branch refs/heads/") and cur is not None:
            cur["branch"] = line[len("branch refs/heads/"):]
    return found


# ---------- the store ----------
def _path(bus_dir): return Path(bus_dir) / FILE


def load(bus_dir):
    try:
        data = json.loads(_path(bus_dir).read_text(encoding="utf-8-sig"))
        if isinstance(data, dict) and isinstance(data.get("projects"), list): return data
    except (OSError, ValueError): pass
    return {"version": 1, "active": None, "projects": []}


def save(bus_dir, data):
    path = _path(bus_dir)
    tmp = path.with_name(f"projects.{uuid.uuid4().hex}.tmp")
    try:
        tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, path)
    finally:
        if tmp.exists(): tmp.unlink()


def project_id(path): return hashlib.sha1(os.path.normcase(os.path.abspath(str(path))).encode()).hexdigest()[:12]


def _find(data, pid): return next((p for p in data["projects"] if p.get("id") == pid), None)


def default_branches(agents, base):
    """claude/<base>, codex/<base>, gemini/<base>, by the program each agent runs."""
    out = {}
    for letter, agent in agents.items():
        prefix = PREFIX.get(agent_permissions.provider(agent.get("cmd")) or "", letter.lower())
        out[letter] = f"{prefix}/{base}"
    return out


def new_project(path, agents, info=None):
    info = info or describe(path)
    top = info["top"] or str(Path(path))
    base = info["defaultBranch"] or "main"
    branches = default_branches(agents, base) if info["git"] else {}
    return {"id": project_id(top), "name": Path(top).name, "path": top, "remote": info["remote"], "pinned": False,
            "lastUsed": 0, "layout": "worktrees" if info["git"] else "shared", "baseBranch": base,
            "branches": branches, "allowedBranches": list(dict.fromkeys([base, *branches.values()])), "folders": {},
            "editRoots": {}}


def recent(bus_dir):
    """Projects, pinned first then most recently used, with a found flag for each folder."""
    data = load(bus_dir)
    items = sorted(data["projects"], key=lambda p: (not p.get("pinned"), -float(p.get("lastUsed") or 0)))
    return {"active": data.get("active"),
            "projects": [{**p, "found": Path(p["path"]).is_dir(), "active": p["id"] == data.get("active")} for p in items]}


def add(bus_dir, path, agents):
    """Remember a folder (its repository's top folder if it is inside one). Returns the project."""
    info = describe(path)
    if not info["exists"]: raise ValueError("That folder doesn't exist.")
    data = load(bus_dir)
    pid = project_id(info["top"] or path)
    project = _find(data, pid)
    if project is None:
        project = new_project(path, agents, info)
        data["projects"].append(project)
    else:
        project["remote"] = info["remote"] or project.get("remote", "")
    project["lastUsed"] = time.time()
    data["projects"] = sorted(data["projects"], key=lambda p: (not p.get("pinned"), -float(p.get("lastUsed") or 0)))[:RECENT_LIMIT]
    save(bus_dir, data)
    return project


def forget(bus_dir, pid):
    """Take a project off the list. Files and worktrees stay where they are."""
    data = load(bus_dir)
    data["projects"] = [p for p in data["projects"] if p.get("id") != pid]
    if data.get("active") == pid: data["active"] = None
    save(bus_dir, data)


def update(bus_dir, pid, changes):
    """Change a project's settings: pinned, layout, branches, allowedBranches, folders."""
    data = load(bus_dir)
    project = _find(data, pid)
    if project is None: raise ValueError("No such project.")
    for key in ("pinned", "layout", "branches", "allowedBranches", "folders", "editRoots"):
        if key in changes: project[key] = changes[key]
    problems = settings_problems(project)
    if problems: raise ValueError("; ".join(problems))
    save(bus_dir, data)
    return project


_BRANCH = re.compile(r"^(?!/)(?!.*(\.\.|//|@\{|\.lock$|/$))[A-Za-z0-9._/-]+$")


def settings_problems(project):
    out = []
    if project.get("layout") not in ("worktrees", "shared"): out.append("layout must be worktrees or shared")
    allowed = project.get("allowedBranches") or []
    if not isinstance(allowed, list) or not all(isinstance(b, str) and _BRANCH.match(b) for b in allowed):
        out.append("allowed branches must be valid Git branch names")
    for letter, branch in (project.get("branches") or {}).items():
        if branch and branch not in allowed: out.append(f"{letter}: branch {branch} is not in this project's allowed list")
    for letter, folder in (project.get("folders") or {}).items():
        if folder and not os.path.isabs(folder): out.append(f"{letter}: custom folder must be a full path")
    for letter, roots in (project.get("editRoots") or {}).items():
        if not isinstance(roots, list) or not all(isinstance(r, str) and os.path.isabs(r) for r in roots):
            out.append(f"{letter}: extra edit folders must be full paths")
    return out


# ---------- placing agents ----------
def plan(project, agents, names):
    """Where each enabled agent will work: {letter: {cwd, branch, action, note}}. Changes nothing."""
    repo, out = project["path"], {}
    trees = worktrees(repo) if project.get("layout") == "worktrees" else []
    for letter, agent in agents.items():
        if not agent.get("enabled", True): continue
        custom = (project.get("folders") or {}).get(letter)
        branch = (project.get("branches") or {}).get(letter, "")
        if custom:
            out[letter] = {"cwd": custom, "branch": "", "action": "custom", "note": "your own folder"}
        elif project.get("layout") != "worktrees":
            out[letter] = {"cwd": repo, "branch": "", "action": "shared", "note": "main checkout"}
        else:
            if not branch:
                out[letter] = {"cwd": "", "branch": "", "action": "error", "note": "choose a branch for this agent"}; continue
            existing = next((t for t in trees if t["branch"] == branch), None)
            if existing:
                out[letter] = {"cwd": existing["path"], "branch": branch, "action": "reuse", "note": "existing worktree"}
            else:
                folder = str(Path(repo).parent / f"{Path(repo).name}-{names.get(letter, letter)}")
                out[letter] = {"cwd": folder, "branch": branch, "action": "create", "note": "new worktree"}
    return out


def make_worktree(project, folder, branch):
    """Create one agent's worktree. Only branches on the project's allowed list are ever created."""
    repo = project["path"]
    if branch not in (project.get("allowedBranches") or []):
        return f"{branch} is not on this project's allowed branch list"
    if Path(folder).exists() and any(Path(folder).iterdir()):
        return f"{folder} already exists and isn't a worktree on {branch}; pick a custom folder or remove it"
    if _git(repo, "rev-parse", "--verify", "-q", f"refs/heads/{branch}")[0]:
        ok, err = _git(repo, "worktree", "add", folder, branch)
    else:
        start = next((r for r in (f"origin/{branch}", f"origin/{project.get('baseBranch')}", project.get("baseBranch"), "HEAD")
                      if r and _git(repo, "rev-parse", "--verify", "-q", r)[0]), "HEAD")
        args = ["worktree", "add", "-b", branch, folder, start]
        if start.startswith("origin/") and start == f"origin/{branch}": args = ["worktree", "add", "--track", "-b", branch, folder, start]
        ok, err = _git(repo, *args)
    return None if ok else (err.splitlines() or ["git worktree add failed"])[-1]


def activate(bus_dir, pid, busy=lambda letter: False, lock=None):
    """Point every enabled agent at the project and make it the active one. {ok, message, placed, problems}.
    busy(letter) says whether an agent is live or reserved; lock(letter) is its session lock (the one a run takes to
    reserve itself). Worktrees are made first; then, holding every agent's lock, Latch checks that nobody is working
    and rewrites agents.json, so no run can start between the check and the write."""
    data = load(bus_dir)
    project = _find(data, pid)
    if project is None: return {"ok": False, "message": "No such project.", "problems": []}
    if not Path(project["path"]).is_dir(): return {"ok": False, "message": f"Folder not found: {project['path']}", "problems": []}
    problems = settings_problems(project)
    if problems: return {"ok": False, "message": "Fix the project settings first.", "problems": problems}
    agents = agent_setup.read_config(bus_dir)["config"].get("agents", {})
    refused = _busy_result(bus_dir, agents, busy)
    if refused: return refused
    placed = plan(project, agents, party_names.load(bus_dir))
    problems = [f"{x}: {p['note']}" for x, p in placed.items() if p["action"] == "error"]
    for letter, p in placed.items():
        if p["action"] == "create" and not problems:
            bad = make_worktree(project, p["cwd"], p["branch"])
            if bad: problems.append(f"{letter}: {bad}")
        elif p["action"] == "custom" and not Path(p["cwd"]).is_dir():
            problems.append(f"{letter}: folder not found: {p['cwd']}")
    if problems: return {"ok": False, "message": "The project was not switched.", "problems": problems, "placed": placed}
    with contextlib.ExitStack() as held:
        for letter in sorted(agents):
            if lock: held.enter_context(lock(letter))
        result = _write(bus_dir, project, placed, busy)
    if not result["ok"]: return result
    data = load(bus_dir)   # reread: worktree creation may have taken a while
    project = _find(data, pid) or project
    project["lastUsed"] = time.time()
    data["active"] = pid
    data.setdefault("legacy", pid)
    save(bus_dir, data)
    return {"ok": True, "message": f"Agents now work in {project['name']}.", "placed": placed, "problems": []}


def _busy_result(bus_dir, agents, busy):
    working = [letter for letter in agents if busy(letter)]
    if not working: return None
    names = party_names.load(bus_dir)
    who = ", ".join(names.get(x, x) for x in working)
    return {"ok": False, "busy": working, "problems": [], "retry": True,
            "message": f"{who} {'is' if len(working) == 1 else 'are'} still working. Try again once every agent is idle."}


def _write(bus_dir, project, placed, busy):
    state = agent_setup.read_config(bus_dir)
    config = state["config"]
    agents = config.get("agents", {})
    refused = _busy_result(bus_dir, agents, busy)   # again, now that nobody can reserve
    if refused: return refused
    for letter, p in placed.items():
        if letter not in agents: continue
        agents[letter]["cwd"] = p["cwd"]
        if p["branch"]: agents[letter]["branch"] = p["branch"]
        else: agents[letter].pop("branch", None)
        roots = (project.get("editRoots") or {}).get(letter, [])   # extra edit folders belong to a project too
        if roots: agents[letter]["edit_roots"] = roots
        else: agents[letter].pop("edit_roots", None)
    # Messages posted before any project existed belong to the first one activated: the repository in use then.
    legacy = (config.get("project") or {}).get("legacy_id") or load(bus_dir).get("legacy") or project["id"]
    config["project"] = {"id": project["id"], "name": project["name"], "path": project["path"],
                         "remote": project.get("remote", ""), "allowed_branches": project.get("allowedBranches", []),
                         "legacy_id": legacy}
    result = agent_setup.save_config(bus_dir, config, True, state["sha256"])
    if not result["ok"]:
        return {"ok": False, "message": "agents.json was not saved.", "problems": result["problems"], "placed": placed}
    return {"ok": True}
