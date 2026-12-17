#!/usr/bin/env python3
"""LatchCrew repo sync: `bus.py sync`, /sync in the console and the Sync button. Python 3 stdlib only.

Finds every Git checkout under the sync folders and the backup folders, fetches it, and fast-forwards the
current branch only when that is safe: the tree is clean, the branch has an upstream, it has not diverged,
and the update would not delete a protected path. It never switches branches, merges, rebases, resets,
stashes or forces, and it does not change Git configuration.

Backup folders hold independent clones of the same repositories, for example on a second drive or a server.
A backup folder that can't be reached (the server is off) is reported as offline, not as a failure. With
mirroring on, a repository in a sync folder that has no clone in its backup folder yet is cloned there.

Settings live in the bus folder's sync.json (runtime data, never in the repository). With no sync.json the
sync folders are the active project's folders and each agent's folder, with no backups. Every run writes a
receipt with each checkout's commit before and after to state/sync/, so any fast-forward can be traced."""
import json, os, subprocess, sys, threading, time
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.abspath(__file__))
CONFIG = os.path.join(ROOT, "sync.json")
STATE = os.path.join(ROOT, "state", "sync")
LEGACY_SCRIPTS = ("sync.cmd", "Sync.cmd")     # a bus folder's own script from before the built-in sync
SKIP_DIRS = {"node_modules", "$RECYCLE.BIN", "System Volume Information", "build", "dist", ".pio", ".gradle",
             ".venv", "venv", "__pycache__", ".idea"}
DEFAULTS = {"roots": [], "backups": [], "depth": 4, "protected_paths": [], "mirror_missing": False, "script": ""}
KEEP_RECEIPTS = 50
STATUSES = ("UPDATED", "MIRRORED", "OK", "NO REMOTE", "SKIPPED", "OFFLINE", "FAILED")

_lock = threading.Lock()
_running = threading.Event()


# ---------- settings ----------
def same(a, b): return norm(a) == norm(b)
def norm(p): return os.path.normcase(os.path.abspath(str(p))).rstrip("\\/")
def inside(child, parent): return norm(child) == norm(parent) or norm(child).startswith(norm(parent) + os.sep)


def load(path=CONFIG):
    """(settings, None) or (None, what's wrong). A missing file gives the defaults."""
    try:
        with open(path, encoding="utf-8-sig") as f: raw = json.load(f)
    except FileNotFoundError: return dict(DEFAULTS, roots=[], backups=[], protected_paths=[]), None
    except (OSError, ValueError) as e: return None, f"sync.json can't be read: {e}"
    return check(raw)


def check(raw):
    if not isinstance(raw, dict): return None, "sync.json must be an object"
    cfg = {**DEFAULTS, **raw}
    if not isinstance(cfg["roots"], list) or not all(isinstance(r, str) and os.path.isabs(r) for r in cfg["roots"]):
        return None, "roots must be a list of absolute folders"
    backups = []
    for b in cfg["backups"]:
        b = {"path": b} if isinstance(b, str) else b
        if not isinstance(b, dict) or not isinstance(b.get("path"), str) or not os.path.isabs(b["path"]):
            return None, "each backup needs an absolute path"
        if b.get("of") and (not isinstance(b["of"], str) or not os.path.isabs(b["of"])):
            return None, f"backup {b['path']}: of must be an absolute folder"
        backups.append({"path": b["path"], "of": b.get("of") or ""})
    cfg["backups"] = backups
    if not isinstance(cfg["depth"], int) or isinstance(cfg["depth"], bool) or not 0 <= cfg["depth"] <= 8:
        return None, "depth must be a whole number from 0 to 8"
    if not isinstance(cfg["protected_paths"], list) or not all(isinstance(p, str) and p.strip() for p in cfg["protected_paths"]):
        return None, "protected_paths must be a list of repository paths"
    if not isinstance(cfg["mirror_missing"], bool): return None, "mirror_missing must be true or false"
    if not isinstance(cfg["script"], str): return None, "script must be a path or empty"
    return cfg, None


def save(cfg, path=CONFIG):
    cfg, bad = check(cfg)
    if bad: raise ValueError(bad)
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f: json.dump(cfg, f, indent=1); f.write("\n")
    os.replace(tmp, path)
    return cfg


def default_roots(bus_root=ROOT):
    """Without sync.json: the projects in projects.json and every agent's folder in agents.json."""
    found = []
    def read(name):
        try:
            with open(os.path.join(bus_root, name), encoding="utf-8-sig") as f: return json.load(f)
        except (OSError, ValueError): return {}
    projects = read("projects.json")
    for p in projects.get("projects", []) if isinstance(projects, dict) else []:
        if isinstance(p, dict) and isinstance(p.get("path"), str): found.append(p["path"])
    agents = read("agents.json")
    for a in (agents.get("agents") or {}).values() if isinstance(agents, dict) else []:
        if isinstance(a, dict) and isinstance(a.get("cwd"), str): found.append(a["cwd"])
    out = []
    for p in found:
        if os.path.isabs(p) and not any(same(p, q) for q in out): out.append(p)
    return out


def legacy_script(cfg, configured, bus_root=ROOT):
    """The script to run instead of the built-in sync, or ''. sync.json's script wins; without sync.json an
    older bus folder's own sync.cmd keeps working until sync settings are saved."""
    if cfg.get("script"): return cfg["script"]
    if configured: return ""
    names = set(os.listdir(bus_root)) if os.path.isdir(bus_root) else set()
    return next((os.path.join(bus_root, n) for n in LEGACY_SCRIPTS if n in names), "")


# ---------- git ----------
def git(repo, *args, timeout=180):
    try:
        p = subprocess.run(["git", "-C", repo, "-c", "http.lowSpeedLimit=1000", "-c", "http.lowSpeedTime=60", *args],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
                           stdin=subprocess.DEVNULL, env=dict(os.environ, GIT_TERMINAL_PROMPT="0"),
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return p.returncode == 0, (p.stdout if p.returncode == 0 else p.stderr or p.stdout).strip()
    except subprocess.TimeoutExpired: return False, f"git {args[0]} took longer than {timeout} s"
    except OSError as e: return False, str(e)


def error_line(text):
    lines = [l for l in (text or "").splitlines() if l.strip()]
    return next((l for l in lines if l.startswith(("fatal:", "error:"))), lines[-1] if lines else "no message from git")


def reachable(folder):
    try: return os.path.isdir(folder)
    except OSError: return False


def find_checkouts(folder, depth):
    """Checkouts at or below folder, depth levels down; doesn't look inside a checkout or follow links."""
    if os.path.exists(os.path.join(folder, ".git")): return [folder]
    if depth <= 0: return []
    found = []
    try: entries = sorted(os.scandir(folder), key=lambda e: e.name.lower())
    except OSError: return []
    for e in entries:
        try:
            if not e.is_dir(follow_symlinks=False) or e.is_symlink() or e.name in SKIP_DIRS: continue
            if getattr(e.stat(follow_symlinks=False), "st_file_attributes", 0) & 0x400: continue   # junction
        except OSError: continue
        found += find_checkouts(e.path, depth - 1)
    return found


def copied_worktree(repo):
    """A linked worktree folder copied elsewhere still points at the original's metadata: name the owner."""
    dotgit = os.path.join(repo, ".git")
    if not os.path.isfile(dotgit): return None
    try:
        with open(dotgit, encoding="utf-8") as f: first = f.readline().strip()
    except OSError: return None
    if not first.startswith("gitdir:"): return None
    gitdir = first[7:].strip()
    if not os.path.isabs(gitdir): gitdir = os.path.join(repo, gitdir)
    try:
        with open(os.path.join(gitdir, "gitdir"), encoding="utf-8") as f: registered = f.readline().strip()
    except OSError: return None
    if not os.path.isabs(registered): registered = os.path.join(gitdir, registered)
    return None if same(registered, dotgit) else os.path.dirname(registered)


def row(repo, branch, status, result, before="", after="", role="sync"):
    return {"repo": repo, "branch": branch, "status": status, "result": result, "before": before, "after": after, "role": role}


def sync_checkout(repo, protected=(), role="sync"):
    """Fetch one checkout and fast-forward its current branch when that's safe. Returns a report row."""
    owner = copied_worktree(repo)
    if owner: return row(repo, "?", "SKIPPED", f"copied worktree; its Git data belongs to {owner} (repair before syncing)", role=role)
    ok, out = git(repo, "rev-parse", "--git-dir")
    if not ok:
        why = "Git does not trust this folder (add it to safe.directory)" if "dubious ownership" in out else error_line(out)
        return row(repo, "?", "SKIPPED" if "dubious" in out else "FAILED", why, role=role)
    on_branch, branch = git(repo, "symbolic-ref", "--quiet", "--short", "HEAD")
    branch = branch if on_branch else "(detached)"
    before = git(repo, "rev-parse", "--short", "HEAD")[1] if git(repo, "rev-parse", "--verify", "-q", "HEAD")[0] else ""
    r = lambda status, result, after="": row(repo, branch, status, result, before, after or before, role)
    ok, remotes = git(repo, "remote")
    if not ok: return r("FAILED", error_line(remotes))
    if not remotes: return r("NO REMOTE", "nothing to fetch or pull")
    ok, out = git(repo, "fetch", "--all", "--prune", timeout=600)
    if not ok: return r("FAILED", "fetch failed: " + error_line(out))
    if not on_branch: return r("SKIPPED", "fetched; detached HEAD, nothing to pull")
    ok, upstream = git(repo, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}")
    if not ok: return r("SKIPPED", "fetched; branch has no upstream (or it was deleted on the remote)")
    ok, counts = git(repo, "rev-list", "--left-right", "--count", "HEAD...@{upstream}")
    if not ok: return r("FAILED", error_line(counts))
    ahead, behind = (int(n) for n in counts.split())
    ok, status = git(repo, "--no-optional-locks", "status", "--porcelain", "--untracked-files=normal")
    if not ok: return r("FAILED", error_line(status))
    dirty = len(status.splitlines())
    note = f"; {dirty} uncommitted item(s)" if dirty else ""
    if not behind:
        return r("OK", f"nothing to pull; {ahead} local commit(s) not pushed{note}" if ahead else f"up to date with {upstream}{note}")
    if ahead: return r("SKIPPED", f"diverged from {upstream}: {ahead} ahead, {behind} behind{note}")
    if dirty: return r("SKIPPED", f"{behind} behind, not pulled: {dirty} uncommitted item(s)")
    if protected:
        ok, gone = git(repo, "diff", "--name-only", "--no-renames", "--diff-filter=D", "HEAD", "@{upstream}", "--", *protected)
        if not ok: return r("FAILED", error_line(gone))
        if gone: return r("SKIPPED", f"{behind} behind, not pulled: the update would delete {len(gone.splitlines())} protected file(s)")
    ok, out = git(repo, "merge", "--ff-only", "--no-autostash", "--quiet", "@{upstream}")
    if not ok: return r("FAILED", "fast-forward failed: " + error_line(out))
    after = git(repo, "rev-parse", "--short", "HEAD")[1]
    return r("UPDATED", f"pulled {behind} commit(s), now at {after}", after)


def origin_url(repo):
    ok, url = git(repo, "remote", "get-url", "origin")
    return url.rstrip("/").removesuffix(".git").lower() if ok and url else ""


def is_main_checkout(repo): return os.path.isdir(os.path.join(repo, ".git"))


def mirror(primary_root, backup_root, primaries, backups, out=print):
    """Clone each main checkout of primary_root that no checkout in backup_root has, to the same place
    under backup_root. Only ever creates a new folder; an existing folder is left alone."""
    have = {origin_url(b) for b in backups} - {""}
    rows = []
    for repo in primaries:
        if not is_main_checkout(repo) or not inside(repo, primary_root): continue
        url = origin_url(repo)
        if not url or url in have: continue
        real_url = git(repo, "remote", "get-url", "origin")[1]
        rel = os.path.basename(norm(repo)) if same(repo, primary_root) else os.path.relpath(repo, primary_root)
        target = os.path.join(backup_root, rel)
        if os.path.exists(target):
            rows.append(row(target, "-", "SKIPPED", f"no clone of {real_url} here, but the folder exists; left alone", role="backup")); continue
        out(f"  cloning {real_url} into {target} ...")
        os.makedirs(os.path.dirname(target), exist_ok=True)
        ok, msg = git(os.path.dirname(target), "clone", "--no-local", "--quiet", real_url, target, timeout=1800)
        if not ok: rows.append(row(target, "-", "FAILED", "clone failed: " + error_line(msg), role="backup")); continue
        have.add(url)
        branch = git(target, "symbolic-ref", "--quiet", "--short", "HEAD")[1]
        after = git(target, "rev-parse", "--short", "HEAD")[1]
        rows.append(row(target, branch, "MIRRORED", f"new backup clone of {real_url} at {after}", "", after, "backup"))
    return rows


# ---------- a run ----------
def run(cfg=None, out=print, bus_root=ROOT):
    """One full sync. Returns the receipt (also saved to state/sync/)."""
    if cfg is None:
        cfg, bad = load(os.path.join(bus_root, "sync.json"))
        if bad: raise ValueError(bad)
    started = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ")
    roots = cfg["roots"] or default_roots(bus_root)
    root_depth = cfg["depth"] if cfg["roots"] else 0   # default roots are the checkouts themselves
    protected = [p.replace("\\", "/").strip("/") for p in cfg["protected_paths"]]
    rows, seen, found = [], set(), {}

    def walk(folder, role, depth):
        out(f"Searching {folder} ...")
        if not reachable(folder):
            rows.append(row(folder, "-", "OFFLINE" if role == "backup" else "SKIPPED", "folder not reachable", role=role))
            out("  not reachable, skipped"); return None
        repos = [c for c in find_checkouts(folder, depth) if norm(c) not in seen]
        if not repos: out("  no Git checkouts found")
        for repo in repos:
            seen.add(norm(repo))
            out(f"  {repo} ...")
            try: res = sync_checkout(repo, protected, role)
            except Exception as e: res = row(repo, "?", "FAILED", repr(e), role=role)
            rows.append(res); out(f"    {res['status']}: {res['result']}")
        return repos

    if not git(bus_root, "--version")[0]:
        raise RuntimeError("git was not found on PATH")
    for r in roots: found[norm(r)] = walk(r, "sync", root_depth) or []
    for b in cfg["backups"]:
        repos = walk(b["path"], "backup", cfg["depth"])
        if repos is None or not cfg["mirror_missing"] or not b["of"]: continue
        primaries = found.get(norm(b["of"]))
        if primaries is None: primaries = find_checkouts(b["of"], cfg["depth"]) if reachable(b["of"]) else []
        rows += mirror(b["of"], b["path"], primaries, repos, out)

    receipt = {"started": started, "finished": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ"),
               "configured": bool(cfg["roots"]), "roots": roots, "backups": cfg["backups"],
               "mirror_missing": cfg["mirror_missing"], "rows": rows, "counts": counts(rows)}
    write_receipt(receipt, bus_root)
    return receipt


def counts(rows):
    c = {s: 0 for s in STATUSES}
    for r in rows: c[r["status"]] = c.get(r["status"], 0) + 1
    return c


def summary(receipt):
    """One line for the bus and the Sync button's toast."""
    c = receipt["counts"]
    parts = [f"{c[s]} {s.lower()}" for s in STATUSES if c.get(s)]
    offline = [r["repo"] for r in receipt["rows"] if r["status"] == "OFFLINE"]
    text = "Sync: " + (", ".join(parts) or "no checkouts found")
    if offline: text += "; backup offline: " + ", ".join(offline)
    return text


def table(receipt):
    rows = receipt["rows"]
    if not rows: return "no checkouts found"
    w = max(4, *(len(r["repo"]) for r in rows)); b = max(6, *(len(r["branch"]) for r in rows))
    lines = [f"{'Repo':<{w}}  {'Branch':<{b}}  Result", f"{'-' * w}  {'-' * b}  ------"]
    lines += [f"{r['repo']:<{w}}  {r['branch']:<{b}}  {r['status']}: {r['result']}" for r in rows]
    return "\n".join(lines)


def write_receipt(receipt, bus_root=ROOT):
    folder = os.path.join(bus_root, "state", "sync")
    os.makedirs(folder, exist_ok=True)
    stamp = receipt["started"].replace("-", "").replace(":", "").replace(" ", "T")
    for name in (f"{stamp}.json", "last.json"):
        tmp = os.path.join(folder, f".{name}.{os.getpid()}.tmp")
        with open(tmp, "w", encoding="utf-8") as f: json.dump(receipt, f, indent=1)
        os.replace(tmp, os.path.join(folder, name))
    old = sorted(n for n in os.listdir(folder) if n[:1].isdigit() and n.endswith(".json"))
    for n in old[:-KEEP_RECEIPTS]:
        try: os.remove(os.path.join(folder, n))
        except OSError: pass


def last(bus_root=ROOT):
    try:
        with open(os.path.join(bus_root, "state", "sync", "last.json"), encoding="utf-8") as f: return json.load(f)
    except (OSError, ValueError): return None


def running(): return _running.is_set()


def start(done, out=lambda s: None, bus_root=ROOT):
    """Run in the background (console and desktop app); done(receipt or None, error or None) when finished.
    Returns False if a sync is already running."""
    with _lock:
        if _running.is_set(): return False
        _running.set()
    def work():
        try: receipt, err = run(out=out, bus_root=bus_root), None
        except Exception as e: receipt, err = None, str(e) or repr(e)
        finally: _running.clear()
        done(receipt, err)
    threading.Thread(target=work, name="latchcrew-repo-sync", daemon=True).start()
    return True


def describe(cfg, bus_root=ROOT):
    configured = os.path.exists(os.path.join(bus_root, "sync.json"))
    lines = [f"settings: {os.path.join(bus_root, 'sync.json')}" + ("" if configured else " (not saved yet: using defaults)")]
    script = legacy_script(cfg, configured, bus_root)
    if script: lines.append(f"runs your own script instead of the built-in sync: {script}")
    roots = cfg["roots"] or default_roots(bus_root)
    lines.append(("sync folders (depth %d):" % cfg["depth"]) if cfg["roots"] else "sync folders (the projects and agent folders):")
    lines += [f"  {r}{'' if reachable(r) else '  (not reachable)'}" for r in roots] or ["  none"]
    lines.append(f"backup folders (mirroring {'on' if cfg['mirror_missing'] else 'off'}):")
    lines += [f"  {b['path']}" + (f"  backs up {b['of']}" if b["of"] else "") + ("" if reachable(b["path"]) else "  (offline)")
              for b in cfg["backups"]] or ["  none"]
    if cfg["protected_paths"]: lines.append("never deleted by a pull: " + ", ".join(cfg["protected_paths"]))
    return "\n".join(lines)


def main(argv=None):
    cfg, bad = load()
    if bad: sys.exit(bad)
    receipt = run(cfg)
    print("\nSummary\n" + table(receipt) + "\n\n" + summary(receipt))
    return 1 if receipt["counts"].get("FAILED") else 0


if __name__ == "__main__":
    sys.exit(main())
