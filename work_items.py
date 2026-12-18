"""Work items for the Workbench: derived from bus threads on every snapshot, never stored.

Pure functions over loaded messages, so they are cheap (no git, no network) and fixture-testable.
Merged and Released are always "unknown" here: they need the core resolver (PR state and commit ancestry).
"""
from __future__ import annotations

import re

STAGES = ("asked", "working", "pr", "review", "merged", "released")
_RANK = {s: n for n, s in enumerate(STAGES)}
_PR_NOTE = re.compile(r"^(?:FYI:\s*)?PR #(\d+)\s+(ready|failed|merged)\b", re.I)
_PREFIX = re.compile(r"^(ASK|FYI|APPROVE|MINI\s+HANDOFF|HANDOFF|DONE):\s*", re.I)
_ALIGN = re.compile(r"^(AHEAD|LEVEL|UPDATED):\s*(\S+)\s")
_AHEAD = re.compile(r"\bis (\d+) ahead, (\d+) behind\b")


def thread_groups(msgs, links):
    """Group messages by thread root (oldest linked message). Returns (root_of, {root: [msgs in bus order]})."""
    parent = {m.id: m.id for m in msgs}
    order = {m.id: n for n, m in enumerate(msgs)}

    def find(mid):
        while parent[mid] != mid:
            parent[mid] = parent[parent[mid]]
            mid = parent[mid]
        return mid

    for m in msgs:
        for linked in links(m):
            if linked not in parent:
                continue
            a, b = find(m.id), find(linked)
            if a != b:
                older, newer = sorted((a, b), key=lambda mid: order[mid])
                parent[newer] = older
    groups: dict[str, list] = {}
    for m in msgs:
        groups.setdefault(find(m.id), []).append(m)
    return find, groups


def _title(m):
    lines = m.text.splitlines()
    first = lines[1].strip() if len(lines) > 1 else m.first
    return _PREFIX.sub("", first)[:160]


def _is_work(group, letter):
    return any(m.kind in ("handoff", "mini", "approve") for m in group) or \
        (group[0].kind == "ask" and letter(group[0].frm) != "D")


def build_work_items(msgs, links, open_asks, running, letter, iso=lambda s: s, owner="R"):
    """workItems[] for the snapshot: one per thread that carries work (a handoff, mini or approval, or a person's ask).

    letter maps a message's sender or recipient name to its letter ("D" for the dispatcher, "" if unknown)."""
    open_ids = {m.id for m in open_asks}
    _, groups = thread_groups(msgs, links)
    items = []
    for root, group in groups.items():
        if not _is_work(group, letter):
            continue
        rootm = group[0]
        asks = [m for m in group if m.kind == "ask"]
        origin = asks[0] if asks else None
        work = [m for m in group if m.kind == "handoff" and m.fields.get("purpose", "work") != "review"]
        reviews = [m for m in group if m.kind == "handoff" and m.fields.get("purpose") == "review"]
        minis = [m for m in group if m.kind == "mini"]
        notes = [(m, _PR_NOTE.match(m.first.strip())) for m in group if m.kind == "fyi"]
        notes = [(m, hit) for m, hit in notes if hit]

        stage = "asked"
        if work or minis:
            stage = "working"
        if notes:
            stage = "pr"
        if reviews:
            stage = "review"

        owner_letters = [letter(t) for t in (work[-1].to if work else ())]
        owner_letters = [x for x in owner_letters if x and x != owner]
        if not owner_letters and letter(rootm.frm) not in ("", "D", owner):
            owner_letters = [letter(rootm.frm)]
        owner_letter = owner_letters[0] if owner_letters else ""

        pr_number, pr_reported = None, ""
        if notes:
            last_note, hit = notes[-1]
            pr_number, pr_reported = int(hit.group(1)), hit.group(2).lower()
        branch = commit = ""
        for m in group:
            branch = m.fields.get("branch") or branch
            commit = m.fields.get("commit") or commit

        waiting_on_owner = any(m.id in open_ids and owner in m.waiting for m in group)
        waiting_other = any(m.id in open_ids and owner not in m.waiting for m in group)
        if pr_reported == "failed":
            state = "blocked"
        elif waiting_on_owner:
            state = "waiting_on_you"
        elif owner_letter and running.get(owner_letter):
            state = "running"
        elif waiting_other:
            state = "waiting"
        else:
            state = "active"

        items.append({
            "id": root,
            "title": _title(origin or rootm),
            "owner": owner_letter,
            "originAsk": origin.id if origin else "",
            "stage": stage,
            "state": state,
            "pr": pr_number,
            "prReported": pr_reported,
            "branch": branch,
            "commit": commit,
            "merged": "unknown",
            "released": "unknown",
            "messageIds": [m.id for m in group],
            "openAsks": [m.id for m in group if m.id in open_ids],
            "startedAt": iso(rootm.when),
            "updatedAt": iso(group[-1].when),
        })
    items.sort(key=lambda it: it["updatedAt"], reverse=True)
    return items


def branch_status(raw):
    """Parse the one line align.py writes to state/<L>.align ("<time> | AHEAD: b is 2 ahead, 0 behind ...").

    ahead and behind are None when the last align result says nothing about them (skipped, failed, broken)."""
    out = {"branch": "", "ahead": None, "behind": None, "result": "", "checkedAt": ""}
    raw = (raw or "").strip()
    if "|" not in raw:
        return out
    when, res = (p.strip() for p in raw.split("|", 1))
    out["checkedAt"], out["result"] = when, res.split(":", 1)[0].strip()
    hit = _ALIGN.match(res)
    if not hit:
        return out
    out["branch"] = hit.group(2)
    if hit.group(1) == "AHEAD":
        n = _AHEAD.search(res)
        if n:
            out["ahead"], out["behind"] = int(n.group(1)), int(n.group(2))
    else:  # LEVEL, or UPDATED (fast-forwarded to main): nothing of its own, nothing behind
        out["ahead"] = out["behind"] = 0
    return out
