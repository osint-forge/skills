# prod-check

Answers "any issues on production?" for a project. It looks at the live services without
changing anything and reports only what is broken, new or worse since the last check.

Ask in your own words: "check production", "anything in the logs?", "is the fix live?".

## What it checks

- Docker containers and systemd services: down, unhealthy, restarting, or gone.
- Errors in their logs, grouped, and separated into new, more frequent and already reported.
  Errors that differ in a few words share a line.
- Disk space, from 85% full.
- Addresses that should answer.
- How many commits the live version is behind the default branch, when the image carries the
  `org.opencontainers.image.revision` label.
- Anything else you name, such as an error tracker, which the agent checks itself.

What could not be read is listed as not checked. When you say that an error does not matter,
it is recorded and left out from then on.

## Install

```bash
npx skills add osint-forge/skills --skill prod-check
```

## Requirements

- Python 3.13+ and git, on Windows, macOS or Linux.
- `ssh`, able to sign in to the servers without asking for a password. The servers need a
  POSIX shell, so Windows servers are not supported.
- On the server, a user who may run `docker` or read the systemd journal.

## Network and files

The script connects to the servers and addresses in the project's note, and asks the git
remote for its newest commit. On the servers it only lists, inspects and reads logs.

It keeps two files per project in `~/.agents/prod-check/`, outside the repository:

- `<project>.toml`, the note: where the project runs and which errors to ignore. You can edit
  it. Do not write passwords or keys in it.
- `<project>.state.json`: when each error was first seen, stored as a hash without its text.
  Delete it to start over.

All clones, worktrees and agents on this computer share them. Set `PROD_CHECK_DIR` to keep
them elsewhere.

Log lines are shown to your agent, and so to its model provider. Passwords, tokens and email
addresses are masked where the script recognizes them, which cannot catch everything.
