"""Strategy and backtest callbacks for the Watch tab.

Moved out of Live/callbacks.py (bd ReEquity-37j.4): trade analytics, the
strategy examples and help panel, the backtest run and its results panel, and
the strategy script store that feeds the Watch chart overlay.

The strategy callbacks were registered in two places, so there are two
register functions. register_callbacks() in callbacks.py calls each one at the
position its code used to occupy, so the callback registration order is
unchanged.
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
from dash import Input, Output, State, html, dcc, no_update, ctx

from config import DEFAULT_SYMBOL

from callbacks_common import CallbackContext
from ui.chart_theme import REFERENCE_LINE, SIGNED_LINE
from ui.figures import accounting, figure_class, plain, signed

try:
    from core.StrategyFunctionRegistry import get_function_reference_markdown
except Exception:
    def get_function_reference_markdown() -> str:
        return (
            "# Strategy Function Reference\n\n"
            "Function registry could not be imported. "
            "Make sure `Live/core/StrategyFunctionRegistry.py` exists."
        )


def register_strategy_callbacks(app, context: CallbackContext):
    replay_service = context.replay_service
    paper_trading_service = context.paper_trading_service
    paper_state_cache = context.paper_state_cache
    strategy_engine = context.strategy_engine
    backtest_engine = context.backtest_engine
    _paper_current_price_and_time = context.paper_current_price_and_time

    def _strategy_docs_dir() -> Path:
        return Path(__file__).resolve().parent / "docs"

    def _strategy_examples_dir() -> Path:
        return _strategy_docs_dir() / "strategy_examples"

    def _read_strategy_doc_file(path: Path, fallback: str) -> str:
        try:
            if path.exists() and path.is_file():
                return path.read_text(encoding="utf-8")
        except Exception as exc:
            print(f"[STRATEGY DOC READ ERROR] {path}: {exc}", flush=True)

        return fallback

    def _read_strategy_example(example_file: str) -> str:
        safe_name = Path(str(example_file or "ema_crossover.txt")).name
        path = _strategy_examples_dir() / safe_name

        fallback = (
            "fast = ema(close, 9)\n"
            "slow = ema(close, 21)\n\n"
            "plot fast\n"
            "plot slow\n\n"
            "buy when crossover(fast, slow)\n"
            "sell when crossunder(fast, slow)\n"
        )

        return _read_strategy_doc_file(path, fallback).strip()

    @app.callback(
        Output("trade-analytics-content", "children"),
        Input("watch-workspace-tabs", "value"),
        Input("paper-trade-trigger", "data"),
        Input("watch-ui-refresh-trigger", "data"),
        State("watch-symbol-dropdown", "value"),
        State("paper-price-source", "value"),
        State("main-tabs", "value"),
        prevent_initial_call=False,
    )
    def render_trade_analytics_content(
            workspace_tab,
            _paper_trigger,
            _replay_trigger,
            symbol,
            price_source,
            active_tab,
    ):
        if active_tab != "watch":
            return no_update

        if workspace_tab not in ("trade-analytics", None):
            return no_update

        symbol = (symbol or DEFAULT_SYMBOL).upper().strip()
        price_source = str(price_source or "replay").lower().strip()

        if paper_trading_service is None:
            return html.Div("Paper trading service is disabled.", className="paper-empty")

        try:
            positions = paper_trading_service.positions_df()
        except Exception:
            positions = pd.DataFrame()

        try:
            orders = paper_trading_service.orders_df()
        except Exception:
            orders = pd.DataFrame()

        try:
            fills = paper_trading_service.fills_df()
        except Exception:
            fills = pd.DataFrame()

        try:
            price, _timestamp = _paper_current_price_and_time(symbol, price_source)
        except Exception:
            price = None

        try:
            if paper_state_cache is not None:
                prices = {symbol: float(price)} if price is not None else {}
                paper_state_cache.save_from_service(
                    paper_trading_service,
                    prices=prices,
                )
        except Exception as cache_exc:
            print(f"[ANALYTICS CACHE SAVE ERROR] {cache_exc}", flush=True)

        if fills is None:
            fills = pd.DataFrame()

        if positions is None:
            positions = pd.DataFrame()

        if orders is None:
            orders = pd.DataFrame()

        symbol_fills = fills.copy()
        if not symbol_fills.empty and "symbol" in symbol_fills.columns:
            symbol_fills = symbol_fills[
                symbol_fills["symbol"].astype(str).str.upper() == symbol
                ].copy()

        symbol_positions = positions.copy()
        if not symbol_positions.empty and "symbol" in symbol_positions.columns:
            symbol_positions = symbol_positions[
                symbol_positions["symbol"].astype(str).str.upper() == symbol
                ].copy()

        symbol_orders = orders.copy()
        if not symbol_orders.empty and "symbol" in symbol_orders.columns:
            symbol_orders = symbol_orders[
                symbol_orders["symbol"].astype(str).str.upper() == symbol
                ].copy()

        total_fills = int(len(symbol_fills))

        realized_pnl = 0.0
        if not symbol_fills.empty and "realized_pnl" in symbol_fills.columns:
            realized_pnl = float(
                pd.to_numeric(symbol_fills["realized_pnl"], errors="coerce")
                .fillna(0.0)
                .sum()
            )

        buy_count = 0
        sell_count = 0
        side_text = "No fills yet"

        if not symbol_fills.empty and "side" in symbol_fills.columns:
            sides = symbol_fills["side"].astype(str).str.upper()
            buy_count = int((sides == "BUY").sum())
            sell_count = int((sides == "SELL").sum())
            side_text = f"BUY {buy_count} · SELL {sell_count}"

        open_qty = 0.0
        if not symbol_positions.empty and "quantity" in symbol_positions.columns:
            open_qty = float(
                pd.to_numeric(symbol_positions["quantity"], errors="coerce")
                .fillna(0.0)
                .sum()
            )

        position_side = "Flat"
        if open_qty > 0:
            position_side = "Long"
        elif open_qty < 0:
            position_side = "Short"

        pnl_class = figure_class(realized_pnl, extra="analytics-value")

        cards = html.Div(
            className="analytics-card-grid",
            children=[
                html.Div(
                    className="analytics-card",
                    children=[
                        html.Div("Symbol", className="analytics-label"),
                        html.Div(symbol, className="analytics-value"),
                    ],
                ),
                html.Div(
                    className="analytics-card",
                    children=[
                        html.Div("Position", className="analytics-label"),
                        html.Div(
                            f"{position_side} {abs(open_qty):g}",
                            className="analytics-value",
                        ),
                    ],
                ),
                html.Div(
                    className="analytics-card",
                    children=[
                        html.Div("Realized PnL", className="analytics-label"),
                        html.Div(signed(realized_pnl, prefix="$"), className=pnl_class),
                    ],
                ),
                html.Div(
                    className="analytics-card",
                    children=[
                        html.Div("Fills", className="analytics-label"),
                        html.Div(f"{total_fills} · {side_text}", className="analytics-value"),
                    ],
                ),
            ],
        )

        def _build_pnl_chart(fills_df):
            fig = go.Figure()

            fig.update_layout(
                title="Cumulative Realized PnL",
                height=280,
                margin=dict(l=42, r=24, t=50, b=38),
                showlegend=False,
            )

            if fills_df is None or fills_df.empty or "realized_pnl" not in fills_df.columns:
                return dcc.Graph(
                    figure=fig,
                    config={"displayModeBar": False, "responsive": True},
                    className="analytics-pnl-chart",
                )

            df = fills_df.copy()

            time_col = None
            for candidate in ["timestamp", "filled_at", "submitted_at"]:
                if candidate in df.columns:
                    time_col = candidate
                    break

            if time_col is None:
                df["_time"] = range(len(df))
                time_col = "_time"
            else:
                df[time_col] = pd.to_datetime(
                    df[time_col],
                    errors="coerce",
                    format="mixed",
                )
                df = df.dropna(subset=[time_col]).copy()

            if df.empty:
                return dcc.Graph(
                    figure=fig,
                    config={"displayModeBar": False, "responsive": True},
                    className="analytics-pnl-chart",
                )

            df["realized_pnl"] = pd.to_numeric(
                df["realized_pnl"],
                errors="coerce",
            ).fillna(0.0)

            df = df.sort_values(time_col).copy()
            df["cumulative_pnl"] = df["realized_pnl"].cumsum()

            final_pnl = float(df["cumulative_pnl"].iloc[-1])
            line_color = SIGNED_LINE[final_pnl >= 0]

            fig.add_trace(
                go.Scatter(
                    x=df[time_col],
                    y=df["cumulative_pnl"],
                    mode="lines+markers",
                    line=dict(width=3, color=line_color),
                    marker=dict(size=7, color=line_color),
                    name="Cumulative Realized PnL",
                    hovertemplate=(
                        "Time: %{x}<br>"
                        "Cumulative PnL: $%{y:,.2f}"
                        "<extra></extra>"
                    ),
                )
            )

            fig.add_hline(
                y=0,
                line_width=1,
                line_dash="dot",
                line_color=REFERENCE_LINE,
            )

            fig.update_layout(
                title=f"Cumulative Realized PnL: ${final_pnl:,.2f}",
                hovermode="x unified",
            )

            fig.update_xaxes(
                showgrid=True,
            )

            fig.update_yaxes(
                title="PnL $",
                showgrid=True,
                zeroline=False,
            )

            return dcc.Graph(
                figure=fig,
                config={"displayModeBar": False, "responsive": True},
                className="analytics-pnl-chart",
            )

        def _pre_from_df(df, empty_text, max_rows=12):
            if df is None or df.empty:
                return html.Div(empty_text, className="paper-empty")

            view = df.tail(max_rows).copy()

            for col in view.columns:
                col_lower = str(col).lower()
                if col_lower in {"timestamp", "submitted_at", "filled_at"}:
                    try:
                        view[col] = pd.to_datetime(
                            view[col],
                            errors="coerce",
                            format="mixed",
                        ).dt.strftime("%Y-%m-%d %H:%M:%S")
                        view[col] = view[col].fillna("")
                    except Exception:
                        pass

            return html.Pre(
                view.to_string(index=False),
                className="analytics-table",
            )

        return html.Div(
            children=[
                         cards,

                         html.Div("PnL Curve", className="analytics-section-title"),
                         _build_pnl_chart(symbol_fills),

                         html.Div("Open Position", className="analytics-section-title"),
                         _pre_from_df(symbol_positions, "No open position."),

                         html.Div("Recent Orders", className="analytics-section-title"),
                         _pre_from_df(symbol_orders, "No orders yet."),

                         html.Div("Recent Fills", className="analytics-section-title"),
                         _pre_from_df(symbol_fills, "No fills yet."),
                     ]
        )

    def _build_backtest_equity_graph(equity_curve, initial_cash=100000):
        fig = go.Figure()

        fig.update_layout(
            title="Backtest Cumulative PnL",
            height=300,
            margin=dict(l=42, r=24, t=50, b=38),
            showlegend=False,
            hovermode="x unified",
        )

        if equity_curve is not None and not equity_curve.empty and "equity" in equity_curve.columns:
            df = equity_curve.copy()

            df["equity"] = pd.to_numeric(df["equity"], errors="coerce")
            df = df.dropna(subset=["equity"]).copy()

            if not df.empty:
                x_values = df["time"] if "time" in df.columns else df.index
                df["cumulative_pnl"] = df["equity"] - float(initial_cash)

                final_pnl = float(df["cumulative_pnl"].iloc[-1])
                line_color = SIGNED_LINE[final_pnl >= 0]

                fig.add_trace(
                    go.Scatter(
                        x=x_values,
                        y=df["cumulative_pnl"],
                        mode="lines",
                        name="Cumulative PnL",
                        line=dict(width=3, color=line_color),
                        hovertemplate=(
                            "Time: %{x}<br>"
                            "PnL: $%{y:,.2f}"
                            "<extra></extra>"
                        ),
                    )
                )

                fig.add_hline(
                    y=0,
                    line_width=1,
                    line_dash="dot",
                    line_color=REFERENCE_LINE,
                )

                fig.update_layout(
                    title=f"Backtest Cumulative PnL: ${final_pnl:,.2f}",
                )

                fig.update_yaxes(
                    title="PnL $",
                    showgrid=True,
                    zeroline=False,
                )

                fig.update_xaxes(
                    showgrid=True,
                )

        return dcc.Graph(
            figure=fig,
            config={"displayModeBar": False, "responsive": True},
            className="analytics-pnl-chart",
        )

    def _build_backtest_trades_table(trades):
        if not trades:
            return html.Div("No completed trades.", className="paper-empty")

        rows = []

        for trade in trades[-20:]:
            rows.append(
                {
                    "Entry Time": trade.entry_time,
                    "Exit Time": trade.exit_time,
                    "Entry": round(float(trade.entry_price), 4),
                    "Exit": round(float(trade.exit_price), 4),
                    "Qty": int(trade.quantity),
                    "PnL": round(float(trade.pnl), 2),
                    "Return %": round(float(trade.return_pct), 2),
                    "Bars": int(trade.bars_held),
                }
            )

        df = pd.DataFrame(rows)

        return html.Pre(
            df.to_string(index=False),
            className="analytics-table",
        )

    def _build_backtest_results_panel(backtest_result):
        if backtest_result is None:
            return html.Div("No backtest result.", className="paper-empty")

        pnl_class = figure_class(backtest_result.total_pnl, extra="analytics-value")
        return_class = figure_class(backtest_result.total_return_pct, extra="analytics-value")

        cards = html.Div(
            className="analytics-card-grid backtest-card-grid",
            children=[
                html.Div(
                    className="analytics-card",
                    children=[
                        html.Div("Final Equity", className="analytics-label"),
                        html.Div(
                            accounting(backtest_result.final_equity, prefix="$"),
                            className=figure_class(None, extra="analytics-value"),
                        ),
                    ],
                ),
                html.Div(
                    className="analytics-card",
                    children=[
                        html.Div("Total PnL", className="analytics-label"),
                        html.Div(
                            signed(backtest_result.total_pnl, prefix="$"),
                            className=pnl_class,
                        ),
                    ],
                ),
                html.Div(
                    className="analytics-card",
                    children=[
                        html.Div("Return", className="analytics-label"),
                        html.Div(
                            signed(backtest_result.total_return_pct, suffix="%"),
                            className=return_class,
                        ),
                    ],
                ),
                html.Div(
                    className="analytics-card",
                    children=[
                        html.Div("Max Drawdown", className="analytics-label"),
                        html.Div(
                            # Already negative or zero (BackTestEngine
                            # _max_drawdown_pct), so the sign is the value's
                            # own and 0.00% is not painted as a loss.
                            signed(backtest_result.max_drawdown_pct, suffix="%"),
                            className=figure_class(
                                backtest_result.max_drawdown_pct, extra="analytics-value"
                            ),
                        ),
                    ],
                ),
                html.Div(
                    className="analytics-card",
                    children=[
                        html.Div("Trades", className="analytics-label"),
                        html.Div(
                            str(backtest_result.trade_count),
                            className=figure_class(None, extra="analytics-value"),
                        ),
                    ],
                ),
                html.Div(
                    className="analytics-card",
                    children=[
                        html.Div("Win Rate", className="analytics-label"),
                        html.Div(
                            # A win rate has no direction and cannot be
                            # negative: no sign, no parentheses.
                            plain(backtest_result.win_rate_pct, suffix="%"),
                            className=figure_class(None, extra="analytics-value"),
                        ),
                    ],
                ),
            ],
        )

        errors = []

        if backtest_result.errors:
            errors = [
                html.Div("Backtest Notes", className="analytics-section-title"),
                html.Pre(
                    "\n".join(backtest_result.errors),
                    className="analytics-table",
                ),
            ]

        return html.Div(
            children=[
                cards,
                html.Div("Cumulative PnL", className="analytics-section-title"),
                _build_backtest_equity_graph(
                    backtest_result.equity_curve,
                    backtest_result.initial_cash,
                ),
                html.Div("Trades", className="analytics-section-title"),
                _build_backtest_trades_table(backtest_result.trades),
                *errors,
            ]
        )

    def _get_backtest_bars():
        """
        Prefer the full loaded replay dataset for backtests.
        Fall back to visible bars if the replay service does not expose full bars.
        """

        method_names = [
            "all_bars",
            "full_bars",
            "loaded_bars",
            "bars_df",
            "get_all_bars",
            "get_full_bars",
        ]

        for name in method_names:
            obj = getattr(replay_service, name, None)

            if callable(obj):
                try:
                    bars = obj()

                    if bars is not None and not bars.empty:
                        return bars.copy()
                except Exception:
                    pass

        attr_names = [
            "bars",
            "_bars",
            "df",
            "_df",
            "data",
            "_data",
            "replay_bars",
            "_replay_bars",
            "loaded_df",
            "_loaded_df",
        ]

        for name in attr_names:
            try:
                bars = getattr(replay_service, name, None)

                if bars is not None and not bars.empty:
                    return bars.copy()
            except Exception:
                pass

        try:
            visible = replay_service.visible_bars()

            if visible is not None and not visible.empty:
                return visible.copy()
        except Exception:
            pass

        return pd.DataFrame()

    @app.callback(
        Output("strategy-script-input", "value", allow_duplicate=True),
        Output("strategy-status", "children", allow_duplicate=True),
        Input("strategy-insert-example", "n_clicks"),
        State("strategy-example-dropdown", "value"),
        State("main-tabs", "value"),
        prevent_initial_call=True,
    )
    def insert_strategy_example(n_clicks, example_file, active_tab):
        if active_tab != "watch":
            return no_update, no_update

        if not n_clicks:
            return no_update, no_update

        script = _read_strategy_example(example_file)
        safe_name = Path(str(example_file or "")).name

        if safe_name == "ema_supertrend.txt":
            return (
                script,
                (
                    "Inserted EMA + Supertrend planned example. "
                    "This example is documentation only until Strategy Language v0.2 supports "
                    "ta.supertrend, ta.ema, boolean expressions, and comparisons."
                ),
            )

        label = {
            "ema_crossover.txt": "EMA Crossover",
            "sma_fast_test.txt": "Fast SMA Test",
            "rsi_mean_reversion.txt": "RSI Mean Reversion",
        }.get(safe_name, safe_name or "example")

        return script, f"Inserted example: {label}"

    @app.callback(
        Output("strategy-help-content", "children"),
        Input("strategy-show-language-guide", "n_clicks"),
        Input("strategy-show-function-reference", "n_clicks"),
        Input("strategy-example-dropdown", "value"),
        State("main-tabs", "value"),
        prevent_initial_call=False,
    )
    def render_strategy_help_content(
            guide_clicks,
            reference_clicks,
            example_file,
            active_tab,
    ):
        if active_tab != "watch":
            return no_update

        trigger = ctx.triggered_id

        if trigger == "strategy-show-function-reference":
            try:
                markdown_text = get_function_reference_markdown()
            except Exception as exc:
                markdown_text = (
                    "# Function Reference\n\n"
                    "Could not load function registry.\n\n"
                    f"Error: `{exc}`"
                )

            return html.Div(
                className="strategy-help-markdown-card",
                children=[
                    dcc.Markdown(
                        markdown_text,
                        className="strategy-help-markdown",
                    ),
                ],
            )

        if trigger == "strategy-example-dropdown":
            example_text = _read_strategy_example(example_file)

            return html.Div(
                className="strategy-help-markdown-card",
                children=[
                    html.Div("Example Preview", className="analytics-section-title"),
                    html.Pre(
                        example_text,
                        className="strategy-example-preview",
                    ),
                ],
            )

        guide_path = _strategy_docs_dir() / "STRATEGY_LANGUAGE.md"

        guide_text = _read_strategy_doc_file(
            guide_path,
            fallback=(
                "# Strategy Language\n\n"
                "Could not find `Live/docs/STRATEGY_LANGUAGE.md`.\n\n"
                "Supported basic example:\n\n"
                "```text\n"
                "fast = ema(close, 9)\n"
                "slow = ema(close, 21)\n"
                "plot fast\n"
                "plot slow\n"
                "buy when crossover(fast, slow)\n"
                "sell when crossunder(fast, slow)\n"
                "```"
            ),
        )

        return html.Div(
            className="strategy-help-markdown-card",
            children=[
                dcc.Markdown(
                    guide_text,
                    className="strategy-help-markdown",
                ),
            ],
        )

    @app.callback(
        Output("backtest-status", "children"),
        Output("backtest-results-panel", "children"),
        Input("strategy-run-backtest", "n_clicks"),
        State("strategy-script-input", "value"),
        State("backtest-initial-cash", "value"),
        State("backtest-quantity", "value"),
        State("main-tabs", "value"),
        State("watch-symbol-dropdown", "value"),
        prevent_initial_call=True,
    )
    def run_strategy_backtest(
            n_clicks,
            script_text,
            initial_cash,
            quantity,
            active_tab,
            symbol,
    ):
        if active_tab != "watch":
            return no_update, no_update

        script_text = str(script_text or "").strip()
        symbol = (symbol or DEFAULT_SYMBOL).upper().strip()

        if not script_text:
            return (
                "No strategy script entered.",
                html.Div(
                    "Enter a strategy script first.",
                    className="paper-empty",
                ),
            )

        try:
            bars = _get_backtest_bars()

            if bars is None or bars.empty:
                return (
                    "No replay bars available.",
                    html.Div(
                        "Load replay data before running a backtest.",
                        className="paper-empty",
                    ),
                )

            if "time" in bars.columns and not bars.empty:
                print(
                    f"[BACKTEST DATA] using {len(bars):,} bars "
                    f"from {bars['time'].iloc[0]} to {bars['time'].iloc[-1]}",
                    flush=True,
                )
            else:
                print(f"[BACKTEST DATA] using {len(bars):,} bars", flush=True)

            strategy_result = strategy_engine.run(script_text, bars)

            if strategy_result.errors:
                return (
                    "Strategy script has errors.",
                    html.Div(
                        children=[
                            html.Div("Script Errors", className="analytics-section-title"),
                            html.Pre(
                                "\n".join(strategy_result.errors),
                                className="analytics-table",
                            ),
                        ]
                    ),
                )

            if not strategy_result.signals:
                return (
                    f"No strategy signals found for {symbol}. Bars checked: {len(bars):,}.",
                    html.Div(
                        [
                            html.Div("No Signals", className="analytics-section-title"),
                            html.Div(
                                "The script ran, but no buy/sell signals were generated. "
                                "Try a faster crossover like SMA 3 / SMA 8, move replay farther forward, "
                                "or backtest a larger loaded dataset.",
                                className="paper-empty",
                            ),
                        ]
                    ),
                )

            backtest_result = backtest_engine.run(
                bars=bars,
                signals=strategy_result.signals,
                initial_cash=initial_cash or 100000,
                quantity=quantity or 1,
            )

            return (
                (
                    f"Backtest complete for {symbol}. "
                    f"Bars: {len(bars):,} · "
                    f"Signals: {len(strategy_result.signals):,} · "
                    f"Safe order intents: {len(strategy_result.order_intents):,} · "
                    f"Trades: {backtest_result.trade_count:,}"
                ),
                _build_backtest_results_panel(backtest_result),
            )

        except Exception as exc:
            print(f"[BACKTEST ERROR] {exc}", flush=True)
            return (
                f"Backtest error: {exc}",
                html.Div(str(exc), className="paper-empty"),
            )


def register_strategy_script_store_callbacks(app, context: CallbackContext):
    strategy_overlay_service = context.strategy_overlay_service

    @app.callback(
        Output("strategy-script-store", "data"),
        Output("strategy-script-input", "value"),
        Output("strategy-status", "children"),
        Input("strategy-run", "n_clicks"),
        Input("strategy-clear", "n_clicks"),
        Input("main-autolab-paper-review-store", "data"),
        State("strategy-script-input", "value"),
        State("strategy-script-store", "data"),
        State("main-tabs", "value"),
        prevent_initial_call=False,
    )
    def update_strategy_script_store(
            run_clicks,
            clear_clicks,
            review_state,
            script_text,
            current_store,
            active_tab,
    ):
        trigger = ctx.triggered_id
        current_store = dict(current_store or {})
        nonce = int(current_store.get("nonce", 0)) + 1

        if trigger == "main-autolab-paper-review-store" or trigger is None:
            try:
                synced_store = strategy_overlay_service.sync_review_store(
                    review_state,
                    current_store,
                )
            except Exception as exc:
                return no_update, no_update, f"Auto Lab strategy overlay failed: {exc}"

            if synced_store is None:
                return no_update, no_update, no_update
            if synced_store.get("enabled"):
                return (
                    synced_store,
                    synced_store.get("script", ""),
                    (
                        f"Auto Lab overlay loaded: {synced_store.get('symbol')} / "
                        f"{synced_store.get('candidate_id')}. Indicators, signals, and safe "
                        "order intents are review-only; no orders are submitted."
                    ),
                )
            return synced_store, "", "Auto Lab strategy overlay removed."

        if active_tab != "watch":
            return no_update, no_update, no_update

        if trigger == "strategy-clear":
            return (
                {
                    "script": "",
                    "enabled": False,
                    "nonce": nonce,
                    "source": "strategy_lab_manual",
                },
                "",
                "Strategy cleared.",
            )

        if trigger == "strategy-run":
            script_text = str(script_text or "").strip()

            if not script_text:
                return (
                    {
                        "script": "",
                        "enabled": False,
                        "nonce": nonce,
                        "source": "strategy_lab_manual",
                    },
                    script_text,
                    "No strategy script entered.",
                )

            return (
                {
                    "script": script_text,
                    "enabled": True,
                    "nonce": nonce,
                    "source": "strategy_lab_manual",
                },
                script_text,
                "Strategy script loaded. Indicators will draw on the Watch chart.",
            )

        return no_update, no_update, no_update
