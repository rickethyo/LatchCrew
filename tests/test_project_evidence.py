"""Project facts with synthetic messages and Git/GitHub responses."""
import json
from pathlib import Path
import threading
import time
from types import SimpleNamespace
import unittest

from core.project_evidence import ProjectEvidence, resolve, running_places


NOW = "2026-01-01T10:00:00Z"
HEAD = "a" * 40
OLDER_MERGE = "b" * 40
NESTED = "c" * 40
DEPLOYED = "d" * 40
MISSING = "1234567"
URL = "https://github.com/ann/demo"
PATH = str(Path.cwd() / "sample checkout")
LINKED = str(Path.cwd() / "linked checkout")
PROJECT = {"id": "demo", "path": PATH, "remote": URL + ".git", "baseBranch": "stable"}


class RunningPlacesTests(unittest.TestCase):
    def test_latest_deployment_and_removal_are_scoped_and_normalized(self):
        def message(mid, minute, where, project="demo", kind="fyi", **fields):
            return SimpleNamespace(id=mid, when=f"2026-01-01 10:{minute:02d}:00Z", frm="Ann", kind=kind,
                                   fields={"runs-on": where, "project": project, **fields})

        messages = [
            message("A7", 7, " TEST  VM "),
            message("A2", 2, "Test VM", commit=DEPLOYED),
            message("A1", 1, "Bench", commit=OLDER_MERGE),
            message("A6", 6, "bench", version="1.2"),
            message("A8", 8, "bench", project="elsewhere"),
            message("A5", 5, "Lab", commit=HEAD, version="1.3"),
            message("A9", 9, "Lab", kind="handoff"),
        ]
        self.assertEqual(running_places(messages, "demo"), [
            {"where": "bench", "commit": "", "version": "1.2", "at": "2026-01-01T10:06:00Z", "by": "Ann", "id": "A6"},
            {"where": "Lab", "commit": HEAD, "version": "1.3", "at": "2026-01-01T10:05:00Z", "by": "Ann", "id": "A5"},
        ])


class ResolverTests(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.rollup = {"state": "SUCCESS", "contexts": {"totalCount": 2}}
        self.latest = {"tagName": "v1.2.0", "publishedAt": NOW, "url": URL + "/releases/tag/v1.2.0",
                       "isDraft": False, "isPrerelease": False, "tagCommit": {"oid": OLDER_MERGE}}
        self.comparison = [
            {"status": "ahead", "ahead_by": 3, "base_commit": {"sha": DEPLOYED},
             "commits": [{"sha": OLDER_MERGE}, {"sha": NESTED}]},
            {"commits": [{"sha": HEAD}]},
        ]

    def merged(self, number, commit, base="stable", at=NOW):
        return {"number": number, "title": f"Change {number}", "baseRefName": base, "mergedAt": at,
                "url": f"{URL}/pull/{number}", "mergeCommit": {"oid": commit}}

    def opened(self, number, mergeable="CONFLICTING", review="CHANGES_REQUESTED", rollup=None, draft=False):
        return {"number": number, "title": f"Change {number}", "updatedAt": NOW, "url": f"{URL}/pull/{number}",
                "isDraft": draft, "headRefName": "codex/main", "headRefOid": DEPLOYED, "mergeable": mergeable,
                "reviewDecision": review, "statusCheckRollup": rollup}

    def run_command(self, path, program, *args):
        self.calls.append((path, program, args))
        if program == "git":
            self.assertEqual(args[0], "--no-optional-locks")
            if "worktree" in args:
                self.assertEqual(path, PATH)
                return 0, (f"worktree {PATH}\0HEAD {HEAD}\0branch refs/heads/stable\0\0"
                           f"worktree {LINKED}\0HEAD {OLDER_MERGE}\0detached\0\0")
            self.assertIn("core.fsmonitor=false", args)
            self.assertIn("status", args)
            if path == PATH:
                return 0, f"# branch.oid {HEAD}\0# branch.head stable\0# branch.ab +2 -1\0? draft.txt\0"
            self.assertEqual(path, LINKED)
            return 0, f"# branch.oid {OLDER_MERGE}\0# branch.head (detached)\0"
        self.assertEqual(program, "gh")
        self.assertIsNone(path)
        if args[-1].startswith("repos/ann/demo/compare/"):
            if args[-1] == f"repos/ann/demo/compare/{MISSING}...{HEAD}?per_page=100":
                return 1, json.dumps([{"message": "Not Found", "status": "404"}])
            if args[-1] != f"repos/ann/demo/compare/{DEPLOYED[:7]}...{HEAD}?per_page=100":
                return -1, ""
            self.assertIn("--paginate", args)
            return 0, json.dumps(self.comparison)
        self.assertIn("graphql", args)
        query = next(arg for arg in args if arg.startswith("query="))
        if "latestRelease" in query:
            self.assertIn("ref=refs/heads/stable", args)
            self.assertIn('search=repo:ann/demo is:pr is:merged base:"stable" sort:merged-desc', args)
            data = {
                "repository": {
                    "ref": {"target": {"oid": HEAD, "url": URL + "/commit/" + HEAD, "committedDate": NOW,
                                       "messageHeadline": "Merge changes", "statusCheckRollup": self.rollup}},
                    "latestRelease": self.latest,
                    "open": {"nodes": [self.opened(17)], "pageInfo": {"hasNextPage": True, "endCursor": "next"}},
                },
                "merged": {"nodes": [self.merged(16, HEAD)]},
            }
        elif "after: $cursor" in query:
            self.assertIn("cursor=next", args)
            pending = {"state": "PENDING", "contexts": {"totalCount": 1}}
            data = {"repository": {"open": {
                "nodes": [self.opened(18, "UNKNOWN", "APPROVED", pending, draft=True)],
                "pageInfo": {"hasNextPage": False},
            }}}
        else:
            self.assertIn(f'commit0: object(oid: "{OLDER_MERGE}")', query)
            self.assertIn(f'commit1: object(oid: "{NESTED}")', query)

            def associated(pr):
                return {"associatedPullRequests": {"nodes": [pr], "pageInfo": {"hasNextPage": False}}}

            data = {"repository": {
                "commit0": associated(self.merged(14, OLDER_MERGE, at="2026-01-01T09:00:00Z")),
                "commit1": associated(self.merged(15, NESTED, base="claude/main")),
            }}
        return 0, json.dumps({"data": data})

    def test_github_facts_and_comparison_count_only_base_branch_pulls(self):
        facts = resolve(PROJECT, [DEPLOYED[:7], HEAD], self.run_command)
        self.assertEqual(facts["problem"], "")
        self.assertRegex(facts["checkedAt"], r"^\d{4}-\d{2}-\d{2}T\d\d:\d\d:\d\dZ$")
        self.assertEqual(facts["head"], {"commit": HEAD, "at": NOW, "subject": "Merge changes"})
        self.assertEqual(facts["checks"]["state"], "pass")
        self.assertEqual([pr["pr"] for pr in facts["merged"]], [16])
        self.assertEqual([(pr["pr"], pr["conflict"], pr["review"], pr["checks"]["state"], pr["draft"])
                          for pr in facts["open"]],
                         [(17, True, "changes", "none", False), (18, None, "approved", "running", True)])
        self.assertEqual(facts["release"], {"version": "1.2.0", "tag": "v1.2.0", "at": NOW, "commit": OLDER_MERGE,
                                            "url": self.latest["url"]})
        self.assertEqual(facts["commits"], {
            DEPLOYED[:7]: {"state": "behind", "pulls": [16, 14], "count": 3},
            HEAD: {"state": "current", "pulls": [], "count": 0},
        })
        self.assertEqual(facts["checkouts"], [
            {"branch": "stable", "commit": HEAD, "dirty": True, "ahead": 2, "behind": 1},
            {"branch": "", "commit": OLDER_MERGE, "dirty": False, "ahead": None, "behind": None},
        ])

    def test_unknown_commit_does_not_prevent_a_completed_check(self):
        self.comparison[0]["status"] = "diverged"
        self.rollup["state"] = "FAILURE"
        self.latest["isPrerelease"] = True
        facts = resolve(PROJECT, [DEPLOYED[:7], MISSING], self.run_command)
        self.assertEqual(facts["checks"]["state"], "fail")
        self.assertIsNone(facts["release"])
        self.assertEqual(facts["commits"][DEPLOYED[:7]]["state"], "diverged")
        self.assertEqual(facts["commits"][MISSING], {"state": "unknown", "pulls": [], "count": None})
        self.assertEqual(facts["problem"], "")
        self.assertTrue(facts["checkedAt"])

    def test_connection_failure_prevents_a_completed_check(self):
        facts = resolve(PROJECT, [DEPLOYED[:7], "7654321"], self.run_command)
        self.assertEqual(facts["commits"][DEPLOYED[:7]]["state"], "behind")
        self.assertNotIn("7654321", facts["commits"])
        self.assertIn("running commits", facts["problem"])
        self.assertNotIn("checkedAt", facts)

    def test_incomplete_comparison_prevents_a_completed_check(self):
        self.comparison.pop()
        facts = resolve(PROJECT, [DEPLOYED[:7]], self.run_command)
        self.assertEqual(facts["commits"], {})
        self.assertIn("running commits", facts["problem"])
        self.assertNotIn("checkedAt", facts)

    def test_project_without_github_only_reads_local_checkouts(self):
        facts = resolve({**PROJECT, "remote": ""}, [DEPLOYED], self.run_command)
        self.assertFalse(facts["github"])
        self.assertEqual(facts["problem"], "")
        self.assertEqual(len(facts["checkouts"]), 2)
        self.assertTrue(all(program == "git" for _, program, _ in self.calls))


class CacheTests(unittest.TestCase):
    def wait_until(self, condition):
        deadline = time.monotonic() + 5
        while not condition():
            if time.monotonic() >= deadline:
                self.fail("Project refresh did not reach the expected state")
            time.sleep(0.01)

    def test_ttl_force_and_failures_preserve_previous_evidence_and_timestamp(self):
        now = 0
        known = {"state": "current", "pulls": [], "count": 0}
        fresh = {"checkedAt": NOW, "problem": "", "head": {"commit": HEAD}, "commits": {HEAD: known}}
        calls = []

        def resolver(project, commits):
            calls.append((project["id"], commits))
            if len(calls) == 3:
                raise RuntimeError("offline")
            return fresh

        cache = ProjectEvidence(resolver, ttl=10, clock=lambda: now)
        projects, requested = [PROJECT], {"demo": [HEAD]}
        self.assertEqual(cache.read(projects, requested)["demo"]["commits"][HEAD]["state"], "unknown")
        self.wait_until(lambda: not cache.running())
        self.assertEqual(cache.read(projects, requested)["demo"]["checkedAt"], NOW)
        self.assertEqual(len(calls), 1)

        now = 11
        fresh = {"problem": "Could not check running commits.", "commits": {}, "checkedAt": "new"}
        self.assertEqual(cache.read(projects, requested)["demo"]["commits"][HEAD], known)
        self.wait_until(lambda: not cache.running())
        stale = cache.read(projects, requested)["demo"]
        self.assertEqual(stale["problem"], fresh["problem"])
        self.assertEqual(stale["checkedAt"], NOW)
        self.assertEqual(stale["head"], {"commit": HEAD})
        self.assertEqual(stale["commits"][HEAD], known)
        self.assertEqual(len(calls), 2)

        cache.read(projects, requested, force=True)
        self.wait_until(lambda: not cache.running())
        self.assertEqual(cache.read(projects, requested)["demo"]["problem"], "Could not check project evidence.")
        self.assertEqual(len(calls), 3)

        requested = {"demo": [DEPLOYED]}
        self.assertEqual(cache.read(projects, requested)["demo"]["commits"],
                         {DEPLOYED: {"state": "unknown", "pulls": [], "count": None}})
        self.wait_until(lambda: not cache.running())
        self.assertEqual(calls[-1], ("demo", (DEPLOYED,)))

    def test_slow_project_does_not_block_other_project_results_or_start_duplicate_work(self):
        slow = threading.Event()
        release = threading.Event()
        self.addCleanup(release.set)
        calls = []

        def resolver(project, _):
            calls.append(project["id"])
            if project["id"] == "demo":
                slow.set()
                release.wait(5)
            return {"checkedAt": NOW}

        cache = ProjectEvidence(resolver)
        projects = [PROJECT, {**PROJECT, "id": "other"}]
        cache.read(projects, {})
        self.assertTrue(slow.wait(5))
        self.wait_until(lambda: cache.read(projects, {})["other"]["checkedAt"] == NOW)
        self.assertTrue(cache.running())
        self.assertEqual(cache.read(projects, {}, force=True)["demo"]["checkedAt"], "")
        self.assertCountEqual(calls, ["demo", "other"])
        release.set()
        self.wait_until(lambda: not cache.running())
        self.assertEqual(cache.read(projects, {})["demo"]["checkedAt"], NOW)

    def test_comparison_for_previous_head_is_unknown_if_the_head_moves(self):
        fresh = {"checkedAt": NOW, "head": {"commit": HEAD},
                 "commits": {HEAD: {"state": "current", "pulls": [], "count": 0}}}
        cache = ProjectEvidence(lambda *_: fresh)
        cache.read([PROJECT], {"demo": [HEAD]})
        self.wait_until(lambda: not cache.running())
        fresh = {"head": {"commit": OLDER_MERGE}, "problem": "Could not check running commits."}
        cache.read([PROJECT], {"demo": [HEAD]}, force=True)
        self.wait_until(lambda: not cache.running())
        evidence = cache.read([PROJECT], {"demo": [HEAD]})["demo"]
        self.assertEqual(evidence["head"]["commit"], OLDER_MERGE)
        self.assertEqual(evidence["commits"][HEAD]["state"], "unknown")
        self.assertEqual(evidence["checkedAt"], NOW)


if __name__ == "__main__":
    unittest.main()
