# Project Instructions for AI Agents

This file provides instructions and context for AI coding agents working on this project.

<!-- BEGIN BEADS INTEGRATION v:1 profile:minimal hash:1105d646 -->
## Beads Issue Tracker

This project uses **bd (beads)** for issue tracking. Run `bd prime` to see full workflow context and commands.

### Quick Reference

```bash
bd ready              # Find available work
bd show <id>          # View issue details
bd update <id> --claim  # Claim work
bd close <id>         # Complete work
```

### Rules

- Use `bd` for ALL task tracking — do NOT use TodoWrite, TaskCreate, or markdown TODO lists
- Run `bd prime` for detailed command reference and session close protocol
- Use `bd remember` for persistent knowledge — do NOT use MEMORY.md files

**Architecture in one line:** issues live in a local Dolt DB; sync uses `refs/dolt/data` on your git remote; `.beads/issues.jsonl` is a passive export. See https://github.com/gastownhall/beads/blob/main/docs/core-concepts/sync-concepts.md for details and anti-patterns.

## Agent Context Profiles

The managed Beads block is task-tracking guidance, not permission to override repository, user, or orchestrator instructions.

- **Conservative (default)**: Use `bd` for task tracking. Do not run git commits, git pushes, or Dolt remote sync unless explicitly asked. At handoff, report changed files, validation, and suggested next commands.
- **Minimal**: Keep tool instruction files as pointers to `bd prime`; use the same conservative git policy unless active instructions say otherwise.
- **Team-maintainer**: Only when the repository explicitly opts in, agents may close beads, run quality gates, commit, and push as part of session close. A current "do not commit" or "do not push" instruction still wins.

## Session Completion

This protocol applies when ending a Beads implementation workflow. It is subordinate to explicit user, repository, and orchestrator instructions.

1. **File issues for remaining work** - Create beads for anything that needs follow-up
2. **Run quality gates** (if code changed) - Tests, linters, builds
3. **Update issue status** - Close finished work, update in-progress items
4. **Handle git/sync by active profile**:
   ```bash
   # Conservative/minimal/default: report status and proposed commands; wait for approval.
   git status

   # Team-maintainer opt-in only, unless current instructions forbid it:
   git pull --rebase
   git push
   git status
   ```
5. **Hand off** - Summarize changes, validation, issue status, and any blocked sync/commit/push step

**Critical rules:**
- Explicit user or orchestrator instructions override this Beads block.
- Do not commit or push without clear authority from the active profile or the current user request.
- If a required sync or push is blocked, stop and report the exact command and error.
<!-- END BEADS INTEGRATION -->


## Development Rules

**Read the "Development Rules" section of [AGENTS.md](AGENTS.md) before changing
code.** It is the single source of truth and is not duplicated here. In short:
never append a feature block to `Live/app.py`; no version-prefixed identifiers
or version-stamped test files; a patch is not done until the old path is
deleted; never fix a failing test by editing the test; two implementations of
one concept is a bug. Those rules exist because 35% of this repo's 204 patch
notes are remedial — they encode specific mistakes already made here.

**Scope (also in AGENTS.md):** ReEquity is an equity *research* tool, not a
broker. Never add order-placement code; broker links are market-data sources
only. A stock install must run on SQLite with no PostgreSQL — "local-first"
constrains **storage**, not market data. IBKR is a required dependency by owner
decision (2026-11-30), so the app needing a reachable TWS/IB Gateway at boot is
intended, not a bug to fix; see bd ReEquity-37j.12.

## Build & Test

```bash
.venv/bin/python -m pip install -r Live/docs/requirements.txt   # app deps
.venv/bin/python -m pip install -r requirements-dev.txt         # test deps

.venv/bin/python -m pytest                                      # THE suite
.venv/bin/python -m pytest -m smoke                             # boot smoke only
.venv/bin/python -m py_compile Live/app.py Live/callbacks.py     # parses only, NOT a test

.venv/bin/python Live/app.py                                    # run; serves 127.0.0.1:8050
```

**Always read the startup console output.** Every subsystem registers inside a
`try/except` that prints one line on failure, and the app sets
`suppress_callback_exceptions=True`, so a substantially broken app looks like a
working one. `[X] callback registration skipped: ...` is a failure.

`Live/services/data_catalog/self_test.py` and `data_library_self_test.py` are
safe to run; both now confine their writes to a `TemporaryDirectory`. They did
write to the real catalog until bd ReEquity-5ut.5 fixed them, and
`tests/test_data_catalog_self_tests_are_safe.py` enforces it mechanically now.
See AGENTS.md for the detail.

## Architecture Overview

One Python process. Dash (Flask + React) serves a single-window workspace of
seven tabs on `127.0.0.1:8050`. Long work (replay range loads, Auto Lab runs)
executes on background threads in the same process, with job managers exposing
progress that callbacks poll via `dcc.Interval`.

```
Live/
├── app.py          layout + callback registration + (legacy) runtime tab injection
├── callbacks.py    4193 lines: dashboard, watch, replay, strategy, paper
├── config.py       defaults (APP_TITLE, symbol, timeframe, UI interval)
├── core/           engines — NO Dash imports, but NOT side-effect free (see below)
├── services/       orchestration, I/O, persistence, adapters
├── ui/             Dash layout builders (build_*_tab / build_*_layout)
├── renderers/      Plotly figure construction
└── assets/         style.workstation.css (587 lines, hand-written, no build step)
```

Intended dependency direction is `ui → services → core`. It holds in `core/`
(no Dash dependency) and is violated in `app.py`, which contains inline
component construction and callback bodies for the Quant Dashboard.

Persistence is two stores: filesystem artifacts under `Live/data/` (gitignored)
and a relational database (SQLite default at
`Live/data/catalog/data_catalog.sqlite`; PostgreSQL optional via
`ALGOTRADER_DB_*`).

Full detail for agents: the project vault, an out-of-repo note store that the
agents working on this repository maintain (start at its `README.md`, then
`02-architecture.md`, `40-roadmap.md` and `41-rework-method.md`). It is not part
of this repository; a reader without it should treat `docs/` as the reference.

## Conventions & Patterns

- **Application wiring.** A subsystem owns a package exposing
  `build_<name>_layout()` and `register_<name>_callbacks(app)`. `app.py` imports
  and calls them. Newsroom and Auto Lab are the models to copy.
- **Defensive registration is deliberate.** The `try/except` around each
  registration is why the app always boots — keep it. Fix *visibility*, not the
  pattern.
- **Nonce stores for idempotent events.** Dash has no idempotent event model,
  so `watch-load-request` and `strategy-script-store` carry a `nonce` the
  consumer compares to ignore repeats. Preserve this in any refactor.
- **Separate render from metrics.** Chart redraw is decoupled from
  frequently-changing metrics via dedicated trigger stores
  (`replay-render-trigger`, `watch-ui-refresh-trigger`). This was a real
  performance fix.
- **Chart state survives re-render.** `{mode, range_key, x_range, y_range}` is
  held in a store so pan/zoom is not lost.
- **Provider abstraction.** Market data goes through
  `services/market_data/base.py`; `ibkr_provider` and `csv_provider` implement
  it. The CSV path is what makes the app runnable with no broker connection —
  do not bypass the factory.
- **`Live/core/` has hidden persistence.** `StrategyEngine.py:1496` and
  `BackTestEngine.py:449` carry appended "v24.6 direct producer wiring" blocks
  that monkey-patch the module at import time, so **every** `run()` call writes
  a JSON artifact under `Live/data/managed_artifacts/` and inserts
  `experiment_runs` + `strategy_runs` rows. One unguarded 25-test run produced
  102 of each. Disable with `ALGOTRADER_ENABLE_QUANT_WIRING=0` and
  `ALGOTRADER_ENABLE_DIRECT_PRODUCER_WIRING=0` (both set in
  `tests/conftest.py`). Tracked as `bd ReEquity-0ih.9` — do not call an engine
  from a script or test without the guards.
- **Typing.** `from __future__ import annotations` at module top; modern hints
  (`str | None`, `list[dict[str, Any]]`).
- **Simulation-only is a product guarantee, not a default.** `RiskGuard` is
  constructed with `live_trading_enabled=False`, and `safety/ai_policy.py` plus
  `research_loop/sim_guard.py` enforce the boundary. Never add a live-order
  path, even behind a flag.
- **Naming.** ReEquity is the product name and the default everywhere. "Quant
  Lab" and "AlgoTrader" are being retired — but *"quantitative"* as an English
  adjective is correct domain vocabulary and must survive. Never blanket-replace
  `quant` → `equity`.
