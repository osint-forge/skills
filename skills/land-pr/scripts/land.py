#!/usr/bin/env python3
# /// script
# requires-python = ">=3.13"
# dependencies = []
# ///
"""Check, wait for, merge and clean up after one GitHub pull request.

  status   show what still blocks the merge
  wait     wait for the checks, stopping at the first failure
  merge    check everything again, then merge exactly the reviewed commit
  cleanup  after the merge, update the base branch and delete the local branch

Exit codes: 0 ready or done, 1 needs action, 2 error, 8 still waiting.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import time
from urllib.parse import quote

EXIT_OK, EXIT_ACTION, EXIT_ERROR, EXIT_WAITING = 0, 1, 2, 8
# Rules whose state this script checks itself or that a merge cannot break. --admin skips every
# rule at once, so any other rule stops an admin merge instead of being bypassed unseen.
KNOWN_RULES = {
    "pull_request", "required_status_checks", "deletion", "non_fast_forward", "creation", "copilot_code_review",
}
TEAM_APPROVALS = 3  # this many recent PRs approved by other people means a team reviews here
NO_CHECKS_GRACE = 60  # seconds for GitHub to register checks after a push

QUERY = """query($owner: String!, $name: String!, $number: Int!) {
  viewer { login }
  repository(owner: $owner, name: $name) {
    visibility viewerPermission squashMergeAllowed mergeCommitAllowed rebaseMergeAllowed
    pullRequest(number: $number) {
      number url title state isDraft headRefOid headRefName baseRefName isCrossRepository
      mergeable mergeStateStatus reviewDecision changedFiles additions deletions
      author { login } mergeCommit { oid }
      potentialMergeCommit { statusCheckRollup { state } }
      statusCheckRollup { contexts(first: 100) { nodes {
        ... on CheckRun { name isRequired(pullRequestNumber: $number) }
        ... on StatusContext { name: context isRequired(pullRequestNumber: $number) } } } }
      latestOpinionatedReviews(first: 100) { nodes { state author { __typename login } } }
      reviewRequests(first: 50) { nodes { requestedReviewer {
        __typename ... on User { login } ... on Team { name } } } }
      reviewThreads(first: 100) { pageInfo { hasNextPage } nodes { isResolved path line
        comments(first: 100) { pageInfo { hasNextPage } nodes { url body author { __typename login } } } } }
    }
    pullRequests(states: MERGED, first: 20, orderBy: {field: CREATED_AT, direction: DESC}) {
      nodes { latestOpinionatedReviews(first: 100) { nodes { state author { __typename login } } } } }
  }
}"""


class LandError(Exception):
    pass


def run(cmd: list[str], ok_codes: tuple[int, ...] = (0,)) -> subprocess.CompletedProcess[str]:
    exe = shutil.which(cmd[0])
    if not exe:
        raise LandError(f"{cmd[0]} is not installed")
    try:
        done = subprocess.run([exe, *cmd[1:]], capture_output=True, encoding="utf-8", errors="replace", timeout=120)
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


def read_checks(url: str) -> list[dict]:
    try:
        return json.loads(gh("pr", "checks", url, "--json", "name,bucket,workflow,link"))
    except LandError as error:
        if "no checks reported" in str(error):
            return []
        raise


def read_rules(host: str, owner: str, name: str, base: str) -> dict:
    """Rule types, required check names, allowed merge methods, and whether threads must be
    resolved and the branch up to date."""
    branch = quote(base, safe="")
    api = ("api", "--hostname", host)
    types, required, methods, resolve, strict = set(), set(), None, False, False
    rules, readable = read_protection(*api, f"repos/{owner}/{name}/rules/branches/{branch}?per_page=100")
    for rule in rules or []:
        types.add(rule["type"])
        values = rule.get("parameters") or {}
        if rule["type"] == "required_status_checks":
            required |= {c["context"] for c in values.get("required_status_checks") or []}
            strict = strict or bool(values.get("strict_required_status_checks_policy"))
        if rule["type"] == "pull_request":
            resolve = resolve or bool(values.get("required_review_thread_resolution"))
            if allowed := values.get("allowed_merge_methods"):
                methods = set(allowed) if methods is None else methods & set(allowed)
    classic, classic_readable = read_protection(*api, f"repos/{owner}/{name}/branches/{branch}/protection")
    if not (readable and classic_readable):
        types.add("branch protection that could not be read")
    if isinstance(classic, dict):
        checks = classic.get("required_status_checks") or {}
        required |= set(checks.get("contexts") or [])
        strict = strict or bool(checks.get("strict"))
        resolve = resolve or bool((classic.get("required_conversation_resolution") or {}).get("enabled"))
        for key in ("required_signatures", "required_linear_history", "lock_branch", "restrictions"):
            value = classic.get(key)
            if value and (key == "restrictions" or value.get("enabled")):
                types.add(key)
    return {"rules": types, "required": required, "methods": methods, "resolve": resolve, "strict": strict}


def snapshot(pr: str | None) -> dict:
    host, owner, name, number, url = locate(pr)
    # Checks first: if a push lands in between, the head below no longer matches --head.
    checks = read_checks(url)
    answer = json.loads(gh(
        "api", "graphql", "--hostname", host, "-f", f"query={QUERY}",
        "-f", f"owner={owner}", "-f", f"name={name}", "-F", f"number={number}",
    ))
    repo = answer["data"]["repository"]
    pull = repo["pullRequest"]
    rules = read_rules(host, owner, name, pull["baseRefName"])
    behind = 0
    if rules["strict"] and pull["state"] == "OPEN":  # GitHub reports BLOCKED, not BEHIND, while an approval is missing
        compare = f"repos/{owner}/{name}/compare/{quote(pull['baseRefName'], safe='')}...{pull['headRefOid']}"
        behind = json.loads(gh("api", "--hostname", host, compare))["behind_by"]
    return {
        "host": host, "owner": owner, "name": name, "viewer": answer["data"]["viewer"]["login"], "repo": repo,
        "pr": pull, "checks": checks, "behind": behind, **rules,
    }


def is_person(author: dict | None) -> bool:
    # A deleted account has no author; treat it as a person so its thread is not waved through.
    return not author or author.get("__typename") not in ("Bot", "App")


def team_approvals(snap: dict) -> int:
    """How many recent merged PRs a person other than the viewer approved."""
    return sum(
        any(r["state"] == "APPROVED" and is_person(r["author"]) and (r["author"] or {}).get("login") != snap["viewer"]
            for r in pull["latestOpinionatedReviews"]["nodes"])
        for pull in snap["repo"]["pullRequests"]["nodes"]
    )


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
            "text": re.sub(r"[\s\x00-\x1f\x7f-\x9f]+", " ", first.get("body") or "")[:160],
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
    if pull["isDraft"]:
        blockers.append("the PR is a draft")

    buckets: dict[str, list[str]] = {}
    for item in snap["checks"]:
        buckets.setdefault(item["bucket"], []).append(item["name"])
    if failed := buckets.get("fail", []) + buckets.get("cancel", []):
        blockers.append(f"failed checks: {', '.join(failed)}")
    waiting += buckets.get("pending", [])
    # GitHub decides which reported check is the required one: another app can use the same name.
    rollup = (pull["statusCheckRollup"] or {}).get("contexts") or {"nodes": []}
    missing = sorted(snap["required"] - {node["name"] for node in rollup["nodes"] if node["isRequired"]})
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
    elif pull["mergeable"] == "UNKNOWN":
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
    if pull["reviewThreads"]["pageInfo"]["hasNextPage"]:
        blockers.append("more than 100 review threads: check them on GitHub")

    # reviewDecision is empty when no review is required, and ignores reviewers without write access.
    objections = [r["author"] for r in pull["latestOpinionatedReviews"]["nodes"] if r["state"] == "CHANGES_REQUESTED"]
    if pull["reviewDecision"] == "CHANGES_REQUESTED" or any(is_person(author) for author in objections):
        names = ", ".join(sorted((author or {}).get("login") or "unknown" for author in objections))
        blockers.append(f"changes requested by {names or 'a reviewer'}")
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
            others = team_approvals(snap)
            if others >= TEAM_APPROVALS and not args.bypass_confirmed:
                blockers.append(
                    f"other people approved {others} of the last {len(snap['repo']['pullRequests']['nodes'])} merged PRs, "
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


def in_checkout_of(snap: dict) -> bool:
    """Whether the current folder is a checkout of the PR's repository."""
    if not shutil.which("git") or git("rev-parse", "--git-dir", ok_codes=(0, 128)).returncode:
        return False
    wanted = f"{snap['owner']}/{snap['name']}".lower()
    urls = git("config", "--get-regexp", r"^remote\..*\.url$", ok_codes=(0, 1)).stdout.lower().split()
    return any(re.search(rf"[/:]{re.escape(wanted)}(\.git)?/?$", url) for url in urls)


def branch_tip(branch: str) -> str | None:
    return git("rev-parse", "--verify", "--quiet", f"refs/heads/{branch}", ok_codes=(0, 1)).stdout.strip() or None


def contained(commit: str, head: str) -> bool:
    """Whether the PR head contains a local commit. An unknown head counts as no."""
    return commit == head or git("merge-base", "--is-ancestor", commit, head, ok_codes=(0, 1, 128)).returncode == 0


def local_state(snap: dict) -> tuple[list[str], list[str]]:
    """Local work the PR lacks: blockers and notes."""
    pull = snap["pr"]
    if pull["isCrossRepository"] or not in_checkout_of(snap):
        return [], []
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
    print(f"{pull['url']}  {pull['title']}")
    print(f"head {pull['headRefOid']}  into {pull['baseRefName']}  {snap['repo']['visibility'].lower()} repository")
    print(f"{pull['changedFiles']} files, +{pull['additions']} -{pull['deletions']}, by {(pull['author'] or {}).get('login', 'unknown')}"
          + (", from a fork" if pull["isCrossRepository"] else ""))
    counts: dict[str, int] = {}
    for item in snap["checks"]:
        counts[item["bucket"]] = counts.get(item["bucket"], 0) + 1
        if item["bucket"] in ("fail", "cancel"):
            print(f"FAILED {item['name']}  {item['link']}")
    print("checks: " + (", ".join(f"{n} {bucket}" for bucket, n in sorted(counts.items())) or "none"))
    for thread in open_threads(snap):
        print(f"THREAD {thread['where']} {thread['login']}: {thread['text']}  {thread['url']}")
    for note in notes:
        print(f"NOTE {note}")
    for item in waiting:
        print(f"WAITING {item}")
    for item in blockers:
        print(f"BLOCKED {item}")
    if blockers:
        return EXIT_ACTION
    if waiting:
        return EXIT_WAITING
    print("READY" + (" with --admin (only the approving review is missing)" if needs_admin else ""))
    return EXIT_OK


def examine(args: argparse.Namespace) -> tuple[dict, list[str], list[str], list[str], bool]:
    snap = snapshot(args.pr)
    blockers, waiting, needs_admin = evaluate(snap, args)
    local, notes = local_state(snap) if snap["pr"]["state"] == "OPEN" else ([], [])
    return snap, blockers + local, waiting, notes, needs_admin


def cmd_status(args: argparse.Namespace) -> int:
    return report(*examine(args))


def cmd_wait(args: argparse.Namespace) -> int:
    start, errors = time.monotonic(), 0
    while True:
        elapsed = time.monotonic() - start
        try:
            snap = snapshot(args.pr)
            errors = 0
        except LandError:
            errors += 1
            if errors > 3 or elapsed >= args.timeout:
                raise
            time.sleep(args.interval)
            continue
        _, waiting, _ = evaluate(snap, args)
        failed = any(c["bucket"] in ("fail", "cancel") for c in snap["checks"])
        unregistered = not snap["checks"] and not args.allow_no_checks and elapsed < NO_CHECKS_GRACE
        pull = snap["pr"]
        # A conflict can keep checks from ever starting.
        hopeless = failed or pull["state"] != "OPEN" or pull["isDraft"] or pull["mergeable"] == "CONFLICTING"
        if hopeless or not (waiting or unregistered) or elapsed >= args.timeout:
            return cmd_status(args)
        time.sleep(args.interval)


def cmd_merge(args: argparse.Namespace) -> int:
    for _ in range(5):
        snap, blockers, waiting, notes, needs_admin = examine(args)
        if blockers or snap["pr"]["mergeable"] != "UNKNOWN":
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


def cmd_cleanup(args: argparse.Namespace) -> int:
    snap = snapshot(args.pr)
    pull = snap["pr"]
    if pull["state"] != "MERGED":
        raise LandError(f"the PR is {pull['state'].lower()}, not merged: nothing cleaned up")
    if not in_checkout_of(snap):
        raise LandError(f"run cleanup inside a checkout of {snap['owner']}/{snap['name']}")
    base, branch = pull["baseRefName"], pull["headRefName"]
    entries = [dict(line.partition(" ")[::2] for line in block.splitlines())
               for block in git("worktree", "list", "--porcelain").stdout.strip().split("\n\n")]
    primary = entries[0]
    if "bare" in primary:
        raise LandError("the main repository is bare: clean up by hand")
    here = ("-C", primary["worktree"])
    on = primary.get("branch", "").removeprefix("refs/heads/")
    tip = None if pull["isCrossRepository"] else branch_tip(branch)
    kept = None
    if tip and branch == base:
        tip = None
    if tip and not contained(tip, pull["headRefOid"]):
        kept = "it has commits that were not in the merged PR"
    elif tip and (linked := [e["worktree"] for e in entries[1:] if e.get("branch") == f"refs/heads/{branch}"]):
        kept = f"the worktree {linked[0]} uses it"
    if tip and not kept and on == branch:
        if git(*here, "status", "--porcelain").stdout.strip():
            kept = "its checkout has uncommitted changes"
        else:
            git(*here, "switch", "--no-overwrite-ignore", base)
            on = base
    if on == base:
        git(*here, "fetch")
        git(*here, "merge", "--ff-only", "--no-overwrite-ignore", "@{upstream}")
        print(f"{base} is up to date in {primary['worktree']}")
    else:
        print(f"{primary['worktree']} stays on {on or 'a detached commit'}; {base} was not updated")
    if kept:
        print(f"kept local branch {branch}: {kept}")
        return EXIT_ACTION
    if tip:
        # A squash merge is not an ancestor, so 'branch -d' refuses. This deletes only the commit checked above.
        git("update-ref", "-d", f"refs/heads/{branch}", tip)
        git("config", "--remove-section", f"branch.{branch}", ok_codes=(0, 1, 128))
        print(f"deleted local branch {branch} (was {tip[:12]})")
    return EXIT_OK


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    for name, action in (("status", cmd_status), ("wait", cmd_wait), ("merge", cmd_merge), ("cleanup", cmd_cleanup)):
        sub = commands.add_parser(name)
        sub.set_defaults(action=action)
        sub.add_argument("pr", nargs="?", help="PR number, URL or branch (default: the current branch's PR)")
        if name == "cleanup":
            continue
        sub.add_argument("--head", required=name == "merge", help="full ID of the commit that was reviewed")
        sub.add_argument("--admin", action="store_true", help="bypass a missing approving review, and nothing else")
        sub.add_argument("--bypass-confirmed", action="store_true",
                         help="the user agreed to merge this PR without a teammate's review")
        sub.add_argument("--threads-handled", action="store_true",
                         help="every open thread from a bot or the user was fixed or declined with a reason")
        sub.add_argument("--allow-no-checks", action="store_true", help="this repository has no CI")
        sub.add_argument("--interval", type=float, default=15 if name == "wait" else 3, help="seconds between polls")
        if name == "wait":
            sub.add_argument("--timeout", type=float, default=540, help="give up after this many seconds (default 540)")
        if name == "merge":
            sub.add_argument("--method", choices=("squash", "merge", "rebase"), help="default: squash when allowed")
    args = parser.parse_args(argv)
    try:
        return args.action(args)
    except LandError as error:
        print(f"error: {error}", file=sys.stderr)
        return EXIT_ERROR


if __name__ == "__main__":
    sys.exit(main())
