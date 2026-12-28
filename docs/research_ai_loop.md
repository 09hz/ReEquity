# Research AI Loop Design

This document describes how the current tools can work together as a research loop.

This is research/simulation only. It does not place orders or connect to brokers.

## Current pieces

| Layer | Existing role |
| --- | --- |
| Data Catalog | Organizes JSON, CSV, Markdown, and managed artifacts, attached to the run that produced them. |
| Artifact Writer | Saves research outputs in consistent locations. |
| Output Router | Registers existing outputs without moving or deleting them. |
| Quant Schema | Stores typed research rows such as experiments, strategies, backtests, walk-forward runs, and data-quality events. |
| Experiments tab | Lists runs (experiments, strategies, backtests, walk-forward and universe runs), each with its artifacts, plus every catalogued file. |
| Auto Lab / Strategy Engine | Generates or evaluates strategy candidates. |
| BackTestEngine | Simulates strategies on historical data. |
| Walk-forward runner | Tests whether results survive out-of-sample validation. |
| Universe runner | Tests whether a strategy works across multiple related symbols. |

## Target loop

```text
1. The user chooses a research theme
   Example: AI infrastructure semiconductors

2. Universe Builder chooses symbols
   Example: AMD, NVDA, TSM, ASML, AVGO, SMH

3. Strategy Generator proposes candidates
   Example: momentum breakout, pullback, volatility filter, trend confirmation

4. Backtest Engine simulates each candidate
   Records return, drawdown, Sharpe, win rate, trade count, slippage assumptions

5. Walk-forward validates survivors
   Splits training/testing windows to reduce overfitting

6. Universe runner checks robustness
   Tests across a basket rather than only one symbol

7. Risk/Data Quality layer checks warnings
   Flags missing prices, too few rows, extreme NaN values, unrealistic metrics

8. Quant Schema stores typed results
   experiment_runs, strategy_runs, backtest_runs, walk_forward_runs, universe_runs

9. The Experiments tab shows what happened
   Best candidates, weak candidates, warnings, coverage

10. The loop writes a feedback note for the next run
   Good patterns, weak patterns and data-quality issues are recorded

11. Next loop starts from that record
```

## Why this makes the AI smarter

The AI should not just generate strategies once. It should learn from the outcomes of every simulated test.

The loop improves strategy research by tracking:

- What themes produced useful candidates
- What symbols had stable results
- Which indicators failed repeatedly
- Which strategies only worked in one backtest but failed walk-forward
- Which results were invalid because of poor data
- Which hypotheses deserve more testing
- Which hypotheses should be retired

## Required guardrails

The loop should be conservative.

Minimum checks before a candidate is promoted:

```text
Backtest complete
Walk-forward complete
Universe test complete
Data quality PASS or WARN-only
Minimum trade count satisfied
Max drawdown under configured limit
No impossible return or NaN metrics
Out-of-sample metrics not much worse than in-sample metrics
```

## Suggested scoring model

A simple research score can start like this:

```text
research_score =
    25% backtest quality
  + 25% walk-forward stability
  + 20% universe robustness
  + 15% risk quality
  + 10% data quality
  +  5% theme confidence
```

The score should not mean "trade this." It should mean:

```text
This is a better candidate for more research.
```

## Where this lives now

The orchestrator this document once proposed was built as the Research Loop
(`services/research_loop`) and later folded into Auto Lab as its **Theme run**
mode (bd ReEquity-3d0.7, owner decision option b). See
[auto_lab_theme_run.md](auto_lab_theme_run.md) for the current design.

No broker integration.
No live orders.
No credential changes.
