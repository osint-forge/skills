#!/usr/bin/env python3
# /// script
# requires-python = ">=3.13"
# dependencies = []
# ///
"""Offline tests for the prod-check script: real sh and git, with a fake docker and systemd."""

import contextlib
import http.client
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.dont_write_bytecode = True
for stream in (sys.stdout, sys.stderr):
    if hasattr(stream, "reconfigure"):
        stream.reconfigure(encoding="utf-8")

SCRIPT = Path(__file__).resolve().parents[2] / "skills" / "prod-check" / "scripts" / "prod.py"
spec = importlib.util.spec_from_file_location("prod", SCRIPT)
assert spec and spec.loader
prod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(prod)

fails = 0


def check(name, condition, info: object = ""):
    global fails
    print(("ok   " if condition else "FAIL ") + name + ("" if condition else f"  [{info}]"))
    if not condition:
        fails += 1


def git(cwd, *args):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false", *args],
                          cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def call(*args):
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        code = prod.main([*args])
    return code, out.getvalue()


def section(text, title):
    return text.split(f"## {title}", 1)[1].split("\n## ", 1)[0] if f"## {title}" in text else ""


def refused(text):
    path = Path(os.environ["PROD_CHECK_DIR"]) / "bad.toml"
    path.write_text(text, encoding="utf-8")
    try:
        prod.read_note(path)
    except prod.BadNote:
        return True
    return False


def test_text():
    check("an ERROR line is an error", prod.is_error("2026-01-01 - app - ERROR - boom"))
    check("a line without a level is an error", prod.is_error("Unhandled exception in worker"))
    check("an INFO line is not", not prod.is_error("2026-01-01 - app - INFO - 3 failed"))
    check("a JSON info line is not", not prod.is_error('{"level":"info","msg":"failed over"}'))
    check("pino's numeric levels work", prod.is_error('{"level":50,"msg":"x"}') and not prod.is_error('{"level":30,"msg":"error page"}'))
    check("an error that quotes a quiet level stays", prod.is_error('level=error msg="sent level=info, then failed"')
          and prod.is_error('ERROR request failed: {"level":"info"}') and prod.is_error('{"level":"error","msg":"x","up":{"level":"info"}}'))
    check("ERR alone is an error", prod.is_error("ERR disk full") and prod.is_error("level=err msg=x") and prod.is_error('{"level":"err","msg":"x"}')
          and not prod.is_error("done err=<nil>"))
    check("deep JSON does not stop the check", prod.is_error("{\"error\":" + "[" * 100000))
    started = time.monotonic()
    prod.group("a", ["error " + "a" * 19000] * 50, [])
    check("long lines are masked quickly", time.monotonic() - started < 5)
    check("invisible characters are removed", prod.plain("a\u202eb") == "ab")
    check("the level field counts more than the message", prod.is_error('{"msg":"redis INFO failed","level":"error"}'))
    check("short and bracketed levels work", not prod.is_error("INF probe failed") and prod.is_error("ERR probe failed")
          and not prod.is_error("Jan 1 [notice] failed=2"))
    check("a 5xx answer is one at any level", prod.is_error('INFO: 1.2.3.4 - "GET / HTTP/1.1" 502 Bad') and
          prod.is_error('{"level":"info","status":503}'))
    check("'0 errors' and error=null are not", not prod.is_error("done, 0 errors") and not prod.is_error('{"id":1,"error":null}'))
    check("a counter of zero is not", not prod.is_error("startup loadFailedCount=0.0 ms=3") and prod.is_error("startup loadFailedCount=0.5"))
    check("words after null are read", all(map(prod.is_error, ("error=nil pointer dereference", "error=none of the servers answered", "failed=0/3 disks", "TypeError: null is not an object",
                                                             "TypeError: 0 is not a function", "Exception: null",
                                                             "ExceptionHandled=false", "errorRecoverySucceeded=false")))
          and not any(map(prod.is_error, ("error=null id=5", "lastError=none, id 5", "x error=false", "errors: 0.0", "error: null", "errors: []", "failures: none", "err: <nil>", "errorCount=0", '{"lastError":null}'))))
    check("a real error next to '0 failed' stays", prod.is_error("0 failed, then a fatal crash"))
    same = [prod.fingerprint("a", f"Order {n} failed after {n}ms id 5f3a{n}bcd99") for n in (17, 42)]
    check("numbers and ids do not make an error new", same[0] == same[1])
    check("another HTTP error code does", prod.fingerprint("a", "Feed x HTTPError HTTP 403") != prod.fingerprint("a", "Feed x HTTPError HTTP 503"))
    check("also in an access log", prod.fingerprint("a", 'GET / HTTP/1.1" 502 x') != prod.fingerprint("a", 'GET / HTTP/1.1" 504 x')
          and prod.fingerprint("a", "statusCode=502 x") != prod.fingerprint("a", "statusCode=503 x")
          and len(prod.group("a", ['{"msg":"proxy","status":502}', '{"msg":"proxy","status":503}'], [])[0]) == 2)
    check("other status keys count too", len(prod.group("a", ['{"level":50,"msg":"x","statusCode":502}', '{"level":50,"msg":"x","statusCode":503}',
                                                               '{"level":50,"msg":"502","status":502}', '{"level":50,"msg":"503","status":503}'], [])[0]) == 4)
    check("a status alone keeps the rest of its line", len(prod.group("a", ['{"statusCode":500,"reason":"disk"}', '{"statusCode":500,"reason":"login"}'], [])[0]) == 2)
    check("a 5xx answer counts under any status key", prod.is_error('{"level":"info","statusCode":502}') and prod.is_error('{"level":"info","http_status":502}'))
    check("counters are not HTTP codes", prod.fingerprint("a", "batch failed errorCount=502") == prod.fingerprint("a", "batch failed errorCount=503")
          and prod.fingerprint("a", "x failed httpRequests=502") == prod.fingerprint("a", "x failed httpRequests=503"))
    check("another service is another error", prod.fingerprint("b", "x") != prod.fingerprint("a", "x"))
    check("a JSON line is reduced to its message",
          prod.message('{"level":50,"time":1,"msg":"no reply","err":{"message":"ETIMEDOUT","stack":"s"}}') == "no reply: ETIMEDOUT")
    line = ('ERROR failed password=hunter2 url=postgres://u:pw@db/x Authorization: Bearer abcdefghijk mail ana@example.com '
            'key 9f8e7d6c5b4a39281706f5e4d3c2b1a0ff')
    found, _, _ = prod.group("a", [line], [])
    text = next(iter(found.values()))["text"]
    check("secrets and addresses are masked", not any(s in text for s in ("hunter2", ":pw@", "abcdefghijk", "ana@", "9f8e7d")), text)
    check("stack trace lines are left out", prod.group("a", ["    at fail (error.js:1)", '  File "error.py", line 1'], [])[0] == {})
    check("half a character does not stop the check", len(prod.group("a", ['{"level":50,"msg":"x \\ud800"}'], [])[0]) == 1)
    check("durations are read", prod.duration("3d") == 3 * 86400 and prod.duration("30m") == 1800)


def test_alike():
    def item(text, count=1, **more):
        return {"host": "h", "service": "s", "warning": False, "count": count, "last": f"{count}", "first": count, "key": text, "text": text,
                "was": 1, "now": 4} | more

    feeds = [item(f"app - ERROR - Feed shop{n}-{kind} scan health=failed cause={why} recovered=False", n + 1)
             for n, (kind, why) in enumerate([("tv", "Timeout"), ("pc", "Timeout"), ("tv", "BadPage")] * 3)]
    groups = prod.alike(feeds)
    check("one failing shop is one line", len(groups) == 1 and groups[0]["count"] == 45 and groups[0]["last"] == "9", groups)
    check("with the words that differ", "{cause=Timeout, cause=BadPage}" in groups[0]["text"], groups[0]["text"])
    codes = prod.alike([item(f"Feed shop{n} could not be read: HTTPError HTTP {code}") for n, code in enumerate((403, 503))])
    check("both HTTP error codes are shown", "{403, 503}" in codes[0]["text"], codes)
    check("and every error in it", len(groups[0]["keys"]) == 9 and groups[0]["first"] == 1)
    many = prod.alike([item(f"the scan of one shop failed because of cause{chr(65 + n)} today") for n in range(prod.LISTED + 5)])
    check("no word is left out", len(many) == 2 and all(f"cause{chr(65 + n)}" in many[0]["text"] + many[1]["text"] for n in range(prod.LISTED + 5)), many)
    numbered = prod.alike([item("ERROR Feed shop1 failed with Timeout"), item("ERROR Feed shop2 failed with BadPage"),
                           item("ERROR Feed shop3 failed with Refused")])
    check("numbered names are listed", len(numbered) == 1 and "{shop1, shop2, shop3}" in numbered[0]["text"], numbered)
    address = prod.alike([item("ERROR connection to 10.0.0.1:443 of the shop failed: timeout"), item("ERROR connection to 10.0.0.2:443 of the shop failed: refused")])
    check("addresses are listed", len(address) == 1 and "{10.0.0.1:443, 10.0.0.2:443}" in address[0]["text"], address)
    fill = [item((f"{chr(97 + n % 26) * 3}{chr(97 + n // 26) * 3} " * 10).strip()) for n in range(60)]
    other = [feed | {"host": "h2"} for feed in feeds]
    check("a noisy server does not stop grouping for another", len(prod.alike(fill + other)) == 61)
    check("rates add up", groups[0]["was"] == 9 and groups[0]["now"] == 36)
    check("the largest group comes first", prod.alike([item("one big thing went wrong", 30), *feeds])[0]["count"] == 45)
    check("a line without a time does not hide the time", prod.alike([feeds[0], feeds[1] | {"last": "?"}])[0]["last"] == "1")
    check("dashes are not words", len(prod.alike([item("app - ERROR - boom"), item("app - ERROR - crash")])) == 2)
    started = time.monotonic()
    prod.alike([item(f"{chr(97 + n % 26)}{chr(97 + n // 26 % 26)}{chr(97 + n // 676)} " * 9) for n in range(8000)])
    check("many different errors are grouped quickly", time.monotonic() - started < 10)
    check("short or different messages stay apart", len(prod.alike([item("disk failed"), item("login failed"), item("payment of order was refused by the bank"),
                                                                     item("payment of nobody could ever reach our bank")])) == 4)
    check("so do other services and levels", len(prod.alike([feeds[0], feeds[1] | {"service": "t"}, feeds[2] | {"warning": True}])) == 3)


def test_note():
    good = '[[server]]\nhost = "h"\ncontainers = ["app"]\n'
    check("a good note is accepted", not refused(good))
    check("the template is a good note", not refused(prod.TEMPLATE))
    for name, text in {
        "an ssh option as host": good.replace('"h"', '"-oProxyCommand=x"'),
        "shell code in a name": good.replace('"app"', '"a;rm x"'),
        "a quote in a disk": good + "disks = [\"/'\"]\n",
        "a misspelled setting": good.replace("containers", "container"),
        "the same host twice": good + good,
        "an empty note": "",
        "broken TOML": "[[server",
        "a file address": '[[url]]\naddress = "file:///etc/passwd"\n',
        "an empty ignore text": good + '[[ignore]]\ntext = " "\n',
    }.items():
        check(f"refused: {name}", refused(text))


def test_states():
    box = {"status": "running", "health": "", "exit": 0, "policy": "always", "oom": False}
    check("a running container is fine", prod.container_problem(box) is None)
    check("an unhealthy one is not", "unhealthy" in prod.container_problem(box | {"health": "unhealthy"}))
    check("a container that never started is not", prod.container_problem(box | {"status": "created"}) == "was never started")
    check("a finished job is fine", prod.container_problem(box | {"status": "exited", "policy": "no"}) is None)
    check("a stopped service is not", "exited" in prod.container_problem(box | {"status": "exited"}))
    check("running out of memory is named", "out of memory" in prod.container_problem(box | {"status": "exited", "exit": 137, "oom": True}))
    unit = {"LoadState": "loaded", "ActiveState": "inactive", "SubState": "dead", "Type": "oneshot", "Result": "success"}
    check("a finished oneshot unit is fine", prod.unit_problem(unit) is None)
    check("a stopped unit is not", prod.unit_problem(unit | {"Type": "simple"}) is not None)
    check("an unknown unit is not", prod.unit_problem({"LoadState": "not-found"}) == "is not-found")


def test_url():
    def answer(error):
        def fail(*args, **kwargs):
            raise error
        saved, prod.urllib.request.urlopen = prod.urllib.request.urlopen, fail
        try:
            return prod.check_url("https://user:pw@example.invalid/x?key=1")
        finally:
            prod.urllib.request.urlopen = saved

    def status(code):
        return urllib.error.HTTPError("u", code, "m", None, None)

    check("502 is broken", answer(status(502))[0] == "broken")
    check("403 is not checked", answer(status(403))[0] == "missed")
    check("a broken answer does not stop the check", answer(http.client.BadStatusLine("x"))[0] == "broken")
    kind, line = answer(OSError("no route"))
    check("no answer is broken, without the secrets of the address", kind == "broken" and "pw" not in line and "key=" not in line, line)


FAKE_DOCKER = r"""#!/bin/sh
cd "$FAKE" || exit 9
case "$1" in
  ps) [ -f nodocker ] && { echo "permission denied" >&2; exit 1; }; cat ps ;;
  inspect) for name; do :; done; cat "$name.json" ;;
  logs) for name; do :; done; [ -f "$name.log" ] || { echo "Error response from daemon: configured logging driver does not support reading" >&2; exit 1; }; cat "$name.log" ;;
esac
"""
FAKE_SYSTEMCTL = """#!/bin/sh
printf 'LoadState=loaded\\nActiveState=active\\nSubState=running\\nResult=success\\nType=simple\\nNRestarts=0\\n'
"""
FAKE_JOURNALCTL = """#!/bin/sh
case " $* " in *" -q "*) quiet=1 ;; esac
[ -f "$FAKE/hint" ] && [ -z "$quiet" ] && echo "Hint: You are currently not seeing messages from other users." >&2
echo "2026-01-01T10:00:00+0000 host job[1]: ERROR import broke"
"""


def test_server(root):
    fake, tools, repo = root / "fake", root / "tools", root / "repo"
    for path in (fake, tools, repo):
        path.mkdir()
    for name, text in (("docker", FAKE_DOCKER), ("systemctl", FAKE_SYSTEMCTL), ("journalctl", FAKE_JOURNALCTL)):
        (tools / name).write_text(text, encoding="utf-8", newline="\n")
        (tools / name).chmod(0o755)
    os.environ["PATH"] = f"{tools}{os.pathsep}{os.environ['PATH']}"
    os.environ["FAKE"] = fake.as_posix()

    git(repo, "init", "-q", "-b", "main")
    git(repo, "commit", "-q", "--allow-empty", "-m", "one")
    live = git(repo, "rev-parse", "HEAD")
    git(repo, "commit", "-q", "--allow-empty", "-m", "fix the import")
    git(root, "clone", "-q", "--bare", str(repo), "origin.git")
    git(repo, "remote", "add", "origin", str(root / "origin.git"))
    os.chdir(repo)

    def container(name, log, **changes):
        facts = {"status": "running", "health": "", "restarts": 0, "started": "2025-01-01T00:00:00.123456789Z",
                 "created": "2025-01-01T00:00:00.123456789Z", "exit": 0, "oom": False, "policy": "always", "revision": live,
                 "project": "shop"}
        (fake / f"{name}.json").write_text(json.dumps(facts | changes), encoding="utf-8", newline="\n")
        if log is not None:
            (fake / f"{name}.log").write_text(log, encoding="utf-8", newline="\n")

    def error(text, times=1):
        stamp = (datetime.now(timezone.utc) + timedelta(seconds=1)).strftime("%Y-%m-%dT%H:%M:%S")
        return "".join(f"{stamp}.123456789Z ERROR {text} {n}\n" for n in range(times))

    code, out = call("check")
    check("without a note, check asks for one", code == 3 and "Save one as" in out, out)
    path = prod.folder() / f"{prod.project()[1]}.toml"
    path.write_text('also = ["the import"]\n[[server]]\nhost = "local"\ncompose = ["shop"]\nunits = ["job.service"]\n', encoding="utf-8")
    (fake / "ps").write_text("shop-web shop\nshop-db shop\nother-app other\n", encoding="utf-8", newline="\n")
    container("shop-web", error("payment failed", 2) + "2026-01-01T10:00:00Z INFO 3 failed\n2026-01-01T10:00:00Z fine\n")
    container("shop-db", "", revision=None)
    container("other-app", error("not ours"))

    def checked():
        return json.loads(path.with_suffix(".state.json").read_text(encoding="utf-8"))["servers"]["local"]["checked"]

    code, out = call("check")
    check("the check runs", code == 0, out)
    check("nothing is broken", "none" in section(out, "Broken now"), out)
    new = section(out, "New errors")
    check("errors are grouped", "shop-web: 2x" in new and "payment failed" in new, out)
    check("errors of a systemd unit are found", "job.service: 1x" in new and "import broke" in new, out)
    check("other projects are left alone", "other-app" not in out and "not ours" not in out, out)
    check("the missing commit is named", "1 commit(s) behind" in out and "fix the import" in out, out)
    check("an image without a commit is named", "live version of shop-db" in section(out, "Not checked"), out)
    check("other places are handed to the agent", "the import" in section(out, "Check these yourself"), out)
    stored = path.with_suffix(".state.json").read_text(encoding="utf-8")
    check("no log text is stored", "payment" not in stored and "broke" not in stored, stored)

    container("shop-web", error("payment failed", 2) + error("disk quota exception"), restarts=2)
    _, out = call("check")
    check("a known error is not new", "payment" not in section(out, "New errors") and "payment" in section(out, "Errors that earlier"), out)
    check("an unknown one is", "disk quota" in section(out, "New errors"), out)
    check("restarts are reported", "restarted by itself 2 time(s)" in section(out, "Broken now"), out)
    container("shop-web", error("payment failed", 40), restarts=2)
    _, out = call("check")
    check("a more frequent error is reported", "payment" in section(out, "Errors that became more frequent"), out)
    container("shop-web", "2026-01-01T10:00:00Z WARNING retry failed\n" * 3 + error("one real problem"), restarts=2)
    new = section(call("check")[1], "New errors")
    check("errors come before warnings", 0 < new.find("one real problem") < new.find("retry failed"), new)
    container("shop-web", error("payment failed", 40), restarts=2)
    _, out = call("check")
    check("old restarts are not reported again", "restarted" not in out, out)

    def rates():
        return {k: v["rate"] for k, v in json.loads(path.with_suffix(".state.json").read_text(encoding="utf-8"))["errors"].items()}

    rate = rates()
    time.sleep(2.2)
    _, out = call("check")
    check("the same lines read twice are not more frequent", "none" in section(out, "Errors that became more"), out)
    check("and keep their rate", rate == rates())
    container("shop-web", error("payment failed", 5), restarts=2)
    call("check")
    check("a few minutes do not change the rate", rate == rates())
    container("shop-web", error("insufficient permissions, upload failed"), restarts=2)
    check("an application without permissions is not an unreadable log", "upload failed" in section(call("check")[1], "New errors"))
    container("shop-web", '2026-01-01T10:00:00Z - INFO - {"status":503,"msg":"proxy"}\n'
              + '2026-01-01T10:00:00Z {"msg":"' + "é" * prod.MAX_WIDTH + '","error":"late"}\n2026-01-01T10:00:00Z ERROR no line end', restarts=2)
    new = section(call("check")[1], "New errors")
    check("a 5xx answer in an INFO line is found", "503" in new, new)
    check("an error at the end of a long line is found", "éééé" in new, new)
    check("a last line without a line end is found", "no line end" in new, new)
    feeds = "".join(f"2026-01-01T10:00:00Z ERROR scan of shop{chr(97 + n)} went wrong because of a timeout\n" for n in range(25))
    container("shop-web", feeds, restarts=2)
    new = section(call("check")[1], "New errors")
    check("similar errors share a line and none is left out", "New errors in the logs: 2" in "New errors" + new and all(f"shop{chr(97 + n)}" in new for n in range(25)), new)
    check("and all are known afterwards", "none" in section(call("check")[1], "New errors"))
    many = "".join(f"2026-01-01T10:00:00Z ERROR {a}{b} exploded\n" for a in "abcdefgh" for b in "qrstuvwx")
    container("shop-web", many, restarts=2)
    first = call("check", "--since", "2d")[1]
    check("and the time they come from is read again", time.time() - checked() > 47 * 3600)
    second = call("check")[1]
    check("errors that did not fit are still new next time", "and 14 more kinds" in first and "New errors in the logs: 14" in second, second)
    container("shop-web", error("payment failed", 40), restarts=2)

    code, out = call("ignore", "Payment failed", "--why", 'a "known" one')
    _, out = call("check")
    check("an ignored error is left out", code == 0 and "payment" not in out and "40 log line(s) the user ignores" in out, out)
    check("a short text to ignore is refused", call("ignore", "error", "--why", "x")[0] == 2)

    state = json.loads(path.with_suffix(".state.json").read_text(encoding="utf-8"))
    state["servers"]["local"]["checked"] = earlier = time.time() - 2 * 86400
    path.with_suffix(".state.json").write_text(json.dumps(state), encoding="utf-8")
    call("check", "--since", "1h")
    check("a short look does not hide the days before it", checked() == earlier)
    (fake / "shop-db.log").unlink()
    _, out = call("check")
    check("unreadable logs are reported", "logs of shop-db: Error response from daemon: configured" in section(out, "Not checked"), out)
    check("and read again next time", checked() == earlier)
    container("shop-db", "")
    state["servers"]["local"]["checked"] = time.time() - 30 * 86400
    path.with_suffix(".state.json").write_text(json.dumps(state), encoding="utf-8")
    check("a long pause between checks is reported", "the last check was 30d ago" in section(call("check")[1], "Not checked"))
    state["servers"]["local"]["checked"] = earlier
    path.with_suffix(".state.json").write_text(json.dumps(state), encoding="utf-8")
    (fake / "hint").touch()
    _, out = call("check")
    check("a journal the user may not read is reported", "logs of job.service: this user may not" in section(out, "Not checked"), out)
    (fake / "hint").unlink()

    (fake / "ps").write_text("shop-web shop\n", encoding="utf-8", newline="\n")
    _, out = call("check")
    check("a container that disappeared is reported", "shop-db was there" in section(out, "Broken now"), out)
    check("and stays reported", "shop-db was there" in section(call("check")[1], "Broken now"))
    check("a full check moves on", checked() > earlier)
    (fake / "ps").write_text("", encoding="utf-8")
    _, out = call("check")
    check("a project without containers is broken", "no container of the Compose project shop" in section(out, "Broken now"), out)
    noise = '2026-01-01T10:00:00Z {"level":30,"msg":"failed"}\n2026-01-01T10:00:00Z level=info msg="failed"\n2026-01-01T10:00:00Z x - INFO - failed\n'
    (fake / "ps").write_text("shop-web shop\nshop-db shop\n", encoding="utf-8", newline="\n")
    container("shop-web", r'2026-01-01T10:00:00Z level=error msg="C:\new INFO x"' + "\n" + noise * 2000, restarts=2)
    _, out = call("check")
    check("an error among many INFO lines is found, with its backslashes", r"C:\new INFO x" in section(out, "New errors") and "only the newest" not in out, out)
    text = path.read_text(encoding="utf-8")
    path.write_text(text.replace('compose = ["shop"]', 'containers = ["shop-web"]'), encoding="utf-8")
    _, out = call("check")
    check("a service taken out of the note is not missing", "none" in section(out, "Broken now"), out)
    path.write_text(text, encoding="utf-8")
    state = path.with_suffix(".state.json")
    state.write_text('{"servers": {"local": null}, "errors": {}}', encoding="utf-8")
    check("a memory of the wrong shape is replaced", "is damaged" in call("check")[1])
    container("shop-db", "", status="exited", policy="no")
    check("a stopped container without an error is left to the agent", "shop-db stopped" in section(call("check")[1], "Not checked"))
    container("shop-db", "")
    code, out = call("look", "local")
    check("look lists the containers and disks", code == 0 and "shop-web" in out and "%" in section(out, "Disks"), out)
    (fake / "nodocker").touch()
    _, out = call("check")
    check("docker that cannot be used is not a broken service",
          "permission denied" in section(out, "Not checked") and "none" in section(out, "Broken now"), out)
    (fake / "nodocker").unlink()

    path.with_suffix(".state.json").write_text("{", encoding="utf-8")
    code, out = call("check")
    check("a damaged memory is reported and replaced", code == 0 and "is damaged" in out and checked(), out)

    saved, prod.on_server = prod.on_server, lambda *args: "cut off"
    _, out = call("check")
    check("an incomplete answer is reported", "stopped early" in section(out, "Not checked"), out)

    def unreachable(*args):
        raise prod.Unavailable("Connection timed out")
    prod.on_server = unreachable
    _, out = call("check")
    check("a server that does not answer is reported", "local: Connection timed out" in section(out, "Not checked"), out)
    prod.on_server = saved


def main():
    start = Path.cwd()
    # Git makes its object files read-only, which stops Windows from deleting them.
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        root = Path(folder).resolve()
        os.environ["PROD_CHECK_DIR"] = str(root / "notes")
        (root / "notes").mkdir()
        try:
            test_text()
            test_alike()
            test_note()
            test_states()
            test_url()
            if shutil.which("sh"):
                test_server(root)
            else:
                print("skip the server tests: no sh on this computer")
        finally:
            os.chdir(start)
    print(f"\n{fails} failure(s)")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
