#!/usr/bin/env python3
# /// script
# requires-python = ">=3.13"
# dependencies = []
# ///
"""Offline tests for the whats-next facts script: a fake gh, and real git in a temporary folder."""

import contextlib
import importlib.util
import io
import os
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.dont_write_bytecode = True
for stream in (sys.stdout, sys.stderr):
    if hasattr(stream, "reconfigure"):
        stream.reconfigure(encoding="utf-8")

SCRIPT = Path(__file__).resolve().parents[2] / "skills" / "whats-next" / "scripts" / "facts.py"
spec = importlib.util.spec_from_file_location("facts", SCRIPT)
assert spec and spec.loader
facts = importlib.util.module_from_spec(spec)
spec.loader.exec_module(facts)

fails = 0
AGO = (datetime.now(timezone.utc) - timedelta(days=3, hours=1)).isoformat().replace("+00:00", "Z")


def check(name, condition, info: object = ""):
    global fails
    print(("ok   " if condition else "FAIL ") + name + ("" if condition else f"  [{info}]"))
    if not condition:
        fails += 1


def git(cwd, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "core.autocrlf=false", *args],
                   cwd=cwd, check=True, capture_output=True)


def call(*args):
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        code = facts.main([*args])
    return code, out.getvalue()


def workflow_run(name, conclusion, status="completed"):
    return {"workflowName": name, "conclusion": conclusion, "status": status, "createdAt": AGO, "url": f"https://x.invalid/{name}"}


ANSWERS = {
    ("pr", "list"): [
        {"number": 5, "title": "Fix\n\x1b[31mit", "author": {"login": "ana"}, "isDraft": True, "updatedAt": AGO,
         "mergeable": "CONFLICTING", "reviewDecision": "REVIEW_REQUIRED",
         "statusCheckRollup": [{"conclusion": "SUCCESS"}, {"conclusion": "FAILURE"}, {"conclusion": "", "status": "QUEUED"}]},
        {"number": 6, "title": "Bump", "author": {"login": "bot"}, "isDraft": False, "updatedAt": AGO, "mergeable": "MERGEABLE",
         "reviewDecision": "", "statusCheckRollup": [{"state": "SUCCESS"}, {"conclusion": "", "status": "QUEUED"}]},
    ],
    ("repo", "view"): {"defaultBranchRef": {"name": "main"}},
    ("run", "list"): [workflow_run("Tests", "", "in_progress"), workflow_run("Tests", "failure"), workflow_run("Tests", "success"),
                      workflow_run("Lint", "success"), workflow_run("Lint", "failure")],
    ("issue", "list"): [{"number": n, "title": f"Issue {n}", "labels": [{"name": "bug"}], "updatedAt": AGO, "comments": []}
                        for n in range(20)],
}


MERGED = [
    {"number": 3, "mergedAt": AGO, "author": {"login": "me", "is_bot": False},
     "body": "Adds a health check. The compose file on the server needs the same check, after the image is deployed.\r\n- Faster start, instead of a minute later"},
    {"number": 2, "mergedAt": AGO, "author": {"login": "deps", "is_bot": True}, "body": "Will follow up later"},
    {"number": 1, "mergedAt": AGO, "author": {"login": "me", "is_bot": False}, "body": None},
]


def fake_gh(*args):
    if args[:2] == ("pr", "list") and "merged" in args:
        return MERGED
    if args[0] == "api":
        raise facts.Unavailable("Dependabot alerts are disabled for this repository. (HTTP 403)")
    return ANSWERS[args[:2]]


def test_names():
    for url, repo, key in (
        ("https://github.com/O/r.git", "O/r", "o--r"), ("git@github.com:o/r.git", "o/r", "o--r"),
        ("git@github-work:o/r", "o/r", "o--r"), ("ssh://git@ssh.github.com:443/o/r.git", "o/r", "o--r"),
        ("https://gitlab.com/group/sub/r.git", None, "sub--r"),
    ):
        got = facts.github_repo(url), facts.project_key(Path("x"), url)
        check(f"{url} is {repo} / {key}", got == (repo, key), got)
    one, two = facts.project_key(Path("/a/app"), ""), facts.project_key(Path("/b/app"), "")
    check("projects without a remote do not share a memory", one != two and one.startswith("app--"), (one, two))
    check("a key cannot leave the folder", "/" not in facts.project_key(Path("x"), "https://h.invalid/../..")
          and "\\" not in facts.project_key(Path("x"), "C:\\a\\b/c\\d"))


def test_project(root):
    repo = root / "app"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "a.txt").write_text("a", encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "first")
    git(repo, "switch", "-q", "-c", "half-done")
    git(repo, "commit", "-q", "--allow-empty", "-m", "started")
    git(repo, "switch", "-q", "main")
    git(repo, "branch", "same")
    for text in ("b", "c"):
        (repo / "a.txt").write_text(text, encoding="utf-8")
        git(repo, "stash")
    (repo / "sub").mkdir()
    (repo / "sub" / "new.txt").write_text("n", encoding="utf-8")
    os.chdir(repo / "sub")

    facts.gh = lambda *args: (_ for _ in ()).throw(AssertionError(args))
    code, out = call("show")
    check("a project without a remote works, and never asks GitHub", code == 0 and "origin is not on GitHub" in out, out)
    check("stashes are counted", "2 stash(es), newest: stash@{0}" in out, out)
    check("unfinished work is listed", "1 uncommitted file(s): sub/" in out and "- half-done (" in out and "same" not in out, out)

    git(repo, "remote", "add", "origin", "https://github.com/o/r.git")
    facts.gh = fake_gh
    code, out = call("show")
    check("PRs show state on one clean line",
          "#5 Fix [31mit (by ana, updated 3d ago, draft, 1 checks failing, conflicts, review required)" in out, out)
    check("pending checks are not a pass", "#6 Bump (by bot, updated 3d ago, 1 checks pending)" in out, out)
    check("only what a merged PR left to do is quoted, and never from a bot",
          "from merged PRs: 1\n- #3 (merged 3d ago): The compose file on the server needs the same check" in out
          and "Faster" not in out and "#2 (merged" not in out, out)
    check("CI: the newest finished run of each workflow counts", "Tests: failure 3d ago" in out and "Lint:" not in out, out)
    check("long lists are cut with a count", "Issue 14 " in out and "Issue 15 " not in out and "and 5 more" in out, out)
    check("an unreadable source is reported, not shown as empty",
          "Open Dependabot alerts: Dependabot alerts are disabled" in out and "alerts: none" not in out, out)
    check("nothing decided yet", "nothing recorded" in out, out)

    facts.gh = lambda *args: None
    code, out = call("show")
    check("an unexpected answer does not stop the rest", code == 0 and "unexpected answer" in out and "first" in out, out)

    code, out = call("remember", "declined", "Add\ntags to courses", "--why", "Не сите курсеви")
    call("remember", "later", "Import exams", "--why", "Wait for January")
    path = root / "memory" / "o--r.md"
    text = path.read_text(encoding="utf-8")
    check("decisions are kept, one per line", code == 0 and text.count("# Decided") == 1
          and "declined: Add tags to courses. Why: Не сите курсеви\n" in text and "later: Import exams" in text, text)
    code, out = call("show")
    check("decisions are shown", "Не сите курсеви" in out and "nothing recorded" not in out, out)
    try:
        code = call("remember", "declined", "No reason")
    except SystemExit as stop:
        code = stop.code
    check("a decision needs a reason", code == 2, code)

    plain = root / "plain"
    plain.mkdir()
    os.chdir(plain)
    code, out = call("show")
    check("a folder without git is reported", code == 0 and "Working tree: " in out.split("## Not checked")[1], out)


def main():
    start = os.getcwd()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        root = Path(folder).resolve()
        os.environ["WHATS_NEXT_DIR"] = str(root / "memory")
        os.environ["GIT_CEILING_DIRECTORIES"] = str(root)
        try:
            test_names()
            test_project(root)
        finally:
            os.chdir(start)
    print(f"\n{fails} failure(s)")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
