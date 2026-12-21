"""Read-only, provider-scoped usage and quota observations for LatchCrew agents.

Design rules:
- Uses only stable, local, signed-in CLI commands (no web scraping, no secret reads, no LLM token spend).
- Advisory only: never pauses or gates the dispatcher; core/limits.py stays authoritative.
- Keeps provider quota strictly separate from LatchCrew hourly run caps and dispatcher cooldowns.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

import agent_models
import agent_permissions
import agent_tools
from app_version import VERSION

SUPPORTED_PROVIDERS = ("claude", "codex", "agy", "copilot", "local")
PROVIDER_LABELS = {
    "claude": "Claude Code",
    "codex": "Codex",
    "agy": "Antigravity",
    "copilot": "GitHub Copilot",
    "grok": "Grok Build",
    "local": "Local API",
}
PROVIDER_SOURCES = {
    "claude": "claude -p /usage",
    "agy": "agy usage --json",
    "codex": "codex app-server",
    "copilot": "copilot account.getQuota",
    "local": "local API /models",
}

LOCAL_DEFAULT_URL = "http://127.0.0.1:8129/v1"
LOCAL_MAX_RESPONSE_BYTES = 1_000_000

CACHE_TTL_SECONDS = 240
ERROR_TTL_SECONDS = 60
STALE_SECONDS = 600
PROBE_TIMEOUT_SECONDS = 15
CODEX_RPC_MAX_LINES = 80

_PATH_RE = re.compile(r"(?:[A-Za-z]:\\|/(?:Users|home|var|tmp)/)[^\s\"',;]+")
_WINDOW_ORDER = {"1h": 60, "5h": 300, "24h": 1440, "daily": 1440, "weekly": 10080, "7d": 10080}


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _split_used(used) -> tuple[int, int]:
    """Return whole (remainingPct, usedPct) from a used percentage; the pair always sums to 100.

    Ordinary rounding, except a window that has been touched never reads 100% left and one
    with anything left never reads 0% left, so the meter can't hide recent use or a last sliver.
    """
    u = float(used)
    if not math.isfinite(u):
        raise ValueError("usage percentage is not a number")
    u = max(0.0, min(100.0, u))
    whole = int(round(u))
    if 0 < u < 100:
        whole = max(1, min(99, whole))
    return 100 - whole, whole


def _split_remaining(remaining) -> tuple[int, int]:
    """Same as _split_used, for providers that report the remaining share."""
    return _split_used(100.0 - float(remaining))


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
    """Shortest window first (the 5-hour slice when there is one); on ties the tightest.

    The card leads with the window that moves fastest; the console shows the tightest
    other window beside it, so a nearly spent weekly limit stays visible.
    """
    if not buckets:
        return None
    return min(
        buckets,
        key=lambda b: (
            b.get("_sortMins", _WINDOW_ORDER.get(b.get("window", ""), 99999)),
            b.get("remainingPct", 100),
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
            rem, used_pct = _split_remaining(f * 100)
            window, label, sort_mins = _window_meta(str(b.get("window") or ""))
            parsed_buckets.append({
                "id": str(b.get("id") or f"{window}"),
                "label": label,
                "name": str(b.get("name") or f"{label} Limit Remaining"),
                "window": window,
                "remainingPct": rem,
                "usedPct": used_pct,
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
            rem_pct, used_pct = _split_used(used_raw)
        except (TypeError, ValueError):
            continue
        window, label, sort_mins = _window_meta("", win.get("windowDurationMins"))
        win_title = "Weekly Window" if window == "weekly" else f"{label} Window"
        buckets.append({
            "id": f"{limit_id}-{slot}",
            "label": label,
            "name": win_title,
            "window": window,
            "remainingPct": rem_pct,
            "usedPct": used_pct,
            "resetsAt": _epoch_to_iso(win.get("resetsAt")),
            "description": f"{rem_pct}% remaining ({used_pct}% used)",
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


def _extract_json_objects(raw_text: str) -> list[dict]:
    """Parse either a single JSON object or NDJSON stream lines into a list of dicts."""
    text = str(raw_text or "").strip()
    if not text:
        return []
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return [parsed]
    except ValueError:
        pass
    objs: list[dict] = []
    for line in text.splitlines():
        s = line.strip()
        if not (s.startswith("{") and s.endswith("}")):
            continue
        try:
            parsed = json.loads(s)
        except ValueError:
            continue
        if isinstance(parsed, dict):
            objs.append(parsed)
    return objs


def _pick_claude_primary(buckets: list[dict], model: str = "") -> dict | None:
    """Pick the primary applicable Claude bucket (all-model windows + matching model-specific windows)."""
    if not buckets:
        return None
    low_model = str(model or "").strip().lower()
    if low_model:
        applicable = []
        for b in buckets:
            scope = str(b.get("scope") or "").strip().lower()
            if not scope or scope in low_model or low_model in scope:
                applicable.append(b)
        if applicable:
            return _pick_primary_bucket(applicable)
    return _pick_primary_bucket(buckets)


def _claude_limit_meta(kind_raw: str, group_raw: str, scope_raw: str) -> tuple[str, str, str, str, str, int]:
    """Return (bucket_id, window, label, display_name, scope_tag, sort_mins)."""
    kind = str(kind_raw or "").strip().lower()
    group = str(group_raw or "").strip().lower()
    scope = str(scope_raw or "").strip()

    if kind == "session" or group == "session" or "5h" in kind or "five_hour" in kind:
        name = f"Current Session ({scope})" if scope else "Current Session"
        bid = f"claude-session-{scope.lower()}" if scope else "claude-session"
        return bid, "5h", "5h", name, scope.lower(), 300

    if kind in ("weekly_all", "weekly", "week") and not scope:
        return "claude-weekly-all", "weekly", "7d", "Weekly (All Models)", "", 10080

    if group == "weekly" or kind.startswith("weekly"):
        inferred = scope
        if not inferred and kind.startswith("weekly_"):
            tail = kind[len("weekly_"):].strip()
            if tail and tail not in ("all", "all_models"):
                inferred = tail.replace("_", " ").title()
        if not inferred or inferred.lower() in ("all", "all models"):
            return "claude-weekly-all", "weekly", "7d", "Weekly (All Models)", "", 10080
        slug = re.sub(r"[^a-z0-9]+", "-", inferred.lower()).strip("-") or "model"
        return f"claude-weekly-{slug}", "weekly", "7d", f"Weekly ({inferred})", inferred.lower(), 10081

    window, label, sort_mins = _window_meta(group or kind)
    title = (kind or group or "quota").replace("_", " ").title()
    if scope:
        title = f"{title} ({scope})"
    slug = re.sub(r"[^a-z0-9]+", "-", f"{kind or group or 'quota'}-{scope}".lower()).strip("-")
    return f"claude-{slug}", window, label, title, scope.lower(), sort_mins


def _parse_claude_text_buckets(text: str) -> list[dict]:
    """Fallback parser for Claude Code `/usage` plain text when structured `usage_report` is absent."""
    buckets: list[dict] = []
    for raw_line in str(text or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        m_sess = re.match(r"^Current\s+session\s*:\s*(\d+(?:\.\d+)?)\s*%\s*used\b(.*)$", line, re.IGNORECASE)
        if m_sess:
            rem, used = _split_used(m_sess.group(1))
            tail = m_sess.group(2)
            m_reset = re.search(r"resets\s+(.+)$", tail, re.IGNORECASE)
            desc = f"Resets {_sanitize_note(m_reset.group(1), 80)}" if m_reset else f"{rem}% remaining ({used}% used)"
            buckets.append({
                "id": "claude-session",
                "label": "5h",
                "name": "Current Session",
                "window": "5h",
                "scope": "",
                "remainingPct": rem,
                "usedPct": used,
                "resetsAt": "",
                "description": desc,
                "_sortMins": 300,
            })
            continue

        m_week = re.match(
            r"^Current\s+week(?:\s*\(([^)]+)\))?\s*:\s*(\d+(?:\.\d+)?)\s*%\s*used\b(.*)$",
            line,
            re.IGNORECASE,
        )
        if m_week:
            sub = (m_week.group(1) or "").strip()
            rem, used = _split_used(m_week.group(2))
            tail = m_week.group(3)
            is_all = not sub or sub.lower() in ("all", "all models")
            scope = "" if is_all else sub.lower()
            name = "Weekly (All Models)" if is_all else f"Weekly ({sub})"
            slug = "all" if is_all else (re.sub(r"[^a-z0-9]+", "-", scope).strip("-") or "model")
            m_reset = re.search(r"resets\s+(.+)$", tail, re.IGNORECASE)
            desc = f"Resets {_sanitize_note(m_reset.group(1), 80)}" if m_reset else f"{rem}% remaining ({used}% used)"
            buckets.append({
                "id": f"claude-weekly-{slug}",
                "label": "7d",
                "name": name,
                "window": "weekly",
                "scope": scope,
                "remainingPct": rem,
                "usedPct": used,
                "resetsAt": "",
                "description": desc,
                "_sortMins": 10080 if is_all else 10081,
            })
    return buckets


def parse_claude_usage(raw_text: str, model: str = "", observed_at: str = "") -> dict:
    """Normalize `claude -p /usage` (stream-json, json, or text) into the shared usage schema."""
    observed = observed_at or _utc_now_iso()
    source = PROVIDER_SOURCES["claude"]
    objs = _extract_json_objects(raw_text)

    usage_report: dict | None = None
    result_obj: dict | None = None
    result_text = ""

    for obj in objs:
        if isinstance(obj.get("usage_report"), dict):
            usage_report = obj["usage_report"]
        if obj.get("type") == "result":
            result_obj = obj
            if isinstance(obj.get("result"), str) and obj["result"].strip():
                result_text = obj["result"]
        elif obj.get("type") == "assistant" and not result_text:
            msg = obj.get("message")
            if isinstance(msg, dict) and isinstance(msg.get("content"), list):
                parts = [
                    str(block.get("text") or "")
                    for block in msg["content"]
                    if isinstance(block, dict) and block.get("type") == "text"
                ]
                joined = "\n".join(p for p in parts if p.strip())
                if joined:
                    result_text = joined

    if result_obj and result_obj.get("is_error") is True:
        err = result_obj.get("result") or result_obj.get("error") or result_obj.get("subtype") or "Claude usage command failed."
        return _unavailable("claude", source, observed, _sanitize_note(err))

    buckets: list[dict] = []
    credits = None
    if isinstance(usage_report, dict):
        rl = usage_report.get("rate_limits")
        if isinstance(rl, dict):
            raw_limits = rl.get("limits") if isinstance(rl.get("limits"), list) else []
            for item in raw_limits:
                if not isinstance(item, dict):
                    continue
                pct_raw = item.get("percent")
                if pct_raw is None or isinstance(pct_raw, bool):
                    continue
                try:
                    rem_pct, used_pct = _split_used(pct_raw)
                except (TypeError, ValueError):
                    continue
                bid, window, label, name, scope_tag, sort_mins = _claude_limit_meta(
                    str(item.get("kind") or ""),
                    str(item.get("group") or ""),
                    str(item.get("scope") or ""),
                )
                buckets.append({
                    "id": bid,
                    "label": label,
                    "name": name,
                    "window": window,
                    "scope": scope_tag,
                    "remainingPct": rem_pct,
                    "usedPct": used_pct,
                    "resetsAt": _normalize_iso(item.get("resets_at") or item.get("resetsAt")),
                    "description": f"{rem_pct}% remaining ({used_pct}% used)",
                    "_sortMins": sort_mins,
                })

            extra = rl.get("extra_usage")
            if isinstance(extra, dict) and extra.get("is_enabled") is True:
                util = extra.get("utilization")
                if util is not None and not isinstance(util, bool):
                    try:
                        balance = f"Extra usage: {max(0, min(100, int(round(float(util)))))}% used"
                    except (TypeError, ValueError):
                        balance = "Extra usage enabled"
                else:
                    balance = "Extra usage enabled"
                credits = {"hasCredits": True, "unlimited": False, "balance": balance}

    text_source = result_text or ("" if objs else str(raw_text or ""))
    if not buckets and text_source:
        buckets = _parse_claude_text_buckets(text_source)

    if buckets:
        buckets.sort(key=lambda item: (item["_sortMins"], item["id"]))
        primary = _pick_claude_primary(buckets, model)
        stripped = [_strip_internal(b) for b in buckets]
        return {
            "provider": "claude",
            "status": "ok",
            "source": source,
            "observedAt": observed,
            "plan": "",
            "selectedGroup": "Claude Code",
            "primary": _strip_internal(primary),
            "buckets": stripped,
            "groups": [{"name": "Claude Code", "description": "", "buckets": stripped}],
            "credits": credits,
            "summary": "",
            "note": "",
        }

    first_line = next((ln.strip() for ln in str(text_source or "").splitlines() if ln.strip()), "")
    if first_line:
        low_line = first_line.lower()
        if any(tok in low_line for tok in ("not logged in", "not signed in", "/login", "sign in", "authentication", "unauthorized", "invalid api key", "unknown command")):
            return _unavailable("claude", source, observed, first_line)
        return {
            "provider": "claude",
            "status": "summary",
            "source": source,
            "observedAt": observed,
            "plan": "",
            "selectedGroup": "",
            "primary": None,
            "buckets": [],
            "groups": [],
            "credits": credits,
            "summary": _sanitize_note(first_line, 180),
            "note": "",
        }

    return _unavailable("claude", source, observed, "No usage windows returned by Claude Code CLI.")


def _claude_probe_env() -> dict[str, str]:
    """Build a clean environment for `claude -p /usage` without nesting blocks or LatchCrew bus vars."""
    env: dict[str, str] = {}
    for k, v in os.environ.items():
        if k == "CLAUDECODE":
            continue
        if k.startswith(("LATCHCREW_", "AGENTBUS_")):
            continue
        if k.startswith("CLAUDE_CODE_") and k != "CLAUDE_CODE_OAUTH_TOKEN":
            continue
        env[k] = v
    return env


def probe_claude(cmd=None, timeout: float = PROBE_TIMEOUT_SECONDS) -> dict:
    """Query Claude Code CLI quota with `claude -p /usage` (zero LLM tokens, local command)."""
    observed = _utc_now_iso()
    source = PROVIDER_SOURCES["claude"]
    exe = _resolve_executable("claude", cmd)
    if not exe:
        return _unavailable("claude", source, observed, "Claude Code CLI not found.")

    base_args = [exe, "-p", "/usage", "--no-session-persistence", "--safe-mode", "--output-format", "stream-json", "--verbose"]
    env = _claude_probe_env()
    run_kwargs = dict(
        cwd=tempfile.gettempdir(),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        env=env,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )

    try:
        res = subprocess.run(base_args, **run_kwargs)
        combined = f"{res.stderr or ''}\n{res.stdout or ''}".lower()
        if res.returncode != 0 and "safe-mode" in combined and ("unknown" in combined or "unrecognized" in combined):
            fallback_args = [a for a in base_args if a != "--safe-mode"]
            res = subprocess.run(fallback_args, **run_kwargs)
    except subprocess.TimeoutExpired:
        return _unavailable("claude", source, observed, "Claude Code usage check timed out.")
    except OSError as exc:
        return _unavailable("claude", source, observed, f"Could not run claude: {_sanitize_note(exc)}")

    if res.returncode != 0:
        if res.stdout and res.stdout.strip():
            parsed = parse_claude_usage(res.stdout, observed_at=observed)
            if parsed.get("status") in ("ok", "summary") or parsed.get("note") != "No usage windows returned by Claude Code CLI.":
                return parsed
        err = _sanitize_note(res.stderr or res.stdout or f"exit code {res.returncode}")
        return _unavailable("claude", source, observed, err or "Claude Code usage unavailable.")

    return parse_claude_usage(res.stdout, observed_at=observed)


def parse_copilot_quota(payload: dict, observed_at: str = "") -> dict:
    """Normalize SDK account.getQuota snapshots; never treat per-run stats as quota.

    The CLI uses chat entitlement for token billing and premium_interactions for
    legacy billing. Zero-entitlement placeholders must not become empty meters.
    """
    obs = _unavailable("copilot", PROVIDER_SOURCES["copilot"], observed_at or _utc_now_iso(),
                       "No account quota returned by GitHub Copilot CLI.")
    if not isinstance(payload, dict) or "error" in payload:
        obs["note"] = "Copilot account quota unavailable; check CLI sign-in and version."
        return obs
    result = payload.get("result", payload)
    snapshots = result.get("quotaSnapshots") if isinstance(result, dict) else None
    if not isinstance(snapshots, dict):
        return obs

    groups = []
    selected = None
    unlimited = False
    for key, title in (("chat", "Chat"), ("premium_interactions", "Premium requests"),
                       ("completions", "Completions")):
        raw = snapshots.get(key)
        if not isinstance(raw, dict):
            continue
        if raw.get("isUnlimitedEntitlement") is True:
            if key != "completions":
                unlimited = True
            continue
        entitlement = raw.get("entitlementRequests")
        remaining = raw.get("remainingPercentage")
        if isinstance(remaining, bool) or not isinstance(remaining, (int, float)) or not math.isfinite(remaining):
            continue
        if isinstance(entitlement, bool) or not isinstance(entitlement, (int, float)) or not math.isfinite(entitlement) or entitlement <= 0:
            continue
        rem, used_pct = _split_remaining(remaining)
        unit = "AI credits" if key == "chat" and raw.get("tokenBasedBilling") is True else "requests"
        used = raw.get("usedRequests")
        description = f"{rem}% remaining"
        if isinstance(used, (int, float)) and not isinstance(used, bool) and math.isfinite(used):
            description += f"; {used:g}/{entitlement:g} {unit} used"
        if raw.get("usageAllowedWithExhaustedQuota") is True or raw.get("overageAllowedWithExhaustedQuota") is True:
            description += "; additional usage allowed"
        bucket = {
            "id": f"copilot-{key}", "label": "plan", "name": f"{title} plan quota",
            "window": "plan", "remainingPct": rem, "usedPct": used_pct,
            "resetsAt": _normalize_iso(raw.get("resetDate")), "description": description,
        }
        group = {"name": title, "description": "Account-wide entitlement", "buckets": [bucket]}
        groups.append(group)
        if key != "completions" and (selected is None or
                (key == "premium_interactions" and raw.get("tokenBasedBilling") is not True)):
            selected = group
    # Completions are a separate IDE entitlement, not the coding agent's quota.
    if selected:
        obs.update(status="ok", selectedGroup=selected["name"], primary=selected["buckets"][0],
                   buckets=selected["buckets"], groups=groups,
                   note="Account entitlement only; session and weekly limits are not returned by this endpoint.")
    elif unlimited:
        obs.update(status="summary", summary="Unlimited Copilot account entitlement", note="")
    return obs


def probe_copilot(cmd=None, timeout: float = PROBE_TIMEOUT_SECONDS) -> dict:
    """Read quota over the CLI's SDK stdio transport, without creating a session.

    Protocol: github/copilot-sdk python/copilot/{_jsonrpc.py,_generated/rpc.py}.
    Do not fall back to -p /usage: it can send the text to an LLM and spend quota.
    """
    observed = _utc_now_iso()
    source = PROVIDER_SOURCES["copilot"]
    exe = _resolve_executable("copilot", cmd)
    if not exe:
        return _unavailable("copilot", source, observed, "GitHub Copilot CLI not found.")
    try:
        proc = subprocess.Popen(
            [exe, "--headless", "--stdio", "--no-auto-update"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            cwd=tempfile.gettempdir(),
            env={k: v for k, v in os.environ.items() if not k.startswith(("LATCHCREW_", "AGENTBUS_"))},
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except OSError:
        return _unavailable("copilot", source, observed, "Could not start GitHub Copilot CLI.")
    timed_out = threading.Event()

    def expire():
        timed_out.set()
        _terminate_process(proc)

    timer = threading.Timer(timeout, expire)
    timer.daemon = True
    timer.start()
    try:
        data = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "account.getQuota", "params": {}}).encode("utf-8")
        proc.stdin.write(f"Content-Length: {len(data)}\r\n\r\n".encode("ascii") + data)
        proc.stdin.flush()
        for _ in range(80):
            length = None
            for _ in range(16):
                line = proc.stdout.readline(256)
                if not line or len(line) >= 256:
                    raise ValueError("Invalid RPC header")
                if line in (b"\r\n", b"\n"):
                    break
                if line.lower().startswith(b"content-length:"):
                    length = int(line.split(b":", 1)[1])
            else:
                raise ValueError("Too many RPC headers")
            if length is None or not 0 < length <= 1024 * 1024:
                raise ValueError("Invalid RPC length")
            chunks = bytearray()
            while len(chunks) < length:
                chunk = proc.stdout.read(length - len(chunks))
                if not chunk:
                    raise ValueError("Truncated RPC response")
                chunks.extend(chunk)
            response = json.loads(chunks)
            if isinstance(response, dict) and response.get("id") == 1:
                return parse_copilot_quota(response, observed_at=observed)
        raise ValueError("No quota response")
    except (OSError, ValueError):
        note = "Copilot usage check timed out." if timed_out.is_set() else "Copilot account quota unavailable; check CLI sign-in and version."
        return _unavailable("copilot", source, observed, note)
    finally:
        timer.cancel()
        _terminate_process(proc)
        for stream in (proc.stdin, proc.stdout):
            try:
                if stream:
                    stream.close()
            except OSError:
                pass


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


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _short_model_name(model: str) -> str:
    text = str(model or "").strip()
    if not text:
        return ""
    if "/" in text:
        _, tail = text.rsplit("/", 1)
        if tail.strip():
            return tail.strip()
    return text


def _is_loopback_http(url_text: str) -> bool:
    if not url_text or not isinstance(url_text, str):
        return False
    parsed = urlsplit(url_text.strip())
    return (
        parsed.scheme == "http"
        and parsed.hostname in ("127.0.0.1", "::1", "localhost")
        and parsed.username is None
        and parsed.password is None
        and not parsed.query
        and not parsed.fragment
    )


def parse_local_cmd(cmd, letter: str = "") -> dict | None:
    """Extract Local API adapter settings from an agents.json command list.

    Note: keyFile is only for in-memory loopback header reads and must never be serialized.
    """
    if not isinstance(cmd, (list, tuple)) or not cmd:
        return None
    parts = [str(item) for item in cmd if isinstance(item, str)]
    if not parts:
        return None
    has_script = any(Path(part).name.casefold() == "local_agent.py" for part in parts)
    base_url = ""
    key_file = ""
    model = ""
    i = 0
    while i < len(parts):
        arg = parts[i]
        flag, eq, val = arg.partition("=")
        nxt = parts[i + 1] if i + 1 < len(parts) else ""
        if flag == "--base-url":
            base_url = (val if eq else nxt).strip()
            if not eq:
                i += 1
        elif flag == "--key-file":
            key_file = (val if eq else nxt).strip()
            if not eq:
                i += 1
        elif flag == "--model":
            model = (val if eq else nxt).strip()
            if not eq:
                i += 1
        i += 1
    if not has_script and not (letter == "L" and (base_url or model)):
        return None
    if not base_url and has_script:
        base_url = LOCAL_DEFAULT_URL
    return {"baseUrl": base_url, "keyFile": key_file, "model": model}


def provider_for_agent(letter: str, cmd=None) -> str:
    """Resolve the usage provider key for an agent seat."""
    known = agent_permissions.provider(cmd)
    if known:
        return known
    if parse_local_cmd(cmd, letter):
        return "local"
    return agent_tools.AGENT_TOOL.get(letter, "")


def _clean_positive_int(value) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        num = int(round(float(value)))
    except (TypeError, ValueError):
        return None
    return num if num > 0 else None


def _clean_positive_float(value, digits: int = 1) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(num) or num <= 0:
        return None
    return round(num, digits)


def _merge_local_run_stats(stats: dict, run_stats: dict | None) -> dict:
    out = dict(stats)
    if not isinstance(run_stats, dict):
        return out
    for key in (
        "lastRunMs",
        "lastTokens",
        "promptTokens",
        "completionTokens",
        "cachedTokens",
        "tokensLastHour",
        "requestMs",
        "requests",
    ):
        val = _clean_positive_int(run_stats.get(key))
        if val is not None:
            out[key] = val
    tps = _clean_positive_float(run_stats.get("tokensPerSecond"), 1)
    if tps is not None:
        out["tokensPerSecond"] = tps
    exit_code = run_stats.get("lastExitCode")
    if isinstance(exit_code, int) and not isinstance(exit_code, bool):
        out["lastExitCode"] = exit_code
    last_at = _normalize_iso(run_stats.get("lastRunAt"))
    if last_at:
        out["lastRunAt"] = last_at
    return out


def parse_local_api_status(
    models_payload,
    health_payload=None,
    *,
    model: str = "",
    latency_ms: float | None = None,
    observed_at: str = "",
) -> dict:
    """Normalize read-only loopback `/models` (and optional `/lu/v1/health`) responses."""
    observed = observed_at or _utc_now_iso()
    source = PROVIDER_SOURCES["local"]
    configured = str(model or "").strip()
    short_model = _short_model_name(configured)

    if not isinstance(models_payload, dict) or not isinstance(models_payload.get("data"), list):
        obs = _unavailable("local", source, observed, "Unexpected /models response from Local API.")
        obs["model"] = configured
        obs["localStats"] = {
            "reachable": False,
            "model": configured,
            "modelShort": short_model,
        }
        return obs

    entries = [item for item in models_payload["data"] if isinstance(item, dict) and isinstance(item.get("id"), str)]
    model_ids = [item["id"].strip() for item in entries if item["id"].strip()]
    matched = next((item for item in entries if item["id"].strip() == configured), None) if configured else None
    model_available = (matched is not None) if configured else None

    backend = ""
    context_length = None
    if matched:
        backend = _sanitize_note(matched.get("owned_by") or "", 48)
        for ctx_key in ("context_length", "max_model_len", "context_window"):
            context_length = _clean_positive_int(matched.get(ctx_key))
            if context_length is not None:
                break
    elif entries:
        owners = {str(item.get("owned_by") or "").strip() for item in entries if item.get("owned_by")}
        if len(owners) == 1:
            backend = _sanitize_note(next(iter(owners)), 48)

    loaded_model = ""
    model_loaded: bool | None = None
    if isinstance(health_payload, dict) and isinstance(health_payload.get("lanes"), dict):
        source = "local API /models + /lu/v1/health"
        lanes = health_payload["lanes"]
        prefix = configured.split("/", 1)[0].strip().lower() if "/" in configured else ""
        chosen_lane = lanes.get(prefix) if prefix and isinstance(lanes.get(prefix), dict) else None
        if chosen_lane is None:
            for lane in lanes.values():
                if isinstance(lane, dict) and isinstance(lane.get("loaded"), str) and lane["loaded"].strip():
                    chosen_lane = lane
                    break
        if isinstance(chosen_lane, dict):
            if chosen_lane.get("label"):
                backend = _sanitize_note(chosen_lane["label"], 48)
            raw_loaded = str(chosen_lane.get("loaded") or "").strip()
            loaded_model = raw_loaded
            if configured:
                model_loaded = bool(raw_loaded) and (
                    raw_loaded == configured or _short_model_name(raw_loaded) == short_model
                )

    ping_ms = _clean_positive_int(latency_ms)
    local_stats: dict = {
        "reachable": True,
        "model": configured,
        "modelShort": short_model,
        "modelCount": len(model_ids),
    }
    if model_available is not None:
        local_stats["modelAvailable"] = model_available
    if loaded_model:
        local_stats["loadedModel"] = loaded_model
        local_stats["loadedModelShort"] = _short_model_name(loaded_model)
    if model_loaded is not None:
        local_stats["modelLoaded"] = model_loaded
    if backend:
        local_stats["backend"] = backend
    if ping_ms is not None:
        local_stats["pingMs"] = ping_ms
    if context_length is not None:
        local_stats["contextLength"] = context_length

    summary_bits = []
    if short_model:
        if model_available is False:
            summary_bits.append(f"{short_model} not listed")
        elif model_loaded is True:
            summary_bits.append(f"{short_model} loaded")
        elif model_loaded is False:
            summary_bits.append(f"{short_model} standby")
        else:
            summary_bits.append(short_model)
    summary_bits.append(f"{len(model_ids)} model" + ("" if len(model_ids) == 1 else "s"))
    note = ""
    if configured and model_available is False:
        note = f"Configured model '{configured}' was not returned by /models."

    return {
        "provider": "local",
        "status": "ok",
        "source": source,
        "observedAt": observed,
        "plan": "",
        "selectedGroup": backend or "Local API",
        "model": configured,
        "primary": None,
        "buckets": [],
        "groups": [],
        "credits": None,
        "summary": " · ".join(summary_bits),
        "note": note,
        "localStats": local_stats,
    }


def _read_local_key_secret(key_file: str) -> str:
    """Read an API key in-memory only; never surface the path or value in errors."""
    if not key_file:
        return ""
    try:
        key = Path(key_file).expanduser().read_text(encoding="utf-8-sig").strip()
    except OSError:
        raise ValueError("Could not read Local API key file.") from None
    if not key or not key.isascii() or any(c.isspace() for c in key):
        raise ValueError("Local API key file does not contain a valid single-token key.")
    return key


def _local_get_json(url: str, headers: dict[str, str], timeout: float) -> tuple[dict, float]:
    opener = build_opener(ProxyHandler({}), _NoRedirect())
    req = Request(url, headers=headers, method="GET")
    started = time.perf_counter()
    with opener.open(req, timeout=timeout) as resp:
        raw = resp.read(LOCAL_MAX_RESPONSE_BYTES)
    elapsed_ms = (time.perf_counter() - started) * 1000.0
    parsed = json.loads(raw.decode("utf-8", errors="replace"))
    if not isinstance(parsed, dict):
        raise ValueError("Local API returned non-object JSON.")
    return parsed, elapsed_ms


def probe_local(cmd=None, timeout: float = PROBE_TIMEOUT_SECONDS) -> dict:
    """Read-only probe of the configured loopback Local API (`/models` + optional `/lu/v1/health`)."""
    observed = _utc_now_iso()
    source = PROVIDER_SOURCES["local"]
    cfg = parse_local_cmd(cmd, "L")
    if not cfg:
        return _unavailable("local", source, observed, "Local API command is not configured.")
    base_url = cfg["baseUrl"]
    model = cfg["model"]
    short_model = _short_model_name(model)

    def _fail(note: str) -> dict:
        obs = _unavailable("local", source, observed, note)
        obs["model"] = model
        obs["localStats"] = {
            "reachable": False,
            "model": model,
            "modelShort": short_model,
        }
        return obs

    if not _is_loopback_http(base_url):
        return _fail("Local API URL must use a loopback HTTP address.")

    headers = {"Accept": "application/json"}
    if cfg["keyFile"]:
        try:
            key = _read_local_key_secret(cfg["keyFile"])
        except ValueError as err:
            return _fail(str(err))
        headers["Authorization"] = f"Bearer {key}"

    try:
        models_payload, latency_ms = _local_get_json(
            base_url.rstrip("/") + "/models",
            headers,
            timeout=timeout,
        )
    except HTTPError as err:
        if err.code in (401, 403):
            return _fail(f"Local API rejected credentials (HTTP {err.code}).")
        return _fail(f"Local API /models returned HTTP {err.code}.")
    except (URLError, TimeoutError, OSError):
        return _fail("Local API unreachable or timed out.")
    except ValueError as err:
        return _fail(str(err))

    health_payload = None
    parsed_base = urlsplit(base_url)
    origin = f"{parsed_base.scheme}://{parsed_base.netloc}"
    try:
        health_payload, _ = _local_get_json(
            origin + "/lu/v1/health",
            headers,
            timeout=min(timeout, 10.0),
        )
    except (HTTPError, URLError, TimeoutError, OSError, ValueError):
        health_payload = None

    return parse_local_api_status(
        models_payload,
        health_payload,
        model=model,
        latency_ms=latency_ms,
        observed_at=observed,
    )


def probe_provider(provider: str, cmd=None, timeout: float = PROBE_TIMEOUT_SECONDS) -> dict:
    """Dispatch a live read-only usage probe for a supported provider."""
    if provider == "claude":
        return probe_claude(cmd=cmd, timeout=timeout)
    if provider == "agy":
        return probe_agy(cmd=cmd, timeout=timeout)
    if provider == "codex":
        return probe_codex(cmd=cmd, timeout=timeout)
    if provider == "copilot":
        return probe_copilot(cmd=cmd, timeout=timeout)
    if provider == "local":
        return probe_local(cmd=cmd, timeout=timeout)
    return _unsupported(provider)


def _apply_model_selection(obs: dict, model: str) -> dict:
    """For multi-group or scoped providers, align primary/buckets to the agent's configured model."""
    out = dict(obs)
    groups = obs.get("groups") or []
    if obs.get("provider") == "agy" and groups and obs.get("status") == "ok":
        chosen = _select_agy_group(groups, model)
        if chosen:
            buckets = chosen.get("buckets") or []
            out["selectedGroup"] = chosen.get("name", "")
            out["buckets"] = list(buckets)
            out["primary"] = _pick_primary_bucket(buckets)
    elif obs.get("provider") == "claude" and obs.get("status") == "ok":
        buckets = obs.get("buckets") or []
        if buckets:
            out["primary"] = _pick_claude_primary(buckets, model)
    elif obs.get("provider") == "local" and isinstance(obs.get("localStats"), dict):
        ls = dict(obs["localStats"])
        if model and not ls.get("model"):
            ls["model"] = model
            ls["modelShort"] = _short_model_name(model)
        out["localStats"] = ls
    out["model"] = model or out.get("model", "")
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
        local_run_stats: dict | None = None,
    ) -> dict:
        """Non-blocking usage view for one agent seat; triggers background TTL refresh when auto is enabled."""
        provider = provider_for_agent(letter, cmd)
        model_info = agent_models.describe(cmd) if cmd else {"supported": False}
        model = model_info.get("model", "") if model_info.get("supported") else ""
        if provider == "local" and not model:
            local_cfg = parse_local_cmd(cmd, letter)
            model = local_cfg.get("model", "") if local_cfg else ""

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
            if provider == "local":
                note = "Checking Local API…" if in_flight else "Click Refresh to check Local API."
            else:
                note = "Checking live quota…" if in_flight else "Click Refresh to check live quota."
            out = {
                "provider": provider,
                "status": status,
                "source": PROVIDER_SOURCES.get(provider, provider),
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
            if provider == "local":
                out["localStats"] = _merge_local_run_stats(
                    {"reachable": None if in_flight else False, "model": model, "modelShort": _short_model_name(model)},
                    local_run_stats,
                )
            return out

        age = max(0.0, now - entry["fetched_mono"])
        had_refresh_error = bool(entry.get("last_error")) and entry["data"].get("status") in ("ok", "summary")
        stale = (age >= self._stale_after) or had_refresh_error
        obs = _apply_model_selection(entry["data"], model)
        obs["stale"] = stale
        obs["refreshing"] = in_flight
        noun = "API stats" if provider == "local" else "quota"
        if had_refresh_error and entry.get("last_error"):
            obs["note"] = f"Showing cached {noun} (refresh failed: {entry['last_error']})"
        elif stale and obs.get("status") in ("ok", "summary") and not obs.get("note"):
            obs["note"] = f"Cached {noun} may be stale; click Refresh to update."
        if provider == "local":
            base_ls = obs.get("localStats") if isinstance(obs.get("localStats"), dict) else {
                "reachable": obs.get("status") == "ok",
                "model": model,
                "modelShort": _short_model_name(model),
            }
            obs["localStats"] = _merge_local_run_stats(base_ls, local_run_stats)
        obs["runCap"] = run_cap_out
        obs["cooldown"] = cooldown_out
        return obs
