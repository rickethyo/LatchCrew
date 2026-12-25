"""Derive the Flow view from bus messages: runs, lanes, boxes and rounds. No file access and no side effects.

- A run is one goal: lanes joined by handoffs that led to each other, or by a shared topic.
- A lane is one pull request, or one piece of work that has none yet.
- A box is one agent doing one job in a lane: an ask, work, a review, or the owner's merge.
- A round is one handoff inside a box. Fixes a reviewer asks for are another round, not another box.

Messages carry a `work:` tag naming their handoff or ask. Older ones have none, so place() works it out and marks
what it could only infer (guess).
"""
from __future__ import annotations

from collections import Counter
from datetime import timedelta
import re

LIVE_FOR = timedelta(minutes=30)      # with no message for this long, open work counts as quiet
DECIDE_WITHIN = timedelta(days=3)     # older reviewed work isn't offered for a decision: nobody recorded its merge
GENERIC_TOPICS = {"", "-", "sync", "align", "dispatcher", "general", "chat"}
RANK = {"ask": 0, "work": 1, "review": 2, "merge": 3}

_PREFIX = re.compile(r"^(ASK|FYI|APPROVE|MINI\s+HANDOFF|HANDOFF|DONE):\s*", re.I)
_PR = re.compile(r"\b(?:PR|pull request)\s*(?:#|\s)\s*([1-9]\d{0,9})\b", re.I)
_PR_NOTE = re.compile(r"^PR\s*#?\s*([1-9]\d{0,9})\s+(ready|failed|merged|open|closed)\b", re.I)
_MERGED = re.compile(r"^PRs?\s*((?:#?\d{1,9}(?:\s*,\s*|\s*&\s*|\s+and\s+|\s+))+)(?:(?:is|are|was|were)\s+)?(?:now\s+)?merged\b", re.I)
_CITED = re.compile(r"\b[A-Z][1-9]\d{0,5}\b")
_HOUSEKEEPING = re.compile(r"^(Released|Not pursuing|Informational only|Reopened|Closing(?: answered asks)?|Revoked approval):?\s+[A-Z]\d", re.I)
_LEAD = re.compile(r"^Lead work on ([A-Z][1-9]\d{0,5})$")


def text_of(m):
    return _PREFIX.sub("", (m.first or "").strip())


def _mentioned_pr(text):
    found = set(_PR.findall(text))
    return int(found.pop()) if len(found) == 1 else None


def _field_pr(m):
    value = m.fields.get("pr", "")
    return int(value) if re.fullmatch(r"[1-9]\d{0,9}", value) else None


def _same_commit(a, b):
    a, b = a.lower(), b.lower()
    return bool(a and b) and (a.startswith(b) or b.startswith(a))


def _is_system(m, letter):
    """Bookkeeping: it stays in the full log, but it is nobody's work."""
    return letter(m.frm) in ("", "D") or m.topic.strip().lower() in ("sync", "align", "dispatcher") \
        or (letter(m.frm) == "R" and m.kind == "fyi" and bool(_HOUSEKEEPING.match(text_of(m))))


class Round:
    """One handoff, or one ask that starts work of its own."""

    def __init__(self, m, who, role):
        self.id, self.m, self.who, self.role = m.id, m, who, role
        self.sender, self.start = None, m.t
        self.parent = ""          # the round it came from
        self.pr = None
        self.base_pr = None       # a pull request it builds on, when that isn't its own
        self.said = {}            # letter -> that agent's messages in this round
        self.ends = {}            # letter -> (time, message, "done" | "changes")
        self.moved = {}           # letter -> the agent the work moved to


class Graph:
    def __init__(self, msgs, letter, active=(), branches=None, taken=None, resolved=(), open_asks=(),
                 running=None, running_ids=None, merged=(), checking=False, claims=(), now=None, seen=None, iso=lambda s: s):
        self.letter, self.active, self.branches = letter, list(active), dict(branches or {})
        self.taken, self.resolved = taken or {}, set(resolved)
        self.waiting = {m.id: list(m.waiting) for m in open_asks}
        self.running, self.running_ids = running or {}, running_ids or {}
        self.verified_merged, self.claims = set(merged), list(claims)
        self.checking = checking  # GitHub hasn't said yet which pull requests are merged
        self.seen, self.iso = seen, iso
        self.msgs = [m for m in msgs if not _is_system(m, letter)]
        self.by_id = {m.id: m for m in self.msgs}
        self.now = now or max((m.t for m in self.msgs), default=None)
        self.rounds = {}
        self.home = {}            # message id -> round id
        self.guess = set()
        self.pr_notes = {}        # pr -> [messages about its state]
        self.pr_home = {}         # message id -> pr, for messages that only name a pull request
        self.loose = []
        for m in self.msgs: self._read(m)
        self._find_prs()
        self._build_lanes()
        self._build_boxes()
        self._build_runs()

    # ---- messages -> rounds ----
    def _to(self, m):
        if any(t.strip().lower() == "all" for t in m.to):
            return ["all"]
        return [x for x in dict.fromkeys(self.letter(t) for t in m.to) if x and x != "D"]

    def _links(self, m):
        return [i for i in dict.fromkeys([*m.re, *m.closes]) if i in self.by_id]

    def _linked_round(self, m, me):
        """The round a reply belongs to: one it names that was given to its sender, else the first it reaches."""
        reached = []
        for i in self._links(m):
            rid = i if i in self.rounds else self.home.get(i)
            if rid: reached.append(rid)
        mine = [i for i in reached if me in self.rounds[i].who]
        return (mine or reached or [""])[0]

    def _open_rounds(self, me, among=None):
        found = [r for r in self.rounds.values() if me in r.who and me not in r.ends and me not in r.moved
                 and r.id not in self.resolved]
        return [r for r in found if among is None or among(r)]

    def _read(self, m):
        me, line, tag = self.letter(m.frm), text_of(m), m.fields.get("work", "")
        note, several = _PR_NOTE.match(line), _MERGED.match(line)
        target = _mentioned_pr(m.fields.get("target", "")) if m.fields.get("action") == "merge" else None
        if note and m.kind in ("fyi", "done"): self.pr_notes.setdefault(int(note[1]), []).append((note[2].lower(), m))
        elif several and m.kind in ("fyi", "done"):
            for n in re.findall(r"\d+", several[1]): self.pr_notes.setdefault(int(n), []).append(("merged", m))
        elif target and m.kind == "approve": self.pr_notes.setdefault(target, []).append(("approved", m))

        links = self._links(m)
        starts = m.kind == "handoff" or (m.kind == "ask" and (tag == m.id or (not tag and not links)))
        if m.kind == "ask" and starts and not tag and me != "R":
            starts = not self._open_rounds(me)       # an agent's untagged question stays with its open work
        if starts and self._to(m):
            return self._start(m, me, line)

        cited = {i for i in _CITED.findall(line) if i in self.by_id and i != m.id}
        rid, guess = (tag if tag in self.rounds else ""), False
        if not rid: rid = self._linked_round(m, me)
        if not rid and len(cited) == 1:
            i = next(iter(cited)); rid, guess = (i if i in self.rounds else self.home.get(i, "")), True
        if not rid and not note and me != "R":
            mine = self._open_rounds(me)
            asked_by = [r for r in mine if r.sender in self._to(m)] or mine
            if asked_by: rid, guess = asked_by[-1].id, True
        if rid:
            self.home[m.id] = rid
            if guess: self.guess.add(m.id)
            r = self.rounds[rid]
            r.said.setdefault(me, []).append(m)
            if r.role == "ask" and r.id in m.closes: self._close_ask(r, me, m)
            elif m.kind in ("mini", "done") and me in r.who: r.ends.setdefault(me, (m.t, m, "done"))
            if r.role == "ask" and m.kind == "mini" and me in r.who: r.ends.setdefault(me, (m.t, m, "done"))
        elif _mentioned_pr(line) is not None:
            self.pr_home[m.id] = _mentioned_pr(line)
        else: self.loose.append(m)

    def _close_ask(self, r, me, m):
        for x in ([me] if me in r.who else r.who): r.ends.setdefault(x, (m.t, m, "done"))

    def _start(self, m, me, line):
        role = "ask" if m.kind == "ask" else "review" if m.fields.get("purpose") == "review" else "work"
        if role == "work" and "purpose" not in m.fields and re.match(r"(re-?)?review\b|re-?check", line, re.I): role = "review"
        to = self._to(m)
        if to == ["all"]: to = [x for x in self.active if x != me]
        to = [x for x in to if x != me] or to
        r = Round(m, to, role); r.sender = me
        parent = m.fields.get("from-work", "")
        r.parent = parent if parent in self.rounds else self._linked_round(m, me)
        if not r.parent and role == "work" and "work" not in m.fields:
            # Findings go back to whoever asked for the review, often without naming it.
            asked = self._open_rounds(me, lambda q: q.role == "review" and q.sender in to)
            if asked: r.parent = asked[-1].id
        self.rounds[m.id], self.home[m.id] = r, m.id
        p = self.rounds.get(r.parent)
        if not p: return
        if me in p.who:
            p.said.setdefault(me, []).append(m)
            if p.role == "review" and role != "review" and p.sender in to: p.ends[me] = (m.t, m, "changes")
            elif p.role == "work" and role == "review": p.ends.setdefault(me, (m.t, m, "done"))
        elif role == p.role:
            for x in p.who:
                if x not in p.ends and x not in to and x != me: p.moved[x] = to[0]

    # ---- rounds -> pull requests ----
    def _find_prs(self):
        self.parts = {}           # round id -> the rounds that came from it
        for r in self.rounds.values(): self.parts.setdefault(r.parent, []).append(r)
        for r in self.rounds.values():
            line, field = text_of(r.m), _field_pr(r.m)
            if r.role == "review":
                r.pr = field or _mentioned_pr(line)
            elif r.role == "work":
                # What the agent delivered says which pull request it is; the handoff may name the one it builds on.
                out = [_field_pr(m) or _mentioned_pr(text_of(m)) for x in r.who for m in r.said.get(x, []) if m.kind == "mini"]
                out += [_field_pr(c.m) or _mentioned_pr(text_of(c.m)) for c in self.parts.get(r.id, ())
                        if c.role == "review" and c.sender in r.who]
                own = next((n for n in out if n), None) or _mentioned_pr(line)
                branch = r.m.fields.get("branch", "")
                theirs = r.sender not in r.who and branch and branch == self.branches.get(r.sender)
                r.pr = own or (None if theirs else field)
                if field and field != r.pr: r.base_pr = field
        for r in self.rounds.values():
            p = self.rounds.get(r.parent)
            if r.pr is None and r.role != "ask" and p and p.role == "review" and p.sender in r.who: r.pr = p.pr
            if r.pr is None and r.role == "review" and p and p.role == "work": r.pr = p.pr

    # ---- rounds -> lanes ----
    def _build_lanes(self):
        self.lane_of = {}
        first_child = {}
        for r in self.rounds.values():
            if r.parent and r.parent not in first_child: first_child[r.parent] = r.id

        def ahead(rid, trail=()):
            """The pull request an ask, or work that moved on, led to."""
            r, child = self.rounds[rid], first_child.get(rid)
            if r.pr or rid in trail or not child or not (r.role == "ask" or r.moved): return r.pr
            return ahead(child, (*trail, rid))

        for rid, r in self.rounds.items():      # oldest first, so a parent's lane is known before its children's
            pr, p = r.pr or ahead(rid), self.rounds.get(r.parent)
            follows = p and (p.moved or (first_child[p.id] == rid if p.role == "ask" else set(p.who) & {*r.who, r.sender}))
            key = ("pr", pr) if pr else ("work", rid)
            if not pr and follows and self.lane_of[p.id][0] == "work": key = self.lane_of[p.id]
            self.lane_of[rid] = key

    # ---- lanes -> boxes ----
    def _build_boxes(self):
        self.lanes, self.box_of = {}, {}
        for r in self.rounds.values():
            who = r.who
            if len(who) > 1:       # a request to several agents gets a box for each one that took part
                part = [x for x in who if x in r.said or x in r.ends or r.id in self.taken.get(x, ())]
                who = part or (who if len(who) <= 3 and "all" not in [t.lower() for t in r.m.to] else ["all"])
            lane = self.lanes.setdefault(self.lane_of[r.id], {})
            for x in who:
                box = lane.setdefault((r.role, x), {"role": r.role, "who": x, "rounds": []})
                box["rounds"].append(r); self.box_of[r.id, x] = box
        for n in {*self.pr_notes, *self.pr_home.values()}:
            if n in self.pr_notes or ("pr", n) in self.lanes: self.lanes.setdefault(("pr", n), {})
        for key, lane in self.lanes.items():
            if key[0] == "pr": self._own_start(key[1], lane)
            for box in lane.values(): box["key"] = f"{key[0]}{key[1]}-{box['role']}-{box['who']}"

    def _own_start(self, pr, lane):
        """The agent that opened a pull request without a handoff still gets a box, or a first round before the fixes."""
        reviews = sorted((r for b in lane.values() if b["role"] == "review" for r in b["rounds"]), key=lambda r: r.start)
        notes = [m for state, m in self.pr_notes.get(pr, ()) if self.letter(m.frm) != "R"]
        author = reviews[0].sender if reviews else self.letter(notes[0].frm) if notes else ""
        if author in ("", "R"):
            return
        first = reviews[0].start if reviews else notes[0].t
        box = lane.get(("work", author))
        if box and box["rounds"][0].start <= first: return
        box = box or lane.setdefault(("work", author), {"role": "work", "who": author, "rounds": []})
        box["own"] = (first, reviews[0].m if reviews else notes[0])

    def _box_for(self, rid, sender, to=()):
        """The box a message of this round shows in: its sender's, else the one of the agent it is written to."""
        r, lane = self.rounds[rid], self.lanes[self.lane_of[rid]]
        for x in (sender, *to, *r.who, "all"):
            if (rid, x) in self.box_of: return self.box_of[rid, x]
            if x in to and ("work", x) in lane: return lane["work", x]
        return None

    # ---- states ----
    def _round_state(self, r, who, merged):
        """(state, label, time it ended or None, message that ended it or None)"""
        if who == "all": end = max(r.ends.values(), key=lambda e: e[0]) if r.ends else None
        else: end = r.ends.get(who)
        if end: return ("changes", "Changes asked for", *end[:2]) if end[2] == "changes" else ("done", "Done", *end[:2])
        if who in r.moved: return "moved", "Moved", None, None
        if r.id in self.resolved: return "done", "Closed by the owner", None, None
        if merged: return "done", "No result posted", None, None
        said = r.said.get(who) or ([m for ms in r.said.values() for m in ms] if who == "all" else [])
        last = max([r.start, *(m.t for m in said)])
        if r.id in self.running_ids.get(who, ()) and self.running.get(who): return "live", "Working", None, None
        if not said and r.id not in self.taken.get(who, ()): return "wait", "Not started", None, None
        if self.now - last <= LIVE_FOR: return "live", "Working", None, None
        parts = [c for c in self.parts.get(r.id, ()) if c.sender == who]
        if any(self._open(c) for c in parts): return "wait", "Waiting on its parts", None, None
        return ("done", "Handed on", None, None) if parts else ("quiet", "Quiet", None, None)

    def _open(self, r):
        return r.id not in self.resolved and any(x not in r.ends and x not in r.moved for x in r.who)

    def _pr_state(self, pr):
        notes = self.pr_notes.get(pr, ())
        if pr in self.verified_merged or any(s == "merged" for s, _ in notes): return "merged"
        for state, _ in reversed(notes):
            if state in ("closed", "failed"): return state
            if state in ("ready", "open"): break
        return ""

    def _superseded(self, pr, lane):
        """A branch has one open pull request at a time, so a newer one from the same author means this one ended."""
        author = next((b["who"] for b in lane.values() if b["role"] == "work"), None)
        return any(key[0] == "pr" and key[1] > pr
                   and next((b["who"] for b in other.values() if b["role"] == "work"), None) == author
                   for key, other in self.lanes.items()) if author else False

    def _describe(self, key, lane, said):
        """Finish one lane: every box's rounds, state and messages, plus the owner's merge box for a pull request."""
        pr = key[1] if key[0] == "pr" else None
        status = self._pr_state(pr) if pr else ""
        over = status in ("merged", "closed") or bool(pr and not status and self._superseded(pr, lane))
        boxes = []
        for b in lane.values():
            rows = []
            if "own" in b:
                at, m = b["own"]
                rows.append({"id": "", "title": "First version", "from": b["who"], "start": self._first_words(b["who"], pr, at),
                             "end": at, "state": "done", "label": "Done", "result": m.id, "step": ""})
            for r in b["rounds"]:
                state, label, end, by = self._round_state(r, b["who"], over)
                rows.append({"id": r.id, "title": self._title(r), "from": r.sender, "start": r.start, "end": end, "state": state,
                             "label": label, "result": by.id if by else "", "step": r.m.fields.get("step", ""),
                             "movedTo": r.moved.get(b["who"], ""), "asked": r.m.id})
            rows.sort(key=lambda x: x["start"])
            last = rows[-1]
            box = {**b, "rows": rows, "state": last["state"], "label": last["label"], "start": rows[0]["start"], "pr": pr}
            self._add_messages(box, said)
            boxes.append(box)
        work = [b for b in boxes if b["role"] == "work"]
        reviews = [b for b in boxes if b["role"] == "review"]
        changed = max([row["start"] for b in work for row in b["rows"] if row["id"]] or [None], key=lambda t: (t is not None, t))
        for b in reviews:
            done = b["rows"][-1]
            if over or b["state"] != "done" or not done["end"]: continue
            asked = next(r for r in b["rounds"] if r.id == done["id"])
            seen = self.by_id[done["result"]].fields.get("commit", "") or asked.m.fields.get("commit", "")
            newer = [m for w in work for m in self._words(w) if m.t > done["end"] and m.fields.get("commit")]
            if (changed and changed > done["end"]) or (seen and any(not _same_commit(m.fields["commit"], seen) for m in newer)):
                b["state"], b["label"] = "stale", "Out of date"
        if pr:
            boxes.append(self._merge_box(pr, status, over, work, reviews))
            self._add_messages(boxes[-1], said)
        return boxes, over

    def _add_messages(self, b, said):
        """Attach a box's messages. An open question decides its state: the owner's to answer, or its agent's."""
        b["msgs"] = sorted(said.get(b["key"], []), key=lambda x: x[0].t)
        b["new"] = self._new([m for m, _ in b["msgs"]])
        waits = [(m, self.waiting[m.id]) for m, _ in b["msgs"] if m.id in self.waiting]
        b["asks"] = [m.id for m, w in waits if "R" in w and self.letter(m.frm) != "R"]
        b["waitingOn"] = sorted({x for m, w in waits for x in w if x != "R" and self.letter(m.frm) == b["who"]})
        if b["asks"]: b["state"], b["label"] = "you", "Asks you"
        elif any(b["who"] in w for _, w in waits) and b["state"] != "live": b["state"], b["label"] = "wait", "Has a question"

    def _words(self, box):
        return [m for r in box["rounds"] for m in r.said.get(box["who"], [])]

    def _first_words(self, who, pr, at):
        found = [m.t for m in self.msgs if self.letter(m.frm) == who and self.pr_home.get(m.id) == pr and m.t < at]
        return min(found, default=at)

    def _merge_box(self, pr, status, over, work, reviews):
        notes = [m for _, m in self.pr_notes.get(pr, ())]
        latest = max([row["end"] or row["start"] for b in work + reviews for row in b["rows"]] + [m.t for m in notes])
        state, label, why, old = "wait", "Waiting", "", self.now - latest > DECIDE_WITHIN
        if status == "merged": state, label = "done", "Merged"
        elif status == "closed": state, label = "done", "Closed without merging"
        elif over: state, label, why = "done", "Finished", "A newer pull request came from the same branch."
        elif status == "failed": state, label, why = "changes", "Checks failed", "The last report says its checks failed."
        elif any(b["state"] == "you" for b in work + reviews): why = "A question about it waits for your answer."
        elif any(b["state"] in ("live", "wait", "quiet") for b in work): why = "Work on it is still open."
        elif not reviews: why = "Nobody has been asked to review it."
        elif any(b["state"] in ("live", "wait", "quiet") for b in reviews): why = "A review is still open."
        elif any(b["state"] == "changes" for b in reviews): why = "The reviewer asked for changes."
        elif any(b["state"] == "stale" for b in reviews): why = "It changed after its review."
        elif old: why = "Reviewed, but no merge was recorded."
        elif self.checking: label, why = "Checking", "Its reviews are finished. Checking on GitHub whether it is already merged."
        else: state, label, why = "you", "Ready for you", "Its reviews are finished and nothing on it is open."
        merged = next((m for s, m in reversed(self.pr_notes.get(pr, ())) if s in ("merged", "closed")), None)
        return {"role": "merge", "who": "R", "rounds": [], "rows": [], "state": state, "label": label, "why": why, "pr": pr, "old": old,
                "start": merged.t if merged else latest, "key": f"pr{pr}-merge-R", "notes": notes}

    def _title(self, r):
        line = text_of(r.m)
        lead = _LEAD.match(line)
        if lead and lead[1] in self.by_id: line = text_of(self.by_id[lead[1]])
        return line

    # ---- lanes -> runs ----
    def _build_runs(self):
        up = {k: k for k in self.lanes}

        def find(k):
            while up[k] != k: up[k] = up[up[k]]; k = up[k]
            return k
        topics = {}
        self.cross = []
        for r in self.rounds.values():
            k = self.lane_of[r.id]
            for source in (self.lane_of.get(r.parent), ("pr", r.base_pr)):
                if source in self.lanes and source != k:
                    up[find(k)] = find(source); self.cross.append((source, k, r))
            topic = r.m.topic.strip().lower()
            if topic not in GENERIC_TOPICS:
                if topic in topics: up[find(k)] = find(topics[topic])
                else: topics[topic] = k
        self.topic_lane = topics
        self.runs = {}
        for k in self.lanes: self.runs.setdefault(find(k), []).append(k)
        self.run_of = {k: root for root, keys in self.runs.items() for k in keys}

    # ---- output ----
    def _messages(self):
        """box key -> its messages, and lane -> messages that only name its pull request."""
        found, spare = {}, {}
        for m in self.msgs:
            rid = self.home.get(m.id)
            box = self._box_for(rid, self.letter(m.frm), self._to(m) if self.letter(m.frm) == "R" else ()) if rid else None
            if box: found.setdefault(box["key"], []).append((m, rid))
            elif m.id in self.pr_home and ("pr", self.pr_home[m.id]) in self.lanes:
                lane = self.lanes["pr", self.pr_home[m.id]]
                own = lane.get(("work", self.letter(m.frm))) or next((b for b in lane.values() if b["role"] == "work"), None)
                if any(m is n for _, n in self.pr_notes.get(self.pr_home[m.id], ())) or not own:
                    found.setdefault(f"pr{self.pr_home[m.id]}-merge-R", []).append((m, ""))
                else:
                    before = [r for r in own["rounds"] if r.start <= m.t]
                    found.setdefault(own["key"], []).append((m, before[-1].id if before else ""))
                    self.guess.add(m.id)
            elif rid is None and m not in self.loose: self.loose.append(m)
        # A note with only a topic goes to its sender's own pull request in that run, when there is just one.
        for m in list(self.loose):
            run = self.run_of.get(self.topic_lane.get(m.topic.strip().lower()))
            own = [b for k in self.runs.get(run, ()) for b in self.lanes[k].values() if "own" in b and b["who"] == self.letter(m.frm)]
            if run and len(own) == 1 and m.t >= own[0]["own"][0]:
                found.setdefault(own[0]["key"], []).append((m, "")); self.guess.add(m.id); self.loose.remove(m)
        return found

    def build(self, run_id="", limit=40, hidden=()):
        """{"runs": [summaries], "run": the selected run in full}. run_id is a run, or any message in it; an unknown one
        selects the first run and "notes" selects none. A run whose messages the owner cleared from the feed is left out
        unless it needs them."""
        said = self._messages()
        runs = [self._run(root, keys, said) for root, keys in self.runs.items()]
        notes = {}
        for m in self.loose:
            lane = self.topic_lane.get(m.topic.strip().lower())
            notes.setdefault(self.run_of[lane] if lane else None, []).append(m)
        for r in runs:
            r["notes"] = [m.id for m in notes.get(r.pop("root"), ())]
            r["count"] += len(r["notes"]); r["new"] += self._new([self.by_id[i] for i in r["notes"]])
            for i in r["notes"]:
                r["updated"] = max(r["updated"], self.by_id[i].t)
        if hidden:
            runs = [r for r in runs if r["state"] == "you" or not r["count"]
                    or r["ids"] - hidden]
        order = {"you": 0, "live": 1}
        runs.sort(key=lambda r: (-order.get(r["state"], 2), r["updated"]), reverse=True)
        runs = [r for n, r in enumerate(runs) if n < limit or run_id == r["id"] or run_id in r["ids"]]
        chosen = next((r for r in runs if r["id"] == run_id), None) or next((r for r in runs if run_id in r["ids"]), None)
        if not chosen and run_id != "notes" and runs: chosen = runs[0]
        full = self._full(chosen) if chosen else None
        summary = [{**{k: r[k] for k in ("id", "title", "state", "prs", "count", "steps", "new")},
                    "updatedAt": self._stamp(r["updated"])} for r in runs]
        loose = [m for m in notes.get(None, ()) if m.id not in hidden]
        return {"runs": summary, "run": full, "looseNotes": [m.id for m in loose][-60:], "looseCount": len(loose),
                "latest": self._stamp(max((m.t for m in self.msgs), default=None))}

    def steps(self):
        """Every run with its boxes in short, newest first: what the All Projects rows are worked out from."""
        said = self._messages()
        runs = sorted((self._run(root, keys, said) for root, keys in self.runs.items()), key=lambda r: r["updated"], reverse=True)
        out = []
        for r in runs:
            rounds = [x for lane in r["lanes"] for b in lane["boxes"] for x in b["rounds"]]
            first = min(rounds, key=lambda x: x.start, default=None)
            out.append({"id": r["id"], "title": r["title"], "asked": self._title(first) if first else r["title"], "state": r["state"],
                        "given": bool(first) and (first.m.kind == "handoff" or first.sender == "R"),
                        "updated": r["updated"], "prs": r["prs"], "steps": r["steps"], "boxes": [
                            {"role": b["role"], "who": b["who"], "title": self._box_title(b), "state": b["state"], "label": b["label"],
                             "pr": b["pr"], "line": self._line(b), "id": next((row["id"] for row in reversed(b["rows"]) if row["id"]), ""),
                             "start": b["rows"][-1]["start"] if b["rows"] else b["start"], "end": b["rows"][-1]["end"] if b["rows"] else None}
                            for lane in r["lanes"] for b in lane["boxes"]]})
        return out

    def _stamp(self, t):
        return t.strftime("%Y-%m-%dT%H:%M:%SZ") if t else ""

    def _new(self, msgs):
        return sum(1 for m in msgs if self.seen and m.t > self.seen and self.letter(m.frm) != "R")

    def _run(self, root, keys, said):
        lanes = []
        for k in keys:
            boxes, over = self._describe(k, self.lanes[k], said)
            boxes.sort(key=lambda b: (RANK[b["role"]], b["state"] == "moved", b["start"]))
            lanes.append({"key": k, "boxes": boxes, "over": over, "start": min(b["start"] for b in boxes)})
        lanes.sort(key=lambda lane: lane["start"])
        every = [b for lane in lanes for b in lane["boxes"]]
        rounds = [r for b in every for r in b["rounds"]]
        states = {b["state"] for b in every if not (b["role"] == "merge" and b["state"] == "wait" and b["old"])}
        state = "you" if "you" in states else "live" if "live" in states else "done" if states <= {"done", "moved"} else "open"
        topics = Counter(t for r in rounds if (t := r.m.topic.strip().lower()) not in GENERIC_TOPICS)
        first = min(rounds, key=lambda r: r.start, default=None)
        prs = sorted(lane["key"][1] for lane in lanes if lane["key"][0] == "pr")
        title = topics.most_common(1)[0][0].replace("-", " ").replace("_", " ") if topics else \
            self._title(first) if first else f"PR {prs[0]}"
        times = [m.t for b in every for m, _ in b["msgs"]]
        ids = {r.id for r in rounds} | {m.id for b in every for m, _ in b["msgs"]}
        return {"root": root, "id": first.id if first else f"PR{prs[0]}", "title": title[:1].upper() + title[1:160], "state": state,
                "prs": prs, "count": len(times), "steps": len(every), "new": sum(b["new"] for b in every), "lanes": lanes, "ids": ids,
                "updated": max(times, default=lanes[-1]["start"])}

    def _full(self, run):
        lanes = run["lanes"]
        edges = self._edges(lanes)
        col = {}

        def place(key):
            if key not in col: col[key] = max((place(a) + 1 for a, b in edges if b == key), default=0)
            return col[key]
        for lane in lanes:
            for b in lane["boxes"]: place(b["key"])
        lanes = sorted(lanes, key=lambda lane: (min(col[b["key"]] for b in lane["boxes"]), lane["start"]))
        out, messages = [], []
        claimed = self._claims(lanes)
        for lane in lanes:
            kind, value = lane["key"]
            boxes, used = [], Counter()
            for b in lane["boxes"]:
                c = col[b["key"]]
                for m, rid in b["msgs"]:
                    messages.append({"id": m.id, "box": b["key"], "round": rid or "", "guess": m.id in self.guess})
                known = {m.id for m, _ in b["msgs"]}
                for row in b["rows"]:      # the request that opened a round, and a shared one in each of its boxes
                    if row["id"] and row["id"] not in known:
                        messages.append({"id": row["id"], "box": b["key"], "round": row["id"], "guess": False})
                boxes.append({"key": b["key"], "role": b["role"], "who": b["who"], "title": self._box_title(b), "state": b["state"],
                              "label": b["label"], "line": self._line(b), "why": b.get("why", ""), "pr": b["pr"], "col": c, "row": used[c],
                              "new": b["new"], "count": len(b["msgs"]), "asks": b["asks"], "waitingOn": b["waitingOn"],
                              "claims": claimed.get(b["key"], []), "commit": self._commit(b),
                              "rounds": [{**row, "start": self._stamp(row["start"]), "end": self._stamp(row["end"])} for row in b["rows"]]})
                used[c] += 1
            out.append({"key": f"{kind}{value}", "pr": value if kind == "pr" else None, "over": lane["over"], "boxes": boxes,
                        "branch": self._branch(lane), "height": max(used.values())})
        return {**{k: run[k] for k in ("id", "title", "state", "prs", "count", "steps", "new", "notes")},
                "updatedAt": self._stamp(run["updated"]), "lanes": out, "edges": [list(e) for e in edges], "messages": messages}

    def _box_title(self, b):
        if b["role"] == "merge": return f"Merge PR {b['pr']}"
        step = next((row["step"] for row in reversed(b["rows"]) if row["step"]), "")
        if step: return step
        if b["role"] == "review": return f"Review PR {b['pr']}" if b["pr"] else "Review"
        first = next((row for row in b["rows"] if row["id"]), None)
        return f"Work on PR {b['pr']}" if "own" in b or not first else first["title"]

    def _line(self, b):
        """The sentence on the box: the newest news from its agent, else what was asked."""
        if b["role"] == "merge": return b["why"] or b["label"]
        last = b["rows"][-1]
        if b["asks"]: return text_of(self.by_id[b["asks"][-1]])
        if last["state"] == "moved": return "Moved to someone else"
        mine = [m for m, _ in b["msgs"] if self.letter(m.frm) == b["who"] and m.t >= last["start"]]
        if last["result"] and last["result"] in self.by_id: return text_of(self.by_id[last["result"]])
        return text_of(mine[-1]) if mine else last["title"]

    def _commit(self, b):
        return next((m.fields["commit"] for m, _ in reversed(b["msgs"]) if m.fields.get("commit")), "")

    def _branch(self, lane):
        author = next((b["who"] for b in lane["boxes"] if b["role"] == "work"), "")
        own = [m.fields["branch"] for b in lane["boxes"] for m, _ in b["msgs"]
               if m.fields.get("branch") and self.letter(m.frm) == author]
        return own[-1] if own else self.branches.get(author, "") if lane["key"][0] == "pr" else ""

    def _claims(self, lanes):
        """A claim shows on its owner's newest open work in this run."""
        out = {}
        for c in self.claims:
            mine = [b for lane in lanes for b in lane["boxes"] if b["who"] == c.get("ownerLetter") and b["role"] == "work"
                    and b["state"] in ("live", "quiet", "you", "wait")]
            if mine: out.setdefault(max(mine, key=lambda b: b["rows"][-1]["start"])["key"], []).append(c.get("slug", ""))
        return out

    def _edges(self, lanes):
        """Arrows inside each lane, then between lanes. One that would close a circle is left out."""
        edges = []
        for lane in lanes:
            every = [b for b in lane["boxes"] if b["role"] in ("ask", "work")]
            steps = [b for b in every if b["state"] != "moved"] or every
            reviews = [b for b in lane["boxes"] if b["role"] == "review"]
            merge = [b for b in lane["boxes"] if b["role"] == "merge"]
            groups = []           # one request sent to several agents is a branch, not a queue
            for b in steps:
                if groups and b["rows"][0]["id"] and b["rows"][0]["id"] == groups[-1][0]["rows"][0]["id"]: groups[-1].append(b)
                else: groups.append([b])
            edges += [(a["key"], b["key"]) for one, two in zip(groups, groups[1:]) for a in one for b in two]
            last = groups[-1] if groups else []
            edges += [(a["key"], b["key"]) for a in last for b in reviews]
            for b in every:       # work that moved leads to its new owner, or hangs off as a side branch nothing waits on
                if b in steps: continue
                earlier = [x for x in steps if x["start"] < b["start"]]
                edges.append((earlier[-1]["key"], b["key"]) if earlier else (b["key"], steps[0]["key"]))
            edges += [(b["key"], m["key"]) for m in merge for b in (reviews or last)]

        def reaches(a, b):
            pending, seen = [a], set()
            while pending:
                k = pending.pop()
                if k == b: return True
                if k not in seen: seen.add(k); pending += [y for x, y in edges if x == k]
            return False
        first = {lane["key"]: lane["boxes"][0] for lane in lanes}
        by_key = {lane["key"]: lane for lane in lanes}
        joined = set()
        for source, target, r in sorted(self.cross, key=lambda c: c[2].start):
            if source not in by_key or target not in by_key or (source, target) in joined: continue
            boxes = [b for b in by_key[source]["boxes"] if b["role"] in ("ask", "work")] or by_key[source]["boxes"][:1]
            a, b = self._box_for(r.parent, r.sender) if self.lane_of.get(r.parent) == source else None, first[target]["key"]
            a = a["key"] if a and a["role"] in ("ask", "work") else boxes[0]["key"]
            if (target, source) not in joined and not reaches(b, a):
                edges.append((a, b)); joined.add((source, target))
        return edges
