"""Typed quant research schema helpers.

Research/simulation only. No broker integration or order execution.
"""
from .migrations import migrate_quant_schema
from .repository import (
    upsert_symbol,
    insert_experiment_run,
    insert_strategy_run,
    insert_backtest_run,
    insert_walk_forward_run,
    insert_universe_run,
    insert_data_quality_event,
)
# The direct_producer_wiring re-export was DELETED on 2026-11-28 (bd
# ReEquity-e9s.1) together with direct_producer_wiring.py and
# producer_runtime.py, the 397 lines they comprised.
#
# They were the remains of the import-time monkey-patching capture mechanism
# removed under bd ReEquity-0ih.9 — the one that turned every engine run() into
# a silent artifact write and produced 102 phantom research records from one
# unguarded test run. This re-export was direct_producer_wiring's ONLY
# reference, and direct_producer_wiring was producer_runtime's only reference,
# so the whole mechanism was unreachable.
#
# Capture is explicit and lives in the orchestration layer:
# services.quant_schema.capture_api.capture_research_run(reason=..., source=...).
# Do not reintroduce import-time wiring: AGENTS.md rule 1 forbids appended
# wiring blocks and rule 6 forbids a second mechanism.
