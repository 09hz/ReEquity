# Agent Instructions

This project uses **bd** (beads) for issue tracking. Run `bd prime` for full workflow context.

> **Architecture in one line:** Issues live in a local Dolt database
> (`.beads/dolt/`); cross-machine sync uses `bd dolt push/pull` (a
> git-compatible protocol), stored under `refs/dolt/data` on your git
> remote — separate from `refs/heads/*` where your code lives.
> `.beads/issues.jsonl` is a passive export, not the wire protocol.
>
> See [sync-concepts](https://github.com/gastownhall/beads/blob/main/docs/core-concepts/sync-concepts.md)
> for the one-screen overview and anti-patterns (don't treat JSONL as the
> source of truth; don't `bd import` during normal operation; don't
> reach for third-party Dolt hosting before trying the default).

## Quick Reference

```bash
bd ready              # Find available work
bd show <id>          # View issue details
bd update <id> --claim  # Claim work atomically
bd close <id>         # Complete work
bd dolt push          # Push beads data to remote
```

## Non-Interactive Shell Commands

**ALWAYS use non-interactive flags** with file operations to avoid hanging on confirmation prompts.

Shell commands like `cp`, `mv`, and `rm` may be aliased to include `-i` (interactive) mode on some systems, causing the agent to hang indefinitely waiting for y/n input.

**Use these forms instead:**
```bash
# Force overwrite without prompting
cp -f source dest           # NOT: cp source dest
mv -f source dest           # NOT: mv source dest
rm -f file                  # NOT: rm file

# For recursive operations
rm -rf directory            # NOT: rm -r directory
cp -rf source dest          # NOT: cp -r source dest
```

**Other commands that may prompt:**
- `scp` - use `-o BatchMode=yes` for non-interactive
- `ssh` - use `-o BatchMode=yes` to fail instead of prompting
- `apt-get` - use `-y` flag
- `brew` - use `HOMEBREW_NO_AUTO_UPDATE=1` env var

## Development Rules — Read Before Changing Code

These rules exist because of a measured problem in this repository's history,
not as style preference. **Violating them is how the current defects were
created.**

### Why these rules exist

This codebase was built by a long series of individual patches, each applied
without a test net and without a consolidation pass. The measured result:

- **204 patch notes** across `Live/docs/patches/` and `docs/patches/`
- **72 of them (35%)** are remedial — named *fix, hotfix, repair, restore,
  revert, guard, workaround, fallback*
- **8 patches fix a self-test** rather than the code the test covers
- single features required long hotfix chains: **patch 36 took 20 patches**,
  **patch 37 took 13**, **patch 34 took 10**
- `Live/app.py` carries **4** `# BEGIN vXX.X` blocks and **7** distinct
  generations of version-prefixed private names (`_v23_4_*`, `_v24_8_3_*`,
  `_v24_9_1_*`, …)
- **48 of 213 commits** touch `Live/app.py`

A third of all work in this repo has been repairing the previous work. Each
rule below closes one of the specific mechanisms that produced that.

### The rules

**1. Never append a feature block to `Live/app.py`.**
New subsystems expose `build_<name>_layout()` and
`register_<name>_callbacks(app)` from their own package, and `app.py` imports
them declaratively. Follow `services/research/newsroom_callbacks.py` and
`ui/auto_lab_ui.py`, which do this correctly — **not** the runtime-injected
Data Library and Quant Dashboard tabs, which are the anti-pattern.
*Mechanism closed: three generations of tab-injection code in one file, and the
Data Library being wired twice.*

**2. No version-prefixed identifiers in code.**
Never `_v24_8_3_build_panel` or `_v23_4_1_attach_to_tabs`. Git records when
code was added. A name that encodes a patch number guarantees the next patch
adds a parallel function instead of editing yours.

**3. No version-stamped test files.**
Never `self_test_v24_9_5.py`. A test is named for the behaviour it protects.
There are currently 9 version-stamped self-tests; several fail, and four assert
only on the *source text* of `app.py` rather than on behaviour.

**4. A patch is not done until it is integrated.**
Integrated means: wired into a live call path, covered by a test, **and the old
path deleted**. Shipping a correct module that nothing imports is not progress.
*Cautionary case in this repo:* the Research Loop's `bars_adapter.py` was
correct, shipped, and imported by nothing except its own failing self-test —
which is why the Research Loop could not run a real backtest for so long. The
whole package was later folded into Auto Lab as its Theme run mode and deleted
(bd ReEquity-3d0.7).

**5. Never fix a failing test by editing the test to match the code.**
Eight patch notes here do exactly that. If a test is genuinely wrong, say why
in the bead and change it deliberately — but assume first that the test is
right and the code is broken.

**6. Two implementations of one concept is a bug, not a migration.**
Finish the switch in the same change, or do not start it. Half-finished
migrations are why this repo has two artifact registries with incompatible id
schemes, two modules claiming to be the Quant Dashboard, and two unrelated
subsystems both called "autolab".

**7. `patches/` is a historical log, never current design.**
Both patch directories contain designs that were later reverted, superseded, or
never wired. Do not orient from them. Current design lives in `docs/` and in
the project vault.

**8. Agent-written changes run in a git worktree and pass the gate before merge.**
Never the main checkout — a `--yolo` agent has previously moved a main checkout
onto a feature branch mid-task. The gate is: the test suite, plus the boot
smoke test, plus a manual pass over any affected tab. Afterwards check
`git worktree list`, `git status` and `git reflog`.

### Verification

```bash
.venv/bin/python -m pytest                       # the suite (see bd ReEquity-37j.1)
.venv/bin/python -m py_compile Live/app.py Live/callbacks.py   # parses only — NOT a test
.venv/bin/python Live/app.py                     # then READ the startup output
```

**Always read the startup console output.** Every subsystem registers inside a
`try/except` that prints one line on failure, and the app sets
`suppress_callback_exceptions=True`. A substantially broken app therefore looks
like a working one. A line such as
`[NEWSROOM] callback registration skipped: ...` is a failure, not a notice.

`Live/services/data_catalog/self_test.py` and `data_library_self_test.py` are
safe to run. Both confine their writes to a synthetic tree in a
`TemporaryDirectory`.

This paragraph previously said not to run them because they wrote to the real
catalog at `Live/data/catalog/data_catalog.sqlite`. That was true and is no
longer (bd ReEquity-5ut.5): `self_test.py` used to finish by running
`scan_data_folder(live_root)` against the live store while asserting nothing,
and `data_library_self_test.py` re-ran the scan with `do_scan=True` whenever the
real catalog came back empty — which is exactly a fresh install. Both are fixed.

`tests/test_data_catalog_self_tests_are_safe.py` now enforces this
mechanically, because a warning in a document cannot stop anyone. It snapshots
the real database first and restores it if the hash changes, so a regression is
reported rather than left on disk. If you reintroduce a write to the live
catalog from a self-test, that test fails.

### Scope: a research tool, not a broker

ReEquity is a **local-first equity research platform**. It is a tool for
analysis, not a brokerage or execution system. Owner decision, 2026-11-27.

This is a hard constraint on new code:

- **Never add order placement.** No `place_order`, `submit_order`,
  `market_order`, `limit_order`, or `bracket_order` paths. Two mechanisms
  already enforce this and must keep passing:
  `services/safety/ai_policy.py` (`can_place_order` *denies*) and
  `services/ai/strategy_language_reference.py:45` (a regex that rejects those
  calls in AI-generated strategy code).
- **Broker connectivity is a market-data source only.** `RealTimeIB`
  (`Live/app.py`) exists to pull quotes and bars. Do not grow order methods on
  it.
- **IBKR is a required dependency, by design.** Owner decision, 2026-11-30.
  ReEquity is built to run against Interactive Brokers for market data, so a
  stock install needs a reachable TWS or IB Gateway. `Live/app.py` connecting
  to `127.0.0.1:4001` at import, and raising `RuntimeError` from
  `rt.start(...)` when nothing answers, is **intended behaviour and not a bug**
  — do not "fix" it by defaulting `MARKET_DATA_PROVIDER` to `csv`, by making
  the connection lazy, or by swallowing the error to let the app boot
  degraded. Filed and closed as by-design in bd ReEquity-37j.12.
  `MARKET_DATA_PROVIDER=csv` exists for tests and offline development, which is
  what the boot smoke test uses; it is not the shipping default.
- **Local-first refers to storage, not to market data.** A stock install runs on
  SQLite with no PostgreSQL. Artifact DB ingestion is therefore ON by default
  (`ALGOTRADER_ARTIFACT_DB_INGEST=0` opts out). Never reintroduce a
  Postgres-only gate on a feature that has a working SQLite path. This rule has
  never meant "no external dependency" — see the IBKR rule above.
- Prefer research surfaces (screening, factors, news, economic series) over
  trade-ticket UI.

Tracked as bd `ReEquity-8ez`.

### Naming

ReEquity is the product name and the default everywhere a name is defaulted.
"Quant Lab" and "AlgoTrader" are dead names being retired. But **"quantitative"
as an ordinary English adjective is correct domain vocabulary and must
survive** — a blind `quant` → `equity` replace turns "quantitative experiment"
into "equityitative experiment". What is being removed is `Quant` as a *brand*
and `quant_` as an *identifier prefix*.

<!-- BEGIN BEADS INTEGRATION v:1 profile:minimal hash:46cd31e7 -->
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
   bd dolt push
   git push
   git status
   ```
5. **Hand off** - Summarize changes, validation, issue status, and any blocked sync/commit/push step

**Critical rules:**
- Explicit user or orchestrator instructions override this Beads block.
- Do not commit or push without clear authority from the active profile or the current user request.
- If a required sync or push is blocked, stop and report the exact command and error.
<!-- END BEADS INTEGRATION -->

<!-- BEGIN BEADS CODEX SETUP: generated by bd setup codex -->
## Beads Issue Tracker

Use Beads (`bd`) for durable task tracking in repositories that include it. Use the `beads` skill at `.agents/skills/beads/SKILL.md` (project install) or `~/.agents/skills/beads/SKILL.md` (global install) for Beads workflow guidance, then use the `bd` CLI for issue operations.

### Quick Reference

```bash
bd ready                # Find available work
bd show <id>            # View issue details
bd update <id> --claim  # Claim work
bd close <id>           # Complete work
bd prime                # Refresh Beads context
```

### Rules

- Use `bd` for all task tracking; do not create markdown TODO lists.
- Run `bd prime` when Beads context is missing or stale. Codex 0.129.0+ can load Beads context automatically through native hooks; use `/hooks` to inspect or toggle them.
- Keep persistent project memory in Beads via `bd remember`; do not create ad hoc memory files.

**Architecture in one line:** issues live in a local Dolt DB; sync uses `refs/dolt/data` on your git remote; `.beads/issues.jsonl` is a passive export. See https://github.com/gastownhall/beads/blob/main/docs/core-concepts/sync-concepts.md for details and anti-patterns.
<!-- END BEADS CODEX SETUP -->
