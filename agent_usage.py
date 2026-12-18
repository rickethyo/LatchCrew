"""Read-only, provider-scoped usage and quota observations for LatchCrew agents.

Design rules:
- Uses only stable, local, signed-in CLI commands (no web scraping, no secret reads, no LLM token spend).
- Advisory only: never pauses or gates the dispatcher; core/limits.py stays authoritative.
- Keeps provider quota strictly separate from LatchCrew hourly run caps and dispatcher cooldowns.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import threading
import time

import agent_models
import agent_permissions
import agent_tools
from app_version import VERSION

SUPPORTED_PROVIDERS = ("agy", "codex")
PROVIDER_LABELS = {
    "claude": "Claude Code",
    "codex": "Codex",
    "agy": "Antigravity",
    "copilot": "GitHub Copilot",
    "grok": "Grok Build",
}

CACHE_TTL_SECONDS = 240
ERROR_TTL_SECONDS = 60
STALE_SECONDS = 600
PROBE_TIMEOUT_SECONDS = 15
CODEX_RPC_MAX_LINES = 80

_PATH_RE = re.compile(r"(?:[A-Za-z]:\\|/(?:Users|home|var|tmp)/)[^\s\"',;]+")
_WINDOW_ORDER = {"1h": 60, "5h": 300, "24h": 1440, "daily": 1440, "weekly": 10080, "7d": 10080}


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _sanitize_note(text: str, limit: int = 160) -> str:
    """Keep error/status text single-line, short, and free of local machine paths."""
    cleaned = " ".join(str(text or "").split())
    cleaned = _PATH_RE.sub("<path>", cleaned)
    return cleaned[:limit]


def _normalize_iso(raw) -> str:
    if not raw:
        return ""
    text = str(raw).strip()
    if not text:
        return ""
    try:
        iso = text.replace(" ", "T", 1)
        if iso.endswith("Z"):
            iso = iso[:-1] + "+00:00"
        dt = datetime.fromisoformat(iso)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return ""


def _epoch_to_iso(value) -> str:
    if value is None or isinstance(value, bool):
        return ""
    try:
        ts = float(value)
    except (TypeError, ValueError):
        return ""
    if ts <= 0:
        return ""
    if ts > 1e12:
        ts /= 1000.0
    try:
        return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (OSError, OverflowError, ValueError):
        return ""


def _window_meta(window_raw: str = "", duration_mins=None) -> tuple[str, str, int]:
    """Return (normalized_window, short_label, sort_minutes)."""
    mins = None
    if duration_mins is not None and not isinstance(duration_mins, bool):
        try:
            mins = int(round(float(duration_mins)))
        except (TypeError, ValueError):
            mins = None
    if mins and mins > 0:
        if mins == 300:
            return "5h", "5h", 300
        if mins == 10080:
            return "weekly", "7d", 10080
        if mins == 1440:
            return "24h", "24h", 1440
        if mins == 60:
            return "1h", "1h", 60
        if mins % 1440 == 0:
            days = mins // 1440
            return f"{days}d", f"{days}d", mins
        if mins % 60 == 0:
            hours = mins // 60
            return f"{hours}h", f"{hours}h", mins
        return f"{mins}m", f"{mins}m", mins

    key = str(window_raw or "").strip().lower()
    if key in ("5h", "5hr", "5_hour", "five_hour"):
        return "5h", "5h", 300
    if key in ("weekly", "7d", "week", "7_day"):
        return "weekly", "7d", 10080
    if key in ("daily", "24h", "1d", "day"):
        return "24h", "24h", 1440
    if key in ("1h", "hourly", "hour"):
        return "1h", "1h", 60
    if key:
        return key, key[:8], _WINDOW_ORDER.get(key, 99999)
    return "window", "quota", 99999


def _pick_primary_bucket(buckets: list[dict]) -> dict | None:
    """Tightest remaining percentage first; on ties prefer the shorter window."""
    if not buckets:
        return None
    return min(
        buckets,
        key=lambda b: (
            b.get("remainingPct", 100),
            b.get("_sortMins", _WINDOW_ORDER.get(b.get("window", ""), 99999)),
        ),
    )


def _strip_internal(bucket: dict | None) -> dict | None:
    if not isinstance(bucket, dict):
        return None
    return {k: v for k, v in bucket.items() if not k.startswith("_")}


def _strip_group(group: dict) -> dict:
    return {
        "name": group.get("name", ""),
        "description": group.get("description", ""),
        "buckets": [_strip_internal(b) for b in group.get("buckets", []) if isinstance(b, dict)],
    }


def _select_agy_group(groups: list[dict], model: str = "") -> dict | None:
    if not groups:
        return None
    low = str(model or "").strip().lower()
    if low:
        wants_3p = any(tok in low for tok in ("claude", "opus", "sonnet", "haiku", "gpt", "o1", "o3", "o4", "anthropic", "openai"))
        if wants_3p:
            for g in groups:
                hay = f"{g.get('name', '')} {g.get('description', '')}".lower()
                if "claude" in hay or "gpt" in hay or "3p" in hay:
                    return g
        for g in groups:
            hay = f"{g.get('name', '')} {g.get('description', '')}".lower()
            if low in hay:
                return g
    for g in groups:
        if "gemini" in str(g.get("name", "")).lower():
            return g
    return groups[0]


def _extract_json_object(raw_text: str) -> dict | None:
    text = str(raw_text or "").strip()
    if not text:
        return None
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
    except ValueError:
        pass
    for line in reversed(text.splitlines()):
        s = line.strip()
        if s.startswith("{") and s.endswith("}"):
            try:
                parsed = json.loads(s)
                if isinstance(parsed, dict):
                    return parsed
            except ValueError:
                continue
    return None


def parse_agy_usage(raw_text: str, model: str = "", observed_at: str = "") -> dict:
    """Normalize `agy usage --json` output into the shared usage observation schema."""
    observed = observed_at or _utc_now_iso()
    payload = _extract_json_object(raw_text)
    if not payload:
        return {
            "provider": "agy",
            "status": "unavailable",
            "source": "agy usage --json",
            "observedAt": observed,
            "plan": "",
            "selectedGroup": "",
            "primary": None,
            "buckets": [],
            "groups": [],
            "credits": None,
            "summary": "",
            "note": "Could not parse Antigravity usage response.",
        }

    status_raw = str(payload.get("status") or "").upper()
    if status_raw and status_raw not in ("SUCCESS", "OK", "DONE", "COMPLETED"):
        err = payload.get("error") or payload.get("response") or status_raw
        return {
            "provider": "agy",
            "status": "unavailable",
            "source": "agy usage --json",
            "observedAt": observed,
            "plan": "",
            "selectedGroup": "",
            "primary": None,
            "buckets": [],
            "groups": [],
            "credits": None,
            "summary": "",
            "note": _sanitize_note(err) or "Antigravity usage command failed.",
        }

    cmd_obj = payload.get("command") if isinstance(payload.get("command"), dict) else {}
    data = cmd_obj.get("data") if isinstance(cmd_obj.get("data"), dict) else payload
    raw_groups = data.get("groups") if isinstance(data.get("groups"), list) else []

    groups: list[dict] = []
    for g in raw_groups:
        if not isinstance(g, dict):
            continue
        parsed_buckets: list[dict] = []
        for b in g.get("buckets") or []:
            if not isinstance(b, dict):
                continue
            frac = b.get("remaining_fraction")
            if frac is None and b.get("remaining_percent") is not None:
                try:
                    frac = float(b.get("remaining_percent")) / 100.0
                except (TypeError, ValueError):
                    frac = None
            if frac is None or isinstance(frac, bool):
                continue
            try:
                f = max(0.0, min(1.0, float(frac)))
            except (TypeError, ValueError):
                continue
            rem = int(round(f * 100))
            window, label, sort_mins = _window_meta(str(b.get("window") or ""))
            parsed_buckets.append({
                "id": str(b.get("id") or f"{window}"),
                "label": label,
                "name": str(b.get("name") or f"{label} Limit Remaining"),
                "window": window,
                "remainingPct": rem,
                "usedPct": 100 - rem,
                "resetsAt": _normalize_iso(b.get("reset_time") or b.get("resets_at")),
                "description": _sanitize_note(b.get("description") or "", 200),
                "_sortMins": sort_mins,
            })
        if parsed_buckets:
            parsed_buckets.sort(key=lambda item: item["_sortMins"])
            groups.append({
                "name": str(g.get("name") or "Models"),
                "description": _sanitize_note(g.get("description") or "", 200),
                "buckets": parsed_buckets,
            })

    if groups:
        chosen = _select_agy_group(groups, model)
        primary = _pick_primary_bucket(chosen["buckets"]) if chosen else None
        return {
            "provider": "agy",
            "status": "ok",
            "source": "agy usage --json",
            "observedAt": observed,
            "plan": _sanitize_note(data.get("plan") or data.get("tier") or "", 40),
            "selectedGroup": chosen["name"] if chosen else "",
            "primary": _strip_internal(primary),
            "buckets": [_strip_internal(b) for b in (chosen["buckets"] if chosen else [])],
            "groups": [_strip_group(g) for g in groups],
            "credits": None,
            "summary": "",
            "note": "",
        }

    # Plan/PAYG summaries without consumer percentage buckets degrade cleanly to summary status.
    summary_text = _sanitize_note(
        data.get("summary") or payload.get("response") or data.get("description") or "",
        220,
    )
    if summary_text:
        return {
            "provider": "agy",
            "status": "summary",
            "source": "agy usage --json",
            "observedAt": observed,
            "plan": _sanitize_note(data.get("plan") or data.get("tier") or "", 40),
            "selectedGroup": "",
            "primary": None,
            "buckets": [],
            "groups": [],
            "credits": None,
            "summary": summary_text,
            "note": "",
        }

    return {
        "provider": "agy",
        "status": "unavailable",
        "source": "agy usage --json",
        "observedAt": observed,
        "plan": "",
        "selectedGroup": "",
        "primary": None,
        "buckets": [],
        "groups": [],
        "credits": None,
        "summary": "",
        "note": "No usage buckets returned by Antigravity CLI.",
    }


def _parse_codex_limit_entry(entry: dict, fallback_id: str = "codex") -> dict | None:
    if not isinstance(entry, dict):
        return None
    limit_id = str(entry.get("limitId") or fallback_id or "codex")
    raw_name = entry.get("limitName")
    group_name = str(raw_name).strip() if raw_name else ("Codex" if limit_id == "codex" else limit_id.replace("_", " ").title())
    buckets: list[dict] = []
    for slot in ("primary", "secondary"):
        win = entry.get(slot)
        if not isinstance(win, dict):
            continue
        used_raw = win.get("usedPercent")
        if used_raw is None or isinstance(used_raw, bool):
            continue
        try:
            used_pct = max(0, min(100, int(round(float(used_raw)))))
        except (TypeError, ValueError):
            continue
        window, label, sort_mins = _window_meta("", win.get("windowDurationMins"))
        win_title = "Weekly Window" if window == "weekly" else f"{label} Window"
        buckets.append({
            "id": f"{limit_id}-{slot}",
            "label": label,
            "name": win_title,
            "window": window,
            "remainingPct": 100 - used_pct,
            "usedPct": used_pct,
            "resetsAt": _epoch_to_iso(win.get("resetsAt")),
            "description": f"{100 - used_pct}% remaining ({used_pct}% used)",
            "_sortMins": sort_mins,
        })
    if not buckets:
        return None
    buckets.sort(key=lambda item: item["_sortMins"])
    return {
        "limitId": limit_id,
        "name": group_name,
        "description": "",
        "buckets": buckets,
    }


def parse_codex_rate_limits(payload: dict, observed_at: str = "") -> dict:
    """Normalize Codex app-server `account/rateLimits/read` JSON-RPC result."""
    observed = observed_at or _utc_now_iso()
    if not isinstance(payload, dict):
        return {
            "provider": "codex",
            "status": "unavailable",
            "source": "codex app-server",
            "observedAt": observed,
            "plan": "",
            "selectedGroup": "",
            "primary": None,
            "buckets": [],
            "groups": [],
            "credits": None,
            "summary": "",
            "note": "Invalid Codex usage payload.",
        }

    if isinstance(payload.get("error"), dict):
        err_msg = payload["error"].get("message") or payload["error"].get("code") or "RPC error"
        return {
            "provider": "codex",
            "status": "unavailable",
            "source": "codex app-server",
            "observedAt": observed,
            "plan": "",
            "selectedGroup": "",
            "primary": None,
            "buckets": [],
            "groups": [],
            "credits": None,
            "summary": "",
            "note": _sanitize_note(err_msg),
        }

    result = payload.get("result") if isinstance(payload.get("result"), dict) else payload
    default_rl = result.get("rateLimits") if isinstance(result.get("rateLimits"), dict) else {}
    by_id = result.get("rateLimitsByLimitId") if isinstance(result.get("rateLimitsByLimitId"), dict) else {}

    groups: list[dict] = []
    seen_ids: set[str] = set()
    if by_id:
        for lid, entry in by_id.items():
            parsed = _parse_codex_limit_entry(entry, str(lid))
            if parsed:
                groups.append(parsed)
                seen_ids.add(parsed["limitId"])
    if default_rl:
        default_id = str(default_rl.get("limitId") or "codex")
        if default_id not in seen_ids:
            parsed = _parse_codex_limit_entry(default_rl, default_id)
            if parsed:
                groups.insert(0, parsed)

    plan_raw = str(default_rl.get("planType") or "").strip()
    plan = plan_raw.title() if plan_raw and re.fullmatch(r"[A-Za-z0-9 _-]{1,32}", plan_raw) else ""

    credits = None
    raw_credits = default_rl.get("credits")
    if isinstance(raw_credits, dict):
        credits = {
            "hasCredits": bool(raw_credits.get("hasCredits")),
            "unlimited": bool(raw_credits.get("unlimited")),
            "balance": str(raw_credits.get("balance") or "0").strip()[:32],
        }

    if groups:
        default_id = str(default_rl.get("limitId") or "codex")
        chosen = next((g for g in groups if g["limitId"] == default_id), groups[0])
        primary = _pick_primary_bucket(chosen["buckets"])
        return {
            "provider": "codex",
            "status": "ok",
            "source": "codex app-server",
            "observedAt": observed,
            "plan": plan,
            "selectedGroup": chosen["name"],
            "primary": _strip_internal(primary),
            "buckets": [_strip_internal(b) for b in chosen["buckets"]],
            "groups": [_strip_group(g) for g in groups],
            "credits": credits,
            "summary": "",
            "note": "",
        }

    if credits and credits.get("unlimited"):
        return {
            "provider": "codex",
            "status": "summary",
            "source": "codex app-server",
            "observedAt": observed,
            "plan": plan,
            "selectedGroup": "",
            "primary": None,
            "buckets": [],
            "groups": [],
            "credits": credits,
            "summary": "Unlimited Codex credits",
            "note": "",
        }

    return {
        "provider": "codex",
        "status": "unavailable",
        "source": "codex app-server",
        "observedAt": observed,
        "plan": plan,
        "selectedGroup": "",
        "primary": None,
        "buckets": [],
        "groups": [],
        "credits": credits,
        "summary": "",
        "note": "No rate-limit windows returned by Codex.",
    }


def _resolve_executable(provider: str, cmd=None) -> str | None:
    if isinstance(cmd, (list, tuple)) and cmd and isinstance(cmd[0], str):
        first = cmd[0].strip()
        if first:
            if Path(first).is_file():
                return first
            found = shutil.which(first)
            if found:
                return found
    return agent_tools.executable(provider)


def probe_agy(cmd=None, timeout: float = PROBE_TIMEOUT_SECONDS) -> dict:
    """Query Antigravity CLI quota with `agy usage --json` (zero LLM tokens)."""
    observed = _utc_now_iso()
    exe = _resolve_executable("agy", cmd)
    if not exe:
        return _unavailable("agy", "agy usage --json", observed, "Antigravity CLI not found.")
    try:
        res = subprocess.run(
            [exe, "usage", "--json"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired:
        return _unavailable("agy", "agy usage --json", observed, "Antigravity usage check timed out.")
    except OSError as exc:
        return _unavailable("agy", "agy usage --json", observed, f"Could not run agy: {_sanitize_note(exc)}")

    if res.returncode != 0:
        err = _sanitize_note(res.stderr or res.stdout or f"exit code {res.returncode}")
        if os.environ.get("GEMINI_API_KEY", "").strip() and "api" in err.lower():
            err = "Usage unavailable with GEMINI_API_KEY (BYOK)."
        return _unavailable("agy", "agy usage --json", observed, err or "Antigravity usage unavailable.")

    return parse_agy_usage(res.stdout, observed_at=observed)


def _terminate_process(proc: subprocess.Popen) -> None:
    try:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=2)
    except (OSError, subprocess.SubprocessError):
        pass


def probe_codex(cmd=None, timeout: float = PROBE_TIMEOUT_SECONDS) -> dict:
    """Query Codex usage over local `codex app-server --stdio` JSON-RPC."""
    observed = _utc_now_iso()
    exe = _resolve_executable("codex", cmd)
    if not exe:
        return _unavailable("codex", "codex app-server", observed, "Codex CLI not found.")

    try:
        proc = subprocess.Popen(
            [exe, "app-server", "--stdio"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except OSError as exc:
        return _unavailable("codex", "codex app-server", observed, f"Could not start codex app-server: {_sanitize_note(exc)}")

    timed_out = threading.Event()

    def _on_timeout():
        timed_out.set()
        _terminate_process(proc)

    timer = threading.Timer(timeout, _on_timeout)
    timer.daemon = True
    timer.start()
    try:
        assert proc.stdin is not None and proc.stdout is not None

        def send(obj: dict) -> None:
            proc.stdin.write(json.dumps(obj) + "\n")
            proc.stdin.flush()

        def read_response(expected_id: int) -> dict | None:
            for _ in range(CODEX_RPC_MAX_LINES):
                line = proc.stdout.readline()
                if not line:
                    return None
                s = line.strip()
                if not s.startswith("{"):
                    continue
                try:
                    msg = json.loads(s)
                except ValueError:
                    continue
                if isinstance(msg, dict) and msg.get("id") == expected_id:
                    return msg
            return None

        send({
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"clientInfo": {"name": "latchcrew", "title": "LatchCrew", "version": VERSION}},
        })
        init_resp = read_response(1)
        if timed_out.is_set():
            return _unavailable("codex", "codex app-server", observed, "Codex usage check timed out.")
        if not init_resp or "error" in init_resp:
            err = (init_resp or {}).get("error", {}).get("message", "Codex app-server initialize failed.")
            return _unavailable("codex", "codex app-server", observed, _sanitize_note(err))

        send({"jsonrpc": "2.0", "method": "initialized", "params": {}})
        send({"jsonrpc": "2.0", "id": 2, "method": "account/rateLimits/read", "params": {}})
        resp = read_response(2)
        if timed_out.is_set():
            return _unavailable("codex", "codex app-server", observed, "Codex usage check timed out.")
        if not resp:
            return _unavailable("codex", "codex app-server", observed, "Codex app-server closed before replying.")
        return parse_codex_rate_limits(resp, observed_at=observed)
    except (OSError, ValueError) as exc:
        if timed_out.is_set():
            return _unavailable("codex", "codex app-server", observed, "Codex usage check timed out.")
        return _unavailable("codex", "codex app-server", observed, f"Codex usage probe failed: {_sanitize_note(exc)}")
    finally:
        timer.cancel()
        for stream in (proc.stdin, proc.stdout):
            try:
                if stream:
                    stream.close()
            except OSError:
                pass
        _terminate_process(proc)


def _unavailable(provider: str, source: str, observed_at: str, note: str) -> dict:
    return {
        "provider": provider,
        "status": "unavailable",
        "source": source,
        "observedAt": observed_at,
        "plan": "",
        "selectedGroup": "",
        "primary": None,
        "buckets": [],
        "groups": [],
        "credits": None,
        "summary": "",
        "note": _sanitize_note(note),
    }


def _unsupported(provider: str) -> dict:
    label = PROVIDER_LABELS.get(provider, provider or "This CLI")
    return {
        "provider": provider,
        "status": "unsupported",
        "source": "",
        "observedAt": "",
        "plan": "",
        "selectedGroup": "",
        "primary": None,
        "buckets": [],
        "groups": [],
        "credits": None,
        "summary": f"Live quota is not exposed by {label} CLI.",
        "note": "LatchCrew tracks hourly run cap and reactive limit pauses separately.",
    }


def probe_provider(provider: str, cmd=None, timeout: float = PROBE_TIMEOUT_SECONDS) -> dict:
    """Dispatch a live read-only usage probe for a supported provider."""
    if provider == "agy":
        return probe_agy(cmd=cmd, timeout=timeout)
    if provider == "codex":
        return probe_codex(cmd=cmd, timeout=timeout)
    return _unsupported(provider)


def _apply_model_selection(obs: dict, model: str) -> dict:
    """For multi-group providers like agy, align primary/buckets to the agent's configured model."""
    out = dict(obs)
    groups = obs.get("groups") or []
    if obs.get("provider") == "agy" and groups and obs.get("status") == "ok":
        chosen = _select_agy_group(groups, model)
        if chosen:
            buckets = chosen.get("buckets") or []
            out["selectedGroup"] = chosen.get("name", "")
            out["buckets"] = list(buckets)
            out["primary"] = _pick_primary_bucket(buckets)
    out["model"] = model
    return out


class UsageTracker:
    """Thread-safe, provider-scoped usage cache with non-blocking background refresh."""

    def __init__(
        self,
        *,
        probe_fn=probe_provider,
        ttl_seconds: float = CACHE_TTL_SECONDS,
        error_ttl_seconds: float = ERROR_TTL_SECONDS,
        stale_seconds: float = STALE_SECONDS,
        clock=time.monotonic,
    ):
        self._probe_fn = probe_fn
        self._ttl = ttl_seconds
        self._error_ttl = error_ttl_seconds
        self._stale_after = stale_seconds
        self._clock = clock
        self._lock = threading.Lock()
        self._cache: dict[str, dict] = {}
        self._in_flight: set[str] = set()
        self._auto_enabled = False

    def enable_auto(self, enabled: bool = True) -> None:
        with self._lock:
            self._auto_enabled = bool(enabled)

    def is_auto_enabled(self) -> bool:
        with self._lock:
            return self._auto_enabled

    def is_refreshing(self, provider: str | None = None) -> bool:
        with self._lock:
            if provider:
                return provider in self._in_flight
            return bool(self._in_flight)

    def refresh(self, targets: dict[str, list[str] | None], *, force: bool = True) -> list[str]:
        """Start background probe threads for each supported provider in targets. Returns started providers."""
        started: list[str] = []
        now = self._clock()
        with self._lock:
            for provider, cmd in targets.items():
                if provider not in SUPPORTED_PROVIDERS:
                    continue
                if provider in self._in_flight:
                    continue
                entry = self._cache.get(provider)
                if not force and entry is not None:
                    ttl = self._ttl if entry["ok"] else self._error_ttl
                    if now - entry["fetched_mono"] < ttl:
                        continue
                self._in_flight.add(provider)
                started.append(provider)
                threading.Thread(
                    target=self._run_probe,
                    args=(provider, list(cmd) if isinstance(cmd, (list, tuple)) else None),
                    daemon=True,
                    name=f"usage-{provider}",
                ).start()
        return started

    def _run_probe(self, provider: str, cmd: list[str] | None) -> None:
        try:
            obs = self._probe_fn(provider, cmd)
        except Exception as exc:
            obs = _unavailable(provider, provider, _utc_now_iso(), f"Probe error: {_sanitize_note(exc)}")
        fetched = self._clock()
        is_good = obs.get("status") in ("ok", "summary")
        with self._lock:
            prev = self._cache.get(provider)
            if is_good:
                self._cache[provider] = {"data": obs, "fetched_mono": fetched, "ok": True, "last_error": ""}
            elif prev and prev.get("ok"):
                # Keep the last good observation and flag it as stale with the refresh error.
                self._cache[provider] = {
                    "data": prev["data"],
                    "fetched_mono": prev["fetched_mono"],
                    "ok": False,
                    "last_error": obs.get("note") or "Refresh failed.",
                    "last_attempt_mono": fetched,
                }
            else:
                self._cache[provider] = {"data": obs, "fetched_mono": fetched, "ok": False, "last_error": obs.get("note", "")}
            self._in_flight.discard(provider)

    def snapshot_for_agent(
        self,
        letter: str,
        cmd=None,
        *,
        run_cap: dict | None = None,
        cooldown: dict | None = None,
    ) -> dict:
        """Non-blocking usage view for one agent seat; triggers background TTL refresh when auto is enabled."""
        provider = agent_permissions.provider(cmd) or agent_tools.AGENT_TOOL.get(letter, "")
        model_info = agent_models.describe(cmd) if cmd else {"supported": False}
        model = model_info.get("model", "") if model_info.get("supported") else ""

        run_cap_out = dict(run_cap) if isinstance(run_cap, dict) else {"used": 0, "limit": 12, "timeoutMinutes": 30, "reached": False}
        cooldown_out = dict(cooldown) if isinstance(cooldown, dict) else {"active": False, "kind": "", "until": "", "untilLocal": "", "reason": ""}

        if provider not in SUPPORTED_PROVIDERS:
            base = _unsupported(provider)
            base.update(stale=False, refreshing=False, model=model, runCap=run_cap_out, cooldown=cooldown_out)
            return base

        now = self._clock()
        need_bg = False
        with self._lock:
            entry = self._cache.get(provider)
            in_flight = provider in self._in_flight
            auto = self._auto_enabled
            if entry is None:
                if auto and not in_flight:
                    need_bg = True
                    in_flight = True
            else:
                last_check = entry.get("last_attempt_mono", entry["fetched_mono"])
                ttl = self._ttl if entry["ok"] else self._error_ttl
                if auto and not in_flight and (now - last_check >= ttl):
                    need_bg = True
                    in_flight = True

        if need_bg:
            self.refresh({provider: cmd}, force=True)

        if entry is None:
            status = "loading" if in_flight else "unavailable"
            note = "Checking live quota…" if in_flight else "Click Refresh to check live quota."
            return {
                "provider": provider,
                "status": status,
                "source": "agy usage --json" if provider == "agy" else "codex app-server",
                "observedAt": "",
                "stale": False,
                "refreshing": in_flight,
                "plan": "",
                "selectedGroup": "",
                "model": model,
                "primary": None,
                "buckets": [],
                "groups": [],
                "credits": None,
                "summary": "",
                "note": note,
                "runCap": run_cap_out,
                "cooldown": cooldown_out,
            }

        age = max(0.0, now - entry["fetched_mono"])
        had_refresh_error = bool(entry.get("last_error")) and entry["data"].get("status") in ("ok", "summary")
        stale = (age >= self._stale_after) or had_refresh_error
        obs = _apply_model_selection(entry["data"], model)
        obs["stale"] = stale
        obs["refreshing"] = in_flight
        if had_refresh_error and entry.get("last_error"):
            obs["note"] = f"Showing cached quota (refresh failed: {entry['last_error']})"
        elif stale and obs.get("status") in ("ok", "summary") and not obs.get("note"):
            obs["note"] = "Cached quota may be stale; click Refresh to update."
        obs["runCap"] = run_cap_out
        obs["cooldown"] = cooldown_out
        return obs
