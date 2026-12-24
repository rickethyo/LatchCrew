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
PREFIX = {"claude": "claude", "codex": "codex", "agy": "gemini", "copilot": "copilot", "grok": "grok"}   # branch prefix per agent program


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
    return os.path.normcase(os.path.realpath(str(a))).rstrip("\\/") == os.path.normcase(os.path.realpath(str(b))).rstrip("\\/")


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
    """The saved list, or an empty one when none was saved yet. ValueError if it can't be read: treating a damaged
    file as empty would let the next save replace every project in it."""
    try:
        data = json.loads(_path(bus_dir).read_text(encoding="utf-8-sig"))
        if isinstance(data, dict) and isinstance(data.get("projects"), list): return data
        why = "it isn't a project list"
    except FileNotFoundError: return {"version": 1, "active": None, "projects": []}
    except (OSError, ValueError) as error: why = str(error)
    raise ValueError(f"The project list ({FILE} in the data folder) can't be read, so nothing was changed. "
                     f"Repair it, or rename it to start a new list. Details: {why}")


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


def with_defaults(project, agents):
    """A copy of the project where every enabled agent has a branch. An agent added after the project (or one the
    list never named) gets <program>/<base>, and that branch joins the allowed list so switching creates it."""
    out = {**project, "branches": dict(project.get("branches") or {}), "allowedBranches": list(project.get("allowedBranches") or [])}
    if out.get("layout") != "worktrees": return out
    base = out.get("baseBranch") or "main"
    taken = {b for b in out["branches"].values() if b}
    for letter, agent in agents.items():
        if not agent.get("enabled", True) or out["branches"].get(letter): continue
        wanted = default_branches({letter: agent}, base)[letter]
        if wanted in taken: wanted = f"{letter.lower()}/{base}"
        out["branches"][letter] = wanted
        taken.add(wanted)
        if wanted not in out["allowedBranches"]: out["allowedBranches"].append(wanted)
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
    """Take a project off the list. Files and worktrees stay where they are. The active project stays: agents
    work in it, and their messages are scoped to it, until another is switched to."""
    data = load(bus_dir)
    if data.get("active") == pid: raise ValueError("Agents work in this project now. Switch to another one first.")
    data["projects"] = [p for p in data["projects"] if p.get("id") != pid]
    save(bus_dir, data)


def relocate(bus_dir, pid, path):
    """A project's folder moved: point the same entry (settings, id, scoped messages) at its new place."""
    info = describe(path)
    if not info["exists"]: raise ValueError("That folder doesn't exist.")
    data = load(bus_dir)
    project = _find(data, pid)
    if project is None: raise ValueError("No such project.")
    top = info["top"] or str(Path(path))
    if project.get("remote") and info["remote"] and project["remote"] != info["remote"]:
        raise ValueError(f"That folder is a different repository ({info['remote']}).")
    if bool(info["git"]) != (project.get("layout") == "worktrees" or bool(project.get("branches"))):
        if not info["git"]: raise ValueError("That folder isn't a Git repository, but this project was one.")
    other = next((p for p in data["projects"] if p is not project and _same(p["path"], top)), None)
    if other: raise ValueError(f"That folder is already on the list as {other['name']}.")
    project.update(path=top, name=Path(top).name, remote=info["remote"] or project.get("remote", ""))
    save(bus_dir, data)
    return project


def update(bus_dir, pid, changes):
    """Change a project's settings: pinned, layout, branches, allowedBranches, baseBranch (the PR base), folders."""
    data = load(bus_dir)
    project = _find(data, pid)
    if project is None: raise ValueError("No such project.")
    for key in ("pinned", "layout", "branches", "allowedBranches", "baseBranch", "folders", "editRoots"):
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
    base = project.get("baseBranch")
    if base not in (None, "") and not (isinstance(base, str) and _BRANCH.match(base)):
        out.append("the pull request base must be a valid Git branch name")
    if not isinstance(allowed, list) or not all(isinstance(b, str) and _BRANCH.match(b) for b in allowed):
        out.append("allowed branches must be valid Git branch names")
    for letter, branch in (project.get("branches") or {}).items():
        if branch and branch not in allowed: out.append(f"{letter}: branch {branch} is not in this project's allowed list")
    if project.get("layout") == "worktrees":
        chosen = [b for b in (project.get("branches") or {}).values() if b]
        for b in sorted({b for b in chosen if chosen.count(b) > 1}):
            out.append(f"two agents can't share branch {b}: Git allows a branch in only one worktree")
    for letter, folder in (project.get("folders") or {}).items():
        if folder and not os.path.isabs(folder): out.append(f"{letter}: custom folder must be a full path")
    for letter, roots in (project.get("editRoots") or {}).items():
        if not isinstance(roots, list) or not all(isinstance(r, str) and os.path.isabs(r) for r in roots):
            out.append(f"{letter}: extra edit folders must be full paths")
    return out


# ---------- placing agents ----------
def worktree_folder(repo, name, trees=None):
    """Name sibling worktrees from the primary checkout, including Include layouts."""
    if trees is None:
        trees = worktrees(repo)
    primary = Path(trees[0]["path"] if trees else repo)
    prefix = primary.parent.name if primary.name.casefold() == "include" else primary.name
    return str(primary.parent / f"{prefix}-{name}")


def plan(project, agents, names):
    """Where each enabled agent will work: {letter: {cwd, branch, action, note}}. Changes nothing."""
    project = with_defaults(project, agents)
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
                folder = worktree_folder(repo, names.get(letter, letter), trees)
                out[letter] = {"cwd": folder, "branch": branch, "action": "create", "note": "new worktree"}
    return out


def make_worktree(project, folder, branch):
    """Create one agent's worktree. Only branches on the project's allowed list are ever created."""
    repo = project["path"]
    if branch not in (project.get("allowedBranches") or []):
        return f"{branch} is not on this project's allowed branch list"
    if not _git(repo, "rev-parse", "--verify", "-q", "HEAD")[0]:
        return "the repository has no commits yet; make a first commit, or choose One shared folder"
    if Path(folder).exists() and any(Path(folder).iterdir()):
        return f"{folder} already exists and isn't a worktree on {branch}; pick a custom folder or remove it"
    if _git(repo, "rev-parse", "--verify", "-q", f"refs/heads/{branch}")[0]:
        ok, err = _git(repo, "worktree", "add", folder, branch)
    else:
        start = next((r for r in (f"origin/{branch}", f"origin/{project.get('baseBranch')}", project.get("baseBranch"), "HEAD")
                      if r and _git(repo, "rev-parse", "--verify", "-q", r)[0]), "HEAD")
        # Track origin/<branch> only. A new agent branch started from origin/main must not track main, or a plain
        # `git push` from the agent's folder would offer to push straight to main.
        track = "--track" if start == f"origin/{branch}" else "--no-track"
        args = ["worktree", "add", track, "-b", branch, folder, start]
        ok, err = _git(repo, *args)
    return None if ok else (err.splitlines() or ["git worktree add failed"])[-1]


def activate(bus_dir, pid, busy=lambda letter: None, lock=None):
    """Point every enabled agent at the project and make it the active one. {ok, message, placed, problems}.
    busy(letter) returns the reason an agent is unavailable; lock(letter) is its session lock (the one a run takes to
    reserve itself). Worktrees are made first; then, holding every agent's lock, Latch checks that nobody is working
    and rewrites agents.json, so no run can start between the check and the write."""
    data = load(bus_dir)
    project = _find(data, pid)
    if project is None: return {"ok": False, "message": "No such project.", "problems": []}
    if not Path(project["path"]).is_dir(): return {"ok": False, "message": f"Folder not found: {project['path']}", "problems": []}
    agents = agent_setup.read_config(bus_dir)["config"].get("agents", {})
    project = with_defaults(project, agents)   # saved below once the switch succeeds
    problems = settings_problems(project)
    if problems: return {"ok": False, "message": "Fix the project settings first.", "problems": problems}
    refused = _busy_result(bus_dir, agents, busy)
    if refused: return refused
    placed = plan(project, agents, party_names.load(bus_dir))
    problems = [f"{x}: {p['note']}" for x, p in placed.items() if p["action"] == "error"]
    # realpath: a junction or symlink to another agent's folder is the same folder
    folders = [os.path.normcase(os.path.realpath(p["cwd"])) for p in placed.values() if p["cwd"]]
    if project.get("layout") == "worktrees" and len(folders) != len(set(folders)):
        problems.append("two agents would share one folder; give each its own branch or custom folder")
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
    stored = _find(data, pid)
    if stored is not None:
        stored["branches"], stored["allowedBranches"] = project["branches"], project["allowedBranches"]
        project = stored
    project["lastUsed"] = time.time()
    data["active"] = pid
    save(bus_dir, data)
    return {"ok": True, "message": f"Agents now work in {project['name']}.", "placed": placed, "problems": []}


def _busy_result(bus_dir, agents, busy):
    blockers = {letter: reason for letter in agents if (reason := busy(letter))}
    if not blockers: return None
    names = party_names.load(bus_dir)
    sessions = [names.get(letter, letter) for letter, reason in blockers.items() if reason != "recent"]
    recent = [names.get(letter, letter) for letter, reason in blockers.items() if reason == "recent"]
    details = []
    if sessions:
        activity = "has an active session" if len(sessions) == 1 else "have active sessions"
        details.append(f"{', '.join(sessions)} {activity}.")
    if recent:
        details.append(f"{', '.join(recent)} recently used the bus.")
    details.append("Retry after sessions end and bus activity pauses." if sessions else "Retry after a short pause in bus activity.")
    return {"ok": False, "busy": list(blockers), "problems": [], "retry": True, "message": " ".join(details)}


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
        roots = project.get("editRoots") or {}
        if letter in roots:   # a project that names extra edit folders for an agent replaces them; else they stay
            if roots[letter]: agents[letter]["edit_roots"] = roots[letter]
            else: agents[letter].pop("edit_roots", None)
    config["project"] = {"id": project["id"], "name": project["name"], "path": project["path"],
                         "remote": project.get("remote", ""), "allowed_branches": project.get("allowedBranches", []),
                         "base_branch": project.get("baseBranch", "")}
    result = agent_setup.save_config(bus_dir, config, True, state["sha256"])
    if not result["ok"]:
        return {"ok": False, "message": "agents.json was not saved.", "problems": result["problems"], "placed": placed}
    return {"ok": True}
