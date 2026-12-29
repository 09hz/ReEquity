from __future__ import annotations

try:
    from services.config.env_loader import load_app_env

    load_app_env(override=True, verbose=True)
except Exception as _env_load_exc:
    # Recorded later: platform_health cannot be imported this early (it sits
    # below the sys.path setup), so the message is held and replayed.
    _ENV_LOAD_ERROR = f"{type(_env_load_exc).__name__}: {_env_load_exc}"
else:
    _ENV_LOAD_ERROR = ""


import sys
import asyncio
from datetime import date

from dash import Dash, dcc, html

if sys.platform.startswith("win"):
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

from callbacks import register_callbacks

# bd ReEquity-37j.3. Imported before any subsystem registration so every
# outcome can be recorded. Deliberately dash-free, so this cannot itself be the
# import that fails.
from services.platform_health import STARTUP_HEALTH, STATUS_FAILED, STATUS_REGISTERED

# Replay the .env outcome captured before this module was importable.
if _ENV_LOAD_ERROR:
    STARTUP_HEALTH.record("ENV (.env load)", STATUS_FAILED, _ENV_LOAD_ERROR)
else:
    STARTUP_HEALTH.record("ENV (.env load)", STATUS_REGISTERED)

from config import (
    APP_TITLE,
    DEFAULT_REPLAY_INDEX,
    DEFAULT_REPLAY_SPEED,
    DEFAULT_SYMBOL,
    DEFAULT_TIMEFRAME,
    UI_INTERVAL_MS,
)
from core.RealTime import RealTimeIB, TIMEFRAME_MAP
from services.market_data.provider_factory import (
    build_market_data_provider,
    get_ibkr_connection_settings,
    get_market_data_provider_name,
)
from core.ReplayModule import ReplayEngine
from services.replay_service import ReplayService
from services.paper_cache import PaperStateCache

try:
    from services.ai.strategy_context_callbacks import register_strategy_ai_context_callbacks
except Exception:
    register_strategy_ai_context_callbacks = None
from ui.tabs_ui import (
    build_dashboard_tab,
    build_watch_tab,
)
from ui.newsroom_ui import build_newsroom_tab, build_research_brief_store
from ui.trends_ui import build_trends_layout
from ui.settings_ui import build_settings_tab
from ui.auto_lab_ui import build_auto_lab_tab
from ui.navigation import (
    build_navigation_layout,
    screen_bar_class,
    screen_tab_class,
    screens_of,
)
from services.experiments.ui import build_experiments_layout
from services.jobs.leave_guard import build_leave_guard_layout
from services.setup_keys import build_setup_keys_layout
from ui.chart_theme import install_chart_theme
from ui.index_page import INDEX_STRING

# Every figure takes the stylesheet's colours from one Plotly template; it must
# be the default before the layout below builds its first figure.
install_chart_theme()

try:
    from services.paper_trading_service import PaperTradingService
    from core.PaperBroker import PaperBroker
    from core.RiskGuard import RiskGuard
except Exception:
    PaperTradingService = None
    PaperBroker = None
    RiskGuard = None


market_data_provider_name = get_market_data_provider_name(default="ibkr")

# RealTimeIB is still constructed for IBKR mode and for local symbol/company
# metadata compatibility. In CSV/local mode, the IBKR network connection is
# not started, so replay development can run without TWS/Gateway.
ibkr_host, ibkr_port, ibkr_client_id = get_ibkr_connection_settings()
rt = RealTimeIB(host=ibkr_host, port=ibkr_port, client_id=ibkr_client_id)

if market_data_provider_name == "ibkr":
    rt.start(DEFAULT_SYMBOL, DEFAULT_TIMEFRAME)
else:
    print(
        f"[MARKET DATA] provider={market_data_provider_name}; "
        "IBKR autostart skipped.",
        flush=True,
    )

market_data_provider = build_market_data_provider(rt=rt)

replay_engine = ReplayEngine()
replay_service = ReplayService(market_data_provider, replay_engine)

paper_trading_service = None
paper_state_cache = PaperStateCache(cache_dir="cache/paper")

if PaperTradingService and PaperBroker and RiskGuard:
    paper_trading_service = PaperTradingService(
        broker=PaperBroker(
            starting_cash=100_000,
            commission_per_order=0.0,
            slippage_bps=1.0,
        ),
        risk_guard=RiskGuard(
            allowed_symbols=None,
            max_quantity=1_000,
            max_notional=25_000,
            live_trading_enabled=False,
        ),
    )

SYMBOL_OPTIONS = market_data_provider.get_symbol_options() or rt.get_symbol_options()

app = Dash(__name__, suppress_callback_exceptions=True)
app.title = APP_TITLE
app.index_string = INDEX_STRING

app.layout = html.Div(
    className="app-shell",
    children=[
        html.Div(
            className="topbar",
            children=[
                html.Div(id="pair-title", className="pair-title"),
                html.Div(id="quote-strip", className="quote-strip"),
            ],
        ),
        build_navigation_layout(),
        dcc.Tabs(
            id="main-tabs",
            value=screens_of("research")[0],
            className=screen_bar_class("research"),
            children=[
                dcc.Tab(
                    label="Newsroom",
                    value="newsroom",
                    className=screen_tab_class("newsroom"),
                    selected_className="main-tab-selected",
                    children=[
                        build_newsroom_tab(),
                    ],
                ),
                dcc.Tab(
                    label="Economic Trends",
                    value="trends",
                    className=screen_tab_class("trends"),
                    selected_className="main-tab-selected",
                    children=[build_trends_layout()],
                ),
                dcc.Tab(
                    label="Dashboard",
                    value="dashboard",
                    className=screen_tab_class("dashboard"),
                    selected_className="main-tab-selected",
                    children=[
                        build_dashboard_tab(
                            symbol_options=SYMBOL_OPTIONS,
                            timeframe_map=TIMEFRAME_MAP,
                            default_symbol=DEFAULT_SYMBOL,
                            default_timeframe=DEFAULT_TIMEFRAME,
                        )
                    ],
                ),
                dcc.Tab(
                    label="Watch",
                    value="watch",
                    className=screen_tab_class("watch"),
                    selected_className="main-tab-selected",
                    children=[
                        build_watch_tab(
                            symbol_options=SYMBOL_OPTIONS,
                            default_symbol=DEFAULT_SYMBOL,
                            default_speed=DEFAULT_REPLAY_SPEED,
                            default_index=DEFAULT_REPLAY_INDEX,
                            default_date=date.today().isoformat(),
                        )
                    ],
                ),
                dcc.Tab(
                    label="AI Auto Lab",
                    value="auto-lab",
                    className=screen_tab_class("auto-lab"),
                    selected_className="main-tab-selected",
                    children=[
                        build_auto_lab_tab(),
                    ],
                ),
                # ONE tab for research output (bd ReEquity-3d0.6): the run
                # master list, the selected run's detail and artifacts, and the
                # All artifacts view that replaced the separate Data Library
                # tab. Declared here like every screen, never grafted on at
                # import time. Placed before Settings to keep Settings last.
                dcc.Tab(
                    label="Experiments",
                    value="experiments",
                    className=screen_tab_class("experiments"),
                    selected_className="main-tab-selected",
                    children=[
                        build_experiments_layout(),
                    ],
                ),
                dcc.Tab(
                    label="Settings",
                    value="settings",
                    className=screen_tab_class("settings"),
                    selected_className="main-tab-selected",
                    children=[
                        build_settings_tab(),
                    ],
                ),
            ],
        ),

        # Asks before the tab closes, only while a background job is running
        # (bd ReEquity-guc).
        build_leave_guard_layout(),

        # First-run "Connect your data sources" dialog, also opened from
        # Settings (bd ReEquity-bhp).
        build_setup_keys_layout(),

        # The research brief lives here, not in the Newsroom tab: other screens
        # add to it, and a session Store inside an unmounted tab discards what
        # they add when it remounts (bd ReEquity-liz.12.4).
        build_research_brief_store(),

        # General UI/live refresh.
        dcc.Interval(id="ui-interval", interval=UI_INTERVAL_MS, n_intervals=0),

        # Dedicated replay heartbeat. This drives Play/Pause independently
        # from the general UI interval.
        dcc.Interval(id="replay-clock", interval=250, n_intervals=0),

        # Replay render trigger. Buttons/clock bump this store so the Watch chart
        # redraws without the slider callback fighting the clock.
        dcc.Store(id="replay-render-trigger", data=0),
        dcc.Store(id="watch-ui-refresh-trigger", data=0),

        dcc.Store(
            id="watch-load-request",
            data={
                "nonce": 0,
                "symbol": DEFAULT_SYMBOL,
                "replay_date": None,
                "timeframe": "1 min",
            },
        ),

        # Session-backed so a reload keeps the handle to a range load that is
        # still running on its daemon thread; the poll in callbacks.py also
        # asks the manager for an active job when the handle is missing, so a
        # NEW tab reattaches too (bd ReEquity-guc).
        dcc.Store(id="replay-range-job-store", data=None, storage_type="session"),

        dcc.Store(
            id="dashboard-chart-state",
            data={
                "mode": "live",
                "range_key": "1D",
                "x_range": None,
                "y_range": None,
            },
        ),
        dcc.Store(
            id="watch-chart-state",
            data={
                "mode": "live",
                "range_key": "1D",
                "x_range": None,
                "y_range": None,
            },
        ),

        dcc.Store(id="paper-trade-trigger", data=0),
        dcc.Store(
            id="strategy-script-store",
            data={
                "script": "",
                "enabled": False,
                "nonce": 0,
            },
        ),
        dcc.Store(id="active-symbol", data=DEFAULT_SYMBOL),
        dcc.Store(id="load-status", data="Ready"),
        dcc.Store(
            id="dashboard-state",
            data={
                "symbol": DEFAULT_SYMBOL,
                "timeframe": DEFAULT_TIMEFRAME,
            },
        ),
        dcc.Store(
            id="watch-state",
            data={
                "symbol": DEFAULT_SYMBOL,
                "replay_speed": DEFAULT_REPLAY_SPEED,
                "replay_index": DEFAULT_REPLAY_INDEX,
                "replay_date": None,
            },
        ),
    ],
)

register_callbacks(
    app,
    rt,
    replay_service,
    SYMBOL_OPTIONS,
    TIMEFRAME_MAP,
    paper_trading_service=paper_trading_service,
    paper_state_cache=paper_state_cache,
    market_data_provider=market_data_provider,
)

# =============================================================================
# Subsystem callback registration
#
# Every block below is guarded: a failure records and continues, so the app
# always boots (the long-standing, deliberate behaviour). What changed under bd
# ReEquity-37j.3 is that SUCCESSES are recorded too, in ONE format, and a
# summary is printed at the end — previously a success printed nothing and the
# six failure messages each had their own wording, so "11 of 13 registered" was
# indistinguishable from "8 of 13".
# =============================================================================
with STARTUP_HEALTH.guard("AI ADVISOR"):
    from services.ai.advisor_callbacks import register_ai_advisor_callbacks

    register_ai_advisor_callbacks(app)

with STARTUP_HEALTH.guard("STRATEGY AI CONTEXT"):
    from services.ai.strategy_context_callbacks import register_strategy_ai_context_callbacks

    register_strategy_ai_context_callbacks(app)

with STARTUP_HEALTH.guard("NEWSROOM"):
    from services.research.newsroom_callbacks import register_newsroom_callbacks

    register_newsroom_callbacks(app)

with STARTUP_HEALTH.guard("ECONOMIC TRENDS"):
    from services.research.trends.callbacks import (
        register_trends_callbacks,
        register_trends_handoff_callbacks,
    )

    register_trends_callbacks(app)
    # Writes the Newsroom brief, so it is registered after NEWSROOM.
    register_trends_handoff_callbacks(app)

with STARTUP_HEALTH.guard("NAVIGATION"):
    from ui.navigation import register_navigation_callbacks

    register_navigation_callbacks(app)

with STARTUP_HEALTH.guard("WATCH LIVE GUARD"):
    from services.watch.live_guard_callbacks import register_watch_live_guard_callbacks

    register_watch_live_guard_callbacks(app)

# REMOVED 2026-11-30 (bd ReEquity-pfw): the "WATCH LIVE/REPLAY GUARD"
# registration of services/watch/live_replay_guard_callbacks.py. That module
# imported a name the market calendar never defined, so its guard failed open
# on every request and had never disabled anything. Repairing the import would
# have ACTIVATED it and disabled the replay date-range controls during every
# weekday session, which is the inverse of bd ReEquity-xi0. Owner chose
# deletion. A real Live/Replay mode toggle, if ever wanted, is bd ReEquity-pfw
# option (b) and must key off explicit UI state, not the market calendar.

with STARTUP_HEALTH.guard("RESEARCH ANALYST"):
    from services.ai.research_analyst_callbacks import register_research_analyst_callbacks

    register_research_analyst_callbacks(app)

with STARTUP_HEALTH.guard("MACRO OVERLAY"):
    from services.research.macro_overlay.ui_callbacks import register_macro_overlay_callbacks

    register_macro_overlay_callbacks(app)

with STARTUP_HEALTH.guard("AI AUTO LAB"):
    from services.ai.auto_lab_orchestrator.auto_lab_main_callbacks import (
        register_auto_lab_main_callbacks,
    )

    register_auto_lab_main_callbacks(
        app,
        paper_trading_service=paper_trading_service,
        ibkr_client=rt,
    )

# One guard for the one Experiments tab. "DATA LIBRARY" and "QUANT DASHBOARD"
# were two guards for two views of the same research output; merging them
# took boot from 14 to 13 subsystems (bd ReEquity-3d0.6).
with STARTUP_HEALTH.guard("EXPERIMENTS"):
    from services.experiments.callbacks import register_experiments_callbacks

    register_experiments_callbacks(app)

# The "RESEARCH LOOP CONTROLS" registration was DELETED (bd ReEquity-3d0.7):
# the Research Loop was folded into Auto Lab as its Theme run mode, whose
# callback registers inside "AI AUTO LAB" above. Its cross-feature write to
# the old Quant Dashboard refresh control went with it; that control no longer
# exists (bd ReEquity-zna.10).

with STARTUP_HEALTH.guard("SOURCE HEALTH"):
    from services.research.source_health_callbacks import register_source_health_callbacks

    register_source_health_callbacks(app)

with STARTUP_HEALTH.guard("LEAVE GUARD"):
    from services.jobs.leave_guard import register_leave_guard_callbacks

    register_leave_guard_callbacks(app)

with STARTUP_HEALTH.guard("SETUP KEYS"):
    from services.setup_keys import register_setup_keys_callbacks

    register_setup_keys_callbacks(app)

# Registered last so its own outcome is in the report it renders. It renders
# at request time, so it shows every guard above (bd ReEquity-ffe).
with STARTUP_HEALTH.guard("SUBSYSTEM HEALTH"):
    from services.platform_health.health_callbacks import register_platform_health_callbacks

    register_platform_health_callbacks(app)
# =============================================================================
# End subsystem callback registration
# =============================================================================

# The Data Library and Quant Dashboard tabs were once grafted onto the layout
# at import time by tree-walking blocks in this file (v23.4.1, v24.8.3), which
# tolerated a miss by printing one line while the health report read green
# (bd ReEquity-3d0.1, bd ReEquity-68o.1, bd ReEquity-68o.3). Both were made
# declarative, then merged into the ONE Experiments tab built by
# services/experiments (bd ReEquity-3d0.6). Do not reintroduce tree-walking
# injection for a tab whose layout function can simply be called.

# The "v24.5 quant output wiring" block was DELETED on 2026-11-27 together with
# services/quant_schema/runtime_wiring.py, the module it installed.
#
# That module monkey-patched any function whose NAME contained backtest /
# walk_forward / universe / auto_lab / strategy across six modules, wrapping it
# to capture its return value. It was the third parallel mechanism for one
# concept, it could not tell a research run from a test run, and its own
# docstring warned it "can wrap too many functions during Dash startup". It was
# also already inert: it required ALGOTRADER_ENABLE_BROAD_RUNTIME_HOOKS=1, which
# defaults to 0, so it returned disabled_by_env in normal operation.
#
# Capture is now an explicit call at the orchestration site, via
# services.quant_schema.capture_api.capture_research_run(). See bd
# ReEquity-0ih.10 and AGENTS.md rule 6.


# bd ReEquity-37j.3. Printed immediately before the __main__ guard so it is the
# last thing a user sees before the server banner. Nothing may follow the guard
# (bd ReEquity-68o.5, pinned by tests/test_app_main_guard_is_last.py), so this
# report is now complete for importers and runners alike — every subsystem has
# already recorded by the time it prints.
STARTUP_HEALTH.print_report()

if __name__ == "__main__":
    app.run(debug=False)

# A second, full copy of the Data Library tab injection used to sit here,
# AFTER the __main__ guard, so it ran on `import app` and never on
# `python Live/app.py` (deleted in bd ReEquity-68o.5). Do not reintroduce code
# below the __main__ guard: AGENTS.md rule 1 forbids appended wiring blocks and
# rule 6 forbids two mechanisms for one concept.

# The "v24.6 direct producer wiring" block was DELETED on 2026-11-27.
#
# It called services.quant_schema.producer_runtime.wire_current_module(__name__,
# globals()) at import time, monkey-patching this module so that EVERY run()
# call silently wrote a JSON artifact to Live/data/managed_artifacts/ and
# inserted experiment_runs + strategy_runs rows. One unguarded 25-test run
# produced 102 artifacts and 102 rows in each table. It made this module impure,
# depend upward on services/, and manufacture "research" records from tests and
# scratch scripts indistinguishable from real runs.
#
# The owner's decision was to move capture to the ORCHESTRATION LAYER, which
# knows whether a run is research or a smoke test. The explicit API already
# exists: services.quant_schema.result_capture.capture_{backtest,universe,
# walk_forward,auto_lab,strategy}_result(payload, context=...).
# See bd ReEquity-0ih.9. Do not reintroduce import-time wiring here: AGENTS.md
# rule 1 forbids appended wiring blocks and rule 6 forbids two mechanisms.