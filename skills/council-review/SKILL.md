---
name: council-review
description: Run a read-only council review of a pull request or local change through several independent agent CLIs (Claude Code, Codex, Antigravity, OpenCode), then verify and reconcile their findings, disagreements and scores. Use when the user says council, council review, multi-model review, second opinions, or asks several models to review a PR or diff. Not for an ordinary single-reviewer code review.
license: MIT
compatibility: Python 3.13+ and git; gh for pull requests (GitHub API); at least one authenticated member CLI (claude, codex, agy, opencode). Sends the change to each member's model provider.
---

# Council review

Independent reviewers from different model providers read the same change in a
throwaway worktree. You scope the change, verify what they report, fix what holds up,
and report scores without inventing any. `scripts/council.py` (next to this file) does
the mechanical work. Run it with `uv run` when available, otherwise `python3` (on Windows
`python` or `py -3`); it needs only the standard library.

## 0. Before you start

- Address known issues, outstanding PR comments and failing checks first, so the
  council reviews the real candidate. Skip fixes to code the user plans to discard.
- Pick the members. Default: every member in `references/members.toml` except your
  own provider: `--exclude-provider anthropic` when you are Claude, `openai` when you
  are Codex or GPT, `google` when you are Antigravity or Gemini. Inside another harness
  (OpenCode, Cursor and so on), exclude the provider of the model you run on, such as
  `deepseek`. You review independently anyway.
- If the user names members or models, use `--members` and `--member key=model`. If a
  named member is unavailable, report it. Never substitute another model.
- Reasoning effort is one setting for all members: `--effort` (default `high`). Use
  `xhigh` or `max` only when the user asks or the change is high-risk (security,
  concurrency, data migrations); it roughly doubles time and cost. `low` and `medium`
  suit a quick sanity pass.

## 1. Prepare

```bash
uv run <skill>/scripts/council.py prepare --pr 123          # a GitHub PR (needs gh)
uv run <skill>/scripts/council.py prepare --base origin/main # local branch + uncommitted work
```

`--pr` reviews the PR's head commit and GitHub diff. `--base` defaults to `HEAD`
(uncommitted changes only) and includes staged, unstaged and untracked files. Both
create a throwaway worktree of the changed code and print the output folder (`<out>`,
under the system temp folder unless you pass `--out`; never the repository itself).
`<out>` contains `context.md` (generated facts), `diff.patch`, `ledger.md` and a
`brief.md` template. `prepare --in-place` reviews the checkout directly instead; use it
only when the worktree cannot be built.

Replace every line starting with `TODO(agent):` in `<out>/brief.md`: intent, scope,
out of scope, checks run with results, known risks. `run` refuses a brief that still has
one. Use `--blind` on
`run` to hide the brief when you want reviewers unanchored by the author's framing.

## 2. Run a round

```bash
uv run <skill>/scripts/council.py run --out <out> --exclude-provider <yours>
```

Members run in parallel with each CLI's read-only settings and a stdin or file prompt.

- **Check first.** `run --dry-run` resolves every member's CLI and prints its command
  without running it.
- **Run it in the background when your harness limits foreground commands.** A round
  can take up to `--timeout` seconds (default 900) per member and prints nothing until
  the first member finishes. Send its output to a log, for example
  `uv run <skill>/scripts/council.py run --out "<out>" ... > "<out>/run.log" 2>&1`, and
  wait until `<out>/round-N/results.json` exists (it is written last) or the process
  exits. Quote `<out>` in shell commands; on Windows it contains backslashes.
- **Verify as members finish.** Each `done <member> ...` line means its answer is in
  `<out>/round-N/<key>.md`; read and verify it while the others run.
- **Don't change what is being reviewed.** Members read the throwaway worktree, so you
  may start fixes in the user's checkout meanwhile; after `prepare --in-place`, edit
  nothing until the round ends. `run` refuses to start when the reviewed checkout
  changed since `prepare`; run `prepare` again.
- **Re-run one member** with `--round N --members <key>`; the others' results stay.

Read `round-N/results.json` for each member's status, verdict, score and parsed
findings, and `<out>/scores.md` for the score table across rounds. Use the scores
as-is: a member without a parsed score is `no score`. Never invent or adjust a score.
Exit codes, result fields and severity labels: `references/results.md`.

## 3. Verify and reconcile

Check every finding against the code. Reviewers repeat the brief, misread guards, and
flag pre-existing code. Sort the surviving findings into:

- agreed by several members and reproduced by you;
- disagreements, with the evidence for each side and your call;
- single-member findings that survive verification;
- nits and out-of-scope items (list them, do not act on them).

Record every finding's decision in `<out>/ledger.md`: fixed, deferred (verified but
not fixed in this change, for example when the user asked for a review only), disputed,
declined, duplicate or out-of-scope.

## 4. Fix and re-review

Fix only findings you agree with, with the smallest change, in the user's checkout.
Re-run the covering checks. Start a new round only when a blocker or should was fixed:
run `prepare` again (it refreshes the worktree and patch, keeps the brief and ledger;
for a PR with unpushed fixes use `--base <PR base>` and the same `--out`), update the
brief's checks, then `run`. Default to two rounds. Stop when a round returns only nits.
Resist scope creep: new ideas outside the change go in the report, not the code.

## 5. Report and clean up

Write `<out>/council-report.md` and give the user the same summary:

- head commit reviewed, number of rounds, and members excluded or unavailable;
- the score table from `scores.md`, unchanged, and each member's time;
- recommendation, verified blockers and shoulds, disagreements and how you resolved
  them, fixes made, deferred and declined findings;
- checks run and their results.

Do not post a PR comment or review, or edit the PR description, unless the user asks.
If they ask to record it on the PR, add a "Council review" section to the description
with the rounds and score table. Finally run `council.py cleanup --out <out>` to remove
the worktree. It keeps `<out>` (rounds, report, ledger, any `dry-run/` folder) for
inspection; `--all` deletes it too.

Members run tools inside the reviewed code. For a PR from an untrusted author, note
that a CLI may load project config or plugins from that checkout (see
`references/cli-models.md`); exclude such members or review it in a sandboxed machine.

Member commands, read-only modes, install and auth notes: `references/cli-models.md`.
Exit codes and the `results.json` fields: `references/results.md`.
Add or change members in `references/members.toml` or pass `--config <file>`.
