#!/usr/bin/env python3
"""Keep each agent's worktree level with the remote's default branch. Plain git, no model calls.
Only ever fast-forwards a clean, idle worktree that has no commits of its own: never resets, stashes, rebases,
switches, forces or deletes. Run by dispatch.py, by `bus.py align`, and after /sync."""
import json, os, re, subprocess, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bus

CFG = os.path.join(bus.ROOT, "agents.json")
STATE = os.path.join(bus.D["state"], "align.json")

def run(cmd, cwd):
    try:
        p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=90,
                           stdin=subprocess.DEVNULL, env=dict(os.environ, GIT_TERMINAL_PROMPT="0"))
        return p.returncode == 0, (p.stdout if p.returncode == 0 else p.stderr or p.stdout).strip()
    except (OSError, subprocess.TimeoutExpired) as e: return False, str(e)
def git(cwd, *a): return run(["git", *a], cwd)

def log(msg):
    line = f"{bus.now()} {msg}"
    print(line, flush=True)
    os.makedirs(bus.D["state"], exist_ok=True)
    with open(os.path.join(bus.D["state"], "dispatch.log"), "a", encoding="utf-8") as f: f.write(line + "\n")

def headless_running():
    """Letters whose headless run is in progress, according to the dispatcher's log."""
    import dispatch
    pids = {}
    for l in bus.rd(os.path.join(bus.D["state"], "dispatch.log")).splitlines():
        for x, name in bus.NAMES.items():
            m = re.match(rf"started {name} \(pid (\d+)\)", l[21:])
            if m: pids[x] = int(m.group(1))
            elif l[21:].startswith(f"{name} exited"): pids.pop(x, None)
    return {x for x, pid in pids.items() if dispatch.alive(pid)}

def same(a, b): return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))

def link_problem(cwd):
    """Why this folder isn't a sound checkout (missing, or its .git belongs to another worktree), or None."""
    if not os.path.isdir(cwd): return f"folder missing: {cwd}"
    ok, gd = git(cwd, "rev-parse", "--absolute-git-dir")
    if not ok: return gd.splitlines()[-1] if gd else "not a git folder"
    back = bus.rd(os.path.join(gd, "gitdir")).strip()
    if back and not same(os.path.dirname(back), cwd):   # e.g. a folder copied from another worktree
        return f"its .git points at the worktree of {os.path.dirname(back)}"
    ok, top = git(cwd, "rev-parse", "--show-toplevel")
    return None if ok and same(top, cwd) else f"not the top of its own checkout (git says {top})"

def branch_problem(cwd, want):
    ok, branch = git(cwd, "symbolic-ref", "--short", "-q", "HEAD")
    if not ok: return "no branch checked out (detached, or a rebase is in progress)"
    return f"on {branch}, should be {want}" if want and branch != want else None

def base_ref(cwd):
    """The remote's default branch: whatever origin/HEAD names, else origin/main or the remote's default branch."""
    ok, head = git(cwd, "symbolic-ref", "--short", "-q", "refs/remotes/origin/HEAD")
    if ok and head: return head
    for ref in ("origin/main", "the remote's default branch"):
        if git(cwd, "rev-parse", "--verify", "-q", ref)[0]: return ref
    return "origin/main"

def check(acfg):
    """Align one worktree. Returns (result text, None or the commits-of-its-own state)."""
    cwd, want = acfg["cwd"], acfg.get("branch")
    bad = link_problem(cwd)
    if bad: return f"BROKEN: {bad}", None
    bad = branch_problem(cwd, want)
    if bad: return f"{'WRONG BRANCH' if bad.startswith('on ') else 'SKIPPED'}: {bad}", None
    branch = git(cwd, "symbolic-ref", "--short", "-q", "HEAD")[1]
    ok, st = git(cwd, "--no-optional-locks", "status", "--porcelain")
    if not ok: return f"FAILED: {st}", None
    if st: return f"SKIPPED: {branch} has {len(st.splitlines())} uncommitted item(s)", None
    base = base_ref(cwd)
    ok, sha = git(cwd, "rev-parse", base)
    ok2, counts = git(cwd, "rev-list", "--left-right", "--count", f"HEAD...{base}")
    ok3, head = git(cwd, "rev-parse", "HEAD")
    if not (ok and ok2 and ok3): return f"FAILED: cannot compare with {base}", None
    ahead, behind = map(int, counts.split())
    if ahead: return f"AHEAD: {branch} is {ahead} ahead, {behind} behind the main branch", (branch, head, ahead, behind)
    if not behind: return f"LEVEL: {branch} is at {sha[:8]}", None
    ok, out = git(cwd, "-c", "merge.autoStash=false", "merge", "--ff-only", "--quiet", sha)
    if not ok: return f"FAILED: {branch} fast-forward refused: {out[:200]}", None
    return f"UPDATED: {branch} moved {behind} commit(s) to {sha[:8]}", None

def has_open_pr(cwd, branch):
    ok, out = run(["gh", "pr", "list", "--head", branch, "--state", "open", "--json", "number"], cwd)
    return ok and out not in ("", "[]")

def handle_ask(x, acfg, own, rec):
    """One ASK per distinct state of an agent's unmerged commits; withdrawn once they're gone."""
    old = rec.get("ask")
    if own is None: return
    branch, head, ahead, behind = own
    key = f"{branch} {head} {'behind' if behind else 'current'}"
    if rec.get("key") == key: return
    if not behind and has_open_pr(acfg["cwd"], branch): return   # a current branch with its PR open needs nothing
    rec["ask"] = bus.post("D", x, "ask", f"your branch {branch} is {ahead} ahead / {behind} behind the main branch: "
        + ("merge the main branch into it (don't rebase pushed commits) and " if behind else "") + "open a PR if it has none.",
        "align", closes=old, force=True)
    rec["key"] = key

def extra_branches(cfg, cwd):
    allowed = set(cfg.get("branches") or [])
    if not allowed: return []
    ok, out = git(cwd, "for-each-ref", "--format=%(refname)", "refs/heads", "refs/remotes/origin")
    names = []
    for r in out.splitlines() if ok else []:
        n = re.sub(r"^refs/(heads|remotes/origin)/", "", r)
        if n != "HEAD" and n not in allowed: names.append(("origin/" if r.startswith("refs/remotes/") else "") + n)
    return names

def align(letters=None, busy=(), notify=True, cfg=None):
    """Align the given agents (default all) except busy ones. Returns {letter: result}."""
    cfg = cfg or json.loads(bus.rd(CFG).lstrip("\ufeff"))
    try: state = json.loads(bus.rd(STATE) or "{}")
    except ValueError: state = {}
    todo = [(x, a) for x, a in cfg["agents"].items() if a.get("cwd") and a.get("branch") and (not letters or x in letters)]
    results, fetched = {}, {}
    for x, acfg in todo:
        rec = state.setdefault(x, {})
        if x in busy: results[x] = "SKIPPED: agent is working"; continue
        common = git(acfg["cwd"], "rev-parse", "--path-format=absolute", "--git-common-dir")[1] if os.path.isdir(acfg["cwd"]) else ""
        if common not in fetched: fetched[common] = git(acfg["cwd"], "fetch", "--quiet", "--prune", "origin") if common else (True, "")
        ok, err = fetched[common]
        if ok: res, own = check(acfg)
        else: res, own = f"FAILED: fetch: {(err.splitlines() or ['?'])[-1]}", None
        results[x] = res
        if notify: handle_ask(x, acfg, own, rec)
        if notify and rec.get("ask") and res.startswith(("LEVEL", "UPDATED")):
            bus.post("D", x, "fyi", "branch is level with the main branch again", "align", closes=rec["ask"], force=True)
            rec.pop("ask"); rec.pop("key", None)
        if rec.get("last") != res:
            log(f"align {bus.NAMES[x]}: {res}"); rec["last"] = res
            bus.wr(os.path.join(bus.D["state"], f"{x}.align"), f"{bus.now()} | {res}\n")
    if notify and todo:
        extra = extra_branches(cfg, todo[0][1]["cwd"])
        told = state.get("extra", [])
        new = [b for b in extra if b not in told]
        if new:
            log("align: branches not on the authorized list: " + ", ".join(new))
            bus.post("D", "R", "fyi", "branches not on the authorized list (nothing deleted): " + ", ".join(new), "align", force=True)
        state["extra"] = extra
    bus.wr(STATE, json.dumps(state, indent=1))
    return results

def safe(**kw):
    """For the dispatcher: a git or bus problem must never stop it."""
    try: return align(**kw)
    except (Exception, SystemExit) as e: log(f"align error: {e!r}"); return {}

def main(letters=None):
    for x, r in align(letters, busy=headless_running()).items(): print(f"{bus.NAMES[x]:7} {r}")

if __name__ == "__main__":
    main([bus.L(a) for a in sys.argv[1:]] or None)
