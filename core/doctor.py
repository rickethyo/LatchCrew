#!/usr/bin/env python3
"""LatchCrew health checks: `bus.py doctor`, /doctor, and dispatch.py before it starts an agent. Changes nothing."""
import json, os, re, shutil, subprocess, sys, time, threading
from datetime import datetime, timezone
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bus, align

CFG = os.path.join(bus.ROOT, "agents.json")

def load_config(path=CFG):
    """(config, None) or (None, what's wrong)."""
    try:
        with open(path, encoding="utf-8-sig") as f: cfg = json.load(f)
    except (OSError, ValueError) as e: return None, str(e)
    num = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0
    if not isinstance(cfg, dict) or not isinstance(cfg.get("agents"), dict) or not cfg["agents"]: return None, 'no "agents" section'
    for k in ("poll_seconds", "debounce_seconds", "live_minutes", "align_minutes", "retry_seconds", "approval_hours", "owner_reply_wait_seconds"):
        if k in cfg and not num(cfg[k]): return None, f"{k} must be a number"
    if cfg.get("approval_hours", 24) <= 0: return None, "approval_hours must be positive"
    wait = cfg.get("owner_reply_wait_seconds", 180)
    if not 0 < wait <= 1800: return None, "owner_reply_wait_seconds must be positive and at most 1800"
    for x, a in cfg["agents"].items():
        if x not in bus.AGENTS: return None, f"unknown agent {x!r}"
        if not isinstance(a, dict): return None, f"agent {x}: not a section"
        roots = a.get("edit_roots", [])
        if not isinstance(roots, list) or not all(isinstance(p, str) and os.path.isabs(p) and os.path.isdir(p) for p in roots):
            return None, f"agent {x}: edit_roots must be existing absolute directories"
        c = a.get("cmd")
        if not isinstance(c, list) or not c or not all(isinstance(s, str) for s in c): return None, f"agent {x}: cmd must be a list of strings"
        for k in ("cwd", "branch"):
            if a.get(k) is not None and not isinstance(a[k], str): return None, f"agent {x}: {k} must be a string"
        for k in ("max_runs_per_hour", "timeout_minutes"):
            if k in a and not num(a[k]): return None, f"agent {x}: {k} must be a number"
    return cfg, None

def command_problem(acfg):
    c = acfg["cmd"][0]
    return None if shutil.which(c) or os.path.isfile(c) else f"command not found: {c}"

def launch_problems(acfg):
    """What makes it unsafe to start this agent now: command, checkout or branch. Uncommitted files are fine."""
    out, cwd = [command_problem(acfg)], acfg.get("cwd")
    if cwd:
        link = align.link_problem(cwd) if acfg.get("branch") else (None if os.path.isdir(cwd) else f"folder missing: {cwd}")
        bad = link or (align.branch_problem(cwd, acfg.get("branch")) if acfg.get("branch") else None)
        if bad: out.append(f"checkout {cwd}: {bad}")
    return [p for p in out if p]

def run_version(acfg):
    """Does the command actually start? A .cmd wrapper exists even when the program behind it doesn't."""
    exe = shutil.which(acfg["cmd"][0]) or acfg["cmd"][0]
    try:
        p = subprocess.run([exe, "--version"], capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=30, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as e: return str(e)
    return None if p.returncode == 0 else ((p.stdout + p.stderr).strip().splitlines() or [f"exit {p.returncode}"])[0]

TOOL_TRAILER = {"A": r"claude|anthropic", "S": r"codex|openai|chatgpt", "G": r"gemini|google|antigravity"}

def foreign_commits(agents):
    """Commits on an agent's branch (not yet in master) whose Co-Authored-By trailer names another agent's tool."""
    out = []
    for x, a in agents.items():
        cwd = a.get("cwd")
        if not cwd or align.link_problem(cwd): continue
        ok, log = align.git(cwd, "log", "--format=%h%x1f%B%x1e", f"{align.base_ref(cwd)}..HEAD")
        if not ok: continue
        for rec in log.split("\x1e"):
            sha, _, body = rec.strip().partition("\x1f")
            for tr in re.findall(r"(?im)^co-authored-by:\s*(.+)$", body):
                who = next((y for y, pat in TOOL_TRAILER.items() if re.search(pat, tr, re.I)), None)
                if who and who != x:
                    out.append(f"{a.get('branch') or bus.NAMES[x]} has commit {sha} by {bus.NAMES[who]}'s tool ({tr.strip()[:40]}): "
                               f"agents mustn't commit in another agent's folder")
    return out

def allowed_branches(cfg):
    """The written branch policy: the active project's allowed list, else agents.json "branches". Empty = no policy."""
    p = bus.active_project() or {}
    return list(p.get("allowed_branches") or cfg.get("branches") or [])

def branch_policy_problem(cfg, acfg):
    """An agent set up on a branch the written policy doesn't list. Exact names only: exceptions are the owner's call."""
    want, allowed = acfg.get("branch"), allowed_branches(cfg)
    if not want or not allowed or want in allowed: return None
    return (f"its branch {want} isn't on the authorized list ({', '.join(allowed)}); "
            f"ask {bus.OWNER} to add it or pick a listed branch")

GH_SCOPES = ("repo", "read:org")   # pull requests, and reading the org's teams/repos the way gh pr does

_PR_CACHE = {}
_PR_LOCK = threading.Lock()
_GITHUB_REMOTE = re.compile(r"(?:https://github\.com/|git@github\.com:)([\w.-]+/[\w.-]+?)(?:\.git)?/?", re.I)
_PR_MENTION = re.compile(r"\bPRs?\s*((?:#?\s*[1-9]\d{0,9}\b)(?:\s*(?:,|and|&)\s*#?\s*[1-9]\d{0,9}\b)*)", re.I)


def merged_ask_checks(messages=None, project=None, run=subprocess.run, clock=time.monotonic):
    """Read-only reconciliation hints, never proof that a decision or release is complete.

    One bounded GitHub query per five minutes for the active project's open asks.
    Failures expire too, so an offline console cannot hammer GitHub on every poll.
    """
    project = bus.active_project() if project is None else project
    if not project or not isinstance(remote := project.get("remote"), str): return []
    if not (match := _GITHUB_REMOTE.fullmatch(remote)): return []
    path = project.get("path")
    if not isinstance(path, str) or not os.path.isdir(path): return []
    repo = match[1].lower()
    messages = bus.load() if messages is None else messages
    asks = [m for m in bus.open_asks(messages) if bus.project_of(m) == project.get("id")]
    refs = {}
    by_id = {m.id: m for m in messages}
    for ask in asks:
        # A direct work handoff may carry the structured PR; do not inherit arbitrary thread prose.
        numbers = {int(n) for mention in _PR_MENTION.findall(ask.first) for n in re.findall(r"\d+", mention)}
        for source in (ask, by_id.get(ask.fields.get("work"))):
            if source and bus.project_of(source) != project.get("id"): continue
            value = source.fields.get("pr", "") if source else ""
            if re.fullmatch(r"[1-9]\d{0,9}", str(value)): numbers.add(int(value))
        if numbers: refs[ask.id] = numbers
    numbers = sorted({n for values in refs.values() for n in values})[:40]
    if not numbers: return []
    key = (path, repo, tuple(numbers))
    with _PR_LOCK:
        now = clock()
        cached = _PR_CACHE.get(key)
        if cached and cached[0] > now:
            states, error = cached[1:]
        else:
            owner, name = repo.split("/")
            query = 'query($owner:String!,$name:String!){repository(owner:$owner,name:$name){' + ''.join(
                f'p{n}:pullRequest(number:{n}){{state}}' for n in numbers) + '}}'
            states, error = {}, ""
            try:
                result = run(["gh", "api", "graphql", "--hostname", "github.com", "-f", "query=" + query,
                              "-f", "owner=" + owner, "-f", "name=" + name], cwd=path,
                             capture_output=True, text=True, encoding="utf-8", errors="replace",
                             timeout=15, stdin=subprocess.DEVNULL,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                             env=dict(os.environ, GH_PROMPT_DISABLED="1", GIT_TERMINAL_PROMPT="0"))
                data = json.loads(result.stdout) if result.returncode == 0 else {}
                rows = (data.get("data") or {}).get("repository")
                if data.get("errors") or not isinstance(rows, dict): raise ValueError("unavailable")
                states = {n: row["state"] for n in numbers if isinstance(row := rows.get(f"p{n}"), dict)
                          and row.get("state") in ("OPEN", "MERGED", "CLOSED")}
            except (OSError, ValueError, TypeError, AttributeError, subprocess.TimeoutExpired):
                error = "GitHub PR check unavailable; open asks kept unchanged (check gh sign-in or network)"
            _PR_CACHE.clear()   # bounded, and project switches never reuse another project's evidence
            _PR_CACHE[key] = (clock() + 300, states, error)
    if error: return [("warn", error)]
    out = []
    for mid, wanted in refs.items():
        terminal = [f"PR #{n} {states[n].lower()}" for n in sorted(wanted) if states.get(n) in ("MERGED", "CLOSED")]
        if terminal:
            out.append(("warn", f"{mid}: {', '.join(terminal)} in {repo}; review this open ask and close it if satisfied. "
                        "PR status does not verify its decision, tests or release."))
    return out

def github_cli_problem(cfg):
    """(level, text) about the GitHub CLI agents use for pull requests, or None when it's fine or not used.
    A connector set up in Setup replaces gh, so gh isn't checked then."""
    github = (cfg or {}).get("github")
    if isinstance(github, dict) and github.get("method") == "connector": return None
    import dispatch
    dispatch.refresh_path()   # an install since LatchCrew started counts
    if not shutil.which("gh"):
        return "warn", "GitHub CLI (gh) not found: agents can't open pull requests. Install it in Setup, then gh auth login"
    try:
        p = subprocess.run(["gh", "auth", "status", "--hostname", "github.com"], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=20, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as e: return "warn", f"gh auth status did not run: {e}"
    text = p.stdout + p.stderr
    if p.returncode != 0:
        return "warn", "GitHub CLI isn't signed in (or its sign-in expired): run gh auth login in a new terminal"
    scopes = re.search(r"Token scopes:\s*(.*)", text)
    if scopes:   # fine-grained tokens list no scopes; only classic ones can be checked
        have = set(re.findall(r"[\w:-]+", scopes.group(1)))
        missing = [x for x in GH_SCOPES if x not in have]
        if missing:
            return "warn", (f"GitHub CLI token lacks {', '.join(missing)}: run gh auth refresh -s {','.join(missing)}")
    who = re.search(r"account\s+(\S+)", text)
    return "ok", "GitHub CLI signed in" + (f" as {who.group(1)}" if who else "")

def run():
    """(lines, healthy). Lines start with ok, warn or FAIL; only FAIL makes it unhealthy."""
    import dispatch, limits
    out = []
    add = lambda level, text: out.append(f"{level:4} {text}")
    for problem in message_problems(): add("FAIL", problem)
    cfg, err = load_config()
    if err: add("FAIL", f"agents.json: {err}")
    else: add("ok", "agents.json is valid")
    # Only agents set up and turned on: one removed in Setup or Settings (enabled false) keeps its settings, but its
    # command, checkout, branch and any old usage-limit pause are no longer anything the owner has to fix.
    agents = {x: a for x, a in (cfg or {"agents": {}})["agents"].items() if a.get("enabled", True) is not False}
    for x, a in agents.items():
        name, cwd = bus.NAMES[x], a.get("cwd")
        probs = launch_problems(a)
        if not command_problem(a):
            v = run_version(a)
            if v: probs.append(f"its command doesn't run: {v}")
        for p in probs: add("FAIL", f"{name}: {p}")
        if not probs:
            n = len(align.git(cwd, "--no-optional-locks", "status", "--porcelain")[1].splitlines()) if cwd else 0
            add("warn" if n else "ok", f"{name}: command, checkout and branch good" + (f"; {n} uncommitted item(s)" if n else ""))
        bad_branch = branch_policy_problem(cfg or {}, a)
        if bad_branch: add("warn", f"{name}: {bad_branch}")
        p = bus.pause_of(x)
        if p: add("warn", f"{name}: " + (f"usage limit until {limits.local(p.get('until'))}" if p.get("kind") == "limit"
                                         else f"signed out; /resume {name.lower()} after signing in"))
    if agents:
        gh = github_cli_problem(cfg)
        if gh: add(*gh)
    if dispatch.lock_pid(): add("ok", "dispatcher running")
    else: add("FAIL", "dispatcher not running: press Dispatcher OFF at the top to start it")
    if os.path.exists(os.path.join(bus.D["state"], "dispatch.paused")): add("warn", "dispatcher is paused (state/dispatch.paused)")
    warn = bus.rd(dispatch.WARN).strip()
    if warn and not err: add("FAIL", warn)
    for line in lock_problems(): add("warn", line)
    now = datetime.now(timezone.utc)
    stale = [c for c in bus.claim_list() if now - c.since > bus.STALE]
    for c in stale: add("warn", f"stale claim {c.slug} ({c.owner}, {int((now - c.since).total_seconds() // 3600)} h old)")
    if not stale: add("ok", "no stale claims")
    for line in foreign_commits(agents): add("warn", line)
    home = next((a["cwd"] for a in agents.values() if a.get("cwd") and not align.link_problem(a["cwd"])), None)
    if home:
        extra = align.extra_branches(cfg, home)
        if extra: add("warn", "branches not on the authorized list: " + ", ".join(extra))
        else: add("ok", "no unauthorized branches")
    for level, text in live_install_checks(agents): add(level, text)
    for level, text in merged_ask_checks(): add(level, text)
    return out, not any(l.startswith("FAIL") for l in out)


def live_install_checks(agents):
    """Warn if an agent cwd points at the live bus folder, or if shipped live-install files drifted from the manifest."""
    import hashlib
    out = []
    bus_norm = os.path.normcase(os.path.realpath(bus.ROOT))
    for x, a in (agents or {}).items():
        cwd = a.get("cwd")
        if cwd and os.path.normcase(os.path.realpath(cwd)) == bus_norm:
            out.append(("warn", f"{bus.NAMES[x]}: working folder points at the live LatchCrew bus folder; use a project folder instead"))
    prefs_file = os.path.join(bus.D["state"], "local-mods", "prefs.json")
    guard = True
    try:
        pdata = json.loads(bus.rd(prefs_file))
        if isinstance(pdata, dict) and isinstance(pdata.get("guard_live_install"), bool):
            guard = pdata["guard_live_install"]
    except (ValueError, TypeError):
        pass
    mpath = os.path.join(bus.D["state"], "install-manifest.json")
    if not guard or not os.path.isfile(mpath):
        return out
    try:
        manifest = json.loads(bus.rd(mpath))
    except (ValueError, TypeError):
        return out
    bus_files = manifest.get("bus_files") if isinstance(manifest, dict) else None
    if not isinstance(bus_files, dict) or not bus_files:
        return out
    drifted = []
    for name, meta in sorted(bus_files.items()):
        if not isinstance(meta, dict) or meta.get("user_editable") or not isinstance(meta.get("sha256"), str):
            continue
        target = os.path.join(bus.ROOT, name)
        if not os.path.isfile(target):
            drifted.append(name)
            continue
        try:
            with open(target, "rb") as fh:
                actual = hashlib.sha256(fh.read()).hexdigest()
        except OSError:
            continue
        if actual != meta["sha256"]:
            drifted.append(name)
    if drifted:
        shown = ", ".join(drifted[:4]) + ("…" if len(drifted) > 4 else "")
        out.append(("warn", f"live install has {len(drifted)} local modification(s) ({shown}); edits stay local-only and updates may overwrite them (Settings > Local Mods)"))
    else:
        out.append(("ok", "live bus core files match the installed release manifest"))
    return out


def lock_problems(older=120):
    """Lock files in state/ that are older than any normal use: left by a crash, or held by a stuck program."""
    import dispatch
    out = []
    folder = bus.D["state"]
    for name in sorted(os.listdir(folder)) if os.path.isdir(folder) else ():
        if not name.endswith(".lock") or name == "dispatch.lock": continue   # the dispatcher holds its own while it runs
        path = os.path.join(folder, name)
        try: age = time.time() - os.path.getmtime(path)
        except OSError: continue   # released just now
        if age <= older: continue
        old = f"{int(age // 60)} min old"
        if name == "agent-setup.lock":
            out.append(f"state/{name} is {old}: if no setup window is saving, delete it so agent settings can be saved")
            continue
        pid = bus.lock_owner(path)
        if pid is not None and dispatch.alive(pid):
            out.append(f"state/{name} has been held for {int(age // 60)} min by process {pid}; posting may wait for it")
        else: out.append(f"state/{name} was left behind ({old}); LatchCrew clears it the next time it is needed")
    return out


def message_problems():
    """Cooperative provenance check, not a security boundary against filesystem writers."""
    problems = []
    if not os.path.isdir(bus.D["msgs"]): return problems
    bus.refresh_names()
    owners = bus.party_names.prefix_owners(bus.ROOT, bus.D["msgs"])
    aliases = bus.party_names.aliases(bus.ROOT, bus.NAMES)
    for name in os.listdir(bus.D["msgs"]):
        if not name.endswith(".md"): continue
        lines = bus.rd(os.path.join(bus.D["msgs"], name)).splitlines()
        m = bus.HEADER.match(lines[0]) if lines else None
        if not m: problems.append(f"message {name}: bad header"); continue
        mid, sender = m.group(1), m.group(2).strip()
        expected = owners.get(name[:1])
        if mid != name[:-3] or expected is None or aliases.get(sender.casefold()) != expected:
            problems.append(f"message {name}: header sender/id mismatch ({sender}, {mid}); possible forgery")
    return problems
