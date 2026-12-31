#!/usr/bin/env python3
# /// script
# requires-python = ">=3.13"
# dependencies = []
# ///
"""Offline tests for the whats-next facts script: a fake gh, and real git in a temporary folder."""

import contextlib
import importlib.util
import io
import json
import os
import shutil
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
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "core.autocrlf=false",
                    "-c", "commit.gpgsign=false", *args],
                   cwd=cwd, check=True, capture_output=True)


def call(*args):
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        code = facts.main([*args])
    return code, out.getvalue()


def workflow_run(name, conclusion, status="completed", event="push", number=0):
    return {"workflowDatabaseId": number or len(name), "workflowName": name, "conclusion": conclusion, "status": status,
            "createdAt": AGO, "event": event, "url": f"https://x.invalid/{name}"}


ANSWERS = {
    ("pr", "list"): [
        {"number": 5, "title": "Fix\n\x1b[31mit", "author": {"login": "ana"}, "isDraft": True, "updatedAt": AGO,
         "mergeable": "CONFLICTING", "reviewDecision": "REVIEW_REQUIRED",
         "statusCheckRollup": [{"conclusion": "SUCCESS"}, {"conclusion": "FAILURE"}, {"conclusion": "", "status": "QUEUED"}, {"conclusion": "STALE"}]},
        {"number": 6, "title": "Bump", "author": None, "isDraft": False, "updatedAt": AGO, "mergeable": "MERGEABLE",
         "reviewDecision": "", "statusCheckRollup": [{"state": "SUCCESS"}, {"conclusion": "", "status": "QUEUED"}]},
    ],
    ("repo", "view"): {"defaultBranchRef": {"name": "main"}},
    ("workflow", "list"): [{"id": n} for n in (4, 5, 6, 7)],
    ("run", "list"): [
        workflow_run("Tests", "", "in_progress"), workflow_run("Tests", "skipped"), workflow_run("Tests", "failure"),
        workflow_run("Tests", "success"), workflow_run("Lint", "failure", event="pull_request"), workflow_run("Lint", "success"),
        workflow_run("Lint", "failure"), workflow_run("Tests", "timed_out", number=7), workflow_run("Deleted", "failure", number=99)],
    ("issue", "list"): [{"number": n, "title": f"Issue {n}", "labels": [{"name": "bug"}], "updatedAt": AGO, "comments": []}
                        for n in range(20)],
}


MERGED = [
    {"number": 3, "mergedAt": AGO, "author": {"login": "me", "is_bot": False},
     "body": "Adds a health check. The compose file on the server needs the same check, after the image is deployed.\r\n"
             "Follow-up to #2. Answers follow-up questions, and suggested follow-ups are shorter.\r\n- Faster start, instead of a minute later"},
    {"number": 2, "mergedAt": AGO, "author": {"login": "deps", "is_bot": True}, "body": "Will follow up later"},
    {"number": 1, "mergedAt": AGO, "author": {"login": "me", "is_bot": False}, "body": None},
]


def alert(severity, name):
    return {"security_advisory": {"severity": severity}, "dependency": {"package": {"name": name}, "scope": "runtime"},
            "security_vulnerability": {"first_patched_version": {"identifier": "2"}}}


BRANCH_PULLS = []


def fake_gh(*args):
    if args[:2] == ("pr", "list") and "merged" in args:
        return MERGED
    if args[:2] == ("pr", "list") and "all" in args:
        return BRANCH_PULLS
    if args[:2] == ("run", "list") and "--workflow" in args:
        return [workflow_run("Weekly", "failure", event="schedule")] if args[args.index("--workflow") + 1] == "6" else []
    return ANSWERS[args[:2]]


def test_names():
    aliases = {"github-work": "user git\nhostname github.com\nport 22\n", "github.com-me": "hostname ssh.github.com\nport 443\n",
               "lab": "hostname git.corp.example\nport 2222\n"}
    facts.run = lambda *cmd: aliases.get(cmd[-1], f"hostname {cmd[-1]}\nport 22\n")
    for url, repo in (
        ("https://github.com/O/r.git", "O/r"), ("https://user@www.github.com/o/r/", "o/r"), ("git@github.com:o/r.git", "o/r"),
        ("git@github-work:o/r", "o/r"), ("git@github.com-me:o/r.git", "o/r"), ("https://github-work/o/r", None),
        ("https://github.com/o/..", None), ("https://github.com/-o/r", None), ("ssh://git@ssh.github.com:443/o/r.git", "o/r"), ("git@lab:o/r.git", None),
        ("https://gitlab.com/github/o/r.git", None), ("https://github.corp.example/o/r.git", None),
        ("https://notgithub.com/o/r", None), ("https://github.com.evil.example/o/r", None), ("/srv/github/o/r.git", None),
        ("C:\\github\\o\\r", None), ("C:/github/o/r", None), ("../github/o/r", None), ("", None),
    ):
        check(f"{url or 'no remote'} is {repo or 'not on github.com'}", facts.github_repo(url) == repo, facts.github_repo(url))
    here = Path("x")
    same = {facts.project_key(here, u) for u in ("https://github.com/O/r.git", "git@github.com:o/r", "git@github-work:o/r.GIT")}
    check("every address of a GitHub project shares one memory", same == {"o--r"}, same)
    keys = [facts.project_key(here, u) for u in (
        "https://github.com/team/app", "https://gitlab.com/team/app", "https://gitlab.com/other/team/app", "git@lab:team/app",
        "ssh://git@git.corp.example/team/app", "ssh://git@git.corp.example/Team/app")]
    check("projects with similar names do not share a memory", len(set(keys)) == len(keys), keys)
    same = {facts.project_key(here, u) for u in ("https://gitlab.com/team/app.git", "git@gitlab.com:team/app", "ssh://git@gitlab.com:22/team/app")}
    check("usual ports and address forms are the same project", len(same) == 1, same)
    folder = Path("remote.git").resolve()
    same = {facts.project_key(clone, u) for clone in (Path("a"), Path("b")) for u in (str(folder), folder.as_uri())}
    check("clones of a local remote share a memory", len(same) == 1, same)
    odd = facts.project_key(here, "https://h.invalid/../..\\..")
    check("a key cannot leave the folder", not set("/\\.") & set(odd), odd)


def test_planted_program(root):
    if os.name != "nt":
        return
    repo = root / "planted"
    repo.mkdir()
    git(repo, "init", "-q")
    git(repo, "remote", "add", "origin", "https://github.com/o/r.git")
    (repo / "gh.cmd").write_text("@echo planted>ran.txt\r\n", encoding="utf-8")
    (repo / "git.cmd").write_text("@echo planted>ran.txt\r\n", encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if k.lower() != "nodefaultcurrentdirectoryinexepath"}
    env["PATH"] = str(Path(shutil.which("git")).parent)  # without gh, so nothing reaches GitHub
    if shutil.which("gh", path=env["PATH"]):
        print("skip a program inside the project is never run: gh and git share a folder")
        return
    done = subprocess.run([sys.executable, "-B", str(SCRIPT), "show"], cwd=repo, env=env, capture_output=True, encoding="utf-8")
    check("a program inside the project is never run", done.returncode == 0 and "Project: o/r" in done.stdout
          and "Open issues: gh is not installed" in done.stdout and not (repo / "ran.txt").exists(), done.stdout + done.stderr)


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
    real_run, alert_lines = facts.run, []

    def run(*cmd):
        if cmd[0] != "gh":
            return real_run(*cmd)
        if not alert_lines:
            raise facts.Unavailable("Dependabot alerts are disabled for this repository. (HTTP 403)")
        return "\n".join(map(json.dumps, alert_lines)) + "\n"

    facts.run = run
    code, out = call("show")
    check("a project without a remote works, and never asks GitHub", code == 0 and "Open Dependabot alerts: no remote" in out, out)
    check("stashes are counted", "2 stash(es), newest: stash@{0}" in out, out)
    check("unfinished work is listed", "1 uncommitted file(s): sub/new.txt" in out
          and "- half-done (" in out and ", not pushed): started" in out and "same" not in out, out)

    git(repo, "remote", "add", "origin", "https://github.com/o/r.git")
    facts.gh = fake_gh
    code, out = call("show")
    check("PRs show state on one clean line",
          "#5 Fix it (by ana, updated 3d ago, draft, 2 checks not passing, conflicts, review required)" in out, out)
    check("pending checks are not a pass", "#6 Bump (by a deleted account, updated 3d ago, 1 checks pending)" in out, out)
    check("only what a merged PR left to do is quoted, and never from a bot",
          "from merged PRs: 1\n- #3 (merged 3d ago): The compose file on the server needs the same check" in out
          and "ollow-up" not in out and "Faster" not in out and "#2 (merged" not in out, out)
    for text, expected in (("The rest goes in a follow-up.", True), ("Left as follow-ups: caching", True),
                           ("Will follow up later", True), ("A follow-up PR adds it", True), ("Follow-ups are needed for caching", True), ("Will follow up to fix retries.", True),
                           ("Follow-up to #9.", False), ("Follow-up to o/r#9: faster", False),
                           ("Members that approved skip follow-up rounds", False)):
        check(f"left to do or not: {text}", bool(facts.FOLLOW_UP.search(text)) == expected)
    check("CI: the newest finished run of each active workflow counts, without PR and skipped runs",
          "Tests: failure 3d ago" in out and "Tests: timed_out" in out and "Lint:" not in out and "Deleted" not in out, out)
    check("CI: a workflow older than the newest runs is looked up", "Weekly: failure" in out, out)
    check("long lists are cut with a count", "Issue 14 " in out and "Issue 15 " not in out and "and 5 more" in out, out)
    check("an unreadable source is reported, not shown as empty",
          "Open Dependabot alerts: Dependabot alerts are disabled" in out and "alerts: none" not in out, out)
    check("nothing decided yet", "nothing recorded" in out, out)

    tip = subprocess.run(["git", "rev-parse", "half-done"], cwd=repo, capture_output=True, text=True).stdout.strip()
    pull = {"number": 8, "state": "MERGED", "headRefOid": tip, "baseRefName": "main", "isCrossRepository": False}
    BRANCH_PULLS[:] = [pull | {"baseRefName": "release"}]
    code, out = call("show")
    check("a branch merged elsewhere is still listed", "PR #8 merged into release)" in out, out)
    BRANCH_PULLS[:] = [pull | {"isCrossRepository": True}]
    code, out = call("show")
    check("a fork's branch of the same name is ignored", "- half-done (" in out and "PR #8" not in out, out)
    BRANCH_PULLS[:] = [pull]
    code, out = call("show")
    check("a squash-merged branch is not unfinished work", "not in the default branch: none" in out, out)
    ahead = subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit-tree", "half-done^{tree}",
                            "-p", "half-done", "-m", "newer"], cwd=repo, capture_output=True, text=True).stdout.strip()
    git(repo, "update-ref", "refs/remotes/origin/half-done", ahead)
    BRANCH_PULLS.clear()
    code, out = call("show")
    check("a branch that is on the remote is not called unpushed", "- half-done (" in out and "not pushed" not in out, out)
    BRANCH_PULLS[:] = [pull | {"headRefOid": "0" * 40}]
    code, out = call("show")
    check("a merged branch with other commits is explained", "PR #8 merged, but the branch differs from it" in out, out)

    git(repo, "switch", "-q", "--detach", "half-done")
    code, out = call("show")
    check("a detached checkout is not a branch", "not in the default branch: 1\n" in out, out)
    git(repo, "switch", "-q", "main")

    def failing(*args):
        if "--head" in args:
            raise facts.Unavailable("offline")
        if "--workflow" in args:
            return [workflow_run("Weekly", "skipped")] * 100
        return fake_gh(*args)

    facts.gh = failing
    code, out = call("show")
    missed = out.split("## Not checked")[1]
    check("incomplete lookups are listed as not checked", "PRs of 1 local branch(es)" in missed
          and "CI: Weekly has no result in its newest 100 runs" in missed, out)

    facts.gh = fake_gh
    alert_lines[:] = [alert("low", "a"), alert("critical", "b")]
    code, out = call("show")
    check("alerts are sorted, worst first", "Open Dependabot alerts: 2\n- critical: b (runtime dependency, fix available)" in out, out)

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
    path.write_text(path.read_text(encoding="utf-8").rstrip("\n"), encoding="utf-8")  # as an editor may leave it
    call("remember", "declined", "No reason")
    text = path.read_text(encoding="utf-8")
    check("a hand-edited file and a missing reason are fine", "\n- " in text.split("Import exams")[1] and "No reason. Why: no reason given" in text, text)
    path.write_bytes(b"\xff\xfe\x00bad")
    code, out = call("show")
    check("an unreadable memory is reported", code == 0 and "Earlier decisions: UnicodeDecodeError" in out, out)
    path.unlink()
    path.mkdir()
    code, out = call("show")
    check("a memory that cannot be opened is reported", code == 0 and "Earlier decisions: " in out and "nothing recorded" not in out, out)
    path.rmdir()
    kept = os.environ["WHATS_NEXT_DIR"]
    os.environ["WHATS_NEXT_DIR"] = "relative"
    os.chdir(repo / "sub")
    code, out = call("remember", "declined", "Idea")
    check("a relative memory folder starts at the current folder", (repo / "sub" / "relative" / "o--r.md").is_file(), out)
    os.environ["WHATS_NEXT_DIR"] = kept
    git(repo, "remote", "remove", "origin")
    linked = root / "linked"
    git(repo, "worktree", "add", "-q", str(linked), "same")
    keys = []
    for folder in (repo, linked):
        os.chdir(folder)
        keys.append(facts.project_key(folder, ""))
    check("worktrees without a remote share a memory", keys[0] == keys[1] and keys[0].startswith("_app--"), keys)

    os.chdir(repo)
    check("a clean worktree is not listed", not any("linked" in line for line in facts.other_worktrees([])), facts.other_worktrees([]))
    (linked / "a b.txt").write_text("x", encoding="utf-8")
    lines = facts.other_worktrees([])
    check("unfinished work in another worktree is listed with its age",
          len(lines) == 1 and "linked (same): 1 uncommitted file(s), last change 0 min ago" in lines[0], lines)
    git(linked, "rm", "-q", "a.txt")
    (linked / "a b.txt").unlink()
    lines = facts.other_worktrees([])
    check("a worktree with only deleted files is listed", len(lines) == 1 and "last change unknown" in lines[0], lines)
    (linked / ".git").rename(linked / "moved")
    (linked / ".git").write_text("gitdir: missing", encoding="utf-8")
    missed = []
    check("a worktree git cannot read is reported", facts.other_worktrees(missed) == [] and "linked" in "".join(missed), missed)
    (linked / ".git").unlink()
    missed = []
    check("a worktree that is gone is left out", facts.other_worktrees(missed) == [] and not missed, missed)
    (linked / "moved").rename(linked / ".git")
    os.chdir(linked)
    check("the current worktree is not another one", not any("linked" in line for line in facts.other_worktrees([])), facts.other_worktrees([]))
    os.chdir(repo)
    (linked / ".council-inputs-1").mkdir()
    (linked / ".council-inputs-1" / "diff.patch").write_text("x", encoding="utf-8")
    check("a copy made for a council review is not someone's work", facts.other_worktrees([]) == [])

    saved, facts.gh = facts.gh, lambda *args: None if args[0] == "workflow" else {("repo", "view"): ANSWERS["repo", "view"]}[args[:2]]
    check("a project without workflows has no failing CI", facts.ci("o/r", []) == [])
    facts.gh = saved

    broken = root / "broken"
    (broken / ".git").mkdir(parents=True)
    os.chdir(broken)
    code, out = call("show")
    check("a repository git cannot read is an error, not an empty project", code == 2 and "cannot read this repository" in out, out)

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
            run = facts.run
            test_names()
            facts.run = run
            test_planted_program(root)
            test_project(root)
        finally:
            os.chdir(start)
    print(f"\n{fails} failure(s)")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
