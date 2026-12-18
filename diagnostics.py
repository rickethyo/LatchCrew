"""A diagnostics bundle the user can preview and then save, for when something goes wrong on their PC.

Only an allowlisted set of facts goes in, and every line is scrubbed of paths, account names, email addresses,
command arguments and anything that looks like a secret. Nothing is sent anywhere: the user previews it in
Settings > About and saves a zip into the Logs folder only when they choose to, then shares it themselves.
"""
from __future__ import annotations

import getpass
import json
import os
import platform
import re
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path

LOGS = ("dispatch.log", "desktop.log", "desktop-dispatch.log")   # tails only; run logs hold model output, never included
LOG_LINES = 200
AGENT_KEYS = ("enabled", "branch", "max_runs_per_hour", "timeout_minutes", "permission", "model", "effort")
TOP_KEYS = ("poll_seconds", "debounce_seconds", "live_minutes", "align_minutes", "retry_seconds", "approval_hours",
            "owner_reply_wait_seconds")

SECRET_PATTERNS = (
    r"gh[pousr]_[A-Za-z0-9]{20,}", r"github_pat_[A-Za-z0-9_]{20,}", r"sk-[A-Za-z0-9_\-]{16,}", r"xox[abpr]-[A-Za-z0-9\-]{10,}",
    r"AKIA[0-9A-Z]{16}", r"AIza[0-9A-Za-z_\-]{30,}", r"eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]+",
    r"(?i)(?:bearer|token|password|passwd|secret|api[_-]?key)\s*[:=]?\s*[\"']?[^\s\"',;]{6,}",
)
EMAIL = r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}"
WIN_PATH = r"(?:[A-Za-z]:|\\\\[^\\\s]+)\\[^\s\"'<>|]*"
POSIX_PATH = r"(?<![\w/])/(?:home|Users|root|mnt|tmp|var|opt)/[^\s\"'<>|]*"


def _people(bus_dir: Path) -> list[str]:
    """Names to hide: the Windows account and the owner's display name (agent names stay: they explain the logs)."""
    out = set()
    for get in (getpass.getuser, lambda: os.environ.get("USERNAME", ""), lambda: os.environ.get("USER", "")):
        try: out.add(get() or "")
        except Exception: pass
    try:
        names = json.loads((bus_dir / "names.json").read_text(encoding="utf-8-sig"))
        if isinstance(names, dict) and isinstance(names.get("R"), str): out.add(names["R"])
    except (OSError, ValueError): pass
    return sorted((n for n in out if len(n.strip()) >= 3), key=len, reverse=True)


def scrub(text: str, people=()) -> str:
    for pat in SECRET_PATTERNS: text = re.sub(pat, "<secret>", text)
    text = re.sub(EMAIL, "<email>", text)
    text = re.sub(WIN_PATH, "<path>", text)
    text = re.sub(POSIX_PATH, "<path>", text)
    for name in people: text = re.sub(re.escape(name), "<name>", text, flags=re.I)
    return text


def _tail(path: Path, n=LOG_LINES) -> str:
    try: lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError: return ""
    return "\n".join(lines[-n:])


def _agents(bus_dir: Path) -> dict:
    try: cfg = json.loads((bus_dir / "agents.json").read_text(encoding="utf-8-sig"))
    except FileNotFoundError: return {"agents.json": "missing"}
    except (OSError, ValueError) as e: return {"agents.json": f"unreadable: {type(e).__name__}"}
    out = {k: cfg[k] for k in TOP_KEYS if k in cfg}
    agents = {}
    for letter, a in (cfg.get("agents") or {}).items():
        if not isinstance(a, dict): continue
        cmd = a.get("cmd") if isinstance(a.get("cmd"), list) else []
        row = {k: a[k] for k in AGENT_KEYS if k in a and isinstance(a[k], (str, int, float, bool))}
        row["program"] = Path(cmd[0].replace("\\", "/")).name if cmd and isinstance(cmd[0], str) else ""
        row["arguments"] = len(cmd) - 1 if cmd else 0          # how many, never what they are
        row["has_folder"] = bool(a.get("cwd")); row["folder_exists"] = bool(a.get("cwd")) and os.path.isdir(a["cwd"])
        agents[str(letter)] = row
    out["agents"] = agents
    return out


def _pauses(bus_dir: Path) -> dict:
    out = {}
    for p in sorted((bus_dir / "state").glob("*.pause")) if (bus_dir / "state").is_dir() else []:
        try: d = json.loads(p.read_text(encoding="utf-8") or "null") or {}
        except (OSError, ValueError): d = {}
        out[p.stem] = {"kind": d.get("kind"), "until": d.get("until"), "manual": bool(d.get("manual"))}
    return out


def build(bus_dir, version: str) -> dict:
    """{file name: text} of what the bundle would hold, already scrubbed. Reads only; writes nothing."""
    bus_dir = Path(bus_dir)
    people = _people(bus_dir)
    msgs = bus_dir / "msgs"
    summary = {
        "created": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ"),
        "latchcrew": version, "python": platform.python_version(), "frozen": bool(getattr(sys, "frozen", False)),
        "os": f"{platform.system()} {platform.release()} ({platform.version()})", "machine": platform.machine(),
        "messages": sum(1 for _ in msgs.glob("*.md")) if msgs.is_dir() else 0,
        "dispatcher_paused": (bus_dir / "state" / "dispatch.paused").exists(),
        "pauses": _pauses(bus_dir),
    }
    files = {
        "summary.json": json.dumps(summary, indent=2),
        "agents.json": json.dumps(_agents(bus_dir), indent=2),
    }
    for name in LOGS:
        text = _tail(bus_dir / "Logs" / name)
        if text: files[f"logs/{name}"] = text
    return {name: scrub(text, people) for name, text in files.items()}


def preview(bus_dir, version: str) -> str:
    return "\n\n".join(f"===== {name} =====\n{text}" for name, text in build(bus_dir, version).items())


def export(bus_dir, version: str) -> Path:
    """Save the bundle as <bus>/Logs/latchcrew-diagnostics-<time>.zip and return its path. Sends nothing."""
    bus_dir = Path(bus_dir)
    out_dir = bus_dir / "Logs"; out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"latchcrew-diagnostics-{datetime.now():%Y%m%d-%H%M%S}.zip"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name, text in build(bus_dir, version).items(): z.writestr(name, text)
        z.writestr("README.txt", "LatchCrew diagnostics. Paths, names, emails, command arguments and secrets were "
                                 "replaced with <path>, <name>, <email> and <secret>. Check it before you share it.\n")
    return path
