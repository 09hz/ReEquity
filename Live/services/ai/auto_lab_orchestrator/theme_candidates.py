"""Theme-driven candidate generation for Auto Lab's Theme run mode.

bd ReEquity-3d0.7 (owner decision, option b). Carried over from the retired
Research Loop: a theme and a symbol list become a deterministic set of
candidates drawn from five strategy families, one variant at a time. The
candidates are Auto Lab ``StrategyCandidate`` objects with an empty script;
``theme_scripts.build_strategy_script`` writes the script per symbol once the
bar count is known, and the Theme run backtests it on Auto Lab's
StrategyEngine/BackTestEngine path.
"""

from __future__ import annotations

from hashlib import sha256
from typing import Any

from .models import StrategyCandidate

#: Seed for the parameter variants. Kept at the value the Research Loop used so
#: a Theme run explores the same parameter sets (it is a hash input, not a
#: version marker).
DEFAULT_THEME_SEED = "v24_9_0"

FAMILIES: list[dict[str, Any]] = [
    {
        "family": "momentum_breakout",
        "label": "Momentum Breakout",
        "hypothesis": "Strong semiconductor leadership can continue after price/volume confirmation.",
        "base": {
            "lookback": 20,
            "entry_z": 1.2,
            "exit_z": 0.2,
            "atr_stop": 2.0,
            "volume_filter": True,
        },
    },
    {
        "family": "trend_pullback",
        "label": "Trend Pullback",
        "hypothesis": "High-quality trend names may rebound after controlled pullbacks above a long moving average.",
        "base": {
            "fast_ma": 20,
            "slow_ma": 100,
            "pullback_pct": 0.04,
            "atr_stop": 2.4,
            "rsi_floor": 42,
        },
    },
    {
        "family": "volatility_compression",
        "label": "Volatility Compression",
        "hypothesis": "Compression followed by expansion may identify renewed institutional demand.",
        "base": {
            "compression_window": 15,
            "breakout_window": 30,
            "atr_quantile": 0.35,
            "volume_filter": True,
        },
    },
    {
        "family": "mean_reversion_guarded",
        "label": "Guarded Mean Reversion",
        "hypothesis": "Mild pullbacks inside an uptrend (RSI dipping to about its midline) tend to recover.",
        "base": {
            "rsi_period": 14,
            "rsi_entry": 49,
            "rsi_exit": 57,
            "trend_filter": True,
            "max_hold_days": 8,
        },
    },
    {
        "family": "relative_strength_rotation",
        "label": "Relative Strength Rotation",
        "hypothesis": "Capital may rotate toward stronger names within the same semiconductor theme.",
        "base": {"rank_window": 30, "top_n": 2, "rebalance_days": 5, "risk_weighted": True},
    },
]


def _stable_int(*parts: Any) -> int:
    text = "|".join(str(part) for part in parts)
    return int(sha256(text.encode("utf-8")).hexdigest()[:12], 16)


def _variant_parameters(
    base: dict[str, Any], *, seed: str, family: str, index: int
) -> dict[str, Any]:
    params = dict(base)
    stable = _stable_int(seed, family, index)

    for key, value in list(params.items()):
        if isinstance(value, bool):
            continue
        if isinstance(value, int):
            shift = (stable % 5) - 2
            params[key] = max(1, int(value + shift))
        elif isinstance(value, float):
            factor = 0.85 + ((stable % 31) / 100.0)
            params[key] = round(float(value) * factor, 4)

    params["variant"] = index
    params["simulation_only"] = True
    return params


def normalize_symbols(symbols: Any) -> list[str]:
    """Upper-cased, de-duplicated symbols in their given order."""
    if isinstance(symbols, str):
        symbols = symbols.replace(";", ",").split(",")
    out: list[str] = []
    for symbol in symbols or []:
        cleaned = str(symbol or "").strip().upper()
        if cleaned and cleaned not in out:
            out.append(cleaned)
    return out


def theme_token(theme: str) -> str:
    """The theme as an id-safe token, e.g. ``AiInfrastructureSemiconductors``."""
    return "".join(ch for ch in str(theme or "").title() if ch.isalnum())[:32] or "Theme"


def generate_theme_candidates(
    *,
    theme: str,
    symbols: Any,
    max_candidates: int,
    seed: str = DEFAULT_THEME_SEED,
) -> list[StrategyCandidate]:
    """``max_candidates`` candidates, cycling through FAMILIES one variant at a time.

    Ids are deterministic per theme (``cand_<theme>_<family>_<variant>``), so a
    repeat theme regenerates the same ids; persistence scopes every row by the
    run id instead (bd ReEquity-9yl).
    """
    clean_symbols = normalize_symbols(symbols)
    count = max(1, int(max_candidates or 1))
    token = theme_token(theme)
    candidates: list[StrategyCandidate] = []

    for idx in range(count):
        spec = FAMILIES[idx % len(FAMILIES)]
        variant = idx // len(FAMILIES)
        family = spec["family"]
        candidates.append(
            StrategyCandidate(
                candidate_id=f"cand_{token}_{family}_{variant}",
                name=f"{spec['label']} v{variant + 1}",
                family=family,
                script="",
                parameters=_variant_parameters(
                    spec["base"], seed=seed, family=family, index=variant
                ),
                symbols=list(clean_symbols),
                tags=["theme", family],
                source=f"theme:{theme}",
                notes=spec["hypothesis"],
            )
        )
    return candidates
