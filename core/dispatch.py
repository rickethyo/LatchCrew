#!/usr/bin/env python3
"""LatchCrew dispatcher: starts an agent CLI headless ONLY when work arrives for it and it isn't running.
An agent that hits its usage limit or is signed out is paused; one whose checkout is unsound isn't started.
Plain Python, no model calls, so watching costs zero tokens. Config: agents.json next to this file."""
import contextlib, json, os, re, shutil, subprocess, sys, time, uuid
from datetime import datetime, timezone
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bus, align, doctor, limits

CFG = os.path.join(bus.ROOT, "agents.json")
TRIGGER = ("ask", "handoff", "approve")   # fyi, mini (mini handoff) and done never start anyone

def log(msg):
    line = f"{bus.now()} {msg}"
    print(line, flush=True)
    with open(bus.log_file("dispatch.log"), "a", encoding="utf-8") as f: f.write(line + "\n")

def pending_for(letter, msgs):
    """Open asks this agent hasn't closed or replied to (read or not), plus unread handoffs/approvals."""
    replied = {i for m in msgs if bus.sent_by(m, letter) for i in m.re + m.closes + bus.ids_in(m.fields.get("approved-by"))}
    asks = [m for m in bus.open_asks(msgs) if letter in m.waiting and m.id not in replied]
    revoked = bus.revoked_ids(msgs)
    taken = bus.taken_ids(letter)
    # An owner-resolved thread must not requeue its old unread handoffs.
    try:
        resolutions = json.loads(bus.rd(os.path.join(bus.D["state"], "work-resolutions.json"), "{}"))
        resolved = {mid for record in resolutions.values() if isinstance(record, dict)
                    and record.get("outcome") in ("released", "not_pursuing", "informational")
                    for mid in record.get("messageIds", [])} if isinstance(resolutions, dict) else set()
    except (ValueError, TypeError):
        resolved = set()
    pid = (bus.active_project() or {}).get("id", "")
    return [m for m in asks + [m for m in msgs if bus.for_me(m, letter) and m.kind in ("handoff", "approve")
                               and m.id not in revoked and m.id not in taken and m.id not in replied]
            if m.id not in resolved and bus.in_project(m, pid) and not bus.assignment_problem(m.kind, m.to, m.fields)
            and (letter != "L" or m.kind != "approve")]

def live(letter, minutes, ended=None):
    """True if an interactive session touched the bus recently (any bus command or `wait` does).
    Activity from our own headless run (before it ended) doesn't count."""
    if bus.active_session(letter): return True
    if os.path.exists(os.path.join(bus.D["state"], f"{letter}.offline")): return False   # ran `bus.py bye`
    seen = bus.rd(os.path.join(bus.D["state"], f"{letter}.seen")).strip()
    if not seen: return False
    t = bus.parse_t(seen)
    if ended and t.timestamp() <= ended + 2: return False
    return (datetime.now(timezone.utc) - t).total_seconds() < minutes * 60

def prompt_for(letter, ids, cfg, also=()):
    name = bus.NAMES[letter]
    text = (cfg.get("prompt") or
        "You are {name} (letter {L}, {tool}) on LatchCrew, started headless for {ids}. Run "
        "`python \"{bus}/bus.py\" whoami` first, then `python \"{bus}/bus.py\" show {show} --for {L} --card`: it prints those "
        "assigned messages and the agent card (your rules). Don't run join. Use "
        "`python \"{bus}/bus.py\" show <id> --for {L}` for a specific related message. Avoid whole-bus history in headless runs. "
        "Handle only assigned work. Don't take over someone else's request. A message may list attachments with full paths: open them from there. Reply in short messages (one fact each, "
        "first line under 160 characters, detail in --body): `python \"{bus}/bus.py\" post {L} <to> --fyi '...'`, adding "
        "`--closes <id>` only for asks. For each handoff or approval you accept, run `python \"{bus}/bus.py\" take {L} <id>`; reading alone does not take work. FYIs need no reply. When your work answers a handoff, report branch, commit and tests with `python \"{bus}/bus.py\" mini {L} <handoff id> '...' --branch B --commit C --tests T`: a mini handoff goes to that handoff's sender and recipients and wakes nobody. 'Done' or 'looks good' goes as a mini; findings someone must fix go as a new handoff or an ask. If you can't finish, post an --ask saying what "
        "you need."
        ).format(name=name, L=bus.id_prefix(letter), tool=bus.TOOLS[letter], ids=", ".join(ids), show=" ".join(ids), bus=bus.ROOT.replace("\\", "/"))
    bus_path = bus.ROOT.replace("\\", "/")
    agent = bus.id_prefix(letter)
    text += f"\nAssigned work IDs: {', '.join(ids)}. Handle these and related follow-ups addressed to you."
    if also:
        context = " ".join(also)
        text += (f"\nOwner context only: {context}. Read with `python \"{bus_path}/bus.py\" show {context} --for {agent}`. "
                 "These IDs are background. Leave unrelated requests queued for their own run.")
    text += (f"\nDuring work: run `python \"{bus_path}/bus.py\" check {agent}` after at most two tool calls "
             "and at least once a minute between completed operations. Check before editing, after each test run, after each commit or push, and before handoff. "
             f"If check reports new messages, run `python \"{bus_path}/bus.py\" inbox {agent}` immediately and handle scoped updates "
             "before continuing. Check reports new messages but does not read them. A long-running tool may finish before checking.")
    text += (f"\nReport often, even if it costs a little more usage: before editing, run `python \"{bus_path}/bus.py\" claim {agent} <slug> <paths...> --repo <repo>` "
             f"(refused means ask the claim's owner) and `release {agent} <slug>` as soon as that piece is done, not at the end. "
             f"At each work boundary (task read, claim, tests, commit, push, handover) set a short `status {agent} \"...\"` and post one fact to whoever is waiting. "
             "Post a blocker or question the moment you hit it instead of working around it.")
    text += ("\nProjects: work only in the project and repository named below, using the branches, pull request base and folders given in this prompt; "
             "they can differ from the last run, so don't reuse branch names, paths or remotes from memory or earlier messages. "
             "Read the instruction files (AGENTS.md, CLAUDE.md, GEMINI.md) of the repository you work in and follow them over habits from another project. "
             f"A message tagged for another project is not yours to do here: say so in an ask rather than editing this checkout. "
             "To start someone in a different project, handoff with `--project <name>`.")
    text += ("\nBefore sign-off for repository edits: inspect git status, commit only assigned changes on your authorized agent branch, "
             "push it, fetch, and verify the reported commit is reachable from the remote branch. Report branch, commit and push verification. "
             "Never force-push, push to the default branch, or publish another agent's changes. A clean worktree does not prove publication. "
             "If tests fail, push is blocked, or no Git publishing tool is available (Local), report the blocker, hand off the diff, "
             "and leave implementation work open until publication is verified. Read-only reviews need no push; never create empty commits.")
    text += (f"\nSign-off: report the result, release your claims, run `python \"{bus_path}/bus.py\" status {agent} \"<final result or blocker>\"`, "
             f"then `python \"{bus_path}/bus.py\" check {agent}` and `python \"{bus_path}/bus.py\" bye {agent}`. "
             "If bye surfaces a message, handle it, refresh your final status, and repeat check and bye. "
             "Bye may wait for the configured owner reply window. If it expires, leave the question open. "
             "Silence never grants approval. Exit after bye succeeds.\n")
    cwd = cfg.get("cwd")
    p = bus.active_project()
    if p:
        text += (f" Project: {p.get('name', p['id'])} ({p.get('remote') or p.get('path', '')}). "
                 f"Use only these branches: {', '.join(p.get('allowed_branches') or []) or 'the one checked out'}.")
    text += branch_note(cfg, p)
    roots = list(dict.fromkeys([*([cwd] if cwd else []), *cfg.get("edit_roots", [])]))
    scope = "; ".join(roots)
    return text + (f" Your working checkout is {cwd}." if cwd else "") + (
        f" Authorized code-edit roots for this run: {scope}. Work only within these roots and follow each folder's repository and ownership rules."
        if roots else " No code-edit root is configured; source review only.") + live_install_guard_note(cwd)

def live_install_guard_note(cwd=None):
    """Prompt guardrail discouraging unintended edits to the live LatchCrew bus or installed program folder."""
    prefs_file = os.path.join(bus.D["state"], "local-mods", "prefs.json")
    enabled = True
    try:
        data = json.loads(bus.rd(prefs_file))
        if isinstance(data, dict) and isinstance(data.get("guard_live_install"), bool):
            enabled = data["guard_live_install"]
    except (ValueError, TypeError):
        pass
    if not enabled:
        return ""
    bus_path = os.path.realpath(bus.ROOT)
    app_dir = (os.environ.get("LATCHCREW_APP_DIR") or "").strip()
    cwd_norm = os.path.normcase(os.path.realpath(cwd)) if cwd else ""
    targets = [bus_path]
    if app_dir and os.path.isdir(app_dir) and os.path.normcase(os.path.realpath(app_dir)) != cwd_norm:
        if not os.path.exists(os.path.join(app_dir, ".git")):
            targets.append(os.path.realpath(app_dir))
    where = " or ".join(targets)
    return (
        f" Live-install guardrail: do not edit files in the live LatchCrew installation ({where}) unless the owner "
        f"explicitly asks you to customize LatchCrew itself; never hand-edit agents.json, names.json, msgs/, or state/ "
        f"directly (use bus.py), and remind the owner that local live-install edits stay only on their computer and updates may overwrite them."
    )

def branch_note(cfg, project):
    """The three branch settings, named apart so they aren't confused: where the agent commits, where its pull
    requests go, and (above) which branches it may touch at all."""
    out, mine = "", cfg.get("branch")
    base = (project or {}).get("base_branch")
    if project and not base:   # applied before the PR base was copied into agents.json: read the project list
        base = next((q.get("baseBranch") for q in bus.known_projects() if q.get("id") == project.get("id")), None)
    if mine: out += f" Commit on your checkout branch {mine}."
    if base:
        head = f" --head {mine}" if mine else ""
        out += f" Open pull requests against {base} (`gh pr create --base {base}{head}`), never into another branch."
    return out

def wake_reason(letter, minutes, ended=None):
    """Why the agent counts as not live: logged with every start, so a wrong wake can be explained."""
    off = os.path.exists(os.path.join(bus.D["state"], f"{letter}.offline"))
    seen = bus.rd(os.path.join(bus.D["state"], f"{letter}.seen")).strip()
    if not seen: return f"never seen; window {minutes:g}m"
    age = (datetime.now(timezone.utc) - bus.parse_t(seen)).total_seconds()
    own = " (by its own headless run)" if ended and bus.parse_t(seen).timestamp() <= ended + 2 else ""
    return f"seen {int(age // 60)}m{int(age % 60):02d}s ago{own}, window {minutes:g}m, offline marker {'yes' if off else 'no'}"

class Switched(Exception):
    """agents.json changed between planning a run and reserving it; the next poll plans again."""

def registry_path():
    """PATH folders Windows has saved for the machine and the user, with %VARS% expanded. Empty elsewhere."""
    if os.name != "nt": return []
    import winreg
    out = []
    for hive, key in ((winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
                      (winreg.HKEY_CURRENT_USER, "Environment")):
        try:
            with winreg.OpenKey(hive, key) as k: value, _ = winreg.QueryValueEx(k, "Path")
        except OSError: continue
        out += [os.path.expandvars(p.strip()) for p in str(value).split(os.pathsep) if p.strip()]
    return out

def refresh_path():
    """Add PATH folders saved since the dispatcher started, so a tool installed while it runs (gh, a CLI) is found
    by the next agent run without restarting LatchCrew. Folders already on PATH keep their order."""
    current = os.environ.get("PATH", "").split(os.pathsep)
    have = {os.path.normcase(p.rstrip("\\/")) for p in current if p}
    new = [p for p in registry_path() if os.path.normcase(p.rstrip("\\/")) not in have]
    if os.name == "nt" and not shutil.which("gh"):
        gh = os.path.join(os.environ.get("ProgramFiles", ""), "GitHub CLI")
        if os.path.isfile(os.path.join(gh, "gh.exe")): new.append(gh)
    new = list(dict.fromkeys(new))
    if new:
        os.environ["PATH"] = os.pathsep.join([*[p for p in current if p], *new])
        log("PATH refreshed; added " + "; ".join(new))
    return new

def run_env(letter, run_id, project="", ids=()):
    """Environment for a headless run. The AGENTBUS_* copies keep pre-rename agent scripts working."""
    names = {"SESSION": "cli", "AGENT": letter, "RUN_ID": run_id, "PROJECT": project or "",
             "DISPATCH_IDS": " ".join(ids), "DISPATCH_STARTED": bus.now()}
    return dict(os.environ, **{f"{prefix}_{k}": v for k, v in names.items() for prefix in ("LATCHCREW", "AGENTBUS")})


def launch(letter, ids, acfg, also=(), why="", project=""):
    """Start one headless run. project is the active project's id when the run was planned."""
    run_id = uuid.uuid4().hex
    bus.reserve_session(letter, run_id, "cli")
    # A project switch holds this agent's session lock while it rewrites agents.json, so once the reservation is
    # ours the file is settled: start only if it still says exactly what this run was planned with, and the work
    # is still this agent's in that project.
    fresh, _ = doctor.load_config(CFG)   # unreadable now: don't start from a plan we can't confirm
    now_project = (fresh.get("project") or {}).get("id", "") if fresh and isinstance(fresh.get("project"), dict) else ""
    if (not fresh or fresh["agents"].get(letter) != acfg or now_project != project
            or not set(ids) <= {m.id for m in pending_for(letter, bus.load())}):
        bus.release_session(letter, run_id)
        raise Switched()
    prompt = prompt_for(letter, ids, acfg, also)
    github = fresh.get("github", {})
    if isinstance(github, dict) and github.get("method") == "connector":
        prompt += " For GitHub operations, prefer the configured GitHub connector. Report access failures before switching tools."
    else:
        prompt += " For GitHub operations, use the signed-in GitHub CLI (gh). Report access failures before switching tools."
    cmd = [c.replace("{prompt}", prompt) for c in acfg["cmd"]]
    refresh_path()
    exe = shutil.which(cmd[0]) or cmd[0]
    path = bus.log_file(f"{letter}.run.log")
    start = os.path.getsize(path) if os.path.exists(path) else 0
    out = open(path, "a", encoding="utf-8")
    out.write(f"\n===== {bus.now()} start for {', '.join(ids)} =====\n"); out.flush()
    try: p = subprocess.Popen([exe] + cmd[1:], cwd=acfg.get("cwd") or None, stdout=out, stderr=subprocess.STDOUT,
                              stdin=subprocess.DEVNULL, env=run_env(letter, run_id, project, ids))
    except OSError:
        out.close(); bus.release_session(letter, run_id); raise
    bus.reserve_session(letter, run_id, "cli", p.pid)
    bus.set_status(letter, f"started by dispatcher for {', '.join(ids)}", "cli")
    log(f"started {bus.NAMES[letter]} (pid {p.pid}) for {', '.join(ids)}" + (f" [{why}]" if why else ""))
    return p, out, start

# ---------- usage limits and sign-in failures ----------
LAST_PAUSE = {}   # letter -> kind of its latest run's failure, so a limit that outlives one pause isn't announced again


def sum_tokens(values):
    counts = [n for v in values if (n := bus.reported_tokens(v)) is not None]
    return sum(counts) if counts else None


def result_usage(event):
    """Read only CLI completion events. Token fields have different inclusion rules by provider."""
    kind = event.get("type")
    if kind == "session.shutdown":   # Copilot JSON: cache and reasoning are already included in input/output
        data = event.get("data")
        models = data.get("modelMetrics") if isinstance(data, dict) else None
        if not isinstance(models, dict): return {}
        usages = [model.get("usage") for model in models.values() if isinstance(model, dict)]
        tokens = sum_tokens(u.get(k) for u in usages if isinstance(u, dict) for k in ("inputTokens", "outputTokens"))
        nano_credits = bus.reported_amount(data.get("totalNanoAiu"))
        return {"tokens": tokens, "ai_credits": nano_credits / 1e9 if nano_credits is not None else None}
    if event.get("event") == "result":   # Antigravity
        event = event.get("result")
        if not isinstance(event, dict): return {}
    elif kind not in ("result", "turn.completed"):   # Claude, Grok and Codex
        return {}
    usage = event.get("usage")
    cost = bus.reported_amount(event.get("total_cost_usd"))
    if not isinstance(usage, dict): return {"cost_usd": cost}
    tokens = bus.reported_tokens(usage.get("total_tokens"))
    if tokens is None:
        keys = ("input_tokens", "output_tokens")
        if kind == "result":   # Claude-style result totals exclude both cache bands from input_tokens
            keys += ("cache_creation_input_tokens", "cache_read_input_tokens")
        tokens = sum_tokens(usage.get(key) for key in keys)
    return {"tokens": tokens, "cost_usd": cost}


DECIMAL_COUNT = r"[0-9]{1,18}(?:\.[0-9]{1,9})?"
COPILOT_COUNT = rf"({DECIMAL_COUNT})([kKmMbB]?)"
COPILOT_FOOTER = re.compile(
    rf"(?:^|\n)AI Credits ({DECIMAL_COUNT}) \([^\r\n]*\)\r?\n"
    rf"Tokens[ \t]+↑ {COPILOT_COUNT}(?: \([^\r\n]*?\))? • ↓ {COPILOT_COUNT}(?: \([^\r\n]*?\))?"
    r"(?:\r?\nResume[ \t]+copilot --resume=\S+)?\s*\Z"
)
CODEX_FOOTER = re.compile(r"(?m)^tokens used\r?\n([0-9]{1,3}(?:,[0-9]{3}){1,5}|[0-9]{1,18})\r?$")


def plain_usage(text, provider):
    if provider == "codex":
        # Stdout can print the final response after stderr prints the token total.
        totals = CODEX_FOOTER.findall(text)
        return {"tokens": int(totals[-1].replace(",", ""))} if totals else {}
    if provider != "copilot": return {}
    copilot = COPILOT_FOOTER.search(text)
    if not copilot: return {}
    credits, incoming, in_unit, outgoing, out_unit = copilot.groups()
    scale = {"": 1, "k": 1_000, "m": 1_000_000, "b": 1_000_000_000}
    tokens = round(float(incoming) * scale[in_unit.lower()] + float(outgoing) * scale[out_unit.lower()])
    return {"tokens": tokens, "approximate_tokens": bool(in_unit or out_unit), "ai_credits": float(credits)}


def run_usage(text, provider=""):
    """Take the latest completion with usage, or the CLI's plain-text footer."""
    for line in reversed(text.splitlines()):
        line = line.strip()
        if not line.startswith("{"): continue
        try: event = json.loads(line)
        except ValueError: continue
        if not isinstance(event, dict): continue
        usage = {k: v for k, v in result_usage(event).items() if v is not None}
        if usage: return usage
    return plain_usage(text, provider)


def after_run(letter, start, code, ids, provider):
    """Look at what a finished run printed; pause the agent if its provider refused it. True if paused."""
    with open(bus.log_file(f"{letter}.run.log", create=False), "rb") as f:
        f.seek(start); text = f.read().decode("utf-8", "replace")
    usage = {"agent": bus.NAMES[letter], "ids": ids, "tokens": None, "cost_usd": None, **run_usage(text, provider)}
    log(bus.RUN_USAGE_PREFIX + json.dumps(usage))
    hit = limits.find(text, code)
    if not hit: LAST_PAUSE.pop(letter, None); return False
    kind, until, line = hit
    name = bus.NAMES[letter]
    bus.wr(os.path.join(bus.D["state"], f"{letter}.pause"), json.dumps({"kind": kind, "until": until, "reason": line[:300]}) + "\n")
    if kind == "limit":
        what = f"limited until {limits.local(until)}"
        note = f"{name} hit its usage limit; not starting it until {limits.local(until)} (sooner: /resume {name.lower()})"
    else:
        what = f"signed out; /resume {name.lower()} after signing in"
        note = f"{name} can't sign in; not starting it. Sign in to its CLI, then /resume {name.lower()}"
    bus.set_status(letter, what)
    log(f"{name} paused: {what}")
    if LAST_PAUSE.get(letter) != kind: tell_owner(f"{note}. It said: {' '.join(line.split())[:160]}")
    LAST_PAUSE[letter] = kind
    return True

def paused_agent(letter):
    """True while an agent's pause lasts; an expired limit is cleared here."""
    p = bus.pause_of(letter)
    if not p: return False
    if p.get("kind") == "limit" and time.time() >= (p.get("until") or 0):
        try: os.remove(os.path.join(bus.D["state"], f"{letter}.pause"))
        except FileNotFoundError: pass
        bus.set_status(letter, "idle (usage limit over)")
        log(f"{bus.NAMES[letter]} limit over; starting it again when needed")
        return False
    return True

def tell_owner(line):
    """A notice must never stop the dispatcher."""
    try: bus.post("D", "R", "fyi", line, "dispatcher", force=True)
    except (Exception, SystemExit) as e: log(f"could not post a notice: {e!r}")

# ---------- checkout checks ----------
def blocked(letter, problems):
    """Record why an agent isn't being started: one log line and one FYI per distinct reason. True if blocked."""
    path = os.path.join(bus.D["state"], f"{letter}.blocked")
    old, new = bus.rd(path).strip(), "; ".join(problems)
    if new and new != old:
        bus.wr(path, new + "\n")
        log(f"{bus.NAMES[letter]} not started: {new}")
        tell_owner(f"{bus.NAMES[letter]} has work but I won't start it: {new}. /doctor shows all checks.")
    elif old and not new:
        os.remove(path); log(f"{bus.NAMES[letter]} checks pass again")
    return bool(new)

# ---------- config ----------
WARN = os.path.join(bus.D["state"], "config.warning")

class Config:
    """agents.json, reread when it changes. A bad edit keeps the last good one and leaves a warning."""
    def __init__(self): self.stamp, self.cfg = None, None
    def get(self):
        try: st = os.stat(CFG); stamp = (st.st_mtime_ns, st.st_size)
        except OSError: stamp = "missing"
        if stamp == self.stamp: return self.cfg
        first, self.stamp = self.cfg is None, stamp
        cfg, err = doctor.load_config(CFG)
        if err:
            if first: sys.exit(f"agents.json: {err}")
            log(f"agents.json ignored, keeping the last good one: {err}")
            bus.wr(WARN, f"agents.json ignored: {err}\n")
            return self.cfg
        if os.path.exists(WARN): os.remove(WARN)
        if not first: log("agents.json reloaded")
        self.cfg = cfg
        return cfg

LOCK = os.path.join(bus.D["state"], "dispatch.lock")

def alive(pid):
    if os.name != "nt":
        try: os.kill(pid, 0); return True
        except OSError: return False
    import ctypes   # os.kill(pid, 0) would terminate the process on Windows
    k = ctypes.windll.kernel32
    h = k.OpenProcess(0x1000, False, pid)
    if not h: return False
    code = ctypes.c_ulong()
    k.GetExitCodeProcess(h, ctypes.byref(code)); k.CloseHandle(h)
    return code.value == 259   # STILL_ACTIVE

def started(pid):
    """When the process with this id started (an opaque number), or None if that can't be read. A lock records it
    with the id, because Windows reuses process ids: after a crash or reboot an unrelated program can hold the id."""
    if os.name != "nt":
        try:
            with open(f"/proc/{pid}/stat", encoding="utf-8") as f: return int(f.read().rsplit(")", 1)[1].split()[19])
        except (OSError, ValueError, IndexError): return None
    import ctypes
    from ctypes import wintypes
    k = ctypes.windll.kernel32
    h = k.OpenProcess(0x1000, False, pid)
    if not h: return None
    try:
        times = [wintypes.FILETIME() for _ in range(4)]
        if not k.GetProcessTimes(h, *(ctypes.byref(t) for t in times)): return None
        return (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime
    finally: k.CloseHandle(h)

def lock_pid(path=None):
    """The running dispatcher's process id from dispatch.lock, or None when no live dispatcher holds it. A lock
    written before start times were recorded (just the id) is judged by the id alone."""
    parts = bus.rd(path or LOCK).split()
    if not parts or not parts[0].isdigit(): return None
    pid = int(parts[0])
    if not alive(pid): return None
    if len(parts) > 1 and parts[1].isdigit():
        now = started(pid)
        if now is not None and now != int(parts[1]): return None   # the id was reused by another program
    return pid

def own_lock():
    """True when this process wrote dispatch.lock."""
    return bus.rd(LOCK).split()[:1] == [str(os.getpid())]

def take_lock():
    me = os.getpid()
    for _ in range(2):
        try: bus.wr(LOCK, f"{me} {started(me) or ''}".strip(), exclusive=True); return
        except FileExistsError:
            if lock_pid(): sys.exit("dispatcher already running")
            with contextlib.suppress(FileNotFoundError): os.remove(LOCK)   # left over from a run that was closed
    sys.exit("could not take dispatch.lock")

RUNNING = {}
RETRY_SECONDS = 600
MAX_TRIES = {"handoff": 1, "ask": 3, "approve": 3}


def retryable(letter, need, attempts):
    """Filter by message so other work cannot reopen an exhausted handoff."""
    eligible = []
    for m in need:
        tries, limit = attempts.get(m.id, 0), MAX_TRIES[m.kind]
        if tries < limit:
            eligible.append(m)
        elif tries == limit:
            log(f"{bus.NAMES[letter]} left {m.id} unanswered after {tries} {'run' if tries == 1 else 'runs'}; not retrying")
            attempts[m.id] += 1   # log each exhausted message once
    return eligible

def kill_tree(p):
    if os.name == "nt": subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True)
    else: p.kill()
    try: p.wait(10)
    except subprocess.TimeoutExpired: pass

def main():
    os.makedirs(bus.D["state"], exist_ok=True)
    config = Config(); cfg = config.get()
    running, first_seen, starts, ended, tried, next_check = RUNNING, {}, {}, {}, {}, {}
    log("dispatcher up; agents: " + ", ".join(f"{bus.NAMES[k]}{'' if v.get('enabled', True) else ' (off)'}"
                                              for k, v in cfg["agents"].items()))
    last_align = 0
    while True:
        cfg = config.get()
        poll, debounce, live_min = cfg.get("poll_seconds", 15), cfg.get("debounce_seconds", 45), cfg.get("live_minutes", 5)
        paused = os.path.exists(os.path.join(bus.D["state"], "dispatch.paused"))
        if not paused and time.time() >= last_align + cfg.get("align_minutes", 10) * 60:
            last_align = time.time()
            # a working agent's checkout must not move under it
            busy = set(running) | {x for x in cfg["agents"] if live(x, live_min, ended.get(x))}
            align.safe(busy=busy, cfg=cfg)
        msgs = bus.load()
        for letter in dict.fromkeys([*cfg["agents"], *running]):   # one taken out of agents.json mid-run still needs reaping
            acfg = cfg["agents"].get(letter, {"enabled": False})
            # reap finished runs
            if letter in running:
                p, out, t0, start, ids, provider = running[letter]
                limit, killed = acfg.get("timeout_minutes", 30) * 60, False
                if p.poll() is None and time.time() - t0 > limit:
                    kill_tree(p); killed = True; log(f"{bus.NAMES[letter]} hit {limit // 60} min limit; killed")
                if p.poll() is not None:
                    bus.release_session(letter, pid=p.pid)
                    out.close(); del running[letter]; ended[letter] = time.time()
                    log(f"{bus.NAMES[letter]} exited ({p.returncode})")
                    if after_run(letter, start, 0 if killed else p.returncode, ids, provider):
                        for mid in ids: tried[letter][mid] -= 1   # a provider refusal isn't an attempt
                    elif not bus.active_session(letter): bus.set_status(letter, "idle (headless run ended)", "cli")
                continue
            if paused or not acfg.get("enabled", True): continue
            if paused_agent(letter): continue
            attempts = tried.setdefault(letter, {})
            need = retryable(letter, pending_for(letter, msgs), attempts)
            if not need: first_seen.pop(letter, None); blocked(letter, []); continue
            if live(letter, live_min, ended.get(letter)): continue          # an interactive session will pick it up
            ids = tuple(m.id for m in need)
            retries = [mid for mid in ids if attempts.get(mid)]
            if len(retries) == len(ids) and time.time() - ended.get(letter, 0) < cfg.get("retry_seconds", RETRY_SECONDS):
                continue
            first_seen.setdefault(letter, time.time())
            # Local calls the API directly and can start on the first eligible poll.
            if letter != "L" and time.time() - first_seen[letter] < debounce: continue
            recent = [t for t in starts.get(letter, []) if time.time() - t < 3600]
            per_hour = acfg.get("max_runs_per_hour", 12)
            if per_hour > 0 and len(recent) >= per_hour:
                if recent[-1] != starts.get(f"{letter}-warned"):
                    log(f"{bus.NAMES[letter]} hourly run limit reached ({len(recent)} of {per_hour} runs in the last hour); waiting")
                    starts[f"{letter}-warned"] = recent[-1]
                continue
            if time.time() < next_check.get(letter, 0): continue
            refresh_path()   # a CLI installed since the last check counts now
            if blocked(letter, doctor.launch_problems(acfg)): next_check[letter] = time.time() + 60; continue
            align.safe(letters=[letter], notify=False, cfg=cfg)   # start from current master
            also = [m.id for m in bus.unread(letter, msgs) if bus.sent_by(m, "R") and m.id not in ids]   # always read the owner's
            why = wake_reason(letter, live_min, ended.get(letter))
            planned = (cfg.get("project") or {}).get("id", "") if isinstance(cfg.get("project"), dict) else ""
            try: p, out, start = launch(letter, ids, acfg, also, why, planned)
            except Switched:
                log(f"{bus.NAMES[letter]} not started: agents.json changed (project switch); planning again")
                continue
            except (OSError, SystemExit) as e:
                blocked(letter, [f"could not start its command: {e}"]); next_check[letter] = time.time() + 600; continue
            if retries: log(f"retrying {', '.join(retries)} for {bus.NAMES[letter]}")
            for mid in ids: attempts[mid] = attempts.get(mid, 0) + 1
            provider = os.path.splitext(os.path.basename(acfg["cmd"][0]))[0].lower()
            running[letter] = (p, out, time.time(), start, ids, provider); starts[letter] = recent + [time.time()]
            first_seen.pop(letter, None)
        time.sleep(poll)

if __name__ == "__main__":
    take_lock()
    try: main()
    except KeyboardInterrupt: pass
    finally:
        for p, *_ in RUNNING.values():
            if p.poll() is None: kill_tree(p)
        if own_lock(): os.remove(LOCK)
