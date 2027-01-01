#!/usr/bin/env python3
# /// script
# requires-python = ">=3.12"
# dependencies = []
# ///
"""Offline tests for the land-pr script: a fake gh, and real git in temporary folders."""

import contextlib
import copy
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import types
from pathlib import Path

sys.dont_write_bytecode = True
for stream in (sys.stdout, sys.stderr):
    if hasattr(stream, "reconfigure"):
        stream.reconfigure(encoding="utf-8")

SCRIPT = Path(__file__).resolve().parents[2] / "skills" / "land-pr" / "scripts" / "land.py"
spec = importlib.util.spec_from_file_location("land", SCRIPT)
assert spec and spec.loader
land = importlib.util.module_from_spec(spec)
spec.loader.exec_module(land)

fails = 0
HEAD = "a" * 40
URL = "https://github.com/o/r/pull/7"


def check(name, condition, info: object = ""):
    global fails
    print(("ok   " if condition else "FAIL ") + name + ("" if condition else f"  [{info}]"))
    if not condition:
        fails += 1


def person(login, kind="User"):
    return {"__typename": kind, "login": login}


def thread(login, kind="User", resolved=False, replies=(), more=False):
    comments = [{"url": "https://x.invalid/1", "body": "Please\nfix \x1b[31mthis", "author": author}
                for author in (person(login, kind), *replies)]
    return {"isResolved": resolved, "path": "a.py", "line": 3,
            "comments": {"pageInfo": {"hasNextPage": more}, "nodes": comments}}


def reviews(state, *authors):
    return {"latestOpinionatedReviews": {"pageInfo": {"hasNextPage": False},
                                         "nodes": [{"state": state, "author": a} for a in authors]}}


def check_run(name, status, conclusion, required=True, app=1, when="2026-01-01T00:00:00Z", workflow="CI", number=None):
    return {"name": name, "status": status, "conclusion": conclusion, "isRequired": required, "startedAt": when,
            "completedAt": None, "link": "https://x.invalid/2", "checkSuite": {
                "app": {"databaseId": app}, "workflowRun": {"event": "pull_request", "workflow": {"name": workflow, "databaseId": number or len(workflow)}}}}


class FakeGitHub:
    """Answers the gh calls land.py makes and records merges."""

    def __init__(self):
        self.pull = {
            "number": 7, "url": URL, "title": "Fix it", "state": "OPEN", "isDraft": False, "headRefOid": HEAD,
            "headRefName": "fix", "baseRefName": "main", "isCrossRepository": False, "mergeable": "MERGEABLE",
            "mergeStateStatus": "BLOCKED", "reviewDecision": "REVIEW_REQUIRED", "changedFiles": 1, "additions": 2,
            "deletions": 1, "author": {"login": "me"}, "mergeCommit": None, "reviewRequests": {"pageInfo": {"hasNextPage": False}, "nodes": []},
            "reviewThreads": {"pageInfo": {"hasNextPage": False}, "nodes": []},
            "potentialMergeCommit": {"statusCheckRollup": None}, "baseRef": {"branchProtectionRule": None},
            **reviews("APPROVED"),
        }
        self.repo = {
            "visibility": "PUBLIC", "viewerPermission": "ADMIN", "squashMergeAllowed": True,
            "mergeCommitAllowed": True, "rebaseMergeAllowed": True, "pullRequests": {"nodes": []},
        }
        self.checks = [{"name": "Test", "bucket": "pass", "workflow": "CI", "link": "https://x.invalid/2"}]
        self.rules = [
            {"type": "pull_request", "parameters": {"allowed_merge_methods": ["merge", "squash"]}},
            {"type": "required_status_checks", "parameters": {"required_status_checks": [{"context": "Test"}]}},
        ]
        self.classic = None
        self.classic_error = "Branch not protected (HTTP 404)"
        self.runs = None  # check runs to use instead of the simple list above
        self.more_checks = False
        self.behind = 0
        self.merges = []
        self.on_poll = None
        self.queue = False
        self.commits = {}  # check runs of commits on main; a list of lists is one answer per poll
        self.tip = "b" * 40
        self.relation = "ahead"
        self.annotations = None

    def __call__(self, *args):
        if args[:2] == ("pr", "view"):
            return json.dumps({"url": URL, "state": self.pull["state"], "mergeCommit": self.pull["mergeCommit"]})
        if args[:2] == ("pr", "merge"):
            self.merges.append(args)
            if not self.queue:
                self.pull |= {"state": "MERGED", "mergeCommit": {"oid": "b" * 40}}
            return ""
        if commit := next((a.removeprefix("commit=") for a in args if a.startswith("commit=")), None):
            polls = self.commits[commit]
            nodes = polls.pop(0) if len(polls) > 1 else polls[0]
            page = {"contexts": {"pageInfo": {"hasNextPage": self.more_checks}, "nodes": nodes}} if nodes else None
            return json.dumps({"data": {"repository": {"ref": {"target": {"oid": self.tip}}, "object": {"statusCheckRollup": page}}}})
        if args[:2] == ("api", "graphql"):
            if self.on_poll:
                self.on_poll(self)
            state = {"pass": ("COMPLETED", "SUCCESS"), "fail": ("COMPLETED", "FAILURE"), "pending": ("IN_PROGRESS", None),
                     "cancel": ("COMPLETED", "CANCELLED"), "skipping": ("COMPLETED", "SKIPPED")}
            nodes = self.runs if self.runs is not None else [
                check_run(c["name"], *state[c["bucket"]], required=c["name"] in ("Test", "Old")) for c in self.checks]
            page = {"pageInfo": {"hasNextPage": self.more_checks}, "nodes": nodes}
            pull = copy.deepcopy(self.pull) | {"statusCheckRollup": {"contexts": page} if nodes else None}
            repo = copy.deepcopy(self.repo) | {"pullRequest": pull}
            return json.dumps({"data": {"viewer": {"login": "me"}, "repository": repo}})
        if "/compare/" in args[-1]:
            return json.dumps({"behind_by": self.behind, "status": self.relation})
        if "/rules/branches/" in args[-1]:
            return json.dumps(self.rules)
        if args[-1].endswith("/protection"):
            if self.classic is None:
                raise land.LandError(f"gh api failed: {self.classic_error}")
            return json.dumps(self.classic)
        if args[-1].endswith("/check-runs/22/annotations"):
            if self.annotations is None:
                raise land.LandError("gh api failed: HTTP 403")
            return json.dumps([{"message": self.annotations}])
        raise AssertionError(args)


def call(hub, *args):
    land.gh = hub
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        code = land.main([*args])
    return code, out.getvalue()


def attempt(name, code, text, *flags, pull=None, repo=None, **fields):
    """Try to merge a PR with these differences from a ready one; it must not merge unless code is 0."""
    hub = FakeGitHub()
    hub.pull |= pull or {}
    hub.repo |= repo or {}
    for key, value in fields.items():
        setattr(hub, key, value)
    got, out = call(hub, "merge", "7", "--head", HEAD, "--base", "main", "--interval", "0", *flags)
    check(name, got == code and text in out and bool(hub.merges) == (code == 0), (got, out, hub.merges))
    return hub, out


def test_gate():
    hub, _ = attempt("only the approval is missing: merged with --admin", 0, "merged (squash, admin)", "--admin")
    check("the merge is pinned to the reviewed commit",
          hub.merges[0][3:] == ("--squash", "--match-head-commit", HEAD, "--admin"), hub.merges)
    hub, _ = attempt("an approved PR merges", 0, "merged (squash)", "--admin",
                     pull={"reviewDecision": "APPROVED", "mergeStateStatus": "CLEAN"})
    check("--admin is left out when it is not needed", "--admin" not in hub.merges[0], hub.merges)
    attempt("no --admin: the missing approval blocks", 1, "an approving review is required")
    attempt("not an admin", 1, "you are not an admin", "--admin", repo={"viewerPermission": "WRITE"})
    attempt("a new commit after the review", 1, "not the reviewed", "--admin", pull={"headRefOid": "c" * 40})
    for bad in ("", HEAD[:7], HEAD[:39]):
        hub = FakeGitHub()
        code, out = call(hub, "merge", "7", "--base", "main", "--admin", "--interval", "0", f"--head={bad}")
        check(f"--head must be the full commit, not {bad!r}", code == 1 and not hub.merges, (code, out))
    attempt("a draft", 1, "is a draft", "--admin", pull={"isDraft": True})
    attempt("a closed PR", 1, "the PR is closed", "--admin", pull={"state": "CLOSED"})
    attempt("a conflict", 1, "conflicts with main", "--admin", pull={"mergeable": "CONFLICTING"})
    attempt("behind the base branch", 1, "behind main", "--admin", pull={"mergeStateStatus": "BEHIND"})
    strict = [{"type": "required_status_checks", "parameters": {
        "strict_required_status_checks_policy": True, "required_status_checks": [{"context": "Test"}]}}]
    attempt("behind while the approval is missing too", 1, "behind main", "--admin", rules=strict, behind=2)
    attempt("up to date under a strict rule", 0, "merged", "--admin", rules=strict)
    attempt("requested changes", 1, "changes requested", "--admin", "--bypass-confirmed",
            pull={"reviewDecision": "CHANGES_REQUESTED"})
    attempt("blocked for an unknown reason", 1, "does not know", "--admin", pull={"reviewDecision": "APPROVED"})
    attempt("mergeability never settles", 8, "still working out", "--admin", pull={"mergeable": "UNKNOWN"})

    def checks(*buckets):
        return [{"name": n, "bucket": b, "workflow": "CI", "link": ""} for n, b in buckets]

    attempt("a failed optional check", 1, "failed checks: Extra", "--admin", checks=checks(("Test", "pass"), ("Extra", "fail")))
    attempt("a cancelled check", 1, "failed checks: Test", "--admin", checks=checks(("Test", "cancel")))
    attempt("a running check", 8, "WAITING Test", "--admin", checks=checks(("Test", "pending")))
    attempt("a required check that never started", 8, "Test (required, not started)", "--admin", checks=checks(("Other", "pass")))
    attempt("another app's check with a required name", 8, "Test (required, not started)", "--admin",
            runs=[check_run("Test", "COMPLETED", "SUCCESS", required=False, app=2)])
    failed = check_run("Test", "COMPLETED", "FAILURE")
    attempt("another app's newer pass does not hide a failed check", 1, "failed checks: Test", "--admin",
            runs=[failed, check_run("Test", "COMPLETED", "SUCCESS", required=False, app=2, when="2026-01-02T00:00:00Z")])
    attempt("a newer run of the same check counts", 0, "merged", "--admin",
            runs=[check_run("Test", "COMPLETED", "SUCCESS", when="2026-01-02T00:00:00Z"), failed])
    attempt("the same name in another workflow does not hide a failure", 1, "failed checks: Extra", "--admin",
            runs=[check_run("Test", "COMPLETED", "SUCCESS"), check_run("Extra", "COMPLETED", "FAILURE", required=False),
                  check_run("Extra", "COMPLETED", "SUCCESS", required=False, workflow="Other", when="2026-01-02T00:00:00Z")])
    attempt("a cancelled run without times does not hide its rerun", 0, "merged", "--admin",
            runs=[check_run("Test", "COMPLETED", "SUCCESS"), check_run("Test", "COMPLETED", "CANCELLED", when=None)])
    both = [{"type": "required_status_checks", "parameters": {
        "required_status_checks": [{"context": "Test", "integration_id": 1}, {"context": "Test", "integration_id": 2}]}}]
    attempt("the same name required from two apps", 8, "Test (required, not started)", "--admin", rules=both)
    attempt("reported by both apps", 0, "merged", "--admin", rules=both,
            runs=[check_run("Test", "COMPLETED", "SUCCESS", app=1), check_run("Test", "COMPLETED", "SUCCESS", app=2)])
    attempt("required deployments stop --admin", 1, "required_deployments", "--admin",
            pull={"baseRef": {"branchProtectionRule": {"requiresDeployments": True}}})
    attempt("the PR was pointed at another branch", 1, "now for release", "--admin", pull={"baseRefName": "release"})
    attempt("the merge state never settles", 8, "still working out", "--admin", pull={"mergeStateStatus": "UNKNOWN"})
    attempt("a rerun that has not started counts", 8, "WAITING Test", "--admin",
            runs=[check_run("Test", "QUEUED", None, when=None), failed])
    attempt("a required commit status that failed", 1, "failed checks: Test", "--admin",
            runs=[{"name": "Test", "state": "ERROR", "createdAt": "2026-01-01T00:00:00Z", "isRequired": True}])
    attempt("more checks than were read", 1, "more than 100 checks", "--admin", more_checks=True)
    attempt("a full page of rules may hide one", 1, "could not be read", "--admin", rules=[{"type": "deletion"}] * 100)
    for key, value in (("require_code_owner_review", True), ("required_approving_review_count", 2)):
        rules = [{"type": "pull_request", "parameters": {key: value}}]
        attempt(f"{key} needs the user's agreement", 1, "particular reviewer", "--admin", rules=rules)
        attempt(f"{key}, confirmed", 0, "merged", "--admin", "--bypass-confirmed", rules=rules)
    attempt("classic protection's code owners need the user's agreement", 1, "particular reviewer", "--admin",
            classic={"required_pull_request_reviews": {"require_code_owner_reviews": True}})
    for state, code, text in (("FAILURE", 1, "test merge commit"), ("PENDING", 8, "test merge commit"), ("SUCCESS", 0, "merged")):
        attempt(f"test merge commit: {state}", code, text, "--admin",
                pull={"potentialMergeCommit": {"statusCheckRollup": {"state": state}}})
    for error in ("Resource not accessible by personal access token (HTTP 403)", "Not Found (HTTP 404)"):
        attempt(f"unreadable protection stops --admin: {error}", 1, "could not be read", "--admin", classic_error=error)
    attempt("a plan without protection has no rules", 0, "merged", "--admin",
            classic_error="Upgrade to GitHub Pro or make this repository public to enable this feature. (HTTP 403)")
    attempt("a skipped check is fine", 0, "merged", "--admin", checks=checks(("Test", "pass"), ("Other", "skipping")))
    attempt("no checks at all", 1, "no checks reported", "--admin", checks=[], rules=[])
    attempt("a repository without CI", 0, "merged", "--admin", "--allow-no-checks", checks=[], rules=[])
    attempt("--allow-no-checks does not excuse a required check", 8, "not started", "--admin", "--allow-no-checks", checks=[])
    attempt("classic protection's required checks count", 8, "Old (required", "--admin", rules=[],
            classic={"required_status_checks": {"contexts": ["Old"]}})
    attempt("classic protection's signatures stop --admin", 1, "required_signatures", "--admin",
            classic={"required_signatures": {"enabled": True}})
    attempt("a rule the script cannot check stops --admin", 1, "code_scanning", "--admin", "--bypass-confirmed",
            rules=[{"type": "code_scanning"}])


def test_people():
    def threads(*nodes, more=False):
        return {"reviewThreads": {"pageInfo": {"hasNextPage": more}, "nodes": list(nodes)}}

    _, out = attempt("a bot's open thread", 1, "--threads-handled", "--admin", pull=threads(thread("bot", "Bot")))
    check("thread text is shown on one line without control characters", "bot: Please fix [31mthis" in out, out)
    attempt("a bot's handled thread", 0, "merged", "--admin", "--threads-handled", pull=threads(thread("bot", "Bot")))
    attempt("the user's own handled thread", 0, "merged", "--admin", "--threads-handled", pull=threads(thread("me")))
    attempt("another person's thread always blocks", 1, "from ana", "--admin", "--threads-handled", "--bypass-confirmed",
            pull=threads(thread("ana")))
    attempt("another person's reply in a bot's thread blocks", 1, "from ana", "--admin", "--threads-handled",
            pull=threads(thread("bot", "Bot", replies=[person("ana")])))
    attempt("a thread too long to read blocks", 1, "from unknown", "--admin", "--threads-handled",
            pull=threads(thread("bot", "Bot", more=True)))
    attempt("changes requested where no review is required", 1, "changes requested by ana",
            pull={"reviewDecision": None, "mergeStateStatus": "CLEAN"} | reviews("CHANGES_REQUESTED", person("ana")))
    bot = {"reviewDecision": None, "mergeStateStatus": "CLEAN"} | reviews("CHANGES_REQUESTED", person("bot", "Bot"))
    attempt("a bot requested changes", 1, "a bot requested changes", pull=bot)
    attempt("a bot's requested changes, handled", 0, "merged", "--threads-handled", pull=bot)
    for key in ("latestOpinionatedReviews", "reviewRequests"):
        attempt(f"more {key} than were read", 1, "more than 100 review", "--admin",
                pull={key: {"pageInfo": {"hasNextPage": True}, "nodes": []}})
    attempt("a resolved thread is fine", 0, "merged", "--admin", pull=threads(thread("ana", resolved=True)))
    attempt("more threads than were read", 1, "more than 100", "--admin", pull=threads(more=True))
    attempt("threads must be resolved here", 1, "every thread to be resolved", "--admin", "--threads-handled",
            pull=threads(thread("bot", "Bot")),
            rules=[{"type": "pull_request", "parameters": {"required_review_thread_resolution": True}}])

    asked = {"reviewRequests": {"pageInfo": {"hasNextPage": False}, "nodes": [{"requestedReviewer": person("ana")}]}}
    attempt("a requested reviewer has not answered", 1, "review from ana", "--admin", pull=asked)
    attempt("the user agreed to go ahead", 0, "merged", "--admin", "--bypass-confirmed", pull=asked)

    def recent(*authors, by=person("me")):
        return {"pullRequests": {"nodes": [
            reviews("APPROVED", a) | {"author": by} for a in authors]}}

    attempt("a team repository", 1, "a team reviews here", "--admin", repo=recent(*[person("ana")] * 3))
    attempt("a team repository, confirmed", 0, "merged", "--admin", "--bypass-confirmed", repo=recent(*[person("ana")] * 3))
    attempt("the user reviews teammates here", 1, "a team reviews here", "--admin",
            repo=recent(*[person("me")] * 3, by=person("ana")))
    attempt("the user approving a bot's PRs is not a team", 0, "merged", "--admin",
            repo=recent(*[person("me")] * 5, by=person("deps", "Bot")))
    attempt("approvals by bots and the user are not a team", 0, "merged", "--admin",
            repo=recent(*[person("bot", "Bot")] * 5, *[person("me")] * 5))


def test_merge_and_wait():
    hub, _ = attempt("--method", 0, "merged (merge", "--admin", "--method", "merge")
    attempt("a method the rules forbid", 2, "rebase is not allowed", "--admin", "--method", "rebase")
    attempt("no squash: the next allowed method", 0, "merged (merge", "--admin", repo={"squashMergeAllowed": False})
    hub = FakeGitHub()
    hub.queue = True
    code, out = call(hub, "merge", "7", "--head", HEAD, "--base", "main", "--admin", "--interval", "0")
    check("a merge that has not finished is not reported as merged", code == 8 and "merge queue" in out, (code, out))

    def progress(steps):
        def poll(hub):
            hub.checks[0]["bucket"] = steps.pop(0) if len(steps) > 1 else steps[0]
        return poll

    hub = FakeGitHub()
    hub.on_poll = progress(["pending", "pending", "pass"])
    code, out = call(hub, "wait", "7", "--admin", "--interval", "0")
    check("wait returns when the checks finish", code == 0 and "READY with --admin" in out, (code, out))
    hub = FakeGitHub()
    hub.checks.append({"name": "Slow", "bucket": "pending", "workflow": "CI", "link": ""})
    hub.on_poll = progress(["pending", "fail"])
    code, out = call(hub, "wait", "7", "--interval", "0")
    check("wait stops at the first failure", code == 1 and "FAILED Test" in out, (code, out))
    hub = FakeGitHub()
    hub.on_poll = progress(["pending"])
    hub.pull["mergeable"] = "CONFLICTING"
    code, out = call(hub, "wait", "7", "--admin", "--interval", "0")
    check("wait does not sit on a conflict", code == 1 and "conflicts with main" in out, (code, out))
    hub = FakeGitHub()
    hub.on_poll = progress(["pending"])
    hub.pull["potentialMergeCommit"] = {"statusCheckRollup": {"state": "FAILURE"}}
    code, out = call(hub, "wait", "7", "--admin", "--interval", "0")
    check("wait stops when the test merge commit failed", code == 1 and "test merge commit" in out, (code, out))
    hub.pull["potentialMergeCommit"] = None
    code, out = call(hub, "wait", "7", "--admin", "--interval", "0", "--timeout", "0")
    check("wait gives up at the timeout", code == 8 and "WAITING Test" in out, (code, out))
    hub = FakeGitHub()
    answers = [json.JSONDecodeError("cut off", "", 0)]
    hub.on_poll = lambda _: (_ for _ in ()).throw(answers.pop()) if answers else None
    code, out = call(hub, "wait", "7", "--admin", "--interval", "0")
    check("wait survives one unreadable answer", code == 0 and not answers, (code, out))
    hub = FakeGitHub()
    hub.on_poll = lambda _: (_ for _ in ()).throw(land.LandError("gh pr checks failed: HTTP 502"))
    code, out = call(hub, "wait", "7", "--interval", "0")
    check("wait reports GitHub being down", code == 2 and "502" in out, (code, out))


def test_wait_after_merge():
    merge, newer = "b" * 40, "c" * 40
    good, bad = check_run("Test", "COMPLETED", "SUCCESS"), check_run("Test", "COMPLETED", "FAILURE")
    running, cancelled = check_run("Test", "IN_PROGRESS", None), check_run("Test", "COMPLETED", "CANCELLED")
    lint = check_run("Lint", "COMPLETED", "SUCCESS", workflow="Lint")
    skipped = check_run("Test", "COMPLETED", "SKIPPED")

    def after(name, code, text, commits, *flags, tip=merge, grace=0, **fields):
        hub = FakeGitHub()
        hub.pull |= {"state": "MERGED", "mergeCommit": {"oid": merge}}
        hub.commits, hub.tip = commits, tip
        for key, value in fields.items():
            setattr(hub, key, value)
        before, land.NO_CHECKS_GRACE = land.NO_CHECKS_GRACE, grace
        try:
            got, out = call(hub, "wait", "7", "--interval", "0", *flags)
        finally:
            land.NO_CHECKS_GRACE = before
        check(name, got == code and text in out, (got, out))

    after("after the merge, wait follows the base branch", 0, f"PASSED 1 checks on main at {merge}", {merge: [[], [running], [good]]}, grace=0.2)
    after("a check that registers late is not missed", 1, "FAILED Test", {merge: [[lint], [lint], [lint], [lint, running], [lint, bad]]}, grace=0.5)
    after("a failure on the base branch is reported", 1, f"checks failed on main at {merge}", {merge: [[bad]]}, tip=newer)
    after("checks cancelled by a newer push are followed there", 0, f"PASSED 1 checks on main at {newer}",
          {merge: [[running], [cancelled]], newer: [[], [running], [good]]}, tip=newer, grace=0.2)
    after("a real failure is not hidden by a newer push", 1, f"checks failed on main at {merge}",
          {merge: [[cancelled, check_run("Lint", "COMPLETED", "FAILURE")]]}, tip=newer)
    after("cancelled checks that never ran again are not a pass", 1, "not run again on main",
          {merge: [[cancelled]], newer: [[lint]]}, tip=newer)
    lost = cancelled | {"link": "https://github.com/o/r/actions/runs/11/job/22"}
    message = "The job was not acquired by Runner of type hosted even after multiple attempts"
    after("a job without a runner is explained after the merge", 1, "no runner was free, so it never started. Rerun it: gh run rerun 11 --failed -R ", {merge: [[lost]]}, annotations=message)
    for name, notes in (("another reason", "The run was canceled by @me."), ("annotations that cannot be read", None)):
        hub = FakeGitHub()
        hub.runs, hub.annotations = [lost], notes
        code, out = call(hub, "status", "7", "--admin")
        check(f"no such hint for {name}", code == 1 and "FAILED Test" in out and "no runner" not in out, (code, out))
    hub.annotations = message
    code, out = call(hub, "status", "7", "--admin")
    check("a job without a runner is explained on the PR", code == 1 and "gh run rerun 11 --failed" in out, (code, out))
    for other in (("COMPLETED", "FAILURE"), ("IN_PROGRESS", None)):
        hub.runs = [lost, check_run("Lint", *other) | {"link": "https://github.com/o/r/actions/runs/11/job/23"}]
        code, out = call(hub, "status", "7", "--admin")
        check(f"only that job is rerun when another one is {other}", code == 1 and "gh run rerun --job 22 -R" in out and "--failed" not in out, (code, out))
    after("checks cancelled by hand are a failure", 1, "(cancelled)", {merge: [[cancelled]]})
    after("a rewritten base branch is not followed", 1, "(cancelled)", {merge: [[cancelled]]}, tip=newer, relation="diverged")
    after("a base branch without checks is not a pass", 1, "NO CHECKS ran on main", {merge: [[]]})
    after("unless the user says there are none", 0, "NO CHECKS ran on main", {merge: [[]]}, "--allow-no-checks")
    after("only skipped checks are not a pass", 1, "NO CHECKS ran on main", {merge: [[skipped]]})
    after("a skipped rerun does not replace a cancelled one", 1, "not run again on main", {merge: [[cancelled]], newer: [[lint, skipped]]}, tip=newer)
    after("a skipped job does not count as run because its workflow did", 1, "not run again on main",
          {merge: [[cancelled]], newer: [[skipped, check_run("Changes", "COMPLETED", "SUCCESS")]]}, tip=newer)
    after("a matrix job cancelled before it had its final name counts as run", 0, "PASSED 1 checks",
          {merge: [[cancelled]], newer: [[check_run("Test (ubuntu)", "COMPLETED", "SUCCESS")]]}, tip=newer)
    after("two workflows with the same name are both seen", 1, "FAILED Test",
          {merge: [[check_run("Test", "COMPLETED", "FAILURE", number=8), check_run("Test", "COMPLETED", "SUCCESS", number=9)]]})
    after("a failure that registers after a cancellation is not missed", 1, f"checks failed on main at {merge}",
          {merge: [[cancelled], [cancelled], [cancelled, check_run("Lint", "COMPLETED", "FAILURE", workflow="Lint")]], newer: [[good]]},
          tip=newer, grace=0.5)
    clock = [0.0]  # a clock that only moves when the script sleeps, so slow machines change nothing
    real = land.time
    land.time = types.SimpleNamespace(monotonic=lambda: clock[0], sleep=lambda seconds: clock.__setitem__(0, clock[0] + seconds))
    try:
        after("a rerun starts the wait for late checks again", 8, "WAITING more checks may still start",
              {merge: [[good]] * 3 + [[check_run("Test", "COMPLETED", "SUCCESS", when="2026-01-01T00:09:00Z")]]},
              "--timeout", "70", "--interval", "15", grace=60)
    finally:
        land.time = real
    slow = check_run("Lint", "IN_PROGRESS", None, workflow="Lint")
    after("a check still running beside a cancelled one is waited for", 1, f"checks failed on main at {merge}",
          {merge: [[cancelled, slow], [cancelled, check_run("Lint", "COMPLETED", "FAILURE", workflow="Lint")]], newer: [[good]]}, tip=newer)
    after("pushes that keep cancelling do not outlast the timeout", 8, "WAITING", {merge: [[cancelled]]}, "--timeout", "0", tip=newer)
    after("a cancelled check on a full page is not followed", 1, "more than 100 checks", {merge: [[cancelled]]}, tip=newer, more_checks=True)
    after("a passing list is not believed until it stops growing", 8, "more checks may still start", {merge: [[good]]}, "--timeout", "0", grace=60)
    after("wait gives checks time to register", 8, "WAITING more checks may still start", {merge: [[]]}, "--timeout", "0", grace=60)
    after("a running check after the timeout", 8, "WAITING Test", {merge: [[running]]}, "--timeout", "0")
    after("more checks than one page are not a pass", 1, "more than 100 checks", {merge: [[good]]}, more_checks=True)


    hub = FakeGitHub()
    hub.on_poll = lambda _: (_ for _ in ()).throw(land.LandError("HTTP 502"))
    naps, real = [], land.time.sleep
    land.time.sleep = lambda seconds: (naps.append(seconds), real(min(seconds, 0.3)))
    try:
        call(hub, "wait", "7", "--interval", "120", "--timeout", "0.2")
    finally:
        land.time.sleep = real
    check("a retry does not outlast the timeout", naps and max(naps) <= 0.2, naps)


def git(cwd, *args):
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "core.autocrlf=false",
         "-c", "commit.gpgsign=false", *args],
        cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def commit(repo, name):
    (repo / name).write_text(name, encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", name)
    return git(repo, "rev-parse", "HEAD")


def test_local(root):
    remote = root / "o" / "r.git"
    git(root, "init", "-q", "--bare", "-b", "main", str(remote))
    repo = root / "repo"
    git(root, "clone", "-q", remote.as_posix(), str(repo))
    git(repo, "switch", "-q", "-c", "main")
    commit(repo, "one")
    git(repo, "push", "-q", "-u", "origin", "main")

    def merged_branch():
        """A pushed branch 'fix' whose content was squash-merged on the remote."""
        git(repo, "switch", "-q", "-c", "fix")
        head = commit(repo, f"fix-{len(list(repo.iterdir()))}")
        other = root / "other"
        if not other.exists():
            git(root, "clone", "-q", remote.as_posix(), str(other))
        git(other, "pull", "-q", "--ff-only")
        commit(other, f"squashed-{head[:6]}")
        git(other, "push", "-q")
        hub = FakeGitHub()
        hub.pull |= {"headRefOid": head, "state": "MERGED"}
        return hub, head

    os.chdir(repo)
    hub, head = merged_branch()
    hub.pull["state"] = "OPEN"
    code, out = call(hub, "cleanup", "7")
    check("cleanup refuses an open PR", code == 2 and "not merged" in out and land.branch_tip("fix") == head, (code, out))
    code, out = call(hub, "status", "7", "--admin")
    check("a pushed branch is ready", code == 0, (code, out))
    (repo / "extra").write_text("x", encoding="utf-8")
    code, out = call(hub, "status", "7", "--admin")
    check("uncommitted work is noted", code == 0 and "uncommitted changes" in out, (code, out))
    hub.pull["state"] = "MERGED"
    code, out = call(hub, "cleanup", "7")
    check("cleanup keeps a checkout with uncommitted work", code == 1 and git(repo, "branch", "--show-current") == "fix", (code, out))
    (repo / "extra").unlink()

    unpushed = commit(repo, "unpushed")
    hub.pull["state"] = "OPEN"
    code, out = call(hub, "merge", "7", "--head", head, "--base", "main", "--admin", "--interval", "0")
    check("unpushed commits block the merge", code == 1 and "does not contain" in out and not hub.merges, (code, out))
    hub.pull["state"] = "MERGED"
    code, out = call(hub, "cleanup", "7")
    check("cleanup keeps a branch with unmerged commits", code == 1 and land.branch_tip("fix") == unpushed, (code, out))
    git(repo, "reset", "-q", "--hard", head)

    code, out = call(hub, "cleanup", "7")
    check("cleanup switches, updates and deletes",
          code == 0 and land.branch_tip("fix") is None and git(repo, "branch", "--show-current") == "main"
          and git(repo, "rev-parse", "HEAD") == git(remote, "rev-parse", "main"), (code, out))
    code, out = call(hub, "cleanup", "7")
    check("cleanup can run twice", code == 0, (code, out))

    # A file ignored here but added on the base branch must survive.
    hub, head = merged_branch()
    other = root / "other"
    (repo / ".git" / "info" / "exclude").write_text("local.cfg\n", encoding="utf-8")
    (repo / "local.cfg").write_text("mine", encoding="utf-8")
    commit(other, "local.cfg")
    git(other, "push", "-q")
    code, out = call(hub, "cleanup", "7")
    check("cleanup does not overwrite an ignored file", code == 1 and "main was not updated" in out
          and (repo / "local.cfg").read_text() == "mine", (code, out))
    (repo / "local.cfg").unlink()
    code, out = call(hub, "cleanup", "7")
    check("cleanup finishes once the file is moved", code == 0 and land.branch_tip("fix") is None, (code, out))

    # The PR gained a commit on GitHub that this checkout never fetched.
    hub, head = merged_branch()
    git(repo, "push", "-q", "origin", "fix")
    git(other, "fetch", "-q", "origin", "fix")
    git(other, "switch", "-q", "--detach", "FETCH_HEAD")
    hub.pull["headRefOid"] = commit(other, "suggestion")
    git(other, "push", "-q", "origin", "HEAD:refs/pull/7/head")
    git(other, "switch", "-q", "main")
    code, out = call(hub, "cleanup", "7")
    check("cleanup fetches a PR head it does not know", code == 0 and land.branch_tip("fix") is None, (code, out))

    hub, head = merged_branch()
    git(repo, "bisect", "start")
    git(repo, "switch", "-q", "main")
    code, out = call(hub, "cleanup", "7")
    check("cleanup keeps a branch that is being bisected", code == 2 and land.branch_tip("fix") == head, (code, out))
    git(repo, "bisect", "reset")
    git(repo, "switch", "-q", "main")
    git(repo, "branch", "-D", "fix")

    where = {"owner": "o", "name": "r", "host": "github.com"}
    real_run = land.run
    aliases = {"github.com-work": "github.com", "github-443": "ssh.github.com", "github-lab": "git.corp.example",
               "github.com": "127.0.0.1"}

    def fake_ssh(cmd, *rest):
        if cmd[0] != "ssh":
            return real_run(cmd, *rest)
        return subprocess.CompletedProcess(cmd, 0, f"user git\nhostname {aliases.get(cmd[-1], cmd[-1])}\n", "")

    land.run = fake_ssh
    for url, expected in (
        ("https://github.com/O/r.git", True), ("git@github.com:o/r.git", True), ("git@github-work:o/r", True),
        ("git@github.com-work:o/r.git", True), ("git@github.com-unknown:o/r.git", True), ("git@gitlab.com:o/r.git", False),
        ("github-443:o/r", True), ("git@github-lab:o/r", False), ("https://github.com-work/o/r", False),
        ("ssh://git@ssh.github.com:443/o/r.git", True), ("https://gitlab.com/o/r.git", False),
        ("https://notgithub.com/o/r", False), ("https://github.com/x/o/r2", False),
    ):
        git(repo, "remote", "set-url", "origin", url)
        check(f"remote {url} {'matches' if expected else 'does not match'}", bool(land.matching_remote(where)) == expected)
    land.run = real_run
    git(repo, "remote", "set-url", "origin", remote.as_posix())

    hub, head = merged_branch()
    git(repo, "switch", "-q", "main")
    linked = root / "linked"
    git(repo, "worktree", "add", "-q", str(linked), "fix")
    code, out = call(hub, "cleanup", "7")
    check("cleanup keeps a branch another worktree uses", code == 1 and "linked" in out and land.branch_tip("fix") == head, (code, out))

    def keeps_worktree(name, text):
        code, out = call(hub, "cleanup", "7", "--remove-worktree")
        check(name, code == 1 and text in out and linked.is_dir() and land.branch_tip("fix") == head, (code, out))

    os.environ["GIT_WORK_TREE"] = str(repo)
    try:
        kept = land.remove_worktree(str(linked), str(repo))
    finally:
        del os.environ["GIT_WORK_TREE"]
    check("a worktree is not judged by another folder", "GIT_WORK_TREE is set" in (kept or "") and linked.is_dir(), kept)
    os.chdir(linked)
    keeps_worktree("a worktree is not removed from inside", "runs inside its worktree")
    os.chdir(repo)
    git(repo, "config", "status.showUntrackedFiles", "no")
    (linked / "notes").write_text("mine", encoding="utf-8")
    keeps_worktree("a worktree with untracked files stays", "uncommitted changes")
    git(repo, "config", "--unset", "status.showUntrackedFiles")
    (linked / "notes").unlink()
    (repo / ".git" / "info" / "exclude").write_text("my.cfg\nnode_modules/\n", encoding="utf-8")
    (linked / "my.cfg").write_text("mine", encoding="utf-8")
    keeps_worktree("a worktree with ignored files of the user stays", "would be lost: my.cfg")
    (linked / "my.cfg").unlink()
    (repo / ".git" / "info" / "exclude").write_text("node_modules\n", encoding="utf-8")
    (linked / "node_modules").write_text("mine", encoding="utf-8")
    keeps_worktree("a file named like a cache folder stays", "would be lost: node_modules")
    (linked / "node_modules").unlink()
    for flag in ("assume-unchanged", "skip-worktree"):
        git(linked, "update-index", f"--{flag}", "one")
        (linked / "one").write_text("mine", encoding="utf-8")
        keeps_worktree(f"edits hidden by {flag} stay", "told to ignore: one")
        (linked / "one").write_text("one", encoding="utf-8")
        git(linked, "update-index", f"--no-{flag}", "one")
    git(repo, "worktree", "lock", str(linked))
    keeps_worktree("a locked worktree stays", "could not be removed")
    git(repo, "worktree", "unlock", str(linked))
    (linked / "node_modules").mkdir()
    (linked / "node_modules" / "x.js").write_text("x", encoding="utf-8")
    code, out = call(hub, "cleanup", "7", "--remove-worktree")
    check("a finished worktree is removed with its branch",
          code == 0 and "removed worktree" in out and not linked.exists() and land.branch_tip("fix") is None, (code, out))

    hub, head = merged_branch()
    git(repo, "switch", "-q", "main")
    git(repo, "pull", "-q", "--ff-only")
    git(repo, "switch", "-q", "-c", "mine")
    code, out = call(hub, "cleanup", "7")
    check("cleanup leaves an unrelated checkout where it is",
          code == 0 and "stays on mine" in out and git(repo, "branch", "--show-current") == "mine"
          and land.branch_tip("fix") is None, (code, out))

    hub, head = merged_branch()
    hub.pull["isCrossRepository"] = True
    code, out = call(hub, "cleanup", "7")
    check("a fork's branch name does not touch the user's own branch", land.branch_tip("fix") == head, (code, out))
    os.chdir(root)
    code, out = call(hub, "cleanup", "7")
    check("cleanup outside a checkout is an error", code == 2 and "checkout of o/r" in out, (code, out))


def test_environment(root):
    """Settings of the user's machine that must not change what the script sees."""
    folder = root / "planted"
    folder.mkdir()
    git(folder, "init", "-q")
    script = "import os; print(sorted(k for k in os.environ if k in ('GH_FORCE_TTY', 'CLICOLOR_FORCE', 'NO_COLOR')))"
    os.environ |= {"GH_FORCE_TTY": "1", "CLICOLOR_FORCE": "1"}
    try:
        out = land.run([sys.executable, "-c", script]).stdout.strip()
    finally:
        del os.environ["GH_FORCE_TTY"], os.environ["CLICOLOR_FORCE"]
    check("colours are never forced on gh", out == "['NO_COLOR']", out)

    if os.name == "nt":
        for name in ("gh", "git"):
            (folder / f"{name}.cmd").write_text("@echo planted>ran.txt\n", encoding="utf-8")
        env = {k: v for k, v in os.environ.items() if k.lower() != "nodefaultcurrentdirectoryinexepath"}
        env["PATH"] = str(Path(shutil.which("git")).parent)  # without gh, so nothing reaches GitHub
        if shutil.which("gh", path=env["PATH"]):
            print("skip a program inside the project is never run: gh and git share a folder")
        else:
            done = subprocess.run([sys.executable, "-B", str(SCRIPT), "status", "7"], cwd=folder, env=env, capture_output=True, text=True)
            check("a program inside the project is never run",
                  done.returncode == 2 and "gh is not installed" in done.stderr and not (folder / "ran.txt").exists(), done)

    land.gh = lambda *args: "\x1b[1;37m{"
    out = io.StringIO()
    with contextlib.redirect_stderr(out):
        code = land.main(["status", "7"])
    check("an unreadable answer is an error, not a crash", code == 2 and "not JSON" in out.getvalue(), (code, out.getvalue()))

    real = land.git
    refused = subprocess.CompletedProcess([], 128, "", "fatal: detected dubious ownership\n\tgit config --global --add safe.directory /r")
    land.git = lambda *args, **kwargs: refused
    try:
        code, out = call(FakeGitHub(), "status", "7", "--admin")
    finally:
        land.git = real
    check("a checkout git does not trust is reported, not skipped", code == 2 and "safe.directory" in out, (code, out))


def main():
    start = os.getcwd()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        root = Path(folder).resolve()
        os.chdir(root)  # not a checkout, so the gate tests see no local branch
        try:
            test_gate()
            test_people()
            test_merge_and_wait()
            test_wait_after_merge()
            test_local(root)
            test_environment(root)
        finally:
            os.chdir(start)
    print(f"\n{fails} failure(s)")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
