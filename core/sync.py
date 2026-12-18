#!/usr/bin/env python3
"""Sync All Repos, built into LatchCrew: fetch every known git checkout and fast-forward the ones that are safe.

For each checkout it runs `git fetch --all --prune`, then `git pull --ff-only` on the CURRENT branch, but only when
the tree is clean, the branch has an upstream and it has not diverged. It never switches branches, merges, rebases,
resets, stashes or forces, and it does not change git configuration.

Which checkouts: every agent's working checkout (agents.json), every project folder (projects.json), and every
checkout found under the optional roots in sync.json next to this file:

    {"roots": ["C:\\\\Projects", "S:\\\\Shared"], "depth": 4, "protectedPaths": ["data/local-only"]}

A root that can't be reached (a server that is off) is reported and skipped. An update that would delete a file
under one of protectedPaths is left for a person.

Run it with /sync in the LatchCrew console or desktop app, or as `python sync.py` (`--post` also posts the summary)."""
import json, os, subprocess, sys, time

ROOT = os.path.dirname(os.path.abspath(__file__))
CONFIG = os.path.join(ROOT, "sync.json")
SKIP_DIRS = {"node_modules", "$RECYCLE.BIN", "System Volume Information", "build", "dist", ".pio", ".gradle", ".venv",
             "venv", "__pycache__"}
OK, UPDATED, SKIPPED, FAILED, NO_REMOTE = "OK", "UPDATED", "SKIPPED", "FAILED", "NO REMOTE"


def _load(path):
    try:
        with open(path, encoding="utf-8-sig") as f: data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError): return {}


def settings(root=ROOT):
    """(roots, depth, protected paths) from sync.json; missing or broken values fall back to defaults."""
    cfg = _load(os.path.join(root, "sync.json"))
    roots = [r for r in cfg.get("roots") or [] if isinstance(r, str) and r.strip()]
    try: depth = max(0, min(8, int(cfg.get("depth", 4))))
    except (TypeError, ValueError): depth = 4
    protected = [p for p in cfg.get("protectedPaths") or [] if isinstance(p, str) and p.strip()]
    return roots, depth, protected


def _is_checkout(folder):
    return os.path.exists(os.path.join(folder, ".git"))


def find_checkouts(folder, depth):
    """Checkouts at or below folder, at most depth levels down; a checkout's own subfolders aren't searched."""
    if _is_checkout(folder): return [folder]
    if depth <= 0: return []
    try: children = sorted(os.scandir(folder), key=lambda e: e.name.lower())
    except OSError: return []
    found = []
    for child in children:
        try:
            if not child.is_dir(follow_symlinks=False) or child.name in SKIP_DIRS: continue
        except OSError: continue
        found += find_checkouts(child.path, depth - 1)
    return found


def known_checkouts(root=ROOT):
    """Agent checkouts and project folders LatchCrew already knows about."""
    out = []
    for a in (_load(os.path.join(root, "agents.json")).get("agents") or {}).values():
        if isinstance(a, dict) and isinstance(a.get("cwd"), str): out.append(a["cwd"])
    for p in _load(os.path.join(root, "projects.json")).get("projects") or []:
        if isinstance(p, dict) and isinstance(p.get("path"), str): out.append(p["path"])
    return [c for c in out if c and _is_checkout(c)]


def targets(root=ROOT):
    """(checkouts, unreachable roots), each checkout once whatever its spelling."""
    roots, depth, _ = settings(root)
    found, missing = known_checkouts(root), []
    for r in roots:
        if not os.path.isdir(r): missing.append(r); continue
        found += find_checkouts(r, depth)
    seen, out = set(), []
    for c in found:
        key = os.path.normcase(os.path.realpath(c))
        if key not in seen: seen.add(key); out.append(c)
    return out, missing


def git(repo, *args, timeout=180):
    """(ok, stdout lines, last error line). Never waits at a hidden prompt for a user name or password."""
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    try:
        p = subprocess.run(["git", "-C", repo, "-c", "http.lowSpeedLimit=1000", "-c", "http.lowSpeedTime=60", *args],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
                           stdin=subprocess.DEVNULL, env=env,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired: return False, [], f"git {args[0]} timed out"
    except OSError as e: return False, [], f"git did not run: {e}"
    err = [l for l in p.stderr.splitlines() if l.strip()]
    first = next((l for l in err if l.startswith(("fatal:", "error:"))), err[-1] if err else "no message from git")
    return p.returncode == 0, [l for l in p.stdout.splitlines() if l.strip()], first


def _copied_worktree(repo):
    """Where a copied linked worktree's metadata really belongs, or None. Checked before git touches it."""
    dotgit = os.path.join(repo, ".git")
    if not os.path.isfile(dotgit): return None
    try:
        with open(dotgit, encoding="utf-8") as f: line = f.readline().strip()
    except OSError: return None
    if not line.startswith("gitdir:"): return None
    gitdir = line[7:].strip()
    if not os.path.isabs(gitdir): gitdir = os.path.join(repo, gitdir)
    back = os.path.join(gitdir, "gitdir")
    try:
        with open(back, encoding="utf-8") as f: registered = f.readline().strip()
    except OSError: return None
    if not os.path.isabs(registered): registered = os.path.join(gitdir, registered)
    same = os.path.normcase(os.path.abspath(registered)) == os.path.normcase(os.path.abspath(dotgit))
    return None if same else registered


def sync_checkout(repo, protected=()):
    """(status, branch, result) for one checkout."""
    owner = _copied_worktree(repo)
    if owner: return SKIPPED, "?", f"copied worktree; its metadata belongs to {owner} (repair before syncing)"
    ok, _, err = git(repo, "rev-parse", "--git-dir")
    if not ok:
        if "dubious ownership" in err: return SKIPPED, "?", "git does not trust this folder (not in safe.directory)"
        return FAILED, "?", err
    head_ok, head, _ = git(repo, "symbolic-ref", "--quiet", "--short", "HEAD")
    branch = head[0] if head_ok and head else "(detached)"
    ok, remotes, err = git(repo, "remote")
    if not ok: return FAILED, branch, err
    if not remotes: return NO_REMOTE, branch, "nothing to fetch or pull"
    ok, _, err = git(repo, "fetch", "--all", "--prune")
    if not ok: return FAILED, branch, f"fetch failed: {err}"
    if not head_ok: return SKIPPED, branch, "fetched; detached HEAD, nothing to pull"
    ok, up, _ = git(repo, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}")
    if not ok or not up: return SKIPPED, branch, "fetched; branch has no upstream (or it was deleted on the remote)"
    upstream = up[0]
    ok, counts, err = git(repo, "rev-list", "--left-right", "--count", "HEAD...@{upstream}")
    if not ok or not counts: return FAILED, branch, err
    ahead, behind = (int(n) for n in counts[0].split()[:2])
    ok, dirty, err = git(repo, "--no-optional-locks", "status", "--porcelain", "--untracked-files=normal")
    if not ok: return FAILED, branch, err
    note = f"; {len(dirty)} uncommitted item(s)" if dirty else ""
    if behind == 0:
        if ahead: return OK, branch, f"nothing to pull; {ahead} local commit(s) not pushed{note}"
        return OK, branch, f"up to date with {upstream}{note}"
    if ahead: return SKIPPED, branch, f"diverged from {upstream}: {ahead} ahead, {behind} behind{note}"
    if dirty: return SKIPPED, branch, f"{behind} behind, not pulled: {len(dirty)} uncommitted item(s)"
    if protected:
        ok, gone, err = git(repo, "diff", "--name-only", "--no-renames", "--diff-filter=D", "HEAD", "@{upstream}", "--",
                            *protected)
        if not ok: return FAILED, branch, err
        if gone: return SKIPPED, branch, f"{behind} behind, not pulled: the update would delete {len(gone)} protected file(s)"
    ok, _, err = git(repo, "pull", "--ff-only", "--no-rebase", "--no-autostash")
    if not ok: return FAILED, branch, f"pull failed: {err}"
    _, now, _ = git(repo, "rev-parse", "--short", "HEAD")
    return UPDATED, branch, f"pulled {behind} commit(s), now at {now[0] if now else '?'}"


def run(root=ROOT, progress=None):
    """Sync every target. Returns rows [(repo, status, branch, result)]; progress(row) is called as each finishes."""
    _, _, protected = settings(root)
    found, missing = targets(root)
    rows = [(r, SKIPPED, "-", "folder not reachable") for r in missing]
    for r in rows:
        if progress: progress(r)
    for repo in found:
        try: status, branch, result = sync_checkout(repo, protected)
        except Exception as e: status, branch, result = FAILED, "?", str(e)   # one bad checkout can't stop the rest
        rows.append((repo, status, branch, result))
        if progress: progress(rows[-1])
    return rows


def summary(rows):
    """One line: counts by status, in a fixed order."""
    counts = {s: sum(1 for r in rows if r[1] == s) for s in (UPDATED, OK, SKIPPED, FAILED, NO_REMOTE)}
    parts = [f"{n} {label}" for label, n in (("updated", counts[UPDATED]), ("up to date", counts[OK]),
                                             ("skipped", counts[SKIPPED]), ("failed", counts[FAILED]),
                                             ("without a remote", counts[NO_REMOTE])) if n]
    return f"Sync All Repos: {len(rows)} checkout(s); " + (", ".join(parts) or "nothing found")


def table(rows):
    return "\n".join(f"{status}: {repo} [{branch}] {result}" for repo, status, branch, result in rows)


def notable(rows, limit=12):
    """Rows worth a person's attention first (failed, skipped, updated), at most limit lines."""
    order = {FAILED: 0, SKIPPED: 1, UPDATED: 2}
    picked = sorted((r for r in rows if r[1] in order), key=lambda r: order[r[1]])
    lines = [f"{s}: {os.path.basename(os.path.normpath(repo)) or repo} [{b}] {res}" for repo, s, b, res in picked]
    if len(lines) > limit: lines = lines[:limit - 1] + [f"... {len(lines) - limit + 1} more in Logs/sync.log"]
    return "\n".join(lines)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    rows = run(progress=lambda r: print(f"{r[1]}: {r[0]} [{r[2]}] {r[3]}", flush=True))
    print("\n" + summary(rows))
    if "--post" in argv:
        sys.path.insert(0, ROOT)
        import bus
        bus.record_sync(rows)
    return 1 if any(r[1] == FAILED for r in rows) else 0


if __name__ == "__main__":
    sys.exit(main())
