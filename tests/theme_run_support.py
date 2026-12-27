"""Shared setup for the Auto Lab Theme run tests (bd ReEquity-3d0.7).

Not a test module. Every Theme run test works in a throwaway ``Live/`` under
``tmp_path`` so nothing touches the real market_bars cache or catalog.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd

from services.ai.auto_lab_orchestrator.theme_models import ThemeRunConfig


def temp_live_root(tmp_path: Path) -> Path:
    """A minimal checkout: ``<tmp>/repo/Live`` with an empty catalog dir."""
    live = tmp_path / "repo" / "Live"
    (live / "data" / "catalog").mkdir(parents=True)
    (live / "app.py").write_text("# temp app\n", encoding="utf-8")
    return live


def cache_bars(live: Path, symbol: str, bars: pd.DataFrame) -> Path:
    """Write ``bars`` at the canonical ``Live/data/market_bars/<SYM>_1d.csv``."""
    out = live / "data" / "market_bars"
    out.mkdir(parents=True, exist_ok=True)
    frame = bars.copy()
    frame["symbol"] = symbol
    path = out / f"{symbol}_1d.csv"
    frame.to_csv(path, index=False)
    return path


def catalog_path(live: Path) -> Path:
    return live / "data" / "catalog" / "data_catalog.sqlite"


def theme_config(live: Path, symbols: list[str], **overrides) -> ThemeRunConfig:
    base: dict = dict(
        symbols=list(symbols),
        max_candidates=5,
        min_trades=1,
        live_root=str(live),
    )
    base.update(overrides)
    return ThemeRunConfig(**base)
