# council-review

A read-only, multi-model review of a pull request or local change. Independent agent
CLIs from different model providers review the same change in a throwaway worktree;
your agent verifies their findings and reports agreement, disagreement and scores.
It works from any agent harness that can run a shell command.

## Members

Default members:

| Key | Member | CLI | Default model | Provider |
|---|---|---|---|---|
| `claude` | Claude Opus | `claude` | `opus` | anthropic |
| `codex` | Astra 6.3 | `codex` | `gpt-6.3-astra` | openai |
| `antigravity` | Gemini 4 Neon | `agy` | `gemini-4-neon` (+ `-<effort>`) | google |
| `opencode` | DeepSeek v4.1 Flash | `opencode` | `opencode-go/deepseek-v4.1-flash` | deepseek |

Optional members, run with `--members <key>` or a preset:

| Key | Member | CLI | Default model | Provider |
|---|---|---|---|---|
| `cursor` | Composer 2.5 | `cursor-agent` | `composer-2.5` | cursor |
| `copilot` | MAI Code 2 | `copilot` | `mai-code-2` | microsoft |
| `kimi` | Kimi K3.1 Pro | `opencode` | `opencode-go/kimi-k3.1-pro` | moonshot |
| `glm` | GLM 5.4 | `opencode` | `opencode-go/glm-5.4` | zhipu |
| `qwen` | Qwen4 Max | `opencode` | `opencode-go/qwen4-max` | alibaba |
| `grok` | Grok 4.7 | `opencode` | `opencode-go/grok-4.7` | xai |
| `minimax` | MiniMax M4 | `opencode` | `opencode-go/minimax-m4` | minimax |
| `muse` | Muse Ember 1.1 | `opencode` | `opencode-go/muse-ember-1.1` | meta |

Native reviewers, each CLI's own review command instead of the council prompt. They
report in their own format with no score, and the agent reads them in full.
`claude-native` and `opencode-native` get a shell limited to git by text rules that a
prompt-injected reviewer can get around, so run them on trusted code only:

| Key | Runs | CLI | Default model | Provider |
|---|---|---|---|---|
| `claude-native` | `/code-review` | `claude` | `opus` | anthropic |
| `codex-native` | `codex exec review` | `codex` | `gpt-6.3-astra` | openai |
| `opencode-native` | `/review` | `opencode` | `opencode-go/deepseek-v4.1-flash` | deepseek |

Presets: `quick` (Codex and Claude at medium), `deep` (the default members at xhigh),
`wide` (one member from every provider at high) and `native` (the three native
reviewers at high).

Every member runs at the same reasoning effort, `high` by default (`--effort`), unless
`--member-effort key=level` overrides one. The agent excludes its own provider, so a
Claude Code host runs the other three defaults. Members and presets are defined in
[`references/members.toml`](references/members.toml); add one there or pass
`--config <file>`. A missing CLI or model is reported, never substituted.

## Install

```bash
npx skills add osint-forge/skills --skill council-review
```

Or copy or symlink this directory into your agent's skills folder.

## Requirements

- Python 3.13+ and git. `gh` for `--pr`.
- At least one member CLI, signed in. Install and auth notes are in
  [`references/cli-models.md`](references/cli-models.md).
- The context, brief and patch are sent to each member's provider. Do not review
  changes containing secrets or data you cannot share with them.

## Network and files

The script itself only talks to GitHub: `gh` calls the GitHub API for `--pr`, and
`git fetch <remote> pull/<n>/head` downloads the PR head when it is missing locally.
Every other connection is made by the member CLIs to their own providers: Anthropic
(Claude Code), OpenAI (Codex), Google (Antigravity), the OpenCode provider for the
configured model (`opencode-go`), and for optional members Cursor and GitHub Copilot.
Each CLI uses its own sign-in. `check` sends only a three-line test prompt.

Files written:

- the output folder, under the system temp folder by default;
- a detached `git worktree` in the output folder, registered in the repository's
  `.git/worktrees/` until `cleanup` removes it;
- PR objects fetched into the repository's object store.

Nothing is written to your checkout unless you use `prepare --in-place`.

## Use

The script needs only the standard library. Without uv, replace `uv run` with
`python3` (on Windows `python` or `py -3`).

```bash
# 1. Scope the change: a PR, or the local branch plus uncommitted work.
uv run scripts/council.py prepare --pr 123
uv run scripts/council.py prepare --base origin/main

# 2. Fill <out>/brief.md, then run a round.
uv run scripts/council.py run --out <out> --exclude-provider anthropic

# 3. After fixes, prepare again with the same --out and run the next round.
# 4. Remove the worktree (and with --all, the output folder).
uv run scripts/council.py cleanup --out <out>

# Any time: confirm each member's CLI, sign-in and model work (no code is sent).
uv run scripts/council.py check --exclude-provider anthropic
```

`prepare` flags:

```text
--pr 123                      a GitHub PR (needs gh); fetches pull/123/head if missing
--base origin/main            local mode base (default HEAD: uncommitted work only)
--repo <path>                 repository (default: current directory)
--out <folder>                output folder (never the repository itself)
--remote origin               remote to fetch the PR head from
--in-place                    review the checkout itself instead of a worktree
--allow-secret-files          with --base: include changed files named like credentials
                              (.env, *.pem, id_rsa); prepare refuses them otherwise
```

`run` and `check` flags:

```text
--members claude,codex        subset of members (default: every default member)
--preset quick                named member set and effort from the members file
--member codex=gpt-6.3-astra  override a member's model (repeatable)
--member-effort codex=xhigh   override one member's effort (repeatable)
--effort high                 low, medium, high, xhigh or max for every member
--exclude-provider anthropic  skip a provider or member key (repeatable); a native member
                              named in --members is kept
--config members.toml         alternative members file
--timeout 900                 seconds per member, over a member's own timeout (default: the member's, else 900; check 180)
--max-parallel 2              run at most this many members at once
```

`run` only:

```text
--target 9                    report whether every member scored at least 9/10
--focus security,concurrency  ask for extra attention to these areas
--blind                       hide the brief, PR description and ledger
--no-ledger                   do not show earlier rounds' decisions to reviewers
--round N                     re-run a specific round
--retry-failed                rerun the latest round's failed members (timeout, error, no verdict),
                              except one whose quota has not reset yet
--skip-approved               leave out members that approved last round with no open finding
--allow-incomplete-brief      run with TODO(agent) markers left in the brief
--dry-run                     print each member's command; no round, no scores
```

Exit codes: 0 at least one usable review (`check`: every member answered), 1 usage
error, 2 no usable review (`check`: a member failed), 3 a member changed the reviewed
checkout.

## Output

`<out>` defaults to `<temp>/council-review/<repo>-<path-hash>-<pr-N|local-branch>`:

- `session.json`, `context.md`, `diff.patch`, `brief.md`, `ledger.md`;
- `checkout/`: the throwaway worktree, with the inputs copied to a fresh
  `checkout/.council-inputs-<random>/` folder;
- `round-N/`: per member `prompt-<key>.md`, `<key>.md` (answer), `<key>.stdout`,
  `<key>.stderr`, plus `results.json` with status, verdict, score, parsed findings and
  token usage, and `findings.md` with the findings grouped by location and member count
  (and by file, when one file's findings span several rows);
- `scores.md`: the score table across rounds, tokens and cost per member, and whether
  the target was met;
- `council-report.md`: written by the agent.

## Read-only behavior

Each member runs with its CLI's read-only settings, and none can reach your MCP servers
(a browser, say), because a reviewed change could ask a member to use them:

| Member | Restrictions |
|---|---|
| Claude | read-only tools only, no MCP servers |
| Codex | `--sandbox read-only`; the script switches off each MCP server in your Codex config, and `--disable apps` and `--disable plugins` drop app connectors and plugins' servers |
| Antigravity | deny rules for commands, file writes and edits, and MCP tools, which win over a `toolPermission = "always-proceed"` user setting |
| OpenCode members | plan agent, with every tool denied except read, grep, glob and list |
| Cursor | `--mode ask` (no writes or shell); MCP servers stay off |
| Copilot | only the view, rg and glob tools |

Every member reviews a throwaway
worktree, not your checkout. The script hashes HEAD plus every dirty and untracked file
before and after the round and reports any change; it does not see writes to ignored
files. `run` refuses to start when the checkout changed since `prepare`, and starts no new round
when the PR got new commits. On timeout,
the whole process tree is killed.

Codex's sandbox stops writes and network, not execution: it can run the reviewed code's
tests or scripts. Read-only settings also limit what a model
does, not what the CLI loads. A CLI may load
project configuration or plugins from the reviewed checkout before the model runs; the
Claude member skips project settings with `--setting-sources user`, and the others are
described in [`references/cli-models.md`](references/cli-models.md). Review PRs from
untrusted authors only with members you have checked, or on an isolated machine.

## Tests

```bash
uv run tests/run_all.py --filter council-review
```

The tests use fake member CLIs and temporary git repositories; they do not call any
model provider.
