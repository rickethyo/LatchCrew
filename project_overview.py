"""One row for each project: current goal, latest milestone, next action and running version. No file access.

The rows answer "where did I leave off, and what needs my attention?" from three sources: the project's messages (through
flow_graph), what GitHub and Git say (core.project_evidence), and the goal and note the owner wrote. What was not checked
is said to be unknown, and a merge never hides that the merged work isn't running anywhere yet.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import re

from flow_graph import text_of

OWNER = "R"
RECENT = timedelta(days=7)            # older unfinished work isn't offered as the next action
SAME_SITTING = timedelta(hours=24)    # unfinished work this close to the newest message still counts as the current goal
KINDS = {"decision": 0, "approval": 1, "deployment": 2}
_APPROVAL = re.compile(r"\b(approv\w*|merge|publish|release|install)\b", re.I)


def _time(value):
    try: t = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError: return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def _stamp(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ") if t else ""


def _same(a, b):
    a, b = str(a or "").lower(), str(b or "").lower()
    return len(a) >= 7 and len(b) >= 7 and (a.startswith(b) or b.startswith(a))


def _plural(n, word):
    return f"{n} {word}{'' if n == 1 else 's'}"


# A finished review is not yet a passed one: its own words have to say so.
_PASSED = re.compile(r"\b(?:no|0) (?:[\w-]+ ){0,3}(?:findings?|issues?|blockers?|problems?)\b|\blooks? (?:good|correct|great)\b"
                     r"|\b(?:approved|pass(?:ed|es)|ready to merge|verified clean)\b", re.I)
_OBJECTS = re.compile(r"\bnot (?:yet )?(?:approved|ready|pass)|\bfound (?!no\b)|\bfail(?:s|ed)?\b|\brequests? (?:\w+ ){0,2}(?:fix|change)", re.I)
_NONE_FAILED = re.compile(r"(?<![\d.,])\b(?:0|no|zero)(?: (?:tests?|new|known|unexpected))* fail(?:s|ed)?\b", re.I)      # good news, not an objection


def passed(review):
    line = _NONE_FAILED.sub("", review["line"])
    return review["state"] == "done" and bool(_PASSED.search(line)) and not _OBJECTS.search(line)


def _pulls(prs):
    prs = [str(n) for n in sorted(prs)]
    return f"PR {prs[0]}" if len(prs) == 1 else f"PRs {', '.join(prs[:-1])} and {prs[-1]}"


def goal(saved, runs):
    """The owner's own words, else the request that started the latest unfinished work, else the latest work."""
    if (saved or {}).get("text"): return {"text": saved["text"], "source": "you", "at": saved.get("at", ""), "id": ""}
    given = [r for r in runs if r["given"]]
    run = next((r for r in given if r["state"] != "done" and given[0]["updated"] - r["updated"] <= SAME_SITTING), given[0] if given else None)
    if not run: return {"text": "", "source": "", "at": "", "id": ""}
    return {"text": run["asked"], "source": "messages", "at": _stamp(run["updated"]), "id": run["id"]}


def milestone(runs, facts):
    """The newest thing that landed, shipped or passed review."""
    found, merged = [], {pr["pr"] for pr in facts.get("merged") or []}
    for pr in facts.get("merged") or []:
        found.append((pr["at"], {"kind": "merged", "text": f"PR {pr['pr']} merged: {pr['title']}", "url": pr.get("url", ""), "by": ""}))
    out = facts.get("release")
    if out: found.append((out["at"], {"kind": "released", "text": f"{out['tag']} released", "url": out.get("url", ""), "by": ""}))
    for run in runs:
        for b in run["boxes"]:
            if b["role"] == "review" and passed(b) and b["end"] and b["pr"] and b["pr"] not in merged:
                found.append((_stamp(b["end"]), {"kind": "reviewed", "text": f"PR {b['pr']} passed review", "url": "", "by": b["who"]}))
    if not found: return {"kind": "", "text": "", "url": "", "by": "", "at": ""}
    at, best = max(found, key=lambda f: (f[0], f[1]["kind"] == "released"))
    return {**best, "at": at}


def tests(msgs, letter, facts):
    """What is known about tests of the newest code on the main branch: GitHub's checks, else an agent's report."""
    head = (facts.get("head") or {}).get("commit", "")
    checks = facts.get("checks") or {}
    if not head: return {"state": "unknown", "text": "", "by": "", "id": "", "url": ""}
    base = {"by": "", "id": "", "url": checks.get("url", "")}
    words = {"pass": "GitHub checks passed", "fail": "GitHub checks failed", "running": "GitHub checks are running"}
    if checks.get("state") in words: return {**base, "state": checks["state"], "text": f"{words[checks['state']]} on {head[:7]}"}
    for m in reversed(msgs):
        said = m.fields.get("tests", "").strip()
        if said and _same(m.fields.get("commit"), head):
            return {**base, "state": "reported", "text": f"Tests of {head[:7]}: {said}", "by": letter(m.frm), "id": m.id}
    last = next(iter(facts.get("merged") or []), {})
    for m in reversed(msgs):          # nobody tested the merge itself, but maybe the pull request it came from
        said = m.fields.get("tests", "").strip()
        if said and last and last["commit"] == head and m.fields.get("pr", "").lstrip("#") == str(last["pr"]) and letter(m.frm) != OWNER:
            return {**base, "state": "before", "text": f"Tests of PR {last['pr']} before it merged: {said}", "by": letter(m.frm), "id": m.id}
    return {**base, "state": "none", "text": f"No test result for {head[:7]}"}


def running(msgs, letter, facts, places, app=None):
    """Where the project is installed or running, compared with its main branch (a commit) or latest release (a version)."""
    release, commits, out = facts.get("release") or {}, facts.get("commits") or {}, []
    waiting = [pr["pr"] for pr in facts.get("merged") or [] if release and pr["at"] > release["at"]]
    for p in [*([app] if app else []), *places]:
        row = {"where": p["where"], "version": p.get("version", ""), "commit": p.get("commit", ""), "at": p.get("at", ""),
               "by": p.get("by", ""), "id": p.get("id", ""), "source": p.get("source", "record"), "state": "unknown", "pulls": [], "text": ""}
        seen = commits.get(p.get("commit", "")) or {}
        if row["commit"] and seen.get("state") in ("current", "behind", "diverged"):
            row["state"], row["pulls"] = seen["state"], list(seen.get("pulls") or [])
            n = len(row["pulls"])
            row["text"] = {"current": "Up to date with the main branch", "diverged": "Not on the main branch"}.get(
                seen["state"], f"{_plural(n, 'pull request')} behind" if n else f"{_plural(seen.get('count') or 0, 'commit')} behind")
        elif row["version"] and release:
            same = row["version"].lstrip("vV") == str(release.get("version", "")).lstrip("vV")
            row["state"] = "behind" if not same else "unreleased" if waiting else "current"
            row["pulls"] = waiting if same else []
            row["text"] = f"{release['tag']} is out" if not same else \
                f"Latest release, without {_pulls(waiting)}" if waiting else "Latest release"
        else: row["text"] = "Not compared yet"
        out.append(row)
    if not out:                       # nothing recorded: the newest report of an install, in the reporter's words
        last = next((m for m in reversed(msgs) if m.fields.get("action") == "install" and m.kind != "approve" and letter(m.frm) != OWNER), None)
        if last: out.append({"where": "", "version": "", "commit": "", "at": _stamp(last.t), "by": letter(last.frm), "id": last.id,
                             "source": "report", "state": "unknown", "text": text_of(last),
                             "pulls": [pr["pr"] for pr in facts.get("merged") or [] if pr["at"] > _stamp(last.t)]})
    return out


def _pull_action(pr, runs, author):
    """(who, kind, text, detail) for an open pull request."""
    n, checks = pr["pr"], (pr.get("checks") or {}).get("state")
    author, todo = (author, "") if author else (OWNER, "decision")      # nobody is known to work on it, so it comes to the owner
    boxes = [b for r in runs for b in r["boxes"] if b["pr"] == n]
    work, reviews = [b for b in boxes if b["role"] == "work"], [b for b in boxes if b["role"] == "review"]
    busy = next((b for b in work if b["state"] in ("live", "wait")), None)
    changes = pr.get("review") == "changes" or any(b["state"] == "changes" for b in reviews)
    if pr.get("conflict"): return author, todo, f"Resolve the conflicts of PR {n} with the main branch", pr["title"]
    if checks == "fail": return author, todo, f"Fix the failing checks of PR {n}", pr["title"]
    if busy: return busy["who"], "", f"Finish the work on PR {n}", busy["title"]
    waiting = next((b for b in reviews if b["state"] in ("live", "wait", "quiet")), None)
    if waiting: return waiting["who"], "", f"Review PR {n}", pr["title"]
    stale = next((b for b in reviews if b["state"] == "stale"), None)
    if stale: return stale["who"], "", f"Review PR {n} again", "It changed after its review"
    if changes: return author, todo, f"Answer the review of PR {n}", pr["title"]
    if pr.get("draft"): return author, todo, f"Finish PR {n}, still a draft", pr["title"]
    if checks == "running": return "", "", f"Wait for the checks of PR {n}", pr["title"]
    unclear = next((b for b in reviews if not passed(b)), None)
    if pr.get("review") != "approved" and unclear: return OWNER, "decision", f"Decide on PR {n} after its review", unclear["line"] or pr["title"]
    if pr.get("review") == "approved" or reviews: return OWNER, "approval", f"Merge PR {n}", pr["title"]
    return OWNER, "decision", f"Review or merge PR {n}", f"{pr['title']}. Nobody was asked to review it."


def actions(project, runs, facts, places, asks, letter, now):
    """Everything that could happen next, most pressing first. Each has one owner: a letter, or "" for nobody."""
    out = []

    def add(rank, who, text, kind="", at="", detail="", **ref):
        out.append({"rank": rank, "who": who, "kind": kind, "text": text, "detail": detail, "at": at,
                    "id": ref.get("id", ""), "pr": ref.get("pr"), "url": ref.get("url", "")})
    for m in asks:
        if OWNER in m.waiting and letter(m.frm) != OWNER:
            line = text_of(m)
            add(0, OWNER, line, "approval" if _APPROVAL.search(line) else "decision", _stamp(m.t), id=m.id)
    letters = {branch: x for x, branch in (project.get("branches") or {}).items()}
    open_prs = {pr["pr"]: pr for pr in facts.get("open") or []}
    for n, pr in open_prs.items():
        author = letters.get(pr.get("branch"), "") or next((b["who"] for r in runs for b in r["boxes"] if b["pr"] == n and b["role"] == "work"), "")
        who, kind, text, detail = _pull_action(pr, runs, author)
        request = next((b["id"] for r in runs for b in r["boxes"] if b["pr"] == n and b["id"]), "")
        add(1 if who == OWNER else 2 if who else 5, who, text, kind, pr.get("at", ""), detail, pr=n, url=pr.get("url", ""), id=request)
    for p in places:
        if p["state"] == "unreleased":
            newest = next(pr["at"] for pr in facts["merged"] if pr["pr"] == p["pulls"][0])
            add(3, OWNER, f"Publish a release with {_pulls(p['pulls'])}", "deployment", newest, f"{p['where']} runs {p['version']}, the latest release.")
        if p["state"] != "behind": continue
        has = p["commit"][:7] or p["version"]
        add(3, OWNER, f"Update {p['where']}", "deployment", p["at"],
            f"It runs {has} without {_pulls(p['pulls'])}" if p["pulls"] else f"It runs {has}. {p['text']}", id=p["id"])
    checks, head = facts.get("checks") or {}, facts.get("head") or {}
    if checks.get("state") == "fail":
        add(1, OWNER, f"Choose who fixes the failed checks on {head.get('commit', '')[:7]}", "decision", head.get("at", ""),
            "The newest code on the main branch does not pass.", url=checks.get("url", ""))
    for r in runs:
        if now - r["updated"] > RECENT: continue
        for b in r["boxes"]:
            if b["role"] == "merge" or b["pr"] in open_prs or b["who"] in ("all", OWNER): continue
            if b["pr"] and facts.get("checkedAt"): continue     # GitHub says that pull request is no longer open
            if b["state"] in ("live", "changes", "wait", "quiet"):
                add({"live": 4, "changes": 4}.get(b["state"], 6), b["who"], b["title"], "", _stamp(b["start"]),
                    r["asked"] if r["asked"] != b["title"] else "", id=b["id"], pr=b["pr"])
    for c in facts.get("checkouts") or []:
        who = letters.get(c.get("branch"), "")
        if any(pr.get("branch") == c.get("branch") for pr in open_prs.values()): continue
        if c.get("ahead"): add(7, who, f"Open a pull request for {_plural(c['ahead'], 'commit')} on {c['branch']}")
        elif c.get("dirty"): add(8, who, f"Commit or drop the changes left in {c['branch']}")
    # Within a rank the newest comes first.
    out.sort(key=lambda a: a["at"], reverse=True)
    return sorted(out, key=lambda a: a["rank"])


def row(project, msgs, runs, letter, facts, places, saved, asks, now, app=None):
    facts, saved = facts or {}, saved or {}
    where = running(msgs, letter, facts, places, app)
    todo = actions(project, runs, facts, where, asks, letter, now)
    live = sorted({b["who"] for r in runs for b in r["boxes"] if b["state"] == "live" and b["role"] != "merge"})
    last = max([m.t for m in msgs], default=None)
    note, release = saved.get("note") or {}, facts.get("release") or {}
    return {
        "id": project["id"], "name": project.get("name") or project["id"], "goal": goal(saved.get("goal"), runs),
        "milestone": milestone(runs, facts), "tests": tests(msgs, letter, facts), "head": (facts.get("head") or {}).get("commit", ""),
        "next": todo[0] if todo else None, "later": todo[1:7], "more": max(0, len(todo) - 1), "needs": [a for a in todo if a["who"] == OWNER],
        # The latest release, and whether something merged after it.
        "release": {"tag": release.get("tag", ""), "old": bool(release) and any(pr["at"] > release["at"] for pr in facts.get("merged") or [])},
        "running": where, "note": {"text": note.get("text", ""), "at": note.get("at", "")}, "live": live, "lastMessage": _stamp(last),
        "checkedAt": facts.get("checkedAt", ""), "problem": facts.get("problem", ""), "github": facts.get("github", True),
    }


def needs(rows):
    """What waits for the owner in every project: decisions first, then approvals, then deployments."""
    found = [{**a, "project": r["id"], "projectName": r["name"]} for r in rows for a in r["needs"]]
    return sorted(found, key=lambda a: (KINDS.get(a["kind"], 9), a["at"] or "9"))
