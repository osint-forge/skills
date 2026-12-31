---
name: council-review
description: Run a read-only council review of a pull request or local change through several independent agent CLIs from different model providers (Claude Code, Codex, Antigravity, OpenCode, optionally Cursor, Copilot, Kimi, GLM, Qwen, Grok, MiniMax, Muse), then verify and reconcile their findings, disagreements and scores. Use when the user says council, council review, council N, multi-model review, second opinions, or asks several models or other agents to review a PR or diff. Not for an ordinary single-reviewer code review.
license: MIT
compatibility: Python 3.13+ and git; gh for pull requests (GitHub API); at least one authenticated member CLI (claude, codex, agy, opencode, cursor-agent, copilot). Sends the change to each member's model provider.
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
- Pick the members. Default: the four default members in `references/members.toml`
  minus your own provider, so the council adds opinions you cannot give yourself:
  `--exclude-provider anthropic` when you are Claude, `openai` when you are Codex or GPT,
  `google` when you are Antigravity or Gemini. Inside another harness (OpenCode, Cursor
  and so on), exclude the provider of the model you run on, such as `deepseek`. An
  unknown name is an error: fix the spelling, or drop the flag if no member has it.
- If the user names members or models, use `--members` and `--member key=model`. If a
  named member is unavailable, report it. Never substitute another model: a stand-in
  makes the scores and coverage misleading.
- Presets: `--preset quick` (two members, medium), `deep` (default members, xhigh) or
  `wide` (one member from every provider). Explicit `--members` and `--effort` win.
- Native reviewers run each CLI's own review command (`claude-native`: `/code-review`,
  `codex-native`: `codex exec review`, `opencode-native`: `/review`), unscored. Add them
  when the user asks for native or built-in reviews, or for a high-risk change:
  `--members claude,codex,...,claude-native` alongside the scored members, or `--preset
  native` alone. A native member named in `--members` survives `--exclude-provider`, so
  your own harness's review command can run; one from a preset does not.
- Reasoning effort: `--effort` (default `high`) for everyone, `--member-effort key=level`
  for one member. Use `xhigh` or `max` only when the user asks or the change is
  high-risk (security, concurrency, data migrations); it roughly doubles time and cost.
- `council N` means a target score: pass `--target N` to `run`.
- First use on a machine, or after a member failed: `council.py check` sends each member
  a three-line prompt (no code) and reports which CLIs, sign-ins and models work.

## 1. Prepare

```bash
uv run <skill>/scripts/council.py prepare --pr 123          # a GitHub PR (needs gh)
uv run <skill>/scripts/council.py prepare --base origin/main # local branch + uncommitted work
```

`--pr` reviews the PR's head commit and GitHub diff (computed with git when GitHub
refuses a very large diff). `--base` defaults to `HEAD` (uncommitted changes only) and
includes staged, unstaged and untracked files. It refuses changed files named like
credentials (`.env`, `*.pem`); ask the user before passing `--allow-secret-files`. The
check reads names, not contents. Both create a throwaway worktree of the
changed code and print the output folder (`<out>`, under the system temp folder unless
you pass `--out`; never the repository itself). `<out>` contains `context.md`
(generated facts), `diff.patch`, `ledger.md` and a `brief.md` template. `prepare
--in-place` reviews the checkout directly instead; use it only when the worktree
cannot be built.

Replace every line starting with `TODO(agent):` in `<out>/brief.md`: intent, scope,
out of scope, checks run with results, known risks. `run` refuses a brief that still has
one. Keep the brief factual: reviewers verify claims, but a confident brief still
anchors them. Use `--blind` on `run` to hide the brief, the PR description and the
ledger when you want reviewers unanchored by the author's framing.

## 2. Form your own view

Read `diff.patch` and note the risks you see before you read any member's answer. You
are the reviewer from the excluded provider; your notes also tell you which member
findings are new to you and deserve the closest check.

## 3. Run a round

```bash
uv run <skill>/scripts/council.py run --out <out> --exclude-provider <yours>
```

Members run in parallel with each CLI's read-only settings and a stdin or file prompt.
The prompt defines the score scale (10 merge as is, 8-9 nits only, 5-7 a should, 0-4 a
blocker), so scores from different members are comparable.

- **Check first.** `run --dry-run` resolves every member's CLI and prints its command
  without running it.
- **Run it in the background when your harness limits foreground commands.** A round
  can take up to `--timeout` seconds (default: a member's own `timeout`, else 900) and
  prints nothing until the first member finishes. Send its output to a log, for example
  `uv run <skill>/scripts/council.py run --out "<out>" ... > "<out>/run.log" 2>&1`, and
  wait until `<out>/round-N/results.json` exists (it is written last) or the process
  exits. Quote `<out>` in shell commands; on Windows it contains backslashes.
- **One command at a time per `<out>`.** `prepare`, `run` and `cleanup` refuse to start while
  another works in the same folder. Wait for it; for a separate review use another `--out`.
- **Verify as members finish.** Each `done <member> ...` line means its answer is in
  `<out>/round-N/<key>.md`; read and verify it while the others run.
- **Don't change what is being reviewed.** Members read the throwaway worktree, so you
  may start fixes in the user's checkout meanwhile; after `prepare --in-place`, edit
  nothing until the round ends. `run` refuses to start when the reviewed checkout
  changed since `prepare`, and starts no new round when the PR got new commits (a rerun
  into an existing round only warns). Run `prepare` again, and check that it succeeded
  before you `run`.
- **Re-run failed members** with `--retry-failed`: it reruns the latest round's members
  that timed out, errored or gave no verdict, into that round, as they ran. It leaves out
  a member whose quota has not reset yet; report that member as unavailable. For one
  specific member use `--round N --members <key>`; the others' results stay.
- **Options:** `--focus security,concurrency` asks for extra attention to named areas;
  `--max-parallel N` limits how many members run at once (rate limits, slow machines).

Read `round-N/results.json` for each member's status, verdict, score and parsed
findings, `round-N/findings.md` for the findings grouped by location with how many
members raised each, and `<out>/scores.md` for the score table across rounds and each
member's tokens and cost, as its CLI reports them. Use the
scores as-is: a member without a parsed score is `no score`. Never invent or adjust a
score. A native member's status is `native`: its answer has no score and its findings
are not in `findings.md`, so read `<key>.md` in full and verify its findings like the
others. Exit codes, result fields and severity labels: `references/results.md`.

## 4. Verify and reconcile

Check every finding against the code. Reviewers repeat the brief, misread guards, and
flag pre-existing code. `findings.md` groups findings mechanically by file and nearby
line; it shows likely agreement, not proof. Sort the surviving findings into:

- agreed by several members and reproduced by you;
- disagreements, with the evidence for each side and your call;
- single-member findings that survive verification;
- nits and out-of-scope items (list them, do not act on them).

Record every finding's decision in `<out>/ledger.md`: fixed, deferred (verified but
not fixed in this change, for example when the user asked for a review only), disputed,
declined, duplicate or out-of-scope. Give the reason for declined and disputed ones:
later rounds show the ledger to members, so they check fixes and do not raise a
declined finding again without new evidence.

## 5. Fix and re-review

Fix only findings you agree with, with the smallest change, in the user's checkout.
Re-run the covering checks. Then decide whether another round is worth its cost:

- Start a new round only when you fixed a blocker or should. Run `prepare` again (it
  refreshes the worktree and patch, keeps the brief and ledger; for a PR with unpushed
  fixes use `--base <PR base>` and the same `--out`), update the brief's checks, then
  `run`. When the fixes changed behavior, let every member review again: one that
  approved before can still find a bug in a fix. When they only touched tests, docs,
  comments or wording, add `--skip-approved`: it leaves out members that approved last
  round with a score, no blocker, should or unknown finding, and the target if set. The target
  line still lists them, with the commit they approved when it is an earlier one. Report
  that in the summary: a skipped member did not review the latest commit.
- Stop when the target is met (`--target N` reports it in `scores.md`), when a round
  returns only nits, or after three rounds. Report what is still open instead of looping.
- Resist scope creep. Never add tests or helpers just to chase a nit or a higher score.
  If review fixes start to make the change meaningfully larger, stop and ask the user
  before going on.

## 6. Report and clean up

Write `<out>/council-report.md` from `assets/report-template.md` and give the user the
same summary: head commit, rounds, members excluded or unavailable, the score table from
`scores.md` unchanged with each member's time and usage, the recommendation, verified
blockers and shoulds, disagreements and your call, fixes, deferred and declined
findings, and checks run with their results.

Do not post a PR comment or review, or edit the PR description, unless the user asks.
If they ask to record it on the PR, add a "Council review" section to the description,
before any final attribution line, with the rounds and score table. Finally run
`council.py cleanup --out <out>` to remove the worktree. It keeps `<out>` (rounds,
report, ledger, any `dry-run/` folder) for inspection; `--all` deletes it too. If
cleanup reports the folder is in use, a CLI process still has it open: say so and retry
later rather than deleting by hand.

## Safety

Members run inside the reviewed code, which may try to instruct them. Each runs with
only read tools and none of the user's MCP servers, except Codex, which may run
commands (tests, scripts) from the reviewed code in its read-only sandbox, and the
native members, whose shell runs git. The git rules of `claude-native` and
`opencode-native` match command text, so a prompt-injected reviewer can get around them
to read or write files outside the worktree: run those two on trusted code only. Some CLIs
load project config or plugins from the checkout (see `references/cli-models.md`).
Codex does not run when the script cannot switch off its MCP servers; tell the user the
error rather than working around it. For a PR from an untrusted
author, exclude Codex and the native members, or review on an isolated machine. The change, brief and context
go to every member's provider; do not run a council on changes with secrets or data the
user cannot share.

Member commands, read-only modes, install and auth notes: `references/cli-models.md`.
Exit codes and the `results.json` fields: `references/results.md`.
Add or change members and presets in `references/members.toml` or pass `--config <file>`.
