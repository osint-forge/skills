# whats-next

Answers "what next?" for a project with one recommendation that has been checked, or says
that nothing is worth doing. It only suggests; nothing starts until you agree.

Ask in your own words: "what next?", "what's the current state here?", "any further UX
improvements?". Naming an area keeps the answer to that area.

## How it chooses

It prefers, in this order: something broken now, work already started, a problem people
meet, and an improvement with a clear benefit. Each suggestion comes with its proof, such
as a file and line or an issue. Work that solves itself or belongs to someone else is left
out.

When you turn a suggestion down or postpone it, it is recorded with your reason, so no
agent suggests it again unless the facts change.

## Install

```bash
npx skills add osint-forge/skills --skill whats-next
```

## Requirements

- Python 3.13+ and git.
- [GitHub CLI](https://cli.github.com), signed in, for PRs, CI, issues and Dependabot
  alerts. Without it, or for a repository that is not on github.com, those are listed as not checked.

## Network and files

`scripts/facts.py show` reads the local repository and asks GitHub through `gh`. It changes
nothing.

Your decisions are kept in `~/.agents/whats-next/`, one file per project
(`<owner>--<repository>.md` for GitHub) and one line each.
The file never enters the repository. All clones, worktrees and agents on this computer
share it, and you can edit or delete it. Set `WHATS_NEXT_DIR` to keep these files elsewhere.
