#!/usr/bin/env python3
# /// script
# requires-python = ">=3.13"
# dependencies = []
# ///
"""Facts for choosing what to do next in a project, and a memory of what the user turned down.

  show      print the project's state: unfinished work, PRs, CI, issues, alerts, past decisions
  remember  record that the user declined or postponed an idea

show only reads. A source that cannot be read is listed under "Not checked", never skipped silently.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from pathlib import Path

LIMIT = 15  # lines per section
TIMEOUT = 25  # seconds per command


class Unavailable(Exception):
    pass


def run(*cmd: str) -> str:
    exe = shutil.which(cmd[0])
    if not exe:
        raise Unavailable(f"{cmd[0]} is not installed")
    try:
        done = subprocess.run(
            [exe, *cmd[1:]], stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8", errors="replace",
            timeout=TIMEOUT, env=os.environ | {"GIT_TERMINAL_PROMPT": "0", "GH_PROMPT_DISABLED": "1", "GIT_OPTIONAL_LOCKS": "0"})
    except (OSError, subprocess.TimeoutExpired) as error:
        raise Unavailable(type(error).__name__) from error
    if done.returncode:
        raise Unavailable(plain(done.stderr)[:160] or f"exit {done.returncode}")
    return done.stdout


def gh(*args: str) -> object:
    return json.loads(run("gh", *args) or "null")


def plain(text: object) -> str:
    """Third-party text on one line, without control characters."""
    return re.sub(r"[\s\x00-\x1f\x7f-\x9f]+", " ", str(text or "")).strip()


def age(stamp: str) -> str:
    """'3d' for an ISO time."""
    days = (datetime.now(timezone.utc) - datetime.fromisoformat(stamp.replace("Z", "+00:00"))).days
    return f"{days}d ago" if days else "today"


# ----------------------------------------------------------------------- memory


def remote_url() -> str:
    try:
        return run("git", "remote", "get-url", "origin").strip()
    except Unavailable:
        return ""


def github_repo(url: str) -> str | None:
    match = re.search(r"github[^/:]*[:/](?:\d+/)?([^/]+/[^/]+?)(?:\.git)?/?$", url, re.I)
    return match[1] if match else None


def project_key(root: Path, url: str) -> str:
    """The same for every clone and worktree of a remote; a project without one is known by its folder."""
    match = re.search(r"([^/:]+)/([^/:]+?)(?:\.git)?/?$", url)
    if match:
        return re.sub(r"[^a-z0-9._-]", "-", f"{match[1]}--{match[2]}".lower())
    return f"{re.sub(r'[^a-z0-9._-]', '-', root.name.lower())}--{hashlib.sha256(str(root).encode()).hexdigest()[:8]}"


def memory_file(root: Path, url: str) -> Path:
    base = os.environ.get("WHATS_NEXT_DIR")
    return (Path(base) if base else Path.home() / ".agents" / "whats-next") / f"{project_key(root, url)}.md"


def remember(path: Path, decision: str, idea: str, why: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    header = "" if path.exists() else "# Decided with the user\n\nEdit or delete lines freely.\n\n"
    with path.open("a", encoding="utf-8", newline="\n") as file:
        file.write(f"{header}- {date.today().isoformat()} {decision}: {plain(idea)}. Why: {plain(why)}\n")


# ------------------------------------------------------------------------ facts


def working_tree() -> list[str]:
    status = run("git", "status", "--porcelain=v1", "--branch").splitlines()
    lines = [f"branch {plain(status[0].removeprefix('## '))}"] if status else []
    if len(status) > 1:
        lines.append(f"{len(status) - 1} uncommitted file(s): " + ", ".join(plain(s[3:]) for s in status[1:6]))
    if stashes := run("git", "stash", "list", "--format=%gd %cr: %s").splitlines():
        lines.append(f"{len(stashes)} stash(es), newest: {plain(stashes[0])}")
    return lines


def default_branch() -> str:
    try:
        return run("git", "symbolic-ref", "--short", "refs/remotes/origin/HEAD").strip()
    except Unavailable:
        for name in ("main", "master"):
            try:
                run("git", "rev-parse", "--verify", "--quiet", f"refs/heads/{name}")
                return name
            except Unavailable:
                continue
        raise Unavailable("no default branch found") from None


def branches() -> list[str]:
    base = default_branch()
    fmt = "%(refname:short)%09%(committerdate:relative)%09%(upstream:track)%09%(subject)"
    lines = []
    for line in run("git", "branch", "--no-merged", base, "--sort=-committerdate", f"--format={fmt}").splitlines():
        name, when, track, subject = line.split("\t", 3)
        lines.append(f"{plain(name)} ({when}{', ' + track.strip('[]') if track else ''}): {plain(subject)[:90]}")
    return lines


def commits() -> list[str]:
    return [plain(s) for s in run("git", "log", "-10", "--format=%h %cr: %s", default_branch()).splitlines()]


def check_summary(rollup: list[dict]) -> str:
    states = [c.get("conclusion") or c.get("state") or "PENDING" for c in rollup or []]
    bad = sum(s in ("FAILURE", "ERROR", "TIMED_OUT", "CANCELLED", "ACTION_REQUIRED", "STARTUP_FAILURE") for s in states)
    waiting = sum(s in ("PENDING", "EXPECTED") for s in states)
    return f"{bad} checks failing" if bad else f"{waiting} checks pending" if waiting else "checks pass" if states else "no checks"


def pull_requests(repo: str) -> list[str]:
    fields = "number,title,author,isDraft,updatedAt,mergeable,reviewDecision,statusCheckRollup"
    return [
        f"#{p['number']} {plain(p['title'])[:100]} (by {plain(p['author']['login'])}, updated {age(p['updatedAt'])}, "
        + ", ".join(filter(None, ["draft" if p["isDraft"] else "", check_summary(p["statusCheckRollup"]),
                                  "conflicts" if p["mergeable"] == "CONFLICTING" else "",
                                  (p["reviewDecision"] or "").lower().replace("_", " ")])) + ")"
        for p in gh("pr", "list", "-R", repo, "--limit", "30", "--json", fields)
    ]


# How merged PRs announce work that is still to be done.
FOLLOW_UP = re.compile(
    r"follow[- ]?up|not (?:yet )?(?:covered|done|included|fixed|handled)|still (?:needs?|missing|to do)|"
    r"needs? (?:the same|to be|a manual)|(?:after|once|until|when) [^.]{0,40}(?:deploy|releas|merged|publish)|"
    r"by hand|manually|separate PR|(?:for|do|done|add|fix) (?:it |this |that )?later\b|\bTODO\b", re.I)


def merged(repo: str) -> list[str]:
    """Sentences in recently merged PRs that say something was left to do."""
    lines = []
    for p in gh("pr", "list", "-R", repo, "--state", "merged", "--limit", "20", "--json", "number,body,mergedAt,author"):
        if p["author"].get("is_bot"):
            continue
        for sentence in re.split(r"(?<=[.!?])\s+|\n+", p["body"] or ""):
            if FOLLOW_UP.search(sentence):
                lines.append(f"#{p['number']} (merged {age(p['mergedAt'])}): {plain(sentence)[:260]}")
    return lines


def ci(repo: str) -> list[str]:
    """The newest finished run of each workflow on the default branch, when it did not pass."""
    branch = gh("repo", "view", repo, "--json", "defaultBranchRef")["defaultBranchRef"]["name"]
    latest: dict[str, dict] = {}
    fields = "workflowName,conclusion,status,createdAt,url"
    for item in gh("run", "list", "-R", repo, "--branch", branch, "--limit", "60", "--json", fields):
        if item["status"] == "completed":
            latest.setdefault(item["workflowName"], item)
    return [f"{plain(r['workflowName'])}: {r['conclusion']} {age(r['createdAt'])} {r['url']}"
            for r in latest.values() if r["conclusion"] not in ("success", "skipped", "neutral")]


def issues(repo: str) -> list[str]:
    fields = "number,title,labels,updatedAt,comments"
    return [
        f"#{i['number']} {plain(i['title'])[:110]} (updated {age(i['updatedAt'])}"
        + (f", {', '.join(plain(label['name']) for label in i['labels'])}" if i["labels"] else "") + ")"
        for i in gh("issue", "list", "-R", repo, "--limit", "40", "--json", fields)
    ]


def alerts(repo: str) -> list[str]:
    found = gh("api", f"repos/{repo}/dependabot/alerts?state=open&per_page=50&sort=created")
    order = ("critical", "high", "medium", "low")
    found.sort(key=lambda a: order.index(a["security_advisory"]["severity"]))
    return [f"{a['security_advisory']['severity']}: {plain(a['dependency']['package']['name'])} "
            f"({a['dependency'].get('scope') or 'unknown'} dependency, "
            f"{'fix available' if (a['security_vulnerability'] or {}).get('first_patched_version') else 'no fix yet'})"
            for a in found]


def show(root: Path, url: str) -> None:
    repo = github_repo(url)
    sections = [("Working tree", working_tree, ()), ("Local branches not in the default branch", branches, ()),
                ("Recent commits on the default branch", commits, ())]
    if repo:
        sections += [("Open PRs", pull_requests, (repo,)), ("Possibly left to do, from merged PRs", merged, (repo,)), ("CI failing on the default branch", ci, (repo,)),
                     ("Open issues", issues, (repo,)), ("Open Dependabot alerts", alerts, (repo,))]
    missed = [] if repo else ["PRs, CI and issues: origin is not on GitHub"]
    print(f"Project: {repo or root.name}, {root}")
    started = time.monotonic()
    with ThreadPoolExecutor(len(sections)) as pool:
        jobs = [(title, pool.submit(action, *args)) for title, action, args in sections]
        for title, job in jobs:
            try:
                lines = job.result()
            except Unavailable as error:
                missed.append(f"{title}: {error}")
                continue
            except (AttributeError, KeyError, IndexError, TypeError, ValueError) as error:
                missed.append(f"{title}: unexpected answer ({type(error).__name__})")
                continue
            print(f"\n## {title}: {len(lines) or 'none'}")
            for line in lines[:LIMIT]:
                print(f"- {line}")
            if len(lines) > LIMIT:
                print(f"- ... and {len(lines) - LIMIT} more")
    path = memory_file(root, url)
    print(f"\n## Already decided with the user ({path})")
    decided = [s for s in path.read_text(encoding="utf-8").splitlines() if s.startswith("- ")] if path.is_file() else []
    print("\n".join(decided) or "- nothing recorded")
    print("\n## Not checked")
    print("\n".join(f"- {item}" for item in [*missed, "production, logs, analytics and anything outside this repository"]))
    print(f"\n({time.monotonic() - started:.0f}s)")


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("show")
    sub = commands.add_parser("remember")
    sub.add_argument("decision", choices=("declined", "later"))
    sub.add_argument("idea", help="the idea in one sentence")
    sub.add_argument("--why", required=True, help="the user's reason, and for 'later' what to wait for")
    args = parser.parse_args(argv)
    try:
        root = Path(run("git", "rev-parse", "--show-toplevel").strip())
    except Unavailable:
        root = Path.cwd()
    os.chdir(root)
    url = remote_url()
    try:
        if args.command == "show":
            show(root, url)
        else:
            path = memory_file(root, url)
            remember(path, args.decision, args.idea, args.why)
            print(f"recorded in {path}")
    except OSError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
