"""Typed evidence carried by a handoff's single-line metadata."""
from __future__ import annotations

import json
import re

KEYS = ("tests", "ci", "screenshots", "frozen", "webview2", "fresh-pc")
STATUSES = ("pass", "fail", "not-run")
INSTALLER_KEYS = ("frozen", "fresh-pc")


def full_commit(value):
    return isinstance(value, str) and bool(re.fullmatch(r"[0-9a-fA-F]{40}", value))


def _digest(value):
    return isinstance(value, str) and bool(re.fullmatch(r"[0-9a-fA-F]{64}", value))


def checks_from_args(values, commit, run, installer):
    checks = {}
    for value in values:
        key, _, status = value.partition("=")
        if key not in KEYS or status not in STATUSES:
            raise ValueError(f"--evidence expects one of {', '.join(KEYS)} with pass, fail or not-run")
        if key in checks:
            raise ValueError(f"--evidence {key} was given twice")
        checks[key] = status
    if not full_commit(commit):
        raise ValueError("--evidence needs --commit with the full tested SHA")
    if "ci" in checks and not (run and run.strip() and len(run) <= 300 and run.splitlines() == [run]):
        raise ValueError("CI evidence needs --evidence-run with the check or run identity")
    if checks.keys() & set(INSTALLER_KEYS) and not _digest(installer):
        raise ValueError("installer evidence needs --installer-sha256 with the installer SHA-256")
    return {"checks": checks, "commit": commit.lower(), "run": run or "", "installer": (installer or "").lower()}


def reports(message):
    fields = message.fields
    if message.kind not in ("handoff", "mini") or not fields.get("evidence"):
        return {}
    try:
        data = json.loads(fields["evidence"])
    except (TypeError, ValueError):
        return {}
    if not isinstance(data, dict) or not isinstance(data.get("checks"), dict):
        return {}
    project, commit = data.get("project"), data.get("commit")
    if (not project or project != fields.get("project") or not full_commit(commit)
            or commit.lower() != fields.get("commit", "").lower()):
        return {}
    result = {}
    for key, status in data["checks"].items():
        if key not in KEYS or status not in STATUSES:
            continue
        report = {"status": status, "project": project, "commit": commit.lower(), "messageId": message.id}
        if key == "ci":
            run = data.get("run")
            if not isinstance(run, str) or not run.strip():
                continue
            report["run"] = run
        if key in INSTALLER_KEYS:
            installer = data.get("installer")
            if not _digest(installer):
                continue
            report["installerSha256"] = installer.lower()
        result[key] = report
    return result


def roll_up(messages, project, commit, installer_sha256=""):
    """Keep the latest matching report for each check and expose stale provenance."""
    latest = {}
    matching = {}
    for message in messages:
        for key, report in reports(message).items():
            if report["project"] != project:
                continue
            latest[key] = report
            same_commit = report["commit"] == commit.lower()
            same_installer = key not in INSTALLER_KEYS or report["installerSha256"] == installer_sha256.lower()
            if same_commit and same_installer:
                matching[key] = report
    result = {}
    for key in KEYS:
        if key in matching:
            result[key] = matching[key]
        elif key in latest:
            report = latest[key]
            status = "unknown" if key in INSTALLER_KEYS and not installer_sha256 and report["commit"] == commit.lower() else "stale"
            result[key] = {**report, "status": status, "reportedStatus": report["status"]}
        else:
            result[key] = {"status": "unknown"}
    return result
