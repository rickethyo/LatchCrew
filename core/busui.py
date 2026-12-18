#!/usr/bin/env python3
"""LatchCrew terminal console (v7) for the owner: messages | agents + live headless runs | needs you · open asks · checklists | tasks | input.
Needs `pip install textual`. Uses bus.py for everything (same commands as `bus.py console`).
v7: styling is in busui.tcss (Gemini); reply picker, approval form, filter and thread view are in busui_actions.py."""
import io, json, os, re, sys, contextlib, types
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bus, dispatch, doctor, limits
import busui_actions as acts
import busui_theme as th
from rich.text import Text
from textual.app import App, ComposeResult
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Footer, Input, OptionList, RichLog, Static, TabbedContent, TabPane
from textual.widgets.option_list import Option

AGENTS = bus.seats()   # stock agents plus experimental ones that are set up (read once at start)
COLOR = dict(th.AGENT_STYLE)   # WCAG AA hex colours; each is paired with an icon (th.AGENT_ICON), so colour is never the only cue
KIND = {k: v for k, v in th.KIND.items() if k != "fyi"}   # badge text + style; FYI stays unbadged

GEMINI = {"cli": "agy CLI", "ide": "Android Studio"}   # letter G is two programs

def who_label(m):
    """Sender, with the session kind for headless runs (and always for Gemini, which is two programs)."""
    s = m.fields.get("session")
    if m.frm == bus.NAMES["G"] and s in GEMINI: return f"{m.frm} ({GEMINI[s]})"
    return f"{m.frm} ({s})" if s in ("cli", "remote") else m.frm

def kind_label(m, revoked=()):
    """(text, style) of the tag after a message's header."""
    text, style = KIND[m.kind]
    if m.kind == "approve" and m.frm != bus.OWNER: text = f"APPROVED via chat, relayed by {m.frm}"
    if m.kind == "approve" and m.id in revoked: text, style = text + ", REVOKED", th.REVOKED_STYLE
    return f"  {text} ", style

AGY_TEXT = {}   # agy streams its answer in pieces; collect them per step until the step is done

def agy_parts(ev):
    """Parts to show for one line of `agy --output-format stream-json`."""
    if ev["event"] == "result":
        r = ev.get("result") or {}
        return [("result", f"finished: {r.get('status', '')} {r.get('num_turns', '')} turns")]
    u = ev.get("step_update") or {}
    info, done = u.get("tool_info") or {}, u.get("state") == "DONE"
    if u.get("step_type") == "tool":
        if not done:
            args = info.get("parameters") or {}
            return [("tool", f"{u.get('tool_name')}: {' '.join(str(v) for v in args.values())[:160]}")]
        out = str(info.get("output") or info.get("error") or "").strip().splitlines()
        return [("result", out[-1][:160] if out else "(ok)")]
    key = (u.get("conversation_id"), u.get("step_index"))
    text = AGY_TEXT.pop(key, "") + (u.get("text_delta") or "")
    if not done:
        if text: AGY_TEXT[key] = text
        return []
    return [("text", text.strip())] if text.strip() else []

def fmt_run_line(line):
    try: return _fmt_run_line(line)
    except Exception: return Text(line.rstrip()[:300], style=th.MUTED)   # an odd line must never close the console

def _fmt_run_line(line):
    """Make one line of a headless run log readable. JSON stream lines (claude/agy stream-json)
    are reduced to their text or tool call; plain text is shown as is."""
    s = line.rstrip("\n")
    if not s.startswith("{"):
        if s.startswith("===== "): return Text(s, style="bold")
        return Text(s)
    try: ev = json.loads(s)
    except ValueError: return Text(s)
    if not isinstance(ev, dict) or not ("type" in ev or "event" in ev): return Text(s)   # JSON an agent printed
    t = ev.get("type", "")
    msg = ev.get("message") if isinstance(ev.get("message"), dict) else {}
    parts = agy_parts(ev) if "event" in ev else []
    for c in msg.get("content", []) if isinstance(msg.get("content"), list) else []:
        if c.get("type") == "text" and c.get("text", "").strip(): parts.append(("text", c["text"].strip()))
        elif c.get("type") == "tool_use":
            inp = c.get("input", {}); arg = inp.get("command") or inp.get("file_path") or inp.get("pattern") or ""
            parts.append(("tool", f"{c.get('name')}: {str(arg)[:160]}"))
        elif c.get("type") == "tool_result":
            out = c.get("content"); out = out if isinstance(out, str) else json.dumps(out)[:200]
            parts.append(("result", out.strip().splitlines()[0][:160] if out.strip() else "(ok)"))
    for k in ("text", "content", "delta"):
        if isinstance(ev.get(k), str) and ev[k].strip(): parts.append(("text", ev[k].strip()))
    if t == "result": parts.append(("result", f"finished: {ev.get('subtype', '')} {ev.get('num_turns', '')} turns"
                                    + (f", ${ev['total_cost_usd']:.3f}" if ev.get("total_cost_usd") else "")))
    if not parts: return None
    out = Text()
    for i, (kind, val) in enumerate(parts):
        if i: out.append("\n")
        out.append({"text": "", "tool": "→ ", "result": "  ↳ "}[kind], style=th.MUTED)
        out.append(val, style={"text": "", "tool": th.NOTE, "result": th.MUTED}[kind])
    return out

def needs_you(msgs, doctor_lines=()):
    """Rows for the 'Needs you' panel, (style, text, key): what only the owner can unblock, each with how to clear it.
    key is msg:<id>, doc:<n> or agent:<letter>; selecting a row opens its detail view."""
    out = []
    for m in bus.open_asks(msgs):
        if "R" in m.waiting:
            what = "approval wanted" if re.search(r"\bapprov", m.first, re.I) else "ask"
            out.append((th.WARN, f"{m.id} {m.frm}: {what}: {m.first[5:70]}  → reply @{m.frm.lower()} … or /close {m.id}", f"msg:{m.id}"))
        elif m.frm == "Dispatcher":
            out.append((th.MUTED, f"{m.id} align: {', '.join(m.to)}: {m.first[5:60]}  → /close {m.id}", f"msg:{m.id}"))
    for x in bus.active_agents():  # removed or turned-off agents don't need the owner
        p = bus.pause_of(x)
        if p:
            kind = p.get("kind")
            txt = {"limit": f"limited until {limits.local(p.get('until'))}", "solo": "paused (solo mode)"}.get(kind, "signed out: sign in")
            out.append((th.ERROR if kind == "auth" else th.WARN, f"{bus.NAMES[x]} {txt}; /resume {bus.NAMES[x].lower()}", f"agent:{x}"))
        blocked = bus.rd(os.path.join(bus.D["state"], f"{x}.blocked")).strip()
        if blocked: out.append((th.ERROR, f"{bus.NAMES[x]} not started: {blocked[:70]}", f"agent:{x}"))
    for n, l in enumerate(doctor_lines):
        if l.startswith(("FAIL", "warn")) and not bus.acked(l):
            out.append((th.ERROR if l.startswith("FAIL") else th.WARN, "doctor: " + l[5:80] + ("" if l.startswith("FAIL") else "  → /ack"), f"doc:{n}"))
    return out

class Detail(ModalScreen):
    """One item: its message, its history, and what it needs, with buttons that fill the input line."""
    BINDINGS = [("escape", "app.pop_screen", "Close")]
    def __init__(self, title, body, history, who, why, buttons):
        super().__init__(); self.t, self.body, self.hist, self.who, self.why, self.btns = title, body, history, who, why, buttons
    def compose(self):
        with Vertical(id="box"):
            yield Static(Text(self.t, style="bold"))
            h = RichLog(id="hist", wrap=True, markup=False); h.border_title = "History (oldest first)"; yield h
            n = Static(Text.assemble(("Who must act: ", "bold"), self.who, "\n", (self.why, "italic")), id="need")
            n.border_title = "What it needs"; yield n
            with Horizontal(id="btns"):
                for i, (label, _) in enumerate(self.btns): yield Button(label, id=f"b{i}")
                yield Button("Close view (Esc)", id="esc", variant="default")
    def on_mount(self):
        h = self.query_one("#hist", RichLog)
        for t in self.hist: h.write(t); h.write(Text(""))
        if self.body: h.write(self.body)
        self.query_one("Button").focus()
    def on_button_pressed(self, ev):
        if ev.button.id != "esc":
            cmd = self.btns[int(ev.button.id[1:])][1]
            inp = self.app.query_one("#cmd", Input); inp.value = cmd; inp.cursor_position = len(cmd)
        self.app.pop_screen(); self.app.query_one("#cmd", Input).focus()

def msg_text(m, full=True):
    t = Text()
    t.append(f"{m.id} {th.AGENT_ICON.get(m.frm, '')} {who_label(m)} > {', '.join(m.to)}", style=f"bold {COLOR.get(m.frm, '')}")
    t.append(f"  {m.kind}  {m.when[5:16]}Z" + (f"  re {','.join(m.re)}" if m.re else ""), style=th.MUTED)
    for l in m.text.splitlines()[1:] if full else m.text.splitlines()[1:2]:
        if l.strip() and not l.startswith("session: "): t.append("\n   " + l)
    return t

def detail_for(key, msgs, doctor_lines=()):
    """(title, extra, history texts, who, why, buttons) for a Needs you / Open asks / Checklists row."""
    kind, _, v = key.partition(":")
    if kind == "msg":
        m = next((x for x in msgs if x.id == v), None)
        if not m: return v, None, [], "nobody", "message not found", []
        hist = [msg_text(x, x.id == v or len(x.text) < 600) for x in bus.history(v, msgs)]
        ids = [x.id for x in bus.history(v, msgs)]
        lines = bus.log_lines(ids)
        extra = Text("Dispatcher log\n", style="bold") + Text("\n".join(lines) if lines else "(no dispatcher lines for these ids)", style=th.MUTED)
        who, why, btn = bus.needs(m, msgs)
        return f"{m.id} · {m.frm} > {', '.join(m.to)} · {m.kind} · {m.topic}", extra, hist, who, why, btn
    if kind == "doc":
        l = doctor_lines[int(v)] if int(v) < len(doctor_lines) else "?"
        why = ("a known, accepted warning can be acknowledged so it leaves Needs you (doctor still prints it)"
               if l.startswith("warn") else "a FAIL stops the bus working; fix the cause, /doctor to recheck")
        btn = [("Ack", "/ack " + re.sub(r"\s+", " ", l[5:]).strip()[:60]), ("Recheck", "/doctor")] if l.startswith("warn") else [("Recheck", "/doctor")]
        return "Doctor", None, [Text(l)], f"you ({bus.OWNER})", why, btn
    if kind == "agent":
        x = v; name = bus.NAMES[x]
        hist = [Text(l, style=th.MUTED) for l in bus.rd(bus.log_file("dispatch.log", create=False)).splitlines() if name in l][-15:]
        return name, None, hist, f"you ({bus.OWNER})", "paused, signed out or not starting; resume once the cause is fixed", [("Resume", f"/resume {name.lower()}")]
    if kind == "list":
        k = next((t for t in bus.all_tasks(msgs, include_done=True) if t.slug == v), None)
        hist = [msg_text(m, False) for m in msgs if m.topic == v][-20:]
        who = ", ".join(bus.NAMES[w] for w in k.who if w not in k.done) if k else "?"
        return f"Checklist {v}", None, hist, who or "nobody", "each agent on it posts done for it", [("Close all", f"/close {' '.join(m.id for m in k.open)}")] if k and k.open else []
    return key, None, [], "?", "", []

def agent_line(x, now, running, msgs):
    """(Text) one agent's row: state, session kind, finished, paused, status."""
    name = bus.NAMES[x]; t = Text()
    t.append(f"{th.AGENT_ICON.get(name, '')} {name:7}", style=f"bold {COLOR[name]}")
    seen = bus.rd(os.path.join(bus.D["state"], f"{x}.seen")).strip()
    st = bus.rd(os.path.join(bus.D["state"], f"{x}.status")).strip()
    if x != "R" and running: t.append(" ● RUNNING ", style=th.PILL["running"])
    elif seen and not os.path.exists(os.path.join(bus.D["state"], f"{x}.offline")):
        mins = int((now - bus.parse_t(seen)).total_seconds() // 60)
        t.append(f" seen {mins}m ago", style=th.OK if mins < 5 else th.MUTED)
    else: t.append(" offline ", style=th.PILL["offline"])
    if x != "R":
        s = bus.last_session(x, msgs)
        if s: t.append(f" {s} ", style=th.PILL["remote" if s == "remote" else "cli"])
        fin = bus.finished(x)
        if fin: t.append(f"  ✓ finished {fin[11:16]}", style=th.PILL["finished"])
        p = bus.pause_of(x)
        if p and p.get("kind") == "limit": t.append(f"  LIMITED until {limits.local(p.get('until'))}", style=th.PILL["limited"])
        elif p and p.get("kind") == "solo": t.append("  PAUSED (solo mode)", style=th.PILL["paused"])
        elif p: t.append(f"  SIGNED OUT: sign in, then /resume {name.lower()}", style=th.PILL["signed_out"])
        blocked = bus.rd(os.path.join(bus.D["state"], f"{x}.blocked")).strip()
        if blocked: t.append(f"  NOT STARTED: {blocked[:60]}", style=th.ERROR)
        elif "|" in st and not p: t.append("  " + re.sub(r"^\[\w+\]\s*", "", st.split("|", 1)[1].strip())[:60], style="italic")
    return t

class BusUI(App):
    TITLE = "LatchCrew"
    CSS_PATH = "busui.tcss"
    BINDINGS = [("ctrl+q", "quit", "Quit"), ("ctrl+l", "clear_runs", "Clear run view"),
                ("f1", "show_help", "Help"), ("f2", "approve", "Approve"), ("f3", "filter", "Filter"),
                ("ctrl+f", "toggle_full", "Full bodies"), ("ctrl+t", "focus_tasks", "Tasks")]

    def compose(self) -> ComposeResult:
        with Horizontal(id="top"):
            m = RichLog(id="msgs", min_width=20, wrap=True, markup=False, highlight=False); m.border_title = "Messages"
            yield m
            with Vertical(id="side"):
                a = Static(id="agents"); a.border_title = "Agents"; yield a
                with TabbedContent(id="runs"):
                    for x in AGENTS:
                        with TabPane(bus.NAMES[x], id=f"tab-{x}"):
                            yield RichLog(id=f"run-{x}", min_width=20, wrap=True, markup=False, max_lines=2000)
        with Horizontal(id="strip"):
            n = OptionList(id="needs"); n.border_title = "Needs you (Enter/click: history + what it needs)"; yield n
            o = OptionList(id="open"); o.border_title = "Open asks"; yield o
            c = OptionList(id="lists"); c.border_title = "Checklists · claims"; yield c
        t = OptionList(id="tasks"); t.border_title = "Tasks (click to fill the input · /t <n> args)"; yield t
        yield Input(placeholder="message all · @agent ask · /approve @agent … · /t 6 agent · a ; b · a && b · /help", id="cmd")
        yield Footer()

    def on_mount(self):
        self.st = types.SimpleNamespace(topic=None, mute=set(), full=False)
        self.filter = {}
        self.seen, self.offsets, self.was_running, self.doctor_lines = set(), {}, {}, []
        self.query_one("#runs").border_title = "Headless runs (live)"
        msgs = bus.load()
        for m in msgs[-30:]: self.show_msg(m)
        self.seen = {m.id for m in msgs}
        for x in AGENTS: self.prime_run(x)
        self.load_tasks()
        self.refresh_side(); self.query_one("#cmd").focus()
        self.set_interval(1.0, self.tick)
        self.set_timer(8, lambda: self.start_doctor(quiet=True))   # by then the dispatcher opened with us has started

    # ---- tasks ----
    def load_tasks(self):
        ol = self.query_one("#tasks", OptionList); ol.clear_options()
        try: self.tasks = bus.load_tasks()
        except SystemExit as e: self.tasks = []; ol.add_option(Option(str(e.code), disabled=True)); return
        for t in self.tasks:
            ol.add_option(Option(Text.assemble((f"{t['n']:>2} ", "bold"), (t["name"], "bold cyan"), f"  {t.get('help', '')}  ",
                                               (bus.task_usage(t), th.MUTED)), id=f"task-{t['n']}"))

    def on_option_list_option_selected(self, ev):
        if ev.option_list.id in ("needs", "open", "lists"):
            if ev.option.id: self.open_detail(ev.option.id.split("|", 2)[2])
            return
        if ev.option_list.id != "tasks" or not ev.option.id: return
        n = ev.option.id[5:]
        inp = self.query_one("#cmd", Input); inp.value = f"/t {n} "; inp.focus(); inp.cursor_position = len(inp.value)

    def action_focus_tasks(self): self.query_one("#tasks").focus()

    # ---- doctor (git is slow, so not on the UI thread) ----
    def start_doctor(self, quiet=False):
        self.run_worker(lambda: self.doctor_thread(quiet), thread=True, group="doctor", exclusive=True)

    def doctor_thread(self, quiet):
        try: lines, _ = doctor.run()
        except Exception as e: lines = [f"FAIL doctor stopped: {e!r}"]
        self.doctor_lines = lines
        if quiet: lines = [l for l in lines if not l.startswith("ok")] or ["all checks pass"]
        self.call_from_thread(self.show_doctor, lines)

    def show_doctor(self, lines):
        log = self.query_one("#msgs", RichLog); t = Text(); t.append("Doctor", style="bold")
        for l in lines: t.append("\n  " + l, style=th.ERROR if l.startswith("FAIL") else th.WARN if l.startswith("warn") else th.MUTED)
        log.write(t); log.write(Text(""))

    # ---- messages pane ----
    def show_msg(self, m):
        if self.st.topic and m.topic != self.st.topic: return
        if m.frm[:1] in self.st.mute: return
        if not acts.matches(m, self.filter): return
        log = self.query_one("#msgs", RichLog)
        t = Text()
        t.append(f"{m.id:>4} {th.AGENT_ICON.get(m.frm, '')} {who_label(m)}", style=f"bold {COLOR.get(m.frm, '')}")
        t.append(f" > {', '.join(m.to)}", style=COLOR.get(m.frm, ""))
        t.append(f"  {m.topic} {m.when[11:19]}" + (f" re {','.join(m.re)}" if m.re else ""), style=th.MUTED)
        if m.kind in KIND: t.append(*kind_label(m, bus.revoked_ids(bus.load()) if m.kind == "approve" else ()))
        if m.fields.get("job"): t.append(f"  task {m.fields['job']}", style=th.MUTED)
        body = [l for l in m.text.splitlines()[1:] if l.strip() and not l.startswith(("session: ", "job: "))]
        shown = body if self.st.full else body[:4]
        for n, l in enumerate(shown):   # first body line is the subject
            t.append("\n      "); t.append(l, style=th.BODY if n else f"bold {th.BODY}")
        if len(body) > len(shown): t.append(f"\n      … /show {m.id}", style=th.MUTED)
        receipts = bus.receipts_for(m.id)
        if receipts:
            t.append("\n      Read by: " + "; ".join(f"{r['letter']} {r['session_kind']}:{r['session_id'][:8]} {r['time'] or 'legacy'}" for r in receipts), style=th.MUTED)
        if m.kind in ("handoff", "approve"):
            taken = [bus.NAMES[x] for x in bus.addressees(m) if m.id in bus.taken_ids(x)]
            t.append("\n      Taken: " + (", ".join(taken) or "not taken"), style=th.MUTED)
        log.write(t); log.write(Text(""))

    def mark_read(self, ids):
        try: bus.mark_read("R", ids, how="console", visible=True)
        except Exception: pass

    # ---- runs pane ----
    def run_path(self, x): return bus.log_file(f"{x}.run.log", create=False)

    def prime_run(self, x):
        p = self.run_path(x); log = self.query_one(f"#run-{x}", RichLog)
        if not os.path.exists(p): log.write(Text("no headless runs yet", style=th.MUTED)); self.offsets[x] = 0; return
        with open(p, "rb") as f: data = f.read()
        end = data.rfind(b"\n") + 1
        for l in data[:end].decode("utf-8", "replace").split("\n")[:-1][-60:]: self.show_run_line(log, l)
        self.offsets[x] = end

    def show_run_line(self, log, line):
        r = fmt_run_line(line.rstrip("\r"))
        if r is not None: log.write(r)

    def tail_run(self, x):
        """Show what was added since last time, whole lines only (a JSON line can arrive in pieces)."""
        p = self.run_path(x)
        if not os.path.exists(p): return False
        if os.path.getsize(p) < self.offsets.get(x, 0): self.offsets[x] = 0
        with open(p, "rb") as f:
            f.seek(self.offsets.get(x, 0)); chunk = f.read()
        end = chunk.rfind(b"\n") + 1
        if not end: return False
        self.offsets[x] += end
        log = self.query_one(f"#run-{x}", RichLog)
        for l in chunk[:end].decode("utf-8", "replace").split("\n")[:-1]: self.show_run_line(log, l)
        return True

    def running(self, x):
        """From the dispatcher's own log: an agent's status text changes while it works, so it can't tell us."""
        if not self.dispatcher_on(): return False
        state = False
        for l in bus.rd(bus.log_file("dispatch.log", create=False)).splitlines():
            msg = l[21:]
            if msg.startswith("dispatcher up"): state = False
            elif msg.startswith(f"started {bus.NAMES[x]} "): state = True
            elif msg.startswith(f"{bus.NAMES[x]} exited"): state = False
        return state

    def dispatcher_on(self):
        pid = bus.rd(os.path.join(bus.D["state"], "dispatch.lock")).strip()
        return pid.isdigit() and dispatch.alive(int(pid))   # the lock file stays behind if its window is closed

    # ---- side panels ----
    def refresh_side(self):
        from datetime import datetime, timezone
        now = datetime.now(timezone.utc); msgs = bus.load(); t = Text()
        for i, x in enumerate(AGENTS + "R"):
            if i: t.append("\n")
            t.append_text(agent_line(x, now, x != "R" and self.running(x), msgs))
        disp = self.dispatcher_on()
        paused = os.path.exists(os.path.join(bus.D["state"], "dispatch.paused"))
        t.append("\nDispatcher ", style="bold")
        t.append("paused" if paused else ("on" if disp else "not running"),
                 style=th.WARN if paused else (th.OK if disp else th.ERROR))
        warn = bus.rd(dispatch.WARN).strip()
        if warn: t.append(f"\n{warn[:160]}", style=th.ERROR)
        self.query_one("#agents", Static).update(t)

        rows = [(Text(line, style=style), key) for style, line, key in needs_you(msgs, self.doctor_lines)]
        self.fill("#needs", rows, "Nothing needs you.")
        box, bad = self.query_one("#needs"), any(t.style == th.ERROR for t, _ in rows)
        box.set_class(bad, "has-error"); box.set_class(bool(rows) and not bad, "has-alert"); box.set_class(not rows, "is-clear")
        try: asks = [m for m in bus.open_asks(msgs) if "R" not in m.waiting and m.frm != "Dispatcher"]
        except Exception: asks = []
        rows = []
        for m in asks[-8:]:
            rows.append((Text.assemble((f"{m.id} ", f"bold {COLOR.get(m.frm, '')}"),
                         f"{m.frm} > {', '.join(bus.NAMES[w] for w in m.waiting)}: {m.first[5:70]}"), f"msg:{m.id}"))
        self.fill("#open", rows, "No open asks.")
        rows = []
        try:
            for k in bus.all_tasks(msgs, include_done=False):
                rows.append((Text.assemble((f"{k.slug}: ", "bold"), ", ".join(f"{bus.NAMES[w]} {'✓' if w in k.done else '…'}" for w in k.who)), f"list:{k.slug}"))
        except Exception: pass
        for cl in bus.claim_list():
            rows.append((Text(f"claim {cl.slug}: {cl.owner} {', '.join(cl.paths)[:60]}", style=th.MUTED), None))
        self.fill("#lists", rows, "No open checklists or claims.")

    def fill(self, sel, rows, empty):
        """Refill a strip list only when its rows changed, keeping the highlighted row."""
        ol = self.query_one(sel, OptionList)
        sig = [(t.plain, k) for t, k in rows]
        if getattr(ol, "_sig", None) == sig: return
        ol._sig = sig; keep = ol.highlighted
        ol.clear_options()
        if not rows: ol.add_option(Option(Text(empty, style=th.MUTED), disabled=True)); return
        for i, (t, k) in enumerate(rows): ol.add_option(Option(t, id=f"{sel[1:]}|{i}|{k}" if k else None, disabled=not k))
        if keep is not None and keep < len(rows): ol.highlighted = keep

    def open_detail(self, key):
        title, extra, hist, who, why, btn = detail_for(key, bus.load(), self.doctor_lines)
        self.push_screen(Detail(title, extra, hist, who, why, btn))
        if key.startswith("msg:"): self.call_after_refresh(self.mark_read, [key.split(":", 1)[1]])

    def tick(self):
        try: self._tick()
        except OSError: pass   # a file was being replaced by an agent; try again next second

    def _tick(self):
        new = [m for m in bus.load() if m.id not in self.seen]
        for m in new: self.seen.add(m.id); self.show_msg(m)
        tabs = self.query_one("#runs", TabbedContent)
        for x in AGENTS:
            self.tail_run(x); r = self.running(x)
            if r and not self.was_running.get(x): tabs.active = f"tab-{x}"   # jump to a run that just started
            self.was_running[x] = r
        self.refresh_side()

    # ---- input ----
    def on_input_submitted(self, ev: Input.Submitted):
        line = ev.value.strip(); ev.input.value = ""
        if not line: return
        if line in ("/quit", "/q"): self.exit(); return
        if line == "/clear": self.query_one("#msgs", RichLog).clear(); return
        if line == "/doctor": bus.console_log(line, "ok (console doctor)"); self.start_doctor(); return
        if line == "/full": self.action_toggle_full(); return
        if self.v7_command(line): self.tick(); return
        if line.startswith("/show "):
            for m in bus.load():
                if m.id == line[6:].strip().upper():
                    f, self.st.full = self.st.full, True; self.show_msg(m); self.st.full = f
                    self.call_after_refresh(self.mark_read, [m.id])
            return
        buf = io.StringIO()
        try:
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
                bus.run_line(line, self.st, out=print)
        except SystemExit as e:
            if e.code == "quit": self.exit(); return
        except Exception as e:
            buf.write(f"error: {e}")
        out = "\n".join(l for l in buf.getvalue().splitlines() if not l.startswith("posted ")).strip()
        if out: self.query_one("#msgs", RichLog).write(Text.from_ansi(out, style=th.WARN))
        if line.startswith(("/tasks", "/t ")): self.load_tasks()   # tasks.json may have been edited
        self.tick()

    # ---- v7 behaviour (busui_actions.py) ----
    def v7_command(self, line):
        """Commands the v7 console handles itself. True if handled. Chains (a ; b, a && b) keep the v6 path."""
        if " ; " in line or " && " in line: return False
        cmd, _, rest = line.partition(" "); rest = rest.strip()
        if cmd in ("/filter", "/find"):
            self.filter = acts.parse_filter(rest); self.redraw()
            self.note(f"filter: {acts.describe_filter(self.filter)}"); return True
        if cmd == "/thread":
            if not rest: self.note("usage: /thread A77"); return True
            self.open_detail(f"msg:{rest.split()[0].upper()}"); return True
        if cmd == "/approve" or (line.startswith("@") and " /approve" in line):
            if cmd != "/approve":   # "@codex /approve merge PR 1"
                who, _, tail = line[1:].partition(" "); rest = f"@{who} {tail.strip()[len('/approve'):].strip()}"
            return self.typed_approval(rest)
        r = acts.parse_reply_line(line)
        if not r: return False
        letter, kind, text = r
        asks = acts.asks_waiting_on_owner(letter, bus.load())
        if not asks:
            self.post_safely(lambda: acts.send_reply(letter, kind, text)); return True
        self.push_screen(acts.ReplyPicker(letter, kind, text, asks),
                         lambda ids: ids is not None and self.post_safely(lambda: acts.send_reply(letter, kind, text, ids),
                                                                         f"closed {' '.join(ids)}" if ids else "closed nothing"))
        return True

    def typed_approval(self, rest):
        """/approve alone opens the form; /approve @codex merge PR 351 posts it (24 h). Without an action word it
        opens the form, filled in, instead of approving everything."""
        m = re.match(r"^@(\w+)\s*(.*)$", rest)
        letter = bus.LETTER.get(m.group(1).lower()) if m else None
        words = (m.group(2) if m else "").split()
        if letter in acts.AGENTS and words and words[0].lower() in bus.ACTIONS and len(words) > 1:
            msgs = bus.load()
            ans = next((a.id for a in acts.asks_waiting_on_owner(letter, msgs)
                        if re.search(r"\bapprov|\bmerge|\bpush|\binstall", a.first, re.I)), None)
            self.post_safely(lambda: acts.send_approval(letter, words[0].lower(), " ".join(words[1:]), answers=ans),
                             f"approval expires in {acts.DEFAULT_EXPIRY_H} h" + (f"; closed {ans}" if ans else ""))
            return True
        self.action_approve(letter if letter in acts.AGENTS else None, " ".join(words))
        return True

    def action_approve(self, letter=None, target=""):
        def done(r):
            if r: self.post_safely(lambda: acts.send_approval(r.letter, r.action, r.target, r.hours, r.answers),
                                   f"approval expires in {r.hours} h" + (f"; closed {r.answers}" if r.answers else ""))
        form = acts.ApproveForm(letter, bus.load())
        self.push_screen(form, done)
        if target: self.call_after_refresh(lambda: setattr(form.query_one("#ap-target", Input), "value", target))

    def action_filter(self):
        inp = self.query_one("#cmd", Input); inp.value = "/filter "; inp.focus(); inp.cursor_position = len(inp.value)

    def post_safely(self, fn, extra=""):
        buf = io.StringIO()
        try:
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf): mid = fn()
            self.note(f"posted {mid}" + (f" ({extra})" if extra else ""))
        except SystemExit as e: self.note(f"refused: {e.code}")
        except Exception as e: self.note(f"error: {e}")
        bus.console_log("(v7 console action)", buf.getvalue().strip() or "ok")
        self.tick()
        return True

    def note(self, text):
        self.query_one("#msgs", RichLog).write(Text(text, style=th.WARN))

    def redraw(self):
        log = self.query_one("#msgs", RichLog); log.clear()
        shown = [m for m in bus.load() if acts.matches(m, self.filter)]
        for m in shown[-200:]: self.show_msg(m)
        if self.filter: log.border_title = f"Messages · filter {acts.describe_filter(self.filter)} · {len(shown)} match"
        else: log.border_title = "Messages"

    def action_clear_runs(self):
        self.query_one(f"#run-{self.query_one('#runs', TabbedContent).active[4:]}", RichLog).clear()
    def action_toggle_full(self):
        self.st.full = not self.st.full; self.notify(f"full bodies {'on' if self.st.full else 'off'}")
    def action_show_help(self):
        self.query_one("#msgs", RichLog).write(Text(getattr(bus, "HELP", "") +
            "\n  /clear  /show A3  Ctrl+T tasks  Ctrl+L clear run view  Ctrl+F full bodies  Ctrl+Q quit"
            "\n  Rule: check + status at work boundaries; before bye always final post, then fresh read."
            "\n  v7: @codex text  asks which of Codex's open questions it answers (only ticked ones close)"
            "\n      F2 or /approve  approval form: one agent, one action, one target, expires (/approve @codex merge PR 351 = 24 h)"
            "\n      F3 or /filter from:codex kind:ask topic:v7 words   (/filter off)   /thread A77  history of one message", style=th.WARN))

if __name__ == "__main__":
    BusUI().run()
