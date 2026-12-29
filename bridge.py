"""LatchCrew Desktop backend bridge.

Loads the live LatchCrew bus Python modules (bus, dispatch, doctor, limits) and the shared bus_actions rules
from the configured bus directory so the desktop .exe shares 100% of the bus's
protocol rules, locks, approvals, and state with zero reimplementation.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import re
import subprocess
import sys
import threading
import types
import hashlib
from datetime import datetime, timezone
from pathlib import Path
from app_version import VERSION
from core import updater as release_updater
from core.project_evidence import ProjectEvidence, running_places
from core.work_stages import StageCache, _repo as github_repo, _run as run_quietly

import agent_permissions
import agent_setup
import agent_tools
import agent_usage
import console_settings
import diagnostics
import flow_graph
import local_mods
import party_names
import project_overview
import projects
import ui_prefs
import whats_new
import work_items
from lifecycle import DispatcherController

AGENTS = party_names.AGENTS   # every agent seat; experimental ones show only once set up
STOCK = "".join(x for x in AGENTS if x not in party_names.EXPERIMENTAL)
ALL_PARTIES = AGENTS + "R"

# Look per letter; display names come from the bus (names.json).
LOOKS = {
    "A": {"color": "#F59E0B", "icon": "◆", "role": "Claude Code"},
    "S": {"color": "#38BDF8", "icon": "▲", "role": "Codex"},
    "G": {"color": "#A855F7", "icon": "●", "role": "Antigravity"},
    "P": {"color": "#EC4899", "icon": "■", "role": "GitHub Copilot CLI (experimental)"},
    "X": {"color": "#64748B", "icon": "✚", "role": "Grok Build (experimental)"},
    "L": {"color": "#64748B", "icon": "◉", "role": "Local API (experimental)"},
    "R": {"color": "#22C55E", "icon": "★", "role": "Owner"},
    "D": {"color": "#94A3B8", "icon": "◇", "role": "System"},
}

GEMINI_SESSION = {"cli": "agy CLI", "ide": "Android Studio"}


def resolve_bus_dir(explicit: str | None = None) -> Path:
    """Locate the live bus folder. A folder named with --bus-dir or LATCHCREW_DIR (formerly AGENTBUS_DIR) must be a bus:
    a typo there never falls back to the live one."""
    from_env = "LATCHCREW_DIR" if os.environ.get("LATCHCREW_DIR") else "AGENTBUS_DIR"
    named = explicit or os.environ.get(from_env)
    base = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
    # "agentbus" is the folder name buses had before the LatchCrew rename.
    candidates = [Path(named)] if named else [
        folder / name for folder in (base, base.parent, base.parent.parent) for name in ("latchcrew", "agentbus")
    ] + [
        Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "LatchCrew" / "bus",
    ]
    for c in candidates:
        if (c / "bus.py").is_file():
            return c.resolve()
    if named:
        raise FileNotFoundError(f"{named} has no bus.py (from {'--bus-dir' if explicit else from_env}).")
    raise FileNotFoundError(
        "Could not locate a bus folder containing bus.py. Pass --bus-dir <path> or set LATCHCREW_DIR."
    )


class BusBridge:
    """Thread-safe API exposed to the WebView2 desktop frontend."""

    def __init__(self, bus_dir: str | Path, readonly: bool = False):
        self._bus_dir = Path(bus_dir).resolve()
        self.readonly = readonly
        self._lock = threading.RLock()
        self._doctor_lines: list[str] = []
        self._doctor_running = False
        self._doctor_ran = False
        self._doctor_timer = None
        self._agy_text: dict[tuple, str] = {}
        self._st = types.SimpleNamespace(topic=None, mute=set(), full=False)
        self._usage = agent_usage.UsageTracker()
        self._work_stages = StageCache()
        self._evidence = ProjectEvidence()
        self._merged_prs: set[tuple[str, int]] = set()   # (project, PR) pairs GitHub confirmed as merged
        self._merges_known: bool | None = None   # False while the first check is still running
        self._prev_running: dict[str, bool] = {}
        self._local_mods_cache: tuple[float, dict] | None = None

        # Import live bus modules from bus_dir
        bstr = str(self._bus_dir)
        if bstr not in sys.path:
            sys.path.insert(0, bstr)
        import bus, dispatch, doctor, limits
        import bus_actions as acts   # the bus folder's copy if it has one, else the one shipped with the app
        self._bus = bus
        self._dispatch = dispatch
        self._doctor = doctor
        self._limits = limits
        self._acts = acts
        self._lifecycle = DispatcherController(self._bus_dir, readonly=readonly)
        self._update_info = None
        self._update_file = None
        self._update = {"configured": True, "repo": "rickethyo/LatchCrew", "current_version": VERSION, "latest_version": None,
                        "update_available": False, "phase": "idle", "progress": 0,
                        "error": "", "release_url": "https://github.com/rickethyo/LatchCrew/releases", "notes": "",
                        "release": None, "verified": False, "downloaded_path": "", "checked_at": ""}
        self._update_timer = None
        self._on_update_found = None   # app.py sets this to flash the taskbar when a new version appears

    # ---- helpers ----
    def _meta(self, name: str) -> dict:
        letter = next((x for x, n in self._bus.NAMES.items() if n == name), "D")
        return {"letter": letter, **LOOKS[letter]}

    def _parties(self) -> dict:
        """Letter -> what the UI shows for that party."""
        return {x: {"name": self._bus.NAMES[x], "color": LOOKS[x]["color"], "icon": LOOKS[x]["icon"]} for x in LOOKS}

    @staticmethod
    def _iso(stamp: str) -> str:
        """'2026-12-15 02:35:20Z' -> '2026-12-15T02:35:20Z'. The UI turns UTC into Eastern time."""
        return stamp.replace(" ", "T", 1) if stamp else ""

    def _attach_receipts(self, rows: list[dict], msgs) -> list[dict]:
        """Who read and who took each message. Empty on a core without receipts (v7)."""
        for row in rows:
            row.update(receipts=[], taken=[], needsTake=False)
        if not rows or not hasattr(self._bus, "read_receipts"):
            return rows
        reads: dict[str, list] = {}
        for r in self._bus.read_receipts(ids=[row["id"] for row in rows]):
            reads.setdefault(r["id"], []).append({
                "letter": r["letter"], "name": self._bus.NAMES.get(r["letter"], r["letter"]),
                "session_id": r["session_id"], "session_kind": r["session_kind"],
                "time": self._iso(r["time"]) or None, "how": r["how"],
            })
        taken = {x: self._bus.taken_ids(x) for x in AGENTS}
        by_id = {m.id: m for m in msgs}
        for row in rows:
            m = by_id[row["id"]]
            row["receipts"] = reads.get(m.id, [])
            if m.kind not in ("ask", "handoff", "approve"):
                continue
            for x in AGENTS:
                name = self._bus.NAMES[x]
                if not self._bus.for_me(m, x):
                    continue
                answered = any(n.frm == name and m.id in self._bus.ids_in(" ".join([*n.re, *n.closes])) for n in msgs)
                if m.id in taken[x] or answered:
                    row["taken"].append({"letter": x, "name": name})
                elif m.kind != "ask" and not row["isRevoked"]:
                    row["needsTake"] = True
        return rows

    def mark_visible_read(self, ids) -> dict:
        """the owner has seen these: the UI calls this only for cards on screen in a visible window."""
        if self.readonly:
            return {"ok": False, "output": "Read-only preview mode."}
        with self._lock:
            try:
                known = {m.id for m in self._bus.load()}
                wanted = [i for i in dict.fromkeys(ids or []) if i in known]
                if hasattr(self._bus, "read_receipts"):
                    self._bus.mark_read("R", wanted, how="show", session_kind="console", visible=True)
                else:
                    seen = self._bus.read_ids("R")
                    self._bus.mark_read("R", [i for i in wanted if i not in seen])
                return {"ok": True, "marked": len(wanted)}
            except (OSError, ValueError, TypeError) as e:
                return {"ok": False, "output": str(e)}

    def _who_label(self, m) -> tuple[str, str]:
        s = m.fields.get("session") or ""
        if m.frm == self._bus.NAMES["G"] and s in GEMINI_SESSION:
            return m.frm, GEMINI_SESSION[s]
        if s in ("cli", "remote", "ide"):
            return m.frm, s
        return m.frm, ""

    def _dispatcher_on(self) -> bool:
        return self._lifecycle.status()["running"]

    def _running_map(self, dispatched_ids: dict[str, set[str]] | None = None) -> dict[str, bool]:
        if not self._dispatcher_on():
            return {x: False for x in AGENTS}
        states = {x: False for x in AGENTS}
        pids = {}
        logged_ids = {}
        log = self._bus.rd(self._log("dispatch.log")).splitlines()
        for line in log:
            msg = line[21:]
            if msg.startswith("dispatcher up"):
                pids.clear()
                for x in AGENTS:
                    states[x] = False
            else:
                for x in AGENTS:
                    name = self._bus.NAMES[x]
                    if msg.startswith(f"started {name} "):
                        match = re.search(r"\(pid (\d+)\)(?: for ([^[]+))?", msg)
                        pids[x] = int(match.group(1)) if match else None
                        if dispatched_ids is not None:
                            logged_ids[x] = (pids[x], self._bus.ids_in(match.group(2))) if match else (None, ())
                        states[x] = True
                    elif msg.startswith(f"{name} exited"):
                        pids.pop(x, None)
                        logged_ids.pop(x, None)
                        states[x] = False
        for x, pid in pids.items():
            states[x] = isinstance(pid, int) and self._dispatch.alive(pid)
        # Dispatcher restarts can leave a CLI alive without a new start event.
        for x in AGENTS:
            session = self._bus.active_session(x)
            pid = session.get("pid") if session else None
            if isinstance(pid, int) and pid > 0 and self._dispatch.alive(pid):
                states[x] = True
                pids[x] = pid
        if dispatched_ids is not None:
            for x, (pid, ids) in logged_ids.items():
                if ids and states[x] and pids.get(x) == pid:
                    dispatched_ids[x] = set(ids)
        return states

    def _sync_progress(self) -> dict:
        try:
            data = json.loads(self._bus.rd(str(self._bus_dir / "state" / "sync-progress.json"), "{}"))
        except (ValueError, TypeError):
            return {}
        if not isinstance(data, dict):
            return {}
        pid = data.get("pid")
        if data.get("phase") == "running" and isinstance(pid, int) and not self._dispatch.alive(pid):
            data.update(phase="failed", summary="Sync was interrupted", current="",
                        error="The sync process stopped before finishing. Run /sync again.")
        return data

    def _serialize_msg(self, m, open_ask_ids: set[str], revoked: set[str]) -> dict:
        frm, sess_tag = self._who_label(m)
        meta = self._meta(frm)
        raw_lines = m.text.splitlines()
        # Separate header metadata vs body lines cleanly
        first_line = raw_lines[1].strip() if len(raw_lines) > 1 else m.first
        # Strip redundant leading kind prefix ("ASK: ", "FYI: ", "APPROVE: ", "MINI HANDOFF: ", etc.) for clean card typography
        subject = re.sub(r"^(ASK|FYI|APPROVE|MINI\s+HANDOFF|HANDOFF|DONE):\s*", "", first_line, flags=re.I)

        body_lines: list[str] = []
        in_body = False
        for line in raw_lines[2:]:
            stripped = line.strip()
            if not in_body:
                if not stripped:
                    in_body = True
                    continue
                # Skip structured header lines already shown as badges
                if re.match(r"^(closes|approved-by|action|target|expires|session|job|source|relayed-by|scope|quote|where|branch|commit|tests|purpose|project|pr|evidence|work|from-work|step):", stripped, re.I):
                    continue
            if stripped.startswith(("session: ", "job: ")):
                continue
            body_lines.append(line)
        while body_lines and not body_lines[0].strip():
            body_lines.pop(0)
        while body_lines and not body_lines[-1].strip():
            body_lines.pop()

        is_open_ask = m.kind == "ask" and m.id in open_ask_ids
        is_revoked = m.kind == "approve" and m.id in revoked
        is_chat_approve = m.kind == "approve" and m.frm != self._bus.NAMES["R"]

        return {
            "id": m.id,
            "attachments": [{"name": n, "kind": self._bus.kind_of(n) or "file"} for n in self._bus.attachments_of(m)]
                           if hasattr(self._bus, "attachments_of") else [],
            "frm": frm,
            "letter": meta["letter"],
            "color": meta["color"],
            "icon": meta["icon"],
            "session": sess_tag,
            "to": list(m.to),
            "topic": m.topic if m.topic and m.topic != "-" else "",
            "project": self._bus.project_of(m),
            "kind": m.kind,
            "when": self._iso(m.when),
            "timeShort": m.when[11:19] if len(m.when) >= 19 else m.when,
            "dateShort": m.when[5:16] if len(m.when) >= 16 else m.when,
            "re": list(m.re),
            "closes": list(m.closes),
            "waiting": [self._bus.NAMES.get(w, w) for w in getattr(m, "waiting", ())],
            "waitingLetters": list(getattr(m, "waiting", ())),
            "subject": subject,
            "body": "\n".join(body_lines),
            "isOpenAsk": is_open_ask,
            "isRevoked": is_revoked,
            "isChatApprove": is_chat_approve,
            "job": m.fields.get("job", ""),
            "action": m.fields.get("action", ""),
            "target": m.fields.get("target", ""),
            "expires": m.fields.get("expires", ""),
            "branch": m.fields.get("branch", ""),
            "commit": m.fields.get("commit", ""),
            "tests": m.fields.get("tests", ""),
            "purpose": m.fields.get("purpose", ""),
            "work": m.fields.get("work", ""),
            "fromWork": m.fields.get("from-work", ""),
            "step": m.fields.get("step", ""),
        }

    def _configured_agents_map(self) -> dict[str, dict]:
        try:
            configured = agent_setup.read_config(self._bus_dir)["config"].get("agents", {})
            return configured if isinstance(configured, dict) else {}
        except (OSError, ValueError, AttributeError, TypeError):
            return {}

    @staticmethod
    def _extract_usage_metrics(payload: dict) -> dict:
        """Allowlist-only parser for Local/run usage metrics; never reads reasoning text or secrets."""
        if not isinstance(payload, dict):
            return {}
        def _first(*keys):
            for k in keys:
                if payload.get(k) is not None:
                    return payload.get(k)
            return None

        tok = agent_usage._clean_positive_int(_first("total_tokens", "totalTokens", "tokens"))
        ptok = agent_usage._clean_positive_int(_first("prompt_tokens", "promptTokens", "input_tokens", "inputTokens"))
        ctok = agent_usage._clean_positive_int(_first("completion_tokens", "completionTokens", "output_tokens", "outputTokens"))
        cached_raw = _first("cached_tokens", "cachedTokens")
        if cached_raw is None and isinstance(payload.get("prompt_tokens_details"), dict):
            cached_raw = payload["prompt_tokens_details"].get("cached_tokens")
        cached = agent_usage._clean_positive_int(cached_raw)
        if tok is None and (ptok is not None or ctok is not None):
            tok = (ptok or 0) + (ctok or 0)
        tps = agent_usage._clean_positive_float(
            _first("tokens_per_second", "tokensPerSecond", "predicted_per_second", "tok_per_sec"),
            1,
        )
        req_ms = agent_usage._clean_positive_int(
            _first("request_ms", "requestMs", "elapsed_ms", "elapsedMs", "latency_ms", "latencyMs")
        )
        reqs = agent_usage._clean_positive_int(_first("requests", "requestCount"))
        return {
            "lastTokens": tok,
            "promptTokens": ptok,
            "completionTokens": ctok,
            "cachedTokens": cached,
            "tokensPerSecond": tps,
            "requestMs": req_ms,
            "requests": reqs,
        }

    def _read_local_metrics_file(self, letter: str) -> dict:
        """Read optional adapter-written state/<letter>.metrics.json (allowlisted numeric metrics only)."""
        path = os.path.join(self._bus.D["state"], f"{letter}.metrics.json")
        if not os.path.isfile(path):
            return {}
        try:
            with open(path, "rb") as handle:
                raw = handle.read(65536).decode("utf-8-sig", errors="replace")
            payload = json.loads(raw)
        except (OSError, ValueError):
            return {}
        if not isinstance(payload, dict):
            return {}
        out = {k: v for k, v in self._extract_usage_metrics(payload).items() if v is not None}
        obs_at = agent_usage._normalize_iso(payload.get("observed_at") or payload.get("observedAt"))
        if obs_at:
            out["lastRunAt"] = obs_at
        return out

    def _dispatch_run_metrics(self, now: datetime) -> tuple[dict[str, int], dict[str, dict]]:
        """Parse dispatch.log tail once for hourly run counts and per-agent run timing/token metrics."""
        counts = {x: 0 for x in AGENTS}
        metrics: dict[str, dict] = {x: {} for x in AGENTS}
        log_path = self._log("dispatch.log")
        if not os.path.exists(log_path):
            return counts, metrics
        aliases = party_names.aliases(self._bus_dir)
        for x in AGENTS:
            aliases[self._bus.NAMES[x].casefold()] = x
        cutoff = now.timestamp() - 3600
        started_at: dict[str, float] = {}
        tokens_hour = {x: 0 for x in AGENTS}
        usage_prefix = getattr(self._bus, "RUN_USAGE_PREFIX", "run usage ")

        for line in self._bus.rd(log_path).splitlines()[-400:]:
            if len(line) < 22:
                continue
            try:
                ts = self._bus.parse_t(line[:20]).timestamp()
            except Exception:
                continue
            rest_line = line[21:]
            if rest_line.startswith("started "):
                agent_tok = rest_line[8:].split(" ", 1)[0].strip().casefold()
                letter = aliases.get(agent_tok)
                if letter in counts:
                    if ts >= cutoff:
                        counts[letter] += 1
                    started_at[letter] = ts
                continue
            if rest_line.startswith(usage_prefix):
                try:
                    payload = json.loads(rest_line[len(usage_prefix):])
                except ValueError:
                    continue
                if not isinstance(payload, dict):
                    continue
                letter = aliases.get(str(payload.get("agent") or "").strip().casefold())
                if letter not in metrics:
                    continue
                extracted = self._extract_usage_metrics(payload)
                m = metrics[letter]
                for key, val in extracted.items():
                    if val is not None:
                        m[key] = val
                    else:
                        m.pop(key, None)
                tok = extracted.get("lastTokens")
                if tok is not None and ts >= cutoff:
                    tokens_hour[letter] += tok
                continue
            m_exit = re.match(r"^(.+?)\s+exited\s+\((-?\d+)\)\s*$", rest_line)
            if m_exit:
                letter = aliases.get(m_exit.group(1).strip().casefold())
                if letter in metrics:
                    m = metrics[letter]
                    m["lastExitCode"] = int(m_exit.group(2))
                    m["lastRunAt"] = self._iso(line[:20])
                    start_ts = started_at.pop(letter, None)
                    if start_ts is not None:
                        dt = ts - start_ts
                        if 0 <= dt <= 21600:
                            m["lastRunMs"] = max(1, int(round(dt * 1000)))

        for x in AGENTS:
            if tokens_hour[x] > 0:
                metrics[x]["tokensLastHour"] = tokens_hour[x]
        return counts, metrics

    def _runs_last_hour(self, now: datetime) -> dict[str, int]:
        """Count dispatcher-started headless runs per agent in the last 60 minutes from dispatch.log."""
        return self._dispatch_run_metrics(now)[0]

    def _usage_targets(self, letter: str | None = None) -> dict[str, list[str] | None]:
        """Provider -> command map for configured/shown agents (or one specific agent)."""
        cfg_agents = self._configured_agents_map()
        if letter:
            letters = [letter] if letter in AGENTS else []
        else:
            letters = list(self._shown_agents(self._running_map()))
        targets: dict[str, list[str] | None] = {}
        for x in letters:
            acfg = cfg_agents.get(x) if isinstance(cfg_agents.get(x), dict) else {}
            cmd = acfg.get("cmd") if isinstance(acfg.get("cmd"), list) else None
            provider = agent_usage.provider_for_agent(x, cmd)
            if provider in agent_usage.SUPPORTED_PROVIDERS and provider not in targets:
                targets[provider] = cmd
        return targets

    def start_usage(self) -> dict:
        """Enable background TTL usage refresh and warm the cache without blocking startup."""
        self._usage.enable_auto(True)
        started = self._usage.refresh(self._usage_targets(), force=False)
        return {"ok": True, "refreshing": bool(started or self._usage.is_refreshing()), "started": started}

    def refresh_usage(self, letter: str | None = None, force: bool = True) -> dict:
        """Trigger a non-blocking read-only quota refresh for one agent or all active agents."""
        self._usage.enable_auto(True)
        targets = self._usage_targets(letter)
        if not targets:
            return {"ok": True, "refreshing": False, "started": [], "output": "No agents with a supported live quota CLI."}
        started = self._usage.refresh(targets, force=bool(force))
        if started:
            labels = ", ".join(agent_usage.PROVIDER_LABELS.get(p, p) for p in started)
            msg = f"Refreshing usage for {labels}…"
        elif self._usage.is_refreshing():
            msg = "Usage refresh already in progress…"
        else:
            msg = "Usage is up to date."
        return {"ok": True, "refreshing": bool(started or self._usage.is_refreshing()), "started": started, "output": msg}

    def _shown_agents(self, running: dict[str, bool]) -> str:
        """Agents the main view shows: the ones set up and turned on in agents.json, plus any still running.
        With no readable agents.json, or none in it yet, all agents show (nothing is set up to go by)."""
        configured = self._configured_agents_map()
        if not configured:
            return STOCK
        return "".join(x for x in AGENTS if running.get(x) or (
            isinstance(configured.get(x), dict) and configured[x].get("enabled", True) is not False))

    def _serialize_agents(self, msgs, now: datetime, running: dict[str, bool], shown: str = STOCK) -> list[dict]:
        cfg_agents = self._configured_agents_map()
        runs_in_hour, run_metrics = self._dispatch_run_metrics(now)

        # Refresh provider quota automatically right after a headless run exits (when auto-refresh is active).
        if self._usage.is_auto_enabled():
            finished_targets: dict[str, list[str] | None] = {}
            for x in AGENTS:
                if self._prev_running.get(x) and not running.get(x):
                    acfg = cfg_agents.get(x) if isinstance(cfg_agents.get(x), dict) else {}
                    cmd = acfg.get("cmd") if isinstance(acfg.get("cmd"), list) else None
                    provider = agent_usage.provider_for_agent(x, cmd)
                    if provider in agent_usage.SUPPORTED_PROVIDERS:
                        finished_targets[provider] = cmd
            if finished_targets:
                self._usage.refresh(finished_targets, force=True)
        self._prev_running = {x: bool(running.get(x)) for x in AGENTS}

        out = []
        for x in ALL_PARTIES:
            if x != "R" and x not in shown:
                continue
            name = self._bus.NAMES[x]
            meta = self._meta(name)
            seen = self._bus.rd(os.path.join(self._bus.D["state"], f"{x}.seen")).strip()
            st_raw = self._bus.rd(os.path.join(self._bus.D["state"], f"{x}.status")).strip()
            offline_flag = os.path.exists(os.path.join(self._bus.D["state"], f"{x}.offline"))
            is_running = x != "R" and running.get(x, False)

            mins = None
            if seen:
                try:
                    mins = max(0, int((now - self._bus.parse_t(seen)).total_seconds() // 60))
                except Exception:
                    mins = None

            state = "offline"
            state_label = "OFFLINE"
            if is_running:
                state, state_label = "running", "RUNNING"
            elif seen and not offline_flag:
                if mins is not None and mins < 5:
                    state, state_label = "live", f"LIVE · {mins}m"
                else:
                    state, state_label = "idle", f"SEEN {mins}m" if mins is not None else "SEEN"

            session = self._bus.last_session(x, msgs) if x != "R" else ""
            fin = self._bus.finished(x) if x != "R" else ""
            pause = self._bus.pause_of(x) if x != "R" else None
            blocked = self._bus.rd(os.path.join(self._bus.D["state"], f"{x}.blocked")).strip() if x != "R" else ""

            alert = ""
            alert_kind = ""
            if pause:
                pkind = pause.get("kind")
                if pkind == "limit":
                    state, state_label = "limited", f"LIMITED {self._limits.local(pause.get('until'))}"
                    alert, alert_kind = f"Usage limit until {self._limits.local(pause.get('until'))}", "warn"
                elif pkind == "solo":
                    state, state_label = "paused", "PAUSED (SOLO)"
                    alert, alert_kind = "Paused in solo mode", "warn"
                else:
                    state, state_label = "auth", "SIGNED OUT"
                    alert, alert_kind = f"Signed out — sign in, then /resume {name.lower()}", "error"
            elif blocked:
                state, state_label = "blocked", "BLOCKED"
                alert, alert_kind = blocked[:120], "error"
            elif fin and not is_running and state == "offline":
                state, state_label = "finished", "DONE"

            status_text = ""
            if "|" in st_raw and not pause:
                status_text = re.sub(r"^\[\w+\]\s*", "", st_raw.split("|", 1)[1].strip())

            usage = None
            if x != "R":
                acfg = cfg_agents.get(x) if isinstance(cfg_agents.get(x), dict) else {}
                cmd = acfg.get("cmd") if isinstance(acfg.get("cmd"), list) else None
                try:
                    max_runs = max(0, int(acfg.get("max_runs_per_hour", 12)))
                except (TypeError, ValueError):
                    max_runs = 12
                try:
                    timeout_mins = max(1, int(acfg.get("timeout_minutes", 30)))
                except (TypeError, ValueError):
                    timeout_mins = 30
                used_runs = runs_in_hour.get(x, 0)
                run_cap = {
                    "used": used_runs,
                    "limit": max_runs,
                    "timeoutMinutes": timeout_mins,
                    "reached": max_runs > 0 and used_runs >= max_runs,
                }
                cooldown = {
                    "active": bool(pause),
                    "kind": str((pause or {}).get("kind") or ""),
                    "until": agent_usage._epoch_to_iso((pause or {}).get("until")) if pause and pause.get("until") else "",
                    "untilLocal": self._limits.local(pause.get("until")) if pause and pause.get("kind") == "limit" else "",
                    "reason": agent_usage._sanitize_note((pause or {}).get("reason") or "", 160) if pause else "",
                }
                local_stats_input = dict(run_metrics.get(x) or {})
                if agent_usage.provider_for_agent(x, cmd) == "local":
                    file_metrics = self._read_local_metrics_file(x)
                    if file_metrics:
                        # Adapter snapshot provides per-request API tokens/timing; keep dispatch.log lastRunMs/tokensLastHour when absent.
                        local_stats_input.update(file_metrics)
                usage = self._usage.snapshot_for_agent(
                    x,
                    cmd,
                    run_cap=run_cap,
                    cooldown=cooldown,
                    local_run_stats=local_stats_input,
                )

            out.append({
                "letter": x,
                "canLead": x in AGENTS and isinstance(cfg_agents.get(x), dict)
                           and cfg_agents[x].get("enabled", True) is not False,
                "name": name,
                "role": meta["role"],
                "color": meta["color"],
                "icon": meta["icon"],
                "running": is_running,
                "state": state,
                "stateLabel": state_label,
                "session": session or "",
                "finishedAt": self._iso(fin[:20]) if fin else "",
                "status": status_text,
                "alert": alert,
                "alertKind": alert_kind,
                "minsAgo": mins,
                "usage": usage,
                "branchStatus": work_items.branch_status(
                    self._bus.rd(os.path.join(self._bus.D["state"], f"{x}.align"))) if x != "R" else None,
            })
        return out

    def _letter_of(self, name: str) -> str:
        """A sender or recipient name as its letter: "D" for the dispatcher, "" for 'all' or anyone unknown."""
        if name == "Dispatcher": return "D"
        return self._bus.LETTER.get(str(name).casefold(), "")

    def _serialize_needs(self, msgs) -> list[dict]:
        out = []
        for m in self._bus.open_asks(msgs):
            if "R" in m.waiting:
                is_app = bool(re.search(r"\bapprov", m.first, re.I))
                meta = self._meta(m.frm)
                out.append({
                    "key": f"msg:{m.id}",
                    "severity": "warn",
                    "badge": "APPROVAL" if is_app else "ASK",
                    "id": m.id,
                    "frm": m.frm,
                    "icon": meta["icon"],
                    "color": meta["color"],
                    "text": re.sub(r"^ASK:\s*", "", m.first, flags=re.I),
                    "hint": f"Reply @{m.frm.lower()} or /close {m.id}",
                })
            elif m.frm == "Dispatcher":
                out.append({
                    "key": f"msg:{m.id}",
                    "severity": "info",
                    "badge": "ALIGN",
                    "id": m.id,
                    "frm": "Dispatcher",
                    "icon": "◇",
                    "color": "#94A3B8",
                    "text": f"{', '.join(m.to)}: {re.sub(r'^ASK:\s*', '', m.first, flags=re.I)}",
                    "hint": f"/close {m.id}",
                })
        # Only agents set up and turned on: a removed agent's old pause or block file isn't the owner's to clear.
        for x in self._bus.active_agents():
            name = self._bus.NAMES[x]
            meta = self._meta(name)
            p = self._bus.pause_of(x)
            if p:
                kind = p.get("kind")
                txt = {
                    "limit": f"Limited until {self._limits.local(p.get('until'))}",
                    "solo": "Paused (solo mode)",
                }.get(kind, "Signed out — sign in required")
                out.append({
                    "key": f"agent:{x}",
                    "severity": "error" if kind == "auth" else "warn",
                    "badge": "AUTH" if kind == "auth" else "PAUSED",
                    "id": x,
                    "frm": name,
                    "icon": meta["icon"],
                    "color": meta["color"],
                    "text": f"{name}: {txt}",
                    "hint": f"/resume {name.lower()}",
                })
            blocked = self._bus.rd(os.path.join(self._bus.D["state"], f"{x}.blocked")).strip()
            if blocked:
                out.append({
                    "key": f"agent:{x}",
                    "severity": "error",
                    "badge": "BLOCKED",
                    "id": x,
                    "frm": name,
                    "icon": meta["icon"],
                    "color": meta["color"],
                    "text": f"{name} not started: {blocked[:100]}",
                    "hint": "Inspect & fix checkout",
                })
        for n, l in enumerate(self._doctor_lines):
            if l.startswith(("FAIL", "warn")) and not self._bus.acked(l):
                is_fail = l.startswith("FAIL")
                out.append({
                    "key": f"doc:{n}",
                    "severity": "error" if is_fail else "warn",
                    "badge": "FAIL" if is_fail else "WARN",
                    "id": f"doc-{n}",
                    "frm": "Doctor",
                    "icon": "◇",
                    "color": "#F87171" if is_fail else "#FBBF24",
                    "text": l[5:].strip(),
                    "hint": "Fix & /doctor" if is_fail else "/ack to dismiss",
                })
        return out

    def _log(self, name: str) -> str:
        return self._bus.log_file(name, create=False)

    def _parse_run_lines(self, letter: str, limit: int = 120) -> list[dict]:
        p = self._log(f"{letter}.run.log")
        if not os.path.exists(p):
            return []
        try:
            with open(p, "rb") as f:
                f.seek(0, os.SEEK_END)
                size = f.tell()
                f.seek(max(0, size - 80_000))
                data = f.read()
            if size > 80_000:
                nl = data.find(b"\n")
                if nl >= 0:
                    data = data[nl + 1:]
            raw_lines = data.decode("utf-8", "replace").splitlines()[-limit:]
        except OSError:
            return []

        items: list[dict] = []
        agy_buf: dict[tuple, str] = {}
        for line in raw_lines:
            s = line.rstrip("\r\n")
            if not s:
                continue
            if not s.startswith("{"):
                if s.startswith("===== "):
                    items.append({"kind": "banner", "text": s})
                else:
                    items.append({"kind": "text", "text": s})
                continue
            try:
                ev = json.loads(s)
            except ValueError:
                items.append({"kind": "text", "text": s})
                continue
            if not isinstance(ev, dict) or not ("type" in ev or "event" in ev):
                items.append({"kind": "text", "text": s})
                continue

            parts: list[tuple[str, str]] = []
            if "event" in ev:
                if ev["event"] == "result":
                    r = ev.get("result") or {}
                    parts.append(("finished", f"finished: {r.get('status', '')} {r.get('num_turns', '')} turns"))
                else:
                    u = ev.get("step_update") or {}
                    info, done = u.get("tool_info") or {}, u.get("state") == "DONE"
                    if u.get("step_type") == "tool":
                        if not done:
                            args = info.get("parameters") or {}
                            parts.append(("tool", f"{u.get('tool_name')}: {' '.join(str(v) for v in args.values())[:160]}"))
                        else:
                            out = str(info.get("output") or info.get("error") or "").strip().splitlines()
                            parts.append(("result", out[-1][:160] if out else "(ok)"))
                    else:
                        key = (u.get("conversation_id"), u.get("step_index"))
                        txt = agy_buf.pop(key, "") + (u.get("text_delta") or "")
                        if not done:
                            if txt:
                                agy_buf[key] = txt
                        elif txt.strip():
                            parts.append(("text", txt.strip()))

            msg = ev.get("message") if isinstance(ev.get("message"), dict) else {}
            for c in msg.get("content", []) if isinstance(msg.get("content"), list) else []:
                if c.get("type") == "text" and c.get("text", "").strip():
                    parts.append(("text", c["text"].strip()))
                elif c.get("type") == "tool_use":
                    inp = c.get("input", {})
                    arg = inp.get("command") or inp.get("file_path") or inp.get("pattern") or ""
                    parts.append(("tool", f"{c.get('name')}: {str(arg)[:160]}"))
                elif c.get("type") == "tool_result":
                    out = c.get("content")
                    out = out if isinstance(out, str) else json.dumps(out)[:200]
                    parts.append(("result", out.strip().splitlines()[0][:160] if out.strip() else "(ok)"))

            for k in ("text", "content", "delta"):
                if isinstance(ev.get(k), str) and ev[k].strip():
                    parts.append(("text", ev[k].strip()))

            if ev.get("type") == "result":
                cost = f", ${ev['total_cost_usd']:.3f}" if ev.get("total_cost_usd") else ""
                parts.append(("finished", f"finished: {ev.get('subtype', '')} {ev.get('num_turns', '')} turns{cost}"))

            for kind, val in parts:
                items.append({"kind": kind, "text": val})
        return items[-80:]

    def _conversations(self, serialized, msgs, open_ids, revoked):
        """Related explicit replies share one root; grouping never closes a question."""
        by_id = {m.id: m for m in msgs}
        parent = {m.id: m.id for m in msgs}
        order = {m.id: n for n, m in enumerate(msgs)}
        def find(mid):
            while parent[mid] != mid:
                parent[mid] = parent[parent[mid]]
                mid = parent[mid]
            return mid
        for m in msgs:
            for linked in self._bus.links(m):
                if linked not in parent or self._bus.project_of(m) != self._bus.project_of(by_id[linked]): continue
                a, b = find(m.id), find(linked)
                if a != b:
                    older, newer = sorted((a, b), key=lambda mid: order[mid])
                    parent[newer] = older
        groups = {}
        for row in serialized:
            root = find(row["id"])
            row["thread_id"] = root
            groups.setdefault(root, []).append(row)
        result = []
        def unseen(row):   # an agent's message the owner has not read yet
            return row.get("letter") != "R" and not any(r.get("letter") == "R" for r in row.get("receipts") or [])
        for root, rows in groups.items():
            root_row = next((row for row in rows if row["id"] == root), None)
            if root_row is None:
                root_row = self._attach_receipts([self._serialize_msg(by_id[root], open_ids, revoked)], msgs)[0]
                root_row["thread_id"] = root
            result.append({"id": root, "root": root_row, "messages": rows,
                "reply_count": sum(find(m.id) == root and m.id != root for m in msgs),
                "open_count": sum(find(mid) == root for mid in open_ids),
                "latest_when": rows[-1]["when"],
                "unread_count": sum(unseen(r) for r in rows if r["id"] != root)})
        result.sort(key=lambda t: t["latest_when"])   # newest activity last, so a new reply moves its thread to the bottom
        return result

    # ---- Public JS-callable API ----
    def get_snapshot(self, limit: int = 80, all_projects_for: str | None = None) -> dict:
        """Complete live state snapshot for the desktop UI."""
        with self._lock:
            now = datetime.now(timezone.utc)
            msgs = self._bus.load()
            open_asks = self._bus.open_asks(msgs)
            open_ids = {m.id for m in open_asks}
            revoked = self._bus.revoked_ids(msgs)
            project = self._bus.active_project() or {}
            project_id = project.get("id")
            all_projects = bool(project_id and all_projects_for == project_id)
            conversation = msgs if all_projects or not project_id else [
                m for m in msgs if self._bus.in_project(m, project_id)]
            running_ids: dict[str, set[str]] = {}
            running = self._running_map(running_ids)

            # Polling marks nothing read: see mark_visible_read.
            try:
                hidden = set(json.loads(self._bus.rd(str(self._bus_dir / "state" / "feed-hidden.json"), "[]")))
            except (ValueError, TypeError): hidden = set()
            feed = [m for m in conversation if m.id not in hidden or m.id in open_ids]
            serialized_msgs = self._attach_receipts([self._serialize_msg(m, open_ids, revoked) for m in feed[-limit:]], conversation)
            conversation_open_ids = {m.id for m in conversation} & open_ids
            threads = self._conversations(serialized_msgs, conversation, conversation_open_ids, revoked)
            topics = sorted({m["topic"] for m in serialized_msgs if m["topic"]})
            shown = self._shown_agents(running)
            agents = self._serialize_agents(msgs, now, running, shown)
            needs = self._serialize_needs(msgs)
            workitems = work_items.build_work_items(
                msgs, self._bus.links, open_asks, running, self._letter_of, iso=self._iso,
                projects=self._bus.known_projects() if hasattr(self._bus, "known_projects") else (),
                stage_cache=self._work_stages, running_ids=running_ids)
            self._merged_prs |= {(i["project"], i["pr"]) for i in workitems if i.get("merged") == "verified" and i.get("pr")}
            if not self._merges_known: self._merges_known = not self._work_stages.running()
            # Hide resolved work using the same reversible history preferences.
            # Open questions always remain visible, just as in Conversation.
            workitems = [item for item in workitems
                         if item["id"] not in hidden or item["openAsks"]]


            try:
                resolutions = json.loads(self._bus.rd(str(self._bus_dir / "state" / "work-resolutions.json"), "{}"))
            except (ValueError, TypeError):
                resolutions = {}
            for item in workitems:
                record = resolutions.get(item["id"], {}) if isinstance(resolutions, dict) else {}
                covered = set(record.get("messageIds", [])) if isinstance(record, dict) else set()
                new_work = any(m.id in item["messageIds"] and m.id not in covered
                               and m.kind in ("ask", "handoff") for m in msgs) if covered else False
                item["resolution"] = record if isinstance(record, dict) and not item["openAsks"] and not new_work else {}

            other_asks = []
            for m in open_asks:
                if "R" not in m.waiting and m.frm != "Dispatcher":
                    meta = self._meta(m.frm)
                    other_asks.append({
                        "key": f"msg:{m.id}",
                        "id": m.id,
                        "frm": m.frm,
                        "icon": meta["icon"],
                        "color": meta["color"],
                        "waiting": [self._bus.NAMES.get(w, w) for w in m.waiting],
                        "text": re.sub(r"^ASK:\s*", "", m.first, flags=re.I),
                        "when": self._iso(m.when),
                    })

            checklists = []
            try:
                for k in self._bus.all_tasks(msgs, include_done=False):
                    checklists.append({
                        "key": f"list:{k.slug}",
                        "slug": k.slug,
                        "members": [
                            {"name": self._bus.NAMES[w], "done": w in k.done}
                            for w in k.who
                        ],
                    })
            except Exception:
                pass

            claims = []
            for cl in self._bus.claim_list():
                since_raw = getattr(cl, "since", None)
                since_iso = (
                    since_raw.isoformat().replace("+00:00", "Z")
                    if hasattr(since_raw, "isoformat")
                    else (self._iso(since_raw) if isinstance(since_raw, str) else "")
                )
                claims.append({
                    "slug": cl.slug,
                    "owner": cl.owner,
                    "ownerLetter": self._letter_of(cl.owner),
                    "repo": getattr(cl, "repo", ""),
                    "paths": list(cl.paths),
                    "since": since_iso,
                })

            tasks = []
            try:
                for t in self._bus.load_tasks():
                    tasks.append({
                        "n": t["n"],
                        "name": t["name"],
                        "help": t.get("help", ""),
                        "usage": self._bus.task_usage(t),
                    })
            except Exception:
                pass

            disp_on = self._dispatcher_on()
            disp_paused = os.path.exists(os.path.join(self._bus.D["state"], "dispatch.paused"))
            disp_warn = self._bus.rd(self._dispatch.WARN).strip()

            return {
                "busDir": str(self._bus_dir),
                "readonly": self.readonly,
                "activeProject": {"id": project_id, "name": project.get("name") or project_id} if project_id else None,
                "conversationAllProjects": all_projects,
                "updater": dict(self._update),
                "localMods": self._local_mods_summary(),
                "dispatcher": {
                    "running": disp_on,
                    "paused": disp_paused,
                    "warn": disp_warn,
                },
                "agents": agents,
                "usageMeta": {
                    "refreshing": self._usage.is_refreshing(),
                    "auto": self._usage.is_auto_enabled(),
                    "supportedProviders": list(agent_usage.SUPPORTED_PROVIDERS),
                },
                "shownAgents": list(shown),
                "parties": self._parties(),
                "needs": needs,
                "openAsks": other_asks,
                "checklists": checklists,
                "claims": claims,
                "tasks": tasks,
                "topics": topics,
                "messages": serialized_msgs,
                "threads": threads,
                "workItems": workitems,
                "sync": self._sync_progress(),
                "totalMessages": len(conversation),
                "busMessageCount": len(msgs),
                "runs": {x: self._parse_run_lines(x) for x in AGENTS},
                "doctor": {
                    "running": self._doctor_running,
                    "ran": self._doctor_ran,
                    "lines": list(self._doctor_lines),
                },
            }

    def get_flow(self, run_id: str = "", seen: str = "") -> dict:
        """The active project's work as a graph: every run in short, and one run in full with its messages.
        run_id "notes" returns the messages that belong to no work. seen is when the owner last looked."""
        with self._lock:
            msgs = self._bus.load()
            open_asks = self._bus.open_asks(msgs)
            open_ids = {m.id for m in open_asks}
            project = self._bus.active_project() or {}
            pid = project.get("id") or ""
            shown = [m for m in msgs if self._bus.in_project(m, pid)]
            try: hidden = set(json.loads(self._bus.rd(str(self._bus_dir / "state" / "feed-hidden.json"), "[]")))
            except (ValueError, TypeError): hidden = set()
            try: last_seen = datetime.fromisoformat(str(seen).replace("Z", "+00:00")) if seen else None
            except ValueError: last_seen = None
            if last_seen and last_seen.tzinfo is None: last_seen = last_seen.replace(tzinfo=timezone.utc)
            claims = [{"slug": c.slug, "ownerLetter": self._letter_of(c.owner)} for c in self._bus.claim_list()]
            graph = flow_graph.Graph(
                shown, **self._graph_facts(), branches=self._project_branches(pid), open_asks=open_asks,
                merged={pr for p, pr in self._merged_prs if p == pid}, claims=claims, checking=self._merges_known is False, seen=last_seen)
            flow = graph.build(run_id, hidden=hidden - open_ids)
            wanted = {m["id"] for m in flow["run"]["messages"]} | set(flow["run"]["notes"]) if flow["run"] else \
                set(flow["looseNotes"]) if run_id == "notes" else set()
            revoked = self._bus.revoked_ids(msgs)
            rows = self._attach_receipts([self._serialize_msg(m, open_ids, revoked) for m in shown if m.id in wanted], shown)
            return {**flow, "checking": self._merges_known is False, "project": {"id": pid, "name": project.get("name") or pid}, "messages": {row["id"]: row for row in rows}}

    def _graph_facts(self) -> dict:
        """What every project's graph needs to know about the agents."""
        running_ids: dict[str, set[str]] = {}
        running = self._running_map(running_ids)
        return {"letter": self._letter_of, "active": self._bus.active_agents(), "taken": {x: self._bus.taken_ids(x) for x in AGENTS},
                "resolved": getattr(self._bus, "resolved_ids", set)(), "running": running, "running_ids": running_ids,
                "now": datetime.now(timezone.utc)}

    # ---- All Projects dashboard ----
    def get_overview(self, force: bool = False) -> dict:
        """One row for each project on the list, and what needs the owner in any of them. Changes nothing and never
        waits for GitHub: the facts are the last ones read, and force asks for a new check in the background."""
        with self._lock:
            try: listed = projects.recent(self._bus_dir)
            except (OSError, ValueError) as error: return {"ok": False, "output": str(error), "rows": [], "needs": [], "checking": False}
            msgs, saved, shared = self._bus.load(), self._project_notes(), self._graph_facts()
            known = {p["id"]: p for p in listed["projects"]}
            own = {pid: [m for m in msgs if self._bus.in_project(m, pid)] for pid in known}
            places = {pid: [{**p, "by": self._letter_of(p["by"])} for p in running_places(own[pid], pid)] for pid in known}
            facts = self._evidence.read(list(known.values()), {pid: [p["commit"] for p in places[pid] if p.get("commit")] for pid in known},
                                        force=bool(force))
            rows = []
            for pid, project in known.items():
                asks, found = self._bus.open_asks(own[pid]), facts.get(pid) or {}
                graph = flow_graph.Graph(own[pid], **shared, branches=self._project_branches(pid), open_asks=asks,
                                         merged={pr["pr"] for pr in found.get("merged") or []} | {pr for p, pr in self._merged_prs if p == pid})
                row = project_overview.row(project, own[pid], graph.steps(), self._letter_of, found, places[pid], saved.get(pid), asks,
                                           shared["now"], self._running_app(project))
                rows.append({**row, "active": project["active"], "found": project["found"]})
            return {"ok": True, "rows": rows, "needs": project_overview.needs(rows), "checking": self._evidence.running(),
                    "active": listed["active"], "readonly": self.readonly}

    def _running_app(self, project) -> dict | None:
        """This program is itself one of the things that run somewhere, when its own repository is on the list."""
        if github_repo(project.get("remote")) != release_updater.DEFAULT_REPO.lower(): return None
        return {"where": "This computer", "version": VERSION, "source": "app"}

    def _project_notes(self) -> dict:
        try: saved = json.loads(self._bus.rd(str(self._bus_dir / "state" / "project-notes.json"), "{}"))
        except ValueError: return {}
        return {k: v for k, v in saved.items() if isinstance(v, dict)} if isinstance(saved, dict) else {}

    def save_project_note(self, pid: str, field: str, text: str) -> dict:
        """The owner's own goal for a project, or the line on where they left off. An empty text removes it."""
        if self.readonly: return {"ok": False, "output": "Read-only preview mode."}
        text = " ".join(str(text or "").split())
        if field not in ("goal", "note"): return {"ok": False, "output": "Choose the goal or the note."}
        if len(text) > 200: return {"ok": False, "output": f"Keep it to 200 characters; this is {len(text)}."}
        with self._lock:
            try:
                if pid not in {p["id"] for p in projects.load(self._bus_dir)["projects"]}: raise ValueError("No such project.")
                path = str(self._bus_dir / "state" / "project-notes.json")
                saved = json.loads(self._bus.rd(path, "{}"))
                if not isinstance(saved, dict): raise ValueError("The project notes could not be read, so nothing was changed.")
                entry = saved[pid] if isinstance(saved.get(pid), dict) else {}
                if text: entry[field] = {"text": text, "at": self._iso(self._bus.now())}
                else: entry.pop(field, None)
                saved[pid] = entry
                self._bus.wr(path, json.dumps(saved, indent=2))
                return {"ok": True, "output": "Saved." if text else "Removed."}
            except (OSError, ValueError) as error:
                return {"ok": False, "output": str(error)}

    def record_running(self, pid: str, where: str, build: str) -> dict:
        """The owner says what runs in one place: a commit, a version, or (empty) nothing any more. The same record as
        `bus.py running`, a note that wakes nobody."""
        if self.readonly: return {"ok": False, "output": "Read-only preview mode."}
        where, build = " ".join(str(where or "").split()), str(build or "").strip()
        if not where or len(where) > 60: return {"ok": False, "output": "Say where it runs, in up to 60 characters."}
        if len(build) > 60 or len(build.split()) > 1: return {"ok": False, "output": "Give one commit or one version, without spaces."}
        with self._lock:
            try:
                project = next((p for p in projects.load(self._bus_dir)["projects"] if p["id"] == pid), None)
                if not project: raise ValueError("No such project.")
                commit = build.lower() if self._is_commit(project, build) else ""
                with contextlib.redirect_stdout(io.StringIO()):
                    mid = self._bus.post("R", "all", "fyi", f"Running on {where}" if build else f"Stopped running on {where}", topic="running",
                                         extra={"project": pid, "work": "none", "runs-on": where, "commit": commit, "version": "" if commit else build})
                return {"ok": True, "id": mid, "output": "Recorded."}
            except (Exception, SystemExit) as error:
                return {"ok": False, "output": str(error)}

    def _is_commit(self, project, build) -> bool:
        """Seven or more hex digits name a commit. Digits alone can also be a build number, so the project's checkout decides."""
        if not re.fullmatch(r"[0-9a-f]{7,40}", build, re.I): return False
        if not build.isdigit(): return True
        path = project.get("path") or ""
        return Path(path).is_dir() and run_quietly(path, "git", "--no-optional-locks", "cat-file", "-e", build + "^{commit}")[0] == 0

    def _project_branches(self, pid: str) -> dict[str, str]:
        found = next((p for p in self._bus.known_projects() if p["id"] == pid), {}) if pid else {}
        branches = found.get("branches")
        return {x: b for x, b in branches.items() if isinstance(b, str)} if isinstance(branches, dict) else {}

    def _update_worker(self, phase, action):
        if self.readonly: return {"ok": False, "output": "Read-only preview mode."}
        with self._lock:
            if self._update["phase"] in ("checking", "downloading", "installing"):
                return {"ok": False, "output": "An update operation is already running."}
            self._update.update(phase=phase, error="", progress=0)
        def run():
            try: action()
            except Exception as error:
                with self._lock: self._update.update(phase="error", error=str(error))
        threading.Thread(target=run, daemon=True).start()
        return {"ok": True, "phase": phase}

    def _apply_check(self, info):
        """Record a check result. Call with self._lock held."""
        self._update_info, self._update_file = info, None
        self._update.update(phase="available" if info else "up_to_date", update_available=bool(info),
            latest_version=info.version if info else VERSION,
            release_url=info.page_url if info else "https://github.com/rickethyo/LatchCrew/releases",
            notes=info.notes if info else "", progress=0, verified=False, downloaded_path="",
            checked_at=datetime.now(timezone.utc).isoformat(),
            release={"version": info.version, "tag": info.tag, "notes": info.notes, "page_url": info.page_url,
                     "asset_name": info.asset_name, "asset_url": info.asset_url, "size": info.size,
                     "sha256": info.sha256} if info else None)

    def check_updates(self):
        def check():
            info = release_updater.check_for_update(VERSION, repo="rickethyo/LatchCrew")
            with self._lock: self._apply_check(info)
        return self._update_worker("checking", check)

    UPDATE_CHECK_SECONDS = 3600
    QUIET_SKIP_PHASES = ("checking", "downloading", "installing", "downloaded", "installer_started")

    def background_update_check(self) -> bool:
        """The hourly check: quiet (no "Checking..." state, no error shown when offline) and it never disturbs
        a download or install in progress. Returns True when it found a version the user had not been told about."""
        if self.readonly: return False
        with self._lock:
            if self._update["phase"] in self.QUIET_SKIP_PHASES: return False
            known = self._update_info.version if self._update_info else None
        try:
            info = release_updater.check_for_update(VERSION, repo="rickethyo/LatchCrew")
        except Exception:
            return False   # offline or GitHub unreachable: try again next hour
        with self._lock:
            if self._update["phase"] in self.QUIET_SKIP_PHASES: return False   # the user started something meanwhile
            if info and known == info.version:
                self._update["checked_at"] = datetime.now(timezone.utc).isoformat()
                return False
            self._apply_check(info)
        found = bool(info)
        if found and callable(self._on_update_found):
            try: self._on_update_found(info.version)
            except Exception: pass
        return found

    def start_update_schedule(self, interval: float | None = None):
        """Check for an update every hour while the console is open (the first check runs at startup)."""
        if self.readonly or self._update_timer is not None: return
        wait = float(interval or self.UPDATE_CHECK_SECONDS)
        stop = threading.Event()
        def loop():
            while not stop.wait(wait):
                self.background_update_check()
        self._update_timer = stop
        threading.Thread(target=loop, daemon=True, name="latchcrew-update-check").start()

    def stop_update_schedule(self):
        if self._update_timer is not None: self._update_timer.set(); self._update_timer = None

    def download_update(self):
        with self._lock:
            info = self._update_info
        if info is None: return {"ok": False, "output": "Check for an available update first."}
        def download():
            def progress(done, total):
                with self._lock: self._update["progress"] = round(done * 100 / total, 1) if total > 0 else 0
            path = release_updater.download_verified(info, self._bus_dir / "state" / "updates", progress=progress)
            with self._lock:
                self._update_file = path
                self._update.update(phase="downloaded", progress=100, verified=True, downloaded_path=str(path))
        return self._update_worker("downloading", download)

    def install_update(self, confirmed=False):
        if confirmed is not True: return {"ok": False, "output": "Install requires your explicit confirmation."}
        with self._lock:
            path, info = self._update_file, self._update_info
        if not path or not info: return {"ok": False, "output": "Download and verify the installer first."}
        def install():
            # Recheck at the point of execution; do not trust an earlier download receipt.
            if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != info.sha256:
                raise release_updater.UpdateError("Installer changed after download; download it again.")
            release_updater.install_update(path, confirmed=True)
            with self._lock: self._update.update(phase="installer_started")
        return self._update_worker("installing", install)

    # ---- attachments (media in messages) ----
    MIME = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "gif": "image/gif", "webp": "image/webp", "bmp": "image/bmp",
            "mp3": "audio/mpeg", "wav": "audio/wav", "m4a": "audio/mp4", "ogg": "audio/ogg", "flac": "audio/flac", "aac": "audio/aac",
            "opus": "audio/ogg", "mp4": "video/mp4", "webm": "video/webm", "mov": "video/quicktime", "mkv": "video/x-matroska"}

    def pick_attachments(self) -> dict:
        """Open the system file picker; returns the files that may be attached (the rest are listed as refused)."""
        if self.readonly or not getattr(self, "_window", None): return {"ok": False, "files": [], "output": "File picker unavailable."}
        try:
            import webview
            chosen = self._window.create_file_dialog(webview.OPEN_DIALOG, allow_multiple=True) or []
        except Exception as e:
            return {"ok": False, "files": [], "output": f"File picker failed: {e}"}
        files, refused = [], []
        for p in chosen:
            name = os.path.basename(p); size = os.path.getsize(p) if os.path.isfile(p) else 0
            if self._bus.kind_of(name) is None: refused.append(f"{name}: type not allowed")
            elif size > self._bus.ATTACH_MAX_BYTES: refused.append(f"{name}: over {self._bus.ATTACH_MAX_BYTES // 1048576} MB")
            else: files.append({"path": p, "name": name, "size": size, "kind": self._bus.kind_of(name)})
        return {"ok": True, "files": files, "output": "; ".join(refused)}

    def get_attachment(self, mid, name) -> dict:
        """Inline data for an image, audio or video attachment (shown in the feed)."""
        p = self._bus.attachment_path(mid, name)
        if not p: return {"ok": False, "output": "File is missing."}
        kind = self._bus.kind_of(name)
        if kind not in ("image", "audio", "video"): return {"ok": False, "output": "Not previewable."}
        import base64
        mime = self.MIME.get(name.rsplit(".", 1)[-1].lower(), "application/octet-stream")
        return {"ok": True, "kind": kind, "uri": f"data:{mime};base64," + base64.b64encode(Path(p).read_bytes()).decode("ascii")}

    def open_attachment(self, mid, name) -> dict:
        p = self._bus.attachment_path(mid, name)
        if not p: return {"ok": False, "output": "File is missing."}
        try: os.startfile(p)   # opens with the user's own default app
        except (OSError, AttributeError) as e: return {"ok": False, "output": str(e)}
        return {"ok": True, "output": "Opened."}

    def reply_in_thread(self, root_id, letter, kind, text, close_ids=None, purpose=None):
        if self.readonly: return {"ok": False, "output": "Read-only preview mode."}
        with self._lock:
            try:
                target = "all" if str(letter or "").strip().lower() == "all" else letter
                if kind not in ("ask", "fyi", "handoff"):
                    raise ValueError("Choose a valid agent and message kind.")
                if target not in AGENTS and target != "all":
                    raise ValueError("Choose a valid agent and message kind.")
                if purpose is not None:
                    allowed = {"ask": ("shared",), "handoff": ("work", "review")}.get(kind, ())
                    if purpose not in allowed:
                        raise ValueError("Choose a valid message purpose.")
                if kind == "handoff" and close_ids:
                    raise ValueError("Handoffs cannot close asks.")
                if target == "all":
                    if kind == "ask" and purpose != "shared":
                        raise ValueError("Choose one agent for an ask, or use a group question.")
                    if kind == "handoff" and purpose != "review":
                        raise ValueError("Choose one agent for a work handoff, or send a review handoff to all.")
                msgs = self._bus.load()
                if root_id not in {m.id for m in msgs}: raise ValueError("Conversation no longer exists.")
                closes = list(dict.fromkeys(close_ids or []))
                extra = None
                if kind == "handoff":
                    extra = {"purpose": purpose or "work"}
                elif kind == "ask" and target == "all":
                    extra = {"purpose": "shared"}
                with contextlib.redirect_stdout(io.StringIO()):
                    mid = self._bus.post("R", target, kind, text,
                        re_=" ".join(dict.fromkeys([root_id, *closes])),
                        closes=" ".join(closes) or None,
                        extra=extra)
                output = "Handoff sent in conversation." if kind == "handoff" else "Reply sent in conversation."
                return {"ok": True, "id": mid, "output": output}
            except (ValueError, SystemExit, OSError) as error:
                return {"ok": False, "output": str(error)}

    def get_detail(self, key: str) -> dict:
        """Full thread history, dispatcher lines, who must act, and quick action buttons."""
        with self._lock:
            msgs = self._bus.load()
            open_ids = {m.id for m in self._bus.open_asks(msgs)}
            revoked = self._bus.revoked_ids(msgs)
            kind, _, val = key.partition(":")

            if kind == "msg":
                m = next((x for x in msgs if x.id == val), None)
                if not m:
                    return {"title": val, "history": [], "who": "nobody", "why": "Message not found", "buttons": [], "dispatchLog": []}
                project_id = self._bus.project_of(m)
                thread_msgs = [x for x in msgs if self._bus.project_of(x) == project_id]
                hist_msgs = self._bus.history(val, thread_msgs)
                hist = self._attach_receipts([self._serialize_msg(x, open_ids, revoked) for x in hist_msgs], msgs)
                ids = [x.id for x in hist_msgs]
                dlines = self._bus.log_lines(ids)
                who, why, btns = self._bus.needs(m, msgs)
                return {
                    "key": key,
                    "title": f"{m.id} · {m.frm} → {', '.join(m.to)}",
                    "subtitle": f"{m.kind.upper()} · topic: {m.topic or '-'}",
                    "project": project_id,
                    "history": hist,
                    "who": who,
                    "why": why,
                    "buttons": [{"label": lbl, "cmd": cmd} for lbl, cmd in btns],
                    "dispatchLog": dlines,
                }

            if kind == "doc":
                idx = int(val) if val.isdigit() else -1
                l = self._doctor_lines[idx] if 0 <= idx < len(self._doctor_lines) else "?"
                is_warn = l.startswith("warn")
                why = (
                    "A known warning can be acknowledged so it leaves Needs you (doctor still prints it)."
                    if is_warn
                    else "A FAIL blocks reliable bus operation; fix the cause and re-run /doctor."
                )
                btns = (
                    [
                        {"label": "Acknowledge warning", "cmd": "/ack " + re.sub(r"\s+", " ", l[5:]).strip()[:60]},
                        {"label": "Recheck Doctor", "cmd": "/doctor"},
                    ]
                    if is_warn
                    else [{"label": "Recheck Doctor", "cmd": "/doctor"}]
                )
                return {
                    "key": key,
                    "title": "Doctor Check",
                    "subtitle": "WARN" if is_warn else "FAIL",
                    "history": [],
                    "rawText": l,
                    "who": self._bus.NAMES["R"],
                    "why": why,
                    "buttons": btns,
                    "dispatchLog": [],
                }

            if kind == "agent":
                name = self._bus.NAMES.get(val, val)
                dlines = [
                    l for l in self._bus.rd(self._log("dispatch.log")).splitlines()
                    if name in l
                ][-20:]
                return {
                    "key": key,
                    "title": f"Agent · {name}",
                    "subtitle": "Dispatcher status & recent log",
                    "history": [],
                    "who": self._bus.NAMES["R"],
                    "why": "Paused, signed out, or blocked; resume once resolved.",
                    "buttons": [{"label": f"Resume {name}", "cmd": f"/resume {name.lower()}"}],
                    "dispatchLog": dlines,
                }

            if kind == "list":
                k = next((t for t in self._bus.all_tasks(msgs, include_done=True) if t.slug == val), None)
                hist = self._attach_receipts([self._serialize_msg(m, open_ids, revoked) for m in msgs if m.topic == val][-20:], msgs)
                who = ", ".join(self._bus.NAMES[w] for w in k.who if w not in k.done) if k else "?"
                btns = [{"label": "Close open asks", "cmd": "/close " + " ".join(m.id for m in k.open)}] if k and k.open else []
                return {
                    "key": key,
                    "title": f"Checklist · {val}",
                    "subtitle": f"Waiting on: {who or 'nobody'}",
                    "history": hist,
                    "who": who or "nobody",
                    "why": "Each assigned agent marks done when their part finishes.",
                    "buttons": btns,
                    "dispatchLog": [],
                }

            return {"key": key, "title": key, "history": [], "who": "?", "why": "", "buttons": [], "dispatchLog": []}

    def check_reply_needed(self, line: str) -> dict:
        """C4 helper: inspect a typed line before sending; if replying to an agent with open asks
        waiting on the owner, return those asks so the UI opens the explicit Reply-to-Ask picker."""
        parsed = self._acts.parse_reply_line(line.strip())
        if not parsed:
            return {"needsPicker": False}
        letter, kind, text = parsed
        with self._lock:
            asks = self._acts.asks_waiting_on_owner(letter, self._bus.load())
        if not asks:
            return {"needsPicker": False}
        name = self._bus.NAMES[letter]
        meta = self._meta(name)
        return {
            "needsPicker": True,
            "letter": letter,
            "agentName": name,
            "color": meta["color"],
            "icon": meta["icon"],
            "kind": kind,
            "text": text,
            "asks": [
                {
                    "id": m.id,
                    "subject": re.sub(r"^ASK:\s*", "", m.first, flags=re.I),
                    "when": m.when[5:16] + "Z",
                }
                for m in asks
            ],
        }

    def send_explicit_reply(self, letter: str, kind: str, text: str, close_ids: list[str], attachments=None) -> dict:
        if self.readonly:
            return {"ok": False, "output": "Read-only preview mode: posting disabled."}
        with self._lock:
            try:
                with self._bus.with_attachments(attachments or []):
                    mid = self._acts.send_reply(letter, kind, text, close_ids)
                extra = f"closed {', '.join(close_ids)}" if close_ids else "closed nothing"
                return {"ok": True, "id": mid, "output": f"Posted {mid} ({extra})"}
            except BaseException as e:
                return {"ok": False, "output": str(e)}

    def approval_context(self, letter: str | None = None) -> dict:
        """Return agents, actions, expiry choices, and matching approval ask per agent."""
        with self._lock:
            msgs = self._bus.load()
            matching = {}
            shown = self._shown_agents(self._running_map())
            for x in AGENTS:
                ask = self._acts.approval_ask(x, msgs)
                if ask:
                    m = next(m for m in msgs if m.id == ask)
                    matching[x] = {"id": m.id, "subject": re.sub(r"^ASK:\s*", "", m.first, flags=re.I)}
            return {
                "agents": [{"letter": x, "name": self._bus.NAMES[x], "icon": LOOKS[x]["icon"]}
                           for x in AGENTS if x in shown or x == letter],
                "actions": list(self._bus.ACTIONS),
                "expiry": [{"label": lbl, "hours": h} for lbl, h in self._acts.EXPIRY],
                "matchingAsk": matching,
                "defaultAgent": letter or "",
            }

    def send_approval(self, letter: str, action: str, target: str, hours: int = 24, answers: str | None = None) -> dict:
        if self.readonly:
            return {"ok": False, "output": "Read-only preview mode: approvals disabled."}
        with self._lock:
            try:
                mid = self._acts.send_approval(letter, action, target, int(hours), answers or None)
                extra_msg = f"expires in {hours}h" + (f"; closed {answers}" if answers else "")
                return {"ok": True, "id": mid, "output": f"Approved {mid} ({extra_msg})"}
            except BaseException as e:
                return {"ok": False, "output": str(e)}

    def assign_work(self, item_id: str, leader: str) -> dict:
        """Assign one team leader through a real named work handoff."""
        if self.readonly:
            return {"ok": False, "output": "Read-only preview mode."}
        with self._lock:
            try:
                configured = self._configured_agents_map()
                if leader not in AGENTS or leader not in configured or configured[leader].get("enabled", True) is False:
                    return {"ok": False, "output": "Choose an enabled team member."}
                msgs = self._bus.load()
                items = work_items.build_work_items(msgs, self._bus.links, self._bus.open_asks(msgs),
                                                     self._running_map(), self._letter_of)
                item = next((i for i in items if i["id"] == item_id), None)
                if not item:
                    return {"ok": False, "output": "This work item no longer exists."}
                path = str(self._bus_dir / "state" / "work-resolutions.json")
                saved = json.loads(self._bus.rd(path, "{}"))
                if not isinstance(saved, dict):
                    raise ValueError("Work resolutions could not be read; existing records were kept.")
                if (item["owner"] == leader and item_id not in saved and not item["openAsks"]
                        and any(h["purpose"] == "work" and h["to"] == [leader] for h in item["handoffs"])):
                    return {"ok": True, "output": f"{item_id} is already assigned to {self._bus.NAMES[leader]}."}
                name = self._bus.NAMES[leader]
                self._bus.post("R", name, "handoff", f"Lead work on {item_id}", re_=item_id,
                               closes=" ".join(item["openAsks"]),
                               extra={"purpose": "work", "project": item["project"]},
                               body=f"You are the team leader for this item: {item['title']}\nRead the linked thread, coordinate ownership and claims, and finish or report the next needed action.")
                if item_id in saved:
                    saved.pop(item_id)
                    self._bus.wr(path, json.dumps(saved, indent=2))
                return {"ok": True, "output": f"{item_id} assigned to {name} as team leader."}
            except (Exception, SystemExit) as error:
                return {"ok": False, "output": str(error)}

    def resolve_work(self, item_id: str, outcome: str) -> dict:
        """Owner disposition, separate from GitHub verification; an empty outcome reopens."""
        if self.readonly:
            return {"ok": False, "output": "Read-only preview mode."}
        labels = {"released": "Released", "not_pursuing": "Not pursuing", "informational": "Informational"}
        if outcome not in (*labels, ""):
            return {"ok": False, "output": "Choose Released, Not pursuing, or Informational."}
        with self._lock:
            try:
                msgs = self._bus.load()
                items = work_items.build_work_items(msgs, self._bus.links, self._bus.open_asks(msgs),
                                                     self._running_map(), self._letter_of)
                item = next((i for i in items if i["id"] == item_id), None)
                if not item:
                    return {"ok": False, "output": "This work item no longer exists. Refresh and try again."}
                path = str(self._bus_dir / "state" / "work-resolutions.json")
                saved = json.loads(self._bus.rd(path, "{}"))
                if not isinstance(saved, dict):
                    raise ValueError("Work resolutions could not be read; existing records were kept.")
                label = labels.get(outcome, "Reopened")
                self._bus.post("R", "all", "fyi", f"{label}: {item_id}", re_=item_id,
                               closes=" ".join(item["openAsks"]) if outcome else "",
                               body="Owner work-list decision. This does not change repository release verification or stop an agent.")
                if outcome:
                    saved[item_id] = {"outcome": outcome, "label": label, "at": self._iso(self._bus.now()),
                                      "messageIds": item["messageIds"]}
                else:
                    saved.pop(item_id, None)
                self._bus.wr(path, json.dumps(saved, indent=2))
                return {"ok": True, "output": f"{item_id}: {label}.", "id": item_id}
            except (Exception, SystemExit) as error:
                return {"ok": False, "output": str(error)}

    def run_command(self, line: str, attachments=None, literal_message=False) -> dict:
        """Run any LatchCrew console command through bus.run_line (supports chains ; and &&)."""
        line = (line or "").strip()
        if not line:
            return {"ok": True, "output": ""}
        if line == "/doctor":
            self.start_doctor()
            return {"ok": True, "output": "Running doctor checks in background…"}
        if self.readonly:
            return {"ok": False, "output": f"Read-only preview mode: skipped '{line}'"}

        with self._lock:
            typed = self._acts.parse_typed_approval(line)
            if typed:
                letter, action, target = typed
                bad = self._acts.approval_problem_text(letter, action, target)
                if bad:   # never post a vague approval; the UI can open the form for this agent
                    return {"ok": False, "openApprove": letter or "", "output": f"{bad}. Use the Approve button or type /approve @codex merge PR 351"}
                return self.send_approval(letter, action, target, self._acts.DEFAULT_EXPIRY_H,
                                          self._acts.approval_ask(letter, self._bus.load()))

        buf = io.StringIO()
        with self._lock:
            try:
                with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf), self._bus.with_attachments(attachments or []):
                    if literal_message and not line.startswith("/"):
                        self._bus.console_cmd(line, self._st)
                        succeeded = True
                    else:
                        succeeded = self._bus.run_line(line, self._st, out=print)
            except SystemExit as e:
                if e.code == "quit":
                    return {"ok": True, "quit": True, "output": "Closing…"}
                return {"ok": False, "output": str(e.code)}
            except Exception as e:
                return {"ok": False, "output": f"Error: {e}"}
        out = buf.getvalue().strip()
        # Strip ANSI escapes for clean desktop toast/output display
        out = re.sub(r"\x1b\[[0-9;]*m", "", out)
        return {"ok": bool(succeeded), "output": out or ("Done." if succeeded else "Command failed.")}

    # ---- agent permissions (changeable at any time; the dispatcher rereads agents.json) ----
    def get_agent_permissions(self) -> dict:
        try:
            state = agent_setup.read_config(self._bus_dir)
            agents = []
            for x, a in state["config"].get("agents", {}).items():
                who = agent_permissions.provider(a.get("cmd"))
                level = agent_permissions.level_of(a.get("cmd"))
                agents.append({
                    "letter": x, "name": self._bus.NAMES.get(x, x), "provider": who or "",
                    "enabled": a.get("enabled", True), "level": level, "levelLabel": agent_permissions.LABELS[level],
                    "command": " ".join(a.get("cmd") or []),
                    "options": [{"level": v, "label": agent_permissions.LABELS[v], "note": agent_permissions.note(v, who)}
                                for v in agent_permissions.LEVELS] if who else [],
                })
            return {"ok": True, "readonly": self.readonly, "agents": agents}
        except (OSError, ValueError, AttributeError, TypeError) as e:
            return {"ok": False, "output": f"Could not read agents.json: {e}", "agents": []}

    def set_agent_permission(self, letter: str, level: str, confirm_full: bool = False) -> dict:
        if level == "full" and confirm_full is not True:
            return {"ok": False, "needsConfirm": True, "output": agent_permissions.NOTES["full"]}

        def change(agent):
            agent["cmd"] = agent_permissions.bus_access(agent_permissions.set_level(agent.get("cmd"), level), self._bus_dir)
            return f"{agent_permissions.LABELS[level]} from its next run."

        return self._change_agent(letter, change)

    def set_agent_enabled(self, letter: str, enabled: bool) -> dict:
        def change(agent):
            agent["enabled"] = enabled is True
            return "added." if enabled is True else "removed (its settings are kept)."

        return self._change_agent(letter, change)

    def _change_agent(self, letter, change) -> dict:
        """Change one agent in agents.json and leave everything else as it is (backup and checks: agent_setup)."""
        if self.readonly:
            return {"ok": False, "output": "Read-only preview mode."}
        with self._lock:
            try:
                state = agent_setup.read_config(self._bus_dir)
                agent = state["config"].get("agents", {}).get(letter)
                if agent is None:
                    return {"ok": False, "output": f"No agent {letter} is configured. Add it in Setup."}
                done = change(agent)
                result = agent_setup.save_config(self._bus_dir, state["config"], True, state["sha256"])
                if not result["ok"]:
                    return {"ok": False, "output": "Not saved: " + "; ".join(result["problems"])}
                return {"ok": True, "output": f"{self._bus.NAMES.get(letter, letter)}: {done}"}
            except (OSError, ValueError, AttributeError, TypeError) as e:
                return {"ok": False, "output": str(e)}

    # ---- Settings menu (values stay in agents.json and names.json; see console_settings) ----
    def get_settings(self) -> dict:
        try:
            data = console_settings.read(self._bus_dir)
        except (OSError, ValueError, AttributeError, TypeError) as e:
            return {"ok": False, "output": f"Could not read settings: {e}"}
        sync_last = self._bus_dir / "state" / "sync.last"
        try: data["sync"]["lastRun"] = datetime.fromtimestamp(float(sync_last.read_text().strip()), timezone.utc).isoformat()
        except (OSError, ValueError): data["sync"]["lastRun"] = ""
        data.update(readonly=self.readonly, version=VERSION, updater=dict(self._update))
        return data

    def save_settings(self, changes: dict, expected_sha256: str | None = None) -> dict:
        if self.readonly:
            return {"ok": False, "output": "Read-only preview mode."}
        with self._lock:
            try:
                result = console_settings.save(self._bus_dir, changes, expected_sha256)
            except (OSError, ValueError, AttributeError, TypeError) as e:
                return {"ok": False, "output": str(e)}
        if not result["ok"]:
            result["output"] = "Not saved: " + "; ".join(result["problems"])
        elif "names" in result.get("saved", []):
            self._bus.refresh_names()
        return result

    # ---- console look and feel (theme, density, layout): kept in the bus folder so updates keep it ----
    def get_ui_prefs(self) -> dict:
        return {"ok": True, "prefs": ui_prefs.read(self._bus_dir)}

    def save_ui_prefs(self, changes: dict) -> dict:
        if self.readonly: return {"ok": False, "output": "Read-only preview mode."}
        try: return ui_prefs.save(self._bus_dir, changes)
        except OSError as e: return {"ok": False, "output": f"Could not save preferences: {e}"}

    # ---- What's new (once after an update, and from Settings > About) ----
    def get_whats_new(self) -> dict:
        try:
            data = whats_new.status(self._bus_dir, VERSION)
        except OSError as e:
            return {"ok": False, "output": str(e), "show": False, "entries": whats_new.entries()}
        if self.readonly: data["show"] = False
        return data

    def mark_whats_new_seen(self) -> dict:
        if self.readonly:
            return {"ok": False, "output": "Read-only preview mode."}
        try:
            return whats_new.mark_seen(self._bus_dir, VERSION)
        except OSError as e:
            return {"ok": False, "output": str(e)}

    def open_bus_folder(self) -> dict:
        return console_settings.open_folder(str(self._bus_dir))

    # ---- diagnostics bundle (Settings > About): preview first, save only on request, never sent anywhere ----
    def preview_diagnostics(self) -> dict:
        try:
            return {"ok": True, "output": diagnostics.preview(self._bus_dir, VERSION)}
        except (OSError, ValueError) as e:
            return {"ok": False, "output": f"Could not build diagnostics: {e}"}

    def export_diagnostics(self) -> dict:
        if self.readonly:
            return {"ok": False, "output": "Read-only preview mode."}
        try:
            path = diagnostics.export(self._bus_dir, VERSION)
        except (OSError, ValueError) as e:
            return {"ok": False, "output": f"Could not save diagnostics: {e}"}
        console_settings.open_folder(str(path.parent))
        return {"ok": True, "output": f"Saved {path.name} in the Logs folder. Check it before you share it.", "path": str(path)}

    # ---- Live-install guardrails, privacy verification, local mod snapshots, and Reapply flow (R147 + R150) ----
    LOCAL_MODS_CACHE_SECONDS = 15.0

    def _invalidate_local_mods_cache(self) -> None:
        self._local_mods_cache = None

    def ensure_local_mods_baseline(self) -> dict:
        """Record the official baseline manifest in <bus>/state/ if missing (skipped in read-only mode)."""
        try:
            local_mods.ensure_baseline(self._bus_dir, version=VERSION, readonly=self.readonly)
            self._invalidate_local_mods_cache()
            return {"ok": True}
        except (OSError, ValueError) as e:
            return {"ok": False, "output": str(e)}

    def _local_mods_summary(self) -> dict:
        """Lightweight cached summary for get_snapshot() so frequent UI polls avoid re-hashing files."""
        import time
        now = time.monotonic()
        cached = self._local_mods_cache
        if cached is not None and now - cached[0] < self.LOCAL_MODS_CACHE_SECONDS:
            return dict(cached[1])
        try:
            prefs = local_mods.read_prefs(self._bus_dir)
            drift = local_mods.scan_drift(self._bus_dir, version=VERSION)
            snaps = local_mods.list_snapshots(self._bus_dir)
            dismissed = bool(drift["driftHash"] and prefs.get("dismissed_drift_hash") == drift["driftHash"])
            summary = {
                "hasChanges": bool(drift["hasChanges"]),
                "hasOverwritableChanges": bool(drift["hasOverwritableChanges"]),
                "changedCount": int(drift["changedCount"]),
                "overwritableCount": int(drift["overwritableCount"]),
                "driftHash": drift["driftHash"],
                "dismissed": dismissed,
                "guardEnabled": bool(prefs.get("guard_live_install", True)),
                "autoSnapshotOnUpdate": bool(prefs.get("auto_snapshot_on_update", True)),
                "snapshotCount": len(snaps),
                "latestSnapshotId": snaps[0]["id"] if snaps else "",
            }
        except (OSError, ValueError):
            summary = {
                "hasChanges": False, "hasOverwritableChanges": False, "changedCount": 0,
                "overwritableCount": 0, "driftHash": "", "dismissed": False,
                "guardEnabled": True, "autoSnapshotOnUpdate": True, "snapshotCount": 0, "latestSnapshotId": "",
            }
        self._local_mods_cache = (now, summary)
        return dict(summary)

    def get_local_mods(self) -> dict:
        """Full live-install drift, verifiable privacy audit, persistent prefs, and saved snapshots."""
        self._invalidate_local_mods_cache()
        try:
            prefs = local_mods.read_prefs(self._bus_dir)
            drift = local_mods.scan_drift(self._bus_dir, version=VERSION)
            privacy = local_mods.privacy_audit(self._bus_dir)
            snapshots = local_mods.list_snapshots(self._bus_dir)
            shown = self._shown_agents(self._running_map())
            agents = [
                {"letter": x, "name": self._bus.NAMES[x], "icon": LOOKS[x]["icon"]}
                for x in AGENTS if x in shown
            ]
            return {
                "ok": True,
                "readonly": self.readonly,
                "version": VERSION,
                "busDir": str(self._bus_dir),
                "modsDir": str(local_mods.mods_dir(self._bus_dir)),
                "drift": drift,
                "prefs": prefs,
                "privacy": privacy,
                "snapshots": snapshots,
                "agents": agents,
            }
        except (OSError, ValueError) as e:
            return {"ok": False, "output": f"Could not inspect local customizations: {e}"}

    def save_local_mods_prefs(self, changes: dict) -> dict:
        if self.readonly:
            return {"ok": False, "output": "Read-only preview mode."}
        try:
            res = local_mods.save_prefs(self._bus_dir, changes or {})
            self._invalidate_local_mods_cache()
            return res
        except (OSError, ValueError) as e:
            return {"ok": False, "output": f"Could not save customization preferences: {e}"}

    def dismiss_local_mods_banner(self, drift_hash: str) -> dict:
        if self.readonly:
            return {"ok": False, "output": "Read-only preview mode."}
        return self.save_local_mods_prefs({"dismissed_drift_hash": str(drift_hash or "")})

    def preview_local_mods_snapshot(self, note: str = "") -> dict:
        try:
            return local_mods.preview_snapshot(self._bus_dir, version=VERSION, note=note or "")
        except (OSError, ValueError) as e:
            return {"ok": False, "output": f"Could not preview snapshot: {e}"}

    def save_local_mods_snapshot(self, note: str = "") -> dict:
        if self.readonly:
            return {"ok": False, "output": "Read-only preview mode."}
        try:
            res = local_mods.save_snapshot(self._bus_dir, version=VERSION, note=note or "", trigger="manual")
            self._invalidate_local_mods_cache()
            return res
        except (OSError, ValueError) as e:
            return {"ok": False, "output": f"Could not save local snapshot: {e}"}

    def export_local_mods_bundle(self, snapshot_id: str = "", note: str = "") -> dict:
        if self.readonly:
            return {"ok": False, "output": "Read-only preview mode."}
        try:
            res = local_mods.export_snapshot(
                self._bus_dir, version=VERSION, snapshot_id=(snapshot_id or "").strip() or None, note=note or ""
            )
            self._invalidate_local_mods_cache()
            console_settings.open_folder(str(Path(res["path"]).parent))
            return res
        except (OSError, ValueError) as e:
            return {"ok": False, "output": f"Could not export local mods bundle: {e}"}

    def open_local_mods_folder(self) -> dict:
        folder = local_mods.mods_dir(self._bus_dir)
        if not self.readonly:
            folder.mkdir(parents=True, exist_ok=True)
        return console_settings.open_folder(str(folder))

    def preview_reapply_flow(self, agent_letter: str, snapshot_id: str = "") -> dict:
        letter = str(agent_letter or "").strip().upper()
        if letter not in AGENTS:
            return {"ok": False, "output": "Select one agent for the reapply flow."}
        try:
            return local_mods.build_reapply_flow(
                self._bus_dir, letter, self._bus.NAMES.get(letter, letter), snapshot_id=(snapshot_id or "").strip() or None
            )
        except (OSError, ValueError) as e:
            return {"ok": False, "output": str(e)}

    def start_reapply_flow(self, agent_letter: str, snapshot_id: str = "") -> dict:
        """Start the premade Reapply Local Customizations flow with one selected agent (form & function first)."""
        if self.readonly:
            return {"ok": False, "output": "Read-only preview mode."}
        letter = str(agent_letter or "").strip().upper()
        if letter not in AGENTS:
            return {"ok": False, "output": "Select one enabled agent for the reapply flow."}
        with self._lock:
            shown = self._shown_agents(self._running_map())
            if letter not in shown:
                return {"ok": False, "output": f"{self._bus.NAMES.get(letter, letter)} is not enabled in agents.json."}
            try:
                plan = local_mods.build_reapply_flow(
                    self._bus_dir, letter, self._bus.NAMES[letter], snapshot_id=(snapshot_id or "").strip() or None
                )
                with contextlib.redirect_stdout(io.StringIO()), self._bus.with_attachments(plan["attachments"]):
                    mid = self._bus.post(
                        "R", letter, "ask", plan["subject"],
                        topic=plan["topic"], body=plan["body"]
                    )
                return {
                    "ok": True,
                    "id": mid,
                    "snapshotId": plan["snapshotId"],
                    "agentName": plan["agentName"],
                    "output": f"Started Reapply Local Customizations flow ({mid}) with {plan['agentName']} using snapshot {plan['snapshotId']}.",
                }
            except (OSError, ValueError, SystemExit) as e:
                return {"ok": False, "output": str(e)}

    def setup_command(self) -> list[str]:
        app = [sys.executable] if getattr(sys, "frozen", False) else [sys.executable, str(Path(__file__).with_name("app.py"))]
        return app + ["--setup", "--bus-dir", str(self._bus_dir)]

    def open_agent_setup(self) -> dict:
        """Open agent setup on this bus folder in its own window, to add or remove agents."""
        if self.readonly: return {"ok": False, "output": "Read-only preview mode."}
        try:
            subprocess.Popen(self.setup_command(), cwd=str(self._bus_dir), stdin=subprocess.DEVNULL,
                             creationflags=getattr(subprocess, "DETACHED_PROCESS", 0))
        except OSError as e:
            return {"ok": False, "output": f"Could not open agent setup: {e}"}
        return {"ok": True, "output": "Agent setup opened. Save there, and the dispatcher picks up the change on its next check."}

    # ---- projects (the repository the agents work in) ----
    def _agents_cfg(self) -> dict:
        return agent_setup.read_config(self._bus_dir)["config"].get("agents", {})

    def _project_switch_blocker(self, letter) -> str | None:
        if self._bus.active_session(letter):
            return "session"
        cfg = agent_setup.read_config(self._bus_dir)["config"]
        return "recent" if self._dispatch.live(letter, cfg.get("live_minutes", 5)) else None

    def list_projects(self) -> dict:
        try:
            data = projects.recent(self._bus_dir)
            agents = self._agents_cfg()
            names = {x: self._bus.NAMES.get(x, x) for x in AGENTS}
            for p in data["projects"]:
                p.update(projects.with_defaults(p, agents))   # what a switch will create, so the pickers show it
                p["plan"] = projects.plan(p, agents, names) if p["found"] else {}
            return {"ok": True, "readonly": self.readonly, **data,
                    "agents": [{"letter": x, "name": names.get(x, x), "enabled": a.get("enabled", True),
                                "cwd": a.get("cwd", ""), "branch": a.get("branch", "")} for x, a in agents.items()]}
        except (OSError, ValueError) as e:
            return {"ok": False, "output": str(e), "projects": [], "active": None, "agents": []}

    def pick_project_folder(self) -> dict:
        """Open the system folder picker and add the folder to the recent list (it isn't activated yet)."""
        if self.readonly or not getattr(self, "_window", None): return {"ok": False, "output": "Folder picker unavailable."}
        try:
            import webview
            chosen = self._window.create_file_dialog(webview.FileDialog.FOLDER) or []
        except Exception as e:
            return {"ok": False, "output": f"Folder picker failed: {e}"}
        if not chosen: return {"ok": False, "cancelled": True, "output": ""}
        return self.add_project(str(chosen[0]))

    def add_project(self, path: str) -> dict:
        if self.readonly: return {"ok": False, "output": "Read-only preview mode."}
        with self._lock:
            try:
                info = projects.describe(path)
                p = projects.add(self._bus_dir, path, self._agents_cfg())
                note = "" if info["git"] else " It isn't a Git repository, so every agent will share the folder."
                return {"ok": True, "project": p, "output": f"Added {p['name']}.{note}"}
            except (OSError, ValueError) as e:
                return {"ok": False, "output": str(e)}

    def update_project(self, pid: str, changes: dict) -> dict:
        if self.readonly: return {"ok": False, "output": "Read-only preview mode."}
        with self._lock:
            try: return {"ok": True, "project": projects.update(self._bus_dir, pid, changes or {}), "output": "Saved."}
            except (OSError, ValueError) as e: return {"ok": False, "output": str(e)}

    def forget_project(self, pid: str) -> dict:
        if self.readonly: return {"ok": False, "output": "Read-only preview mode."}
        with self._lock:
            try: projects.forget(self._bus_dir, pid)
            except (OSError, ValueError) as e: return {"ok": False, "output": str(e)}
            return {"ok": True, "output": "Removed from the list. Its files are untouched."}

    def locate_project(self, pid: str) -> dict:
        """A project's folder moved: pick where it is now; its settings and messages stay with it."""
        if self.readonly or not getattr(self, "_window", None): return {"ok": False, "output": "Folder picker unavailable."}
        try:
            import webview
            chosen = self._window.create_file_dialog(webview.FileDialog.FOLDER) or []
        except Exception as e:
            return {"ok": False, "output": f"Folder picker failed: {e}"}
        if not chosen: return {"ok": False, "cancelled": True, "output": ""}
        with self._lock:
            try: p = projects.relocate(self._bus_dir, pid, str(chosen[0]))
            except (OSError, ValueError) as e: return {"ok": False, "output": str(e)}
            return {"ok": True, "project": p, "output": f"{p['name']} found at {p['path']}."}

    def switch_project(self, pid: str) -> dict:
        """Point every agent at a project. Refused while any agent is live or has a reserved run."""
        if self.readonly: return {"ok": False, "output": "Read-only preview mode."}
        with self._lock:
            try:
                result = projects.activate(self._bus_dir, pid, busy=self._project_switch_blocker,
                                           lock=lambda x: self._bus.file_lock(f"session-{x}"))
            except (OSError, ValueError, subprocess.SubprocessError, TimeoutError) as e:
                return {"ok": False, "output": str(e)}
            text = result["message"] + ("" if not result.get("problems") else " " + "; ".join(result["problems"]))
            return {**result, "output": text}

    def start_doctor(self) -> dict:
        with self._lock:
            if self._doctor_running:
                return {"started": False}
            self._doctor_running = True

        def _work():
            try:
                lines, _ = self._doctor.run()
            except Exception as e:
                lines = [f"FAIL doctor stopped: {e!r}"]
            with self._lock:
                self._doctor_lines = lines
                self._doctor_running = False
                self._doctor_ran = True

        threading.Thread(target=_work, daemon=True).start()
        return {"started": True}

    def start_doctor_schedule(self, interval: float = 300):
        """Recheck health and stale PR asks every five minutes while the console is open."""
        with self._lock:
            if self.readonly or self._doctor_timer is not None: return
            stop = threading.Event()
            self._doctor_timer = stop
        def loop():
            while not stop.wait(interval):
                self.start_doctor()
        threading.Thread(target=loop, daemon=True, name="latchcrew-doctor-check").start()

    def stop_doctor_schedule(self):
        with self._lock:
            if self._doctor_timer is not None:
                self._doctor_timer.set()
                self._doctor_timer = None

    def toggle_dispatcher_pause(self) -> dict:
        if self.readonly:
            return {"ok": False, "output": "Read-only preview mode."}
        with self._lock:
            return self._lifecycle.toggle_pause()

    def launch_dispatcher(self) -> dict:
        if self.readonly:
            return {"ok": False, "output": "Read-only preview mode."}
        return self._lifecycle.start()
