#!/usr/bin/env python3
# /// script
# requires-python = ">=3.12"
# dependencies = []
# ///
"""Check, wait for, merge and clean up after one GitHub pull request.

  status   show what still blocks the merge
  wait     wait for the checks, stopping at the first failure; once merged, those of the merge commit
  merge    check everything again, then merge exactly the reviewed commit
  cleanup  after the merge, update the base branch and delete the local branch

Exit codes: 0 ready or done, 1 needs action, 2 error, 8 still waiting.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from urllib.parse import quote

EXIT_OK, EXIT_ACTION, EXIT_ERROR, EXIT_WAITING = 0, 1, 2, 8
# Rules whose state this script checks itself or that a merge cannot break. --admin skips every
# rule at once, so any other rule stops an admin merge instead of being bypassed unseen.
KNOWN_RULES = {
    "pull_request", "required_status_checks", "deletion", "non_fast_forward", "creation", "copilot_code_review",
}
TEAM_APPROVALS = 3  # this many recent PRs approved by other people means a team reviews here
NO_CHECKS_GRACE = 60  # seconds for GitHub to register checks after a push
# Ignored folders that tools create again, so removing a worktree may delete them.
CACHES = {"node_modules", ".venv", "__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache"}

CONTEXTS = """contexts(first: 100) { pageInfo { hasNextPage } nodes {
        ... on CheckRun { name status conclusion startedAt completedAt link: detailsUrl
          isRequired(pullRequestNumber: $number)
          checkSuite { app { databaseId } workflowRun { event workflow { name databaseId } } } }
        ... on StatusContext { name: context state createdAt link: targetUrl
          isRequired(pullRequestNumber: $number) } } }"""

QUERY = """query($owner: String!, $name: String!, $number: Int!) {
  viewer { login }
  repository(owner: $owner, name: $name) {
    visibility viewerPermission squashMergeAllowed mergeCommitAllowed rebaseMergeAllowed
    pullRequest(number: $number) {
      number url title state isDraft headRefOid headRefName baseRefName isCrossRepository
      mergeable mergeStateStatus reviewDecision changedFiles additions deletions
      author { login } mergeCommit { oid }
      potentialMergeCommit { statusCheckRollup { state } }
      statusCheckRollup { CONTEXTS }
      baseRef { branchProtectionRule { requiresDeployments } }
      latestOpinionatedReviews(first: 100) { pageInfo { hasNextPage } nodes { state author { __typename login } } }
      reviewRequests(first: 100) { pageInfo { hasNextPage } nodes { requestedReviewer {
        __typename ... on User { login } ... on Team { name } } } }
      reviewThreads(first: 100) { pageInfo { hasNextPage } nodes { isResolved path line
        comments(first: 100) { pageInfo { hasNextPage } nodes { url body author { __typename login } } } } }
    }
    pullRequests(states: MERGED, first: 20, orderBy: {field: CREATED_AT, direction: DESC}) {
      nodes { author { __typename login } latestOpinionatedReviews(first: 100) { nodes { state author { __typename login } } } } }
  }
}""".replace("CONTEXTS", CONTEXTS)

COMMIT_QUERY = """query($owner: String!, $name: String!, $number: Int!, $commit: GitObjectID!, $base: String!) {
  repository(owner: $owner, name: $name) {
    ref(qualifiedName: $base) { target { oid } }
    object(oid: $commit) { ... on Commit { statusCheckRollup { CONTEXTS } } }
  }
}""".replace("CONTEXTS", CONTEXTS)


class LandError(Exception):
    pass


def run(cmd: list[str], ok_codes: tuple[int, ...] = (0,)) -> subprocess.CompletedProcess[str]:
    exe = shutil.which(cmd[0])
    if not exe:
        raise LandError(f"{cmd[0]} is not installed")
    # These make gh colour its JSON even when no terminal reads it.
    env = {k: v for k, v in os.environ.items() if k.upper() not in ("GH_FORCE_TTY", "CLICOLOR_FORCE")}
    try:
        done = subprocess.run(
            [exe, *cmd[1:]], stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8", errors="replace",
            timeout=120, env=env | {"GIT_TERMINAL_PROMPT": "0", "GH_PROMPT_DISABLED": "1", "NO_COLOR": "1"})
    except (OSError, subprocess.TimeoutExpired) as error:
        raise LandError(f"{' '.join(cmd[:3])}: {error}") from error
    if done.returncode not in ok_codes:
        raise LandError(f"{' '.join(cmd[:3])} failed: {done.stderr.strip() or f'exit {done.returncode}'}")
    return done


def gh(*args: str) -> str:
    return run(["gh", *args]).stdout


def git(*args: str, ok_codes: tuple[int, ...] = (0,)) -> subprocess.CompletedProcess[str]:
    return run(["git", *args], ok_codes)


def read_protection(*args: str) -> tuple[object | None, bool]:
    """An API answer about a branch, and whether it could be read. "Not protected" and a plan
    without the feature are answers; any other refusal may hide a rule."""
    try:
        return json.loads(gh(*args)), True
    except LandError as error:
        if re.search(r"Branch not protected|Upgrade to GitHub", str(error)):
            return None, True
        if re.search(r"HTTP (403|404)", str(error)):
            return None, False
        raise


# ------------------------------------------------------------------ GitHub state


def locate(pr: str | None) -> tuple[str, str, str, int, str]:
    """Host, owner, repository, number and URL of a PR given as a number, URL, branch or nothing."""
    url = json.loads(gh("pr", "view", *([pr] if pr else []), "--json", "url"))["url"]
    match = re.fullmatch(r"https?://([^/]+)/([^/]+)/([^/]+)/pull/(\d+)", url)
    if not match:
        raise LandError(f"unexpected PR address: {url}")
    host, owner, name, number = match.groups()
    return host, owner, name, int(number), url


def read_rules(host: str, owner: str, name: str, base: str) -> dict:
    """Rule types, required checks as (name, app or None), allowed merge methods, and whether threads must be
    resolved, the branch up to date, and more than any one approval given."""
    branch = quote(base, safe="")
    api = ("api", "--hostname", host)
    types, required, methods = set(), set(), None
    resolve = strict = special = False
    rules, readable = read_protection(*api, f"repos/{owner}/{name}/rules/branches/{branch}?per_page=100")
    for rule in rules or []:
        types.add(rule["type"])
        values = rule.get("parameters") or {}
        if rule["type"] == "required_status_checks":
            required |= {(c["context"], c.get("integration_id")) for c in values.get("required_status_checks") or []}
            strict = strict or bool(values.get("strict_required_status_checks_policy"))
        if rule["type"] == "pull_request":
            resolve = resolve or bool(values.get("required_review_thread_resolution"))
            special = special or bool(values.get("require_code_owner_review") or values.get("required_reviewers")
                                      or (values.get("required_approving_review_count") or 0) > 1)
            if allowed := values.get("allowed_merge_methods"):
                methods = set(allowed) if methods is None else methods & set(allowed)
    classic, classic_readable = read_protection(*api, f"repos/{owner}/{name}/branches/{branch}/protection")
    if not (readable and classic_readable) or len(rules or []) >= 100:  # a full page may hide more
        types.add("branch protection that could not be read")
    if isinstance(classic, dict):
        checks = classic.get("required_status_checks") or {}
        required |= {(c["context"], c.get("app_id")) for c in checks.get("checks") or []}
        required |= {(name, None) for name in checks.get("contexts") or []}
        strict = strict or bool(checks.get("strict"))
        resolve = resolve or bool((classic.get("required_conversation_resolution") or {}).get("enabled"))
        reviews = classic.get("required_pull_request_reviews") or {}
        special = special or bool(reviews.get("require_code_owner_reviews")
                                  or (reviews.get("required_approving_review_count") or 0) > 1)
        for key in ("required_signatures", "required_linear_history", "lock_branch", "restrictions"):
            value = classic.get(key)
            if value and (key == "restrictions" or value.get("enabled")):
                types.add(key)
    return {"rules": types, "required": required, "methods": methods, "resolve": resolve, "strict": strict,
            "special": special}


def snapshot(pr: str | None) -> dict:
    host, owner, name, number, url = locate(pr)
    answer = json.loads(gh(
        "api", "graphql", "--hostname", host, "-f", f"query={QUERY}",
        "-f", f"owner={owner}", "-f", f"name={name}", "-F", f"number={number}",
    ))
    repo = answer["data"]["repository"]
    pull = repo["pullRequest"]
    rules = read_rules(host, owner, name, pull["baseRefName"])
    if (((pull["baseRef"] or {}).get("branchProtectionRule")) or {}).get("requiresDeployments"):
        rules["rules"].add("required_deployments")
    behind = 0
    if rules["strict"] and pull["state"] == "OPEN":  # GitHub reports BLOCKED, not BEHIND, while an approval is missing
        compare = f"repos/{owner}/{name}/compare/{quote(pull['baseRefName'], safe='')}...{pull['headRefOid']}"
        behind = json.loads(gh("api", "--hostname", host, compare))["behind_by"]
    return {
        "host": host, "owner": owner, "name": name, "viewer": answer["data"]["viewer"]["login"], "repo": repo,
        "pr": pull, "checks": latest_checks(pull), "behind": behind, **rules,
    }


def is_person(author: dict | None) -> bool:
    # A deleted account has no author; treat it as a person so its thread is not waved through.
    return not author or author.get("__typename") not in ("Bot", "App")


def team_approvals(snap: dict) -> int:
    """How many recent merged PRs were approved between people: by someone other than the viewer,
    or by the viewer for someone else."""
    def other(author: dict | None) -> bool:
        return is_person(author) and (author or {}).get("login") != snap["viewer"]

    return sum(
        any(r["state"] == "APPROVED" and is_person(r["author"]) and (other(r["author"]) or other(pull["author"]))
            for r in pull["latestOpinionatedReviews"]["nodes"])
        for pull in snap["repo"]["pullRequests"]["nodes"]
    )


def plain(text: object) -> str:
    """Third-party text on one line, without control characters."""
    return re.sub(r"[\s\x00-\x1f\x7f-\x9f]+", " ", str(text or ""))


def never_started(snap: dict, item: dict, checks: list[dict]) -> str:
    """How to rerun a job that GitHub cancelled because it had no runner free. The change is not to blame."""
    link = re.search(r"/actions/runs/(\d+)/job/(\d+)", item["link"])
    if not (item["cancelled"] and link):
        return ""
    repo = f"{snap['owner']}/{snap['name']}"
    try:
        notes = json.loads(gh("api", "--hostname", snap["host"], f"repos/{repo}/check-runs/{link[2]}/annotations"))
        if not any("not acquired by Runner" in str(note.get("message")) for note in notes):
            return ""
    except (LandError, ValueError, AttributeError, TypeError):
        return ""  # only a hint
    where = repo if snap["host"] == "github.com" else f"{snap['host']}/{repo}"
    # --failed also reruns the jobs of the run that did fail or still may, and those need a look first
    real = any(c["bucket"] in ("fail", "pending") and not c["cancelled"] and f"/actions/runs/{link[1]}/" in c["link"] for c in checks)
    which = f"--job {link[2]}" if real else f"{link[1]} --failed"
    return f"no runner was free, so it never started. Rerun it: gh run rerun {which} -R {where}"


def latest_checks(pull: dict) -> list[dict]:
    """The newest run of each check on the head commit, as pass, skipping, pending or fail."""
    latest: dict[tuple, dict] = {}
    for node in ((pull["statusCheckRollup"] or {}).get("contexts") or {}).get("nodes") or []:
        suite = node.get("checkSuite") or {}
        workflow = suite.get("workflowRun") or {}
        app = (suite.get("app") or {}).get("databaseId")
        done = "state" in node or node["status"] == "COMPLETED"
        # A run without times is the newest while it waits to start, and the oldest once it is over.
        when = node.get("startedAt") or node.get("createdAt") or node.get("completedAt") or ("" if done else "9")
        result = node.get("state") or (node["conclusion"] if done else "PENDING")
        bucket = {"SUCCESS": "pass", "NEUTRAL": "pass", "SKIPPED": "skipping",
                  "PENDING": "pending", "EXPECTED": "pending"}.get(result, "fail")
        kind = workflow.get("workflow") or {}
        # By ID: two workflows can have the same name.
        source = app, workflow.get("event"), kind.get("databaseId") or kind.get("name") or node["name"]
        key = node["name"], source
        if key not in latest or when >= latest[key]["when"]:
            latest[key] = {"name": node["name"], "app": app, "bucket": bucket, "when": when,
                           "cancelled": result in ("CANCELLED", "STALE"),
                           "source": source, "workflow": kind.get("name") or node["name"],
                           "required": node["isRequired"], "link": node.get("link") or ""}
    return list(latest.values())


def open_threads(snap: dict) -> list[dict]:
    threads = []
    for thread in snap["pr"]["reviewThreads"]["nodes"]:
        if thread["isResolved"]:
            continue
        comments = thread["comments"]["nodes"]
        first = (comments or [{}])[0]
        logins = [(c["author"] or {}).get("login") or "unknown" for c in comments]
        others = {login for c, login in zip(comments, logins) if is_person(c["author"]) and login != snap["viewer"]}
        if thread["comments"]["pageInfo"]["hasNextPage"] or not comments:
            others.add("unknown")
        threads.append({
            "where": f"{thread['path']}:{thread['line'] or '?'}", "login": ", ".join(dict.fromkeys(logins)),
            "url": first.get("url") or "", "others": others,
            "text": plain(first.get("body"))[:160],
        })
    return threads


def evaluate(snap: dict, args: argparse.Namespace) -> tuple[list[str], list[str], bool]:
    """What blocks the merge, what is still pending, and whether the merge needs --admin."""
    pull, blockers, waiting = snap["pr"], [], []
    if pull["state"] != "OPEN":
        return [f"the PR is {pull['state'].lower()}"], [], False
    if args.head is not None and args.head.lower() != pull["headRefOid"]:
        blockers.append(f"the PR is at {pull['headRefOid']}, not the reviewed {args.head or '(empty)'}: "
                        "review the new commits, and pass the full commit ID")
    if getattr(args, "base", None) and args.base != pull["baseRefName"]:
        blockers.append(f"the PR is now for {pull['baseRefName']}, not {args.base}: review it against that branch")
    if pull["isDraft"]:
        blockers.append("the PR is a draft")

    buckets: dict[str, list[str]] = {}
    for item in snap["checks"]:
        buckets.setdefault(item["bucket"], []).append(item["name"])
    if failed := buckets.get("fail"):
        blockers.append(f"failed checks: {', '.join(dict.fromkeys(failed))}")
    waiting += dict.fromkeys(buckets.get("pending", []))
    # GitHub says which reported checks are the required ones: another app can use the same name.
    reported = {(item["name"], app) for item in snap["checks"] if item["required"] for app in (item["app"], None, -1)}
    missing = sorted({name for name, app in snap["required"] - reported})
    waiting += [f"{name} (required, not started)" for name in missing]
    test_merge = ((pull["potentialMergeCommit"] or {}).get("statusCheckRollup") or {}).get("state")
    if test_merge in ("FAILURE", "ERROR"):
        blockers.append("a check failed on GitHub's test merge commit")
    elif test_merge in ("PENDING", "EXPECTED"):
        waiting.append("a check on GitHub's test merge commit")
    if not snap["checks"] and not missing and not args.allow_no_checks:
        blockers.append("no checks reported: if this repository has none, pass --allow-no-checks")

    if pull["mergeable"] == "CONFLICTING" or pull["mergeStateStatus"] == "DIRTY":
        blockers.append(f"conflicts with {pull['baseRefName']}")
    elif "UNKNOWN" in (pull["mergeable"], pull["mergeStateStatus"]):
        waiting.append("GitHub is still working out whether the PR can merge")
    if pull["mergeStateStatus"] == "BEHIND" or snap["behind"]:
        blockers.append(f"behind {pull['baseRefName']}, which must be merged in first")

    threads = open_threads(snap)
    if people := [t for t in threads if t["others"]]:
        names = ", ".join(sorted(set().union(*(t["others"] for t in people))))
        blockers.append(f"{len(people)} unresolved thread(s) from {names}: that person or the user must resolve them")
    if len(threads) > len(people) and not args.threads_handled:
        blockers.append("unresolved threads from bots or the user: handle each one, then pass --threads-handled")
    if threads and snap["resolve"]:
        blockers.append("this repository requires every thread to be resolved")
    for what, page in (("review threads", pull["reviewThreads"]), ("reviews", pull["latestOpinionatedReviews"]),
                       ("review requests", pull["reviewRequests"]),
                       ("checks", (pull["statusCheckRollup"] or {}).get("contexts"))):
        if page and page["pageInfo"]["hasNextPage"]:
            blockers.append(f"more than 100 {what}: this script cannot see them all, so merge on GitHub")

    # reviewDecision is empty when no review is required, and ignores reviewers without write access.
    objections = [r["author"] for r in pull["latestOpinionatedReviews"]["nodes"] if r["state"] == "CHANGES_REQUESTED"]
    if pull["reviewDecision"] == "CHANGES_REQUESTED" or any(is_person(author) for author in objections):
        names = ", ".join(sorted((author or {}).get("login") or "unknown" for author in objections))
        blockers.append(f"changes requested by {names or 'a reviewer'}")
    elif objections and not args.threads_handled:
        blockers.append("a bot requested changes: handle them, then pass --threads-handled")
    asked = [r["requestedReviewer"] or {} for r in pull["reviewRequests"]["nodes"]]
    asked = [r.get("login") or r.get("name") or "someone" for r in asked if r.get("__typename") in ("User", "Team", None)]
    if asked and not args.bypass_confirmed:
        blockers.append(f"waiting for a review from {', '.join(asked)}: ask the user before merging without it")

    needs_admin = pull["reviewDecision"] == "REVIEW_REQUIRED"
    if needs_admin:
        if not args.admin:
            blockers.append("an approving review is required: --admin bypasses only this")
        else:
            if snap["repo"]["viewerPermission"] != "ADMIN":
                blockers.append("an approving review is required and you are not an admin here")
            if unknown := sorted(snap["rules"] - KNOWN_RULES):
                blockers.append(f"--admin would also bypass rules this script cannot check: {', '.join(unknown)}")
            if snap["special"] and not args.bypass_confirmed:
                blockers.append("the rules ask for several approvals or a particular reviewer: "
                                "ask the user before bypassing them")
            others = team_approvals(snap)
            if others >= TEAM_APPROVALS and not args.bypass_confirmed:
                blockers.append(
                    f"people reviewed each other in {others} of the last {len(snap['repo']['pullRequests']['nodes'])} merged PRs, "
                    "so a team reviews here: ask the user before bypassing the review")
    elif pull["mergeStateStatus"] == "BLOCKED" and not blockers and not waiting:
        blockers.append("GitHub blocks the merge for a reason this script does not know: see the PR page")
    return blockers, waiting, needs_admin


def merge_method(snap: dict, wanted: str | None) -> str:
    repo = snap["repo"]
    allowed = [m for m, key in (("squash", "squashMergeAllowed"), ("merge", "mergeCommitAllowed"),
                                ("rebase", "rebaseMergeAllowed"))
               if repo[key] and (snap["methods"] is None or m in snap["methods"])]
    if not allowed or (wanted and wanted not in allowed):
        raise LandError(f"merge method {wanted or 'any'} is not allowed here; allowed: {', '.join(allowed) or 'none'}")
    return wanted or allowed[0]


# --------------------------------------------------------------------- local git


def real_host(host: str) -> str:
    """The host an SSH name stands for, such as github.com for the alias "github.com-work"."""
    try:
        settings = run(["ssh", "-G", host]).stdout
    except LandError:
        return host.lower()
    match = re.search(r"^hostname (\S+)", settings, re.M)
    return (match[1] if match else host).lower()


def matching_remote(snap: dict) -> str | None:
    """The remote for the PR's repository when the current folder is a checkout of it."""
    if not shutil.which("git"):
        return None
    found = git("rev-parse", "--git-dir", ok_codes=(0, 128))
    if found.returncode and "safe.directory" in found.stderr:  # common in containers; without this, unpushed work would go unnoticed
        raise LandError(f"git does not trust this checkout: {plain(found.stderr)}")
    if found.returncode:
        return None
    wanted = re.escape(f"{snap['owner']}/{snap['name']}")
    for line in git("config", "--get-regexp", r"^remote\..*\.url$", ok_codes=(0, 1)).stdout.splitlines():
        key, _, url = line.partition(" ")
        if not re.search(rf"[/:]{wanted}(\.git)?/?$", url, re.I):
            continue
        host = re.match(r"(?:[a-z+]+://)?(?:[^@/]+@)?([^/:]+)[:/]", url, re.I)
        if host:
            ssh = not re.match(r"(?!ssh|git\+ssh)[a-z+]+://", url, re.I) and re.fullmatch(r"\w[\w.-]+", host[1])
            written, wanted_host = host[1].lower(), snap["host"].lower()
            names = {written, real_host(host[1]) if ssh else written}  # SSH may send github.com itself through a proxy
            # An alias SSH does not know here may come from another config file: accept "github-work" and "github.com-work".
            alias = all("." not in name for name in names) or (ssh and written.startswith((f"{wanted_host}-", f"{wanted_host}_")))
            if not alias and not any(f".{name}".endswith(f".{wanted_host}") for name in names):
                continue
        return key.removeprefix("remote.").removesuffix(".url")
    return None


def fetch_head(snap: dict, remote: str) -> None:
    """Get the PR's head commit when it was pushed from elsewhere, so local work can be compared."""
    head = snap["pr"]["headRefOid"]
    if git("cat-file", "-e", f"{head}^{{commit}}", ok_codes=(0, 1, 128)).returncode:
        git("fetch", "--no-tags", remote, f"refs/pull/{snap['pr']['number']}/head", ok_codes=(0, 1, 128))


def branch_tip(branch: str) -> str | None:
    return git("rev-parse", "--verify", "--quiet", f"refs/heads/{branch}", ok_codes=(0, 1)).stdout.strip() or None


def contained(commit: str, head: str) -> bool:
    """Whether the PR head contains a local commit. An unknown head counts as no."""
    return commit == head or git("merge-base", "--is-ancestor", commit, head, ok_codes=(0, 1, 128)).returncode == 0


def local_state(snap: dict) -> tuple[list[str], list[str]]:
    """Local work the PR lacks: blockers and notes."""
    pull = snap["pr"]
    remote = None if pull["isCrossRepository"] else matching_remote(snap)
    if not remote:
        return [], []
    fetch_head(snap, remote)
    blockers, notes = [], []
    tip = branch_tip(pull["headRefName"])
    if tip and not contained(tip, pull["headRefOid"]):
        blockers.append(f"local branch {pull['headRefName']} is at {tip[:12]}, which the PR does not contain: push or fetch")
    current = git("symbolic-ref", "--short", "-q", "HEAD", ok_codes=(0, 1)).stdout.strip()
    if current == pull["headRefName"] and git("status", "--porcelain").stdout.strip():
        notes.append("the checkout has uncommitted changes that are not in the PR")
    return blockers, notes


# ---------------------------------------------------------------------- commands


def report(snap: dict, blockers: list[str], waiting: list[str], notes: list[str], needs_admin: bool) -> int:
    pull = snap["pr"]
    print(f"{pull['url']}  {plain(pull['title'])}")
    print(f"head {pull['headRefOid']}  into {pull['baseRefName']}  {snap['repo']['visibility'].lower()} repository")
    print(f"{pull['changedFiles']} files, +{pull['additions']} -{pull['deletions']}, by {(pull['author'] or {}).get('login', 'unknown')}"
          + (", from a fork" if pull["isCrossRepository"] else ""))
    counts: dict[str, int] = {}
    for item in snap["checks"]:
        counts[item["bucket"]] = counts.get(item["bucket"], 0) + 1
        if item["bucket"] == "fail":
            print(f"FAILED {plain(item['name'])}  {item['link']}")
            if hint := never_started(snap, item, snap["checks"]):
                print(f"  {hint}")
    print("checks: " + (", ".join(f"{n} {bucket}" for bucket, n in sorted(counts.items())) or "none"))
    for thread in open_threads(snap):
        print(f"THREAD {plain(thread['where'])} {thread['login']}: {thread['text']}  {thread['url']}")
    for note in notes:
        print(f"NOTE {note}")
    for item in waiting:
        print(f"WAITING {plain(item)}")
    for item in blockers:
        print(f"BLOCKED {plain(item)}")
    if blockers:
        return EXIT_ACTION
    if waiting:
        return EXIT_WAITING
    print("READY" + (" with --admin (only the approving review is missing)" if needs_admin else ""))
    return EXIT_OK


def examine(args: argparse.Namespace, snap: dict | None = None) -> tuple[dict, list[str], list[str], list[str], bool]:
    snap = snap or snapshot(args.pr)
    blockers, waiting, needs_admin = evaluate(snap, args)
    local, notes = local_state(snap) if snap["pr"]["state"] == "OPEN" else ([], [])
    return snap, blockers + local, waiting, notes, needs_admin


def cmd_status(args: argparse.Namespace) -> int:
    return report(*examine(args))


def patiently(ask: Callable[[], dict], args: argparse.Namespace, start: float) -> dict:
    """An answer from GitHub, asking again after a few errors in a row."""
    errors = 0
    while True:
        try:
            return ask()
        except (LandError, json.JSONDecodeError):
            errors += 1
            if errors > 3 or time.monotonic() - start >= args.timeout:
                raise
            time.sleep(max(0, min(args.interval, args.timeout - (time.monotonic() - start))))


def commit_checks(snap: dict, commit: str) -> dict:
    """The checks of a commit on the base branch, and the newest commit there."""
    answer = json.loads(gh(
        "api", "graphql", "--hostname", snap["host"], "-f", f"query={COMMIT_QUERY}",
        "-f", f"owner={snap['owner']}", "-f", f"name={snap['name']}", "-F", f"number={snap['pr']['number']}",
        "-f", f"commit={commit}", "-f", f"base=refs/heads/{snap['pr']['baseRefName']}",
    ))["data"]["repository"]
    rollup = (answer["object"] or {}).get("statusCheckRollup")
    return {"checks": latest_checks({"statusCheckRollup": rollup}), "tip": ((answer["ref"] or {}).get("target") or {}).get("oid"),
            "more": bool(rollup and rollup["contexts"]["pageInfo"]["hasNextPage"])}


def wait_for_base(snap: dict, args: argparse.Namespace, start: float) -> int:
    """Follow the checks of the merge commit. When a newer push cancelled some, follow the newest commit instead."""
    base, merged = snap["pr"]["baseRefName"], (snap["pr"]["mergeCommit"] or {}).get("oid")
    if not merged:
        raise LandError("GitHub does not name the merge commit yet: try again")
    commit, owed = merged, {}  # owed: cancelled checks that must run on the newer commit
    known, since = None, time.monotonic()
    print(f"{snap['pr']['url']} is merged as {merged}")
    while True:
        state = patiently(lambda: commit_checks(snap, commit), args, start)
        checks, tip = state["checks"], state["tip"]
        late = time.monotonic() - start >= args.timeout
        failed = [c for c in checks if c["bucket"] == "fail"]
        pending = [c["name"] for c in checks if c["bucket"] == "pending"]
        superseded = False
        if failed and all(c["cancelled"] for c in failed) and tip and tip != commit:
            compare = f"repos/{snap['owner']}/{snap['name']}/compare/{merged}...{tip}"
            superseded = patiently(lambda: json.loads(gh("api", "--hostname", snap["host"], compare)), args, start)["status"] == "ahead"
        if failed and not superseded:
            for item in failed:
                print(f"FAILED {plain(item['name'])}{' (cancelled)' if item['cancelled'] else ''}  {item['link']}")
                if hint := never_started(snap, item, checks):
                    print(f"  {hint}")
            print(f"checks failed on {base} at {commit}")
            return EXIT_ACTION
        if state["more"]:
            print("more than 100 checks: this script cannot see them all, so look on GitHub")
            return EXIT_ACTION
        # Workflows register one by one, some only after another has finished: believe a finished
        # list only when it has stayed the same for a while.
        if pending or (found := {(c["source"], c["name"], c["when"]) for c in checks}) != known:
            known, since = None if pending else found, time.monotonic()
        settled = not pending and time.monotonic() - since >= NO_CHECKS_GRACE
        if superseded and settled and not late:
            print(f"a newer push cancelled checks of {commit[:12]}; following {tip}, which contains the merge")
            owed |= {(c["source"], c["name"]): c["workflow"] for c in failed}
            commit, known, since = tip, None, time.monotonic()
            continue
        ran = {c["source"] for c in checks if c["bucket"] == "pass"}
        # A matrix job cancelled early has no final name, so its workflow counts, unless the job itself was skipped.
        skipped = {(c["source"], c["name"]) for c in checks if c["bucket"] == "skipping"}
        absent = sorted({name for job, name in owed.items() if job[0] not in ran or job in skipped})
        if settled and not superseded:
            if absent:
                print(f"cancelled and not run again on {base} at {commit}: {plain(', '.join(absent))}")
                return EXIT_ACTION
            if ran:
                print(f"PASSED {sum(c['bucket'] == 'pass' for c in checks)} checks on {base} at {commit}")
                return EXIT_OK
            print(f"NO CHECKS ran on {base} at {commit}: nothing confirms that the merge works")
            return EXIT_OK if args.allow_no_checks else EXIT_ACTION
        if late:
            for name in dict.fromkeys(pending or absent or [f"more checks may still start: this takes a --timeout above {NO_CHECKS_GRACE}"]):
                print(f"WAITING {plain(name)}")
            return EXIT_WAITING
        time.sleep(max(0, min(args.interval, args.timeout - (time.monotonic() - start))))


def cmd_wait(args: argparse.Namespace) -> int:
    start = time.monotonic()
    while True:
        snap = patiently(lambda: snapshot(args.pr), args, start)
        elapsed = time.monotonic() - start
        if snap["pr"]["state"] == "MERGED":
            return wait_for_base(snap, args, start)
        blockers, waiting, _ = evaluate(snap, args)
        failed = any(re.match(r"failed checks|a check failed|the PR is|conflicts with", b) for b in blockers)
        unregistered = not snap["checks"] and not args.allow_no_checks and elapsed < NO_CHECKS_GRACE
        if failed or not (waiting or unregistered) or elapsed >= args.timeout:
            return report(*examine(args, snap))
        time.sleep(args.interval)


def cmd_merge(args: argparse.Namespace) -> int:
    for _ in range(5):
        snap, blockers, waiting, notes, needs_admin = examine(args)
        if blockers or "UNKNOWN" not in (snap["pr"]["mergeable"], snap["pr"]["mergeStateStatus"]):
            break
        time.sleep(args.interval)
    method = merge_method(snap, args.method)
    if code := report(snap, blockers, waiting, notes, needs_admin):
        print("not merged")
        return code
    pull = snap["pr"]
    gh("pr", "merge", pull["url"], f"--{method}", "--match-head-commit", pull["headRefOid"],
       *(["--admin"] if needs_admin else []))
    for _ in range(10):
        state = json.loads(gh("pr", "view", pull["url"], "--json", "state,mergeCommit"))
        if state["state"] == "MERGED":
            print(f"merged ({method}{', admin' if needs_admin else ''}) as {(state['mergeCommit'] or {}).get('oid', 'unknown')}")
            return EXIT_OK
        time.sleep(args.interval)
    print("GitHub accepted the merge but has not finished it (a merge queue?): check again with status")
    return EXIT_WAITING


def remove_worktree(folder: str, primary: str) -> str | None:
    """Remove a linked worktree that holds nothing of its own; otherwise say why it stays."""
    path = Path(folder)
    if redirected := [name for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE") if name in os.environ]:
        return f"{redirected[0]} is set, so git would look at another folder than its worktree {folder}: unset it"
    if not path.is_dir():
        return f"the folder of its worktree {folder} is missing: run 'git worktree prune' if it is gone for good"
    if Path.cwd().resolve().is_relative_to(path.resolve()):
        return f"this command runs inside its worktree {folder}: run it from {primary}"
    # git removes ignored files, such as local settings, without a word.
    status = git("-C", folder, "status", "--porcelain", "-z", "--untracked-files=normal", "--ignored").stdout
    lines = [line for line in status.split("\0") if line]
    if any(not line.startswith("!! ") for line in lines):
        return f"its worktree {folder} has uncommitted changes"
    # git status says nothing about edits to files marked assume-unchanged (lower case) or skip-worktree (S).
    marked = [line[2:] for line in git("-C", folder, "ls-files", "-v", "-z").stdout.split("\0") if line and (line[0].islower() or line[0] == "S")]
    if hidden := [name for name in marked if os.path.lexists(path / name) or re.search("[\ufffd\n]", name)]:  # or a name that was not read exactly
        return f"its worktree {folder} has files whose changes git was told to ignore: {plain(', '.join(hidden[:5]))}"
    # Folders end in "/". A file called .venv is not a cache.
    if own := [name for line in lines if not (name := line[3:]).endswith("/") or name.rstrip("/").rsplit("/", 1)[-1] not in CACHES]:
        return f"its worktree {folder} has ignored files that would be lost: {plain(', '.join(own[:5]))}{', ...' if len(own) > 5 else ''}"
    try:
        git("worktree", "remove", folder)
    except LandError as error:
        return f"its worktree {folder} could not be removed: {plain(error)}"
    print(f"removed worktree {folder}")
    return None


def cmd_cleanup(args: argparse.Namespace) -> int:
    snap = snapshot(args.pr)
    pull = snap["pr"]
    if pull["state"] != "MERGED":
        raise LandError(f"the PR is {pull['state'].lower()}, not merged: nothing cleaned up")
    remote = matching_remote(snap)
    if not remote:
        raise LandError(f"run cleanup inside a checkout of {snap['owner']}/{snap['name']}")
    base, branch = pull["baseRefName"], pull["headRefName"]
    entries = [dict(line.partition(" ")[::2] for line in block.splitlines())
               for block in git("worktree", "list", "--porcelain").stdout.strip().split("\n\n")]
    primary = entries[0]
    if "bare" in primary:
        raise LandError("the main repository is bare: clean up by hand")
    here = ("-C", primary["worktree"])
    on = primary.get("branch", "").removeprefix("refs/heads/")
    tip = None if pull["isCrossRepository"] or branch == base else branch_tip(branch)
    kept, code = None, EXIT_OK
    if tip:
        fetch_head(snap, remote)
    if tip and not contained(tip, pull["headRefOid"]):
        kept = "it has commits that were not in the merged PR"
    elif tip and (linked := [e["worktree"] for e in entries[1:] if e.get("branch") == f"refs/heads/{branch}"]):
        kept = (remove_worktree(linked[0], primary["worktree"]) if args.remove_worktree
                else f"the worktree {linked[0]} uses it: --remove-worktree removes both")
    if tip and not kept and on == branch:
        if git(*here, "status", "--porcelain").stdout.strip():
            kept = "its checkout has uncommitted changes"
        else:
            git(*here, "switch", "--no-overwrite-ignore", base)
            on = base
    if on == base:
        try:
            git(*here, "fetch", remote, f"refs/heads/{base}")
            git(*here, "merge", "--ff-only", "--no-overwrite-ignore", "FETCH_HEAD")
            print(f"{base} is up to date in {primary['worktree']}")
        except LandError as error:
            print(f"{base} was not updated: {error}")
            code = EXIT_ACTION
    else:
        print(f"{primary['worktree']} stays on {on or 'a detached commit'}; {base} was not updated")
    if kept:
        print(f"kept local branch {branch}: {kept}")
        return EXIT_ACTION
    if tip:
        if branch_tip(branch) != tip:
            raise LandError(f"local branch {branch} changed during cleanup: kept")
        # A squash merge is not an ancestor, so 'branch -d' refuses. -D still keeps a branch in a rebase or bisect.
        git("branch", "-D", branch)
        print(f"deleted local branch {branch} (was {tip})")
    return code


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    if sys.version_info < (3, 12):
        print("error: Python 3.12 or newer is needed; 'uv run' downloads one", file=sys.stderr)
        return EXIT_ERROR
    # Windows looks in the current folder first, so a repository could supply its own "gh" or "git".
    os.environ["NoDefaultCurrentDirectoryInExePath"] = "1"
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    for name, action in (("status", cmd_status), ("wait", cmd_wait), ("merge", cmd_merge), ("cleanup", cmd_cleanup)):
        sub = commands.add_parser(name)
        sub.set_defaults(action=action)
        sub.add_argument("pr", nargs="?", help="PR number, URL or branch (default: the current branch's PR)")
        if name == "cleanup":
            sub.add_argument("--remove-worktree", action="store_true",
                             help="also remove the branch's own worktree when nothing in it would be lost")
            continue
        sub.add_argument("--head", required=name == "merge", help="full ID of the commit that was reviewed")
        sub.add_argument("--admin", action="store_true", help="bypass a missing approving review, and nothing else")
        sub.add_argument("--bypass-confirmed", action="store_true",
                         help="the user agreed to merge this PR without a teammate's review")
        sub.add_argument("--threads-handled", action="store_true",
                         help="every open thread and change request from a bot, and every thread from the user, was fixed "
                              "or declined with a reason")
        sub.add_argument("--allow-no-checks", action="store_true", help="this repository has no CI")
        sub.add_argument("--interval", type=float, default=15 if name == "wait" else 3, help="seconds between polls")
        if name == "wait":
            sub.add_argument("--timeout", type=float, default=540, help="give up after this many seconds (default 540)")
        if name == "merge":
            sub.add_argument("--base", required=True, help="the branch the PR was reviewed against")
            sub.add_argument("--method", choices=("squash", "merge", "rebase"), help="default: squash when allowed")
    args = parser.parse_args(argv)
    try:
        return args.action(args)
    except LandError as error:
        print(f"error: {error}", file=sys.stderr)
        return EXIT_ERROR
    except json.JSONDecodeError as error:
        print(f"error: gh gave an answer that is not JSON: {error}", file=sys.stderr)
        return EXIT_ERROR


if __name__ == "__main__":
    sys.exit(main())
