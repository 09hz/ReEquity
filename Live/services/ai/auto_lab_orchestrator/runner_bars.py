"""Bars loading for the Auto Lab runner subprocesses.

universe_runner.py, walk_forward_runner.py and bootstrap_bars_and_run.py run as
subprocesses (the Auto Lab tab launches the first two), so they cannot use the
Dash app's RealTimeIB connection. Each runner process gets its own
historical-bars-only IBKR provider, built once and connected only if a symbol
is missing from the local bar cache. Order (owner decision, bd ReEquity-ul4):

    local bars -> IBKR -> yfinance

``--local-only`` uses local bars and nothing else. ``--yfinance-first`` keeps
its literal meaning and goes straight to yfinance, skipping IBKR.
MARKET_DATA_PROVIDER=csv (tests, offline work) never builds an IBKR provider.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from services.ai.auto_lab_orchestrator.bars_bootstrapper import BootstrapResult, bootstrap_bars_csv

_history_provider: Any | None = None
_history_provider_built = False


def runner_history_provider(args: Any) -> Any | None:
    """Return this process's IBKR bars provider, or None when IBKR is not used."""
    global _history_provider, _history_provider_built
    if getattr(args, "local_only", False) or getattr(args, "yfinance_first", False):
        return None
    if not _history_provider_built:
        from services.market_data.provider_factory import build_auto_lab_history_provider

        _history_provider = build_auto_lab_history_provider()
        _history_provider_built = True
    return _history_provider


def load_runner_bars(*, live_root: Path, symbol: str, start: str, end: str, args: Any) -> BootstrapResult:
    return bootstrap_bars_csv(
        live_root=live_root,
        symbol=symbol,
        start=start,
        end=end,
        timeframe=args.timeframe,
        prefer_local=not args.yfinance_first,
        allow_yfinance=not args.local_only,
        provider=runner_history_provider(args),
    )


def close_runner_history_provider() -> None:
    """Disconnect this process's IBKR provider if it ever connected."""
    global _history_provider, _history_provider_built
    provider, _history_provider, _history_provider_built = _history_provider, None, False
    close = getattr(provider, "close", None)
    if callable(close):
        try:
            close()
        except Exception as exc:
            print(f"[AUTO LAB] IBKR disconnect warning: {exc}", flush=True)
