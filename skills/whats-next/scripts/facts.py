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
from urllib.request import url2pathname

LIMIT = 15  # lines per section
TIMEOUT = 25  # seconds per command
MAX_PRS, MAX_ISSUES = 30, 100  # fetched at most


class Unavailable(Exception):
    pass


def run(*cmd: str) -> str:
    exe = shutil.which(cmd[0])
    if not exe:
        raise Unavailable(f"{cmd[0]} is not installed")
    # These make gh colour its JSON even when no terminal reads it.
    env = {k: v for k, v in os.environ.items() if k.upper() not in ("GH_FORCE_TTY", "CLICOLOR_FORCE")}
    try:
        done = subprocess.run(
            [exe, *cmd[1:]], stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8", errors="replace",
            timeout=TIMEOUT, env=env | {"NO_COLOR": "1", "GIT_TERMINAL_PROMPT": "0", "GH_PROMPT_DISABLED": "1", "GIT_OPTIONAL_LOCKS": "0",
                                               "GIT_NO_LAZY_FETCH": "1", "GH_HOST": "github.com"})
    except (OSError, subprocess.TimeoutExpired) as error:
        raise Unavailable(type(error).__name__) from error
    if done.returncode:
        raise Unavailable(plain(done.stderr)[:160] or f"exit {done.returncode}")
    return done.stdout


def gh(*args: str) -> object:
    return json.loads(run("gh", *args) or "null")


def plain(text: object) -> str:
    """Third-party text on one line, without terminal colours or control characters."""
    text = re.sub(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)?)", "", str(text or ""))
    return re.sub(r"[\s\x00-\x1f\x7f-\x9f]+", " ", text).strip()


def age(stamp: str) -> str:
    """'3d' for an ISO time."""
    days = (datetime.now(timezone.utc) - datetime.fromisoformat(stamp.replace("Z", "+00:00"))).days
    return f"{days}d ago" if days > 0 else "today"


# ----------------------------------------------------------------------- memory


def remote_url() -> str:
    """The address of origin, or of the only remote."""
    names = run("git", "remote").split()
    name = "origin" if "origin" in names else names[0] if len(names) == 1 else None
    return run("git", "remote", "get-url", name).strip() if name else ""


def parse_remote(url: str) -> tuple[str, str] | None:
    """Host (with an unusual port) and path of a remote address, or None for a local folder."""
    match = (re.fullmatch(r"(https?|ssh|git|git\+ssh)://(?:[^@/]*@)?([^/:]+)(?::(\d+))?/+(.+)", url, re.I)
             or re.fullmatch(r"()(?:[^@/\\:]+@)?([^/\\:@]{2,}):()(?!//)(.+)", url))
    if not match:
        return None
    scheme, host, port = match[1].lower(), match[2].lower(), match[3]
    if "ssh" in (scheme or "ssh") and re.fullmatch(r"\w[\w.-]*", host):  # an alias from the user's SSH settings
        try:
            settings = dict(line.split(" ", 1) for line in run("ssh", "-G", match[2]).splitlines() if " " in line)
            host, port = settings.get("hostname", host).lower(), port or settings.get("port")
        except Unavailable:
            pass  # without ssh, the name is used as written
    if host in ("github.com", "www.github.com", "ssh.github.com"):
        host = "github.com"
    elif port and port != {"http": "80", "https": "443", "git": "9418"}.get(scheme, "22"):
        host += f":{port}"
    return host, re.sub(r"\.git$", "", match[4].strip("/"), flags=re.I)


def github_repo(url: str) -> str | None:
    host, path = parse_remote(url) or ("", "")
    return path if host == "github.com" and re.fullmatch(r"[a-z0-9][\w-]*/(?!\.{1,2}$)[\w.-]+", path, re.I | re.A) else None


def project_key(root: Path, url: str) -> str:
    """The same for every clone of a remote; without one, the same for every worktree of a repository."""
    if repo := github_repo(url):
        return repo.lower().replace("/", "--")
    if remote := parse_remote(url):
        name, identity = remote[1], "/".join(remote)
    elif url:
        folder = url2pathname(re.sub(r"^file://(?:localhost(?=/))?", "", url)) if url.startswith("file://") else url
        home = (root / Path(folder).expanduser()).resolve()
        name, identity = home.name, os.path.normcase(home)
    else:
        try:
            home = Path(run("git", "rev-parse", "--path-format=absolute", "--git-common-dir").strip()).resolve()
        except Unavailable:
            home = root.resolve()
        name, identity = (home.parent if home.name == ".git" else home).name, os.path.normcase(home)
    # A GitHub owner cannot start with "_", so these names never meet the ones above.
    return f"_{re.sub(r'[^a-z0-9_-]+', '-', name.lower())[-60:]}--{hashlib.sha256(identity.encode()).hexdigest()[:10]}"


def memory_file(root: Path, url: str) -> Path:
    base = os.environ.get("WHATS_NEXT_DIR")
    return (Path(base) if base else Path.home() / ".agents" / "whats-next") / f"{project_key(root, url)}.md"


def remember(path: Path, decision: str, idea: str, why: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        old = path.read_bytes()
    except FileNotFoundError:
        old = b""
    # The user may have edited the file and left out the last line break.
    header = "# Decided with the user\n\nEdit or delete lines freely.\n\n" if not old else "" if old.endswith(b"\n") else "\n"
    with path.open("a", encoding="utf-8", newline="\n") as file:
        file.write(f"{header}- {date.today().isoformat()} {decision}: {plain(idea)}. Why: {plain(why)}\n")


# ------------------------------------------------------------------------ facts


def working_tree() -> list[str]:
    status = run("git", "-c", "core.fsmonitor=false", "status", "--porcelain=v1", "--branch", "--untracked-files=all").splitlines()
    lines = [f"branch {plain(status[0].removeprefix('## '))}"] if status else []
    if len(status) > 1:
        lines.append(f"{len(status) - 1} uncommitted file(s): " + ", ".join(plain(s[3:]) for s in status[1:6]))
    if stashes := run("git", "stash", "list", "--format=%gd %cr: %s").splitlines():
        lines.append(f"{len(stashes)} stash(es), newest: {plain(stashes[0])}")
    return lines


def other_worktrees(missed: list[str]) -> list[str]:
    """Uncommitted work in the project's other worktrees, and when it last changed: another agent may be on it."""
    here = Path.cwd().resolve()
    blocks = [block.splitlines() for block in run("git", "worktree", "list", "--porcelain").strip().split("\n\n")]
    # "prunable" ones are gone; git would answer for the folder around them.
    folders = [Path(block[0].removeprefix("worktree ")) for block in blocks
               if not any(line.split(" ")[0] in ("bare", "prunable") for line in block)]

    def look(folder: Path) -> tuple[float, str] | None:
        try:
            if folder.resolve() == here:
                return None
            status = run("git", "-C", str(folder), "-c", "core.fsmonitor=false", "status", "--porcelain=v1", "-z", "--branch",
                         "--no-renames", "--untracked-files=all").split("\0")
        except (Unavailable, OSError) as error:
            missed.append(f"Worktree {plain(folder)}: {plain(error)}")
            return None
        changed = [entry[3:] for entry in status[1:] if entry]
        if not changed or any(name.startswith(".council-inputs") for name in changed):
            return None  # nothing there, or a copy that council-review made for its reviewers
        times = []
        for name in changed:
            try:
                times.append((folder / name).lstat().st_mtime)
            except OSError:
                continue  # deleted, perhaps just now by the agent working there
        minutes = max(0, int((time.time() - max(times)) // 60)) if times else None
        when = ("unknown" if minutes is None else f"{minutes} min ago" if minutes < 120 else f"{minutes // 60}h ago"
                if minutes < 2880 else f"{minutes // 1440}d ago")
        return -max(times, default=0), (f"{plain(folder)} ({plain(status[0].removeprefix('## '))}): "
                                        f"{len(changed)} uncommitted file(s), last change {when}")

    with ThreadPoolExecutor(8) as pool:
        return [line for _, line in sorted(filter(None, pool.map(look, folders)))]


def default_branch() -> str:
    for name in ("origin/HEAD", "origin/main", "origin/master", "main", "master"):
        ref = f"refs/{'remotes' if '/' in name else 'heads'}/{name}"
        try:
            run("git", "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")
            return ref
        except Unavailable:
            continue
    raise Unavailable("no default branch found")


def branches(repo: str | None, missed: list[str]) -> list[str]:
    base = default_branch()
    base_name = run("git", "rev-parse", "--abbrev-ref", base).strip().removeprefix("origin/")
    fmt = "%(refname:lstrip=2)%09%(objectname)%09%(committerdate:relative)%09%(upstream:short)%09%(upstream:track)%09%(subject)"
    found = run("git", "for-each-ref", "--no-merged", base, "--sort=-committerdate", f"--format={fmt}", "refs/heads").splitlines()

    def pulls_of(name: str) -> list[dict] | None:
        fields = "number,state,headRefOid,baseRefName,isCrossRepository"
        try:  # --head also matches a fork's branch of the same name
            return [p for p in gh("pr", "list", "-R", repo, "--head", name, "--state", "all", "--limit", "20", "--json", fields)
                    if not p["isCrossRepository"]]
        except Unavailable:
            return None

    # git cannot see that a branch was squash-merged; its PR can.
    names = [line.split("\t", 1)[0] for line in found[:30]] if repo else []
    with ThreadPoolExecutor(8) as pool:
        pulls = dict(zip(names, pool.map(pulls_of, names)))
    if repo and (unknown := sum(pulls.get(line.split("\t", 1)[0]) is None for line in found)):
        missed.append(f"PRs of {unknown} local branch(es), which may already be merged")
    lines = []
    for line in found:
        name, tip, when, upstream, track, subject = line.split("\t", 5)
        answer = pulls.get(name)
        if any(p["state"] == "MERGED" and p["headRefOid"] == tip and p["baseRefName"] == base_name for p in answer or []):
            continue
        pull = answer[0] if answer else None
        note = "may already be merged" if repo and answer is None else ""
        if not upstream:
            pushed = run("git", "for-each-ref", "--count=1", "--contains", tip, "refs/remotes")
        state = [when, ("" if pushed else "not pushed") if not upstream else track.strip("[]").replace("gone", "remote branch deleted"),
                 f"PR #{pull['number']} {pull['state'].lower()}"
                 + (f" into {plain(pull['baseRefName'])}" if pull["baseRefName"] != base_name else "") + (", but the branch differs from it" if pull["headRefOid"] != tip else "")
                 if pull else note]
        lines.append(f"{plain(name)} ({', '.join(filter(None, state))}): {plain(subject)[:90]}")
    return lines


def commits() -> list[str]:
    return [plain(s) for s in run("git", "log", "-10", "--format=%h %cr: %s", default_branch()).splitlines()]


def check_summary(rollup: list[dict]) -> str:
    states = [c.get("conclusion") or c.get("state") or "PENDING" for c in rollup or []]
    waiting = sum(s in ("PENDING", "EXPECTED") for s in states)
    bad = sum(s not in ("SUCCESS", "NEUTRAL", "SKIPPED", "PENDING", "EXPECTED") for s in states)
    return f"{bad} checks not passing" if bad else f"{waiting} checks pending" if waiting else "checks pass" if states else "no checks"


def pull_requests(repo: str) -> list[str]:
    fields = "number,title,author,isDraft,updatedAt,mergeable,reviewDecision,statusCheckRollup"
    return [
        f"#{p['number']} {plain(p['title'])[:100]} (by {plain((p['author'] or {}).get('login') or 'a deleted account')}, updated {age(p['updatedAt'])}, "
        + ", ".join(filter(None, ["draft" if p["isDraft"] else "", check_summary(p["statusCheckRollup"]),
                                  "conflicts" if p["mergeable"] == "CONFLICTING" else "",
                                  (p["reviewDecision"] or "").lower().replace("_", " ")])) + ")"
        for p in gh("pr", "list", "-R", repo, "--limit", str(MAX_PRS), "--json", fields)
    ]


# How merged PRs announce work that is still to be done.
FOLLOW_UP = re.compile(
    # "Follow-up to #12" and "answers follow-up questions" describe finished work.
    r"\bfollow[- ]?up\b(?! (?:to (?:\S*#\d|PR\b|https?:|\[)|(?:rounds?|questions?|messages?)\b))|\b(?:as|in|left for) follow[- ]?ups\b|follow[- ]?ups(?::| (?:are |still )?(?:need|remain|required))|"
    r"not (?:yet )?(?:covered|done|included|fixed|handled)|still (?:needs?|missing|to do)|"
    r"needs? (?:the same|to be|a manual)|(?:after|once|until|when) [^.]{0,40}(?:deploy|releas|merged|publish)|"
    r"by hand|manually|separate PR|(?:for|do|done|add|fix) (?:it |this |that )?later\b|\bTODO\b", re.I)


def merged(repo: str) -> list[str]:
    """Sentences in recently merged PRs that say something was left to do."""
    lines = []
    pulls = gh("pr", "list", "-R", repo, "--state", "merged", "--limit", "100", "--search", "sort:updated-desc",
               "--json", "number,body,mergedAt,author")
    people = [p for p in pulls if not (p["author"] or {}).get("is_bot")]
    for p in sorted(people, key=lambda p: p["mergedAt"], reverse=True)[:25]:
        for sentence in re.split(r"(?<=[.!?])\s+|\n+", p["body"] or ""):
            if FOLLOW_UP.search(sentence):
                lines.append(f"#{p['number']} (merged {age(p['mergedAt'])}): {plain(sentence)[:260]}")
    return lines


def ci(repo: str, missed: list[str]) -> list[str]:
    """The newest finished run of each active workflow on the default branch, when it did not pass."""
    branch = (gh("repo", "view", repo, "--json", "defaultBranchRef")["defaultBranchRef"] or {}).get("name")
    if not branch:
        return []
    active = {w["id"] for w in gh("workflow", "list", "-R", repo, "--limit", "200", "--json", "id") or []}
    if not active:  # gh prints nothing when there are none
        return []

    def finished(*only: str) -> list[dict]:
        fields = "workflowDatabaseId,workflowName,conclusion,status,createdAt,url,event"
        # --branch also matches a fork's branch of the same name, whose runs come from PR events.
        runs = gh("run", "list", "-R", repo, "--branch", branch, *only, "--limit", "100", "--json", fields)
        useful = [r for r in runs if r["status"] == "completed" and r["conclusion"] != "skipped"
                  and not r["event"].startswith("pull_request")]
        if only and len(runs) == 100 and not useful:
            missed.append(f"CI: {plain(runs[0]['workflowName'])} has no result in its newest 100 runs")
        return useful

    latest: dict[int, dict] = {}
    for item in finished():
        latest.setdefault(item["workflowDatabaseId"], item)
    # A weekly workflow can be older than the newest 100 runs.
    with ThreadPoolExecutor(8) as pool:
        for runs in pool.map(lambda number: finished("--workflow", str(number)), sorted(active - set(latest))):
            for item in runs[:1]:
                latest[item["workflowDatabaseId"]] = item
    return [f"{plain(r['workflowName'])}: {r['conclusion']} {age(r['createdAt'])} {r['url']}"
            for number, r in latest.items() if number in active and r["conclusion"] not in ("success", "neutral")]


def issues(repo: str) -> list[str]:
    fields = "number,title,labels,updatedAt"
    return [
        f"#{i['number']} {plain(i['title'])[:110]} (updated {age(i['updatedAt'])}"
        + (f", {', '.join(plain(label['name']) for label in i['labels'])}" if i["labels"] else "") + ")"
        for i in gh("issue", "list", "-R", repo, "--limit", str(MAX_ISSUES), "--json", fields)
    ]


def alerts(repo: str) -> list[str]:
    # One alert per line; --slurp would need a gh newer than the one in Ubuntu 24.04.
    lines = run("gh", "api", "--paginate", "--jq", ".[]", f"repos/{repo}/dependabot/alerts?state=open&per_page=100")
    order = {"critical": 0, "high": 1, "medium": 2, "low": 3}
    found = sorted(map(json.loads, lines.splitlines()), key=lambda a: order.get(a["security_advisory"]["severity"], 0))
    return [f"{a['security_advisory']['severity']}: {plain(a['dependency']['package']['name'])} "
            f"({a['dependency'].get('scope') or 'unknown'} dependency, "
            f"{'fix available' if (a['security_vulnerability'] or {}).get('first_patched_version') else 'no fix yet'})"
            for a in found]


def show(root: Path, url: str) -> None:
    repo = github_repo(url)
    hosted = ("Open PRs", "Possibly left to do, from merged PRs", "CI failing on the default branch", "Open issues",
              "Open Dependabot alerts")
    missed = [] if repo else [f"{title}: {'the remote is not on github.com' if url else 'no remote'}" for title in hosted]
    sections = [("Working tree", working_tree, ()), ("Uncommitted work in other worktrees", other_worktrees, (missed,)), ("Local branches not in the default branch", branches, (repo, missed)),
                ("Recent commits on the default branch", commits, ())]
    if repo:
        sections += [(title, action, (repo, missed) if action is ci else (repo,))
                     for title, action in zip(hosted, (pull_requests, merged, ci, issues, alerts))]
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
            full = len(lines) == {"Open PRs": MAX_PRS, "Open issues": MAX_ISSUES}.get(title)
            print(f"\n## {title}: {len(lines) or 'none'}{' or more' if full else ''}")
            for line in lines[:LIMIT]:
                print(f"- {line}")
            if len(lines) > LIMIT:
                print(f"- ... and {len(lines) - LIMIT} more")
    path = memory_file(root, url)
    print(f"\n## Already decided with the user ({path})")
    try:
        print("\n".join(s for s in path.read_text(encoding="utf-8-sig").splitlines() if s.startswith("- ")) or "- nothing recorded")
    except FileNotFoundError:
        print("- nothing recorded")
    except (OSError, UnicodeError) as error:
        print("- could not be read")
        missed.append(f"Earlier decisions: {type(error).__name__}")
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
    sub.add_argument("--why", default="no reason given", help="the user's reason, and for 'later' what to wait for")
    args = parser.parse_args(argv)
    # Windows looks in the current folder first, so a repository could supply its own "gh" or "git".
    os.environ["NoDefaultCurrentDirectoryInExePath"] = "1"
    if folder := os.environ.get("WHATS_NEXT_DIR"):  # before moving to the project's root
        os.environ["WHATS_NEXT_DIR"] = str(Path(folder).expanduser().resolve())
    try:
        root = Path(run("git", "rev-parse", "--show-toplevel").strip())
        os.chdir(root)
        url = remote_url()
    except Unavailable as error:
        root, url = Path.cwd(), ""
        # Without its remote, a repository would get another project's decisions, or none.
        if any((folder / ".git").exists() for folder in (root, *root.parents)):
            print(f"error: git cannot read this repository: {error}", file=sys.stderr)
            return 2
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
