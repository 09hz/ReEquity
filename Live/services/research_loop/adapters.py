from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol


@dataclass
class AdapterResult:
    status: str
    payload: dict[str, Any]
    warnings: list[str]


class BacktestAdapter(Protocol):
    """Interface for integrating the real BackTestEngine.

    The research loop currently uses deterministic proxy evaluation; this
    interface does not mean a real backtest is being run.
    """

    def run_backtest(self, *, candidate: Any, symbol: str, repo_root: str) -> AdapterResult:
        ...


class AutoLabAdapter(Protocol):
    """Future adapter for Auto Lab candidate generation/mutation."""

    def generate_candidates(self, *, theme: str, symbols: list[str], max_candidates: int, repo_root: str) -> AdapterResult:
        ...


class WalkForwardAdapter(Protocol):
    """Future adapter for real walk-forward validation."""

    def run_walk_forward(self, *, candidate: Any, symbols: list[str], repo_root: str) -> AdapterResult:
        ...


class UniverseAdapter(Protocol):
    """Future adapter for real universe robustness testing."""

    def run_universe_test(self, *, candidate: Any, symbols: list[str], repo_root: str) -> AdapterResult:
        ...


class ProxyBacktestAdapter:
    """Explicit marker for the current deterministic proxy path."""

    name = "proxy_backtest_adapter"
    mode = "simulation_only"

    def describe(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "mode": self.mode,
            "real_backtest_engine": False,
            "broker_calls": False,
            "order_placement": False,
            "next_adapter": (
                "Real BackTestEngine integration is not active; "
                "results use deterministic proxy evaluation."
            ),
        }
