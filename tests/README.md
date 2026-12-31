# Tests

Tests are development-only and are not installed with a skill. They live outside
`skills/` so `npx skills add` copies only the runtime files for a skill.

- Per-skill tests go in `tests/<skill>/`, named after the skill directory.
- Repository-wide checks live in `tests/test_skill_meta.py`.
- Test files are named `test_*.py`; `tests/run_all.py` discovers them.
- Do not add a `SKILL.md` under `tests/`; `npx skills` discovers skills by that file.

Run everything:

```bash
uv run tests/run_all.py
```

Run one skill:

```bash
uv run tests/run_all.py --filter mk-tech-shop-search
```

The CI test workflow runs the same command on Ubuntu, Windows and macOS. Linting is a
separate workflow. To check that the repository still exposes its skills to the CLI:

```bash
npx --yes skills@latest add . --list --yes
```

That should list each skill and must not list anything under `tests/`.

## Live checks

`tests/mk-tech-shop-search/live_smoke.py` searches every real shop once and fails when
a shop stops answering, its records lose their title, URL, price, brand or EAN (where the
shop lists them), or a client falls back to a poorer source. It is not a
`test_*.py` file, so the offline runner skips it; the `Live smoke` workflow runs it
weekly and on demand:

```bash
uv run tests/mk-tech-shop-search/live_smoke.py
```

Some shops block GitHub's runners, so the workflow passes them as `--unreachable`:
their results are printed as `skip` and do not fail the job. A local run checks every
shop.

`tests/test_skill_meta.py` also prints a `warn` line, without failing, for facts in a
skill dated "as of" more than 90 days ago. Re-check them and update the date.
