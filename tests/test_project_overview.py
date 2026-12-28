"""Rows of the All Projects dashboard, worked out from made-up messages and made-up GitHub facts."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import flow_graph
import project_overview as overview

START = datetime(2026, 1, 5, 9, 0, tzinfo=timezone.utc)
NAMES = {"A": "Ann", "S": "Ben", "G": "Sam", "R": "Owner"}
LETTERS = {name: letter for letter, name in NAMES.items()}
PROJECT = {"id": "p1", "name": "SampleApp", "branches": {"A": "claude/main", "S": "codex/main", "G": "gemini/main"}}
HEAD = "aaaaaaaa11111111"


def at(minutes):
    return (START + timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")


def pull(n, minute, **more):
    return {"pr": n, "title": f"Change {n}", "at": at(minute), "commit": f"{n:08d}", "url": f"https://example.test/pull/{n}", **more}


def opened(n, minute=10, **more):
    return pull(n, minute, **{"branch": "codex/main", "draft": False, "conflict": False, "review": "", **more, "checks": {"state": more.get("checks", "pass"), "url": ""}})


def facts(**more):
    return {"checkedAt": at(60), "problem": "", "github": True, "head": {"commit": HEAD, "at": at(0), "subject": "Merge"},
            "checks": {"state": "pass", "url": ""}, "merged": [], "open": [], "release": None, "checkouts": [], "commits": {}, **more}


class OverviewTests(unittest.TestCase):
    def setUp(self):
        self.msgs, self.waiting = [], {}

    def post(self, frm, to, kind, text, minute, waiting=(), **fields):
        mid = f"{frm}{len(self.msgs) + 1}"
        fields = {k.replace("_", "-"): v for k, v in fields.items()}
        if kind == "handoff": fields.setdefault("work", mid)
        self.msgs.append(SimpleNamespace(id=mid, frm=NAMES[frm], to=[NAMES.get(to, to)], kind=kind, first=text, fields=fields,
                                         re=[], closes=[], topic="", t=START + timedelta(minutes=minute), waiting=list(waiting)))
        return mid

    def row(self, known=None, places=(), saved=None, minute=60, app=None):
        letter = lambda name: LETTERS.get(name, "")
        asks = [m for m in self.msgs if m.waiting]
        graph = flow_graph.Graph(self.msgs, letter, active="ASG", open_asks=asks, now=START + timedelta(minutes=minute),
                                 taken={x: {m.id for m in self.msgs} for x in "ASG"})
        return overview.row(PROJECT, self.msgs, graph.steps(), letter, facts() if known is None else known, list(places), saved, asks,
                            START + timedelta(minutes=minute), app)

    # ---- goal ----
    def test_the_owners_goal_wins_and_is_marked_as_theirs(self):
        self.post("R", "A", "handoff", "Add a theme picker", 0)
        guessed = self.row()["goal"]
        self.assertEqual((guessed["text"], guessed["source"]), ("Add a theme picker", "messages"))
        mine = self.row(saved={"goal": {"text": "Ship the picker", "at": at(5)}})["goal"]
        self.assertEqual((mine["text"], mine["source"]), ("Ship the picker", "you"))

    def test_old_unfinished_work_is_not_the_goal(self):
        self.post("R", "A", "handoff", "Old idea nobody finished", 0)
        new = self.post("R", "S", "handoff", "Write the help page", 3 * 24 * 60)
        self.post("S", "R", "mini", "The help page is done", 3 * 24 * 60 + 20, work=new)
        self.assertEqual(self.row(minute=3 * 24 * 60 + 30)["goal"]["text"], "Write the help page")

    def test_an_agents_question_is_not_a_goal(self):
        self.post("A", "R", "ask", "Which color?", 0, waiting="R")
        self.assertEqual(self.row()["goal"]["text"], "")

    # ---- milestone and tests ----
    def test_the_newest_milestone_wins(self):
        release = {"version": "1.2.0", "tag": "v1.2.0", "at": at(40), "commit": "", "url": ""}
        self.assertEqual(self.row(facts(merged=[pull(4, 30)]))["milestone"]["text"], "PR 4 merged: Change 4")
        self.assertEqual(self.row(facts(merged=[pull(4, 30)], release=release))["milestone"]["text"], "v1.2.0 released")

    def test_a_passed_review_counts_until_its_pull_request_merges(self):
        work = self.post("R", "S", "handoff", "Build it", 0)
        self.post("S", "A", "mini", "Built in PR 4", 10, work=work, pr="4", commit="44444444")
        review = self.post("S", "A", "handoff", "Review PR 4", 11, purpose="review", pr="4", from_work=work, commit="44444444")
        self.post("A", "S", "mini", "No findings", 50, work=review, commit="44444444")
        self.assertEqual(self.row(facts(open=[opened(4)], merged=[pull(3, 5)]))["milestone"]["kind"], "reviewed")
        self.assertEqual(self.row(facts(merged=[pull(4, 40)]))["milestone"]["kind"], "merged")

    def test_a_missing_test_result_is_said_plainly(self):
        self.assertEqual(self.row()["tests"]["text"], "GitHub checks passed on aaaaaaa")
        none = facts(checks={"state": "none", "url": ""})
        self.assertEqual(self.row(none)["tests"]["state"], "none")
        self.post("S", "all", "mini", "Tested", 20, commit="bbbbbbb2", tests="5 pass")
        self.assertEqual(self.row(none)["tests"]["state"], "none")          # another commit
        self.post("S", "all", "mini", "Tested", 21, commit=HEAD[:8], tests="9 pass")
        said = self.row(none)["tests"]
        self.assertEqual((said["state"], said["text"], said["by"]), ("reported", "Tests of aaaaaaa: 9 pass", "S"))

    def test_tests_of_the_pull_request_are_not_shown_as_tests_of_the_merge(self):
        self.post("S", "all", "mini", "Ready", 20, commit="bbbbbbb2", tests="5 pass", pr="4")
        said = self.row(facts(checks={"state": "none", "url": ""}, merged=[pull(4, 30, commit=HEAD)]))["tests"]
        self.assertEqual((said["state"], said["text"]), ("before", "Tests of PR 4 before it merged: 5 pass"))

    # ---- running version ----
    def test_a_merge_does_not_hide_a_missing_deployment(self):
        place = {"where": "Test server", "commit": "ccccccc", "version": "", "at": at(1), "by": "A", "id": "A1"}
        known = facts(merged=[pull(6, 30), pull(5, 20)], commits={"ccccccc": {"state": "behind", "pulls": [6, 5], "count": 9}})
        row = self.row(known, [place])
        self.assertEqual((row["running"][0]["state"], row["running"][0]["text"]), ("behind", "2 pull requests behind"))
        self.assertEqual((row["next"]["kind"], row["next"]["who"], row["next"]["text"]), ("deployment", "R", "Update Test server"))
        self.assertEqual(row["next"]["detail"], "It runs ccccccc without PRs 5 and 6")
        known["commits"]["ccccccc"] = {"state": "current", "pulls": [], "count": 0}
        self.assertIsNone(self.row(known, [place])["next"])

    def test_an_unchecked_place_is_unknown_not_current(self):
        place = {"where": "Test server", "commit": "ccccccc", "version": "", "at": at(1), "by": "A", "id": "A1"}
        row = self.row(facts(commits={"ccccccc": {"state": "unknown", "pulls": [], "count": 0}}), [place])
        self.assertEqual((row["running"][0]["state"], row["next"]), ("unknown", None))
        self.assertEqual(self.row({}, [place])["running"][0]["text"], "Not compared yet")

    def test_a_version_is_compared_with_the_latest_release(self):
        release = {"version": "1.2.0", "tag": "v1.2.0", "at": at(10), "commit": "", "url": ""}
        app = {"where": "This computer", "version": "1.1.0", "source": "app"}
        old = self.row(facts(release=release), app=app)
        self.assertEqual((old["running"][0]["text"], old["next"]["detail"]), ("v1.2.0 is out", "It runs 1.1.0. v1.2.0 is out"))
        new = self.row(facts(release=release, merged=[pull(8, 20), pull(7, 5)]), app={**app, "version": "1.2.0"})
        self.assertEqual((old["release"], new["release"]), ({"tag": "v1.2.0", "old": False}, {"tag": "v1.2.0", "old": True}))
        self.assertEqual((new["running"][0]["state"], new["running"][0]["text"]), ("unreleased", "Latest release, without PR 8"))
        # Merged is not shipped: the release itself is the next step.
        self.assertEqual([(a["kind"], a["text"], a["at"]) for a in new["needs"]], [("deployment", "Publish a release with PR 8", at(20))])
        self.assertEqual(self.row(facts(release=release, merged=[pull(7, 5)]), app={**app, "version": "1.2.0"})["running"][0]["state"], "current")

    def test_an_install_report_is_only_a_hint(self):
        self.post("S", "all", "fyi", "Installed on two tablets", 10, action="install", approved_by="R1")
        only = self.row(facts(merged=[pull(8, 20), pull(7, 5)]))["running"]
        self.assertEqual((only[0]["source"], only[0]["state"], only[0]["pulls"]), ("report", "unknown", [8]))

    # ---- next action ----
    def test_an_open_question_to_the_owner_comes_first(self):
        self.post("S", "R", "ask", "Blue or green?", 5, waiting="R")
        row = self.row(facts(open=[opened(4)]))
        self.assertEqual((row["next"]["text"], row["next"]["kind"], row["next"]["id"]), ("Blue or green?", "decision", "S1"))
        self.assertEqual((row["more"], [n["kind"] for n in row["needs"]]), (1, ["decision", "decision"]))

    def test_who_acts_on_an_open_pull_request(self):
        def nxt(**more):
            n = self.row(facts(open=[opened(4, **more)]))["next"]
            return n["who"], n["text"], n["kind"]
        self.assertEqual(nxt(), ("R", "Review or merge PR 4", "decision"))
        self.assertEqual(nxt(checks="fail"), ("S", "Fix the failing checks of PR 4", ""))
        self.assertEqual(nxt(conflict=True), ("S", "Resolve the conflicts of PR 4 with the main branch", ""))
        self.assertEqual(nxt(checks="running"), ("", "Wait for the checks of PR 4", ""))
        self.assertEqual(nxt(review="approved"), ("R", "Merge PR 4", "approval"))
        self.assertEqual(nxt(draft=True), ("S", "Finish PR 4, still a draft", ""))
        review = self.post("S", "A", "handoff", "Review PR 4", 11, purpose="review", pr="4", commit="00000004")
        self.assertEqual(nxt(), ("A", "Review PR 4", ""))
        self.post("A", "S", "mini", "No findings", 20, work=review, commit="00000004")
        self.assertEqual(nxt(), ("R", "Merge PR 4", "approval"))

    def test_a_pull_request_github_calls_closed_is_not_offered(self):
        review = self.post("S", "A", "handoff", "Review PR 4", 11, purpose="review", pr="4", commit="00000004")
        self.post("A", "S", "mini", "No findings", 20, work=review, commit="00000004")
        self.assertIsNone(self.row(facts())["next"])

    def test_work_in_progress_and_leftovers(self):
        self.post("R", "S", "handoff", "Build it", 50)
        row = self.row()
        self.assertEqual((row["next"]["who"], row["next"]["text"], row["live"], row["needs"]), ("S", "Build it", ["S"], []))
        self.assertIsNone(self.row(minute=8 * 24 * 60)["next"])               # a week later nobody is on it
        left = self.row(facts(checkouts=[{"branch": "gemini/main", "commit": "d", "dirty": False, "ahead": 2, "behind": 0}]), minute=8 * 24 * 60)
        self.assertEqual((left["next"]["who"], left["next"]["text"]), ("G", "Open a pull request for 2 commits on gemini/main"))

    def test_a_waiting_review_says_what_it_is_about(self):
        self.post("S", "A", "handoff", "Look over the picker draft", 50, purpose="review")
        a = self.row()["next"]
        self.assertEqual((a["who"], a["text"]), ("A", "Review"))
        self.assertEqual(a["detail"], "Look over the picker draft")

    # ---- the list on top ----
    def test_failed_checks_on_the_main_branch_are_a_next_action(self):
        row = self.row(facts(checks={"state": "fail", "url": "https://example.test/checks"}))
        self.assertEqual((row["next"]["text"], row["next"]["kind"], row["next"]["url"]),
                         ("Choose who fixes the failed checks on aaaaaaa", "decision", "https://example.test/checks"))
        self.assertEqual(len(row["needs"]), 1)      # nobody has it yet, so the owner must hear of it

    def test_a_pull_request_nobody_is_known_for_comes_to_the_owner(self):
        for problem, text in (({"checks": "fail"}, "Fix the failing checks of PR 4"), ({"conflict": True}, "Resolve the conflicts of PR 4 with the main branch"),
                              ({"review": "changes"}, "Answer the review of PR 4")):
            needs = self.row(facts(open=[opened(4, branch="my-own-branch", **problem)]))["needs"]
            self.assertEqual([(a["kind"], a["text"]) for a in needs], [("decision", text)])

    def test_a_finished_review_with_findings_has_not_passed(self):
        review = self.post("S", "A", "handoff", "Review PR 4", 11, purpose="review", pr="4", commit="00000004")
        self.post("A", "S", "mini", "Review found four issues: a false passed-review milestone and more", 20, work=review, commit="00000004")
        row = self.row(facts(open=[opened(4)], merged=[pull(3, 5)]))
        self.assertEqual((row["milestone"]["kind"], row["next"]["kind"], row["next"]["text"]), ("merged", "decision", "Decide on PR 4 after its review"))
        self.assertIn("found four issues", row["next"]["detail"])

    def test_how_reviews_say_that_they_passed(self):
        said = lambda line: overview.passed({"state": "done", "line": line})
        for line in ("No findings in the requested changes.", "Re-review found no blocking issues; CI passes.", "PR 4 looks good: no blocking findings",
                     "PR 4 approved: the wording matches the code", "Core review passed", "Verified clean in two browsers; 0 open findings.",
                     "PR 4 approved: 295 run, 4 skipped, 0 failed", "No findings; no tests failed"):
            self.assertTrue(said(line), line)
        for line in ("", "Closed", "Core review complete; two notes request two fixes before merge.", "Review complete; one finding sent in a separate handoff.",
                     "Not approved yet", "Identified seven improvements", "Tests failed, otherwise it looks good",
                     "Looks good, but 10 failed", "295 run, 0 failed"):
            self.assertFalse(said(line), line)

    def test_needs_are_sorted_across_projects(self):
        a = {"id": "p1", "name": "One", "needs": [{"kind": "deployment", "at": at(1), "text": "x"}, {"kind": "approval", "at": at(9), "text": "y"}]}
        b = {"id": "p2", "name": "Two", "needs": [{"kind": "decision", "at": at(5), "text": "z"}, {"kind": "approval", "at": at(3), "text": "w"}]}
        self.assertEqual([(n["projectName"], n["text"]) for n in overview.needs([a, b])], [("Two", "z"), ("Two", "w"), ("One", "y"), ("One", "x")])

    def test_a_project_nothing_is_known_about(self):
        row = self.row({})
        self.assertEqual((row["goal"]["text"], row["milestone"]["text"], row["next"], row["running"], row["checkedAt"]), ("", "", None, [], ""))
        self.assertEqual(row["tests"]["state"], "unknown")


if __name__ == "__main__":
    unittest.main()
