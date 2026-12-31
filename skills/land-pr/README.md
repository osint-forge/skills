# land-pr

Takes one GitHub pull request from its current state to merged: a review that fits the
risk, fixes for what holds up, CI, the merge, cleanup and a check of the result. Saying
"land it" once replaces the usual "review it", "fix it", "is CI green?", "merge it". Agents
also use it when you only agree to a merge: a PR that is already reviewed is
then only checked and merged, and any other commit needs your agreement again.

## What it will and will not do

Asking your agent to land a PR lets it push fixes to that PR's branch, merge it and
delete the merged local branch, along with the worktree it made for that PR. When you are an admin and the only thing missing is an
approving review, it merges with your admin rights.

`scripts/land.py` checks the PR again right before merging and refuses when:

- the PR has commits that were not reviewed, now targets another branch, or your local branch has unpushed ones;
- a check failed, is still running, or is required but never started;
- the PR is a draft, conflicts with its base branch or is behind a base that requires it;
- someone requested changes, commented in a thread that is still open, or was asked for a
  review and has not given one;
- people reviewed each other in at least 3 of the 20 newest merged PRs, or the rules ask for several
  approvals or a code owner, because a team reviews there, until you agree to go ahead without them;
- an admin merge would also bypass a rule the script cannot check, such as signed commits, or the rules cannot be read.

It never force-pushes, and never replies to or resolves review comments.

## Reviews

Docs and simple dependency bumps get a read of the diff, normal code one ordinary review,
and risky changes a [`council-review`](../council-review/). Say "land it quick" or "land it
with a council" to choose yourself. A council sends the code to several providers, so
for private repositories it runs only when you ask or the repository allows it.

## Install

```bash
npx skills add osint-forge/skills --skill land-pr --skill council-review
```

`council-review` is optional; without it, the agent asks you about risky changes.

## Requirements

- Windows, macOS or Linux, with any shell.
- Python 3.12+ and git. With [uv](https://docs.astral.sh/uv/), `uv run` downloads Python when needed.
- [GitHub CLI](https://cli.github.com), signed in with write access to the repository.

## Network and files

The script talks only to GitHub, through `gh` and `git`. It writes no files of its own;
`cleanup` updates the base branch and deletes the merged local branch in your checkout. With
`--remove-worktree` it also removes that branch's worktree, unless it has uncommitted changes
or ignored files other than caches such as `node_modules`.

## Use the script directly

```bash
uv run scripts/land.py status 123
uv run scripts/land.py wait 123 --admin
uv run scripts/land.py merge 123 --head <commit> --base main --admin
uv run scripts/land.py cleanup 123 --remove-worktree
uv run scripts/land.py wait 123    # after the merge: the base branch's checks
```

Exit codes: 0 ready or done, 1 needs action, 2 error, 8 still waiting.
