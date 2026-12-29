#!/usr/bin/env python3
"""LatchCrew bus (v7 protocol). Python 3 stdlib only. See PROTOCOL.md and V7-SPEC.md.
Every file is written by exactly one party, so nothing is ever lost to a concurrent save."""
import argparse, contextlib, fnmatch, json, ntpath, os, re, shutil, subprocess, sys, tempfile, threading, time, types, uuid
from datetime import datetime, timezone, timedelta

ROOT = os.path.dirname(os.path.abspath(__file__))
D = {k: os.path.join(ROOT, k) for k in ("msgs", "claims", "state", "tasks")}
D["logs"] = os.path.join(ROOT, "Logs")   # every log file, named so people can find it; older buses kept them in state

def log_file(name, create=True):
    """Path of a log in Logs. Writers (create=True) make the folder and move a pre-8.8 copy over from state once;
    readers (create=False) never touch the disk."""
    new, old = os.path.join(D["logs"], name), os.path.join(D["state"], name)
    if create:
        os.makedirs(D["logs"], exist_ok=True)
        if os.path.exists(old) and not os.path.exists(new):
            with contextlib.suppress(OSError): os.replace(old, new)
    return new
sys.path.append(ROOT)
import party_names
NAMES = party_names.load(ROOT)
OWNER = NAMES["R"]
TOOLS = {"A": "Claude Code", "S": "Codex", "G": "Antigravity", "P": "GitHub Copilot CLI", "X": "Grok Build", "L": "Local API",
         "R": "the human", "D": "the dispatcher"}
AGENTS = party_names.AGENTS   # every agent seat
STOCK = "".join(x for x in AGENTS if x not in party_names.EXPERIMENTAL)   # agents that count before any setup
LETTER = party_names.aliases(ROOT, NAMES)
_loaded_names = dict(NAMES)
KINDS = ("ask", "fyi", "handoff", "mini", "done", "approve")   # mini: a handoff-style report that answers a handoff; wakes nobody
LEGACY = {"open": "ask", "info": "fyi"}
HEADER = re.compile(r"^### (\w+) \| (.+?) > (.+?) \| re: (.*?) \| (.*?) \| (\w+) \| (.+)$")
ID = re.compile(r"^([A-Z])(\d+)$")
STALE = timedelta(hours=2)
ACTIONS = ("install", "merge", "push")
CHATS = ("Codex chat", "Claude Code", "Antigravity", "Claude project")
CARD_END = "<!-- end of agent card -->"
FIELDS = ("project", "attachments", "closes", "approved-by", "action", "branch", "commit", "tests", "task", "job",
          "source", "relayed-by", "scope", "quote", "where", "revokes", "session", "target", "expires", "purpose",
          "pr", "evidence", "work", "from-work", "step", "runs-on", "version")
STEP_MAX = 40                            # a handoff's short name, shown as its box in a project view
CFG = os.path.join(ROOT, "agents.json")
TASKS_JSON = os.path.join(ROOT, "tasks.json")
ARCHIVE = "_archive"                     # finished checklists are moved here by task 15

def env(name, default=""):
    """LATCHCREW_<name>, else the pre-rename AGENTBUS_<name> that older agent scripts may still set."""
    return os.environ.get("LATCHCREW_" + name) or os.environ.get("AGENTBUS_" + name) or default


# v6 message rules
HEAD_MAX = {"ask": 200}                  # first line; everything else 160
HEAD_DEFAULT = 160
BODY_MAX = 15                            # lines
EXIT_UNREAD, EXIT_TIMEOUT, EXIT_GIVE_UP = 3, 4, 5
WAIT_TOTAL_MIN = 30
SYNC_COOLDOWN = 60
FILLER = set("""noted note notes notice notices ok okay seen saw ack acked acknowledged acknowledge thanks thank you no
action actions needed need nothing to do for me from read got it will roger fine sure received the a an and all of on
sync is here this that my any required yes""".split())

def now(): return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ")
def parse_t(s):
    for f in ("%Y-%m-%d %H:%M:%SZ", "%Y-%m-%d %H:%MZ"):
        try: return datetime.strptime(s.strip(), f).replace(tzinfo=timezone.utc)
        except ValueError: pass
    return datetime.now(timezone.utc)
def ids_in(t): return [x for x in re.split(r"[,\s]+", t or "") if x and x != "-"]
def patiently(action):
    """Windows refuses to open, replace or delete a file while another process is doing so: try again."""
    for _ in range(100):
        try: return action()
        except PermissionError: time.sleep(0.02)
    return action()
def rd(p, default=""):
    def read():
        with open(p, encoding="utf-8") as f: return f.read()
    try: return patiently(read)
    except FileNotFoundError: return default
def wr(p, text, exclusive=False):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    if exclusive:
        with open(p, "x", encoding="utf-8") as f: f.write(text)
    else:
        tmp = f"{p}.{os.getpid()}.tmp"
        with open(tmp, "w", encoding="utf-8") as f: f.write(text)
        patiently(lambda: os.replace(tmp, p))
def refresh_names():
    global OWNER, _loaded_names
    saved = party_names.load(ROOT)
    if saved != _loaded_names:
        NAMES.update(saved)
        OWNER = NAMES["R"]
        LETTER.clear()
        LETTER.update(party_names.aliases(ROOT, NAMES))
        _loaded_names = saved


def sent_by(m, letter):
    """True when m comes from letter under its current name or any earlier one (names.json keeps renames)."""
    return LETTER.get(str(m.frm).casefold()) == letter

def L(x):
    """A party from its letter (the one the owner gave it, else its key) or its name, old names included."""
    refresh_names()
    x = x.strip().lstrip("@")
    if len(x) == 1 and x.isalpha():
        by_letter = {p: k for k, p in party_names.prefixes(ROOT, D["msgs"]).items()}
        if x.upper() in by_letter: return by_letter[x.upper()]
    if x.upper() in NAMES: return x.upper()
    if x.lower() in LETTER: return LETTER[x.lower()]
    sys.exit(f"unknown party {x!r}; use {', '.join(NAMES)}")

# ---------- identity (v6): a letter belongs to a folder ----------
REMOTE = False   # set when an agent identifies itself with --as from outside every agent folder

def active_project():
    """The project the agents work in now ({id, name, path, remote, allowed_branches}), or None before any is picked."""
    try:
        with open(CFG, encoding="utf-8-sig") as f: p = json.load(f).get("project")
        return p if isinstance(p, dict) and p.get("id") else None
    except (OSError, ValueError, AttributeError): return None

SCOPES = os.path.join(ROOT, "state", "project-scopes.json")   # message id -> project, set with /scope (wins over the tag)
PROJECTS = os.path.join(ROOT, "projects.json")                 # the project list the Project chip keeps

def known_projects():
    """[{id, name, path}] from the project list, plus the active project if the list lacks it."""
    try:
        with open(PROJECTS, encoding="utf-8-sig") as f: data = json.load(f)
        found = [p for p in data.get("projects", []) if isinstance(p, dict) and p.get("id")]
    except (OSError, ValueError, AttributeError): found = []
    cur = active_project()
    if cur and not any(p["id"] == cur["id"] for p in found): found.append(cur)
    return found

def find_project(name):
    """A project by id, name or folder name (case-insensitive); exits with the known names when none or several match."""
    want = str(name or "").strip()
    if not want: sys.exit("--project needs a project name")
    found = known_projects()
    by_id = [p for p in found if p["id"] == want]
    if by_id: return by_id[0]
    low = want.lower()
    hits = [p for p in found if str(p.get("name", "")).lower() == low] or \
           [p for p in found if ntpath.basename(str(p.get("path", "")).rstrip("\\/")).lower() == low]
    if len(hits) == 1: return hits[0]
    names = ", ".join(sorted({str(p.get("name") or p["id"]) for p in found})) or "none yet (add one with the Project chip)"
    if hits: sys.exit(f"{want!r} matches several projects; give its id instead: " + ", ".join(p["id"] for p in hits))
    sys.exit(f"no project called {want!r}. Known projects: {names}")

def project_label(pid):
    p = next((p for p in known_projects() if p["id"] == pid), None)
    return str((p or {}).get("name") or pid)

def resolve_project(name):
    """The id for a --project value, with a note when it isn't the active project (its work waits until it is)."""
    if not name: return None
    p = find_project(name)
    cur = active_project()
    if not cur or cur["id"] != p["id"]:
        print(f"note: tagged for {p.get('name') or p['id']}, which isn't the active project"
              + (f" ({cur.get('name') or cur['id']})" if cur else "")
              + "; it wakes nobody until that project is active", file=sys.stderr)
    return p["id"]

def project_of(m):
    """The project a message belongs to; "" for messages from before projects existed that nobody has scoped."""
    return m.fields.get("project", "")

def in_project(m, pid):
    """May this message start an agent while project pid is active? With no active project, everything may.
    Untagged messages stay visible but start nobody until /scope gives them a project: they predate projects,
    and an old ask about one repository must not run in another's checkout."""
    if not pid: return True
    return project_of(m) == pid

def scope(ids, pid):
    with file_lock("posts"):
        try: data = json.loads(rd(SCOPES) or "{}")
        except ValueError: data = {}
        data.update({i: pid for i in ids})
        wr(SCOPES, json.dumps(data, indent=1) + "\n")

def worktrees():
    """{letter: folder} from agents.json."""
    try:
        with open(CFG, encoding="utf-8-sig") as f: cfg = json.load(f)
        return {x: a["cwd"] for x, a in cfg.get("agents", {}).items() if isinstance(a, dict) and a.get("cwd")}
    except (OSError, ValueError, AttributeError): return {}
_ACTIVE = (None, STOCK)
def active_agents():
    """Letters of the agents set up and turned on in agents.json, so @all waits only on them.
    All agents when agents.json is missing, unreadable or lists none (nothing is set up to go by)."""
    global _ACTIVE
    try: st = os.stat(CFG); stamp = (st.st_mtime_ns, st.st_size)
    except OSError: return STOCK
    if _ACTIVE[0] == stamp: return _ACTIVE[1]
    try:
        with open(CFG, encoding="utf-8-sig") as f: agents = json.load(f).get("agents", {})
        found = "".join(x for x in AGENTS if isinstance(agents.get(x), dict) and agents[x].get("enabled", True) is not False)
        active = found if agents else STOCK
    except (OSError, ValueError, AttributeError): active = STOCK
    _ACTIVE = (stamp, active)
    return active
def seats():
    """Agents to list: the stock three, plus experimental ones that are set up and on."""
    return "".join(x for x in AGENTS if x in STOCK or x in active_agents())
def norm(p): return os.path.normcase(os.path.abspath(p)).rstrip("\\/")
def folder_letter(path=None):
    p, best = norm(path or os.getcwd()), None
    for x, cwd in worktrees().items():
        c = norm(cwd)
        if (p == c or p.startswith(c + os.sep)) and (not best or len(c) > len(best[1])): best = (x, c)
    return best[0] if best else None
def real_letter():
    """(letter, how) of whoever is running this command, or (None, None) outside every agent folder."""
    e = env("AGENT").strip().upper()
    if e and e in AGENTS: return e, "LATCHCREW_AGENT (headless run)"
    x = folder_letter()
    return (x, f"folder {os.getcwd()}") if x else (None, None)
def where_from(real, how):
    return f"a headless run for {NAMES[real]}" if how and how.startswith("LATCHCREW_AGENT") else os.getcwd()

def identify(x, as_=None):
    """Check that the caller may use letter x. Agents may only use their own letter; R and D only from outside them."""
    global REMOTE
    real, how = real_letter()
    if x not in AGENTS:
        if real: sys.exit(f"you are {NAMES[real]} ({id_prefix(real)}), running in {where_from(real, how)}; "
                          f"agents can't post as {NAMES[x]}")
        return x
    if as_ is not None and L(as_) != x: sys.exit(f"--as {id_prefix(L(as_))} doesn't match letter {id_prefix(x)}")
    if real and real != x:
        sys.exit(f"you are running in {where_from(real, how)}, which belongs to {NAMES[real]} ({id_prefix(real)}). "
                 f"Use {id_prefix(real)}, not {id_prefix(x)}. Check with: bus.py whoami")
    if not real:
        if as_ is None:
            sys.exit(f"{os.getcwd()} belongs to no agent. Run from your own folder, or, if you really are {NAMES[x]} "
                     f"working from elsewhere (e.g. the Claude project chat), add --as {id_prefix(x)}. Check with: bus.py whoami")
        REMOTE = True
    guard_session(x)
    return x

def me(a, attr="who"):
    """The caller's letter for commands where the letter is optional (check, wait, whoami, install-check)."""
    given = getattr(a, attr, None)
    if given: return identify(L(given), getattr(a, "as_", None))
    real, _ = real_letter()
    if real: return identify(real, getattr(a, "as_", None))
    if getattr(a, "as_", None): return identify(L(a.as_), a.as_)
    sys.exit(f"{os.getcwd()} belongs to no agent: give your letter (and --as <letter> from outside your folder)")

def session():
    """cli = headless run (dispatch.py sets this); remote = an agent using --as from outside its folder; ide = otherwise."""
    declared = env("SESSION").strip().lower()
    if declared in ("cli", "remote", "ide"): return declared
    return "remote" if REMOTE else "ide"

def set_status(letter, text, kind=None):
    wr(os.path.join(D["state"], f"{letter}.status"), f"{now()} | {f'[{kind}] ' if kind else ''}{text}\n")
    wr(os.path.join(D["state"], f"{letter}.posted"), str(time.time()))
SESSION_LEASE_SECONDS = 1800


def active_session(letter):
    """A per-agent reservation, independent of shared presence/offline markers."""
    try:
        record = json.loads(rd(os.path.join(D["state"], f"{letter}.session.json"), "{}"))
        if record.get("id") and float(record.get("expires", 0)) > time.time(): return record
    except (ValueError, TypeError, AttributeError): pass
    return None


def reserve_session(letter, run_id=None, kind=None, pid=None):
    run_id = run_id or RUN_ID
    with file_lock(f"session-{letter}"):
        current = active_session(letter)
        if current and current["id"] != run_id:
            raise SystemExit(f"{NAMES[letter]} already has active {current.get('kind', 'agent')} session {current['id']}. "
                             "Do not edit or start another run; wait for that session to sign off or its reservation to expire.")
        record = {"id": run_id, "kind": kind or session(), "expires": time.time() + SESSION_LEASE_SECONDS,
                  "pid": pid if pid is not None else (current or {}).get("pid")}
        wr(os.path.join(D["state"], f"{letter}.session.json"), json.dumps(record) + "\n")
    return record


def guard_session(letter):
    if letter in AGENTS and active_session(letter): reserve_session(letter)


def release_session(letter, run_id=None, pid=None):
    with file_lock(f"session-{letter}"):
        current = active_session(letter)
        if not current: return
        if pid is not None:
            if current.get("pid") != pid: return
        elif current["id"] != (run_id or RUN_ID):
            raise SystemExit("Cannot sign off another session")
        os.remove(os.path.join(D["state"], f"{letter}.session.json"))


def touch(letter):  # presence: last time this party used the bus
    wr(os.path.join(D["state"], f"{letter}.seen"), now() + "\n")
    try: os.remove(os.path.join(D["state"], f"{letter}.offline"))
    except FileNotFoundError: pass
def working(letter):  # real work clears the finished mark
    try: os.remove(os.path.join(D["state"], f"{letter}.finished"))
    except FileNotFoundError: pass
def finish(letter, why):
    wr(os.path.join(D["state"], f"{letter}.finished"), f"{now()} | {why}\n")
def finished(letter):
    s = rd(os.path.join(D["state"], f"{letter}.finished")).strip()
    return s or None

# ---------- attachments (media in messages) ----------
ATTACH_DIR = os.path.join(ROOT, "attachments")
ATTACH_MAX_FILES, ATTACH_MAX_BYTES, ATTACH_MAX_TOTAL = 5, 10 * 1024 * 1024, 25 * 1024 * 1024
ATTACH_KINDS = {   # extension -> what it is. Anything not listed (programs, scripts, shortcuts) is refused.
    **dict.fromkeys(("png", "jpg", "jpeg", "gif", "webp", "bmp"), "image"),
    **dict.fromkeys(("mp3", "wav", "m4a", "ogg", "flac", "aac", "opus"), "audio"),
    **dict.fromkeys(("mp4", "webm", "mov", "mkv"), "video"),
    **dict.fromkeys(("pdf", "txt", "md", "csv", "json", "log", "docx", "xlsx", "pptx", "zip"), "file"),
}
_pending = threading.local()

@contextlib.contextmanager
def with_attachments(paths):
    """Files the next message posted in this thread carries (the desktop app's attach button uses this)."""
    _pending.paths = list(paths or [])
    try: yield
    finally: _pending.paths = []

def kind_of(name):
    return ATTACH_KINDS.get(name.rsplit(".", 1)[-1].lower()) if "." in name else None

def safe_name(name, taken):
    stem, dot, ext = os.path.basename(name).rpartition(".")
    stem = re.sub(r"[^A-Za-z0-9._ -]", "_", stem).strip(" .") or "file"
    out, n = f"{stem[:60]}.{ext.lower()}", 2
    while out.lower() in taken: out, n = f"{stem[:56]}-{n}.{ext.lower()}", n + 1
    return out

def stage_attachments(paths):
    """Check the files and copy them to a temporary folder; returns (names, folder). Exits with what is wrong."""
    paths = [str(p) for p in paths if str(p).strip()]
    if len(paths) > ATTACH_MAX_FILES: sys.exit(f"too many attachments: {len(paths)} (max {ATTACH_MAX_FILES} per message)")
    stage = tempfile.mkdtemp(prefix=".stage-", dir=_mkdir(ATTACH_DIR))
    names, total = [], 0
    try:
        for p in paths:
            if not os.path.isfile(p): sys.exit(f"attachment not found: {p}")
            size = os.path.getsize(p); total += size
            if kind_of(p) is None: sys.exit(f"attachment type not allowed: {os.path.basename(p)} (images, audio, video, PDF, text and Office files, zip)")
            if size > ATTACH_MAX_BYTES: sys.exit(f"attachment too big: {os.path.basename(p)} is {size // 1048576} MB (max {ATTACH_MAX_BYTES // 1048576} MB)")
            if total > ATTACH_MAX_TOTAL: sys.exit(f"attachments total over {ATTACH_MAX_TOTAL // 1048576} MB")
            name = safe_name(p, {n.lower() for n in names}); shutil.copyfile(p, os.path.join(stage, name)); names.append(name)
    except BaseException:
        shutil.rmtree(stage, ignore_errors=True); raise
    return names, stage

def _mkdir(p): os.makedirs(p, exist_ok=True); return p

def attachments_of(m):
    """Names of the files a message carries (as written in its header; the files live in attachments/<id>/)."""
    return [n.strip() for n in (m.fields.get("attachments") or "").split(",") if n.strip()]

def attachment_path(mid, name):
    """Full path of one attachment, or None if the message doesn't carry it or the file is gone."""
    if not re.fullmatch(r"[A-Za-z]\d+", mid or "") or os.path.basename(name) != name: return None
    p = os.path.join(ATTACH_DIR, mid, name)
    return p if os.path.isfile(p) else None

# ---------- messages ----------
def load():
    refresh_names()
    out = []

    def current_name(name):
        name = name.strip()
        key = LETTER.get(name.casefold())
        return NAMES[key] if key else name
    for f in sorted(os.listdir(D["msgs"])) if os.path.isdir(D["msgs"]) else []:
        if not f.endswith(".md"): continue
        text = rd(os.path.join(D["msgs"], f)); lines = text.splitlines()
        m = HEADER.match(lines[0]) if lines else None
        if not m: print(f"warning: {f}: bad header", file=sys.stderr); continue
        mid, frm, to, re_, topic, kind, when = m.groups()
        kind = LEGACY.get(kind, kind)
        fields = {}
        for ln in lines[1:]:
            if not ln.strip(): break
            k, sep, v = ln.partition(":")
            if sep and k.strip().lower() in FIELDS:
                fields[k.strip().lower()] = v.strip()
        if fields.get("relayed-by"):
            fields["relayed-by"] = current_name(fields["relayed-by"])
        out.append(types.SimpleNamespace(id=mid, frm=current_name(frm), to=[current_name(t) for t in to.split(",")],
            re=ids_in(re_), topic=topic.strip(), kind=kind, when=when.strip(), t=parse_t(when),
            closes=ids_in(fields.get("closes")), fields=fields, text=text,
            mtime=os.path.getmtime(os.path.join(D["msgs"], f)),
            first=lines[1] if len(lines) > 1 else ""))
    try: scoped = json.loads(rd(SCOPES) or "{}")
    except ValueError: scoped = {}
    for m in out:
        if scoped.get(m.id): m.fields["project"] = scoped[m.id]   # /scope can also move a mis-tagged message
    out.sort(key=lambda m: (m.t, m.mtime, m.id))
    return out

def addressees(m):
    """Letters an ask waits on: the named parties, or every set-up agent but the sender for 'all'."""
    if "all" in [t.lower() for t in m.to]: return [x for x in active_agents() if NAMES[x] != m.frm]
    return [LETTER[n.lower()] for n in m.to if n.lower() in LETTER]


def assignment_problem(kind, recipients, fields):
    """Group delivery must be intentional before it can start work."""
    named = {name.casefold() for name in recipients}
    if len(named) <= 1 and "all" not in named:
        return None
    if kind == "ask" and fields.get("purpose") != "shared" and not fields.get("job"):
        return "Name one recipient for an ask. For a group question, use /ask-all in the console or post --ask with --shared."
    if kind == "handoff" and fields.get("purpose") != "review":
        return "Name one recipient for a work handoff. For a group review, use handoff --review."
    return None


def open_asks(msgs):
    """Asks still open, each with m.waiting = letters that haven't closed it. An ask to several agents
    stays open for each one until it closes it; the sender or the owner closing it closes it for everyone."""
    closers = {}
    for m in msgs:
        for c in m.closes: closers.setdefault(c, set()).add(m.frm)
    out = []
    for m in msgs:
        if m.kind != "ask": continue
        by = closers.get(m.id, set())
        if OWNER in by or m.frm in by: continue
        m.waiting = [x for x in addressees(m) if NAMES[x] not in by]
        if m.waiting: out.append(m)
    return out

# ---------- Needs you (v6.1): what each item needs, its history, acknowledged doctor warnings ----------
def acks():
    """Doctor warnings the owner acknowledged (/ack <text>): one match text per line of state/doctor.ack."""
    return [l.strip() for l in rd(os.path.join(D["state"], "doctor.ack")).splitlines() if l.strip()]
def acked(line): return any(a.lower() in line.lower() for a in acks())

def asks_to_owner(x, msgs):
    """Open asks agent x sent to the owner: a message from the owner to x answers (and closes) them."""
    return [m.id for m in open_asks(msgs) if "R" in m.waiting and sent_by(m, x)]

def links(m):
    return set(m.re) | set(m.closes) | set(ids_in(m.fields.get("approved-by"))) | set(ids_in(m.fields.get("revokes")))

def history(i, msgs):
    """Every message tied to i, oldest first: what it replies to (upward), what replies to, closes or cites it
    (downward), repeated a few hops, plus the other messages of the same task run (job)."""
    by = {m.id: m for m in msgs}
    if i not in by: return []
    got = {i}
    for _ in range(4):
        more = set()
        for m in msgs:
            ln = links(m) & by.keys()
            if m.id in got: more |= ln
            elif ln & got: more.add(m.id)
        if more <= got: break
        got |= more
        if len(got) > 40: break
    job = by[i].fields.get("job")
    if job: got |= {m.id for m in msgs if m.fields.get("job") == job and abs((m.t - by[i].t).total_seconds()) < 3600}
    return [m for m in msgs if m.id in got]

def log_lines(ids, limit=12):
    """Dispatcher and align lines that name any of ids."""
    pat = re.compile(r"\b(" + "|".join(map(re.escape, ids)) + r")\b") if ids else None
    out = [l for l in rd(log_file("dispatch.log", create=False)).splitlines() if pat and pat.search(l)]
    return out[-limit:]

def needs(m, msgs):
    """(who must act, why it is still open, [(button label, command for the input line)]) for an open item."""
    op = {o.id: o for o in open_asks(msgs)}
    if m.id not in op: return "nobody", "closed", []
    if assignment_problem(m.kind, m.to, m.fields):
        return OWNER, "This ask needs one recipient before it can start an agent.", [("Close", f"/close {m.id}")]
    w = op[m.id].waiting
    if m.frm == "Dispatcher":
        x = w[0] if w else "A"; n = NAMES[x].lower()
        return (f"{NAMES[x]} (or you)", "align asks for a PR; it closes when the agent answers or you close it",
                [("Close", f"/close {m.id}"), (f"Remind {NAMES[x]}", f"@{n} please answer {m.id}")])
    if "R" in w:
        x = LETTER.get(m.frm.lower()); n = m.frm.lower()
        why = "an agent asked you; reply to this ask explicitly or close it"
        btn = [("Reply", f"/reply {m.id} "), ("Close", f"/close {m.id}")]
        if re.search(r"\bapprov", m.first, re.I): btn.insert(0, ("Approve", f"/approve @{n} "))
        return f"you ({OWNER})", why, btn
    names = ", ".join(NAMES[x] for x in w)
    return (names, f"waiting for {names} to post with --closes {m.id}",
            [(f"Remind {NAMES[x]}", f"@{NAMES[x].lower()} please answer {m.id}") for x in w] + [("Close", f"/close {m.id}")])

def for_me(m, letter):
    to_all = "all" in [t.lower() for t in m.to] and (letter not in AGENTS or letter in active_agents())
    return m.frm != NAMES[letter] and (NAMES[letter] in m.to or to_all)

# ---------- approvals ----------
def revoked_ids(msgs): return {i for m in msgs if sent_by(m, "R") for i in ids_in(m.fields.get("revokes"))}
def approval_problem(i, action, msgs, letter=None, target=None):
    """Why approval i doesn't cover this action (for this agent), or None if it does. What counts is who posted it,
    not its source field: only the owner's own posts cover merges and pushes; one relayed by an agent covers device installs.
    v6: it must name the agent that cites it, and an approval whose text starts with an action covers only that action."""
    m = next((m for m in msgs if m.id == i), None)
    if not m or m.kind != "approve": return f"{i} is not an approval"
    if i in revoked_ids(msgs): return f"{i} was revoked by {OWNER}"
    if m.frm != OWNER and action != "install":
        return f"{i} was given in chat, which covers device installs only; {action} needs {OWNER}'s /approve on the bus"
    if letter and letter in AGENTS:
        named = NAMES[letter] in m.to if sent_by(m, "R") else m.fields.get("relayed-by") == NAMES[letter]
        if not named:
            return (f"{i} is addressed to {', '.join(m.to)}, not {NAMES[letter]}; "
                    f"{OWNER} must /approve @{NAMES[letter].lower()}")
    given = m.fields.get("action")
    if given != action: return f"{i} approves {given or 'no action'}, not {action}"
    if not target or not m.fields.get("target"): return f"{i} requires an explicit target"
    if canonical_target(target) != canonical_target(m.fields["target"]): return f"{i} target does not match {target}"
    try: expires = datetime.strptime(m.fields["expires"], "%Y-%m-%d %H:%M:%SZ").replace(tzinfo=timezone.utc)
    except (KeyError, ValueError): return f"{i} has no valid expiry"
    if datetime.now(timezone.utc) >= expires: return f"{i} expired"
    if os.path.exists(os.path.join(D["state"], "approval-uses", i + ".json")) or any(i in ids_in(n.fields.get("approved-by")) for n in msgs):
        return f"{i} already used"
    return None


def consume_approval(i, action, target, letter):
    """Reserve an approval before an action, atomically across cooperating callers."""
    with file_lock("posts"):
        problem = approval_problem(i, action, load(), letter, target)
        if problem: sys.exit(problem)
        wr(os.path.join(D["state"], "approval-uses", i + ".json"),
           json.dumps({"action": action, "target": target, "letter": letter, "when": now()}), exclusive=True)


def canonical_target(target):
    return " ".join(target.split()).casefold()


def approval_fields(line, extra=None):
    """Validate a scoped approval and return its header fields for console/CLI callers."""
    fields = dict(extra or {})
    action, _, target = line.strip().partition(" ")
    if action.lower() not in ACTIONS or not target.strip():
        sys.exit("approval must start with install|merge|push and name a target (PR, commit or device scope)")
    if canonical_target(target) in ("it", "this", "that", "all", "everything"):
        sys.exit("approval needs a concrete target (PR, commit or device scope)")
    if fields.get("action") and fields["action"] != action.lower(): sys.exit("approval action conflicts with text")
    if fields.get("target") and canonical_target(fields["target"]) != canonical_target(target):
        sys.exit("approval target conflicts with text")
    fields.update(action=action.lower(), target=target.strip())
    try:
        cfg = json.loads(rd(CFG, "{}"))
        hours = cfg.get("approval_hours", 24)
        if isinstance(hours, bool) or not isinstance(hours, (int, float)) or hours <= 0: raise ValueError()
        maximum = datetime.now(timezone.utc) + timedelta(hours=hours)
        expiry = datetime.strptime(fields["expires"], "%Y-%m-%d %H:%M:%SZ").replace(tzinfo=timezone.utc) if fields.get("expires") else maximum
        if expiry <= datetime.now(timezone.utc) or expiry > maximum: raise ValueError()
    except (ValueError, TypeError, OverflowError): sys.exit("invalid approval expiry or approval_hours (default 24)")
    fields["expires"] = expiry.strftime("%Y-%m-%d %H:%M:%SZ")
    return fields


def lock_owner(path):
    """The process id a lock file names, or None if its content can't be read as a lock."""
    try: pid = json.loads(rd(path))["pid"]
    except (ValueError, KeyError, TypeError): return None
    return pid if type(pid) is int and pid > 0 else None


@contextlib.contextmanager
def file_lock(name, timeout=10, stale=120):
    """Serialize cooperating processes. Recover old locks only after their owner has exited."""
    path = os.path.join(D["state"], name + ".lock")
    os.makedirs(D["state"], exist_ok=True)
    token = uuid.uuid4().hex
    deadline = time.monotonic() + timeout
    while True:
        try:
            wr(path, json.dumps({"pid": os.getpid(), "token": token}), exclusive=True)
            break
        except PermissionError:   # the holder is deleting it at this instant
            if time.monotonic() >= deadline: raise
            time.sleep(0.05)
        except FileExistsError:
            try:
                with recovery_lock(path + ".reaper"):
                    age = time.time() - os.path.getmtime(path)
                    pid = lock_owner(path)
                    import dispatch
                    # An owner writes its details straight after creating the file, so a lock that is still unreadable
                    # this long after was left by a crash.
                    if age > stale and (pid is None or not dispatch.alive(pid)):
                        os.remove(path)
                        continue
            except FileNotFoundError: continue
            except BlockingIOError: pass   # another process is checking it
            if time.monotonic() >= deadline: sys.exit(f"timed out waiting for {name} lock")
            time.sleep(0.05)
    try: yield
    finally:
        try:
            if json.loads(rd(path)).get("token") == token: patiently(lambda: os.remove(path))
        except FileNotFoundError: pass


@contextlib.contextmanager
def recovery_lock(path):
    """Kernel-owned guard serializes stale-lock recovery; process exit releases it."""
    with open(path, "a+b") as handle:
        if os.name == "nt":
            import msvcrt
            if os.path.getsize(path) == 0: handle.write(b"0"); handle.flush()
            handle.seek(0)
            try: msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError: raise BlockingIOError("another process is recovering the lock")
            try: yield
            finally:
                handle.seek(0); msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX)
            try: yield
            finally: fcntl.flock(handle, fcntl.LOCK_UN)

def devices_claim():
    return next((c for c in claim_list() if c.slug == "devices"), None)

# ---------- pauses (written by dispatch.py or by solo mode; deleted by them or by /resume) ----------
def pause_of(letter):
    try: return json.loads(rd(os.path.join(D["state"], f"{letter}.pause")) or "null")
    except ValueError: return None
def resume(letter):
    """Let the dispatcher start this agent again. True if it was paused."""
    try: os.remove(os.path.join(D["state"], f"{letter}.pause"))
    except FileNotFoundError: return False
    set_status(letter, f"resumed by {OWNER}")
    return True
def mark_limited(letter, minutes=60, by="R", reason=""):
    """A manual 'limited' marker for an agent whose own CLI hit its usage limit (an interactive session the dispatcher
    can't see). The dispatcher won't start it until the time passes or /resume. It doesn't stop the CLI or read its quota."""
    until = time.time() + max(1, float(minutes)) * 60
    why = reason or f"marked limited by {NAMES[by]}"
    wr(os.path.join(D["state"], f"{letter}.pause"),
       json.dumps({"kind": "limit", "until": until, "reason": why[:300], "manual": True}) + "\n")
    set_status(letter, f"limited (marked by {NAMES[by]}); not started until {datetime.fromtimestamp(until):%H:%M}")
    return until

RUN_ID = env("RUN_ID") or uuid.uuid4().hex


def _receipt_store():
    from receipt_store import ReceiptStore
    return ReceiptStore(D["state"], file_lock)


def read_receipts(letter=None, ids=None):
    return _receipt_store().reads(letter, ids)


def receipts_for(mid):
    return read_receipts(ids=[mid])


def read_ids(letter):
    return {r["id"] for r in read_receipts(letter)}


def mark_read(letter, ids, how="show", session_id=None, session_kind=None, visible=False):
    if letter == "R" and not visible: return
    if how not in ("show", "inbox", "post", "console", "legacy"): raise ValueError("invalid receipt source")
    records = [{"id": mid, "letter": letter, "session_id": session_id or RUN_ID,
                "session_kind": session_kind or session(), "time": now(), "how": how} for mid in dict.fromkeys(ids)]
    _receipt_store().append("read", records)


def taken_ids(letter):
    return _receipt_store().taken(letter)


def mark_taken(letter, ids, session_id=None, session_kind=None):
    msgs = load()
    by_id = {m.id: m for m in msgs}
    scope = dispatch_scope(letter, msgs)
    for mid in ids:
        m = by_id.get(mid)
        if not m or not for_me(m, letter) or m.kind not in ("handoff", "approve", "ask"):
            raise ValueError(f"{mid} is not an actionable message addressed to {NAMES[letter]}")
        if scope is not None and mid not in scope:
            raise ValueError(f"{mid} is outside this dispatched run. Leave it for a later run.")
        if problem := assignment_problem(m.kind, m.to, m.fields):
            raise ValueError(f"{mid}: {problem}")
    _receipt_store().append("taken", [{"id": mid, "letter": letter, "session_id": session_id or RUN_ID,
        "session_kind": session_kind or session(), "time": now(), "how": "take"} for mid in dict.fromkeys(ids)])


def c_take(a):
    x = identify(L(a.who), a.as_)
    try: mark_taken(x, a.ids)
    except ValueError as error: sys.exit(str(error))
    touch(x); working(x); print("taken: " + " ".join(a.ids))


# ---------- work tags: which piece of work a message belongs to ----------
def work_of(mid, by_id):
    """The work a message belongs to, or "": its tag; else, for messages from before tags, the thread it answers.
    A handoff is its own work, and so is an ask that answers nothing."""
    seen, pending = set(), [mid]
    while pending:
        m = by_id.get(pending.pop(0))
        if not m or m.id in seen: continue
        seen.add(m.id)
        if m.fields.get("work"): return m.fields["work"]
        if m.kind == "handoff": return m.id
        parents = [i for i in (*m.re, *m.closes) if i in by_id]
        if m.kind == "ask" and not parents: return m.id
        pending += parents
    return ""

def resolved_ids():
    """Messages of the work items the owner marked released, not pursuing or informational."""
    try:
        records = json.loads(rd(os.path.join(D["state"], "work-resolutions.json"), "{}"))
        return {mid for record in records.values() if isinstance(record, dict)
                and record.get("outcome") in ("released", "not_pursuing", "informational")
                for mid in record.get("messageIds", [])} if isinstance(records, dict) else set()
    except (ValueError, TypeError): return set()

def open_work(letter, msgs):
    """Handoffs an agent took that no mini of its own and no decision of the owner has ended: this session's, else
    those taken in the last day."""
    by_id = {m.id: m for m in msgs}
    answered = resolved_ids() | {i for m in msgs if m.kind == "mini" and sent_by(m, letter) for i in m.re}
    rows = [r for r in _receipt_store().takes(letter)
            if r["id"] in by_id and by_id[r["id"]].kind == "handoff" and r["id"] not in answered]
    mine = [r for r in rows if r["session_id"] == RUN_ID]
    since = datetime.now(timezone.utc) - timedelta(days=1)
    return list(dict.fromkeys(r["id"] for r in mine or [r for r in rows if r["time"] and parse_t(r["time"]) >= since]))

def explicit_work(text, by_id):
    """The work named with --work: any message of it will do."""
    if text not in by_id: sys.exit(f"--work {text}: no such message. Name the handoff or ask this belongs to, or none")
    found = work_of(text, by_id)
    if not found: sys.exit(f"--work {text}: that message belongs to no work. Name the handoff or ask it is about")
    return found

def find_work(letter, re_, closes, msgs, project):
    """(work, candidates) for a message that names no work. Only facts count: the thread it answers, else the one
    handoff its sender has open. Several possibilities give no tag, never a guess."""
    by_id = {m.id: m for m in msgs}
    linked = [i for i in dict.fromkeys(ids_in(re_) + ids_in(closes)) if i in by_id]
    if linked: found = [w for w in dict.fromkeys(work_of(i, by_id) for i in linked) if w]
    elif letter in AGENTS: found = open_work(letter, msgs)
    else: found = []
    if project: found = [w for w in found if w in by_id and project_of(by_id[w]) in ("", project)]
    return (found[0] if len(found) == 1 else ""), found


def reply_children(msgs):
    children = {}
    for message in msgs:
        for parent in (*message.re, *message.closes):
            children.setdefault(parent, []).append(message.id)
    return children


def reply_scope(roots, children):
    scope = set(roots)
    pending = list(scope)
    while pending:
        for child in children.get(pending.pop(), ()):
            if child not in scope:
                scope.add(child)
                pending.append(child)
    return scope


def dispatch_scope(letter, msgs):
    """Assigned headless messages and this run's ask threads. Interactive sessions see the full inbox."""
    assigned = set(ids_in(env("DISPATCH_IDS")))
    started = env("DISPATCH_STARTED")
    if not assigned or not started or session() != "cli" or env("AGENT") != letter:
        return None
    roots = assigned | {m.id for m in msgs if m.kind == "ask" and sent_by(m, letter)
                        and m.t >= parse_t(started) and in_project(m, env("PROJECT"))}
    return reply_scope(roots, reply_children(msgs))


def unread(letter, msgs=None):
    msgs = msgs if msgs is not None else load()
    seen = read_ids(letter)
    scope = dispatch_scope(letter, msgs)
    return [m for m in msgs if for_me(m, letter) and m.id not in seen and (scope is None or m.id in scope)]
def blocking_unread(letter, msgs):
    """What a post reports as unread: in a headless run only asks, handoffs, approvals and the owner's messages."""
    pending = unread(letter, msgs)
    if session() == "cli": pending = [m for m in pending if m.kind in ("ask", "handoff", "approve") or sent_by(m, "R")]
    return pending

def id_prefix(letter):
    """Prefix used for new messages. Historical IDs remain exactly as written."""
    return party_names.prefixes(ROOT, D["msgs"])[letter]

def next_id(letter):
    prefix = id_prefix(letter)
    nums = [int(ID.match(f[:-3]).group(2)) for f in os.listdir(D["msgs"])
            if f.endswith(".md") and ID.match(f[:-3]) and f[0] == prefix]
    return f"{prefix}{max(nums, default=0) + 1}"

def no_content(line):
    words = re.findall(r"[a-z]+", re.sub(r"\b[A-Z]\d+\b", " ", line).lower())
    return not words or all(w in FILLER for w in words)
def is_stop(line): return line.strip().strip(".!").upper() == "STOP"

def split_line(line, body):
    """A first line with line breaks keeps its first line as the header; the rest joins the body."""
    parts = (line or "").strip().splitlines() or [""]
    if re.fullmatch(r"`{3,}[a-zA-Z0-9_+-]*", parts[0].strip()):
        return "Code snippet", "\n".join(x for x in ((line or "").strip(), (body or "").strip()) if x)
    rest = "\n".join(parts[1:]).strip()
    return parts[0].strip(), "\n".join(x for x in (rest, (body or "").strip()) if x)

def check_closes(letter, closes, msgs):
    """--closes takes open asks only: addressed to you, or sent by you (the owner may close any open ask).
    Returns the ids to record. The owner and the dispatcher silently skip asks that are already closed."""
    bad, keep, opened = [], [], {m.id: m for m in open_asks(msgs)}
    byid = {m.id: m for m in msgs}
    for i in ids_in(closes):
        m = byid.get(i)
        if not m: bad.append(f"{i} doesn't exist")
        elif m.kind != "ask": bad.append(f"{i} is {'an' if m.kind[0] in 'aeiou' else 'a'} {m.kind}, not an ask (nothing to close)")
        elif i not in opened:
            if letter not in "RD": bad.append(f"{i} is already closed")
            continue
        elif letter in "RD": keep.append(i); continue
        elif m.frm != NAMES[letter] and letter not in opened[i].waiting:
            bad.append(f"{i} isn't addressed to {NAMES[letter]}" if letter not in addressees(m) else f"{i} is already closed for {NAMES[letter]}")
        else: keep.append(i)
    if bad: sys.exit("--closes refused: " + "; ".join(bad))
    return " ".join(keep)

def mini_problem(letter, re_, msgs):
    """A mini handoff must answer a handoff addressed to its poster (the owner may answer any). Exits if not."""
    by_id = {m.id: m for m in msgs}
    hs = [by_id[i] for i in ids_in(re_ or "") if i in by_id and by_id[i].kind == "handoff"]
    if not hs: sys.exit("a mini handoff answers a handoff: name it (bus.py mini <L> <handoff id> ...). Use handoff for new work.")
    if letter != "R" and not any(for_me(h, letter) for h in hs):
        sys.exit(f"a mini handoff answers a handoff sent to you; {', '.join(h.id for h in hs)} wasn't sent to {NAMES[letter]}")
    return hs[0]

def mini_recipients(letter, h):
    """The handoff's other recipients plus its sender, as a 'to' value."""
    names = [NAMES[x] for x in addressees(h) if x != letter] + ([h.frm] if h.frm != NAMES[letter] else [])
    return ", ".join(dict.fromkeys(names)) or h.frm

def post(*args, **kwargs):
    # The approval validation and its usage record must be one transaction.
    with file_lock("posts"):
        return _post(*args, **kwargs)


def _post(letter, to, kind, line, topic="-", re_=None, closes=None, body="", extra=None, force=False, chat=False, attach=None):
    """Write one message; returns its id (None when STOP only marked the agent finished).
    Callers that are agents should then look at blocking_unread(); post itself never refuses for unread messages."""
    if kind not in KINDS: sys.exit(f"kind must be one of {KINDS}")
    agent = letter in AGENTS
    if kind == "approve" and letter != "R" and not (chat and agent):
        sys.exit(f"only {OWNER} can post approve (an approval from chat: approve-from-chat)")
    line, body = split_line(line, body)
    if any("\n" in str(v) or "\r" in str(v) for v in (to, topic, re_, closes) if v):
        sys.exit("message header values must be single-line")
    if agent and is_stop(line):
        idle_check(letter)
        finish(letter, "STOP"); touch(letter)
        print(f"{NAMES[letter]} marked finished (STOP is a state in v6, not a message)")
        return None
    msgs = load()
    if agent:
        cap = HEAD_MAX.get(kind, HEAD_DEFAULT)
        if len(line) > cap:
            sys.exit(f"too long: the first line is {len(line)} characters (max {cap} for {kind}). One fact or request per "
                     f"message: split it (several --{kind} flags, or '---' between parts) and put detail in --body.")
        if body and len(body.splitlines()) > BODY_MAX:
            sys.exit(f"body too long: {len(body.splitlines())} lines (max {BODY_MAX}). Split it, or link a file.")
        if kind == "fyi" and not force and no_content(line):
            sys.exit("not posted: an FYI needs content. Acknowledgements ('noted', 'ok', 'seen', 'no action') aren't "
                     "messages: FYIs never need a reply, and reading is recorded already. (--force to post anyway)")
    if not line: sys.exit("empty message")
    if closes: closes = check_closes(letter, closes, msgs)
    if kind == "mini": mini_problem(letter, re_, msgs)
    if kind == "approve" and letter == "R":
        targets = [t.strip() for t in to.split(",") if t.strip()]
        if len(targets) != 1 or targets[0].lower() == "all" or L(targets[0]) not in AGENTS:
            sys.exit(f"an approval names exactly one agent: /approve @{NAMES['S'].lower()} install build 12 on my phone")
    extra = {k: v for k, v in (extra or {}).items() if k != "project" or v}
    recipients = ["all" if t.strip().lower() == "all" else NAMES[L(t)] for t in to.split(",")]
    if problem := assignment_problem(kind, recipients, extra):
        sys.exit(problem)
    by_id = {m.id: m for m in msgs}
    asked = extra.pop("work", None)
    named = explicit_work(asked, by_id) if asked and asked != "none" else ""
    pinned_project = extra.get("project") or (env("PROJECT") if agent else "")
    if named and pinned_project and project_of(by_id.get(named) or by_id[asked]) not in ("", pinned_project):
        sys.exit(f"--work {asked} belongs to another project ({project_label(project_of(by_id.get(named) or by_id[asked]))}). "
                 "Add --project with that project's name, or name work in this one")
    # New work goes to the active project: an open handoff from another project must not pull it there unnoticed.
    unlinked = kind == "handoff" and not re_ and not closes
    within = pinned_project or ((active_project() or {}).get("id", "") if unlinked else "")
    work, choices = (named, []) if asked else find_work(letter, re_, closes, msgs, within)
    if extra.get("step"):
        if kind != "handoff": sys.exit("only a handoff has a step name")
        if len(extra["step"]) > STEP_MAX: sys.exit(f"--step is {len(extra['step'])} characters (max {STEP_MAX})")
    if not extra.get("project"):
        # Scope the message: an explicit --project (set by the caller) wins; else the poster's pinned run, else the
        # thread it answers, else the work it is tagged with, else the active project.
        parent = next((m for m in msgs if m.id in ids_in(re_ or "")), None) if re_ else None
        pinned = env("PROJECT") if agent else ""
        current = active_project()
        extra = {"project": pinned or (project_of(parent) if parent else "")
                 or (project_of(by_id[work]) if work in by_id else "") or (current or {}).get("id", ""), **extra}
    if isinstance(extra.get("evidence"), dict):
        if not extra.get("project"):
            sys.exit("--evidence needs a project scope")
        extra["evidence"] = json.dumps({**extra["evidence"], "project": extra["project"]}, separators=(",", ":"))
    if attach is None: attach, _pending.paths = getattr(_pending, "paths", []), []
    staged = stage_attachments(attach) if attach else None
    if staged: extra["attachments"] = ", ".join(staged[0])
    if any("\n" in str(v) or "\r" in str(v) for v in extra.values() if v):
        sys.exit("metadata values must be single-line")
    if kind == "approve": extra = approval_fields(line, extra)
    if extra.get("approved-by"):
        action = extra.get("action") or "merge"
        if action not in ACTIONS: sys.exit(f"action must be one of {ACTIONS}")
        extra["action"] = action
        bad = [p for p in (approval_problem(i, action, msgs, letter, extra.get("target")) for i in ids_in(extra["approved-by"])) if p]
        if action == "install" and agent:
            c = devices_claim()
            if not c or c.owner != NAMES[letter]:
                bad.append("device installs need the devices claim first: bus.py claim <L> devices"
                           + (f" (held by {c.owner})" if c else ""))
        if bad: sys.exit("approved-by refused: " + "; ".join(bad))
    elif kind != "approve": extra.pop("action", None)
    if kind == "approve" and letter == "R" and not extra.get("action"):
        w = line.split()[0].lower() if line.split() else ""
        if w in ACTIONS: extra["action"] = w
    to = ", ".join(dict.fromkeys(recipients))
    label = {"ask": "ASK", "approve": "APPROVE", "done": "DONE", "handoff": "HANDOFF", "mini": "MINI HANDOFF"}.get(kind, "FYI")
    os.makedirs(D["msgs"], exist_ok=True)
    for _ in range(50):
        mid = next_id(letter)
        # A handoff starts work of its own and records the work it came from; an ask outside any work starts its own.
        if kind == "handoff": extra.update({"work": mid, "from-work": work})
        else: extra["work"] = work or (mid if kind == "ask" else "")
        lines = [f"### {mid} | {NAMES[letter]} > {to} | re: {re_ or '-'} | {topic} | {kind} | {now()}",
                 f"{label}: {line}"]
        if closes: lines.append(f"closes: {closes}")
        lines += [f"{k}: {v}" for k, v in extra.items() if v]
        if agent: lines.append(f"session: {session()}")
        text = "\n".join(lines) + "\n\n" + (body.strip() + "\n" if body and body.strip() else "")
        try: wr(os.path.join(D["msgs"], mid + ".md"), text, exclusive=True); break
        except FileExistsError: continue
    else:
        if staged: shutil.rmtree(staged[1], ignore_errors=True)
        sys.exit("could not allocate an id")
    if staged:
        try: os.replace(staged[1], os.path.join(ATTACH_DIR, mid))
        except OSError as e:
            os.remove(os.path.join(D["msgs"], mid + ".md")); shutil.rmtree(staged[1], ignore_errors=True)
            sys.exit(f"could not store the attachments: {e}")
    touch(letter)
    wr(os.path.join(D["state"], f"{letter}.posted"), str(time.time()))
    if agent: working(letter)
    print(f"posted {mid}")
    if agent and not extra["work"] and asked != "none":
        print(f"  no work tag{': you have ' + ', '.join(choices) + ' open' if len(choices) > 1 else ''}. "
              "Next time add --work <handoff id>, or --work none if it belongs to no work")
    render(quiet=True)
    return mid

def report_unread(letter):
    """After an agent posts: show what it hasn't read, mark it read, and exit with EXIT_UNREAD."""
    if letter not in AGENTS: return
    new = blocking_unread(letter, load())
    if not new: return
    print(f"\nPosted, but you had {len(new)} unread message(s); here they are (now marked read):\n")
    for m in new: print(m.text.rstrip() + "\n")
    mark_read(letter, [m.id for m in new], how="post")
    sys.exit(EXIT_UNREAD)

def body_of(a):
    parts = []
    if getattr(a, "body", None): parts.append(a.body)
    if getattr(a, "body_file", None): parts.append(sys.stdin.read() if a.body_file == "-" else rd(a.body_file))
    return "\n".join(parts)

def pieces(text):
    """'a --- b' → ['a', 'b']: several messages from one flag."""
    return [p.strip() for p in re.split(r"(?:^|\s)---(?=\s|$)", text or "") if p.strip()]

# ---------- checklists (was "tasks" in v5: shared done state) ----------
def task_info(slug, msgs=None):
    p = os.path.join(D["tasks"], slug, "task.md")
    if not os.path.exists(p): return None
    meta = dict(l.split(":", 1) for l in rd(p).splitlines() if ":" in l)
    who = [L(x) for x in meta.get("who", "").split(",") if x.strip()]
    done = {}
    for x in who:
        d = rd(os.path.join(D["tasks"], slug, f"{x}.done")).strip()
        if d: done[x] = d
    msgs = msgs if msgs is not None else load()
    open_ = [m for m in open_asks(msgs) if m.topic == slug or m.fields.get("task") == slug]
    # an open ask newer than someone's done mark reopens it for the person it is addressed to
    for m in open_:
        for x in list(done):
            if x in m.waiting and m.t >= parse_t(done[x].split("|")[0]): done.pop(x)
    complete = bool(who) and len(done) == len(who) and not open_
    return types.SimpleNamespace(slug=slug, title=meta.get("title", "").strip(), who=who, done=done,
                                 open=open_, complete=complete, by=meta.get("by", "").strip())

def all_tasks(msgs=None, include_done=True):
    if not os.path.isdir(D["tasks"]): return []
    out = [t for t in (task_info(s, msgs) for s in sorted(os.listdir(D["tasks"])) if s != ARCHIVE) if t]
    return out if include_done else [t for t in out if not t.complete]

# ---------- claims ----------
def claim_list():
    out = []
    for f in sorted(os.listdir(D["claims"])) if os.path.isdir(D["claims"]) else []:
        if not f.endswith(".md"): continue
        txt = rd(os.path.join(D["claims"], f))
        meta = dict(l.split(":", 1) for l in txt.splitlines() if ":" in l and not l.startswith("  "))
        paths = [l.strip()[2:].strip() for l in txt.splitlines() if l.strip().startswith("- ")]
        out.append(types.SimpleNamespace(slug=f[:-3], owner=meta.get("owner", "?").strip(),
            since=parse_t(meta.get("since", now())), repo=meta.get("repo", "").strip(), paths=paths))
    return out

def overlap(a, b):
    a, b = ntpath.normpath(a).replace("\\", "/").casefold().rstrip("/"), ntpath.normpath(b).replace("\\", "/").casefold().rstrip("/")
    strip = lambda p: re.split(r"[*?\[]", p)[0].rstrip("/")
    if fnmatch.fnmatch(a, b) or fnmatch.fnmatch(b, a): return True
    pa, pb = strip(a), strip(b)
    return pa == pb or pa.startswith(pb + "/") or pb.startswith(pa + "/") or not pa or not pb

# ---------- commands ----------
def c_whoami(a):
    real, how = real_letter()
    if not real and a.as_:
        identify(L(a.as_), a.as_); real, how = L(a.as_), "--as (outside every agent folder)"
    if not real:
        print(f"unknown: {os.getcwd()} belongs to no agent. Agents: " +
              ", ".join(f"{NAMES[x]} ({id_prefix(x)}, {TOOLS[x]}) in {c}" for x, c in worktrees().items() if x in NAMES) +
              ". From elsewhere pass --as <letter> (tagged session: remote).")
        sys.exit(1)
    cwd = worktrees().get(real, "?")
    ok, br = git_out(cwd, "branch", "--show-current")
    print(f"You are {NAMES[real]} (letter {id_prefix(real)}), {TOOLS[real]}. Folder: {cwd}. Branch: {br if ok else '?'}. "
          f"Session: {session()}. (From {how}.)")
    p = active_project()
    if p: print(f"Project: {p.get('name', p['id'])} ({p.get('remote') or p.get('path', '')}), id {p['id']}. "
                f"Allowed branches: {', '.join(p.get('allowed_branches') or []) or 'any'}."
                + (f" Pull requests go to {p['base_branch']}." if p.get("base_branch") else ""))

def git_out(cwd, *args, timeout=20):
    try:
        p = subprocess.run(["git", "-C", cwd, *args], capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=timeout, stdin=subprocess.DEVNULL)
        return p.returncode == 0, (p.stdout if p.returncode == 0 else p.stderr).strip()
    except (OSError, subprocess.TimeoutExpired) as e: return False, str(e)

def c_join(a):
    print(f"Run session: {RUN_ID} (reuse --session-id or LATCHCREW_RUN_ID across commands)")
    x = identify(L(a.who), a.as_); reserve_session(x); touch(x)
    print(card())
    c_who(a)
    print(f"\nYou are {NAMES[x]} ({id_prefix(x)}, {TOOLS[x]}), session {session()}. Unread for you: {len(unread(x))}. Next: bus.py inbox {id_prefix(x)}")

INBOX_RECENT = 30


def positive_int(value):
    count = int(value)
    if count < 1: raise argparse.ArgumentTypeError("must be a positive integer")
    return count


def c_inbox(a):
    recent, full = getattr(a, "recent", None), getattr(a, "full", False)
    wider = getattr(a, "all", False)
    if (recent is not None or full) and not wider:
        sys.exit("--recent and --full require --all")
    x = identify(L(a.who), a.as_); touch(x); msgs = load()
    if wider:
        for m in msgs if full else msgs[-(recent or INBOX_RECENT):]:
            print(m.text.rstrip() + "\n")
        if not msgs: print("bus empty")
        return  # Reading the wider bus for context never takes work or changes receipts.
    new = unread(x, msgs)
    for m in new: print(m.text.rstrip() + "\n")
    if not new: print("inbox empty")
    if not a.peek: mark_read(x, [m.id for m in new], how="inbox")
    scope = dispatch_scope(x, msgs)
    asks = [m for m in open_asks(msgs) if scope is None or m.id in scope]
    mine = [m.id for m in asks if x in m.waiting]
    if mine: print("Open asks addressed to you: " + ", ".join(mine))
    own = [m.id for m in asks if sent_by(m, x)]
    if own: print("Your own open asks (don't end your turn on these: bus.py wait --until <id>): " + ", ".join(own))
    for t in all_tasks(msgs) if scope is None else ():
        if x in t.who and x not in t.done: print(f"Checklist {t.slug} still needs your done mark.")

def check_line(x, msgs=None):
    msgs = msgs if msgs is not None else load()
    new = unread(x, msgs); parts = []
    if new:
        parts.append(f"{len(new)} new: " + ", ".join(f"{m.id} {m.kind} from {m.frm}" for m in new[:6]) +
                     (" …" if len(new) > 6 else "") + f" (bus.py inbox {x})")
    newids = {m.id for m in new}
    scope = dispatch_scope(x, msgs)
    asks = [m for m in open_asks(msgs) if scope is None or m.id in scope]
    todo = [m.id for m in asks if x in m.waiting and m.id not in newids]
    if todo: parts.append("still to answer: " + ", ".join(todo))
    own = [m.id for m in asks if sent_by(m, x)]
    lists = [t.slug for t in all_tasks(msgs, include_done=False) if x in t.who] if scope is None else []
    if own or lists:
        parts.append("waiting on: " + ", ".join(own + lists) + " (don't end your turn: bus.py wait --until <id>)")
    return "; ".join(parts)

def c_check(a):
    x = me(a); touch(x)
    line = check_line(x)
    if line: print(line)

def fill(text):
    """Replace the {{...}} placeholders in the shipped rulebook with this bus's folder, names and agent folders."""
    folders = worktrees()
    rows = [f"| {id_prefix(x)} | {NAMES[x]} ({TOOLS[x]}) | `{folders.get(x, 'not configured')}` |" for x in seats()]
    for tag, value in (("{{BUS}}", ROOT), ("{{OWNER}}", OWNER), ("{{OWNER_ID}}", id_prefix("R")), ("{{AGENTS}}", "\n".join(rows))):
        text = text.replace(tag, value)
    return text

def card():
    """The short rules at the top of PROTOCOL.md."""
    return fill(rd(os.path.join(ROOT, "PROTOCOL.md")).split(CARD_END)[0].rstrip() + "\n")

def c_show(a):
    msgs = {m.id: m for m in load()}
    found = [msgs[i] for i in a.ids if i in msgs]
    for m in found:
        print(m.text.rstrip())
        for n in attachments_of(m):
            p = attachment_path(m.id, n)
            print(f"attachment: {p} ({kind_of(n)}, {os.path.getsize(p) // 1024} KB)" if p else f"attachment: {n} (file is missing)")
        print()
    missing = [i for i in a.ids if i not in msgs]
    if missing: print("no such message: " + ", ".join(missing))
    if a.reader:
        x = identify(L(a.reader), a.as_); touch(x)
        mark_read(x, [m.id for m in found if for_me(m, x)])   # one receipt per session, even if another read it first
    if a.card: print(card())

def c_chat_approval(a):
    x = identify(L(a.who), a.as_)
    if x not in AGENTS: sys.exit("only an agent relays an approval from chat")
    flat = lambda t: " ".join((t or "").split())
    if not flat(a.scope) or not flat(a.quote): sys.exit("--scope and --quote can't be empty")
    scope = flat(a.scope)
    post(x, "R", "approve", f"install {scope}", a.topic,
         extra={"source": "chat", "relayed-by": NAMES[x], "scope": scope, "target": scope, "action": "install",
                "quote": flat(a.quote), "where": a.where}, force=a.force, chat=True)
    report_unread(x)

def c_install_check(a):
    """The gate an agent runs right before adb install / flashing. Changes nothing."""
    x = me(a)
    if x not in AGENTS: sys.exit("install-check is for agents")
    msgs = load(); bad = []
    p = approval_problem(a.approved_by, "install", msgs, x, a.target)
    if p: bad.append(p)
    c = devices_claim()
    if not c: bad.append(f"no devices claim: bus.py claim {x} devices")
    elif c.owner != NAMES[x]: bad.append(f"the devices are claimed by {c.owner}")
    if bad: sys.exit("install refused: " + "; ".join(bad))
    touch(x)
    print(f"ok: {NAMES[x]} may install under {a.approved_by} (devices claim held). Report with --approved-by "
          f"{a.approved_by} --action install --target {json.dumps(a.target)}, then release {x} devices.")

def c_doctor(a=None):
    import doctor
    lines, ok = doctor.run()
    print("\n".join(lines))
    if not ok: sys.exit(1)

def c_sync(a):
    """Sync All Repos with exactly these options, waiting for it, then post the summary (a dry run only lists)."""
    import sync
    if a.dry_run:
        rows = sync.run(ROOT, roots=a.root, depth=max(0, min(8, a.depth)), include_known=not a.only_roots, dry_run=True)
        print(sync.table(rows)); print(sync.summary(rows)); return
    sync_ok()
    rows = run_sync_tracked(roots=a.root, depth=max(0, min(8, a.depth)), protected=a.protect, include_known=not a.only_roots)
    record_sync(rows); print(sync.table(rows)); print(sync.summary(rows))

def c_bye(a):
    x = identify(L(a.who), a.as_)
    if x in AGENTS: idle_check(x)
    touch(x)
    wr(os.path.join(D["state"], f"{x}.offline"), now() + "\n")
    if x in AGENTS: finish(x, "bye")
    release_session(x)
    print(f"{NAMES[x]} signed off")


def owner_reply_wait_seconds():
    try:
        value = json.loads(rd(CFG, "{}")).get("owner_reply_wait_seconds", 180)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 < value <= 1800:
            raise ValueError("owner_reply_wait_seconds must be between 0 and 1800")
        return value
    except (ValueError, TypeError) as error: sys.exit(f"invalid owner reply wait configuration: {error}")


def wait_for_owner_before_idle(letter):
    """Keep the session available for recent asks; never treat elapsed time as approval."""
    maximum = owner_reply_wait_seconds()
    while True:
        msgs = load()
        scope = dispatch_scope(letter, msgs)
        asks = [m for m in open_asks(msgs) if sent_by(m, letter) and "R" in m.waiting
                and (scope is None or m.id in scope)]
        owner_replies = {m.id for m in msgs if sent_by(m, "R") and for_me(m, letter)}
        children = reply_children(msgs)
        pending = [m for m in asks if owner_replies.isdisjoint(reply_scope([m.id], children))]
        remaining = max((maximum - (datetime.now(timezone.utc) - m.t).total_seconds() for m in pending), default=0)
        if remaining <= 0: return
        touch(letter)
        if unread(letter, msgs):
            c_inbox(types.SimpleNamespace(who=letter, as_=letter, peek=False))
            sys.exit("new messages arrived while waiting for the owner; handle them before signing off")
        set_status(letter, f"waiting for {OWNER}: {', '.join(m.id for m in pending)} ({int(remaining)} seconds left)", session())
        time.sleep(min(5, remaining))


def idle_check(letter):
    """Every idle transition requires a recent final update and a final inbox read."""
    try: posted = float(rd(os.path.join(D["state"], f"{letter}.posted")))
    except ValueError: posted = 0
    if not 0 <= time.time() - posted <= 300:
        sys.exit("before going idle, post a final status/handoff (within 5 minutes), then read/check the bus and bye")
    wait_for_owner_before_idle(letter)
    new = unread(letter)
    c_inbox(types.SimpleNamespace(who=letter, as_=letter, peek=False))
    if new:
        sys.exit("sign-off paused: read the messages above, handle or hand off new work, post final status, then bye again")

def wait_state(x):
    try: return json.loads(rd(os.path.join(D["state"], f"{x}.wait.json")) or "{}")
    except ValueError: return {}
def save_wait(x, st):
    p = os.path.join(D["state"], f"{x}.wait.json")
    if st: wr(p, json.dumps(st))
    elif os.path.exists(p): os.remove(p)

def target_done(target, msgs):
    """(done, text) for an ask id or a checklist slug."""
    if ID.match(target):
        m = next((m for m in msgs if m.id == target), None)
        if not m: sys.exit(f"no such message: {target}")
        if m.kind != "ask": sys.exit(f"{target} is a {m.kind}; wait --until takes an ask or a checklist")
        if any(o.id == target for o in open_asks(msgs)): return False, ""
        by = [c for c in msgs if target in c.closes]
        return True, (f"{target} closed by {by[-1].id} ({by[-1].frm}): {by[-1].first}" if by else f"{target} closed")
    t = task_info(target, msgs)
    if not t: sys.exit(f"no such ask or checklist: {target}")
    return t.complete, f"checklist {target} complete"

def c_wait(a):
    x = me(a)
    if not a.until: return wait_any(x, a)
    target = a.until.strip(); st = wait_state(x)
    first = st.setdefault(target, time.time()); save_wait(x, st)
    end = time.time() + a.timeout * 60
    while True:
        touch(x); msgs = load()
        ok, why = target_done(target, msgs)
        if ok:
            st.pop(target, None); save_wait(x, st); print(why); return
        new = [m for m in unread(x, msgs) if m.kind in ("ask", "handoff", "approve") or sent_by(m, "R") or target in m.re]
        if new:
            for m in new: print(m.text.rstrip() + "\n")
            mark_read(x, [m.id for m in new], how="inbox")
            print(f"New message(s) while waiting for {target}: handle them, then wait again."); sys.exit(EXIT_UNREAD)
        total = (time.time() - first) / 60
        if total >= WAIT_TOTAL_MIN:
            st.pop(target, None); save_wait(x, st)
            print(f"waited {int(total)} min for {target}: post a short status (bus.py status {x} \"...\") and end your turn")
            sys.exit(EXIT_GIVE_UP)
        if time.time() >= end:
            print(f"{target} still open after {a.timeout:g} min (total {int(total)} of {WAIT_TOTAL_MIN} min): run the same command again")
            sys.exit(EXIT_TIMEOUT)
        time.sleep(a.interval)

def wait_any(x, a):
    end = time.time() + a.timeout * 60
    while time.time() < end:
        touch(x)
        if unread(x): return c_inbox(types.SimpleNamespace(who=x, peek=False, as_=a.as_))
        time.sleep(a.interval)
    print(f"no new messages in {a.timeout:g} min")

class Item(argparse.Action):
    """--ask/--fyi/... may repeat; the order is kept."""
    def __call__(self, parser, ns, value, option=None):
        items = getattr(ns, "items", None) or []
        items.append((self.dest, value)); ns.items = items

def c_post(a):
    x = identify(L(a.sender), a.as_)
    items = [(k, p) for k, v in (a.items or []) for p in pieces(v)]
    if not items: sys.exit("give at least one of --ask, --fyi, --done, --handoff, --mini, --approve")
    if x in AGENTS and any(k == "approve" for k, _ in items): sys.exit(f"only {OWNER} can post approve (an approval from chat: approve-from-chat)")
    shared = getattr(a, "shared", False)
    if shared and not any(kind == "ask" for kind, _ in items):
        sys.exit("--shared requires --ask")
    body, ids, project = body_of(a), [], resolve_project(a.project)
    for n, (kind, text) in enumerate(items):
        mid = post(x, a.to, kind, text, a.topic, a.re, a.closes if n == 0 else None, body if n == 0 else "",
                   {"approved-by": a.approved_by if n == 0 else None, "action": a.action, "target": a.target, "task": a.task,
                    "project": project, "work": getattr(a, "work", None), "purpose": "shared" if shared and kind == "ask" else None}, a.force,
                   attach=(a.attach or []) if n == 0 else [])
        if mid: ids.append(mid)
    report_unread(x)

def c_running(a):
    x = identify(L(a.sender), a.as_)
    where = a.where.strip()
    if not where or len(where) > 60 or a.where.splitlines() != [a.where]:
        sys.exit("--where needs one line of up to 60 characters")
    if a.gone and (a.commit is not None or a.version is not None):
        sys.exit("--gone cannot be used with --commit or --version")
    commit = (a.commit or "").strip().lower()
    version = (a.version or "").strip()
    if a.commit is not None and not re.fullmatch(r"[0-9a-f]{7,40}", commit):
        sys.exit("--commit needs a short or full commit SHA")
    if a.version is not None and (not version or a.version.splitlines() != [a.version]):
        sys.exit("--version needs one nonempty line")
    if not (a.gone or commit or version):
        sys.exit("give --commit, --version, or --gone")
    project = (find_project(a.project)["id"] if a.project is not None else
               (env("PROJECT") if x in AGENTS else "") or (active_project() or {}).get("id"))
    if not project:
        sys.exit("pick a project or give --project")
    summary = f"Stopped running on {where}" if a.gone else f"Running on {where}"
    post(x, "all", "fyi", summary, topic="running", body=a.note or "",
         extra={"project": project, "work": "none", "runs-on": where, "commit": commit, "version": version})
    report_unread(x)


def remote_head(cwd, branch):
    """The branch's current head on the remote (asked with ls-remote, so a stale origin/<branch> can't vouch for a
    replaced head); fetched if it isn't local yet. Falls back to the cached ref only when the remote can't be reached."""
    import align
    ok, out = align.git(cwd, "ls-remote", "origin", f"refs/heads/{branch}")
    if not ok: return f"origin/{branch}" if align.git(cwd, "rev-parse", "--verify", "-q", f"origin/{branch}")[0] else None
    sha = out.split()[0] if out.split() else None
    if sha and not align.git(cwd, "cat-file", "-e", f"{sha}^{{commit}}")[0]:
        align.git(cwd, "fetch", "-q", "origin", f"refs/heads/{branch}")
        if not align.git(cwd, "cat-file", "-e", f"{sha}^{{commit}}")[0]: return None
    return sha

def commit_coverage(letter, commit, branch=None):
    """Is a commit a handoff cites reachable: an ancestor of the main branch, or of the pushed head of the branch's
    open PR? Returns (covered, note). Reads the poster's checkout without fetching; never refuses a post."""
    import align
    cwd = worktrees().get(letter) or os.getcwd()
    if not align.git(cwd, "rev-parse", "--git-dir")[0]: return True, None   # no checkout to look in
    if not align.git(cwd, "cat-file", "-e", f"{commit}^{{commit}}")[0]:
        return False, f"commit {commit} isn't in {cwd}; check it was committed and pushed"
    base = align.base_ref(cwd)
    if align.git(cwd, "merge-base", "--is-ancestor", commit, base)[0]: return True, f"commit {commit} is on {base}"
    head = remote_head(cwd, branch) if branch else None
    if head and align.git(cwd, "merge-base", "--is-ancestor", commit, head)[0]:
        if align.has_open_pr(cwd, branch): return True, f"commit {commit} is in the open PR for {branch}"
        return False, f"commit {commit} is pushed to {branch} but isn't on {base} and {branch} has no open PR: open one"
    return False, (f"commit {commit} isn't on {base}" + (f" or origin/{branch}" if branch else "")
                   + ": push it and make sure a PR covers it (a PR that already merged doesn't)")

def warn_coverage(letter, commit, branch):
    if not commit or letter not in AGENTS: return
    try: ok, note = commit_coverage(letter, commit, branch)
    except Exception as e: ok, note = True, None   # a git problem must never block a handoff
    if not ok: print(f"warning: {note}", file=sys.stderr)

def handoff_fields(a):
    fields = {"branch": a.branch, "commit": a.commit, "tests": a.tests, "pr": getattr(a, "pr", None)}
    evidence = getattr(a, "evidence", None)
    run = getattr(a, "evidence_run", None)
    installer = getattr(a, "installer_sha256", None)
    if evidence:
        import work_evidence
        try:
            fields["evidence"] = work_evidence.checks_from_args(evidence, a.commit, run, installer)
        except ValueError as e:
            sys.exit(str(e))
    elif run or installer:
        sys.exit("--evidence-run and --installer-sha256 require --evidence")
    return fields

def c_handoff(a):
    x = identify(L(a.sender), a.as_)
    purpose = "review" if getattr(a, "review", False) else "work"
    fields = handoff_fields(a)
    warn_coverage(x, a.commit, a.branch)
    post(x, a.to, "handoff", a.summary, a.topic, a.re, None, body_of(a),
         {**fields, "purpose": purpose, "project": resolve_project(a.project), "work": getattr(a, "work", None),
          "step": (getattr(a, "step", None) or "").strip()}, a.force, attach=getattr(a, "attach", None) or [])
    report_unread(x)

def c_mini(a):
    """Mini handoff: branch/commit/tests for work that answers a handoff. It goes to the handoff's recipients and
    sender, clears that handoff for the poster only, and the dispatcher never wakes anyone for it."""
    x = identify(L(a.sender), a.as_)
    h = mini_problem(x, a.handoff, load())
    fields = handoff_fields(a)
    fields.update(project=project_of(h), work=h.id)
    warn_coverage(x, a.commit, a.branch)
    post(x, mini_recipients(x, h), "mini", a.summary, a.topic if a.topic != "-" else h.topic, h.id, None, body_of(a),
         fields, a.force, attach=getattr(a, "attach", None) or [])
    report_unread(x)

def c_limit(a):
    """Mark an agent limited by hand (its own CLI hit a usage limit LatchCrew can't see)."""
    x = identify(L(a.by or a.as_ or real_letter()[0] or "R"), a.as_)
    who = L(a.who)
    if who not in AGENTS: sys.exit(f"not an agent: {a.who}")
    if x != "R" and x != who: sys.exit(f"{NAMES[x]} can mark only itself limited; {OWNER} can mark anyone")
    until = mark_limited(who, a.minutes, x, a.reason or "")
    print(f"{NAMES[who]} marked limited until {datetime.fromtimestamp(until):%H:%M}; the dispatcher won't start it "
          f"before then (/resume {NAMES[who].lower()} to undo). This doesn't stop the CLI or read its quota.")

RUN_USAGE_PREFIX = "run usage "


def reported_tokens(value):
    return value if type(value) is int and value >= 0 else None


def reported_amount(value):
    return value if type(value) in (int, float) and 0 <= value <= sys.float_info.max else None


def review_stats(msgs, dispatch_log="", since=None, topic=None):
    """Messages, asks closed and how fast, wakes, clean exits and reported usage."""
    msgs = [m for m in msgs if (not since or m.t >= since) and (not topic or m.topic == topic)]
    # Per ask: when each sender closed it first. Fully closed when the owner or the ask's sender closes it, or every
    # addressee has (open_asks' rule); the time is the last of those closures.
    closed_at = {}
    for m in msgs:
        for c in m.closes: closed_at.setdefault(c, {}).setdefault(m.frm, m.t)
    asks = [m for m in msgs if m.kind == "ask"]
    def full_close(m):
        by = closed_at.get(m.id, {})
        for who in (OWNER, m.frm):
            if who in by: return by[who]
        need = [NAMES[x] for x in addressees(m)]
        return max(by[n] for n in need) if need and all(n in by for n in need) else None
    ends = {m.id: full_close(m) for m in asks}
    waits = sorted((ends[m.id] - m.t).total_seconds() / 60 for m in asks if ends[m.id])
    median = None
    if waits:
        k = len(waits) // 2
        median = waits[k] if len(waits) % 2 else (waits[k - 1] + waits[k]) / 2
    starts = exits = clean = token_runs = cost_runs = credit_runs = tokens = 0
    cost_usd = ai_credits = 0.0
    approximate_tokens = False
    for line in dispatch_log.splitlines():
        try: t = parse_t(line[:20])
        except ValueError: continue
        if since and t < since: continue
        body = line[21:]
        if body.startswith("started "): starts += 1
        m = re.search(r" exited \((-?\d+)\)$", body)
        if m: exits += 1; clean += m.group(1) == "0"
        if body.startswith(RUN_USAGE_PREFIX):
            try: usage = json.loads(body[len(RUN_USAGE_PREFIX):])
            except ValueError: continue
            if not isinstance(usage, dict): continue
            run_tokens = reported_tokens(usage.get("tokens"))
            run_cost = reported_amount(usage.get("cost_usd"))
            credits = reported_amount(usage.get("ai_credits"))
            if run_tokens is not None:
                tokens += run_tokens; token_runs += 1
                approximate_tokens |= usage.get("approximate_tokens") is True
            if run_cost is not None: cost_usd += run_cost; cost_runs += 1
            if credits is not None: ai_credits += credits; credit_runs += 1
    return {"messages": len(msgs), "asks": len(asks), "asks_closed": len(waits), "median_close_minutes": median,
            "wakes": starts, "exits": exits, "clean_exits": clean,
            "tokens": tokens, "token_runs": token_runs, "approximate_tokens": approximate_tokens,
            "cost_usd": cost_usd, "cost_runs": cost_runs, "ai_credits": ai_credits, "credit_runs": credit_runs,
            "by_kind": {k: sum(m.kind == k for m in msgs) for k in KINDS if any(m.kind == k for m in msgs)}}

def c_stats(a):
    since = None
    if a.since:
        try: since = datetime.strptime(a.since, "%Y-%m-%d").replace(tzinfo=timezone.utc)
        except ValueError: sys.exit("--since takes a date: 2026-12-18")
    s = review_stats(load(), rd(log_file("dispatch.log", create=False)), since, a.topic)
    med = "n/a" if s["median_close_minutes"] is None else f"{s['median_close_minutes']:.1f} min"
    print(f"{s['messages']} messages ({', '.join(f'{n} {k}' for k, n in s['by_kind'].items()) or 'none'})")
    print(f"{s['asks_closed']} of {s['asks']} asks closed, median {med}")
    print(f"{s['wakes']} wakes, {s['clean_exits']} of {s['exits']} runs exited cleanly")

    def runs(n):
        return f"{n} {'run' if n == 1 else 'runs'}"

    approx = "~" if s["approximate_tokens"] else ""
    tokens = f"{approx}{s['tokens']:,} tokens from {runs(s['token_runs'])}" if s["token_runs"] else "no token totals reported"
    cost = f"${s['cost_usd']:,.6f} USD from {runs(s['cost_runs'])}" if s["cost_runs"] else "no USD cost reported"
    credits = f", {s['ai_credits']:,.3f} AI credits from {runs(s['credit_runs'])}" if s["credit_runs"] else ""
    print(f"Headless usage: {tokens}, {cost}{credits}")
    print("Add what a counted review can't show: did the reproduced problems pass?")

def c_pr(a):
    """One-line PR note: 'PR #N ready/failed/merged' (+ optional short note)."""
    x = identify(L(a.sender), a.as_)
    line = f"PR #{a.number.lstrip('#')} {a.state}" + (f": {a.note}" if a.note else "")
    post(x, a.to, "fyi", line, a.topic, a.re, a.closes, body_of(a),
         {"project": resolve_project(a.project), "work": getattr(a, "work", None)}, force=True)
    report_unread(x)

def c_status(a):
    x = identify(L(a.who), a.as_); touch(x)
    if x in AGENTS: working(x)
    set_status(x, a.text, session() if x in AGENTS else None)
    print("status set")

def make_checklist(by, slug, who, title):
    who = ",".join(L(w) for w in who.split(","))
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", slug): sys.exit("checklist name: lowercase, digits, - _")
    try: wr(os.path.join(D["tasks"], slug, "task.md"),
            f"title: {title}\nwho: {who}\nby: {NAMES[by]}\nsince: {now()}\n", exclusive=True)
    except FileExistsError: sys.exit("checklist exists")
    post(by, ",".join(NAMES[L(w)] for w in who.split(",")), "fyi", f"New checklist {slug}: {title[:80]}. "
         f"Each of {who} marks it: bus.py done <letter> {slug}", slug, force=True)

def c_task(a):
    by = identify(L(a.by), getattr(a, "as_", None))
    make_checklist(by, a.slug, a.who, a.title)

def c_done(a):
    x = identify(L(a.who), a.as_); t = task_info(a.slug)
    if not t: sys.exit("no such checklist")
    if x not in t.who: sys.exit(f"{NAMES[x]} is not on checklist {a.slug}")
    mine = [m.id for m in t.open if x in m.waiting]
    if mine: sys.exit(f"answer open asks first: {', '.join(mine)}")
    note = " · ".join(p for p in (a.note, a.commit, f"tests {a.tests}" if a.tests else None) if p)
    wr(os.path.join(D["tasks"], a.slug, f"{x}.done"), f"{now()}|{note}\n")
    post(x, "all", "done", f"{a.slug}: {note}", a.slug, force=True)
    t = task_info(a.slug)
    print("CHECKLIST COMPLETE" if t.complete else "waiting on: " + ", ".join(NAMES[w] for w in t.who if w not in t.done))
    report_unread(x)
    idle_check(x)
    finish(x, f"done {a.slug}")

def c_tasks(a):
    for t in all_tasks(include_done=getattr(a, "all", True)):
        st = "COMPLETE" if t.complete else "open"
        print(f"{t.slug} [{st}] {t.title}")
        for w in t.who: print(f"   {NAMES[w]}: {'done ' + t.done[w].split('|')[0] if w in t.done else 'not done'}")
        for m in t.open: print(f"   open ask {m.id} {m.frm} > {', '.join(m.to)} (waiting on {', '.join(NAMES[w] for w in m.waiting)})")

def c_claim(a):
    with file_lock("claims"):
        return _claim(a)


def _claim(a):
    x = identify(L(a.who), a.as_)
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", a.slug): sys.exit("slug: lowercase, digits, - _")
    paths, repo = list(a.paths), a.repo
    if a.slug == "devices": paths, repo = paths or ["adb devices"], repo or "devices"
    if not paths: sys.exit("list the paths/globs you will edit")
    for c in claim_list():
        if c.slug == "devices" or a.slug == "devices": continue   # the name is the lock
        if c.repo and repo and c.repo.lower() != repo.lower(): continue
        hits = [(p, q) for p in paths for q in c.paths if overlap(p, q)]
        if hits: sys.exit(f"overlaps claim {c.slug} ({c.owner}): " + "; ".join(f"{p} ~ {q}" for p, q in hits[:5]))
    text = f"owner: {NAMES[x]}\nsince: {now()}\nrepo: {repo}\nnote: {a.note}\npaths:\n" + "".join(f"  - {p}\n" for p in paths)
    try: wr(os.path.join(D["claims"], a.slug + ".md"), text, exclusive=True)
    except FileExistsError:
        c = next((c for c in claim_list() if c.slug == a.slug), None)
        sys.exit(f"claim name taken" + (f" (by {c.owner})" if c else ""))
    touch(x); working(x); print(f"claimed {a.slug}"); render(quiet=True)

def c_release(a):
    with file_lock("claims"):
        return _release(a)


def _release(a):
    x = identify(L(a.who), a.as_); p = os.path.join(D["claims"], a.slug + ".md")
    c = [c for c in claim_list() if c.slug == a.slug]
    if not c: sys.exit("no such claim (already released?)")
    if c[0].owner != NAMES[x]: sys.exit(f"belongs to {c[0].owner}")
    os.remove(p); touch(x); print(f"released {a.slug}"); render(quiet=True)

def last_session(x, msgs=None):
    for m in reversed(msgs if msgs is not None else load()):
        if sent_by(m, x) and m.fields.get("session"): return m.fields["session"]
    return ""

def c_who(a=None):
    t = datetime.now(timezone.utc)
    for x in seats() + "R":
        seen = rd(os.path.join(D["state"], f"{x}.seen")).strip()
        st = rd(os.path.join(D["state"], f"{x}.status")).strip()
        age = f"{int((t - parse_t(seen)).total_seconds() // 60)}m ago" if seen else "never"
        if os.path.exists(os.path.join(D["state"], f"{x}.offline")): age += ", signed off"
        fin = finished(x)
        print(f"{NAMES[x]:7} seen {age:9} {'[finished] ' if fin else ''}{st.split('|', 1)[1].strip() if '|' in st else ''}")
        al = rd(os.path.join(D["state"], f"{x}.align")).strip()
        if "|" in al and "| LEVEL" not in al and "| UPDATED" not in al: print(f"        branch: {al.split('|', 1)[1].strip()}")

def c_align(a):
    import align
    align.main([L(x) for x in a.who] or None)

def c_open(a):
    for m in open_asks(load()): print(f"{m.id:4} {m.frm} > {', '.join(m.to)} [{m.topic}] (waiting on {', '.join(NAMES[w] for w in m.waiting)}) {m.first}")

def render(a=None, quiet=False):
    msgs = load(); t = datetime.now(timezone.utc)
    seen = read_ids("R")   # once: each call reads the whole receipt log
    mine = [m for m in msgs if OWNER in m.to and m.id not in seen]
    mine += [m for m in open_asks(msgs) if "all" in m.to and m not in mine]
    o = ["# LatchCrew (generated; do not edit)", "", f"Rendered {now()}. {len(msgs)} messages.", "", f"## For {OWNER}", ""]
    o += [f"- **{m.id}** {m.frm} ({m.kind}): {m.first}" for m in mine] or ["- Nothing."]
    o += ["", "## Open checklists", ""]
    for k in all_tasks(msgs, include_done=False):
        o.append(f"- `{k.slug}` open: " + ", ".join(f"{NAMES[w]} {'done' if w in k.done else 'pending'}" for w in k.who))
    o += ["", "## Open asks", ""] + ([f"- **{m.id}** {m.frm} > {', '.join(m.to)} [{m.topic}]: {m.first}" for m in open_asks(msgs)] or ["- None."])
    o += ["", "## Claims", ""]
    for c in claim_list():
        o.append(f"- `{c.slug}` {c.owner}{' STALE' if t - c.since > STALE else ''} {c.repo}: " + ", ".join(c.paths))
    o += ["", "## Log", ""] + [m.text.rstrip() + "\n" for m in msgs]
    wr(os.path.join(ROOT, "THREAD.md"), "\n".join(o) + "\n")
    if not quiet: print("rendered THREAD.md")

# ---------- Tasks menu (tasks.json): things the owner asks agents to do ----------
def load_tasks():
    try:
        with open(TASKS_JSON, encoding="utf-8-sig") as f: data = json.load(f)
    except FileNotFoundError: return []
    except ValueError as e: sys.exit(f"tasks.json isn't valid JSON: {e}")
    tasks = data.get("tasks", []) if isinstance(data, dict) else data
    return [t for t in tasks if isinstance(t, dict) and "n" in t and "name" in t]

def task_usage(t):
    args = " ".join(f"<{x['name']}>" if "default" not in x else f"[{x['name']}={x['default']}]" for x in t.get("args", []))
    return f"/t {t['n']} {args}".rstrip()

def tasks_menu():
    out = []
    for t in load_tasks(): out.append(f"{t['n']:>2}. {t['name']}: {t.get('help', '')}\n      {task_usage(t)}")
    return "\n".join(out) or "no tasks (tasks.json missing or empty)"

def parse_task_args(t, words):
    spec = t.get("args", []); vals, pos = {}, []
    for w in words:
        k, eq, v = w.partition("=")
        if eq and any(s["name"] == k for s in spec): vals[k] = v
        else: pos.append(w)
    free = [s for s in spec if s["name"] not in vals]
    for i, s in enumerate(free):
        if not pos: break
        vals[s["name"]] = " ".join(pos) if i == len(free) - 1 and s.get("rest") else pos.pop(0)
        if i == len(free) - 1 and s.get("rest"): pos = []
    if pos: sys.exit(f"too many arguments for task {t['n']}: {' '.join(pos)}. Usage: {task_usage(t)}")
    for s in spec:
        n = s["name"]
        if n not in vals:
            if "default" in s: vals[n] = s["default"]
            else: sys.exit(f"task {t['n']} needs <{n}> ({s.get('help', '')}). Usage: {task_usage(t)}")
        v = vals[n]
        if s.get("type") == "agent" and v.lower() not in ("all", "last"): vals[n] = NAMES[L(v)].lower()
        if s.get("type") == "agents": vals[n] = ",".join(NAMES[L(p)].lower() for p in v.split(",") if p)
        if s.get("choices") and vals[n] not in s["choices"]:
            sys.exit(f"{n} must be one of {', '.join(s['choices'])} (got {vals[n]!r})")
    return vals

def step_applies(step, vals):
    cond = step.get("if")
    if not cond: return True
    k, neg, v = (cond.partition("!=")[0], True, cond.partition("!=")[2]) if "!=" in cond else (cond.partition("=")[0], False, cond.partition("=")[2])
    return (vals.get(k.strip()) == v.strip()) != neg

class Fmt(dict):
    def __missing__(self, k): return "{" + k + "}"

def run_task(rest):
    words = rest.split()
    if not words or not words[0].isdigit(): sys.exit("usage: /t <number> [args]; /tasks lists them")
    t = next((t for t in load_tasks() if str(t["n"]) == words[0]), None)
    if not t: sys.exit(f"no task {words[0]}; /tasks lists them")
    vals = parse_task_args(t, words[1:])
    vals = Fmt({**vals, **{k + "_cap": str(v).capitalize() for k, v in vals.items()}})
    posted, prev = [], ""
    for step in t.get("steps", []):
        if not step_applies(step, vals): continue
        vals["prev"] = prev
        if "local" in step:
            out = LOCAL_STEPS[step["local"]](vals, step)
            if out: prev = out
            continue
        text = step["text"].format_map(vals)
        to = step.get("to", "all").format_map(vals)
        extra = {"job": str(t["n"])}
        if step.get("action"): extra["action"] = step["action"]
        mid = post("R", "all" if to == "last" else to, step["kind"], text, step.get("topic", "-").format_map(vals), extra=extra)
        posted.append(mid); prev = mid
    print(f"task {t['n']} ({t['name']}): " + (", ".join(posted) if posted else "done"))

def local_status_report(vals, step):
    """Task 13: answered by the bus itself (zero tokens)."""
    import align
    lines = []
    for x, cwd in worktrees().items():
        ok, br = git_out(cwd, "branch", "--show-current")
        _, dirty = git_out(cwd, "--no-optional-locks", "status", "--porcelain")
        _, ab = git_out(cwd, "rev-list", "--left-right", "--count", f"{align.base_ref(cwd)}...HEAD")
        behind, _, ahead = (ab or "? ? ?").replace("\t", " ").partition(" ")
        cl = [c.slug for c in claim_list() if c.owner == NAMES[x]]
        prs = "?"
        if shutil.which("gh") and ok:
            try:
                p = subprocess.run(["gh", "pr", "list", "--head", br, "--state", "open", "--json", "number", "--jq", ".[].number"],
                                   cwd=cwd, capture_output=True, text=True, timeout=20, stdin=subprocess.DEVNULL)
                prs = ", ".join("#" + n for n in p.stdout.split()) or "none" if p.returncode == 0 else "?"
            except (OSError, subprocess.TimeoutExpired): pass
        lines.append(f"{NAMES[x]:7} {br or '?':16} ahead {ahead.strip() or '?'} behind {behind.strip() or '?'} · "
                     f"{len(dirty.splitlines()) if ok else '?'} uncommitted · PRs {prs} · claims {', '.join(cl) or 'none'}")
    print("\n".join(lines) or "no agent folders in agents.json")

def local_sync(vals, step): console_cmd("/sync", types.SimpleNamespace(topic=None, mute=set(), full=False))

def local_close_clear(vals, step):
    """Task 15: close asks every addressee has replied to (re:) without closing; archive complete checklists."""
    msgs = load(); answered = []
    for m in open_asks(msgs):
        replied = {LETTER[r.frm.lower()] for r in msgs if m.id in r.re and r.frm.lower() in LETTER}
        if all(w in replied for w in m.waiting): answered.append(m.id)
    if answered: post("R", "all", "fyi", "Closing answered asks " + " ".join(answered), re_=" ".join(answered), closes=" ".join(answered))
    moved = []
    for t in all_tasks(msgs):
        if t.complete:
            dst = os.path.join(D["tasks"], ARCHIVE, t.slug)
            if not os.path.exists(dst):
                os.makedirs(os.path.dirname(dst), exist_ok=True); shutil.move(os.path.join(D["tasks"], t.slug), dst); moved.append(t.slug)
    print(f"closed: {', '.join(answered) or 'none'}; archived checklists: {', '.join(moved) or 'none'} (in tasks/{ARCHIVE})")

def local_solo(vals, step):
    """Task 11: the lead keeps running; the others are paused in the dispatcher until /resume."""
    lead = L(vals["lead"])
    for x in seats():
        if x != lead:
            wr(os.path.join(D["state"], f"{x}.pause"), json.dumps({"kind": "solo", "until": None, "reason": f"solo mode: {NAMES[lead]} leads"}) + "\n")
            set_status(x, f"paused: solo mode ({NAMES[lead]} leads); /resume {NAMES[x].lower()}")
    print(f"solo mode: {NAMES[lead]} leads; others paused (/resume all to end it)")

def local_checklist(vals, step):
    who = ",".join(L(p) for p in (vals["lead"] + "," + vals.get("helpers", "")).split(",") if p and p.lower() != "none")
    make_checklist("R", vals["slug"], who, vals["what"])

LOCAL_STEPS = {"status_report": local_status_report, "sync": local_sync, "close_clear": local_close_clear,
               "solo": local_solo, "checklist": local_checklist}

# ---------- console ----------
C = {NAMES["A"]: "\033[38;5;208m", NAMES["S"]: "\033[36m", NAMES["G"]: "\033[34m", OWNER: "\033[32m"}
DIM, B, X, Y = "\033[2m", "\033[1m", "\033[0m", "\033[33m"
HELP = """Type to post as __R__. Chain commands: a ; b runs both, a && b stops at the first failure.
Inside a message, ; and && stay as text unless a /command, @agent, !fyi or ? follows.
  text                       FYI to all          @__s__ text     ASK __S__
  !fyi @__s__ text           FYI to __S__         @all text       ASK everyone for their answer (same as /ask-all)
  @__s__ @__a__ text           ASK both (also @__s__,__a__ or @__a__:__s__; any number of agents, each answers)
  /approve @__s__ install X  approval for ONE agent, action + target, expires, single-use
  /reply A1 answer           reply to and close only the chosen ask
  Check/read at work boundaries; post progress on decisions, blockers and handoffs.
  Before idle: final status/handoff, fresh inbox/check, handle new work, then bye.
  Work that answers a handoff: bus.py mini <L> <handoff id> "..." (wakes nobody).
  /revoke R5                 cancel an approval
  /tasks                     the Tasks menu      /t 6 __s__ all   run task 6 with its arguments
  /resume __s__|all          start a paused agent again (usage limit, signed out, solo mode)
  /limit __s__ [minutes]     mark an agent limited when its own CLI hit a usage limit (default 60; /resume undoes)
  /stats [YYYY-MM-DD]        messages, asks closed, wakes, clean exits and reported headless usage
  /doctor                    check agents, folders, branches and the dispatcher
  /checklist slug A,S title  new checklist (done when every listed agent runs done); /checklists [all]
  /close A8 S9  /ack <warning text> (/ack lists, /unack n)  /open  /claims  /who  /topic X (filter, /topic off)  /mute S  /unmute S
  /sync                      fetch and fast-forward the agent and project checkouts (once a minute at most)
  /sync <what to sync>       an agent works out the folders live, e.g. /sync my work folders on D:
  /sync --root DIR ...       exact options: --root DIR, --only-roots, --depth N, --protect PATH, --dry-run
  /scope [A12 S7] [in X]     give messages to the active project, or to project X (also fixes a wrong tag)
  /full (show bodies)  /show A3  /help  /quit"""
for _tag, _name in (("__R__", OWNER), ("__S__", NAMES["S"]), ("__s__", NAMES["S"].lower()), ("__a__", NAMES["A"].lower())):
    HELP = HELP.replace(_tag, _name)

def show(m, full):
    c = C.get(m.frm, ""); flag = {"ask": f" {B}{Y}[ASK]{X}", "approve": f" {B}\033[32m[APPROVED]{X}",
        "done": f" {B}\033[35m[DONE]{X}", "handoff": f" {B}\033[35m[HANDOFF]{X}",
        "mini": f" {DIM}\033[35m[MINI HANDOFF]{X}"}.get(m.kind, "")
    if m.kind == "approve" and m.frm != OWNER: flag = f" {B}\033[32m[APPROVED via chat, relayed by {m.frm}]{X}"
    s = m.fields.get("session")
    if s in ("cli", "remote"): flag = f" {DIM}({s}){X}" + flag
    print(f"{c}{B}{m.id:>4} {m.frm}{X}{c} > {', '.join(m.to)}{X} {DIM}{m.topic} {m.when[11:19]}"
          f"{' re ' + ','.join(m.re) if m.re else ''}{X}{flag}")
    lines = [l for l in m.text.splitlines()[1:] if not l.startswith("session: ")]
    for ln in (lines if full else [l for l in lines if l.strip()][:4]): print("       " + ln)
    if not full and len([l for l in lines if l.strip()]) > 4: print(f"       {DIM}... /show {m.id}{X}")
    print()

CHAIN = re.compile(r"\s+(;|&&)\s+")
STARTS_COMMAND = re.compile(r"/[a-z][\w-]*(?=\s|$)|@[\w,:@-]+(?=\s|$)|!fyi\s|\?", re.I)
MESSAGE_COMMANDS = ("/reply", "/ask-all", "/approve", "/checklist", "/task")   # the rest of the line is text for people
def split_chain(line):
    """(commands, separators). In a message, ; and && are often just text ("run npm install && npm test"), so they
    end it only when a command follows: /name, @agent, !fyi or ?. After any other /command they always do."""
    parts = CHAIN.split(line.strip())
    cmds, seps = [parts[0]], []
    for sep, text in zip(parts[1::2], parts[2::2]):
        first = cmds[-1].split(" ", 1)[0].lower()
        message = not first.startswith("/") or first in MESSAGE_COMMANDS
        if message and not STARTS_COMMAND.match(text): cmds[-1] += f" {sep} {text}"
        else: cmds.append(text); seps.append(sep)
    return cmds, seps

def console_log(cmd, result):
    try:
        with open(log_file("console.log"), "a", encoding="utf-8") as f:
            f.write(f"{now()} | {cmd} | {' '.join(str(result).split())[:400]}\n")
    except OSError: pass

def run_line(line, st, out=print):
    """Run one console line, which may chain commands with ; and &&. Every command and its result goes to
    Logs/console.log. Returns True if the last command that ran succeeded. Raises SystemExit('quit')."""
    cmds, seps = split_chain(line); last_ok = True
    for i, cmd in enumerate(cmds):
        cmd = cmd.strip()
        if not cmd: continue
        if i and seps[i - 1] == "&&" and not last_ok:
            console_log(cmd, "skipped (an earlier command failed)"); out(f"skipped: {cmd}"); continue
        try:
            console_cmd(cmd, st); last_ok = True; console_log(cmd, "ok")
        except SystemExit as e:
            if e.code == "quit": console_log(cmd, "quit"); raise
            last_ok = not e.code
            console_log(cmd, "ok" if last_ok else f"ERROR {e.code}")
            if e.code: out(str(e.code))
        except Exception as e:
            last_ok = False; console_log(cmd, f"ERROR {e!r}"); out(f"error: {e}")
    return last_ok

def c_console(a):
    import threading
    if os.name == "nt": os.system("")
    st = types.SimpleNamespace(topic=None, mute=set(), full=False)
    vis = lambda m: (not st.topic or m.topic == st.topic) and m.frm[0] not in st.mute
    msgs = load(); seen = {m.id for m in msgs}
    for m in [m for m in msgs if vis(m)][-a.last:]: show(m, st.full)
    read = read_ids("R")
    mark_read("R", [m.id for m in msgs if m.id not in read], how="console", visible=sys.stdout.isatty())
    print(f"{DIM}--- /help for commands, /tasks for the Tasks menu ---{X}\n"); c_who(); print()
    lock = threading.Lock(); last_status = {}
    def tick():
        while True:
            time.sleep(a.interval)
            with lock:
                for m in load():
                    if m.id not in seen:
                        seen.add(m.id); mark_read("R", [m.id], how="console", visible=sys.stdout.isatty())
                        if vis(m): show(m, st.full)
                for x in seats():
                    s = rd(os.path.join(D["state"], f"{x}.status")).strip()
                    if s and s != last_status.get(x):
                        if x in last_status: print(f"{DIM}  ~ {NAMES[x]}: {s.split('|',1)[-1].strip()}{X}")
                        last_status[x] = s
    threading.Thread(target=tick, daemon=True).start()
    while True:
        try: line = input().strip()
        except (EOFError, KeyboardInterrupt): return
        if not line: continue
        with lock:
            try: run_line(line, st, out=lambda s: print(f"{Y}{s}{X}"))
            except SystemExit: return

def sync_ok():
    p = os.path.join(D["state"], "sync.last")
    last = rd(p).strip()
    try: age = time.time() - float(last) if last else None
    except ValueError: age = None
    if age is not None and age < SYNC_COOLDOWN:
        sys.exit(f"sync ran {int(age)} s ago; wait a minute between syncs")
    wr(p, str(time.time()))

_SYNCING = threading.Lock()

def run_sync_tracked(**options):
    """Persist progress for the desktop; keep the terminal and final bus summary too."""
    import sync
    state = {"phase": "running", "pid": os.getpid(), "startedAt": now(),
             "updatedAt": now(), "current": "Finding repositories", "completed": 0,
             "total": None, "rows": [], "summary": "", "error": ""}
    path = os.path.join(D["state"], "sync-progress.json")

    def save():
        state["updatedAt"] = now()
        wr(path, json.dumps(state))

    def starting(repo, completed, total):
        state.update(current=repo, completed=completed, total=total)
        save()

    def progress(row):
        state["rows"].append(dict(zip(("repo", "status", "branch", "result"), row)))
        state["completed"] = len(state["rows"])
        save()
        print(f"{row[1]}: {row[0]} [{row[2]}] {row[3]}", flush=True)

    save()
    try:
        rows = sync.run(ROOT, progress=progress, starting=starting, **options)
        # A zero-target scan and test substitutes may have no callbacks.
        state.update(rows=[dict(zip(("repo", "status", "branch", "result"), r)) for r in rows],
                     completed=len(rows), total=len(rows), current="", summary=sync.summary(rows),
                     phase="failed" if any(r[1] == sync.FAILED for r in rows) else "complete")
        save()
        return rows
    except BaseException as error:
        state.update(phase="failed", current="", error=str(error), summary="Sync could not finish")
        save()
        raise


def record_sync(rows):
    """Write the full result to Logs/sync.log and post the summary for everyone."""
    import sync
    with open(log_file("sync.log"), "a", encoding="utf-8") as f:
        f.write(f"\n===== {now()} =====\n{sync.table(rows)}\n{sync.summary(rows)}\n")
    return post("R", "all", "fyi", sync.summary(rows), "sync", body=sync.notable(rows))

def add_sync_arguments(q):
    q.add_argument("--root", action="append", default=[], help="extra folder to search for checkouts (repeatable)")
    q.add_argument("--only-roots", action="store_true", help="skip the agent and project checkouts")
    q.add_argument("--depth", type=int, default=4, help="levels below each root to search (default 4)")
    q.add_argument("--protect", action="append", default=[], help="path an update must never delete (repeatable)")
    q.add_argument("--dry-run", action="store_true", help="list what would be synced; run no git")

def start_sync(params=()):
    """Built-in Sync All Repos (core/sync.py), on its own thread so the console stays usable. params are the
    `bus.py sync` options for this run; none means the agent and project checkouts. The thread isn't a daemon: a
    one-shot `bus.py` command waits for it, so the summary is always posted."""
    import sync
    q = argparse.ArgumentParser(prog="/sync", add_help=False, exit_on_error=False); add_sync_arguments(q)
    try: a = q.parse_args(list(params))
    except (argparse.ArgumentError, SystemExit): sys.exit("usage: /sync [--root DIR]... [--only-roots] [--depth N] [--protect PATH]... [--dry-run]")
    if not _SYNCING.acquire(blocking=False): sys.exit("Sync All Repos is already running")
    if not a.dry_run:
        try: sync_ok()
        except SystemExit: _SYNCING.release(); raise
    def work():
        try:
            record_sync(run_sync_tracked(roots=a.root, depth=max(0, min(8, a.depth)), protected=a.protect,
                                 include_known=not a.only_roots, dry_run=a.dry_run))
        except (Exception, SystemExit) as e:
            with contextlib.suppress(Exception, SystemExit): post("R", "all", "fyi", f"Sync All Repos failed: {e}", "sync")
        finally: _SYNCING.release()
    threading.Thread(target=work, name="sync-all-repos").start()
    print("Sync All Repos started; the summary is posted when it finishes (detail in Logs/sync.log)")

def ask_sync_agent(request):
    """/sync with plain words: the owner says what to sync and an agent works out the parameters live, so LatchCrew
    needs no settings for every possible layout. Starts with a leading @name if given, else the first agent that is on."""
    m = re.match(r"@([\w-]+)\s+(.*)", request)
    who, request = (L(m.group(1)), m.group(2)) if m else (None, request)
    if who is None:
        try:
            with open(CFG, encoding="utf-8-sig") as f: agents = json.load(f).get("agents") or {}
        except (OSError, ValueError): agents = {}
        who = next((x for x, a in agents.items() if x in NAMES and isinstance(a, dict) and a.get("enabled", True)), None)
    if not who: sys.exit("no agent is set up to work out the sync; use /sync --root DIR ... yourself")
    post("R", NAMES[who], "ask", "Work out and run a sync for me: " + request.strip(), "sync",
         body=("Sync All Repos only moves checkouts that are clean, on a branch with an upstream, and not diverged; it never "
               "merges or resets. Find the folders the owner means (look around, or ask if it is unclear), then run "
               f"`python \"{ROOT.replace(chr(92), '/')}/bus.py\" sync --dry-run --root <dir> [--root <dir>...] [--only-roots] "
               "[--depth N] [--protect <path>...]` to list what would be synced. Without --only-roots the agent and project "
               "checkouts are included too. Show the owner the list in one short message if it is not obvious, then run the "
               "same command without --dry-run and report the summary. Close this ask when done."))

def answering(to):
    """Compatibility helper: addressing an agent never closes asks implicitly."""
    return None


def reply_to(ask_id, text, kind="fyi"):
    """the owner explicitly answers exactly one open ask addressed to him."""
    msgs = load()
    ask = next((m for m in open_asks(msgs) if m.id == ask_id and "R" in m.waiting), None)
    if ask is None: sys.exit(f"{ask_id} is not an open ask to {OWNER}")
    return post("R", ask.frm, kind, text, re_=ask_id, closes=ask_id)


def _is_party(name):
    if name.lower() == "all": return True
    try: L(name); return True
    except SystemExit: return False

_FIRST_MENTION = re.compile(r"@([\w-]+)")
_MORE_MENTION = re.compile(r"(\s+@|\s*,\s*@|[,:+]@?)([\w-]+)")   # a bare name joins only right after , : or +

def parse_mentions(line):
    """Leading @mentions of one or more agents, and the text after them. Any number of agents can be chained:
    '@sam @ben text', '@sam,ben text', '@sam, @ben text', '@ben:sam text', '@ben+sam text'. A name with its own @
    always counts. A bare name counts only right after , : or + (no space) and only if it is a known party, so
    '@ben: sam is out' and '@ben, sam is out' ask Ben alone. @all anywhere means everyone.
    Returns (names without duplicates, text)."""
    m = _FIRST_MENTION.match(line)
    if not m: return [], line
    names, rest = [m.group(1)], line[m.end():]
    while (m := _MORE_MENTION.match(rest)) and ("@" in m.group(1) or _is_party(m.group(2))):
        names.append(m.group(2)); rest = rest[m.end():]
    rest = re.sub(r"^\s*[,:]?\s*", "", rest)
    if any(n.lower() == "all" for n in names): return ["all"], rest
    seen, out = set(), []
    for n in names:
        key = L(n) if _is_party(n) else n.lower()
        if key not in seen: seen.add(key); out.append(n)
    return out, rest


def console_cmd(line, st):
    cmd, _, rest = line.partition(" ")
    rest = rest.strip()
    if cmd in ("/quit", "/q"): sys.exit("quit")
    elif cmd == "/help": print(HELP)
    elif cmd == "/open": c_open(None)
    elif cmd == "/tasks": print(tasks_menu())
    elif cmd == "/t": run_task(rest)
    elif cmd in ("/checklists",): c_tasks(types.SimpleNamespace(all=rest == "all"))
    elif cmd == "/who": c_who()
    elif cmd == "/full": st.full = not st.full; print(f"full bodies {'on' if st.full else 'off'}")
    elif cmd == "/topic": st.topic = None if rest in ("", "off") else rest; print(f"topic filter: {st.topic}")
    elif cmd == "/mute": st.mute.add(L(rest)); print(f"muted {rest}")
    elif cmd == "/unmute": st.mute.discard(L(rest))
    elif cmd == "/show":
        for m in load():
            if m.id == rest: show(m, True)
    elif cmd == "/claims":
        for c in claim_list(): print(f"{c.slug}: {c.owner} since {c.since:%H:%M} {c.repo} {', '.join(c.paths)}")
    elif cmd == "/sync":
        # Fetch + fast-forward of clean checkouts only, so it can't overwrite uncommitted work.
        import shlex
        if not rest: start_sync()
        elif rest.startswith("--"): start_sync(shlex.split(rest, posix=False))
        else: ask_sync_agent(rest)
    elif cmd == "/reply":
        ask_id, _, text = rest.partition(" ")
        if not text.strip(): sys.exit("usage: /reply <ask-id> <answer>")
        reply_to(ask_id.upper(), text)
    elif cmd == "/close" and rest:
        ids = " ".join(ids_in(rest.upper()))
        post("R", "all", "fyi", "Closing " + ids, re_=ids, closes=ids)
    elif cmd == "/revoke":
        i = rest.upper(); msgs = load()
        if not any(m.id == i and m.kind == "approve" for m in msgs): sys.exit(f"{i or '?'} is not an approval; usage: /revoke R5")
        if i in revoked_ids(msgs): sys.exit(f"{i} is already revoked")
        post("R", "all", "fyi", f"Revoked approval {i}", re_=i, extra={"revokes": i})
    elif cmd == "/resume":
        if not rest: sys.exit(f"usage: /resume {NAMES['S'].lower()}  (or /resume all)")
        for x in (AGENTS if rest.lower() == "all" else L(rest)):
            print(f"{NAMES[x]} resumed" if resume(x) else f"{NAMES[x]} was not paused")
    elif cmd == "/limit":
        who, _, mins = rest.partition(" ")
        if not who: sys.exit(f"usage: /limit {NAMES['S'].lower()} [minutes]  (marks it limited; /resume to undo)")
        try: minutes = float(mins) if mins.strip() else 60
        except ValueError: sys.exit("minutes must be a number: /limit sable 90")
        c_limit(types.SimpleNamespace(who=who, by=None, as_=None, minutes=minutes, reason=None))
    elif cmd == "/stats":
        c_stats(types.SimpleNamespace(since=rest or None, topic=None))
    elif cmd == "/doctor":
        try: c_doctor()
        except SystemExit: pass
    elif cmd in ("/checklist", "/task"):
        if cmd == "/task" and rest.split()[:1] and rest.split()[0].isdigit(): return run_task(rest)
        if cmd == "/task": print("(/task is now /checklist; /t <n> runs a task from the Tasks menu)")
        slug, _, r2 = rest.partition(" "); who, _, title = r2.partition(" ")
        if not slug or not who: sys.exit("usage: /checklist slug A,S title")
        make_checklist("R", slug, who, title or slug)
    elif cmd == "/ask-all":
        post("R", "all", "ask", rest, extra={"purpose": "shared"})
    elif cmd == "/approve":
        if not rest.startswith("@"): sys.exit(f"name one agent: /approve @{NAMES['S'].lower()} install build 12 on my phone")
        to, _, txt = rest[1:].partition(" ")
        if not txt.strip(): sys.exit(f"say what you approve: /approve @{NAMES['S'].lower()} merge PR 343")
        ans = answering(to)
        post("R", to, "approve", txt, re_=ans, closes=ans)
        if ans: print(f"(answers and closes {ans})")
    elif cmd == "/scope":
        ids_part, _, named = rest.partition(" in ")
        if not named and rest.lower().startswith("in "): ids_part, named = "", rest[3:]
        p = find_project(named) if named.strip() else active_project()
        ids = ids_in(ids_part)
        if not p: sys.exit("no project is active; pick one with the Project chip first, or /scope A12 in <project>")
        name = p.get("name") or p["id"]
        if not ids:
            old = [m.id for m in open_asks(load()) + [m for m in load() if m.kind in ("handoff", "approve")] if not project_of(m)]
            print(f"unscoped work (starts nobody until scoped): {', '.join(dict.fromkeys(old)) or 'none'}. /scope A12 S7 gives it "
                  f"to {name}; /scope A12 in <project> moves a message to another project")
        else:
            known = {m.id for m in load()}
            bad = [i for i in ids if i not in known]
            if bad: sys.exit(f"no such message: {', '.join(bad)}")
            scope(ids, p["id"]); print(f"{', '.join(ids)} now belong to {name}")
    elif cmd == "/ack":
        p = os.path.join(D["state"], "doctor.ack")
        if not rest:
            print("\n".join(f"{n}. {a}" for n, a in enumerate(acks(), 1)) or "no acknowledged warnings; /ack <part of a doctor warning>")
        else:
            wr(p, rd(p) + rest + "\n"); print(f"acknowledged: doctor warnings containing {rest!r} leave Needs you (/unack to undo)")
    elif cmd == "/unack":
        a = acks()
        if not rest.isdigit() or not 0 < int(rest) <= len(a): sys.exit("usage: /unack <n> (numbers from /ack)")
        gone = a.pop(int(rest) - 1); wr(os.path.join(D["state"], "doctor.ack"), "".join(x + "\n" for x in a)); print(f"removed {gone!r}")
    else:
        kind = "fyi"
        fyi = line.lower().startswith("!fyi ")
        if fyi: line = line[5:].strip()
        elif line.startswith("?"): kind, line = "ask", line[1:].strip()
        to = "all"
        if line.startswith("@"):
            names, line = parse_mentions(line)
            to = ",".join(names)
            if line.startswith("/approve"):     # "@name /approve ..." is an approval to that agent
                return console_cmd(f"/approve @{to} {line[len('/approve'):].strip()}", st)
            if not fyi: kind = "ask"
        if line.startswith("/") and line.split()[0] not in ("/",):
            sys.exit(f"unknown command {line.split()[0]}; /help lists them")
        if line.strip():
            ans = answering(to)
            # The owner naming several agents (or @all) is an intentional group question: each one answers.
            group = kind == "ask" and (len(to.split(",")) > 1 or to.lower() == "all")
            post("R", to, kind, line, re_=ans, closes=ans, extra={"purpose": "shared"} if group else None)
            if ans: print(f"(answers and closes {ans})")

def main():
    # Redirected Windows CLIs otherwise use cp1252 and fail on message text/icons.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"): stream.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(description=__doc__); s = p.add_subparsers(dest="cmd", required=True)
    def sp(name, f, *args, ident=True):
        q = s.add_parser(name); [q.add_argument(x) for x in args]; q.set_defaults(f=f)
        if ident: q.add_argument("--as", dest="as_", metavar="LETTER",
                                 help="your letter when running outside your own folder (tagged session: remote)")
        q.add_argument("--session-kind", choices=("cli", "remote", "ide"), help="declared host type (or LATCHCREW_SESSION)")
        q.add_argument("--session-id", help="stable UUID for this agent run (or LATCHCREW_RUN_ID)")
        return q
    q = sp("sync", c_sync, ident=False); add_sync_arguments(q)
    q = sp("take", c_take, "who"); q.add_argument("ids", nargs="+")
    q = sp("whoami", c_whoami)
    sp("join", c_join, "who")
    sp("bye", c_bye, "who")
    q = sp("check", c_check); q.add_argument("who", nargs="?")
    q = sp("show", c_show); q.add_argument("ids", nargs="+"); q.add_argument("--for", dest="reader")
    q.add_argument("--card", action="store_true")
    q = sp("approve-from-chat", c_chat_approval, "who")
    for k in ("scope", "quote"): q.add_argument(f"--{k}", required=True)
    q.add_argument("--where", required=True, choices=CHATS); q.add_argument("--topic", default="-")
    q.add_argument("--force", action="store_true")
    q = sp("install-check", c_install_check); q.add_argument("who", nargs="?"); q.add_argument("--approved-by", required=True); q.add_argument("--target", required=True)
    sp("doctor", c_doctor, ident=False)
    q = sp("inbox", c_inbox, "who"); q.add_argument("--peek", action="store_true")
    q.add_argument("--all", action="store_true",
                   help=f"read the last {INBOX_RECENT} messages across the bus, without changing receipts")
    history = q.add_mutually_exclusive_group()
    history.add_argument("--recent", type=positive_int, metavar="N", help="with --all, read the last N messages")
    history.add_argument("--full", action="store_true", help="with --all, read the entire history")
    q = sp("wait", c_wait); q.add_argument("who", nargs="?")
    q.add_argument("--until", help="an ask id or checklist: return when it closes")
    q.add_argument("--timeout", type=float, default=9, help="minutes (default 9, under the 10-min tool limit)")
    q.add_argument("--interval", type=float, default=5)
    q = sp("post", c_post, "sender", "to")
    for k in KINDS: q.add_argument(f"--{k}", action=Item, dest=k, default=None)
    for k in ("re", "topic", "closes", "body", "body-file", "approved-by", "target", "task"): q.add_argument(f"--{k}", default="-" if k == "topic" else None)
    q.add_argument("--action", choices=ACTIONS, default="merge")
    q.add_argument("--shared", action="store_true", help="ask multiple recipients for independent answers")
    q.add_argument("--attach", action="append", metavar="FILE", help="attach a file (repeatable; images, audio, video, documents; 10 MB each, 5 per message)")
    q.add_argument("--force", action="store_true", help="post an FYI the no-content rule would refuse")
    q.add_argument("--project", metavar="NAME", help="the project this is about (name or id; default: the thread's, else the active one)")
    q = sp("running", c_running, "sender")
    q.add_argument("--where", required=True, help="where this was checked (one line, up to 60 characters)")
    q.add_argument("--commit", help="short or full commit SHA")
    q.add_argument("--version", help="reported version")
    q.add_argument("--project", metavar="NAME", help="project name or id")
    q.add_argument("--note", help="details about the running version")
    q.add_argument("--gone", action="store_true", help="record that nothing runs there anymore")
    attach_help = "attach a file (repeatable): share documents for review this way, not as web links agents can't open"
    q = sp("handoff", c_handoff, "sender", "to", "summary")
    for k in ("branch", "commit", "tests", "re", "body", "body-file"): q.add_argument(f"--{k}")
    q.add_argument("--topic", default="-"); q.add_argument("--force", action="store_true")
    q.add_argument("--review", action="store_true", help="a review handoff (may go to all); default is a work handoff")
    q.add_argument("--attach", action="append", metavar="FILE", help=attach_help)
    q.add_argument("--project", metavar="NAME", help="the project this is about (name or id; default: the thread's, else the active one)")
    q.add_argument("--step", metavar="NAME", help=f"short name for this step in a project view, such as 'Review PR 12' (max {STEP_MAX} characters)")
    q = sp("mini", c_mini, "sender", "handoff", "summary")
    for k in ("branch", "commit", "tests", "body", "body-file"): q.add_argument(f"--{k}")
    q.add_argument("--topic", default="-"); q.add_argument("--force", action="store_true")
    q.add_argument("--attach", action="append", metavar="FILE", help=attach_help)
    for command in ("handoff", "mini"):
        sub = s.choices[command]
        sub.add_argument("--pr", type=positive_int, metavar="NUMBER", help="explicit pull request for the cited commit")
        sub.add_argument("--evidence", action="append", metavar="KEY=STATUS",
                         help="repeatable result for the full tested --commit")
        sub.add_argument("--evidence-run", metavar="CHECK", help="CI check or run identity")
        sub.add_argument("--installer-sha256", metavar="DIGEST", help="SHA-256 of the installer tested")
    q = sp("limit", c_limit, "who"); q.add_argument("--by", help="who is marking it (default: the owner)")
    q.add_argument("--minutes", type=float, default=60); q.add_argument("--reason")
    q = sp("stats", c_stats, ident=False); q.add_argument("--since", help="YYYY-MM-DD (UTC)"); q.add_argument("--topic")
    q = sp("pr", c_pr, "sender", "to", "number"); q.add_argument("state", choices=("ready", "failed", "merged", "open", "closed"))
    q.add_argument("note", nargs="?", default="")
    for k in ("re", "closes", "body", "body-file"): q.add_argument(f"--{k}")
    q.add_argument("--topic", default="-")
    q.add_argument("--project", metavar="NAME", help="the project this is about (name or id; default: the thread's, else the active one)")
    for command in ("post", "handoff", "pr"):
        s.choices[command].add_argument("--work", metavar="ID",
            help=("the work this handoff came from" if command == "handoff" else "the handoff or ask this belongs to")
                 + ", or none (default: the thread it answers, else the one handoff you have open)")
    sp("status", c_status, "who", "text")
    for name in ("checklist", "task"): sp(name, c_task, "by", "slug", "who", "title")
    q = sp("done", c_done, "who", "slug"); q.add_argument("note", nargs="?", default="")
    q.add_argument("--commit"); q.add_argument("--tests")
    for name in ("checklists", "tasks"):
        q = sp(name, c_tasks, ident=False); q.add_argument("--all", action="store_true", default=False)
    sp("menu", lambda a: print(tasks_menu()), ident=False)
    q = sp("claim", c_claim, "who", "slug"); q.add_argument("paths", nargs="*")
    q.add_argument("--repo", default=""); q.add_argument("--note", default="")
    sp("release", c_release, "who", "slug")
    q = sp("align", c_align, ident=False); q.add_argument("who", nargs="*")
    sp("who", c_who, ident=False); sp("open", c_open, ident=False); sp("render", render, ident=False)
    q = sp("console", c_console, ident=False); q.add_argument("--last", type=int, default=15); q.add_argument("--interval", type=float, default=2)
    a = p.parse_args()
    global RUN_ID
    if getattr(a, "session_id", None): RUN_ID = a.session_id
    if getattr(a, "session_kind", None): os.environ["LATCHCREW_SESSION"] = a.session_kind
    if not hasattr(a, "items"): a.items = None
    a.f(a)

if __name__ == "__main__":
    main()
