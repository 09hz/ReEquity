# Module Reachability Map

bd ReEquity-0ih.4. Measured 2026-11-28 by static import-graph analysis of all
259 Python files under `Live/`, rooted at `app.py`. Recorded here so the next
session does not re-derive it.

## Read this first: what this method CANNOT tell you

**Static import reachability is NOT sufficient to prove a module is dead in
this repo, and the counterexample is load-bearing.**

`services/ai/auto_lab_orchestrator/universe_runner.py` shows as unreachable
from `app.py`. It is not dead — it is launched as a SUBPROCESS from
`auto_lab_main_callbacks.py:898`, which builds its target like this:

```python
script_path = package_dir / "universe_runner.py"
cmd = [python_exe, str(script_path), "--run-id", job_id, ...]
```

The path is *constructed*, so there is no import edge and no string literal for
a grep to find. `walk_forward_runner.py` is launched the same way at `:945`,
and the whole chain behind them — `capture_api`, `result_capture`,
`repository` — inherits the same false verdict.

So an "unreachable" verdict here means **"no static evidence of reachability"**,
never "dead". bd ReEquity-0ih.4 asks for runtime coverage with a human
exercising every tab, and that remains necessary: it is the only method that
sees subprocess launches, Dash callback dispatch, and `importlib` loading.
Six modules use dynamic import and are blind spots for any static tool.

## The criterion that IS sound

A module whose **name appears nowhere in the repo outside its own file** is
provably unreferenced: no import, no string literal, no subprocess path, no
doc mention. Of the 60 statically-unreachable non-tool modules, exactly
**four** meet that bar.

## Verdicts for the four provably-unreferenced modules

bd ReEquity-0ih.4 defines four verdicts precisely because deletion is wrong
for two of them. None of the four is simply deletable.

| Module | Lines | `__main__` | Verdict |
| --- | --- | --- | --- |
| ~~`auto_lab_orchestrator/execution_quality_from_run.py`~~ | 97 | yes | **DELETED** (bd ReEquity-0ih.5, 2026-12-29). Read as TOOL here — a hand-invoked CLI over the newest run directory — and the owner's later call was that nobody invokes it: the Auto Lab reaches `execution_quality` directly. `strategy_trace_from_run.py` went with it, for the same reason. |
| `data_catalog/ingest_to_database.py` | 33 | yes | **TOOL** — thin CLI over `database_ingestion.ingest_catalog_to_database`. Keep. |
| `ai/research_aware_advisor.py` | 98 | no | **ORPHANED** — a real feature (`AIAdvisorService` + `ResearchContextBuilder`). Needs an owner decision: wire or delete. |
| `research/research_analyst_gap_fill.py` | 178 | no | **ORPHANED** — fills research gaps over the network, imports `research_analyst_scope`. Needs an owner decision. |

**Quarantine-tested 2026-11-28** (AGENTS.md's method: branch, remove, run the
suite, restore what breaks). Both orphans moved aside together:

- suite: **202 passed**
- app import: **58 callbacks**, `12 of 12 subsystems registered`
- both restored, `git status` clean

So removing them breaks nothing measurable. That makes them *safe* to delete
and does **not** make deleting them *right* — an orphan is a built feature that
was never wired, and bd ReEquity-0ih.4 names this as the category pure
dead-code analysis gets wrong. The Research Loop's `bars_adapter.py` was
exactly this case and the correct action was to WIRE it (bd ReEquity-7ti.1),
not delete it. (The whole Research Loop was later folded into Auto Lab as
its Theme run mode and deleted; bd ReEquity-3d0.7.)

## Hand-invoked tools (not dead, not app-reachable)

44 modules are CLIs, self-tests, diagnostics or smoke tests with a `__main__`
guard. They are invoked by a human, so no import edge exists by design. Do not
delete these on reachability grounds.

## Statically unreachable, NOT yet adjudicated

60 modules have no static path from `app.py` but ARE referenced somewhere in
the repo, so they fail the sound criterion above. Many are reachable at runtime
via the subprocess and dynamic-import paths described at the top. These need
the runtime coverage walk before any verdict:

- `core.IndicatorEngine`
- `services.ai.auto_lab_orchestrator.adapters`
- `services.ai.auto_lab_orchestrator.auto_lab_ui_launcher`
- `services.ai.auto_lab_orchestrator.bars_bootstrapper`
- `services.ai.auto_lab_orchestrator.bootstrap_bars_and_run`
- `services.ai.auto_lab_orchestrator.data_adapters`
- `services.ai.auto_lab_orchestrator.execution_quality`
- ~~`services.ai.auto_lab_orchestrator.execution_quality_from_run`~~ DELETED (bd ReEquity-0ih.5, 2026-12-29): a CLI wrapper nobody invoked.
- `services.ai.auto_lab_orchestrator.generation_control`
- `services.ai.auto_lab_orchestrator.mutation_reporter`
- `services.ai.auto_lab_orchestrator.mutator`
- `services.ai.auto_lab_orchestrator.orchestrator`
- `services.ai.auto_lab_orchestrator.real_data_reporter`
- `services.ai.auto_lab_orchestrator.report_builder`
- `services.ai.auto_lab_orchestrator.safety`
- `services.ai.auto_lab_orchestrator.sample_data`
- `services.ai.auto_lab_orchestrator.scorecard`
- `services.ai.auto_lab_orchestrator.seed_library`
- `services.ai.auto_lab_orchestrator.sizing`
- `services.ai.auto_lab_orchestrator.strategy_trace`
- ~~`services.ai.auto_lab_orchestrator.strategy_trace_from_run`~~ DELETED (bd ReEquity-0ih.5, 2026-12-29): a CLI wrapper nobody invoked.
- `services.ai.auto_lab_orchestrator.templates`
- `services.ai.auto_lab_orchestrator.universe_reporter`
- `services.ai.auto_lab_orchestrator.universe_runner`
- `services.ai.auto_lab_orchestrator.walk_forward_runner`
- `services.research.macro_overlay.runner_stub`
- `services.ai.research_aware_advisor`
- `services.ai.strategy_context`
- `services.artifacts.output_router`
- `services.artifacts.pending_ingestion`
- `services.artifacts.retry_pending_ingestion`
- `services.artifacts.route_existing_outputs`
- `services.data_catalog.ingest_to_database`
- `services.data_catalog.postgres_provision` -- since deleted with all PostgreSQL
  support, owner decision 2026-12-26 (bd ReEquity-vn8)
- `services.exports_service` (+ `context_loader`, `export_manager`,
  `report_writer`) -- since deleted, owner decision 2026-12-26 (bd ReEquity-j32)
- `services.market_data.provider_health`
- `services.quant_dashboard.callbacks`
- `services.quant_dashboard.ui`
- `services.quant_schema.capture_api`
- `services.quant_schema.promote_artifacts`
- `services.quant_schema.result_capture`
- `services.research.evidence_quality_gate`
- `services.research.news_feeds`
- `services.research.official_source_resolvers`
- `services.research.research_analyst_gap_fill`
- `services.research.research_analyst_scope`
- `services.research.research_brief`
- `services.research.research_context`
- `services.research.result_validator`
- `services.research.sec_companyfacts_parser`
- `services.research.source_quality`
- ~~`services.research.structured_evidence_callbacks`~~ DELETED (bd ReEquity-0ih.5, 2026-12-29): every function was a stub returning None.

## Known DUPLICATE verdicts (decision, not deletion)

Already identified by other beads, listed here so the map is complete:

- `services/artifacts/output_router.py` vs `services/data_catalog/artifact_registry.py`
  — two artifact classifiers, differ on all 39 measured paths (bd ReEquity-5ut.2;
  owner chose `artifact_registry` as the survivor).
- `services/quant_dashboard/{ui,callbacks}.py` — dead second Quant Dashboard
  implementation (bd ReEquity-68o.1).
- The `v23.4` and `v23.4.1` Data Library integration blocks in `app.py`
  (bd ReEquity-68o.3), one of which runs only on import (bd ReEquity-68o.5).

## How to finish this properly

Run the app under `coverage.py`, exercise every tab and every major action once
by hand (load a chart, run a replay, fetch research, run an Auto Lab universe,
scan the Data Library, refresh the dashboard, run an Auto Lab Theme run), then export
per-module executed/not-executed and reconcile against this file. Treat "not
executed" as a candidate requiring confirmation, never as proof.

---

# PART 2 — Runtime results (the walk was done, 2026-11-28)

The walk above was carried out by the owner. Method: the app run under
`coverage run --parallel-mode` with `COVERAGE_PROCESS_START` plus a
`sitecustomize.py` shim, so **subprocesses were captured too** — the thing that
mattered. Evidence: **11,882 `_dash-update-component` POSTs**, and **8 coverage
data files (1 main process + 7 subprocesses)**.

## The headline: static analysis was WRONG about 16 modules

These were called unreachable by the import graph, and they **demonstrably
executed**:

    services.ai.auto_lab_orchestrator.universe_runner        43.7%  (111/254)
    services.ai.auto_lab_orchestrator.walk_forward_runner    31.8%  (177/556)
    services.ai.auto_lab_orchestrator.orchestrator           26.0%   (20/77)
    services.ai.auto_lab_orchestrator.adapters
    services.ai.auto_lab_orchestrator.bars_bootstrapper
    services.ai.auto_lab_orchestrator.report_builder
    services.ai.auto_lab_orchestrator.safety
    services.ai.auto_lab_orchestrator.scorecard
    services.ai.auto_lab_orchestrator.templates
    services.ai.auto_lab_orchestrator.universe_reporter
    services.quant_schema.capture_api
    services.quant_schema.result_capture
    services.research.news_feeds
    services.research.research_brief
    services.research.research_context
    services.research.result_validator

This is the predicted failure mode confirmed with evidence, not argument.
Anyone who had deleted on the static verdict would have deleted the working
Auto Lab subprocess chain and the entire capture layer.

## Totals

    254 modules in the coverage report
    133  executed (>=25% of statements ran)
     20  low coverage / mostly import-time
    101  zero lines ran
          of which  52  hand-invoked tools / self-tests — a UI walk SHOULD
                        never reach these; absence here is not evidence
                    49  genuine candidates needing a verdict
                        (6 of those are EMPTY __init__.py files: 0 statements,
                         so they carry no information at all — discard them)

## THE BIAS IN THIS DATA — read before trusting the replay/live verdicts

The walk ran on **Saturday 2026-11-28**, and bd `ReEquity-xi0` — found during
this same session — means the live-market guard had **disabled the Watch symbol
and timeframe selectors for the whole walk**. So the live and replay data paths
could not be fully exercised: `csv_provider.py` reached only 16.3% and
`bar_store.py` 40.6%.

**Any low or zero coverage on a market-data, Watch or Replay module is
explained by that bug and is NOT evidence of deadness.** Re-walk those paths
after `xi0` is fixed, on a weekday or with the guard corrected. The replay
*job* machinery is fine and did run — `services/replay/range_job_manager.py`,
`range_safety.py` and `timeframe_routing.py` all executed; it is only symbol
selection that was blocked.

This is worth stating plainly: the coverage walk was biased by the very defect
the same session discovered. Measurement is not automatically neutral.

## The 43 real candidates, by cluster

Zero lines executed, not a tool, not an empty file. **Candidate, not a verdict.**

    market_memory (10 modules, ~1,000 stmts)   hypothesis_engine, relationship_engine,
                                               ingest, models, reports, research_packet,
                                               storage, symbol_hygiene, theme_ranking
      -> resolves a standing UNVERIFIED question: market_memory is NOT reachable
         from the UI by any action in an 11,882-interaction walk. Largest single
         block of unexecuted code in the repo. Needs an owner decision.
      -> DECIDED 2026-12-26: owner removed Market Memory entirely (bd ReEquity-kku).
         The package, the Auto Lab packet panel and its callbacks are deleted.

    auto_lab_orchestrator (8 modules)          mutator (152), strategy_trace (249),
                                               execution_quality (176), data_adapters (124),
                                               mutation_reporter, sizing, generation_control,
                                               real_data_reporter, sample_data, seed_library
      -> sharpest finding of the walk: the owner DID run Universe and Walk
         Forward, those runners hit 43.7%/31.8%, and these siblings still took
         ZERO lines. So they are not gated behind "the user didn't click it" —
         they are unreached by the Auto Lab's own working path.

    research evidence chain (8 modules)        evidence_packet (266),
                                               newsroom_evidence_bridge (181),
                                               research_analyst_macro_anchors (174),
                                               official_source_resolvers, source_quality,
                                               evidence_quality_gate, research_analyst_scope,
                                               structured_evidence_callbacks (deleted, 0ih.5)
      -> Newsroom itself ran (news_feeds, research_brief, research_context all
         executed), so this is a layer BESIDE the live path, not beneath it.

    exports_service (3 + empty __init__)       export_manager (115), report_writer,
                                               context_loader
      -> confirms the bd ReEquity-5ut.10 hypothesis: not wired to any UI control.
         Package deleted 2026-12-26 by owner decision (bd ReEquity-j32).

    quant_dashboard.{callbacks,ui}             146 + 17 stmts
      -> CONFIRMS the known DUPLICATE (bd ReEquity-68o.1). The native v24.8.3
         tab in app.py served the walk; this second implementation took zero
         lines. Rule 6: this is the one cluster with a settled verdict.

    singles                                    quant_research_playbook (208),
                                               strategy_context (124),
                                               provider_health (99),
                                               research_analyst_gap_fill (91),
                                               research_aware_advisor (36),
                                               macro_overlay.runner_stub (8),
                                               artifacts.pending_ingestion (25)

## What this does and does not license

Confirmed DUPLICATE, safe to act on: `services/quant_dashboard/{ui,callbacks}.py`.

Everything else above is a **candidate**. Two independent reasons not to delete
on this evidence alone: one walk cannot cover error branches, scheduled paths or
anything the `xi0` guard blocked; and the two modules already classified
ORPHANED remain owner-decision items — the owner's standing instruction is to
**leave code with a future purpose in place until it is wired**, which is the
right call given `bars_adapter.py` was this exact category and wanted wiring,
not deletion.

To reproduce: the walk's config file (`.coveragerc_walk`), its
`sitecustomize.py` shim and the raw JSON outputs lived in a scratch directory
and were never committed, so they no longer exist. The method is standard
`coverage.py` subprocess measurement and can be rebuilt from its documentation
("Measuring subprocesses"):

1. A coverage config with `[run] parallel = True`, `source = Live`, and
   `branch = False`.
2. A `sitecustomize.py` on the interpreter's path containing
   `import coverage; coverage.process_startup()`, so every Python subprocess —
   including the Auto Lab runners launched from `auto_lab_main_callbacks.py` —
   starts measuring itself.
3. `COVERAGE_PROCESS_START=<that config>` exported, then
   `coverage run --rcfile=<that config> Live/app.py`, then the manual tab walk
   from "How to finish this properly" above.
4. `coverage combine`, then `coverage json`, and classify each module by the
   share of statements executed: executed (>=25%), low (>0%), zero.

Expect one data file per process; the 2026-11-28 walk produced eight.
