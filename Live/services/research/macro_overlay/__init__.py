"""Macro Overlay.

The Newsroom panel that refreshes local FRED macro series and runs a baseline
strategy suite against a macro-filtered one, then compares the two. Simulation-
only and advisory-only: it reads local CSV/FRED files and writes research
artifacts, never orders.

Not to be confused with ``services.ai.auto_lab_orchestrator``, the strategy
research engine behind the "AI Auto Lab" tab. Both were once called "autolab"
(bd ReEquity-1lg).
"""
