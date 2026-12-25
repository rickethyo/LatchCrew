"""Read-only deployment, GitHub and checkout facts for the project dashboard."""
from __future__ import annotations

from datetime import datetime, timezone
from itertools import batched
import json
from pathlib import Path
import re
import threading
import time

from .work_evidence import full_commit
from .work_stages import _json, _repo, _run


def _utc(value):
    try:
        when = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return ""
    return when.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z") if when.tzinfo else ""


def running_places(msgs, project_id):
    """The latest deployment at each place, including version-only records."""
    latest = {}
    for index, message in enumerate(msgs):
        fields = message.fields
        if message.kind != "fyi" or fields.get("project") != project_id:
            continue
        where = " ".join(fields.get("runs-on", "").split())
        if not where:
            continue
        at = _utc(message.when)
        order = (at, getattr(message, "mtime", 0), index)
        place = where.casefold()
        if place not in latest or order > latest[place][0]:
            latest[place] = (order, {"where": where, "commit": fields.get("commit", ""),
                                     "version": fields.get("version", ""), "at": at,
                                     "by": message.frm, "id": message.id})
    return [row for _, row in sorted(latest.values(), reverse=True) if row["commit"] or row["version"]]


def _checks(rollup, url):
    if rollup is None:
        return {"state": "none", "url": ""}
    if rollup["contexts"]["totalCount"] == 0:
        return {"state": "none", "url": ""}
    state = {"SUCCESS": "pass", "ERROR": "fail", "FAILURE": "fail",
             "EXPECTED": "running", "PENDING": "running"}.get(rollup["state"], "unknown")
    return {"state": state, "url": url}


def _unknown_commit():
    return {"state": "unknown", "pulls": [], "count": None}


def _empty(github):
    return {"checkedAt": "", "problem": "", "github": github, "head": None,
            "checks": {"state": "unknown", "url": ""}, "merged": [], "open": [],
            "release": None, "checkouts": [], "commits": {}}


_MERGED_FIELDS = "number title url mergedAt baseRefName mergeCommit { oid }"
_OPEN_FIELDS = """
    number title url updatedAt headRefName headRefOid isDraft mergeable reviewDecision
    statusCheckRollup { state contexts(first: 1) { totalCount } }
"""
_REPOSITORY = """
    repository(owner: $owner, name: $name) {
        ref(qualifiedName: $ref) {
            target { ... on Commit {
                oid url committedDate messageHeadline statusCheckRollup { state contexts(first: 1) { totalCount } }
            } }
        }
        latestRelease { tagName publishedAt url isDraft isPrerelease tagCommit { oid } }
        open: pullRequests(states: OPEN, baseRefName: $base, first: 50,
                           orderBy: {field: UPDATED_AT, direction: DESC}) {
            nodes { %s }
            pageInfo { hasNextPage endCursor }
        }
    }
""" % _OPEN_FIELDS
_OVERVIEW_QUERY = """
query($owner: String!, $name: String!, $ref: String!, $base: String!, $search: String!) {
    %s
    merged: search(query: $search, type: ISSUE, first: 10) {
        nodes { ... on PullRequest { %s } }
    }
}
""" % (_REPOSITORY, _MERGED_FIELDS)
_OPEN_QUERY = """
query($owner: String!, $name: String!, $base: String!, $cursor: String!) {
    repository(owner: $owner, name: $name) {
        open: pullRequests(states: OPEN, baseRefName: $base, first: 50, after: $cursor,
                           orderBy: {field: UPDATED_AT, direction: DESC}) {
            nodes { %s }
            pageInfo { hasNextPage endCursor }
        }
    }
}
""" % _OPEN_FIELDS


def _graphql(run, query, **variables):
    args = [arg for name, value in variables.items() for arg in ("-f", f"{name}={value}")]
    result = _json(run, None, "api", "--hostname", "github.com", "graphql", "-f", f"query={query}", *args)
    if not isinstance(result, dict) or result.get("errors") or not isinstance(result.get("data"), dict):
        raise ValueError("GitHub GraphQL query failed")
    return result["data"]


def _release(item):
    if not item or item["isDraft"] or item["isPrerelease"]:
        return None
    tag = item["tagName"]
    version = tag[1:] if re.match(r"v\d", tag) else tag
    return {"version": version, "tag": tag, "at": _utc(item["publishedAt"]),
            "commit": (item["tagCommit"] or {}).get("oid", ""), "url": item["url"]}


def _merged(item):
    return {"pr": item["number"], "title": item["title"], "at": _utc(item["mergedAt"]),
            "commit": (item["mergeCommit"] or {}).get("oid", ""), "url": item["url"]}


def _open(item):
    return {"pr": item["number"], "title": item["title"], "at": _utc(item["updatedAt"]),
            "branch": item["headRefName"], "commit": item["headRefOid"], "draft": item["isDraft"],
            "conflict": {"CONFLICTING": True, "MERGEABLE": False}.get(item["mergeable"]),
            "checks": _checks(item["statusCheckRollup"], item["url"] + "/checks"),
            "review": {"APPROVED": "approved", "CHANGES_REQUESTED": "changes"}.get(item["reviewDecision"], ""),
            "url": item["url"]}


def _github(run, repo, base):
    owner, name = repo.split("/")
    variables = {"owner": owner, "name": name, "base": base}
    # GitHub's search supports ordering by merge time, independent of later PR activity.
    data = _graphql(run, _OVERVIEW_QUERY, **variables, ref=f"refs/heads/{base}",
                    search=f'repo:{repo} is:pr is:merged base:"{base}" sort:merged-desc')
    repository = data["repository"]
    tip = (repository["ref"] or {}).get("target", {})
    if not full_commit(tip.get("oid")):
        raise ValueError("GitHub base branch unavailable")
    head = {"commit": tip["oid"], "at": _utc(tip["committedDate"]), "subject": tip["messageHeadline"]}
    merged = sorted((_merged(item) for item in data["merged"]["nodes"] if item["baseRefName"] == base),
                    key=lambda item: (item["at"], item["pr"]), reverse=True)
    facts = {"head": head, "checks": _checks(tip["statusCheckRollup"], tip["url"]), "merged": merged,
             "release": _release(repository["latestRelease"])}
    try:
        page = repository["open"]
        opened = [_open(item) for item in page["nodes"]]
        seen_cursors = set()
        while page["pageInfo"]["hasNextPage"]:
            cursor = page["pageInfo"]["endCursor"]
            if not cursor or cursor in seen_cursors:
                raise ValueError("GitHub open pull request pagination failed")
            seen_cursors.add(cursor)
            page = _graphql(run, _OPEN_QUERY, **variables, cursor=cursor)["repository"]["open"]
            opened.extend(_open(item) for item in page["nodes"])
        facts["open"] = opened
    except (KeyError, TypeError, ValueError):
        # Keep the other facts when only the open pull request listing is incomplete.
        pass
    return facts


def _compare(run, repo, commit, head):
    if not re.fullmatch(r"[0-9a-fA-F]{7,40}", commit):
        return "unknown", set()
    if commit.lower() == head:
        return "current", set()
    endpoint = f"repos/{repo}/compare/{commit}...{head}?per_page=100"
    code, output = run(None, "gh", "api", "--hostname", "github.com", "--paginate", "--slurp", endpoint)
    pages = json.loads(output) if output else []
    # gh exits nonzero for HTTP errors but still writes GitHub's JSON response.
    if (code == 1 and isinstance(pages, list) and len(pages) == 1
            and isinstance(pages[0], dict) and pages[0].get("status") in (404, "404")):
        return "unknown", set()
    if code or not pages:
        raise ValueError("GitHub comparison unavailable")
    first = pages[0]
    if not first["base_commit"]["sha"].startswith(commit.lower()):
        raise ValueError("GitHub did not compare the requested commit")
    state = {"identical": "current", "ahead": "behind", "behind": "diverged", "diverged": "diverged"}[first["status"]]
    commits = {item["sha"] for page in pages for item in page["commits"]}
    if len(commits) != first["ahead_by"] or not all(full_commit(sha) for sha in commits):
        raise ValueError("Incomplete GitHub comparison")
    return state, commits


def _merged_for_commits(run, repo, base, commits):
    """Look up actual base-branch PRs, even outside the dashboard's latest ten."""
    owner, name = repo.split("/")
    pulls, unavailable = [], set()
    for batch in batched(sorted(commits), 40):
        objects = "\n".join(f'''
            commit{index}: object(oid: "{sha}") {{ ... on Commit {{
                associatedPullRequests(first: 10) {{
                    nodes {{ {_MERGED_FIELDS} }}
                    pageInfo {{ hasNextPage }}
                }}
            }} }}
        ''' for index, sha in enumerate(batch))
        query = f"""
            query($owner: String!, $name: String!) {{
                repository(owner: $owner, name: $name) {{ {objects} }}
            }}
        """
        try:
            repository = _graphql(run, query, owner=owner, name=name)["repository"]
            for index, sha in enumerate(batch):
                item = repository[f"commit{index}"]
                if item is None or item["associatedPullRequests"]["pageInfo"]["hasNextPage"]:
                    unavailable.add(sha)
                    continue
                pulls.extend(_merged(pr) for pr in item["associatedPullRequests"]["nodes"]
                             if pr["baseRefName"] == base and pr["mergedAt"] and (pr["mergeCommit"] or {}).get("oid") == sha)
        except (KeyError, TypeError, ValueError):
            unavailable.update(batch)
    return pulls, unavailable


def _running_commits(run, repo, base, commits, head, merged):
    comparisons = {}
    for commit in commits:
        try:
            comparisons[commit] = _compare(run, repo, commit, head)
        except (KeyError, TypeError, ValueError):
            continue
    compared = {sha for _, shas in comparisons.values() for sha in shas}
    known_merges = {pr["commit"] for pr in merged}
    older, unavailable = _merged_for_commits(run, repo, base, compared - known_merges)
    pulls = sorted([*merged, *older], key=lambda pr: (pr["at"], pr["pr"]), reverse=True)
    return {commit: _unknown_commit() if state == "unknown" else {
                "state": state, "pulls": list(dict.fromkeys(pr["pr"] for pr in pulls if pr["commit"] in shas)),
                "count": len(shas),
            }
            for commit, (state, shas) in comparisons.items() if not shas & unavailable}


def _checkouts(run, path):
    """List linked worktrees and inspect their own upstream without taking index locks."""
    code, output = run(path, "git", "--no-optional-locks", "worktree", "list", "--porcelain", "-z")
    if code:
        return [], False
    result, complete = [], True
    for entry in output.split("\0\0"):
        fields = dict(field.partition(" ")[::2] for field in entry.split("\0") if field)
        if "bare" in fields or not fields.get("worktree"):
            continue
        row = {"branch": fields.get("branch", "").removeprefix("refs/heads/"), "commit": fields.get("HEAD", ""),
               "dirty": None, "ahead": None, "behind": None}
        code, status = run(fields["worktree"], "git", "--no-optional-locks", "-c", "core.fsmonitor=false",
                           "status", "--porcelain=v2", "--branch", "-z")
        if code:
            complete = False
        else:
            records = status.split("\0")
            row["dirty"] = any(record and not record.startswith("# ") for record in records)
            for record in records:
                if diff := re.fullmatch(r"# branch\.ab \+(\d+) -(\d+)", record):
                    row.update(ahead=int(diff[1]), behind=int(diff[2]))
        result.append(row)
    return result, complete


def resolve(project, commits, run=_run):
    """Check one project. Missing facts in a partial result may be supplied by the cache."""
    repo = _repo(project.get("remote"))
    base = project.get("baseBranch") or "main"
    path = project.get("path")
    facts, problems = {"github": bool(repo)}, []
    if repo:
        try:
            facts.update(_github(run, repo, base))
        except (AttributeError, KeyError, TypeError, ValueError):
            problems.append("GitHub project details")
        if "head" in facts:
            if "open" not in facts:
                problems.append("open pull requests")
            facts["commits"] = _running_commits(run, repo, base, commits, facts["head"]["commit"], facts["merged"])
            if len(facts["commits"]) != len(commits):
                problems.append("one or more running commits")
    checkouts, complete = _checkouts(run, path) if path and Path(path).is_absolute() else ([], False)
    if not complete:
        problems.append("local checkouts")
    facts["checkouts"] = checkouts
    facts["problem"] = f"Could not fully check {', '.join(problems)}." if problems else ""
    if not complete:
        facts["_partialCheckouts"] = True
    if not problems:
        facts["checkedAt"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return facts


class ProjectEvidence:
    """Coalesce polls into one refresh and publish each project's result as it arrives."""

    def __init__(self, resolver=resolve, ttl=300, clock=time.monotonic):
        self._resolver = resolver
        self._ttl = ttl
        self._clock = clock
        self._lock = threading.Lock()
        self._entries = {}
        self._workers = 0

    def running(self):
        with self._lock:
            return self._workers > 0

    def read(self, projects, commits, force=False):
        with self._lock:
            now = self._clock()
            entries, results, pending = {}, {}, []
            for project in projects:
                pid = project["id"]
                key = (pid, project.get("path"), project.get("remote"), project.get("baseBranch"))
                requested = tuple(sorted(set(commits.get(pid, ()))))
                until, checked, previous = self._entries.get(key, (0, (), _empty(bool(_repo(key[2])))))
                entries[key] = (until, checked, previous)
                results[pid] = {**previous, "commits": {sha: previous["commits"].get(sha) or _unknown_commit()
                                                       for sha in requested}}
                if force or until <= now or checked != requested:
                    pending.append((key, dict(project), requested))
            self._entries = entries
            if pending and not self._workers:
                self._workers = min(4, len(pending))
                queue = iter(pending)
                for _ in range(self._workers):
                    threading.Thread(target=self._refresh, args=(queue,), daemon=True).start()
            return results

    def _refresh(self, queue):
        while True:
            with self._lock:
                task = next(queue, None)
                if task is None:
                    self._workers -= 1
                    return
            key, project, requested = task
            try:
                fresh = dict(self._resolver(project, requested))
            except Exception:
                fresh = {"problem": "Could not check project evidence."}
            with self._lock:
                if key not in self._entries:
                    continue
                _, _, previous = self._entries[key]
                if fresh.pop("_partialCheckouts", False) and previous["checkouts"]:
                    fresh.pop("checkouts")
                if fresh.get("problem"):
                    fresh.pop("checkedAt", None)
                checked_commits = fresh.pop("commits", {})
                if fresh.get("head", previous["head"]) == previous["head"]:
                    checked_commits = {**previous["commits"], **checked_commits}
                self._entries[key] = (self._clock() + self._ttl, requested, {
                    **previous, **fresh,
                    "commits": {sha: checked_commits[sha] for sha in requested if sha in checked_commits},
                })
