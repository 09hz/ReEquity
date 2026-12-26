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
from ui.newsroom_ui import build_newsroom_tab
from ui.trends_ui import build_trends_layout
from ui.settings_ui import build_settings_tab
from ui.auto_lab_ui import build_auto_lab_tab
from ui.data_library_ui import build_data_library_layout
from ui.navigation import (
    build_navigation_layout,
    screen_bar_class,
    screen_tab_class,
    screens_of,
)
from services.quant_dashboard.ui import build_quant_dashboard_layout
from services.research_loop.ui import build_research_loop_panel
from services.jobs.leave_guard import build_leave_guard_layout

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
            allow_short=False,
            live_trading_enabled=False,
        ),
    )

SYMBOL_OPTIONS = market_data_provider.get_symbol_options() or rt.get_symbol_options()

app = Dash(__name__, suppress_callback_exceptions=True)
app.title = APP_TITLE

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
                # Declared here, not grafted on at import time. The previous
                # v23.4.1 block walked app.layout looking for any component
                # whose lowercased class name contained "tabs", appended this
                # tab to it, and fell back to a bottom-of-page panel when the
                # walk missed - so a Dash rename or a layout reshape detached
                # the tab SILENTLY. Placed before Settings to keep Settings
                # last (bd ReEquity-3d0.1).
                dcc.Tab(
                    label="Data Library",
                    value="data-library",
                    className=screen_tab_class("data-library"),
                    selected_className="main-tab-selected",
                    children=[
                        build_data_library_layout(),
                    ],
                ),
                dcc.Tab(
                    label="Experiments",
                    value="experiments",
                    className=screen_tab_class("experiments"),
                    selected_className="main-tab-selected",
                    children=[
                        # The Research Loop panel is passed in, not injected.
                        # The old v24.9.1 block found this page by searching
                        # the layout for className "quant-native-page" and
                        # splicing itself into children[2]; on a miss it only
                        # printed, while still reporting "registered"
                        # (bd ReEquity-0e6).
                        build_quant_dashboard_layout(
                            extra_panels=[build_research_loop_panel()],
                        ),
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
        dcc.Store(id="zoom-state", data={}),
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
    from services.research.trends.callbacks import register_trends_callbacks

    register_trends_callbacks(app)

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

with STARTUP_HEALTH.guard("RESEARCH AUTOLAB"):
    from services.ai.research_autolab.ui_callbacks import register_research_autolab_callbacks

    register_research_autolab_callbacks(app)

with STARTUP_HEALTH.guard("AI AUTO LAB"):
    from services.ai.auto_lab_orchestrator.auto_lab_main_callbacks import (
        register_auto_lab_main_callbacks,
    )

    register_auto_lab_main_callbacks(
        app,
        paper_trading_service=paper_trading_service,
    )

with STARTUP_HEALTH.guard("DATA LIBRARY"):
    from services.data_catalog.data_library_callbacks import register_data_library_callbacks

    register_data_library_callbacks(app)

with STARTUP_HEALTH.guard("QUANT DASHBOARD"):
    from services.quant_dashboard.callbacks import register_quant_dashboard_callbacks

    register_quant_dashboard_callbacks(app)

with STARTUP_HEALTH.guard("RESEARCH LOOP CONTROLS"):
    from services.research_loop.ui_callbacks import register_research_loop_callbacks

    register_research_loop_callbacks(app)

with STARTUP_HEALTH.guard("SOURCE HEALTH"):
    from services.research.source_health_callbacks import register_source_health_callbacks

    register_source_health_callbacks(app)

with STARTUP_HEALTH.guard("LEAVE GUARD"):
    from services.jobs.leave_guard import register_leave_guard_callbacks

    register_leave_guard_callbacks(app)
# =============================================================================
# End subsystem callback registration
# =============================================================================

# The v23.4.1 Data Library runtime wiring block was DELETED here (bd
# ReEquity-3d0.1). It was 161 lines that reproduced what eight declarative
# lines do: it walked app.layout for any component whose lowercased class
# name contained "tabs", appended a Data Library tab to the first match,
# wrapped app.layout (and a callable app.layout) to re-attach on every
# render, and when the walk missed it appended a
# #data-library-runtime-fallback-section panel to the bottom of the page
# instead of raising - so a Dash class rename or a layout reshape detached
# the tab with no error anywhere.
#
# The tab is now an ordinary dcc.Tab child in app.layout above, and its
# callbacks register through STARTUP_HEALTH.guard("DATA LIBRARY") with every
# other subsystem. Do not reintroduce tree-walking injection for a tab whose
# layout function can simply be called.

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


# The v24.8.3 Quant Dashboard and v24.9.1 Research Loop controls blocks were
# DELETED here: 630 lines of generated code, moved out to
# services/quant_dashboard/{ui,callbacks}.py and
# services/research_loop/{ui,ui_callbacks}.py (bd ReEquity-3d0.1,
# bd ReEquity-0e6, bd ReEquity-68o.1).
#
# They were the working implementation of both screens, which is why they
# could not simply be dropped. Commit 828355c rebuilt the Quant Dashboard
# natively and deleted services/data_catalog/quant_dashboard_ui.py, but the
# rebuild landed here in app.py while the older wrapper in
# services/quant_dashboard/ui.py was left importing the module that commit had
# just removed. That wrapper therefore raised RuntimeError on every call, the
# tab never rendered from the service package, and the live screen was this
# copy - two implementations of one concept, with the working one in the file
# AGENTS.md rule 1 forbids it to be in.
#
# Both blocks attached themselves by walking app.layout: the Quant Dashboard
# searched the tab list for Settings and inserted itself before it, and the
# Research Loop panel searched for a component whose className contained
# "quant-native-page" and spliced itself into that component's children at
# hardcoded index 2. Both tolerated a miss by printing one line - and both
# still recorded STATUS_REGISTERED afterwards, so the startup health report
# read green with the UI absent. The Research Loop panel also called
# _v24_8_3_find_repo_root(), reaching into the other block's private helper.
#
# Both are now ordinary dcc.Tab children declared in the layout above, with
# the Research Loop panel passed to build_quant_dashboard_layout() as an
# explicit argument. A wiring mistake is now an ImportError or a TypeError at
# import time instead of a silent omission at render time.


# bd ReEquity-37j.3. Printed immediately before the __main__ guard so it is the
# last thing a user sees before the server banner. Nothing may follow the guard
# (bd ReEquity-68o.5, pinned by tests/test_app_main_guard_is_last.py), so this
# report is now complete for importers and runners alike — every subsystem has
# already recorded by the time it prints.
STARTUP_HEALTH.print_report()

if __name__ == "__main__":
    app.run(debug=False)

# The "v23.4 Data Library UI Integration" block was DELETED on 2026-11-28,
# bd ReEquity-68o.5.
#
# It was a second, full copy of the Data Library tab injection — 120 lines
# sitting AFTER the __main__ guard above. Because app.run() blocks for the life
# of the server, that placement meant the block ran on `import app` and never
# on `python Live/app.py`: the test suite was asserting against an app with an
# extra integration layer that the user running the app never had.
#
# It was strictly less capable than the v23.4.1 block that remains at ~:349,
# which does everything this one did and also patches app.validation_layout.
# Its only effect was a second register_data_library_callbacks(app) call and
# two more app.layout wrappings, both idempotent — which is why nothing ever
# errored and nothing reported it. STARTUP_HEALTH.duplicates was built to make
# that visible and now comes back empty.
#
# Do not reintroduce code below the __main__ guard, and do not add a third
# Data Library wiring path: AGENTS.md rule 1 forbids appended wiring blocks and
# rule 6 forbids two mechanisms for one concept. Collapsing the surviving
# runtime injection into a declarative tab is bd ReEquity-68o.3.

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