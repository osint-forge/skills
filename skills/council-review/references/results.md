# Round results

`council.py run` writes `<out>/round-N/`: one `<key>.md` answer per member and
`results.json`, written last.

## Exit codes

- `0`: at least one usable review.
- `2`: no usable review.
- `3`: a member changed the reviewed checkout (listed in `worktree_changed`). Unless you
  used `--in-place`, that was the throwaway worktree, so your work is safe, but treat
  that member's review with suspicion.

## results.json

Per member:

- `status`: `ok`, `unparsed`, `error`, `timeout` or `missing`.
- `verdict` and `score`, when the member's answer gave them in a form the script parses.
- `findings`: parsed findings with `severity`, `file`, `line`, `claim` and `fix`.
- `elapsed_s`: wall time.

Severity labels `blocker`, `should` and `nit` are kept; `critical`, `major` and `minor`
map to them. Any other label gets severity `unknown` with its raw `label`: judge it
yourself.

## scores.md

`<out>/scores.md` is the score table across rounds, one row per member, model and
effort. Report it unchanged.
