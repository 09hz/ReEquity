"""Explicit, call-site capture API for research runs.

Use this from the ORCHESTRATION LAYER — the place that knows whether a run is
deliberate research or a smoke test. Call it directly; never install it as an
import-time hook.

Why this module exists
----------------------
Capture used to happen by monkey-patching. Three separate mechanisms grew up.
The two implicit ones below are now deleted; the third is this module, which is
the surviving explicit mechanism:

* ``v24.5 broad runtime hooks`` (``runtime_wiring.install_quant_output_hooks``)
  wrapped any function whose NAME contained "backtest" / "walk_forward" /
  "universe" / "auto_lab" / "strategy" across six modules. It was opt-in and
  default off, so it was already inert. Module deleted 2026-11-27.
* ``v24.6 direct producer wiring`` was appended to the bottom of nine modules,
  including ``core/StrategyEngine.py`` and ``core/BackTestEngine.py``, and
  monkey-patched them at import time, so EVERY ``run()`` call persisted an
  artifact and database rows. One unguarded 25-test run produced 102 artifacts
  and 102 rows in each of two tables. Blocks deleted 2026-11-27.
* this module — an explicit function the caller invokes.

The problem with name-heuristic wrapping is not only that it is invisible: it
cannot tell a research run from a test run, so it manufactures research records
from anything that happens to execute. Only the call site knows the difference,
which is why ``reason`` below is a REQUIRED keyword argument.

See bd ReEquity-0ih.9 and AGENTS.md rules 1 and 6.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from services.quant_schema.result_capture import CaptureResult, capture_research_result

# Categories accepted by result_capture.capture_research_result.
#
# "data_quality" was MISSING until 2026-11-28 (bd ReEquity-e9s.6), while
# result_capture wrote data_quality_events only when category == "data_quality".
# capture_research_run raises ValueError for an unknown category, so that branch
# was unreachable BY CONSTRUCTION — not merely unused — and the capability read
# as supported from the outside. Adding it here is what makes the branch
# callable at all.
VALID_CATEGORIES = frozenset(
    {"backtest", "walk_forward", "universe", "auto_lab", "strategy", "data_quality"}
)

# Kill switches, honoured so existing operational knobs keep working and so
# tests/conftest.py can disable capture wholesale.
_DISABLE_VALUES = {"0", "false", "no", "off"}


def capture_enabled() -> bool:
    """True unless an operator or the test suite has disabled capture.

    Honours the two pre-existing environment variables rather than inventing a
    third knob:

    * ``ALGOTRADER_ENABLE_QUANT_WIRING``
    * ``ALGOTRADER_ENABLE_DIRECT_PRODUCER_WIRING``

    Either set to a falsey value disables capture.
    """
    for name in (
        "ALGOTRADER_ENABLE_QUANT_WIRING",
        "ALGOTRADER_ENABLE_DIRECT_PRODUCER_WIRING",
    ):
        if os.environ.get(name, "1").strip().lower() in _DISABLE_VALUES:
            return False
    return True


def capture_research_run(
    *,
    category: str,
    payload: Any,
    reason: str,
    source: str,
    extra: dict[str, Any] | None = None,
    repo_root: str | Path | None = None,
    run_id: str | None = None,
) -> CaptureResult | None:
    """Persist one deliberate research result. Returns None when disabled.

    Parameters
    ----------
    category:
        One of :data:`VALID_CATEGORIES`.
    payload:
        The result object or dict to persist.
    reason:
        REQUIRED and free-text, e.g. ``"universe run completed"``. This is what
        makes a captured row attributable: it records WHY the capture happened,
        so a research run is distinguishable from a scratch or test run after
        the fact. The old monkey-patching recorded no such thing, which is how
        102 test-generated rows became indistinguishable from real experiments.
    source:
        Dotted identifier of the CALL SITE, e.g.
        ``"auto_lab_orchestrator.universe_runner"``. Not derived by
        introspection on purpose — the caller naming itself is what makes this
        greppable and honest.
    extra:
        Optional extra context merged into the stored context dict.
    repo_root:
        The checkout whose ``Live/data`` receives the capture. A runner passes
        the parent of ITS live root; the default (the working directory) is
        only right when the two coincide.
    run_id:
        The caller's own id for the run (``universe_<ts>``, ...). When given it
        becomes the ``experiment_id``, so the experiment row and the files the
        run wrote under that id - which declare it - join in the Experiments
        tab (bd ReEquity-3d0.6). Without it the experiment id is derived from
        the capture artifact's id, as before.

    Never raises. Capture is bookkeeping and must not break a completed research
    run; failures are returned as a ``CaptureResult`` with a non-ok status, or
    printed if even that fails.
    """
    if category not in VALID_CATEGORIES:
        raise ValueError(
            f"unknown capture category {category!r}; expected one of "
            f"{sorted(VALID_CATEGORIES)}"
        )
    if not str(reason).strip():
        raise ValueError("reason is required and must be non-empty")
    if not str(source).strip():
        raise ValueError("source is required and must be non-empty")

    if not capture_enabled():
        return None

    context: dict[str, Any] = {
        "category": category,
        "reason": reason,
        "source": source,
        "capture_api": "explicit_call_site",
    }
    if extra:
        context.update(extra)

    try:
        return capture_research_result(
            category=category,
            payload=payload,
            context=context,
            repo_root=repo_root,
            run_id=run_id,
        )
    except Exception as exc:  # pragma: no cover - defensive
        print(
            f"[capture] {category} capture from {source} failed: "
            f"{type(exc).__name__}: {exc}",
            flush=True,
        )
        return CaptureResult(
            status="failed",
            category=category,
            error=f"{type(exc).__name__}: {exc}",
        )
