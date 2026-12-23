"""Derive Workbench items from bus threads and cached verification results."""
from __future__ import annotations

import re
from core import work_evidence, work_stages

STAGES = ("asked", "working", "pr", "review", "merged", "released")
_RANK = {s: n for n, s in enumerate(STAGES)}
_PR_NOTE = re.compile(r"^(?:FYI:\s*)?PR #([1-9]\d{0,9})\s+(ready|failed|merged|open|closed)(?::.*)?$", re.I)
_PREFIX = re.compile(r"^(ASK|FYI|APPROVE|MINI\s+HANDOFF|HANDOFF|DONE):\s*", re.I)
_ALIGN = re.compile(r"^(AHEAD|LEVEL|UPDATED):\s*(\S+)\s")
_CITED = re.compile(r"\b[A-Z][1-9]\d{0,5}\b")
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


def with_cited_links(msgs, links, letter):
    """links(m) plus one soft link for an agent's message that has no link of its own.

    Agents often post a follow-up ("R232 received: ...") without --re. When such an ask, fyi, mini or handoff
    names exactly one earlier message id in its first line, it joins that message's thread. A line that names
    several ids is background, not a reply, so it stays unlinked."""
    known = {m.id for m in msgs}

    def inferred(m):
        hard = set(links(m))
        if hard or m.kind not in ("ask", "fyi", "mini", "handoff") or letter(m.frm) in ("", "D", "R"):
            return hard
        cited = {i for i in _CITED.findall(m.first or "") if i in known and i != m.id}
        return cited if len(cited) == 1 else hard
    return inferred


def _title(m):
    lines = m.text.splitlines()
    first = lines[1].strip() if len(lines) > 1 else m.first
    return _PREFIX.sub("", first)[:160]


def _is_work(group, letter):
    return any(m.kind in ("handoff", "mini", "approve") for m in group) or \
        (group[0].kind == "ask" and letter(group[0].frm) != "D")


def _revision(group):
    """A review report cannot replace the revision it was asked to review."""
    work = {m.id: n for n, m in enumerate(group)
            if m.kind == "handoff" and m.fields.get("purpose", "work") == "work"}
    anchor = -1
    revision = group[0]
    for n, message in enumerate(group):
        if not message.fields.get("commit"):
            continue
        if message.kind != "mini":
            anchor, revision = n, message
        elif any(mid in work and work[mid] >= anchor for mid in message.re):
            revision = message
    return revision


def _completion(group, assignment, links):
    """Find a completion for the current assignment without taking a late mini for an old handoff."""
    for m in reversed(group):
        if m is assignment:
            break
        if m.kind in ("mini", "done"):
            if assignment is None or assignment.id in links(m):
                return m
    return None


def build_work_items(msgs, links, open_asks, running, letter, iso=lambda s: s, owner="R",
                     projects=(), stage_cache=None, running_ids=None):
    """workItems[] for the snapshot: one per thread that carries work (a handoff, mini or approval, or a person's ask).

    letter maps a message's sender or recipient name to its letter ("D" for the dispatcher, "" if unknown).
    running_ids maps live agent letters to the message IDs assigned to their dispatcher runs."""
    open_ids = {m.id for m in open_asks}
    active_ids = {mid for agent, mids in (running_ids or {}).items() if running.get(agent) for mid in mids}
    thread_links = with_cited_links(msgs, links, letter)
    _, groups = thread_groups(msgs, thread_links)
    items = []
    subjects = {}
    by_project = {p["id"]: p for p in projects}
    for root, group in groups.items():
        if not _is_work(group, letter):
            continue
        rootm = group[0]
        asks = [m for m in group if m.kind == "ask"]
        origin = asks[0] if asks else None
        work = [m for m in group if m.kind == "handoff" and m.fields.get("purpose", "work") != "review"]
        reviews = [m for m in group if m.kind == "handoff" and m.fields.get("purpose") == "review"]
        minis = [m for m in group if m.kind == "mini"]
        revision = _revision(group)
        project = revision.fields.get("project", "")
        commit = revision.fields.get("commit", "")
        pr_number, pr_reported = None, ""
        for m in group:
            if m.fields.get("project", "") != project:
                continue
            note = _PR_NOTE.fullmatch(m.first.strip()) if m.kind == "fyi" else None
            cites_current = m.kind == "mini" and m.fields.get("commit") == commit
            explicit = m.fields.get("pr", "") if m.kind == "handoff" or cites_current else ""
            if note:
                pr_number, pr_reported = int(note[1]), note[2].lower()
            elif re.fullmatch(r"[1-9]\d{0,9}", explicit):
                number = int(explicit)
                if number != pr_number:
                    pr_number, pr_reported = number, ""

        stage = "asked"
        if work or minis:
            stage = "working"
        if pr_number:
            stage = "pr"
        if reviews:
            stage = "review"

        latest_assignment = next((m for m in reversed(group) if m.kind in ("handoff", "approve")), None)
        completion = _completion(group, latest_assignment, thread_links)
        implementation = next((m for m in reversed(group)
                               if m.kind == "approve" or
                               (m.kind == "handoff" and m.fields.get("purpose") != "review")), None)
        implementation_done = _completion(group, implementation, thread_links) if implementation else None
        owner_letter = letter(implementation_done.frm) if implementation_done else ""
        if owner_letter in ("", "D", owner):
            assignment = implementation or origin
            recipients = [letter(t) for t in assignment.to] if assignment else []
            owner_letter = recipients[0] if len(recipients) == 1 and recipients[0] not in ("", "D", owner) else ""
            if not owner_letter and letter(rootm.frm) not in ("", "D", owner):
                owner_letter = letter(rootm.frm)

        branch = revision.fields.get("branch") or next((m.fields["branch"] for m in reversed(group)
                    if m.fields.get("branch") and m.fields.get("project", "") == project), "")

        message_ids = [m.id for m in group]
        open_ask_ids = []
        waiting_on: list[str] = []
        for m in group:
            if m.id not in open_ids:
                continue
            open_ask_ids.append(m.id)
            for w in m.waiting:
                wl = w if len(w) == 1 else letter(w)
                if wl and wl not in waiting_on:
                    waiting_on.append(wl)

        participants: list[str] = []
        for m in group:
            fl = letter(m.frm)
            if fl and fl != "D" and fl not in participants:
                participants.append(fl)
            for t in m.to:
                tl = letter(t)
                if tl and tl != "D" and tl not in participants:
                    participants.append(tl)

        latest_review = reviews[-1] if reviews else None
        latest_review_author = letter(latest_review.frm) if latest_review else ""
        reviewed_by: list[str] = []
        if latest_review:
            for m in group:
                if m.id == latest_review.id or latest_review.id not in m.re:
                    continue
                if m.kind not in ("mini", "handoff", "ask"):
                    continue
                if m.kind == "handoff" and m.fields.get("purpose") == "review":
                    continue
                ml = letter(m.frm)
                if not ml or ml in ("D", owner, latest_review_author):
                    continue
                if ml not in reviewed_by:
                    reviewed_by.append(ml)
        latest_review_responders = set(reviewed_by)

        review_pending: list[str] = []
        if latest_review and pr_reported != "merged":
            for t in latest_review.to:
                if str(t).lower() == "all":
                    if "all" not in review_pending:
                        review_pending.append("all")
                else:
                    tl = letter(t)
                    if tl and tl not in ("D", owner, latest_review_author) and tl not in latest_review_responders and tl not in review_pending:
                        review_pending.append(tl)

        if pr_reported == "failed":
            state = "blocked"
        elif owner in waiting_on:
            state = "waiting_on_you"
        elif completion and not open_ask_ids and not review_pending:
            state = "done"
        elif not active_ids.isdisjoint(message_ids):
            state = "running"
        elif open_ask_ids:
            state = "waiting"
        else:
            state = "active"

        handoff_chain = []
        for m in group:
            if m.kind != "handoff":
                continue
            frm_l = letter(m.frm)
            to_list = []
            for t in m.to:
                if str(t).lower() == "all":
                    to_list.append("all")
                else:
                    tl = letter(t)
                    if tl and tl != "D":
                        to_list.append(tl)
            handoff_chain.append({
                "id": m.id,
                "from": frm_l,
                "to": to_list,
                "purpose": m.fields.get("purpose", "work"),
            })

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
            "project": project,
            "messageIds": message_ids,
            "openAsks": open_ask_ids,
            "waitingOn": waiting_on,
            "participants": participants,
            "reviewPending": review_pending,
            "reviewedBy": reviewed_by,
            "handoffs": handoff_chain[-6:],
            "startedAt": iso(rootm.when),
            "updatedAt": iso(group[-1].when),
        })
    items.sort(key=lambda it: it["updatedAt"], reverse=True)
    if stage_cache:
        for item in items:
            subject = work_stages.Subject.from_item(item, by_project.get(item["project"]))
            if subject:
                subjects[item["id"]] = subject
    results = stage_cache.read(subjects.values()) if subjects else {}
    for item in items:
        resolved = results.get(subjects.get(item["id"])) or work_stages.unknown()
        item["stageVerification"] = resolved
        item["merged"], item["released"] = resolved["merged"], resolved["released"]
        if item["released"] == "verified":
            item["stage"] = "released"
        elif item["merged"] == "verified":
            item["stage"] = "merged"
        item["evidence"] = work_evidence.roll_up(
            groups[item["id"]], item["project"], resolved.get("prHeadSha") or resolved.get("commit", item["commit"]))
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
