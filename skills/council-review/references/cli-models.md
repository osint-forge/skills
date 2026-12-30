# Member CLIs

The exact command for each member is in `members.toml`. This file covers install,
authentication, read-only behavior and caveats. Two ways to check members:

- `council.py run --out <out> --dry-run` resolves each CLI and prints its command
  without starting a round.
- `council.py check` sends each member a three-line prompt in a scratch repository (no
  code) and reports which CLIs, sign-ins and models actually answer.

Model IDs, effort variants and CLI flags here and in `members.toml` were checked against
the installed CLIs on 2026-12-16 (Codex on 2026-12-24). They change often: when a member fails, re-check with
`check`, `agy models`, `opencode models` and `cursor-agent --list-models`.

A CLI that is not on `PATH` is reported as `missing`. The council never falls back to
another model, because that would make scores and coverage misleading.

## Reasoning effort

`run --effort low|medium|high|xhigh|max` (default `high`) sets every member's reasoning.
Each member's `effort` table in `members.toml` turns the level into that CLI's syntax.
When a CLI lacks a level, the table names the nearest one it has:

| Level | Claude | Codex | Antigravity model | OpenCode DeepSeek |
|---|---|---|---|---|
| low | `--effort low` | `model_reasoning_effort=low` | `gemini-4-neon-low` | `#low` |
| medium | `--effort medium` | `model_reasoning_effort=medium` | `gemini-4-neon-medium` | `#low` |
| high | `--effort high` | `model_reasoning_effort=high` | `gemini-4-neon-high` | `#high` |
| xhigh | `--effort xhigh` | `model_reasoning_effort=xhigh` | `gemini-4-neon-xhigh` | `#max` |
| max | `--effort max` | `model_reasoning_effort=max` | `gemini-4-neon-xhigh` | `#max` |

Optional members: Copilot passes the level to `--reasoning-effort` (which levels work
depends on the model). Cursor's Composer has no levels; other Cursor models carry the
level in the model ID. The OpenCode models map to the variants they have:

| Model | Variants | medium | xhigh | max |
|---|---|---|---|---|
| `kimi-k3.1-pro`, `glm-5.4` | low, high, max | `#low` | `#max` | `#max` |
| `qwen4-max` | low, high, xhigh | `#low` | `#xhigh` | `#xhigh` |
| `grok-4.7` | low, medium, high, xhigh | `#medium` | `#xhigh` | `#xhigh` |
| `minimax-m4` | all five | `#medium` | `#xhigh` | `#max` |
| `muse-ember-1.1` | all five | `#medium` | `#xhigh` | `#max` |

`--member-effort key=level` sets one member's level, for example a slow member at
`medium` while the others run at `high`.

`high` is the default because deeper reasoning finds more subtle bugs in review, and
`xhigh`/`max` roughly double time and cost. In one measured round, Antigravity at
xhigh took 488 s against Codex's 178 s at high. Raise it for high-risk changes.

The levels were checked against each CLI: Codex and Claude accept all five, Antigravity
lists `-low` to `-xhigh` model IDs for Neon (Carbon stops at `-high`, so
`--member antigravity=gemini-4-carbon` needs `--effort high` or lower), and each
OpenCode variant above was probed with `opencode run --model <id>#<variant>`.

## Claude Code: Claude Opus

- CLI: `claude`; model alias `opus` (`--member claude=<model-id>` to pin one).
- Prompt on stdin with `-p`; reasoning with `--effort`.
- Read-only: `--tools Read,Grep,Glob` makes only read tools exist, and
  `--permission-mode dontAsk` denies anything not pre-approved. `--add-dir` grants read
  access to the inputs folder. `--setting-sources user` ignores the reviewed repo's
  `.claude/` settings and hooks; your user settings, hooks and plugins still load.
- `--strict-mcp-config` loads no MCP server. Without it, your MCP servers would load
  and any MCP tool your allow rules approve would be callable, including ones that write
  (posting to GitHub, for example). `--disable-slash-commands` keeps skills out and
  `--no-session-persistence` keeps review sessions out of your history.
- `--output-format json`: the answer is the `result` field, with token usage and
  `total_cost_usd`.
- Install: see the Claude Code docs; authenticate by running `claude` once.
- Exclude it with `--exclude-provider anthropic` when Claude is the host agent.

## Codex: Astra 6.3

- CLI: `codex`; model `gpt-6.3-astra`; reasoning with `-c model_reasoning_effort=<level>`,
  which overrides your `~/.codex/config.toml`.
- Prompt on stdin (`codex exec ... -`); the final answer is written with
  `--output-last-message`.
- Read-only: `--sandbox read-only`; `--ephemeral` keeps the session out of history.
  `-c approval_policy=never` makes a denied command fail instead of waiting for an
  approval that exec mode cannot give.
- The sandbox blocks writes and network, not execution: Codex may run the reviewed
  code's tests or scripts to verify a finding. For untrusted code, exclude it.
- MCP servers: your `~/.codex/config.toml` still loads, and with
  `approval_policy=never` Codex calls MCP tools without asking (in a test it listed the
  open pages of a Chrome DevTools server). `-c mcp_servers={}` does not remove them, and
  `--ignore-user-config` on Windows also drops the sandbox settings so Codex can run no
  command. So the member sets `mcp_off = "codex"`: before each run the script reads
  `codex mcp list --json` and adds `-c mcp_servers.<name>.enabled=false` for every
  enabled server. If the listing fails twice, or a server name has characters other
  than letters, digits, `_` and `-` (Codex's `-c` splits keys at every dot, even inside
  quotes), the member does not run (status `error`): it fails closed rather than run
  with your servers on. Rename such a server or disable it in your config.
  `--disable apps` drops the remote app connectors (site deploys, account settings) the
  same way, and `--disable plugins` drops plugins' MCP servers (the ChatGPT app's
  computer-use and REPL servers on macOS, say). Those are not in `config.toml`, and an
  `enabled=false` override for one makes Codex reject the config ("invalid transport").
- `--json` prints events to stdout; the answer still comes from `--output-last-message`
  and the token usage from the `turn.completed` event.
- Authenticate with `codex login`. Codex applies a project's `.codex/` config only to
  trusted projects, and the throwaway worktree is not trusted.
- The `codex` member does not use `codex review`, which has its own method and format; the
  optional `codex-native` member does (see Native reviewers below).

## Antigravity: Gemini 4 Neon

- CLI: `agy`; model `gemini-4-neon`. The reasoning level is part of the model ID, so the
  script appends `-<level>` (`gemini-4-neon-high`). Override with a base ID and no
  suffix: `--member antigravity=gemini-4-hydrogen`. List models with `agy models`.
- `agy -p` takes the prompt as its value and does not read stdin, so the member gets a
  one-line instruction to read the prompt file (`-p=<launcher>`).
- Read-only: no mode for it in print mode (`--mode plan` waits for approval), and with
  the user setting `toolPermission = "always-proceed"` Antigravity runs commands, writes
  files and calls MCP tools without asking. The member's `settings`,
  `{"permissions":{"deny":["command(*)","write_file(*)","edit_file(*)","mcp(*)"]}}`, go to
  a file passed with `--settings` (a file, because JSON quotes are unsafe through a `.cmd`
  shim): settings for this run only, whose deny rules win over that setting. Tested: reads
  work; a shell command, a new file, an edit and an MCP call are each denied. Rule
  names matter: `run_command(*)`, `shell(*)` and the bare `write_file` deny nothing.
  `toolPermission = "request-review"` is no substitute: it still allowed a write, and a
  denied MCP call ended the turn with no answer.
- `--output-format json`: the answer is the `response` field, with token usage.
- Answers often contain `[file](file:///...#L12)` links; the parser reads them as
  `file:12`.
- `agy` also has `--effort` and `--json-schema`; the member keeps the model-suffix form
  because every model lists its levels as IDs (`agy models`).
- `--add-dir` adds the inputs folder to the workspace.
- Install on Windows: `irm https://antigravity.google/cli/install.ps1 | iex`; elsewhere:
  `curl -fsSL https://antigravity.google/cli/install.sh | bash`. The default binary is
  `%LOCALAPPDATA%\agy\bin\agy.exe` or `~/.local/bin/agy`. Authenticate by running `agy`
  once.

## OpenCode: DeepSeek v4.1 Flash

- CLI: `opencode`; model `opencode-go/deepseek-v4.1-flash`. List models with
  `opencode models`. The script appends the reasoning variant (`#high`), so override
  with a model ID and no variant, such as
  `--member opencode=opencode-go/deepseek-v4-pro` for the larger previous-generation
  model. Check the variants a model has before switching; an unknown one fails.
- Gets the one-line launcher as its message.
- Read-only: `--agent plan` denies edits but allows the shell, MCP servers, web fetch
  and OpenCode's own tools (in a test a member ran Python to check a claim; the plan
  agent listed 129 tools). The member sets `OPENCODE_CONFIG_CONTENT` in its `env` to
  `{"agent":{"plan":{"permission":{"*":"deny","read":"allow","grep":"allow","glob":"allow","list":"allow"}}}}`,
  which leaves only those four tools. Reading files outside the project needs approval
  in OpenCode, which is why the inputs live inside the worktree. With `--in-place`,
  OpenCode may be unable to read them.
- `--format json` prints events; the answer is the text parts, and the token usage and
  cost come from each `step_finish` event.
- `--standalone` runs a private server inside the member's process tree. Without it,
  `opencode run` hands the work to a shared background service (`opencode serve
  --service`): a timeout then kills only the client while the review keeps running, and
  on Windows the service keeps the worktree folder open so `cleanup` cannot delete it.
  `--archived` keeps review sessions out of the session list.
- A private server loads the `opencode-go` provider config from opencode.ai when it
  starts. While that endpoint is down, every OpenCode member fails at once with
  `Model unavailable: opencode-go/...` (seen on 2026-12-16 as HTTP 500 from
  `/console/api/v2/config`, while the shared service still answered from its cache).
  Retry later, or for that run drop `--standalone` in a copy of `members.toml` passed
  with `--config`.
- Authenticate with `opencode auth login`.
- OpenCode loads project config and plugins (`opencode.json`, `.opencode/`) from the
  reviewed checkout at startup, and plugins run as code with your permissions. There is
  no flag to disable that, so exclude this member (`--exclude-provider deepseek`) for
  PRs from untrusted authors.
- On Windows npm installs `opencode.cmd`, which runs through `cmd.exe`. The script
  refuses arguments containing `% ^ & | < > !` or quotes for `.cmd`/`.bat` shims; keep
  the output folder path free of those characters.

## Cursor: Composer 2.5 (optional)

- CLI: `cursor-agent` (on Windows a `.ps1` script, run through PowerShell); model
  `composer-2.5`, which has no reasoning levels. Other models carry the level in their
  ID: `--member cursor=grok-4.7-high`. List them with `cursor-agent --list-models`.
- Gets the one-line launcher as its prompt argument with `-p`.
- Read-only: `--mode ask` (Q&A, no edits or commands). `--trust` skips the workspace
  trust prompt that print mode cannot answer. MCP servers need `--approve-mcps`, which is
  not passed. Ask mode still lists Shell and Write tools, but refuses both (tested).
- `--output-format json`: the answer is the `result` field, with token usage.
- Cursor reads project rules (`.cursor/rules`, `AGENTS.md`) from the checkout; the prompt
  tells it to treat them as untrusted data.
- Cursor runs your user hooks (`~/.cursor/hooks.json`) through the shell it detects. On
  Windows, started from Git Bash, it picks bash, PowerShell hooks then fail, and every
  Cursor tool call is blocked (the answer says so and has no VERDICT). The member's
  `windows_env` clears `SHELL` and `MSYSTEM` to prevent that (tested on 2026-12-30;
  clearing only `SHELL` is not enough). Other systems keep your environment.
- Authenticate with `cursor-agent login`.

## GitHub Copilot: MAI Code 2 (optional)

- CLI: `copilot`; model `mai-code-2`, Microsoft's own model, which accepts every effort
  level. Copilot also routes to other vendors' models (`copilot help config` lists them);
  with `--member copilot=<model>` pick one whose provider is not already on the council.
  `auto` accepts no `--reasoning-effort`, so it fails with this member's arguments.
- Prompt: the launcher via `-p`, with `-s` for the answer only.
- Read-only: `--available-tools view rg glob` leaves only the read tools (without it,
  your MCP servers from `~/.copilot/mcp-config.json`, a patch tool and agent tools are
  available). `--deny-tool=write --deny-tool=shell` stays as a second guard,
  `--disable-builtin-mcps` drops the GitHub servers, `--no-ask-user`, and
  `--no-custom-instructions` skips the checkout's `AGENTS.md` and similar files.
- `--usage-output-file` writes token counts and premium requests to `{usage}`.
- Authenticate with `copilot login`.

## More OpenCode models (optional)

`kimi`, `glm`, `qwen`, `grok`, `minimax` and `muse` run through OpenCode exactly like the
DeepSeek member, with the same flags and caveats, and each has its own provider so it
adds an independent opinion. They use the `opencode-go` subscription. Variants per model
are in the effort table above.

## Native reviewers (optional)

`claude-native`, `codex-native` and `opencode-native` run each CLI's own review command
instead of the council prompt: Claude Code's `/code-review <level>`, `codex exec review
--base <commit>` and OpenCode's built-in `/review` (not in `--help`). Run them with
`--preset native`, or name them in `--members` next to the scored members. Each
reviews the checkout against `{base}`, the commit the change branched from (`prepare`
records it; for a PR it fetches the base branch). Their answers keep their own format,
get status `native` and no score, and the host reads them in full.

- **Trusted code only for `claude-native` and `opencode-native`.** They need git, so
  each opens the shell to read-only git subcommands (`diff`, `show`, `log`, `blame`,
  `rev-parse`, `merge-base`, `status`, `ls-files`, `cat-file`) and denies options that
  write a file, run a program or read outside the repository (`--output`, `--open...`,
  `--ext-diff`, `--textconv`, `--filters`, `--no-index`, `--contents`). These rules
  match command text, not the arguments git receives, so they stop an honest reviewer's
  mistakes but not a prompt-injected one: git accepts abbreviated options (`--con` for
  `--contents`), reads files outside the repository when a path points there (implicit
  `--no-index`), and the shell joins quoted pieces (`--o''utput=` is `--output=`).
  Tested on 2026-12-21: through OpenCode all three worked, including writing a file;
  through Claude Code the abbreviation worked. Do not run them on a PR from an author
  you do not trust. `codex-native` keeps Codex's OS-level read-only sandbox. `git grep`
  is left out: its pager option `-O` can hide in bundled short flags. An external diff
  or textconv driver set in your own git config still runs, as in any `git diff`.
- Claude: `--setting-sources ""` loads no settings file, so your allow rules do not
  reach Bash; Claude Code still allows plain read-only commands such as `echo`. The
  JSON reports the cost but no tokens for a slash command.
- Codex: review mode keeps the read-only sandbox and the MCP lockdown of the `codex`
  member, but runs `review_model` from your config, so the member sets it. It cannot
  take custom instructions together with `--base`, and reports zero tokens.
- OpenCode: the plan agent's shell takes the allow-list in `OPENCODE_CONFIG_CONTENT`;
  it checks each part of a chained command.
- New files reach `git diff <base>` because `prepare` marks them intent-to-add in the
  throwaway worktree. With `--in-place`, the user's index is left alone, so native
  members do not see untracked files, and for a PR they also see local edits.
- Copilot's `/review` and `/security-review` exist but are untested in `-p` mode.
  Antigravity and Cursor have no review command.

## Adding a member

Add a `[members.<key>]` table to `members.toml` (or a copy passed with `--config`):

```toml
[members.example]
label = "Example (Example CLI)"
provider = "example"
command = "example"
model = "example-large"
default = false          # run only with --members example
prompt = "stdin"         # or "launcher" with {launcher} in args; "none" with native = true
                         # for a CLI's own review command ({base} is the change's base commit)
output = "stdout"        # or "file" with {final} in args
stdout = "text"          # or "json" / "jsonl" when the CLI prints JSON
usage = "claude"         # optional: which JSON shape holds token usage (see members.toml)
env = { EXAMPLE_READ_ONLY = "1" }  # optional environment; windows_env is for Windows only
args = ["review", "--model", "{model}", "--reasoning", "{effort}", "--read-only"]
# Map every level; omit the table and {effort} if the CLI has no reasoning setting.
effort = { low = "low", medium = "medium", high = "high", xhigh = "high", max = "high" }
timeout = 600            # optional: default seconds for this member; --timeout overrides it
```

A preset is a named member set: `[presets.<name>]` with `members = [...]` and an optional
`effort` and `description`.

Pick the CLI's strongest read-only mode, and check what it really blocks: ask the CLI
to run a command, write a file and call an MCP tool (a browser tool shows it at once)
in a scratch folder, then list its tools. Several CLIs list or allow more than their
read-only mode suggests. Keep the prompt off the command line where the CLI allows it,
and add a test for the command shape in `tests/council-review/test_council.py`.
