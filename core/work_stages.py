"""Verify Workbench stages in the background against GitHub and Git ancestry."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from functools import cache
import json
import os
from pathlib import Path
import re
import subprocess
import threading
import time

from .work_evidence import full_commit

_GITHUB = re.compile(r"(?:https://(?:[^/@]+@)?github\.com/|git@github\.com:|ssh://git@github\.com/|git://github\.com/)"
                     r"([\w.-]+/[\w.-]+?)(?:\.git)?/?", re.I | re.ASCII)
_VERSION = re.compile(r"v?(\d+\.\d+\.\d+)")


def _repo(remote):
    hit = _GITHUB.fullmatch(remote) if isinstance(remote, str) else None
    return hit[1].lower() if hit else ""


@dataclass(frozen=True)
class Subject:
    path: str
    repo: str
    pr: int | None
    commit: str

    @classmethod
    def from_item(cls, item, project):
        if not project:
            return None
        path, remote = project.get("path"), project.get("remote")
        repo = _repo(remote)
        commit = item["commit"].lower()
        if isinstance(path, str) and path and repo and re.fullmatch(r"[0-9a-f]{7,40}", commit):
            return cls(path, repo, item["pr"], commit)
        return None


def unknown(checked_at=""):
    return {"merged": "unknown", "released": "unknown", "checkedAt": checked_at, "source": "cache", "release": None}


def _expired(previous):
    result = unknown(previous["checkedAt"])
    if previous.get("prHeadSha"):
        result["prHeadSha"] = previous["prHeadSha"]
    return result


def _run(path, program, *args):
    try:
        result = subprocess.run(
            [program, *args], cwd=path, stdin=subprocess.DEVNULL, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=15,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            env=dict(os.environ, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="Never", GH_PROMPT_DISABLED="1",
                     GIT_NO_REPLACE_OBJECTS="1"),
        )
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return -1, ""
    return result.returncode, result.stdout.strip()


def _json(run, path, *args):
    code, text = run(path, "gh", *args)
    if code == 0:
        try:
            return json.loads(text)
        except ValueError:
            pass
    return None


def _remote_refs(text):
    default = ""
    refs = {}
    for line in text.splitlines():
        value, _, name = line.partition("\t")
        if name == "HEAD" and value.startswith("ref: refs/heads/"):
            default = value.removeprefix("ref: refs/heads/")
        elif full_commit(value):
            refs[name] = value
    return default, refs


def _installer_release(release):
    if not isinstance(release, dict) or release.get("draft") is not False or release.get("prerelease") is not False:
        return None
    tag = release.get("tag_name")
    if not isinstance(tag, str) or not (version := _VERSION.fullmatch(tag)):
        return None
    published = release.get("published_at")
    try:
        when = datetime.strptime(published, "%Y-%m-%dT%H:%M:%SZ")
    except (TypeError, ValueError):
        return None
    assets = {
        a["name"] for a in (release.get("assets") or [])
        if isinstance(a, dict) and isinstance(a.get("name"), str) and a.get("state") == "uploaded"
    }
    if any(name.lower().endswith("-setup.exe") and name + ".sha256" in assets for name in assets):
        return when, tag, {"version": version[1], "tag": tag, "publishedAt": published}
    return None


def _resolve_repo(path, repo, subjects, run):
    @cache
    def git(*args):
        return run(path, "git", *args)

    def ancestor(older, newer):
        code, _ = git("merge-base", "--is-ancestor", older, newer)
        return {0: True, 1: False}.get(code)

    if not Path(path).is_absolute() or git("rev-parse", "--is-shallow-repository") != (0, "false"):
        return {}
    code, origin = git("remote", "get-url", "origin")
    if code or _repo(origin) != repo:
        return {}
    code, output = git("ls-remote", "--symref", "origin", "HEAD", "refs/tags/*")
    default, refs = _remote_refs(output)
    head = refs.get("HEAD")
    if code or not default or not head:
        return {}

    @cache
    def pull(number):
        return _json(run, path, "pr", "view", str(number), "--repo", repo,
                     "--json", "state,baseRefName,headRefOid,mergeCommit,commits")

    @cache
    def releases():
        pages = _json(run, path, "api", "--paginate", "--slurp", f"repos/{repo}/releases?per_page=100")
        if isinstance(pages, list) and all(isinstance(page, list) for page in pages):
            return sorted((info for page in pages for release in page if (info := _installer_release(release))),
                          key=lambda info: info[:2])
        return []

    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    results = {}
    for subject in subjects:
        commit = subject.commit
        if not full_commit(commit):
            code, commit = git("rev-parse", "--verify", f"{commit}^{{commit}}")
            if code or not full_commit(commit):
                continue
        integration = commit
        result = {**unknown(stamp), "source": "online", "commit": commit}
        if subject.pr is not None:
            pr = pull(subject.pr)
            if not isinstance(pr, dict):
                continue
            results[subject] = result
            if full_commit(pr.get("headRefOid")):
                result["prHeadSha"] = pr["headRefOid"]
            if pr.get("state") != "MERGED" or pr.get("baseRefName") != default:
                continue
            commits = pr.get("commits")
            if not isinstance(commits, list) or not any(isinstance(c, dict) and c.get("oid") == commit for c in commits):
                continue
            merge = pr.get("mergeCommit")
            integration = merge.get("oid") if isinstance(merge, dict) else None
        results[subject] = result
        if not full_commit(integration) or ancestor(integration, head) is not True:
            continue
        result.update(merged="verified", integrationSha=integration)
        for _, tag, release in releases():
            ref = f"refs/tags/{tag}"
            tag_commit = refs.get(ref + "^{}") or refs.get(ref)
            if not tag_commit:
                continue
            included = ancestor(integration, tag_commit)
            if included is None:
                break   # an earlier release couldn't be checked
            if included:
                result.update(released="verified", release=release)
                break
    return results


def resolve(subjects, run=_run):
    groups = {}
    for subject in subjects:
        groups.setdefault((subject.path, subject.repo), []).append(subject)
    results = {}
    for (path, repo), batch in groups.items():
        results.update(_resolve_repo(path, repo, batch, run))
    return results


class StageCache:
    """One worker serves all snapshot polls. Expired results cannot advance a stage."""

    def __init__(self, resolver=resolve, ttl=300, clock=time.monotonic):
        self._resolver = resolver
        self._ttl = ttl
        self._clock = clock
        self._lock = threading.Lock()
        self._entries = {}
        self._running = False

    def read(self, subjects):
        with self._lock:
            now = self._clock()
            subjects = tuple(dict.fromkeys(subjects))
            results = {}
            missing = []
            for key in subjects:
                until, result = self._entries.get(key, (0, unknown()))
                if until > now:
                    results[key] = result
                else:
                    results[key] = _expired(result)
                    missing.append(key)
            if missing and not self._running:
                self._running = True
                threading.Thread(target=self._refresh, args=(missing,), daemon=True).start()
            self._entries = {key: self._entries[key] for key in subjects if key in self._entries}
            return results

    def running(self):
        with self._lock:
            return self._running

    def _refresh(self, subjects):
        results = {}
        try:
            results = self._resolver(subjects)
        finally:
            with self._lock:
                until = self._clock() + self._ttl
                for key in subjects:
                    _, previous = self._entries.get(key, (0, unknown()))
                    self._entries[key] = (until, results.get(key) or _expired(previous))
                self._running = False
