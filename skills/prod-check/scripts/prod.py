#!/usr/bin/env python3
# /// script
# requires-python = ">=3.13"
# dependencies = []
# ///
"""Read-only check of a project's live services, and a memory of what earlier checks found.

  note      print the project's private note (where it runs), or a template and where to save it
  look      list what runs on a server, to help write the note
  check     check every place in the note and report what is broken, new or worse
  ignore    stop reporting log lines that contain a text

Nothing is changed on a server. What cannot be read is listed under "Not checked", never skipped silently.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import http.client
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import time
import tomllib
import unicodedata
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

HOUR, DAY = 3600, 86400
FIRST, LONGEST, SHORTEST = DAY, 7 * DAY, HOUR  # seconds of logs: first check, most, least
MAX_LINES = 20000  # suspicious log lines read per service
MAX_WIDTH = 20000  # bytes of one
LISTED = 20  # different words at one place when similar errors share a line; one more starts another line
SHOWN, SHOWN_NEW = 12, 50  # kinds of errors listed: known ones, and new or worse ones
DISK_FULL = 85  # percent
SSH_TIMEOUT = 150  # seconds for everything on one server
OVERLAP = SSH_TIMEOUT + 30  # seconds read twice, since the server counts back from when it is reached
FORGET = 60 * DAY  # an error not seen for so long is new again

TEMPLATE = """\
# Where this project runs. Private: keep it out of the repository, and write no passwords or keys here.

[[server]]
host = "my-server"          # name or address for ssh, or "local" for this computer
compose = ["my-project"]    # Docker Compose projects: all their containers
# containers = ["app", "worker-*"]
# units = ["app.service"]   # systemd
# disks = ["/", "/data"]    # "/" when left out

# [[url]]
# address = "https://example.com/health"

# Other places to look, which the agent checks itself with the access it has.
# also = [] must stand above the first [[...]], for example:
# also = ["PostHog project 123: new exceptions", "nightly import: is today's file there?"]
"""


class Unavailable(Exception):
    pass


class BadNote(Exception):
    pass


def run(*cmd: str, data: bytes | None = None, timeout: int = 25) -> str:
    exe = shutil.which(cmd[0])
    if not exe:
        raise Unavailable(f"{cmd[0]} is not installed")
    try:
        done = subprocess.run([exe, *cmd[1:]], capture_output=True, timeout=timeout,
                              **({"stdin": subprocess.DEVNULL} if data is None else {"input": data}),
                              env=os.environ | {"GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0", "GIT_NO_LAZY_FETCH": "1"})
    except subprocess.TimeoutExpired as error:
        raise Unavailable(f"no answer within {timeout}s") from error
    except OSError as error:
        raise Unavailable(type(error).__name__) from error
    if done.returncode:
        raise Unavailable(masked(done.stderr.decode("utf-8", "replace"))[:200] or f"{cmd[0]} exit {done.returncode}")
    return done.stdout.decode("utf-8", "replace")


def plain(text: object) -> str:
    """Third-party text on one line, without terminal colours or control characters."""
    text = re.sub(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)?)", "", str(text or ""))
    text = re.sub(r"[\s\x00-\x1f\x7f-\x9f]+", " ", text).strip()
    # Invisible characters could reorder or hide text, and JSON can hold half a character.
    return "".join(c for c in text if unicodedata.category(c) != "Cf").encode("utf-8", "replace").decode()


def span(seconds: float) -> str:
    seconds = max(0, seconds)
    return (f"{seconds / 60:.0f} min" if seconds < 2 * HOUR else f"{seconds / HOUR:.0f}h" if seconds < 2 * DAY
            else f"{seconds / DAY:.0f}d")


def clock(stamp: float) -> str:
    return datetime.fromtimestamp(stamp).strftime("%Y-%m-%d %H:%M")


# ------------------------------------------------------------- the note and memory


def project() -> tuple[str, str]:
    """Name for people and file name: the same for every clone and worktree of a repository."""
    try:
        home = Path(run("git", "rev-parse", "--git-common-dir").strip()).resolve()
    except Unavailable as error:
        here = Path.cwd().resolve()
        if any((folder / ".git").exists() for folder in (here, *here.parents)):
            raise Unavailable(f"git cannot read this repository: {error}") from error
        home = here
    try:
        url = run("git", "remote", "get-url", "origin").strip()
    except Unavailable:
        url = ""
    remote = re.fullmatch(r"(?:\w[\w+]*://(?:[^@/]*@)?([^/:]+)(?::\d+)?/+|(?:[^@/\\:]+@)?([^/\\:@]{2,}):)(.+?)(?:\.git)?/*", url)
    if remote and not url.startswith("file:"):
        host, path = (remote[1] or remote[2]).lower(), remote[3].strip("/")
        if host in ("github.com", "www.github.com", "ssh.github.com") and re.fullmatch(r"[\w-]+/[\w.-]+", path, re.A):
            return path, path.lower().replace("/", "--")
        name, identity = path, f"{host}/{path}"
    else:
        name, identity = (home.parent if home.name == ".git" else home).name, os.path.normcase(home)
    # A GitHub owner cannot start with "_", so these names never meet the ones above.
    return name, f"_{re.sub(r'[^a-z0-9_-]+', '-', name.lower())[-60:]}--{hashlib.sha256(identity.encode()).hexdigest()[:10]}"


def folder() -> Path:
    base = os.environ.get("PROD_CHECK_DIR")
    return Path(base).expanduser() if base else Path.home() / ".agents" / "prod-check"


def names(entry: dict, key: str, allowed: str, default: tuple = ()) -> list[str]:
    values = entry.get(key, list(default))
    if not isinstance(values, list) or not all(isinstance(v, str) and re.fullmatch(allowed, v, re.A) for v in values):
        raise BadNote(f"{key} must be a list of plain names, not {values!r}")
    return values


def server_name(host: object) -> str:
    # A leading "-" would be an ssh option.
    if not isinstance(host, str) or not re.fullmatch(r"[\w\[][\w.@:\[\]-]*", host, re.A):
        raise BadNote(f"host must be a server name, not {host!r}")
    return host


def read_note(path: Path) -> dict:
    """The checked note. A misspelled key is an error: skipping it would look like a healthy service."""
    try:
        note = tomllib.loads(path.read_text(encoding="utf-8-sig"))
    except (tomllib.TOMLDecodeError, UnicodeError) as error:
        raise BadNote(str(error)) from error
    known = {"server": {"host", "compose", "containers", "units", "disks"}, "url": {"address"}, "ignore": {"text", "why"}}
    if extra := set(note) - set(known) - {"also"}:
        raise BadNote(f"unknown entry {', '.join(sorted(extra))}")
    for kind, keys in known.items():
        entries = note.setdefault(kind, [])
        if not isinstance(entries, list) or not all(isinstance(e, dict) for e in entries):
            raise BadNote(f"write {kind} as [[{kind}]]")
        for entry in entries:
            if extra := set(entry) - keys:
                raise BadNote(f"unknown {kind} setting {', '.join(sorted(extra))}")
    servers = []
    for entry in note["server"]:
        servers.append({"host": server_name(entry.get("host")), "compose": names(entry, "compose", r"[\w*?.-]+"),
                        "containers": names(entry, "containers", r"[\w*?.-]+"), "units": names(entry, "units", r"\w[\w@.:-]*"),
                        "disks": names(entry, "disks", r"/[\w./ -]*", ("/",))})
    hosts = [s["host"] for s in servers]
    if len(set(hosts)) < len(hosts):
        raise BadNote("write each host once, with everything it runs")
    for entry in note["url"]:
        if not re.match(r"https?://[^\s/]", str(entry.get("address"))):
            raise BadNote(f"address must start with https:// or http://, not {entry.get('address')!r}")
    for entry in note["ignore"]:
        if not isinstance(entry.get("text"), str) or not entry["text"].strip():
            raise BadNote("an ignore entry needs a text")
    also = note.setdefault("also", [])
    if not isinstance(also, list) or not all(isinstance(a, str) for a in also):
        raise BadNote("also must be a list of texts")
    if not servers and not note["url"] and not also:
        raise BadNote("it names nothing to check")
    return note | {"server": servers}


def read_state(path: Path) -> dict:
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
        good = all(isinstance(v["checked"], int | float | None) and all(
            isinstance(s["restarts"], int) and isinstance(s["project"], str | None) for s in v["services"].values())
            for v in state["servers"].values())
        if not good or not all(isinstance(e[k], int | float) for e in state["errors"].values() for k in ("first", "last", "rate")):
            raise ValueError
        return {"servers": state["servers"], "errors": state["errors"]}
    except FileNotFoundError:
        return {"servers": {}, "errors": {}}


def write_state(path: Path, state: dict) -> None:
    new = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    new.write_text(json.dumps(state, indent=1), encoding="utf-8")
    os.replace(new, path)


# ------------------------------------------------------------------- on the server

SUSPICIOUS = (r'error|exception|fatal|panic|critical|fail|unhandled|traceback|out of memory|segmentation fault|timed out|connection refused|"level": ?[56]0|(^|[^a-z0-9_.-])(err|ftl|crit|emerg)([^a-z0-9_.-]|$)'
              r'|HTTP/[0-9.]+" 5[0-9][0-9]|"(http)?_?status(_?code)?": ?5[0-9][0-9]')
# How journalctl says it, unless it runs with -q. Log lines start with a time, so none looks like this.
NO_ACCESS = "^Hint: You are currently not seeing messages|^No journal files were opened due to insufficient permissions"
INSPECT = ('{"status":{{json .State.Status}},"health":{{if .State.Health}}{{json .State.Health.Status}}{{else}}""{{end}},'
           '"restarts":{{.RestartCount}},"started":{{json .State.StartedAt}},"created":{{json .Created}},"exit":{{.State.ExitCode}},'
           '"oom":{{.State.OOMKilled}},"policy":{{json .HostConfig.RestartPolicy.Name}},'
           '"revision":{{if .Config.Labels}}{{json (index .Config.Labels "org.opencontainers.image.revision")}}{{else}}""{{end}},'
           '"project":{{if .Config.Labels}}{{json (index .Config.Labels "com.docker.compose.project")}}{{else}}""{{end}}}')


def script(server: dict, seconds: int, mark: str) -> str:
    """POSIX sh for one server. It only lists, inspects and reads logs. The names in it were checked by read_note."""
    # The status of the log command travels in the stream, since a pipe hides it. The log may end without a line end.
    # Which of these lines are errors is decided here, in group(): a second filter on the server would lose some.
    log = (f"""2>&1 </dev/null; printf '\\n%s\\n' "{mark} read $?"; }} | tr -d '\\000' | grep -iE '^{mark}|{NO_ACCESS}|{SUSPICIOUS}' """
           f"| cut -c1-{MAX_WIDTH} | tail -n {MAX_LINES + 2}")
    # printf, since echo changes backslashes in some shells.
    say = f"printf '%s\\n' \"{mark}"
    parts = ['PATH="$PATH:/usr/local/bin:/opt/homebrew/bin:/snap/bin"; LC_ALL=C; export PATH LC_ALL',
             f"since=$(( $(date +%s) - {seconds + OVERLAP} ))"]
    parts += [f"{say} disk $(df -P '{disk}' 2>&1 | tail -n 1)\"" for disk in server["disks"]]
    if server["compose"] or server["containers"]:
        parts.append(f"""
if list=$(docker ps -a --format '{{{{.Names}}}} {{{{.Label "com.docker.compose.project"}}}}' 2>&1); then
  printf '%s\\n' "$list" | while read -r name project; do
    [ -n "$name" ] || continue
    case "$name" in {"|".join(server["containers"]) or "''"}) ;; *)
      case "$project" in '') continue ;; {"|".join(server["compose"]) or "/"}) ;; *) continue ;; esac ;;
    esac
    {say} container $name $(docker inspect --type container --format '{INSPECT}' "$name" 2>&1 </dev/null | tr '\\n' ' ')"
    {{ docker logs --timestamps --since "$since" "$name" {log}
  done
else
  {say} nodocker $(printf '%s' "$list" | tail -n 1)"
fi""")
    for unit in server["units"]:
        fields = "LoadState,ActiveState,SubState,Result,Type,NRestarts"
        parts.append(f"""{say} unit {unit} $(systemctl show -p {fields} '{unit}' 2>&1 | tr '\\n' ' ')"
{{ journalctl --no-pager -o short-iso -u '{unit}' --since "@$since" {log}""")
    parts.append(f'{say} end"')
    # Read as a whole before it runs, so that no command can swallow the rest from stdin.
    return "main() {\n" + "\n".join(parts) + "\n}\nmain </dev/null\n"


def on_server(host: str, text: str) -> str:
    if host == "local":
        return run("sh", "-s", data=text.encode(), timeout=SSH_TIMEOUT)
    options = ("BatchMode=yes", "ConnectTimeout=10", "ClearAllForwardings=yes", "ForwardAgent=no", "RemoteCommand=none", "LogLevel=ERROR",
               "Compression=yes")
    return run("ssh", "-T", *(part for option in options for part in ("-o", option)), host, "sh", "-s", data=text.encode(),
               timeout=SSH_TIMEOUT)


# --------------------------------------------------------------------------- logs

STAMP = re.compile(r"^\d{4}-\d\d-\d\d[T ][\d:.,]+(?:Z|[+-]\d\d:?\d\d)?[ -]+")
LEVEL = re.compile(
    r"""["']?\b(?:level|lvl|severity)["']?\s*[=:]\s*["']?(\w+)"""
    r"""|(?:^|[\s\[|(])(TRACE|DEBUG|INFO|NOTICE|WARN|WARNING|ERROR|CRITICAL|FATAL|DBG|INF|WRN|ERR|FTL)(?=[\]\s:|)])"""
    r"""|\[(trace|debug|info|notice|warn|warning|error|crit)\]""")
QUIET = ("trace", "debug", "info", "notice", "log", "dbg", "inf", "10", "20", "30")
WARNING = ("warn", "warning", "wrn", "40")
NOT_ERRORS = re.compile(  # "0 errors", "errors: 0", errorCount=0 and "error":null, but not "TypeError: null is not an object"
    r"""\b(?:0|no|without) (?:\w+ )?(?:errors?|failures?|failed|exceptions?)\b"""
    r"""|\b(?:errors|failures|failed|exceptions)\s*:\s*0(?:\.0+)?(?![\w./])"""
    r"""|\b(?:\w*(?:err|errors?|failures?|failed|exceptions?|(?:error|fail|failed|failure|exception)s?_?count)(?:["']\s*:|["']?\s*=)\s*0(?:\.0+)?(?![\w./]))"""
    r"""|\b(?:\w*(?:err|errors?|failures?|failed|exceptions?)(?:["']\s*:|["']?\s*=)|(?:err|errors?|failures?|failed)\s*:)\s*"""
    r"""(?:\[\]|""|''|(?:null|none|<?nil>?|false)(?=\W*$|["'\s]*[,;)}\]]|\s+[\w.-]+=))""", re.I)
SECRETS = [
    (re.compile(r"(://[^\s/:@]*):[^\s/@]+@"), r"\1:***@"),
    (re.compile(r"\b(bearer|basic)\s+[\w.~+/=-]{8,}", re.I), r"\1 ***"),
    (re.compile(r"""((?<![\w-])[\w-]*(?:password|passwd|pwd|secret|token|api[_-]?key|authorization|cookie|session[_-]?id)["']?\s*[:=]\s*)(?:"[^"]*"|'[^']*'|[^\s"',;&})]+)""", re.I), r"\1***"),
    (re.compile(r"(?<![\w.+-])[\w.+-]+@[\w-]+\.[\w.-]*\w"), "<email>"),
    # Long random strings; words joined by dashes, paths and class names stay.
    (re.compile(r"(?<![\w-])(?=[\w-]*\d)(?=[\w-]*[A-Za-z])[\w-]{32,}"), "***"),
]


def masked(text: object) -> str:
    text = plain(text)
    for pattern, new in SECRETS:
        text = pattern.sub(new, text)
    return text


def message(line: str) -> str:
    """The telling part of a JSON log line, or the line itself."""
    if not line.startswith("{"):
        return line
    try:
        data = json.loads(line)
    except (ValueError, RecursionError):
        return line
    parts = []
    for key in ("msg", "message", "event", "error", "err", "exception", "status", "statusCode", "status_code", "httpStatus"):
        value = data.get(key)
        if isinstance(value, dict):
            value = value.get("message") or value.get("msg") or value.get("type")
        part = f"status {value}" if "status" in key.lower() else str(value)
        if value and part not in parts:
            parts.append(part)
    if isinstance(request := data.get("request"), dict):
        parts.append(" ".join(str(request[k]) for k in ("method", "host", "uri") if request.get(k)).split("?")[0])
    if all(part.startswith("status ") for part in parts):
        return line  # a number alone does not say what happened
    return ": ".join(parts)


def level_of(line: str) -> str:
    """The level of a line, "" when it names none. Of several, one that is not quiet wins: noise is better than a lost error."""
    if line.startswith("{"):
        with contextlib.suppress(ValueError, RecursionError):
            data = json.loads(line)
            return next((str(data[key]).lower() for key in ("level", "lvl", "severity") if key in data), "")
    found = [next(filter(None, match.groups())).lower() for match in LEVEL.finditer(line)]
    return next((level for level in found if level not in QUIET), found[0] if found else "")


def is_error(line: str) -> bool:
    if re.search(r'HTTP/[\d.]+" 5\d\d|"(http)?_?status(_?code)?": ?5\d\d', line, re.I):
        return True
    if level_of(line) in QUIET:
        return False
    return bool(re.search(SUSPICIOUS, NOT_ERRORS.sub("", line), re.I))


def without_numbers(text: str) -> str:
    """Numbers and ids change from line to line. An HTTP error code stays: 403 and 503 are different problems."""
    text = re.sub(r"\b((?:http(?:/[\d.]+)?|httperror|(?:http|response|error)?_?(?:status(?:_?code)?|code)|error)\W{1,3})([45]\d\d)\b",
                  lambda m: m[1] + m[2].translate(str.maketrans("0123456789", "ghijklmnop")), text, flags=re.I)
    text = re.sub(r"\b(?=[a-f-]*\d)[0-9a-f-]{8,}\b", "#", text, flags=re.I)
    return re.sub(r"[0-9]+", "#", text)


def fingerprint(service: str, text: str) -> str:
    """The same for repeats that differ only in numbers and ids. Only this hash is stored, never the text."""
    return hashlib.sha256(f"{service}\n{without_numbers(text.lower())[:200]}".encode()).hexdigest()[:16]


def group(service: str, lines: list[str], ignored: list[str], checked: float = 0) -> tuple[dict[str, dict], int, int]:
    """Errors by fingerprint (`fresh` counts those after the time `checked`), and how many lines were left out: ignored by the user, and not errors."""
    found: dict[str, dict] = {}
    skipped = quiet = 0
    for raw in lines:
        stamp = STAMP.match(raw)
        line = plain(raw[stamp.end():] if stamp else raw)
        if re.match(r"at |File \"|raise ", line):
            continue  # a line of a stack trace
        cut_off = len(raw.encode()) >= MAX_WIDTH  # the telling part may be missing
        if not is_error(line) and not cut_off:
            quiet += 1
            continue
        text = STAMP.sub("", masked(message(line)[:2000]))  # many programs write the time again
        if any(part in line.lower() or part in text.lower() for part in ignored):
            skipped += 1
        else:
            item = found.setdefault(fingerprint(service, text), {"service": service, "count": 0, "fresh": 0, "warning": level_of(line) in WARNING})
            ago = seconds_ago(stamp[0].strip(" -")) if stamp else None
            item["fresh"] += ago is None or time.time() - ago > checked
            item |= {"count": item["count"] + 1, "text": text[:300], "last": stamp[0].strip()[:19] if stamp else "?"}
    return found, skipped, quiet


def alike(items: list[dict]) -> list[dict]:
    """Puts errors of one service that differ in a few words on one line, with those words listed: one failing shop with
    twelve feeds is one problem. Each item still counts as its own error in what is remembered."""
    groups: list[dict] = []
    buckets: dict[tuple, list[dict]] = {}
    for item in items:
        words = item["text"].split(" ")
        shape = without_numbers(item["text"]).split(" ")
        bucket = buckets.setdefault((item["host"], item["service"], item["warning"], len(shape)), [])
        for group in bucket[:SHOWN_NEW]:  # more would not fit in the report anyway
            differ = {n for n, word in enumerate(shape) if word != group["shape"][n]} | group["varies"]
            # Names such as shop1 and shop2 count as the same word above, but are listed too.
            listed = differ | group["listed"].keys() | {n for n, word in enumerate(shape) if words[n] != group["first_words"][n]
                                                        and (re.search(r"[^\W\d_]", word) or re.search(r"(?:\d+\.){3}\d", words[n]))}
            full = any(len(seen) == LISTED and words[n] not in seen for n, seen in group["listed"].items())
            if len(differ) <= min(3, sum(bool(re.search(r"\w", word)) for word in shape) // 4) and not full:  # every word is shown: a rare one may matter most
                group["varies"] |= differ
                for n in listed:
                    seen = group["listed"].setdefault(n, {group["first_words"][n]: group["count"]})
                    seen[words[n]] = seen.get(words[n], 0) + item["count"]
                group["count"] += item["count"]
                group["was"] += item["was"]
                group["now"] += item["now"]
                group["last"] = max(group["last"], item["last"], key=lambda stamp: stamp.replace("?", ""))
                group["first"] = min(group["first"], item["first"])
                group["keys"].append(item["key"])
                break
        else:
            groups.append(item | {"first_words": words, "shape": shape, "varies": set(), "listed": {}, "keys": [item["key"]]})
            bucket.append(groups[-1])
    for group in groups:
        words = list(group["first_words"])
        for n, seen in group["listed"].items():
            words[n] = "{" + ", ".join(sorted(seen, key=lambda word: -seen[word])) + "}"
        group["text"] = " ".join(words)
    return sorted(groups, key=lambda group: (group["warning"], -group["count"]))


# -------------------------------------------------------------------------- check


def seconds_ago(stamp: str | None) -> float | None:
    try:  # Docker writes nanoseconds, which datetime refuses
        when = datetime.fromisoformat(re.sub(r"(\.\d{6})\d+", r"\1", stamp or "").replace("Z", "+00:00"))
        return time.time() - when.timestamp() if when.year > 1 else None
    except (ValueError, OverflowError):
        return None


def container_problem(box: dict) -> str | None:
    if box["status"] == "running":
        return "is unhealthy" if box["health"] == "unhealthy" else None
    if box["status"] == "created":
        return "was never started"
    if box["status"] == "exited" and box["exit"] == 0 and box["policy"] in ("no", "", "on-failure"):
        return None  # a job that finished, or a service that was stopped: check_server says so
    return f"is {box['status']} (exit code {box['exit']}{', out of memory' if box['oom'] else ''})"


def unit_problem(unit: dict) -> str | None:
    if unit.get("LoadState") != "loaded":
        return f"is {unit.get('LoadState') or 'unknown'}"
    if unit.get("ActiveState") in ("active", "reloading"):
        return None
    if unit.get("ActiveState") in ("inactive", "activating") and unit.get("Type") == "oneshot" and unit.get("Result") == "success":
        return None
    return f"is {unit.get('ActiveState')} ({unit.get('SubState')}, {unit.get('Result')})"


def check_server(server: dict, before: dict, since: int | None, ignored: list[str]) -> dict:
    """Everything about one server. `before` is what the last check stored for it."""
    now, host = time.time(), server["host"]
    gap = now - before["checked"] if before.get("checked") else None
    seconds = since or int(min(max((gap or FIRST) + 1, SHORTEST), gap or 0 if before.get("unseen") else LONGEST))
    out: dict = {"host": host, "seconds": seconds, "gap": gap or seconds, "broken": [], "missed": [], "fine": [], "errors": {}, "ignored": 0, "quiet": 0,
                 "live": {}, "unlabelled": [], "state": None}
    if gap and gap > seconds and not since:
        out["missed"].append(f"{host}: logs from more than {span(LONGEST)} ago; the last check was {span(gap)} ago")
    mark = f"@{secrets.token_hex(8)}"  # a log line cannot imitate it
    try:
        answer = on_server(host, script(server, seconds, mark))
    except Unavailable as error:
        out["missed"].append(f"{host}: {error}")
        return out
    old, new = before.get("services", {}), {}
    lines: list[str] = []
    service, complete, logs_read, projects = "", False, True, set()
    containers: set[str] = set()
    waiting = ""  # the service whose log has not ended yet

    def restarted(name: str, count: int, name_project: str | None = None) -> None:
        new[name] = {"restarts": count, "project": name_project}
        if (more := count - old.get(name, {}).get("restarts", count)) > 0:
            out["broken"].append(f"{host}: {name} restarted by itself {more} time(s) since the last check")

    for line in answer.replace("\r\n", "\n").split("\n"):
        if not line.startswith(mark):
            if line.strip():
                lines.append(line)
            continue
        kind, _, rest = line[len(mark) + 1:].partition(" ")
        if kind in ("container", "unit", "end"):
            lines = []
            if waiting:
                logs_read = False
                out["missed"].append(f"{host}: logs of {waiting}: no complete answer")
            waiting = rest.split(" ")[0]
        elif kind == "read":
            waiting = ""
        if kind == "disk":
            used = re.search(r"\s(\d+)%\s+(/.*)$", rest)
            if not used:
                out["missed"].append(f"{host}: disk: {plain(rest)[:120]}")
            elif int(used[1]) >= DISK_FULL:
                out["broken"].append(f"{host}: disk {used[2]} is {used[1]}% full")
            else:
                out["fine"].append(f"disk {used[2]} {used[1]}% full")
        elif kind == "nodocker":
            logs_read = False
            out["missed"].append(f"{host}: containers: {plain(rest)[:160]}")
        elif kind == "container":
            service, _, facts = rest.partition(" ")
            containers.add(service)
            try:
                box = json.loads(facts)
            except ValueError:
                logs_read = False
                new[service] = old.get(service, {"restarts": 0, "project": None})
                out["missed"].append(f"{host}: {service}: {plain(facts)[:160]}")
                continue
            projects.add(box["project"] or "")
            if problem := container_problem(box):
                out["broken"].append(f"{host}: {service} {problem}")
            elif box["status"] == "exited":
                out["missed"].append(f"{host}: {service} stopped without an error: right for a job, not for a service")
            else:
                started = seconds_ago(box["started"])
                out["fine"].append(f"{service} up {span(started or 0)}" + (f" after {box['restarts']} restart(s)" if box["restarts"] else ""))
            restarted(service, box["restarts"], box["project"] or "")
            created = seconds_ago(box["created"])
            if created is not None and created < seconds:
                out["missed"].append(f"{host}: {service}: logs from before it was recreated {span(created)} ago")
            if re.fullmatch(r"[0-9a-f]{40}", box["revision"] or ""):
                out["live"].setdefault(box["revision"], []).append(service)
            else:
                out["unlabelled"].append(service)
        elif kind == "unit":
            service, _, facts = rest.partition(" ")
            unit = dict(part.split("=", 1) for part in facts.split() if "=" in part)
            if not unit:
                logs_read = False
                new[service] = old.get(service, {"restarts": 0, "project": None})
                out["missed"].append(f"{host}: {service}: {plain(facts)[:160] or 'no answer from systemctl'}")
                continue
            if problem := unit_problem(unit):
                out["broken"].append(f"{host}: {service} {problem}")
            else:
                out["fine"].append(f"{service} {unit['ActiveState']}")
            restarted(service, int(unit.get("NRestarts") or 0) if unit.get("NRestarts", "0").isdigit() else 0)
        elif kind == "read":
            hint = service in server["units"] and any(re.search(NO_ACCESS, text) for text in lines)
            if rest != "0" or hint:
                logs_read = False
                why = "this user may not read them" if hint else masked(lines[-1])[:160] if lines else f"exit {rest}"
                out["missed"].append(f"{host}: logs of {service}: {why}")
            else:
                if len(lines) > MAX_LINES:
                    out["missed"].append(f"{host}: logs of {service}: only the newest {MAX_LINES} suspicious lines were read")
                found, skipped, quiet = group(service, lines, ignored, before.get("checked") or 0)
                out["errors"] |= found
                out["ignored"] += skipped
                out["quiet"] += quiet
            lines = []
        elif kind == "end":
            complete = True
    if not complete:
        out["missed"].append(f"{host}: the check stopped early")
        return out
    if not any(item.startswith(f"{host}: containers:") for item in out["missed"]):
        for pattern in server["compose"]:
            if not any(matches(name, pattern) for name in projects):
                out["broken"].append(f"{host}: no container of the Compose project {pattern}")
        for pattern in server["containers"]:
            if not any(matches(name, pattern) for name in containers):
                out["broken"].append(f"{host}: no container {pattern}")
        # Services that the user took out of the note are not missing.
        for name in sorted(old.keys() - new.keys()):
            known, gone = old[name], old[name].get("gone") or now
            if known["project"] is None or name in server["containers"] or now - gone > LONGEST:
                continue  # a unit, reported above, or gone for so long that it was meant
            if any(matches(name, p) for p in server["containers"]) or known["project"] and any(matches(known["project"], p) for p in server["compose"]):
                out["broken"].append(f"{host}: {name} was there at an earlier check and is gone")
                new[name] = known | {"gone": gone}
    else:
        new = old | new
    # A short look, or logs that could not be read, must not hide the time in between from the next check.
    covered = logs_read and (gap is None or seconds >= gap or since is None)
    out["state"] = {"checked": now if covered else before.get("checked"), "services": new}
    return out


def matches(name: str, pattern: str) -> bool:
    return bool(re.fullmatch(re.escape(pattern).replace(r"\*", ".*").replace(r"\?", "."), name))


def check_url(address: str) -> tuple[str, str]:
    """Which list the answer belongs to, and the line for it."""
    shown = re.sub(r"//[^/@]*@", "//", re.split(r"[?#]", address)[0])  # without the parts that may hold a password
    started = time.monotonic()
    try:
        with urllib.request.urlopen(urllib.request.Request(address, headers={"User-Agent": "prod-check"}), timeout=20) as answer:
            return "fine", f"{shown} answered {answer.status} in {time.monotonic() - started:.1f}s"
    except urllib.error.HTTPError as error:
        if error.code in (401, 403, 429):  # it is up, but does not talk to a script
            return "missed", f"{shown}: refused this check with {error.code}"
        return "broken", f"{shown} answers {error.code}"
    except (OSError, ValueError, http.client.HTTPException) as error:
        return "broken", f"{shown} does not answer from this computer: {masked(getattr(error, 'reason', None) or type(error).__name__)[:120]}"


def live_versions(live: dict[str, list[str]]) -> tuple[list[str], list[str]]:
    """How far each live commit is behind the default branch on the remote. Reads the local clone only."""
    if not live:
        return [], []
    try:
        head = run("git", "ls-remote", "origin", "HEAD").split()[0]
    except (Unavailable, IndexError) as error:
        return [], [f"live version: {plain(error) or 'the remote has no default branch'}"]

    def known(commit: str) -> bool:
        try:
            run("git", "cat-file", "-e", f"{commit}^{{commit}}")
            return True
        except Unavailable:
            return False

    lines, missed = [], []
    for commit, services in live.items():
        who = ", ".join(services)
        if commit == head:
            lines.append(f"{who}: {commit[:9]}, the newest commit")
        elif not known(commit):
            # Images inherit this label from their base image, so it is often another project's commit.
            missed.append(f"live version of {who}: commit {commit[:9]} is not in this clone (another project's image, or run git fetch)")
        elif not known(head):
            lines.append(f"{who}: {commit[:9]}, not the newest commit {head[:9]}; run git fetch to see what is missing")
        else:
            try:
                behind = run("git", "log", "--format=%h %cr: %s", f"{commit}..{head}").splitlines()
                ahead = int(run("git", "rev-list", "--count", f"{head}..{commit}"))
            except Unavailable as error:
                missed.append(f"live version of {who}: {error}")
                continue
            lines.append(f"{who}: {commit[:9]}, {len(behind)} commit(s) behind"
                         + (f" and {ahead} that the default branch does not have" if ahead else ""))
            lines += [f"  missing {plain(text)[:120]}" for text in behind[:5]] + (["  ..."] if len(behind) > 5 else [])
    return lines, missed


def error_line(item: dict) -> str:
    return f"{item['host']}: {item['service']}: {item['count']}x, last {item['last']}: {item['text']}"


def check(name: str, note_path: Path, since: int | None) -> None:
    note, state_path = read_note(note_path), note_path.with_suffix(".state.json")
    state, missed = {"servers": {}, "errors": {}}, []
    try:
        state = read_state(state_path)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        missed.append(f"earlier checks: {state_path} is damaged, so everything looks new; it is replaced now")
    now, ignored = time.time(), [plain(e["text"]).lower() for e in note["ignore"]]
    with ThreadPoolExecutor(8) as pool:
        jobs = [pool.submit(check_server, s, state["servers"].get(s["host"], {}), since, ignored) for s in note["server"]]
        pages = list(pool.map(check_url, [e["address"] for e in note["url"]]))
        results = [job.result() for job in jobs]

    state["errors"] = {k: v for k, v in state["errors"].items() if now - v["last"] < FORGET}
    broken, fresh, risen, repeated, live, postponed = [], [], [], [], {}, set()
    earlier = dict(state["errors"])
    for result in results:
        broken += result["broken"]
        missed += result["missed"]
        for commit, services in result["live"].items():
            live.setdefault(commit, []).extend(f"{result['host']}: {service}" for service in services)
        if result["unlabelled"]:
            missed.append(f"{result['host']}: live version of {', '.join(result['unlabelled'])}: the image does not say its commit")
        hours = result["seconds"] / HOUR
        for key, item in sorted(result["errors"].items(), key=lambda pair: (pair[1]["warning"], -pair[1]["count"])):
            key, rate = f"{result['host']}/{key}", item["count"] / hours
            if key in state["errors"]:  # only what happened since the last check says whether it became worse
                measured = min(hours, result["gap"] / HOUR)
                rate = item["fresh"] / max(1, measured)
            known = state["errors"].get(key)
            item |= {"host": result["host"], "key": key, "first": known["first"] if known else now, "was": known["rate"] if known else 0, "now": rate}
            if not known:
                fresh.append(item)
            elif item["fresh"] >= 10 and rate >= 3 * known["rate"]:
                risen.append(item)
            else:
                if measured < 1 or not item["fresh"]:
                    rate = known["rate"]  # too little to measure a new one
                repeated.append(item)
            state["errors"][key] = {"first": item["first"], "last": now, "rate": rate}
    fresh, risen = alike(fresh), alike(risen)
    for group in fresh[SHOWN_NEW:] + risen[SHOWN_NEW:]:  # not shown, so they stay new, and the next check reads this time again
        postponed.add(group["host"])
        for key in group["keys"]:
            state["errors"].pop(key)
            if key in earlier:
                state["errors"][key] = earlier[key]
    new = [error_line(group) for group in fresh]
    worse = [f"{error_line(group)} (was {group['was']:.1f} an hour, now {group['now']:.1f}; first seen {clock(group['first'])})" for group in risen]
    still = [f"{error_line(group)} (first seen {clock(group['first'])})" for group in alike(repeated)]
    for result in results:
        if result["state"]:
            if result["host"] in postponed:
                last = state["servers"].get(result["host"], {}).get("checked") or now
                result["state"] |= {"checked": min(last, now - result["seconds"]), "unseen": True}
            state["servers"][result["host"]] = result["state"]
    broken += [line for kind, line in pages if kind == "broken"]
    missed += [line for kind, line in pages if kind == "missed"]
    versions, unknown = live_versions(live) if any(s["compose"] or s["containers"] for s in note["server"]) else ([], [])
    missed += unknown

    print(f"Project: {name}, note {note_path}")
    for result in results:
        print(f"{result['host']}: logs of the last {span(result['seconds'])}")
    for title, lines in (("Broken now", broken), ("New errors in the logs", new), ("Errors that became more frequent", worse),
                         ("Errors that earlier checks reported", still), ("Live version", versions)):
        count = ("see below" if lines else "unknown") if title == "Live version" else len(lines) or "none"
        print(f"\n## {title}: {count}")
        limit = SHOWN if lines is still else SHOWN_NEW if lines is new or lines is worse else len(lines)
        for line in lines[:limit]:
            print(f"- {line}" if not line.startswith("  ") else line)
        if len(lines) > limit:
            print(f"- ... and {len(lines) - limit} more kinds" + ("" if lines is still else "; run check again to see them"))
    print("\n## Fine")
    fine = [f"{r['host']}: " + ", ".join(r["fine"]) for r in results if r["fine"]] + [line for kind, line in pages if kind == "fine"]
    print("\n".join(f"- {line}" for line in fine) or "- nothing")
    hidden = [f"{sum(r['ignored'] for r in results)} log line(s) the user ignores", f"{sum(r['quiet'] for r in results)} that mention an error but are not one"]
    print(f"- left out: {', '.join(hidden)}")
    if note["also"]:
        print("\n## Check these yourself, read-only")
        print("\n".join(f"- {plain(item)}" for item in note["also"]))
    print("\n## Not checked")
    print("\n".join(f"- {plain(item)}" for item in missed) or "- everything in the note was checked")

    hosts = {s["host"] for s in note["server"]}
    state["servers"] = {k: v for k, v in state["servers"].items() if k in hosts}
    write_state(state_path, state)


def look(host: str) -> None:
    text = """main() {
PATH="$PATH:/usr/local/bin:/opt/homebrew/bin:/snap/bin"; export PATH
echo "## Containers (name, Compose project, status, image)"
docker ps -a --format '- {{.Names}} | {{.Label "com.docker.compose.project"}} | {{.Status}} | {{.Image}}' 2>&1
echo "## systemd services that someone added"
for file in /etc/systemd/system/*.service; do [ -f "$file" ] && [ ! -L "$file" ] && echo "- ${file##*/}"; done
echo "## Disks"
df -P 2>&1 | grep -vE "^(tmpfs|udev|overlay|devtmpfs) "
:
}
main </dev/null
"""
    print("\n".join(plain(line) for line in on_server(server_name(host), text).splitlines()))


def ignore(path: Path, text: str, why: str) -> None:
    read_note(path)
    text = plain(text)
    if len(text) < 8:
        raise BadNote("the text to ignore is too short and would hide other errors")
    quoted = [json.dumps(value, ensure_ascii=False) for value in (text, plain(why))]  # also a valid TOML string
    old = path.read_bytes()
    with path.open("ab") as file:
        file.write(("" if old.endswith(b"\n") else "\n").encode() + f"\n[[ignore]]\ntext = {quoted[0]}\nwhy = {quoted[1]}\n".encode())


def duration(text: str) -> int:
    match = re.fullmatch(r"(\d{1,4})([mhd])", text)
    if not match or not int(match[1]):
        raise argparse.ArgumentTypeError("write it as 30m, 12h or 3d")
    return int(match[1]) * {"m": 60, "h": HOUR, "d": DAY}[match[2]]


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("note", help="print the note, or a template")
    commands.add_parser("look", help="list what runs on a server").add_argument("host")
    sub = commands.add_parser("check", help="check every place in the note")
    sub.add_argument("--since", type=duration, metavar="3d", help="how far back to read logs (default: since the last check, 24h the first time, never more than 7d)")
    sub = commands.add_parser("ignore", help="stop reporting log lines that contain a text")
    sub.add_argument("text", help="part of the log line, without the numbers and ids that change")
    sub.add_argument("--why", required=True, help="the user's reason")
    args = parser.parse_args(argv)
    # Windows looks in the current folder first, so a repository could supply its own "ssh" or "git".
    os.environ["NoDefaultCurrentDirectoryInExePath"] = "1"
    try:
        if args.command == "look":
            look(args.host)
            return 0
        name, key = project()
        path = folder() / f"{key}.toml"
        if not path.is_file():
            path.parent.mkdir(parents=True, exist_ok=True)
            print(f"No note for {name} yet. Save one as {path}, for example:\n\n{TEMPLATE}")
            return 0 if args.command == "note" else 3
        if args.command == "note":
            print(f"{path}\n\n{path.read_text(encoding='utf-8-sig')}")
            read_note(path)
        elif args.command == "check":
            check(name, path, args.since)
        else:
            ignore(path, args.text, args.why)
            print(f"recorded in {path}")
    except BadNote as error:
        print(f"error: the note or name is not usable: {error}", file=sys.stderr)
        return 2
    except (Unavailable, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
