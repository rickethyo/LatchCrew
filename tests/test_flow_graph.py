"""The Flow view's data: which run, lane, box and round every message belongs to."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import flow_graph

NAMES = {"A": "Ann", "S": "Ben", "G": "Gemini", "P": "Copilot", "R": "Sam", "D": "Dispatcher"}
LETTER = {v.lower(): k for k, v in NAMES.items()}
START = datetime(2026, 1, 5, 12, 0, tzinfo=timezone.utc)


class Bus:
    """A few messages, one minute apart unless said otherwise."""

    def __init__(self): self.msgs, self.clock, self.count = [], START, 0

    def post(self, who, to, kind, line, re=(), closes=(), topic="-", after=1, **fields):
        self.clock += timedelta(minutes=after); self.count += 1
        mid = f"{who}{self.count}"
        if kind == "handoff": fields.setdefault("work", mid)
        self.msgs.append(SimpleNamespace(
            id=mid, frm=NAMES[who], to=[NAMES.get(x, x) for x in to.split()], kind=kind, first=f"{kind.upper()}: {line}", topic=topic,
            t=self.clock, re=[re] if isinstance(re, str) else list(re), closes=[closes] if isinstance(closes, str) else list(closes),
            fields={k.replace("_", "-"): v for k, v in fields.items() if v}))
        return mid

    def graph(self, waited=0, **kw):
        kw.setdefault("now", self.clock + timedelta(minutes=waited))
        kw.setdefault("active", "ASGP")
        return flow_graph.Graph(self.msgs, lambda name: LETTER.get(str(name).lower(), ""), **kw)

    def run(self, run_id="", waited=0, hidden=(), **kw): return self.graph(waited, **kw).build(run_id, hidden=hidden)


def boxes(result): return {b["key"]: b for lane in result["run"]["lanes"] for b in lane["boxes"]}
def places(result): return {m["id"]: m["box"] for m in result["run"]["messages"]}


class FlowGraphTests(unittest.TestCase):
    def setUp(self): self.bus = Bus(); self.post = self.bus.post

    def pull_request(self):
        """Ann gives Ben work, Ben delivers PR 7 and Gemini passes it."""
        work = self.post("A", "S", "handoff", "Build the picker", topic="picker")
        self.post("S", "A", "mini", "Picker is ready in PR 7", re=work, work=work, pr="7", commit="aaaaaaa")
        review = self.post("S", "G", "handoff", "Review PR 7", purpose="review", pr="7", from_work=work, commit="aaaaaaa")
        self.post("G", "S", "mini", "No findings", re=review, work=review)
        return work, review

    def test_work_review_and_merge_share_the_pull_requests_lane(self):
        work, review = self.pull_request()
        result = self.bus.run()
        self.assertEqual([lane["key"] for lane in result["run"]["lanes"]], ["pr7"])
        self.assertEqual({k: b["col"] for k, b in boxes(result).items()}, {"pr7-work-S": 0, "pr7-review-G": 1, "pr7-merge-R": 2})
        self.assertEqual(result["run"]["edges"], [["pr7-work-S", "pr7-review-G"], ["pr7-review-G", "pr7-merge-R"]])
        self.assertEqual((result["run"]["id"], result["run"]["title"], result["run"]["prs"]), (work, "Picker", [7]))
        self.assertEqual(places(result)[review], "pr7-review-G")

    def test_a_passed_review_makes_the_merge_the_owners_step(self):
        self.pull_request()
        result = self.bus.run()
        self.assertEqual((boxes(result)["pr7-merge-R"]["state"], result["runs"][0]["state"]), ("you", "you"))

    def test_a_merge_is_not_offered_while_github_is_still_being_asked(self):
        self.pull_request()
        result = self.bus.run(checking=True)
        self.assertEqual((boxes(result)["pr7-merge-R"]["label"], result["runs"][0]["state"]), ("Checking", "open"))

    def test_an_old_pull_request_nobody_reported_merged_is_not_offered(self):
        self.pull_request()
        result = self.bus.run(waited=60 * 24 * 4)
        self.assertEqual((boxes(result)["pr7-merge-R"]["why"], result["runs"][0]["state"]),
                         ("Reviewed, but no merge was recorded.", "done"))

    def test_a_new_commit_after_the_review_makes_it_out_of_date(self):
        work, _ = self.pull_request()
        self.post("S", "A", "fyi", "Pushed one more fix", work=work, commit="bbbbbbb")
        found = boxes(self.bus.run())
        self.assertEqual(found["pr7-review-G"]["state"], "stale")
        self.assertEqual((found["pr7-merge-R"]["state"], found["pr7-merge-R"]["why"]), ("wait", "It changed after its review."))

    def test_a_longer_form_of_the_reviewed_commit_is_not_a_change(self):
        work, _ = self.pull_request()
        self.post("S", "A", "fyi", "Still the same commit", work=work, commit="aaaaaaa" + "0" * 33)
        self.assertEqual(boxes(self.bus.run())["pr7-review-G"]["state"], "done")

    def test_fixes_are_another_round_in_the_same_box(self):
        work = self.post("A", "S", "handoff", "Build the picker")
        self.post("S", "A", "mini", "Ready in PR 7", work=work, pr="7")
        review = self.post("S", "G", "handoff", "Review PR 7", purpose="review", pr="7", from_work=work)
        fixes = self.post("G", "S", "handoff", "Two fixes for PR 7", pr="7", from_work=review)
        found = boxes(self.bus.run())
        self.assertEqual([r["id"] for r in found["pr7-work-S"]["rounds"]], [work, fixes])
        self.assertEqual((found["pr7-review-G"]["state"], found["pr7-review-G"]["label"]), ("changes", "Changes asked for"))
        self.assertEqual(found["pr7-merge-R"]["state"], "wait")

    def test_one_handoff_that_leads_to_two_is_a_branch(self):
        first = self.post("R", "A", "handoff", "Add themes")
        one = self.post("A", "S", "handoff", "Colors", from_work=first)
        two = self.post("A", "G", "handoff", "Fonts", from_work=first)
        self.post("S", "A", "mini", "Colors are in PR 8", work=one, pr="8")
        self.post("G", "A", "mini", "Fonts are in PR 9", work=two, pr="9")
        result = self.bus.run()
        self.assertEqual(len(result["runs"]), 1)
        edges = [tuple(e) for e in result["run"]["edges"]]
        source = f"work{first}-work-A"
        self.assertIn((source, "pr8-work-S"), edges); self.assertIn((source, "pr9-work-G"), edges)
        self.assertEqual((boxes(result)["pr8-work-S"]["col"], boxes(result)["pr9-work-G"]["col"]), (1, 1))

    def test_a_pull_request_the_work_builds_on_is_not_its_own_lane(self):
        self.post("A", "G", "handoff", "Review PR 4", purpose="review", pr="4")
        work = self.post("A", "S", "handoff", "Build the parts on top", pr="4", branch="claude/main")
        self.post("S", "A", "mini", "The parts are in PR 5", work=work, pr="5")
        result = self.bus.run(branches={"A": "claude/main", "S": "codex/main"})
        self.assertEqual(places(result)[work], "pr5-work-S")
        self.assertIn(["pr4-work-A", "pr5-work-S"], result["run"]["edges"])

    def test_a_question_for_the_owner_turns_its_box_and_run_amber(self):
        work = self.post("A", "S", "handoff", "Build the picker")
        ask = self.post("S", "R", "ask", "Which color should it be?", work=work)
        waiting = SimpleNamespace(id=ask, waiting=["R"])
        result = self.bus.run(open_asks=[waiting])
        box = boxes(result)[f"work{work}-work-S"]
        self.assertEqual((box["state"], box["asks"], box["line"]), ("you", [ask], "Which color should it be?"))
        self.assertEqual(result["runs"][0]["state"], "you")
        self.assertNotEqual(self.bus.run()["runs"][0]["state"], "you")

    def test_an_open_question_on_a_pull_request_holds_back_its_merge(self):
        work, _ = self.pull_request()
        ask = self.post("S", "R", "ask", "Ship it with the old icon?", work=work)
        found = boxes(self.bus.run(open_asks=[SimpleNamespace(id=ask, waiting=["R"])]))
        self.assertEqual((found["pr7-work-S"]["state"], found["pr7-merge-R"]["state"]), ("you", "wait"))
        self.assertEqual(found["pr7-merge-R"]["why"], "A question about it waits for your answer.")
        asked = self.post("R", "S", "ask", "Which icon is that?", re=work, work=work)
        found = boxes(self.bus.run(open_asks=[SimpleNamespace(id=asked, waiting=["S"])]))
        self.assertEqual((found["pr7-work-S"]["label"], found["pr7-merge-R"]["state"]), ("Has a question", "wait"))

    def test_states_of_open_work(self):
        work = self.post("A", "S", "handoff", "Build the picker")
        key = f"work{work}-work-S"
        self.assertEqual(boxes(self.bus.run())[key]["label"], "Not started")
        self.assertEqual(boxes(self.bus.run(taken={"S": {work}}))[key]["state"], "live")
        self.assertEqual(boxes(self.bus.run(taken={"S": {work}}, waited=45))[key]["state"], "quiet")
        self.assertEqual(boxes(self.bus.run(waited=45, running={"S": True}, running_ids={"S": {work}}))[key]["state"], "live")
        self.assertEqual(boxes(self.bus.run(resolved=[work]))[key]["state"], "done")

    def test_split_work_waits_on_its_parts(self):
        first = self.post("R", "A", "handoff", "Add themes")
        part = self.post("A", "S", "handoff", "Colors", from_work=first)
        key, taken = f"work{first}-work-A", {"A": {first}, "S": {part}}
        self.assertEqual(boxes(self.bus.run(waited=45, taken=taken))[key]["label"], "Waiting on its parts")
        self.post("S", "A", "mini", "Colors are done", work=part)
        self.assertEqual(boxes(self.bus.run(waited=45, taken=taken))[key]["label"], "Handed on")

    def test_work_that_moved_is_a_side_branch(self):
        first = self.post("A", "S", "handoff", "Build the picker")
        moved = self.post("R", "G", "handoff", f"Lead work on {first}", re=first, from_work=first)
        result = self.bus.run()
        found = boxes(result)
        self.assertEqual(found[f"work{first}-work-S"]["state"], "moved")
        self.assertEqual(found[f"work{first}-work-G"]["title"], "Build the picker")
        self.assertEqual(places(result)[moved], f"work{first}-work-G")

    def test_the_owners_reply_shows_in_the_box_of_the_agent_it_is_written_to(self):
        review = self.post("S", "A G", "handoff", "Review PR 7", purpose="review", pr="7")
        self.post("A", "S", "mini", "Fine", work=review); self.post("G", "S", "mini", "Fine too", work=review)
        to_reviewer = self.post("R", "G", "ask", "Did you check the empty list?", re=review, work=review)
        to_author = self.post("R", "S", "ask", "Is this ready?", re=review, work=review)
        found = places(self.bus.run())
        self.assertEqual((found[to_reviewer], found[to_author]), ("pr7-review-G", "pr7-work-S"))

    def test_untagged_messages_are_placed_and_marked_when_inferred(self):
        work = self.post("A", "S", "handoff", "Build the picker", work="")
        self.bus.msgs[-1].fields.clear()
        linked = self.post("S", "A", "fyi", "Started", re=work)
        cited = self.post("G", "A", "fyi", f"{work} overlaps with my claim")
        open_work = self.post("S", "A", "fyi", "Halfway there")
        found = {m["id"]: m for m in self.bus.run()["run"]["messages"]}
        self.assertEqual([(found[i]["round"], found[i]["guess"]) for i in (linked, cited, open_work)],
                         [(work, False), (work, True), (work, True)])

    def test_nothing_is_dropped_and_bookkeeping_stays_out(self):
        self.pull_request()
        stray = self.post("G", "all", "fyi", "I am back online")
        self.post("D", "all", "fyi", "Sync finished", topic="sync")
        closing = self.post("R", "all", "fyi", "Released: A1 Build the picker")
        result = self.bus.run()
        self.assertEqual(result["looseNotes"], [stray])
        self.assertNotIn(closing, places(result))
        shown = set(places(result)) | set(result["looseNotes"]) | set(result["run"]["notes"])
        self.assertEqual(shown, {m.id for m in self.bus.msgs} - {closing, self.bus.msgs[-2].id})
        self.assertEqual((self.bus.run("notes")["run"], result["looseCount"]), (None, 1))

    def test_merged_and_newer_pull_requests_end_a_lane(self):
        self.pull_request()
        merged = self.post("A", "all", "fyi", "PR #7 merged: picker")
        result = self.bus.run()
        self.assertEqual((boxes(result)["pr7-merge-R"]["label"], result["runs"][0]["state"]), ("Merged", "done"))
        self.assertEqual(places(result)[merged], "pr7-merge-R")
        self.bus = Bus(); self.post = self.bus.post
        self.pull_request()
        self.post("S", "G", "handoff", "Review PR 9", purpose="review", pr="9")
        first = next(r["id"] for r in self.bus.run()["runs"] if r["prs"] == [7])
        self.assertEqual(boxes(self.bus.run(first))["pr7-merge-R"]["label"], "Finished")
        self.assertEqual(boxes(self.bus.run(first, merged={7}))["pr7-merge-R"]["label"], "Merged")

    def test_one_note_can_report_several_merges(self):
        self.pull_request()
        self.post("S", "G", "handoff", "Review PR 9", purpose="review", pr="9")
        self.post("R", "all", "fyi", "PRs #7 and #9 are merged. Everyone is level with main.")
        run = self.bus.run()
        for r in run["runs"]:
            for n in r["prs"]: self.assertEqual(boxes(self.bus.run(r["id"]))[f"pr{n}-merge-R"]["label"], "Merged")
        self.assertEqual(sorted(n for r in run["runs"] for n in r["prs"]), [7, 9])
        quiet = Bus(); quiet.post("A", "S", "handoff", "Review PR 7", purpose="review", pr="7")
        quiet.post("A", "all", "fyi", "PR 7 cannot be merged before PR 6")
        self.assertNotEqual(boxes(quiet.run())["pr7-merge-R"]["label"], "Merged")

    def test_new_counts_leave_out_the_owners_own_messages(self):
        work = self.post("A", "S", "handoff", "Build the picker")
        seen = self.bus.clock
        self.post("S", "A", "fyi", "Started", work=work); self.post("R", "S", "fyi", "Thanks", re=work, work=work)
        result = self.bus.run(seen=seen)
        self.assertEqual((result["runs"][0]["new"], boxes(result)[f"work{work}-work-S"]["new"]), (1, 1))
        self.assertEqual(self.bus.run()["runs"][0]["new"], 0)

    def test_claims_show_on_their_owners_open_work(self):
        work = self.post("A", "S", "handoff", "Build the picker")
        result = self.bus.run(claims=[{"ownerLetter": "S", "slug": "picker"}, {"ownerLetter": "G", "slug": "other"}])
        self.assertEqual(boxes(result)[f"work{work}-work-S"]["claims"], ["picker"])

    def test_runs_the_owner_cleared_are_left_out_until_they_ask_something(self):
        work = self.post("A", "S", "handoff", "Old work")
        ask = self.post("S", "R", "ask", "Still wanted?", work=work)
        self.post("A", "G", "handoff", "New work")
        self.assertEqual(len(self.bus.run()["runs"]), 2)
        self.assertEqual([r["title"] for r in self.bus.run(hidden={work, ask})["runs"]], ["New work"])
        waiting = SimpleNamespace(id=ask, waiting=["R"])
        self.assertEqual(len(self.bus.run(hidden={work, ask}, open_asks=[waiting])["runs"]), 2)

    def test_any_message_opens_the_run_it_belongs_to(self):
        work, review = self.pull_request()
        self.post("A", "all", "fyi", "PR #7 merged: picker")
        newer = self.post("A", "G", "handoff", "Something newer")
        self.assertEqual(self.bus.run("no such message")["run"]["id"], newer)
        self.assertEqual(self.bus.run(review)["run"]["id"], work)
        self.assertEqual({r["id"] for r in self.bus.graph().build(review, limit=1)["runs"]}, {newer, work})

    def test_arrows_never_form_a_circle(self):
        one = self.post("A", "S", "handoff", "First, in PR 1", pr="1", topic="loop")
        two = self.post("S", "A", "handoff", "Second, in PR 2", pr="2", from_work=one, topic="loop")
        self.post("A", "S", "handoff", "Third, in PR 1", pr="1", from_work=two, topic="loop")
        edges = self.bus.run()["run"]["edges"]
        reach = {a: {b for x, b in edges if x == a} for a, _ in edges}
        for a in reach:
            pending, seen = list(reach[a]), set()
            while pending:
                k = pending.pop()
                self.assertNotEqual(k, a, edges)
                if k not in seen: seen.add(k); pending += reach.get(k, ())

    def test_no_messages(self):
        self.assertEqual(self.bus.run(), {"runs": [], "run": None, "looseNotes": [], "looseCount": 0, "latest": ""})


if __name__ == "__main__":
    unittest.main()
