# Auto Lab Theme run

Research/simulation only. No broker calls, no live orders.

The Theme run is an AI Auto Lab run mode. It replaced the separate Research
Loop (`services/research_loop`) under bd ReEquity-3d0.7, owner decision
2026-12-27 option (b), "fold". The Research Loop had been running the same job
beside Auto Lab, using its own engine adapter, bars loader and proxy scorer.

## What it does

Input: a theme, the symbols in the Auto Lab "Symbols" field, a candidate count
and the Auto Lab capital assumptions. The button is **Run Theme** on the AI
Auto Lab tab.

1. **Candidates** (`theme_candidates.py`). Candidates are drawn from five
   families in turn: momentum breakout, trend pullback, volatility
   compression, guarded mean reversion and relative strength rotation. Each
   variant's parameters are deterministic per family. Ids take the form
   `cand_<Theme>_<family>_<variant>`.
2. **Bars** (`theme_runner.load_theme_bars`). Bars go through Auto Lab's
   `runner_bars.load_runner_bars` with `local_only=True`, so the canonical
   `Live/data/market_bars/<SYM>_<TF>.csv` is used with Auto Lab's coverage and
   quality checks. **A Theme run never downloads.**
3. **Evaluation** (`theme_evaluation.py`). For each symbol:
   - `theme_scripts.build_strategy_script` writes the family as a Strategy
     Language script.
   - Auto Lab `sizing` sizes it (default 95% cash exposure).
   - Auto Lab `CoreStrategyBacktestAdapter` runs it (StrategyEngine, then
     BackTestEngine).
   - Auto Lab `scorecard` scores it.
   - It is re-run fixed across Auto Lab's rolling windows
     (`walk_forward_runner.run_rolling_stress_test`).
4. **Gates** (`theme_evaluation.decide_theme_candidate`). A candidate
   survives only when all of these hold:
   - No symbol breaches its relative drawdown limit (see below).
   - At least 34% of symbols pass both the scorecard `research_pass` and the
     drawdown gate.
   - The aggregate trade count is at least `min_trades`.
   - The average return is above 0.

   The rolling windows are reported and persisted. They are not a gate.
5. **Outputs**:
   - `Live/data/auto_lab_theme_runs/<run_id>/theme_report.{json,md}`
   - typed rows in the quant schema, shown on the Experiments tab
     (`theme_persistence.py`)
   - a memory-feedback note in `Live/data/auto_lab_memory_feedback/`
     (`theme_reports.write_theme_feedback`)

## Relative drawdown gate

`drawdown_gate.py` implements the owner rule from bd ReEquity-e0i: the
strategy's max drawdown on a symbol must be no worse than
`0.75 x` that symbol's own buy-and-hold max drawdown, measured over the same
bars.

The limit is never tighter than -5% (`DRAWDOWN_LIMIT_FLOOR`). If the
buy-and-hold reference is missing, the symbol fails with
`drawdown_reference_missing`. The same limit is passed to Auto Lab's scorecard
as `ExperimentGoal.max_drawdown_pct`, so the scorecard does not apply a
separate absolute cap.

## Honesty rules (pinned by tests)

| Rule | Bead | Test |
| --- | --- | --- |
| Any symbol without usable cached bars blocks the run: status `NO_REAL_BARS`, missing symbols listed, every candidate `UNTESTED`, nothing backtested, no survivors, blocking banner in report/feedback/UI | 1nh | `test_theme_run_no_real_bars_is_visible.py` |
| A candidate the engine did not run is `NOT_BACKTESTABLE` (family inexpressible) or `UNTESTED` (engine error, zero signals). It has no score, is never a survivor, cannot raise the run status and teaches feedback nothing | ygs | `test_theme_run_untested_candidates_are_never_survivors.py` |
| Every persisted row id is scoped by `run_id`, so a repeated theme is stored as a new run | 9yl | `test_theme_run_second_run_of_a_theme_persists.py` |
| Engine percentages are converted to fractions before the gate | 7ti.1 | `test_theme_run_engine_units.py` |
| Positions are sized rather than using the engine's one-share default | 7ti.10 | `test_theme_run_sizing.py` |
| A frame that ends with a position still open carries an `open_position` warning | 1th | `test_theme_run_open_position.py` |

There is no proxy scorer. The Research Loop's hash-proxy, its fake
Sharpe-derived walk-forward, its `evaluation_mode` setting and its CLI were
deleted along with the package, not ported.

## Persistence shape

A single `capture_research_run` call writes one experiment plus at most one row
in each other table. A Theme run needs more than that:

- one `experiment_runs` row
- N `strategy_runs` rows
- N x M `backtest_runs` rows
- one `walk_forward_runs` row per backtested candidate
- conditional `data_quality_events` rows
- one `universe_runs` row

It therefore writes through the typed helpers in
`services/quant_schema/repository.py`, which is still the only writer of
those tables. The call is explicit (`run_theme` calls `persist_theme_run`).
Nothing is wired at import time.

The `module` column on the experiment row is `auto_lab_theme`. Data-quality
`dataset_name` values are `auto_lab_theme_<evaluation_source>`.

## AI Auto Lab is not the Macro Overlay

Two unrelated subsystems were both called "autolab" until bd ReEquity-1lg. They
are separate features with separate tabs, engines and artifacts:

- **AI Auto Lab** (`services/ai/auto_lab_orchestrator`, `ui/auto_lab_ui.py`) is
  the strategy research engine and its own tab. It generates strategy
  candidates, backtests them, sizes them, walk-forward and universe tests them,
  and scores them. The Theme run described above is one of its run modes. Its
  component ids are `main-autolab-*`.
- **Macro Overlay** (`services/research/macro_overlay`,
  `ui/macro_overlay_ui.py`) is a panel *inside the Newsroom tab*. It refreshes
  local FRED macro series CSVs, then runs one baseline strategy suite and one
  macro-filtered suite over the same hypotheses and compares them per
  (hypothesis, symbol, lookback, holding period) — the question it answers is
  "does the macro filter help?", not "what strategy should we try?". Its
  component ids are `macro-overlay-*`. It was named `research_autolab` until
  bd ReEquity-1lg; its on-disk data and artifact directories deliberately keep
  their historical `autolab_*` names so existing data is not orphaned.

Neither places orders. Both are simulation-only.
