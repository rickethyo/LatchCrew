import json
from pathlib import Path
import threading
import time
import unittest

from core.work_stages import StageCache, Subject, resolve, unknown


class WorkStagesTests(unittest.TestCase):
    def setUp(self):
        self.path = str(Path(__file__).resolve().parent)
        self.repo = "example/sample"
        self.work, self.squash, self.main, self.early, self.tag, self.peeled = (
            c * 40 for c in "abcdef"
        )
        self.subject = Subject(self.path, self.repo, 4, self.work)
        self.pr = {"state": "MERGED", "baseRefName": "main", "headRefOid": self.work,
                   "mergeCommit": {"oid": self.squash}, "commits": [{"oid": self.work}]}
        self.refs = (f"ref: refs/heads/main\tHEAD\n{self.main}\tHEAD\n"
                     f"{self.early}\trefs/tags/v1.0.0\n{self.tag}\trefs/tags/v2.0.0\n"
                     f"{self.peeled}\trefs/tags/v2.0.0^{{}}\n{self.main}\trefs/tags/v3.0.0")
        self.releases = [
            self.release("v3.0.0", "04"),
            self.release("v2.0.0", "03"),
            self.release("v1.0.0", "01"),
            self.release("v0.9.0", "01", draft=True),
            self.release("v0.9.1", "01", prerelease=True),
            self.release("v1.5.0", "02", assets=[{"name": "Sample-Setup.exe", "state": "uploaded"},
                                                 {"name": "Sample-Setup.exe.sha256", "state": "new"}]),
        ]
        self.ancestry = {(self.squash, self.main): 0, (self.squash, self.early): 1,
                         (self.squash, self.peeled): 0}
        self.calls = []

    def release(self, tag, day, **fields):
        return {"tag_name": tag, "published_at": f"2026-01-{day}T01:00:00Z", "draft": False,
                "prerelease": False, "assets": [{"name": "Sample-Setup.exe", "state": "uploaded"},
                                                 {"name": "Sample-Setup.exe.sha256", "state": "uploaded"}], **fields}

    def run_command(self, path, program, *args):
        self.assertEqual(path, self.path)
        self.calls.append((program, *args))
        if program == "gh":
            response = self.pr if args[0] == "pr" else [self.releases]
            return (1, "") if response is None else (0, json.dumps(response))
        if args == ("rev-parse", "--is-shallow-repository"):
            return 0, "false"
        if args == ("remote", "get-url", "origin"):
            return 0, f"https://github.com/{self.repo}.git"
        if args[0] == "ls-remote":
            return (1, "") if self.refs is None else (0, self.refs)
        if args[0] == "merge-base":
            return self.ancestry.get(tuple(args[2:]), 128), ""
        self.fail(f"unexpected git command {args!r}")

    def resolve(self):
        return resolve([self.subject], self.run_command).get(self.subject, unknown())

    def test_squash_and_first_eligible_release_use_verified_ancestry(self):
        result = self.resolve()
        self.assertEqual((result["merged"], result["released"]), ("verified", "verified"))
        self.assertEqual(result["integrationSha"], self.squash)
        self.assertEqual(result["release"], {"tag": "v2.0.0", "version": "2.0.0",
                                             "publishedAt": "2026-01-03T01:00:00Z"})
        self.assertNotIn(("git", "merge-base", "--is-ancestor", self.squash, self.tag), self.calls)

    def test_merged_pr_needs_the_cited_commit_and_the_default_branch(self):
        for field, value in (("commits", []), ("baseRefName", "develop"), ("state", "OPEN")):
            with self.subTest(field=field):
                saved, self.pr[field] = self.pr[field], value
                self.assertEqual(self.resolve()["merged"], "unknown")
                self.pr[field] = saved
        self.ancestry[self.squash, self.main] = 1
        self.assertEqual(self.resolve()["merged"], "unknown")

    def test_release_stays_unknown_if_an_earlier_tag_cannot_be_checked(self):
        del self.ancestry[self.squash, self.early]
        result = self.resolve()
        self.assertEqual((result["merged"], result["released"]), ("verified", "unknown"))

    def test_direct_commit_uses_its_own_ancestry_and_needs_online_refs(self):
        self.subject = Subject(self.path, self.repo, None, self.work)
        self.ancestry[self.work, self.main] = 0
        self.assertEqual(self.resolve()["integrationSha"], self.work)
        self.assertFalse(any(call[:2] == ("gh", "pr") for call in self.calls))
        self.refs = None
        self.assertEqual(self.resolve(), unknown())

    def test_a_pull_lookup_is_shared_across_revisions(self):
        later = Subject(self.path, self.repo, self.subject.pr, "1" * 40)
        result = resolve([self.subject, later], self.run_command)
        self.assertEqual(result[self.subject]["merged"], "verified")
        self.assertEqual(result[later]["merged"], "unknown")
        self.assertEqual(sum(call[:2] == ("gh", "pr") for call in self.calls), 1)


class StageCacheTests(unittest.TestCase):
    def test_poll_never_waits_on_online_io_and_expired_results_cannot_advance_stage(self):
        started = threading.Event()
        allow_finish = threading.Event()
        key = Subject("project", "example/sample", 4, "a" * 40)
        stale = {**unknown("2026-01-01T00:00:00Z"), "prHeadSha": "b" * 40}
        result = {key: {**stale, "merged": "verified", "source": "online"}}
        now = 0

        def resolve_work(_):
            started.set()
            allow_finish.wait(5)
            return result

        cache = StageCache(resolve_work, ttl=10, clock=lambda: now)
        self.assertEqual(cache.read([key])[key], unknown())
        self.assertTrue(started.wait(5))
        self.assertEqual(cache.read([key])[key], unknown())
        allow_finish.set()
        for _ in range(100):
            if cache.read([key])[key]["merged"] == "verified":
                break
            time.sleep(0.01)
        else:
            self.fail("verification worker did not publish its result")

        result = {}
        now = 11
        self.assertEqual(cache.read([key])[key], stale)
