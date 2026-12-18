#!/usr/bin/env python3
"""LatchCrew dispatcher: starts an agent CLI headless ONLY when work arrives for it and it isn't running.
An agent that hits its usage limit or is signed out is paused; one whose checkout is unsound isn't started.
Plain Python, no model calls, so watching costs zero tokens. Config: agents.json next to this file."""
import json, os, shutil, subprocess, sys, time, uuid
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
    me = bus.NAMES[letter]
    replied = {i for m in msgs if m.frm == me for i in m.re + m.closes + bus.ids_in(m.fields.get("approved-by"))}
    asks = [m for m in bus.open_asks(msgs) if letter in m.waiting and m.id not in replied]
    revoked = bus.revoked_ids(msgs)
    taken = bus.taken_ids(letter)
    pid = (bus.active_project() or {}).get("id", "")
    return [m for m in asks + [m for m in msgs if bus.for_me(m, letter) and m.kind in ("handoff", "approve")
                               and m.id not in revoked and m.id not in taken and m.id not in replied]
            if bus.in_project(m, pid)]   # work for another project waits until that project is active again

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
        "`python {bus}/bus.py whoami` first, then `python {bus}/bus.py show {show} --for {L} --card`: it prints those "
        "messages and the agent card (your rules). Don't run join or inbox, and don't read PROTOCOL.md. Read repository "
        "documents only if the work needs them. Handle only those messages. A message may list attachments with full paths: open them from there. Reply in short messages (one fact each, "
        "first line under 160 characters, detail in --body): `python {bus}/bus.py post {L} <to> --fyi '...'`, adding "
        "`--closes <id>` only for asks. For each handoff or approval you accept, run `python {bus}/bus.py take {L} <id>`; reading alone does not take work. FYIs need no reply. When your work answers a handoff, report branch, commit and tests with `python {bus}/bus.py mini {L} <handoff id> '...' --branch B --commit C --tests T`: a mini handoff goes to that handoff's sender and recipients and wakes nobody. 'Done' or 'looks good' goes as a mini; findings someone must fix go as a new handoff or an ask. If you can't finish, post an --ask saying what "
        "you need. Check the bus at each meaningful work boundary and post progress after decisions, blockers or handoffs. Before going idle, always post a final status or handoff, read/check the bus, handle new messages, and run bye {L}. If you ask the owner a question, stay available for the configured reply window (default 180 seconds); bus.py bye enforces the bounded wait. Handle any reply and continue work. After the window expires, report what is still blocked and exit; timeout never grants approval."
        ).format(name=name, L=bus.id_prefix(letter), tool=bus.TOOLS[letter], ids=", ".join(ids), show=" ".join([*ids, *also]), bus=bus.ROOT.replace("\\", "/"))
    cwd = cfg.get("cwd")
    p = bus.active_project()
    if p:
        text += (f" Project: {p.get('name', p['id'])} ({p.get('remote') or p.get('path', '')}). "
                 f"Use only these branches: {', '.join(p.get('allowed_branches') or []) or 'the one checked out'}.")
    roots = list(dict.fromkeys([*([cwd] if cwd else []), *cfg.get("edit_roots", [])]))
    scope = "; ".join(roots)
    return text + (f" Your working checkout is {cwd}." if cwd else "") + (
        f" Authorized code-edit roots for this run: {scope}. Work only within these roots and follow each folder's repository and ownership rules."
        if roots else " No code-edit root is configured; source review only.")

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

def run_env(letter, run_id, project=""):
    """Environment for a headless run. The AGENTBUS_* copies keep pre-rename agent scripts working."""
    names = {"SESSION": "cli", "AGENT": letter, "RUN_ID": run_id, "PROJECT": project or ""}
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
    exe = shutil.which(cmd[0]) or cmd[0]
    path = bus.log_file(f"{letter}.run.log")
    start = os.path.getsize(path) if os.path.exists(path) else 0
    out = open(path, "a", encoding="utf-8")
    out.write(f"\n===== {bus.now()} start for {', '.join(ids)} =====\n"); out.flush()
    try: p = subprocess.Popen([exe] + cmd[1:], cwd=acfg.get("cwd") or None, stdout=out, stderr=subprocess.STDOUT,
                              stdin=subprocess.DEVNULL, env=run_env(letter, run_id, project))
    except OSError:
        out.close(); bus.release_session(letter, run_id); raise
    bus.reserve_session(letter, run_id, "cli", p.pid)
    bus.set_status(letter, f"started by dispatcher for {', '.join(ids)}", "cli")
    log(f"started {bus.NAMES[letter]} (pid {p.pid}) for {', '.join(ids)}" + (f" [{why}]" if why else ""))
    return p, out, start

# ---------- usage limits and sign-in failures ----------
LAST_PAUSE = {}   # letter -> kind of its latest run's failure, so a limit that outlives one pause isn't announced again

def after_run(letter, start, code):
    """Look at what a finished run printed; pause the agent if its provider refused it. True if paused."""
    with open(bus.log_file(f"{letter}.run.log", create=False), "rb") as f:
        f.seek(start); text = f.read().decode("utf-8", "replace")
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

def take_lock():
    for _ in range(2):
        try: bus.wr(LOCK, str(os.getpid()), exclusive=True); return
        except FileExistsError:
            pid = bus.rd(LOCK).strip()
            if pid.isdigit() and alive(int(pid)): sys.exit("dispatcher already running")
            os.remove(LOCK)   # left over from a run that was closed
    sys.exit("could not take dispatch.lock")

RUNNING = {}
RETRY_SECONDS, MAX_TRIES = 600, 3   # same unanswered messages: wait between runs, then give up until something changes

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
                p, out, t0, start = running[letter]
                limit, killed = acfg.get("timeout_minutes", 30) * 60, False
                if p.poll() is None and time.time() - t0 > limit:
                    kill_tree(p); killed = True; log(f"{bus.NAMES[letter]} hit {limit // 60} min limit; killed")
                if p.poll() is not None:
                    bus.release_session(letter, pid=p.pid)
                    out.close(); del running[letter]; ended[letter] = time.time()
                    log(f"{bus.NAMES[letter]} exited ({p.returncode})")
                    if after_run(letter, start, 0 if killed else p.returncode): tried.pop(letter, None)   # a refused run isn't an attempt
                    elif not bus.active_session(letter): bus.set_status(letter, "idle (headless run ended)", "cli")
                continue
            if paused or not acfg.get("enabled", True): continue
            if paused_agent(letter): continue
            need = pending_for(letter, msgs)
            if not need: first_seen.pop(letter, None); blocked(letter, []); continue
            if live(letter, live_min, ended.get(letter)): continue          # an interactive session will pick it up
            ids = frozenset(m.id for m in need)
            last, tries = tried.get(letter, (None, 0))
            if ids == last:
                if tries >= MAX_TRIES:
                    if tries == MAX_TRIES:
                        log(f"{bus.NAMES[letter]} left {', '.join(sorted(ids))} unanswered after {tries} runs; not retrying")
                        tried[letter] = (ids, tries + 1)
                    continue
                if time.time() - ended.get(letter, 0) < cfg.get("retry_seconds", RETRY_SECONDS): continue
            first_seen.setdefault(letter, time.time())
            if time.time() - first_seen[letter] < debounce: continue   # batch a burst into one run
            recent = [t for t in starts.get(letter, []) if time.time() - t < 3600]
            per_hour = acfg.get("max_runs_per_hour", 12)
            if len(recent) >= per_hour:
                if recent[-1] != starts.get(f"{letter}-warned"):
                    log(f"{bus.NAMES[letter]} hourly run limit reached ({len(recent)} of {per_hour} runs in the last hour); waiting")
                    starts[f"{letter}-warned"] = recent[-1]
                continue
            if time.time() < next_check.get(letter, 0): continue
            if blocked(letter, doctor.launch_problems(acfg)): next_check[letter] = time.time() + 60; continue
            tries = tries + 1 if ids == last else 1
            if tries > 1: log(f"retrying {', '.join(sorted(ids))} for {bus.NAMES[letter]}")
            tried[letter] = (ids, tries)
            align.safe(letters=[letter], notify=False, cfg=cfg)   # start from current master
            also = [m.id for m in bus.unread(letter, msgs) if m.frm == bus.OWNER and m.id not in ids]   # always read the owner's
            why = wake_reason(letter, live_min, ended.get(letter))
            planned = (cfg.get("project") or {}).get("id", "") if isinstance(cfg.get("project"), dict) else ""
            try: p, out, start = launch(letter, [m.id for m in need], acfg, also, why, planned)
            except Switched:
                log(f"{bus.NAMES[letter]} not started: agents.json changed (project switch); planning again")
                tried.pop(letter, None); continue
            except (OSError, SystemExit) as e:
                blocked(letter, [f"could not start its command: {e}"]); next_check[letter] = time.time() + 600; continue
            running[letter] = (p, out, time.time(), start); starts[letter] = recent + [time.time()]
            first_seen.pop(letter, None)
        time.sleep(poll)

if __name__ == "__main__":
    take_lock()
    try: main()
    except KeyboardInterrupt: pass
    finally:
        for p, *_ in RUNNING.values():
            if p.poll() is None: kill_tree(p)
        if bus.rd(LOCK).strip() == str(os.getpid()): os.remove(LOCK)
