# Round results

`council.py run` writes `<out>/round-N/`: one `<key>.md` answer per member and
`results.json`, written last.

## Exit codes

- `0`: at least one usable review. For `check`: every member answered.
- `2`: no usable review. For `check`: at least one member failed.
- `3`: a member changed the reviewed checkout (listed in `worktree_changed`). Unless you
  used `--in-place`, that was the throwaway worktree, so your work is safe, but treat
  that member's review with suspicion.

## results.json

Per member:

- `status`: `ok`, `unparsed`, `error`, `timeout` or `missing`.
- `verdict` and `score`, when the member's answer gave them in a form the script parses.
- `findings`: parsed findings with `severity`, `file`, `line`, `claim` and `fix`.
- `elapsed_s`: wall time.
- `error` and, when the CLI exited with an error, `stderr_tail`: the last line of its
  stderr, usually the sign-in or model error.

Per round: `head`, `blind`, `ledger` (whether reviewers saw the ledger), `focus`,
`target`, `excluded` and `worktree_changed`.

Severity labels `blocker`, `should` and `nit` are kept; `critical`, `major` and `minor`
map to them. Any other label gets severity `unknown` with its raw `label`: judge it
yourself.

## findings.md

`round-N/findings.md` groups the round's parsed findings by file, joining findings
within three lines of each other, and sorts the groups by worst severity, then by how
many members raised them. Grouping is mechanical: two members at the same line may
describe different bugs, and one bug may be reported at two places. Use it to find
agreement quickly, then verify each claim.

## scores.md

`<out>/scores.md` is the score table across rounds, one row per member, model and
effort. Report it unchanged. With `--target N`, it ends with whether every member of the
latest round scored at least N; a member without a score has not met it.

## Score scale

The reviewer prompt defines it, so scores are comparable across members: 10 merge as
is, 8-9 nits only, 5-7 at least one should and no blocker, 0-4 at least one blocker.
