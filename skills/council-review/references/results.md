# Round results

`council.py run` writes `<out>/round-N/`: one `<key>.md` answer per member and
`results.json`, written last.

## Exit codes

- `0`: at least one usable review. For `check`: every member answered, and every native
  member's CLI was found (a native member gets no test prompt; check the plain member
  of the same CLI for its sign-in).
- `2`: no usable review. For `check`: at least one member failed or a native member's
  CLI is missing.
- `3`: a member changed the reviewed checkout (listed in `worktree_changed`). Unless you
  used `--in-place`, that was the throwaway worktree, so your work is safe, but treat
  that member's review with suspicion.

## results.json

Per member:

- `status`: `ok`, `unparsed`, `error`, `timeout` or `missing`, or `native` for a native
  member's answer (its CLI's own review: no verdict, score or parsed findings; read
  `<key>.md` in full). A native member always runs again under `--skip-approved`.
- `verdict` and `score`, when the member's answer gave them in a form the script parses.
- `findings`: parsed findings with `severity`, `file`, `line`, `claim` and `fix`.
- `elapsed_s`: wall time.
- `error`, with the message from the error events in Codex's JSON output. When there is none and
  the CLI exited with an error, also `stderr_tail`: the last line of its stderr, usually the
  sign-in or model error.
- `quota_resets_at`: when the member's quota resets (UTC), if it ran out and its CLI says
  when. `--retry-failed` leaves the member out until then.
- `usage`: `input_tokens` (cached input included), `output_tokens`, and `cost_usd` or
  `premium_requests` when the CLI reports them; `null` when it reports nothing. A member
  that timed out keeps the usage it reported before it was stopped, and a rerun into
  the same round adds to the earlier attempt's usage.
- `attempts`: how many times the member ran in this round, when more than once.

Per round: `head`, `blind`, `ledger` (whether reviewers saw the ledger), `focus`,
`target`, `skipped` (members left out by `--skip-approved`, with the round and score of
their approval), `excluded` and `worktree_changed`. A rerun into a round keeps its
`focus` and `target` unless you pass new ones, and its `excluded` members until they run.

Severity labels `blocker`, `should` and `nit` are kept; `critical`, `major` and `minor`
map to them. Any other label gets severity `unknown` with its raw `label`: judge it
yourself.

## findings.md

`round-N/findings.md` groups the round's parsed findings by file, joining findings
within three lines of each other, and sorts the groups by worst severity, then by how
many members raised them. Grouping is mechanical: two members at the same line may
describe different bugs, and one bug may be reported at two places. Use it to find
agreement quickly, then verify each claim. When one file's findings span several rows,
a "By file" table follows with the members per file, because a finding about a whole
file (a stray log, say) is often reported at different lines. A "Native reviews" list
at the end points at each native member's answer, which is not in the table.

## scores.md

`<out>/scores.md` is the score table across rounds, one row per member, model and
effort. Report it unchanged. A "Usage" table follows with each member's tokens and cost
summed over all rounds, as each CLI reports them; CLIs count differently, so compare
sizes, not exact numbers. With `--target N`, it ends with whether every member of the
latest round scored at least N; a member that failed or has no score has not met it, nor has one that
approves while listing a blocker, a should or a finding of unknown severity (its cell says
"but lists a ..."), and members
skipped by `--skip-approved` are listed with the score they approved with. Native
members do not count toward the target, and a round of only native members meets none.
A round whose `results.json` is damaged is named as left out; if it is the latest one, the
target is not checked.

## Score scale

The reviewer prompt defines it, so scores are comparable across members: 10 merge as
is, 8-9 nits only, 5-7 at least one should and no blocker, 0-4 at least one blocker.
