#!/usr/bin/env python3
# /// script
# requires-python = ">=3.13"
# dependencies = ["requests>=2.28", "beautifulsoup4>=4.11"]
# ///
"""Live smoke check: search every shop once and fail when a shop stops answering,
its records lose their core fields or a client falls back to a poorer source. It calls the
real shops, so it is not a test_*.py file and tests/run_all.py never runs it; the scheduled live-smoke workflow does.

Run: uv run tests/mk-tech-shop-search/live_smoke.py [--query logitech]"""
import argparse
import json
import os
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
MKSHOP = os.path.join(ROOT, "skills", "mk-tech-shop-search", "scripts", "mkshop.py")
# Share of records that must carry each field; a shop far below it has probably changed
# its API or page structure. Price is looser: some shops list "ask for price" items.
CORE = {"title": 0.95, "url": 0.95, "price_mkd": 0.5}
# Fields that only some shops put in their listings, needed to match a product across shops.
# On 2026-12-31 these shops filled them in at least 93% of the results for two brands.
EXTRA = {
    "brand": (0.5, {"setec", "anhoch", "neksio", "ddstore", "neptun", "hivetec", "ananas", "tehnomarket"}),
    "ean": (0.5, {"setec", "neksio", "neptun", "ananas"}),
}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--query", default="logitech", help="a brand every shop carries")
    ap.add_argument("--min-filled", type=float, help="override every field's required share (0-1)")
    ap.add_argument(
        "--unreachable", default="",
        help="comma-separated shops known to block this network; their failures are reported, not counted",
    )
    a = ap.parse_args()
    unreachable = {k.strip() for k in a.unreachable.split(",") if k.strip()}

    with tempfile.TemporaryDirectory() as tmp:
        out = os.path.join(tmp, "smoke.json")
        proc = subprocess.run(
            [sys.executable, MKSHOP, "search", a.query, "--no-table", "--json", out],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
        )
        if not os.path.exists(out):
            print(proc.stdout)
            print(f"FAIL mkshop.py exited {proc.returncode} without writing results")
            return 1
        with open(out, encoding="utf-8") as f:
            env = json.load(f)

    failures = []
    for key, st in env["stores"].items():
        recs = [r for r in env["results"] if r.get("store") == key]
        problems = []
        if st["status"] != "ok":
            problems.append(f"status {st['status']}: {st.get('message')}")
        elif not recs:
            problems.append(f"no results for {a.query!r}")
        problems += [w for w in st.get("warnings") or [] if "falling back" in w]
        fields = CORE | {f: share for f, (share, shops) in EXTRA.items() if key in shops}
        for field, share in fields.items():
            filled = sum(1 for r in recs if r.get(field) not in (None, ""))
            if recs and filled / len(recs) < (share if a.min_filled is None else a.min_filled):
                problems.append(f"{field} filled in {filled}/{len(recs)}")
        line = "; ".join(problems) or f"{len(recs)} results"
        if key in unreachable:
            note = "" if problems else " (reachable now; consider removing it from --unreachable)"
            print(f"skip {key:<12} {line}{note}")
            continue
        print(("FAIL " if problems else "ok   ") + f"{key:<12} {line}")
        if problems:
            failures.append(key)

    print(f"\n{len(failures)} shop(s) failing" + (f": {', '.join(failures)}" if failures else ""))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
