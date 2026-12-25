"""Visual QA screenshot harness for LatchCrew UI themes.

Serves ``ui/`` locally with a deterministic fixture ``window.__STATIC_SNAPSHOT__``
and ``window.__STATIC_THEME__``, then drives headless Chromium (Microsoft Edge,
Google Chrome, or Chromium) to capture one PNG per theme.

Usage:
    python tools/ui_snapshots.py
    python tools/ui_snapshots.py --out dist/ui-snapshots --viewport 1600x960
    python tools/ui_snapshots.py --themes mardi_gras,light --scale 1
"""
from __future__ import annotations

import argparse
import functools
import http.server
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Callable, Iterable

ROOT = Path(__file__).resolve().parent.parent
UI_DIR = ROOT / "ui"
DEFAULT_OUT_DIR = ROOT / "dist" / "ui-snapshots"
THEMES: tuple[str, ...] = ("mardi_gras", "christmas", "obsidian", "light", "xp")
DEFAULT_VIEWPORT: tuple[int, int] = (1600, 960)
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def _app_version() -> str:
    try:
        if str(ROOT) not in sys.path:
            sys.path.insert(0, str(ROOT))
        import app_version  # type: ignore

        ver = getattr(app_version, "VERSION", "")
        if isinstance(ver, str) and ver.strip():
            return ver.strip()
    except Exception:
        pass
    return "9.2.4"


def build_fixture_flow() -> dict:
    """What ``get_flow`` returns for a made-up run: three pull requests in different states, drawn by the real builder."""
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    import flow_graph

    names = {"A": "Ann", "S": "Ben", "G": "Sam", "R": "Owner"}
    letters = {name: letter for letter, name in names.items()}
    start = datetime(2026, 12, 18, 13, 40, tzinfo=timezone.utc)
    story = [  # id, minute, to, kind, subject, fields
        ("R20", 0, "A", "handoff", "Add a theme picker to Settings", {}),
        ("A21", 3, "S", "handoff", "Build the picker and save the choice", {"from-work": "R20"}),
        ("A22", 4, "G", "handoff", "Draw the five theme previews", {"from-work": "R20"}),
        ("A23", 5, "S", "handoff", "Write the picker's help page", {"from-work": "R20"}),
        ("S24", 7, "A", "fyi", "Started: the choice is stored for each user", {"work": "A21"}),
        ("S25", 18, "A", "mini", "The picker works and is in PR 21", {"work": "A21", "pr": "21", "commit": "1a2b3c4d5e", "tests": "42 pass"}),
        ("S26", 19, "A", "handoff", "Review PR 21 at 1a2b3c4", {"purpose": "review", "pr": "21", "from-work": "A21", "commit": "1a2b3c4d5e"}),
        ("G27", 20, "A", "mini", "All five previews are in PR 22", {"work": "A22", "pr": "22", "commit": "2b3c4d5e6f"}),
        ("G28", 21, "S", "handoff", "Review PR 22", {"purpose": "review", "pr": "22", "from-work": "A22", "commit": "2b3c4d5e6f"}),
        ("A29", 26, "S", "mini", "PR 21 passes: no findings", {"work": "S26", "commit": "1a2b3c4d5e", "tests": "42 pass, picker tried by hand"}),
        ("S30", 30, "G", "handoff", "Two previews are cut off at 125% scaling", {"pr": "22", "from-work": "G28"}),
        ("G31", 33, "S", "fyi", "Fixing both; the Christmas one needs a new crop", {"work": "S30"}),
        ("S32", 36, "R", "ask", "Should the help page show pictures of each theme?", {"work": "A23"}),
        ("R33", 38, "all", "fyi", "Lunch until 3 PM", {}),
    ]
    msgs = []
    for mid, minute, to, kind, subject, fields in story:
        if kind == "handoff":
            fields = {"work": mid, **fields}
        msgs.append(SimpleNamespace(
            id=mid, frm=names[mid[0]], to=[names.get(to, to)], kind=kind, first=subject, fields=fields, re=[], closes=[],
            topic="theme-picker" if mid != "R33" else "", t=start + timedelta(minutes=minute)))
    question = SimpleNamespace(id="S32", waiting=["R"])
    flow = flow_graph.Graph(
        msgs, lambda name: letters.get(name, ""), active="ASG", taken={"S": {"A23"}}, open_asks=[question],
        branches={"A": "claude/main", "S": "codex/main", "G": "gemini/main"}, claims=[{"slug": "previews", "ownerLetter": "G"}],
        now=start + timedelta(minutes=40), seen=start + timedelta(minutes=29)).build()
    messages = {m.id: {
        "id": m.id, "frm": m.frm, "letter": m.id[0], "to": m.to, "kind": m.kind, "subject": m.first, "taken": [],
        "when": m.t.strftime("%Y-%m-%dT%H:%M:%SZ"), "purpose": m.fields.get("purpose", ""), "commit": m.fields.get("commit", ""),
        "tests": m.fields.get("tests", ""), "isOpenAsk": m.id == "S32",
        "body": "Each theme needs its own picture, so this adds about 400 KB." if m.id == "S32" else ""} for m in msgs}
    return {**flow, "checking": False, "project": {"id": "", "name": ""}, "messages": messages}


def build_fixture_overview() -> dict:
    """What ``get_overview`` returns for four made-up projects, worked out by the real rules from made-up facts."""
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    import project_overview

    letters = {"Ann": "A", "Ben": "S", "Sam": "G", "Owner": "R"}
    now = datetime(2026, 12, 18, 14, 20, tzinfo=timezone.utc)

    def at(minutes: int) -> str:
        return (now - timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")

    def pull(number: int, title: str, minutes: int, **more) -> dict:
        return {"pr": number, "title": title, "at": at(minutes), "commit": f"{number:040x}",
                "url": f"https://example.com/pull/{number}", **more}

    def facts(head: str, checks: str, **more) -> dict:
        return {"checkedAt": at(3), "problem": "", "github": True, "head": {"commit": head * 5, "at": at(60), "subject": ""},
                "checks": {"state": checks, "url": ""}, "merged": [], "open": [], "release": None, "checkouts": [], "commits": {}, **more}

    waiting = {"branch": "codex/main", "draft": False, "conflict": False, "checks": {"state": "pass", "url": ""}, "review": "approved"}
    release = {"version": "2.4.0", "tag": "v2.4.0", "at": at(300), "commit": "3c4d5e6f" * 5, "url": "https://example.com/releases/v2.4.0"}
    projects = [  # project, facts, where it runs, what the owner wrote, what this computer runs
        ({"id": "sample1", "name": "SampleApp"}, facts("1a2b3c4d", "pass", open=[pull(21, "Add a theme picker", 25, **waiting)], release=release),
         [], {"goal": {"text": "Let people pick a theme", "at": at(400)}}, {"where": "This computer", "version": "2.4.0", "source": "app"}),
        ({"id": "sample2", "name": "SampleSim"},
         facts("2b3c4d5e", "none", merged=[pull(8, "Record every run", 45), pull(7, "Add a control page", 90)],
               commits={"88d0000": {"state": "behind", "pulls": [7, 8], "count": 5}}),
         [{"where": "Test VM", "commit": "88d0000", "version": "", "at": at(200), "by": "A", "id": "A7"}],
         {"goal": {"text": "Record a full practice run", "at": at(900)}, "note": {"text": "Update the test VM, then record run 3", "at": at(40)}}, None),
        ({"id": "sample3", "name": "SampleGame"}, facts("4d5e6f7a", "fail", merged=[pull(375, "Add card search", 1500)]),
         [{"where": "Tablet", "commit": "4d5e6f7", "version": "", "at": at(1450), "by": "S", "id": "S9"}], None, None),
        ({"id": "sample4", "name": "SampleBoard"}, {**facts("5e6f7a8b", "pass", merged=[pull(12, "Draw the score display", 4000)]),
                                                     "problem": "GitHub did not answer. These are the last known facts."}, [], None, None),
    ]
    rows = []
    for project, known, places, saved, app in projects:
        for place in places:
            known["commits"].setdefault(place["commit"], {"state": "current", "pulls": [], "count": 0})
        row = project_overview.row(project, [], [], lambda name: letters.get(name, ""), known, places, saved, [], now, app)
        rows.append({**row, "active": project["id"] == "sample1", "found": True})
    return {"ok": True, "rows": rows, "needs": project_overview.needs(rows), "checking": False, "active": "sample1", "readonly": False}


def build_fixture_snapshot(version: str | None = None) -> dict:
    """Return a deterministic, privacy-safe fixture snapshot for visual QA.

    Uses generic fixture names only (Ann, Ben, Sam, Owner) and exercises
    running/idle/limited agent cards, usage meters, Needs You approvals,
    rich markdown handoffs with dev telemetry, mini handoffs, open asks,
    checklists, claims, and live runs.
    """
    ver = version or _app_version()

    msg_r1 = {
        "id": "R1",
        "frm": "Owner",
        "letter": "R",
        "color": "#22C55E",
        "icon": "★",
        "session": "",
        "to": ["Ben"],
        "topic": "ui-qa",
        "kind": "ask",
        "when": "2026-12-18T14:10:00Z",
        "timeShort": "14:10:00",
        "dateShort": "12-18 14:10",
        "re": [],
        "closes": [],
        "waiting": ["Ben"],
        "subject": "Add visual snapshot harness for all five themes",
        "body": "Render all five themes from a deterministic fixture snapshot so layout and colour regressions are visible before review.",
        "isOpenAsk": True,
        "isRevoked": False,
        "isChatApprove": False,
        "branch": "",
        "commit": "",
        "tests": "",
        "purpose": "",
        "receipts": [
            {"letter": "S", "name": "Ben", "session_kind": "cli", "time": "2026-12-18T14:10:30Z", "how": "show"},
        ],
        "taken": ["Ben"],
        "needsTake": False,
    }

    msg_s1 = {
        "id": "S1",
        "frm": "Ben",
        "letter": "S",
        "color": "#38BDF8",
        "icon": "▲",
        "session": "cli",
        "to": ["Ann", "Sam"],
        "topic": "ui-qa",
        "kind": "handoff",
        "when": "2026-12-18T14:22:00Z",
        "timeShort": "14:22:00",
        "dateShort": "12-18 14:22",
        "re": ["R1"],
        "closes": [],
        "waiting": [],
        "subject": "Review PR #14: five-theme headless snapshot harness",
        "body": (
            "### What changed\n"
            "- Added `tools/ui_snapshots.py` with zero external dependencies\n"
            "- Captures **mardi_gras**, **christmas**, **obsidian**, **light**, and **xp**\n\n"
            "```python\n"
            "python tools/ui_snapshots.py --out dist/ui-snapshots\n"
            "```"
        ),
        "isOpenAsk": False,
        "isRevoked": False,
        "isChatApprove": False,
        "branch": "codex/main",
        "commit": "a1b2c3d4e5f6",
        "tests": "311 unittest ok",
        "purpose": "review",
        "receipts": [
            {"letter": "A", "name": "Ann", "session_kind": "cli", "time": "2026-12-18T14:24:00Z", "how": "show"},
        ],
        "taken": ["Ann"],
        "needsTake": False,
    }

    msg_a1 = {
        "id": "A1",
        "frm": "Ann",
        "letter": "A",
        "color": "#F59E0B",
        "icon": "◆",
        "session": "cli",
        "to": ["Ben", "Sam"],
        "topic": "ui-qa",
        "kind": "mini",
        "when": "2026-12-18T14:26:00Z",
        "timeShort": "14:26:00",
        "dateShort": "12-18 14:26",
        "re": ["S1"],
        "closes": [],
        "waiting": [],
        "subject": "Looks good: verified all 5 PNG renders and clean fixture data.",
        "body": "Checked contrast and layout at 1600x960 across all five themes.",
        "isOpenAsk": False,
        "isRevoked": False,
        "isChatApprove": False,
        "branch": "claude/main",
        "commit": "a1b2c3d4e5f6",
        "tests": "5 theme PNGs inspected",
        "purpose": "",
        "receipts": [],
        "taken": [],
        "needsTake": False,
    }

    msg_a2 = {
        "id": "A2",
        "frm": "Ann",
        "letter": "A",
        "color": "#F59E0B",
        "icon": "◆",
        "session": "cli",
        "to": ["Owner"],
        "topic": "release",
        "kind": "ask",
        "when": "2026-12-18T14:28:00Z",
        "timeShort": "14:28:00",
        "dateShort": "12-18 14:28",
        "re": [],
        "closes": [],
        "waiting": ["Owner"],
        "subject": "Approve merge of PR #14 (five-theme snapshot harness)?",
        "body": "CI is green and all 5 theme screenshots are attached to S1.",
        "isOpenAsk": True,
        "isRevoked": False,
        "isChatApprove": False,
        "branch": "",
        "commit": "",
        "tests": "",
        "purpose": "",
        "receipts": [],
        "taken": [],
        "needsTake": False,
    }

    msg_g1 = {
        "id": "G1",
        "frm": "Sam",
        "letter": "G",
        "color": "#A78BFA",
        "icon": "●",
        "session": "cli",
        "to": ["all"],
        "topic": "tokens",
        "kind": "fyi",
        "when": "2026-12-18T14:30:00Z",
        "timeShort": "14:30:00",
        "dateShort": "12-18 14:30",
        "re": [],
        "closes": [],
        "waiting": [],
        "subject": "Token contrast audit completed for dark and light content surfaces",
        "body": "Flagged muted text and light status pairs that need tightening before Phase 2.",
        "isOpenAsk": False,
        "isRevoked": False,
        "isChatApprove": False,
        "branch": "",
        "commit": "",
        "tests": "",
        "purpose": "",
        "receipts": [],
        "taken": [],
        "needsTake": False,
    }

    msg_r2 = {
        "id": "R2",
        "frm": "Owner",
        "letter": "R",
        "color": "#22C55E",
        "icon": "★",
        "session": "",
        "to": ["all"],
        "topic": "sync",
        "kind": "fyi",
        "when": "2026-12-18T14:25:00Z",
        "timeShort": "14:25:00",
        "dateShort": "12-18 14:25",
        "re": ["R1"],
        "closes": [],
        "waiting": [],
        "subject": "Started Sync All Repos; clean checkouts may move",
        "body": "",
        "isOpenAsk": False,
        "isRevoked": False,
        "isChatApprove": False,
        "branch": "",
        "commit": "",
        "tests": "",
        "purpose": "",
        "receipts": [],
        "taken": [],
        "needsTake": False,
    }

    msg_r6 = {
        "id": "R6",
        "frm": "Owner",
        "letter": "R",
        "color": "#22C55E",
        "icon": "★",
        "session": "",
        "to": ["all"],
        "topic": "overlap",
        "kind": "ask",
        "when": "2026-12-18T14:29:00Z",
        "timeShort": "14:29:00",
        "dateShort": "12-18 14:29",
        "re": [],
        "closes": [],
        "waiting": ["Ann", "Ben", "Sam"],
        "waitingLetters": ["A", "S", "G"],
        "subject": "Audit onboarding diagnostics for clean installs",
        "body": "Broadcast ask without a single named owner yet.",
        "isOpenAsk": True,
        "isRevoked": False,
        "isChatApprove": False,
        "branch": "",
        "commit": "",
        "tests": "",
        "purpose": "",
        "receipts": [],
        "taken": [],
        "needsTake": False,
    }

    messages = [msg_r1, msg_s1, msg_r2, msg_a1, msg_a2, msg_r6, msg_g1]
    threads = [
        {
            "id": "R1",
            "root": msg_r1,
            "messages": [msg_r1, msg_s1, msg_r2, msg_a1],
            "reply_count": 3,
            "open_count": 1,
            "unread_count": 0,
            "latest_when": msg_a1["when"],
        },
        {
            "id": "A2",
            "root": msg_a2,
            "messages": [msg_a2],
            "reply_count": 0,
            "open_count": 1,
            "unread_count": 1,
            "latest_when": msg_a2["when"],
        },
        {
            "id": "R6",
            "root": msg_r6,
            "messages": [msg_r6],
            "reply_count": 0,
            "open_count": 1,
            "unread_count": 0,
            "latest_when": msg_r6["when"],
        },
        {
            "id": "G1",
            "root": msg_g1,
            "messages": [msg_g1],
            "reply_count": 0,
            "open_count": 0,
            "unread_count": 0,
            "latest_when": msg_g1["when"],
        },
    ]

    return {
        "busDir": "/sample/latchcrew",
        "readonly": False,
        "version": ver,
        "updater": {
            "phase": "idle",
            "currentVersion": ver,
            "latestVersion": ver,
            "updateAvailable": False,
            "verified": False,
            "progress": {"percent": None},
            "release": None,
        },
        "dispatcher": {"running": True, "paused": False, "warn": ""},
        "shownAgents": ["A", "S", "G"],
        "parties": {
            "A": {"icon": "◆", "color": "#F59E0B", "name": "Ann"},
            "S": {"icon": "▲", "color": "#38BDF8", "name": "Ben"},
            "G": {"icon": "●", "color": "#A78BFA", "name": "Sam"},
            "R": {"icon": "★", "color": "#22C55E", "name": "Owner"},
        },
        "usageMeta": {
            "refreshing": False,
            "auto": True,
            "supportedProviders": ["claude", "codex", "antigravity"],
        },
        "agents": [
            {
                "letter": "A",
                "name": "Ann",
                "role": "Claude",
                "icon": "◆",
                "color": "#F59E0B",
                "running": False,
                "state": "idle",
                "stateLabel": "IDLE",
                "session": "cli",
                "finishedAt": "2026-12-18T14:28:10Z",
                "status": "Reviewed PR #14 across 5 themes",
                "alert": "",
                "alertKind": "",
                "minsAgo": 2,
                "branchStatus": {
                    "branch": "claude/main",
                    "ahead": 0,
                    "behind": 0,
                    "result": "LEVEL",
                    "checkedAt": "2026-12-18T14:25:00Z",
                },
                "usage": {
                    "status": "ok",
                    "primary": {"id": "5h", "name": "5h", "label": "5h", "remainingPct": 78, "usedPct": 22},
                    "buckets": [
                        {"id": "5h", "name": "5h", "label": "5h", "remainingPct": 78, "usedPct": 22},
                        {"id": "7d", "name": "7d", "label": "7d", "remainingPct": 86, "usedPct": 14},
                    ],
                    "runCap": {"used": 2, "limit": 12, "timeoutMinutes": 30, "reached": False},
                    "cooldown": {"active": False, "kind": "", "until": "", "untilLocal": "", "reason": ""},
                },
            },
            {
                "letter": "S",
                "name": "Ben",
                "role": "Codex",
                "icon": "▲",
                "color": "#38BDF8",
                "running": True,
                "state": "running",
                "stateLabel": "RUNNING",
                "session": "cli",
                "finishedAt": "",
                "status": "Running visual QA snapshot suite",
                "alert": "",
                "alertKind": "",
                "minsAgo": 0,
                "branchStatus": {
                    "branch": "codex/main",
                    "ahead": 2,
                    "behind": 0,
                    "result": "AHEAD",
                    "checkedAt": "2026-12-18T14:29:00Z",
                },
                "usage": {
                    "status": "ok",
                    "primary": {"id": "5h", "name": "5h", "label": "5h", "remainingPct": 34, "usedPct": 66},
                    "buckets": [
                        {"id": "5h", "name": "5h", "label": "5h", "remainingPct": 34, "usedPct": 66},
                        {"id": "7d", "name": "7d", "label": "7d", "remainingPct": 62, "usedPct": 38},
                    ],
                    "runCap": {"used": 5, "limit": 12, "timeoutMinutes": 30, "reached": False},
                    "cooldown": {"active": False, "kind": "", "until": "", "untilLocal": "", "reason": ""},
                },
            },
            {
                "letter": "G",
                "name": "Sam",
                "role": "Antigravity",
                "icon": "●",
                "color": "#A78BFA",
                "running": False,
                "state": "paused",
                "stateLabel": "LIMITED",
                "session": "cli",
                "finishedAt": "2026-12-18T14:30:05Z",
                "status": "Token contrast audit complete",
                "alert": "Limited until 10:30 PM",
                "alertKind": "limit",
                "minsAgo": 4,
                "branchStatus": {
                    "branch": "gemini/main",
                    "ahead": 1,
                    "behind": 2,
                    "result": "AHEAD",
                    "checkedAt": "2026-12-18T14:26:00Z",
                },
                "usage": {
                    "status": "ok",
                    "primary": {"id": "5h", "name": "5h", "label": "5h", "remainingPct": 0, "usedPct": 100},
                    "buckets": [
                        {"id": "5h", "name": "5h", "label": "5h", "remainingPct": 0, "usedPct": 100},
                    ],
                    "runCap": {"used": 12, "limit": 12, "timeoutMinutes": 30, "reached": True},
                    "cooldown": {
                        "active": True,
                        "kind": "limit",
                        "until": "2026-12-18T22:30:00Z",
                        "untilLocal": "10:30 PM",
                        "reason": "5h quota window reached",
                    },
                },
            },
        ],
        "needs": [
            {
                "key": "msg:A2",
                "severity": "warn",
                "badge": "APPROVAL",
                "id": "A2",
                "frm": "Ann",
                "icon": "◆",
                "color": "#F59E0B",
                "text": "Approve merge of PR #14 (five-theme snapshot harness)?",
                "hint": "Reply @ann or /approve @ann merge 14",
            },
            {
                "key": "agent:G",
                "severity": "warn",
                "badge": "PAUSED",
                "id": "G",
                "frm": "Sam",
                "icon": "●",
                "color": "#A78BFA",
                "text": "Sam: Limited until 10:30 PM",
                "hint": "/resume sam",
            },
        ],
        "openAsks": [
            {
                "key": "msg:R1",
                "id": "R1",
                "frm": "Owner",
                "icon": "★",
                "color": "#22C55E",
                "waiting": ["Ben"],
                "text": "Add visual snapshot harness for all five themes",
                "when": "2026-12-18T14:10:00Z",
            },
        ],
        "checklists": [
            {
                "key": "list:v10-phase1",
                "slug": "v10-phase1",
                "members": [
                    {"name": "Ann", "done": True},
                    {"name": "Ben", "done": True},
                    {"name": "Sam", "done": False},
                ],
            },
        ],
        "claims": [
            {
                "slug": "ui-qa",
                "owner": "Ben",
                "ownerLetter": "S",
                "repo": "SampleApp",
                "paths": ["tools/ui_snapshots.py", "tests/test_ui_snapshots.py"],
                "since": "2026-12-18T14:12:00Z",
            },
            {
                "slug": "tokens-audit",
                "owner": "Sam",
                "ownerLetter": "G",
                "repo": "SampleApp",
                "paths": ["ui/style.css"],
                "since": "2026-12-18T14:18:00Z",
            },
        ],
        "activeProjectId": "sample-proj-01",
        "projects": [
            {
                "id": "sample-proj-01",
                "name": "SampleApp",
                "path": "/sample/SampleApp",
                "remote": "https://github.com/example/SampleApp.git",
                "active": True,
                "layout": "worktrees",
                "baseBranch": "main",
                "branches": {
                    "A": "claude/main",
                    "S": "codex/main",
                    "G": "gemini/main",
                },
                "allowedBranches": ["main", "claude/main", "codex/main", "gemini/main"],
            },
        ],
        "tasks": [
            {"n": 1, "name": "Visual QA", "help": "Capture five-theme PNGs", "usage": "/t 1"},
        ],
        "topics": ["overlap", "release", "sync", "tokens", "ui-qa"],
        "messages": messages,
        "threads": threads,
        "workItems": [
            {
                "id": "R1",
                "title": "Add visual snapshot harness for all five themes",
                "owner": "S",
                "originAsk": "R1",
                "stage": "review",
                "state": "waiting_on_you",
                "pr": 14,
                "prReported": "ready",
                "branch": "codex/main",
                "commit": "a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2",
                "project": "sample-proj-01",
                "merged": "unknown",
                "released": "unknown",
                "stageVerification": {
                    "merged": "unknown",
                    "released": "unknown",
                    "checkedAt": "2026-12-18T14:26:00Z",
                    "source": "online",
                    "release": None,
                },
                "evidence": {
                    "tests": {"status": "pass", "commit": "a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2", "messageId": "S1"},
                    "ci": {"status": "pass", "commit": "a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2", "messageId": "S1", "run": "Windows Source #412"},
                    "screenshots": {"status": "pass", "commit": "a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2", "messageId": "A1"},
                    "frozen": {"status": "not-run"},
                    "webview2": {"status": "not-run"},
                    "fresh-pc": {"status": "not-run"},
                },
                "messageIds": ["R1", "S1", "R2", "A1"],
                "openAsks": ["R1"],
                "waitingOn": ["R", "S"],
                "participants": ["R", "S", "A"],
                "reviewPending": ["A"],
                "reviewedBy": [],
                "handoffs": [{"id": "S1", "from": "S", "to": ["A"], "purpose": "review"}],
                "startedAt": "2026-12-18T14:10:00Z",
                "updatedAt": "2026-12-18T14:26:00Z",
            },
            {
                "id": "R3",
                "title": "Refresh Windows PATH in headless dispatcher launches",
                "owner": "S",
                "originAsk": "R3",
                "stage": "working",
                "state": "running",
                "pr": None,
                "prReported": "",
                "branch": "codex/main",
                "commit": "",
                "project": "sample-proj-01",
                "merged": "unknown",
                "released": "unknown",
                "stageVerification": {
                    "merged": "unknown",
                    "released": "unknown",
                    "checkedAt": "",
                    "source": "cache",
                    "release": None,
                },
                "evidence": {
                    "tests": {"status": "unknown"},
                    "ci": {"status": "unknown"},
                    "screenshots": {"status": "unknown"},
                    "frozen": {"status": "unknown"},
                    "webview2": {"status": "unknown"},
                    "fresh-pc": {"status": "unknown"},
                },
                "messageIds": ["R1"],
                "openAsks": [],
                "startedAt": "2026-12-18T14:15:00Z",
                "updatedAt": "2026-12-18T14:29:00Z",
            },
            {
                "id": "R4",
                "title": "Doctor and Needs You skip removed agents",
                "owner": "A",
                "originAsk": "R4",
                "stage": "merged",
                "state": "active",
                "pr": 12,
                "prReported": "merged",
                "branch": "claude/main",
                "commit": "b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3",
                "project": "sample-proj-01",
                "merged": "verified",
                "released": "not_released",
                "stageVerification": {
                    "merged": "verified",
                    "released": "not_released",
                    "checkedAt": "2026-12-18T14:20:00Z",
                    "source": "online",
                    "release": None,
                },
                "evidence": {
                    "tests": {"status": "pass", "commit": "b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3", "messageId": "A1"},
                    "ci": {"status": "pass", "commit": "b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3", "messageId": "A1", "run": "Windows Source #408"},
                    "screenshots": {"status": "not-run"},
                    "frozen": {"status": "not-run"},
                    "webview2": {"status": "not-run"},
                    "fresh-pc": {"status": "not-run"},
                },
                "messageIds": ["A2"],
                "openAsks": [],
                "startedAt": "2026-12-18T12:10:00Z",
                "updatedAt": "2026-12-18T13:45:00Z",
            },
            {
                "id": "R5",
                "title": "Copilot usage counter on agent cards",
                "owner": "A",
                "originAsk": "R5",
                "stage": "released",
                "state": "active",
                "pr": 11,
                "prReported": "merged",
                "branch": "claude/main",
                "commit": "c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4",
                "project": "sample-proj-01",
                "merged": "verified",
                "released": "verified",
                "stageVerification": {
                    "merged": "verified",
                    "released": "verified",
                    "checkedAt": "2026-12-18T14:10:00Z",
                    "source": "online",
                    "release": {"version": ver, "tag": f"v{ver}", "publishedAt": "2026-12-18T13:00:00Z"},
                },
                "evidence": {
                    "tests": {"status": "pass", "commit": "c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4", "messageId": "A1"},
                    "ci": {"status": "pass", "commit": "c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4", "messageId": "A1", "run": "Release #90"},
                    "screenshots": {"status": "pass", "commit": "c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4", "messageId": "A1"},
                    "frozen": {"status": "pass", "commit": "c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4", "installerSha256": "0" * 64},
                    "webview2": {"status": "not-run"},
                    "fresh-pc": {"status": "not-run"},
                },
                "messageIds": ["A1"],
                "openAsks": [],
                "startedAt": "2026-12-18T10:00:00Z",
                "updatedAt": "2026-12-18T13:00:00Z",
            },
            {
                "id": "G1",
                "title": "Token contrast audit for dark and light content surfaces",
                "owner": "G",
                "originAsk": "G1",
                "stage": "working",
                "state": "blocked",
                "pr": None,
                "prReported": "",
                "branch": "gemini/main",
                "commit": "",
                "project": "sample-proj-01",
                "merged": "unknown",
                "released": "unknown",
                "stageVerification": {
                    "merged": "unknown",
                    "released": "unknown",
                    "checkedAt": "",
                    "source": "cache",
                    "release": None,
                },
                "evidence": {
                    "tests": {"status": "unknown"},
                    "ci": {"status": "unknown"},
                    "screenshots": {"status": "unknown"},
                    "frozen": {"status": "unknown"},
                    "webview2": {"status": "unknown"},
                    "fresh-pc": {"status": "unknown"},
                },
                "messageIds": ["G1"],
                "openAsks": [],
                "startedAt": "2026-12-18T14:05:00Z",
                "updatedAt": "2026-12-18T14:30:00Z",
            },
            {
                "id": "R6",
                "title": "Audit onboarding diagnostics for clean installs",
                "owner": "",
                "originAsk": "R6",
                "stage": "asked",
                "state": "waiting",
                "pr": None,
                "prReported": "",
                "branch": "",
                "commit": "",
                "project": "sample-proj-01",
                "merged": "unknown",
                "released": "unknown",
                "stageVerification": {
                    "merged": "unknown",
                    "released": "unknown",
                    "checkedAt": "",
                    "source": "cache",
                    "release": None,
                },
                "evidence": {
                    "tests": {"status": "unknown"},
                    "ci": {"status": "unknown"},
                    "screenshots": {"status": "unknown"},
                    "frozen": {"status": "unknown"},
                    "webview2": {"status": "unknown"},
                    "fresh-pc": {"status": "unknown"},
                },
                "messageIds": ["R6"],
                "openAsks": ["R6"],
                "startedAt": "2026-12-18T14:29:00Z",
                "updatedAt": "2026-12-18T14:29:00Z",
            },
            {
                "id": "R0",
                "title": "Initial v10 content tokens and contrast matrix",
                "owner": "G",
                "originAsk": "R0",
                "stage": "released",
                "state": "active",
                "pr": 9,
                "prReported": "merged",
                "branch": "gemini/main",
                "commit": "d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5",
                "project": "sample-proj-01",
                "merged": "verified",
                "released": "verified",
                "stageVerification": {
                    "merged": "verified",
                    "released": "verified",
                    "checkedAt": "2026-12-16T10:00:00Z",
                    "source": "cache",
                    "release": {"version": "9.3.0", "tag": "v9.3.0", "publishedAt": "2026-12-15T10:00:00Z"},
                },
                "evidence": {
                    "tests": {"status": "pass", "commit": "d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5", "messageId": "A1"},
                    "ci": {"status": "pass", "commit": "d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5", "messageId": "A1", "run": "Release #82"},
                    "screenshots": {"status": "pass", "commit": "d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5", "messageId": "A1"},
                    "frozen": {"status": "pass", "commit": "d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5", "installerSha256": "1" * 64},
                    "webview2": {"status": "not-run"},
                    "fresh-pc": {"status": "not-run"},
                },
                "messageIds": ["A1"],
                "openAsks": [],
                "startedAt": "2026-12-15T08:00:00Z",
                "updatedAt": "2026-12-15T10:00:00Z",
            },
        ],
        "totalMessages": len(messages),
        "flow": build_fixture_flow(),
        "overview": build_fixture_overview(),
        "runs": {
            "A": [
                {"kind": "banner", "text": "===== 2026-12-18T14:24:00Z started ====="},
                {"kind": "tool", "text": "read_file: dist/ui-snapshots/mardi_gras.png"},
                {"kind": "result", "text": "PNG 1600x960 verified"},
                {"kind": "text", "text": "All 5 themes render cleanly with no clipped labels."},
                {"kind": "finished", "text": "finished: ok 3 turns"},
            ],
            "S": [
                {"kind": "banner", "text": "===== 2026-12-18T14:29:00Z started ====="},
                {"kind": "tool", "text": "run_command: python -m unittest discover -s tests"},
                {"kind": "result", "text": "Ran 311 tests in 8.4s — OK"},
                {"kind": "text", "text": "Preparing review handoff with 5 theme screenshots."},
            ],
            "G": [],
        },
        "doctor": {"running": False, "ran": True, "lines": ["OK bus layout valid", "OK 3 active agents"]},
    }


def parse_viewport(spec: str) -> tuple[int, int]:
    """Parse ``WIDTHxHEIGHT`` viewport strings into positive integers."""
    m = re.fullmatch(r"\s*(\d+)\s*[xX]\s*(\d+)\s*", spec or "")
    if not m:
        raise ValueError(f"Invalid viewport {spec!r}; expected WIDTHxHEIGHT (e.g. 1600x960)")
    w, h = int(m.group(1)), int(m.group(2))
    if w < 320 or h < 240 or w > 7680 or h > 4320:
        raise ValueError(f"Viewport {w}x{h} out of supported range (320x240 .. 7680x4320)")
    return w, h


def resolve_themes(spec: str | Iterable[str]) -> list[str]:
    """Resolve ``all`` or a comma-separated list of theme IDs."""
    if isinstance(spec, str):
        raw = [part.strip() for part in spec.split(",") if part.strip()]
    else:
        raw = [str(part).strip() for part in spec if str(part).strip()]
    if not raw or raw == ["all"]:
        return list(THEMES)
    out: list[str] = []
    for item in raw:
        if item == "all":
            for t in THEMES:
                if t not in out:
                    out.append(t)
            continue
        if item not in THEMES:
            raise ValueError(f"Unknown theme {item!r}; valid themes: {', '.join(THEMES)}")
        if item not in out:
            out.append(item)
    return out


def validate_snapshot(snapshot: object) -> dict:
    """Validate that a snapshot fixture has the structure required by ``ui/app.js``."""
    if not isinstance(snapshot, dict):
        raise ValueError(
            f"Invalid snapshot fixture: expected a JSON object, got {type(snapshot).__name__}"
        )

    required_types: dict[str, type] = {
        "busDir": str,
        "dispatcher": dict,
        "agents": list,
        "needs": list,
        "openAsks": list,
        "checklists": list,
        "claims": list,
        "tasks": list,
        "topics": list,
        "messages": list,
        "runs": dict,
    }

    missing = [key for key in (*required_types, "totalMessages") if key not in snapshot]
    if missing:
        raise ValueError(
            f"Invalid snapshot fixture: missing required keys: {', '.join(sorted(missing))}"
        )

    bad_fields: list[str] = []
    for key, expected in required_types.items():
        if not isinstance(snapshot[key], expected):
            bad_fields.append(f"{key} (expected {expected.__name__})")

    total_messages = snapshot["totalMessages"]
    if isinstance(total_messages, bool) or not isinstance(total_messages, int) or total_messages < 0:
        bad_fields.append("totalMessages (expected non-negative int)")

    optional_types: dict[str, type] = {
        "readonly": bool,
        "threads": list,
        "parties": dict,
        "shownAgents": list,
        "updater": dict,
        "doctor": dict,
    }
    for key, expected in optional_types.items():
        if key in snapshot and snapshot[key] is not None and not isinstance(snapshot[key], expected):
            bad_fields.append(f"{key} (expected {expected.__name__})")

    if bad_fields:
        raise ValueError(
            f"Invalid snapshot fixture: invalid field types: {', '.join(bad_fields)}"
        )

    for key in ("agents", "needs", "messages", "tasks"):
        if any(not isinstance(item, dict) for item in snapshot[key]):
            raise ValueError(f"Invalid snapshot fixture: all items in {key!r} must be objects")

    if any(not isinstance(t, str) for t in snapshot["topics"]):
        raise ValueError("Invalid snapshot fixture: all items in 'topics' must be strings")

    for idx, ask in enumerate(snapshot["openAsks"]):
        if not isinstance(ask, dict) or not isinstance(ask.get("waiting"), list):
            raise ValueError(
                f"Invalid snapshot fixture: openAsks[{idx}] must be an object with a 'waiting' list"
            )

    for idx, chk in enumerate(snapshot["checklists"]):
        if not isinstance(chk, dict) or not isinstance(chk.get("members"), list):
            raise ValueError(
                f"Invalid snapshot fixture: checklists[{idx}] must be an object with a 'members' list"
            )

    for idx, claim in enumerate(snapshot["claims"]):
        if not isinstance(claim, dict) or not isinstance(claim.get("paths"), list):
            raise ValueError(
                f"Invalid snapshot fixture: claims[{idx}] must be an object with a 'paths' list"
            )

    for run_key, lines in snapshot["runs"].items():
        if not isinstance(lines, list) or any(not isinstance(line, dict) for line in lines):
            raise ValueError(
                f"Invalid snapshot fixture: runs[{run_key!r}] must be a list of objects"
            )

    threads = snapshot.get("threads")
    if threads is not None:
        for idx, thread in enumerate(threads):
            if not isinstance(thread, dict) or not isinstance(thread.get("root"), dict):
                raise ValueError(
                    f"Invalid snapshot fixture: threads[{idx}] must be an object with a 'root' object"
                )
            if "messages" in thread and not isinstance(thread["messages"], list):
                raise ValueError(
                    f"Invalid snapshot fixture: threads[{idx}].messages must be a list"
                )

    return snapshot


def load_fixture(path: Path) -> dict:
    """Read, parse, and validate a JSON snapshot fixture file."""
    fixture_path = Path(path).expanduser()
    if not fixture_path.is_file():
        raise FileNotFoundError(f"Fixture file not found: {fixture_path}")
    try:
        raw = json.loads(fixture_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid JSON in fixture {fixture_path}: {exc}") from exc
    return validate_snapshot(raw)


def _safe_json_for_script(obj: object) -> str:
    """Serialize JSON safely for embedding inside an HTML ``<script>`` tag."""
    raw = json.dumps(obj, ensure_ascii=True, separators=(",", ":"))
    return raw.replace("</", "<\\/").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")


def inject_static_snapshot(
    html: str,
    snapshot: dict,
    theme: str,
    project_name: str = "SampleApp",
    status_url: str | None = None,
) -> str:
    """Inject ``__STATIC_THEME__`` and ``__STATIC_SNAPSHOT__`` into ``ui/index.html``."""
    if theme not in THEMES:
        raise ValueError(f"Unknown theme {theme!r}; valid themes: {', '.join(THEMES)}")
    theme_json = _safe_json_for_script(theme)
    snap_json = _safe_json_for_script(snapshot)
    proj_json = _safe_json_for_script(project_name)
    bootstrap = (
        "<script>\n"
        "(function(){\n"
        "  try { localStorage.clear(); } catch (_) {}\n"
        f"  window.__STATIC_THEME__ = {theme_json};\n"
        f"  window.__STATIC_SNAPSHOT__ = {snap_json};\n"
        "  window.__SNAPSHOT_ERRORS__ = [];\n"
        "  window.addEventListener('error', function(ev){\n"
        "    var target = ev && ev.target;\n"
        "    if (target && target !== window && target.tagName) {\n"
        "      var tag = String(target.tagName).toLowerCase();\n"
        "      var url = (target.getAttribute ? (target.getAttribute('href') || target.getAttribute('src') || '') : '') || target.href || target.src || '';\n"
        "      window.__SNAPSHOT_ERRORS__.push('Failed to load <' + tag + '> resource' + (url ? ' (' + url + ')' : ''));\n"
        "      return;\n"
        "    }\n"
        "    var msg = (ev && (ev.message || (ev.error && ev.error.message))) || 'Script error';\n"
        "    window.__SNAPSHOT_ERRORS__.push(String(msg));\n"
        "  }, true);\n"
        "  window.addEventListener('unhandledrejection', function(ev){\n"
        "    var r = ev && ev.reason;\n"
        "    var msg = (r && (r.message || String(r))) || 'Unhandled promise rejection';\n"
        "    window.__SNAPSHOT_ERRORS__.push(String(msg));\n"
        "  });\n"
        "  window.addEventListener('DOMContentLoaded', function(){\n"
        "    var el = document.getElementById('project-chip-name');\n"
        f"    if (el) el.textContent = {proj_json};\n"
        "  });\n"
        "})();\n"
        "</script>\n"
    )
    anchor = '<script src="turnhub-ambient.js"></script>'
    if anchor in html:
        rendered = html.replace(anchor, bootstrap + "  " + anchor, 1)
    elif "</body>" in html:
        rendered = html.replace("</body>", bootstrap + "</body>", 1)
    else:
        rendered = html + bootstrap

    if status_url:
        status_json = _safe_json_for_script(status_url)
        probe = (
            "<script>\n"
            "(function(){\n"
            "  var reported = false;\n"
            "  function checkAndReport(){\n"
            "    if (reported) return;\n"
            "    reported = true;\n"
            "    var errs = Array.isArray(window.__SNAPSHOT_ERRORS__) ? window.__SNAPSHOT_ERRORS__.slice() : [];\n"
            "    var expectedTheme = window.__STATIC_THEME__ || '';\n"
            "    var actualTheme = (document.documentElement && document.documentElement.dataset && document.documentElement.dataset.theme) || '';\n"
            "    if (actualTheme !== expectedTheme) {\n"
            "      errs.push('Theme not applied (expected ' + expectedTheme + ', got ' + (actualTheme || 'none') + ')');\n"
            "    }\n"
            "    var styleLinks = document.querySelectorAll ? document.querySelectorAll('link[rel~=\"stylesheet\"]') : [];\n"
            "    var hasMainSheet = false;\n"
            "    var mainSheetLoaded = false;\n"
            "    for (var i = 0; i < styleLinks.length; i++) {\n"
            "      var link = styleLinks[i];\n"
            "      var href = (link.getAttribute ? link.getAttribute('href') : '') || link.href || '';\n"
            "      var isMain = /(?:^|\\/)style\\.css(?:[?#]|$)/i.test(String(href));\n"
            "      if (isMain) hasMainSheet = true;\n"
            "      var sheet = link.sheet;\n"
            "      var ruleCount = 0;\n"
            "      if (sheet) {\n"
            "        try {\n"
            "          ruleCount = sheet.cssRules ? sheet.cssRules.length : 0;\n"
            "        } catch (_) {\n"
            "          ruleCount = 1;\n"
            "        }\n"
            "      }\n"
            "      if (!sheet || ruleCount === 0) {\n"
            "        errs.push('Stylesheet failed to load (' + (href || 'unknown') + ')');\n"
            "      } else if (isMain) {\n"
            "        mainSheetLoaded = true;\n"
            "      }\n"
            "    }\n"
            "    if (!hasMainSheet) {\n"
            "      errs.push('Main stylesheet link (style.css) is missing');\n"
            "    }\n"
            "    if (typeof window.getComputedStyle === 'function') {\n"
            "      var rootStyle = window.getComputedStyle(document.documentElement);\n"
            "      var canvasVar = rootStyle ? String(rootStyle.getPropertyValue('--canvas') || '').trim() : '';\n"
            "      if (!canvasVar) {\n"
            "        errs.push('Main stylesheet styles not applied (missing --canvas token)');\n"
            "      }\n"
            "      var shellEl = document.querySelector ? document.querySelector('.app-shell') : null;\n"
            "      if (shellEl) {\n"
            "        var shellStyle = window.getComputedStyle(shellEl);\n"
            "        var shellDisplay = shellStyle ? String(shellStyle.display || '').trim() : '';\n"
            "        if (shellDisplay !== 'flex') {\n"
            "          errs.push('Main stylesheet layout not applied (.app-shell display is ' + (shellDisplay || 'none') + ')');\n"
            "        }\n"
            "      }\n"
            "      var ambientEl = document.getElementById('turnhub-ambient-canvas');\n"
            "      if (ambientEl) {\n"
            "        var ambientStyle = window.getComputedStyle(ambientEl);\n"
            "        var ambientPos = ambientStyle ? String(ambientStyle.position || '').trim() : '';\n"
            "        if (ambientPos !== 'fixed') {\n"
            "          errs.push('Main stylesheet layout not applied (#turnhub-ambient-canvas position is ' + (ambientPos || 'none') + ')');\n"
            "        }\n"
            "      }\n"
            "    }\n"
            "    var feedCountEl = document.getElementById('feed-count');\n"
            "    var feedCountText = feedCountEl ? String(feedCountEl.textContent || '').trim() : '';\n"
            "    if (!feedCountEl || !feedCountText || /loading messages/i.test(feedCountText)) {\n"
            "      errs.push('Feed did not finish rendering (' + (feedCountText || 'missing #feed-count') + ')');\n"
            "    }\n"
            "    var busPathEl = document.getElementById('bus-path');\n"
            "    var busPathText = busPathEl ? String(busPathEl.textContent || '').trim() : '';\n"
            "    if (!busPathEl || /connecting to live crew bus/i.test(busPathText)) {\n"
            "      errs.push('Topbar did not render snapshot busDir');\n"
            "    }\n"
            "    var dispEl = document.getElementById('disp-label');\n"
            "    var dispText = dispEl ? String(dispEl.textContent || '').trim() : '';\n"
            "    if (!dispEl || dispText === 'Dispatcher \\u2026' || dispText === 'Dispatcher ...') {\n"
            "      errs.push('Dispatcher status did not render');\n"
            "    }\n"
            "    var snap = window.__STATIC_SNAPSHOT__ || {};\n"
            "    var agentGrid = document.getElementById('agent-grid');\n"
            "    if (Array.isArray(snap.agents) && snap.agents.length > 0) {\n"
            "      if (!agentGrid || agentGrid.children.length === 0) {\n"
            "        errs.push('Agents panel is empty despite fixture agents');\n"
            "      }\n"
            "    }\n"
            "    var feedEl = document.getElementById('message-feed');\n"
            "    if (Array.isArray(snap.messages) && snap.messages.length > 0) {\n"
            "      if (!feedEl || feedEl.children.length === 0) {\n"
            "        errs.push('Message feed is empty despite fixture messages');\n"
            "      }\n"
            "    }\n"
            "    var payload = JSON.stringify({\n"
            "      ok: errs.length === 0,\n"
            "      theme: actualTheme,\n"
            "      mainStylesheetLoaded: mainSheetLoaded,\n"
            "      feedCount: feedCountText,\n"
            "      errors: errs\n"
            "    });\n"
            "    try {\n"
            "      var xhr = new XMLHttpRequest();\n"
            f"      xhr.open('POST', {status_json}, true);\n"
            "      xhr.setRequestHeader('Content-Type', 'application/json');\n"
            "      xhr.send(payload);\n"
            "    } catch (_) {}\n"
            "  }\n"
            "  if (document.readyState === 'complete') {\n"
            "    checkAndReport();\n"
            "  } else {\n"
            "    window.addEventListener('load', checkAndReport);\n"
            "    setTimeout(checkAndReport, 100);\n"
            "  }\n"
            "})();\n"
            "</script>\n"
        )
        if "</body>" in rendered:
            rendered = rendered.replace("</body>", probe + "</body>", 1)
        else:
            rendered = rendered + probe

    return rendered


def _normalize_browser_path(browser: str | Path) -> Path:
    """Expand ``~`` and return an absolute executable path."""
    return Path(os.path.abspath(Path(browser).expanduser()))


def _resolve_output_path(out_path: Path) -> Path:
    """Resolve ``out_path``'s parent directory while keeping the final filename literal."""
    raw_out = Path(out_path).expanduser()
    if not raw_out.name or raw_out.name in (".", ".."):
        raise ValueError(f"Output path must name a file: {out_path}")
    return raw_out.parent.resolve() / raw_out.name


def find_browser(explicit: str | None = None, env: dict[str, str] | None = None) -> Path | None:
    """Locate a headless-capable Chromium binary (Edge, Chrome, or Chromium)."""
    env_map = os.environ if env is None else env
    if explicit is not None:
        text = str(explicit).strip()
        if not text:
            return None
        p = _normalize_browser_path(text)
        return p if p.is_file() else None

    env_browser = env_map.get("LATCHCREW_SNAPSHOT_BROWSER", "").strip()
    if env_browser:
        p = _normalize_browser_path(env_browser)
        if p.is_file():
            return p

    for cmd in ("msedge", "chrome", "google-chrome", "chromium", "chromium-browser"):
        found = shutil.which(cmd)
        if found:
            return _normalize_browser_path(found)

    candidates: list[Path] = []
    if sys.platform == "win32":
        pf = env_map.get("ProgramFiles", r"C:\Program Files")
        pfx86 = env_map.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
        local = env_map.get("LocalAppData", "")
        for base in (pfx86, pf, local):
            if not base:
                continue
            candidates.append(Path(base) / "Microsoft" / "Edge" / "Application" / "msedge.exe")
            candidates.append(Path(base) / "Google" / "Chrome" / "Application" / "chrome.exe")
            candidates.append(Path(base) / "Chromium" / "Application" / "chrome.exe")
    elif sys.platform == "darwin":
        candidates.extend(
            [
                Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
                Path("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
                Path("/Applications/Chromium.app/Contents/MacOS/Chromium"),
            ]
        )
    else:
        candidates.extend(
            [
                Path("/usr/bin/google-chrome"),
                Path("/usr/bin/chromium"),
                Path("/usr/bin/chromium-browser"),
                Path("/usr/bin/microsoft-edge"),
            ]
        )

    for candidate in candidates:
        if candidate.is_file():
            return _normalize_browser_path(candidate)
    return None


def read_png_dimensions(path: Path) -> tuple[int, int]:
    """Validate PNG magic bytes and return ``(width, height)`` from IHDR."""
    data = path.read_bytes()
    if len(data) < 24 or data[:8] != PNG_SIGNATURE:
        raise ValueError(f"{path} is not a valid PNG file")
    if data[12:16] != b"IHDR":
        raise ValueError(f"{path} is missing a PNG IHDR chunk")
    width, height = struct.unpack(">II", data[16:24])
    if width <= 0 or height <= 0:
        raise ValueError(f"{path} has invalid dimensions {width}x{height}")
    return width, height


class _QuietSnapshotHandler(http.server.SimpleHTTPRequestHandler):
    """Serve ``ui/`` and inject static snapshot + theme into ``index.html``."""

    snapshot: dict = {}
    project_name: str = "SampleApp"
    ui_dir: Path = UI_DIR
    status_reports: dict[str, dict] = {}
    status_lock: threading.Lock = threading.Lock()

    def log_message(self, format: str, *args) -> None:  # noqa: A002
        return

    def do_GET(self) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        if parsed.path in ("/", "/index.html"):
            qs = urllib.parse.parse_qs(parsed.query)
            theme = (qs.get("theme") or [THEMES[0]])[0]
            if theme not in THEMES:
                self.send_error(400, f"Unknown theme: {theme}")
                return
            token = (qs.get("token") or [""])[0]
            status_url = f"/__snapshot_status?token={urllib.parse.quote(token)}" if token else None
            index_path = self.ui_dir / "index.html"
            html = index_path.read_text(encoding="utf-8")
            rendered = inject_static_snapshot(
                html,
                self.snapshot,
                theme=theme,
                project_name=self.project_name,
                status_url=status_url,
            )
            payload = rendered.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(payload)
            return
        super().do_GET()

    def do_POST(self) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        if parsed.path != "/__snapshot_status":
            self.send_error(404, "Not found")
            return
        qs = urllib.parse.parse_qs(parsed.query)
        token = (qs.get("token") or [""])[0]
        if not token:
            self.send_error(400, "Missing token")
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        raw_body = self.rfile.read(max(0, length))
        try:
            report = json.loads(raw_body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self.send_error(400, "Invalid JSON report")
            return
        if not isinstance(report, dict):
            self.send_error(400, "Report must be a JSON object")
            return
        with self.status_lock:
            self.status_reports[token] = report
        self.send_response(204)
        self.end_headers()


def _start_snapshot_server(ui_dir: Path, snapshot: dict, project_name: str) -> tuple[http.server.ThreadingHTTPServer, int]:
    reports: dict[str, dict] = {}
    reports_lock = threading.Lock()

    class Handler(_QuietSnapshotHandler):
        pass

    Handler.snapshot = snapshot
    Handler.project_name = project_name
    Handler.ui_dir = ui_dir
    Handler.status_reports = reports
    Handler.status_lock = reports_lock

    bound_handler = functools.partial(Handler, directory=str(ui_dir))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), bound_handler)
    server.snapshot_reports = reports  # type: ignore[attr-defined]
    server.snapshot_reports_lock = reports_lock  # type: ignore[attr-defined]
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, port


def _get_render_report(server: http.server.ThreadingHTTPServer, token: str) -> dict | None:
    lock = getattr(server, "snapshot_reports_lock", None)
    reports = getattr(server, "snapshot_reports", None)
    if lock is None or reports is None:
        return None
    with lock:
        return reports.get(token)


def capture_theme(
    browser: Path,
    url: str,
    out_path: Path,
    viewport: tuple[int, int] = DEFAULT_VIEWPORT,
    scale: float = 1.0,
    wait_ms: int = 1500,
    timeout_s: float = 45.0,
    render_check: Callable[[], dict | None] | None = None,
) -> tuple[int, int]:
    """Run headless Chromium to screenshot ``url`` into ``out_path``."""
    browser_path = _normalize_browser_path(browser)
    if not browser_path.is_file():
        raise FileNotFoundError(
            f"Specified browser path does not exist or is not a file: {browser}"
        )

    resolved_out = _resolve_output_path(out_path)
    resolved_out.parent.mkdir(parents=True, exist_ok=True)
    if resolved_out.is_symlink():
        resolved_out.unlink()
    elif resolved_out.is_dir():
        raise IsADirectoryError(f"Output path is a directory: {resolved_out}")
    elif resolved_out.exists():
        resolved_out.unlink()

    w, h = viewport
    with tempfile.TemporaryDirectory(prefix="latchcrew-snap-") as profile_dir:
        cmd = [
            str(browser_path),
            "--headless=new",
            "--disable-gpu",
            "--hide-scrollbars",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-extensions",
            "--disable-background-networking",
            "--disable-sync",
            f"--force-device-scale-factor={scale:g}",
            f"--window-size={w},{h}",
            f"--virtual-time-budget={int(wait_ms)}",
            f"--user-data-dir={profile_dir}",
            f"--screenshot={resolved_out}",
            url,
        ]
        proc = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=timeout_s,
            check=False,
        )
        if proc.returncode != 0 and not resolved_out.is_file():
            err_tail = (proc.stderr or proc.stdout or "").strip()[-400:]
            raise RuntimeError(f"Browser exited {proc.returncode} while capturing {resolved_out.name}: {err_tail}")

    if not resolved_out.is_file():
        raise RuntimeError(f"Browser did not create screenshot {resolved_out}")

    if render_check is not None:
        report = render_check()
        if report is None:
            resolved_out.unlink(missing_ok=True)
            raise RuntimeError(
                f"UI render-ready check did not report for {resolved_out.name} "
                "(page failed to finish booting)"
            )
        if not report.get("ok"):
            resolved_out.unlink(missing_ok=True)
            errors = report.get("errors") or ["unknown render error"]
            detail = "; ".join(str(err) for err in errors)
            raise RuntimeError(f"UI failed to render cleanly for {resolved_out.name}: {detail}")

    return read_png_dimensions(resolved_out)


def capture_all(
    out_dir: Path = DEFAULT_OUT_DIR,
    themes: Iterable[str] = THEMES,
    viewport: tuple[int, int] = DEFAULT_VIEWPORT,
    browser: Path | None = None,
    snapshot: dict | None = None,
    ui_dir: Path = UI_DIR,
    project_name: str = "SampleApp",
    scale: float = 1.0,
    wait_ms: int = 1500,
) -> list[dict]:
    """Capture screenshots for all requested themes and return metadata rows."""
    resolved_themes = resolve_themes(themes)
    if browser is not None:
        resolved_browser = _normalize_browser_path(browser)
        if not resolved_browser.is_file():
            raise FileNotFoundError(
                f"Specified browser path does not exist or is not a file: {browser}"
            )
    else:
        resolved_browser = find_browser()
        if resolved_browser is None or not resolved_browser.is_file():
            raise FileNotFoundError(
                "No Chromium-based browser found (tried Edge, Chrome, Chromium). "
                "Pass --browser <path> or set LATCHCREW_SNAPSHOT_BROWSER."
            )

    snap = validate_snapshot(snapshot if snapshot is not None else build_fixture_snapshot())
    resolved_out_dir = Path(out_dir).expanduser().resolve()
    resolved_out_dir.mkdir(parents=True, exist_ok=True)
    server, port = _start_snapshot_server(ui_dir, snap, project_name)
    results: list[dict] = []
    try:
        for theme in resolved_themes:
            t0 = time.monotonic()
            out_path = resolved_out_dir / f"{theme}.png"
            token = f"{theme}-{uuid.uuid4().hex[:8]}"
            url = (
                f"http://127.0.0.1:{port}/index.html"
                f"?theme={urllib.parse.quote(theme)}&token={urllib.parse.quote(token)}"
            )
            width, height = capture_theme(
                resolved_browser,
                url=url,
                out_path=out_path,
                viewport=viewport,
                scale=scale,
                wait_ms=wait_ms,
                render_check=lambda tok=token: _get_render_report(server, tok),
            )
            results.append(
                {
                    "theme": theme,
                    "path": out_path,
                    "width": width,
                    "height": height,
                    "bytes": out_path.stat().st_size,
                    "elapsed_s": round(time.monotonic() - t0, 2),
                }
            )
    finally:
        server.shutdown()
        server.server_close()
    return results


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Render LatchCrew UI themes in headless Chromium using a fixture snapshot."
    )
    p.add_argument(
        "--out",
        type=Path,
        default=DEFAULT_OUT_DIR,
        help=f"Directory to write PNGs (default: {DEFAULT_OUT_DIR})",
    )
    p.add_argument(
        "--themes",
        default="all",
        help=f"Comma-separated theme IDs or 'all' (valid: {', '.join(THEMES)})",
    )
    p.add_argument(
        "--viewport",
        default=f"{DEFAULT_VIEWPORT[0]}x{DEFAULT_VIEWPORT[1]}",
        help="Window size WIDTHxHEIGHT (default: 1600x960)",
    )
    p.add_argument(
        "--scale",
        type=float,
        default=1.0,
        help="Device scale factor (default: 1.0)",
    )
    p.add_argument(
        "--wait-ms",
        type=int,
        default=1500,
        help="Virtual time budget in milliseconds before screenshot (default: 1500)",
    )
    p.add_argument(
        "--browser",
        default=None,
        help="Explicit path to Edge, Chrome, or Chromium executable",
    )
    p.add_argument(
        "--fixture",
        type=Path,
        default=None,
        help="Optional path to a JSON file overriding the built-in fixture snapshot",
    )
    p.add_argument(
        "--project-name",
        default="SampleApp",
        help="Fixture project label shown in the top bar (default: SampleApp)",
    )
    p.add_argument(
        "--list-themes",
        action="store_true",
        help="Print supported theme IDs and exit",
    )
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    if args.list_themes:
        for theme in THEMES:
            print(theme)
        return 0

    try:
        viewport = parse_viewport(args.viewport)
        themes = resolve_themes(args.themes)
        if args.scale <= 0 or args.scale > 4:
            raise ValueError(f"Invalid --scale {args.scale}; expected 0 < scale <= 4")
        if args.wait_ms < 0 or args.wait_ms > 30000:
            raise ValueError(f"Invalid --wait-ms {args.wait_ms}; expected 0..30000")
        snapshot = None
        if args.fixture is not None:
            snapshot = load_fixture(args.fixture)
        if args.browser is not None:
            browser = find_browser(args.browser)
            if browser is None:
                raise FileNotFoundError(
                    f"Explicit --browser path does not exist or is not a file: {args.browser!r}"
                )
        else:
            browser = None
        results = capture_all(
            out_dir=args.out,
            themes=themes,
            viewport=viewport,
            browser=browser,
            snapshot=snapshot,
            project_name=args.project_name,
            scale=args.scale,
            wait_ms=args.wait_ms,
        )
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    for row in results:
        kb = row["bytes"] / 1024.0
        print(
            f"{row['theme']:12s}  {row['width']}x{row['height']}  "
            f"{kb:6.1f} KB  ({row['elapsed_s']:.2f}s)  {row['path']}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
