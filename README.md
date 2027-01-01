# Agent skills for developers

Agent skills for everyday development work: reviewing and merging pull requests, deciding
what to do next and checking production. There are also two for shopping in North Macedonia.
Each skill is self-contained under `skills/<name>/` and follows the
[Agent Skills](https://agentskills.io/specification) format, so it works in any agent that
supports skills.

## Skills

| Skill | What it does | Say something like |
|---|---|---|
| [`mk-tech-shop-search`](skills/mk-tech-shop-search/) | Search, compare and price-check products across 11 Macedonian online shops: Setec, Neptun, Tehnomarket, Anhoch, Neksio, DDStore, Hivetec, Gjirafa50, ZirafaMall, Setra and the Ananas marketplace. | "Where in Macedonia is the RTX 5070 cheapest?", "Find me a laptop under 60,000 MKD" |
| [`mk-grocery`](skills/mk-grocery/) | Compare grocery prices in twelve Macedonian supermarket chains, for one product or a whole shopping list: Vero, Ramstore, KAM, Stokomak, Žito, DIM, ZUR, SPAR, Elida, Angro Marketing, Futura and Crvena Ruža. | "Where is this shopping list cheapest?", "Каде е најевтино млекото?" |
| [`council-review`](skills/council-review/) | Run a read-only multi-model review through Claude Code, Codex, Antigravity and OpenCode (optionally Cursor, Copilot and more OpenCode models), then verify findings, disagreements and scores. | "Council review PR 12", "Get second opinions on this" |
| [`land-pr`](skills/land-pr/) | Take a GitHub PR to merged: a review that fits the risk, fixes, CI, a guarded merge of the reviewed commit, and cleanup. | "Land PR 12", "Review it and merge it if it's fine" |
| [`whats-next`](skills/whats-next/) | Answer "what next?" with one checked recommendation, or say that nothing is worth doing, and remember what you turned down. | "What next?", "What's the current state here?" |
| [`prod-check`](skills/prod-check/) | Check a project's live services read-only: what is down, which log errors are new or worse, disk space, and how far production is behind `main`. | "Any issues on production?", "Anything in the logs?" |

The phrases are only examples: the agent picks a skill from what you mean. You can also call one by
name, for example `/land-pr` in Claude Code.

The repository layout and test tooling support more skills; see
[CONTRIBUTING.md](CONTRIBUTING.md).

## Install

List the skills in this repository:

```bash
npx skills add osint-forge/skills --list
```

Install one skill:

```bash
npx skills add osint-forge/skills --skill mk-tech-shop-search
```

Install everything:

```bash
npx skills add osint-forge/skills --all
```

Or copy or symlink `skills/<name>/` into your agent's skills folder, for example
`~/.claude/skills/<name>`.

Each skill lists its own requirements, network hosts and files in its README.

## Repository layout

```text
skills/<name>/SKILL.md          agent-facing instructions and triggers
skills/<name>/README.md         human-facing install, requirements and notes
skills/<name>/references/       per-topic details loaded on demand
skills/<name>/scripts/          optional tools the skill runs
skills/<name>/assets/           optional templates and fixtures
tests/test_skill_meta.py        repo-wide checks for every skill
tests/run_all.py                discovers and runs every suite
tests/<name>/                   offline tests owned by one skill
tests/README.md                 test layout and how to run one skill
```

## Development

Run the whole offline suite:

```bash
uv run tests/run_all.py
```

List or filter suites:

```bash
uv run tests/run_all.py --list
uv run tests/run_all.py --filter mk-tech-shop-search
```

Lint the repository:

```bash
uvx ruff@latest check .
npx --yes markdownlint-cli2@latest "**/*.md"
npx --yes html-validate@latest "**/*.html"
docker run --rm -v "$PWD:/repo" -w /repo rhysd/actionlint:latest
```

CI runs the suite on Ubuntu, Windows and macOS with Python 3.13, and on Ubuntu with 3.12,
plus Ruff, markdownlint, html-validate and actionlint. No test needs network access;
live shop checks are manual.

See [CONTRIBUTING.md](CONTRIBUTING.md) before adding a skill.

## License

MIT, see [LICENSE](LICENSE).
