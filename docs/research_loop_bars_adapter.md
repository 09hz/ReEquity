# Research Loop Bars Adapter

`Live/services/research_loop/bars_adapter.py` hands `BackTestEngine.run` the
`bars` DataFrame it needs for a Research Loop evaluation.

## Where bars come from

Bars for a symbol live at exactly one path, shared with Auto Lab:

    Live/data/market_bars/<SYMBOL>_<TF>.csv

`build_engine_bars` resolves that path through
`services/ai/auto_lab_orchestrator/bars_bootstrapper.find_local_bars_csv`, the
only bars locator in the repo (bd ReEquity-7ti.9). A CSV anywhere else is not
bars, whatever its name says. The adapter used to rglob the whole repo and rank
any CSV whose path mentioned the ticker, which returned unrelated tables (a
peer-comparison sheet listing other tickers' closes) as a symbol's history.

The adapter is read-only: it never downloads. Bars are acquired by Auto Lab's
`bootstrap_bars_csv` (local cache, then IBKR, then yfinance; bd ReEquity-ul4),
which writes them to the canonical path. A symbol with no cached bars yields
`None`, and the backtest adapter records a skip rather than evaluating it.

## Provenance

Bars downloaded by `bootstrap_bars_csv` carry a sidecar
`<SYMBOL>_<TF>.source.json` recording the provider and the CSV's content hash
(bd ReEquity-ae4). Reused bars report that source; a CSV with no sidecar, or
one changed since the download, reports `local_cache:<path>`.

## Synthetic bars

`allow_synthetic=True` returns a seeded random walk marked
`note='synthetic_fallback'`, for fixtures and demos only. It is never the
default (bd ReEquity-7ti.6).

## Safety

Simulation/research only. No orders, no trade execution.
