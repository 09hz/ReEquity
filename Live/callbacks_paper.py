"""Paper-trading callbacks for the Watch tab.

Moved out of Live/callbacks.py (bd ReEquity-37j.4): short-trade buttons,
manual paper trades, the live-source warning, the active paper review and the
paper panels, plus the trade markers the Watch chart draws from paper fills.
register_callbacks() in callbacks.py calls register_paper_callbacks() at the
position this code used to occupy, so the callback registration order is
unchanged.
"""
from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go
from dash import Input, Output, State, html, no_update, ctx

from config import DEFAULT_SYMBOL
from core.RiskGuard import TradeIntent

from callbacks_common import CallbackContext, _is_today_or_latest_replay_date
from ui.chart_theme import SIGNED_LINE, TOKENS
from ui.figures import accounting, figure_class


def register_paper_callbacks(app, context: CallbackContext):
    paper_trading_service = context.paper_trading_service
    paper_state_cache = context.paper_state_cache
    _paper_current_price_and_time = context.paper_current_price_and_time

    # ------------------------------------------------------------
    # Paper trading
    # ------------------------------------------------------------
    @app.callback(
        Output("paper-short-buy", "className"),
        Output("paper-short-sell", "className"),
        Input("paper-position-mode", "value"),
        State("main-tabs", "value"),
        prevent_initial_call=False,
    )
    def toggle_short_trade_buttons(position_mode, active_tab):
        if active_tab != "watch":
            return no_update, no_update

        allow_short = str(position_mode or "long_only") == "allow_shorts"

        if allow_short:
            return (
                "paper-btn paper-short-btn",
                "paper-btn paper-short-btn",
            )

        return (
            "paper-btn paper-short-btn hidden",
            "paper-btn paper-short-btn hidden",
        )

    @app.callback(
        Output("paper-trade-status", "children"),
        Output("paper-trade-trigger", "data"),
        Input("paper-buy", "n_clicks"),
        Input("paper-sell", "n_clicks"),
        Input("paper-short-buy", "n_clicks"),
        Input("paper-short-sell", "n_clicks"),
        Input("paper-apply-cash", "n_clicks"),
        Input("paper-reset", "n_clicks"),
        State("paper-order-qty", "value"),
        State("paper-starting-cash", "value"),
        State("watch-symbol-dropdown", "value"),
        State("paper-price-source", "value"),
        State("paper-position-mode", "value"),
        State("replay-date", "date"),
        State("paper-trade-trigger", "data"),
        State("main-tabs", "value"),
        prevent_initial_call=True,
    )
    def handle_manual_paper_trade(
            buy_clicks,
            sell_clicks,
            short_buy_clicks,
            short_sell_clicks,
            apply_cash_clicks,
            reset_clicks,
            quantity,
            starting_cash,
            symbol,
            price_source,
            position_mode,
            replay_date,
            paper_trigger,
            active_tab,
    ):
        if active_tab != "watch":
            return no_update, no_update

        if paper_trading_service is None:
            return "Paper trading service is not enabled.", no_update

        trigger = ctx.triggered_id
        paper_trigger = int(paper_trigger or 0)

        try:
            if trigger == "paper-apply-cash":
                applied_cash = paper_trading_service.set_starting_cash(starting_cash)

                try:
                    if paper_state_cache is not None:
                        paper_state_cache.clear()
                        paper_state_cache.save_from_service(paper_trading_service)
                except Exception as cache_exc:
                    print(f"[PAPER CACHE RESET ERROR] {cache_exc}", flush=True)

                return (
                    f"Paper account reset with starting cash ${applied_cash:,.2f}.",
                    paper_trigger + 1,
                )

            if trigger == "paper-reset":
                paper_trading_service.reset()

                try:
                    if paper_state_cache is not None:
                        paper_state_cache.clear()
                        paper_state_cache.save_from_service(paper_trading_service)
                except Exception as cache_exc:
                    print(f"[PAPER CACHE RESET ERROR] {cache_exc}", flush=True)

                return "Paper account reset to starting cash.", paper_trigger + 1

            symbol = (symbol or DEFAULT_SYMBOL).upper().strip()

            try:
                quantity = float(quantity or 0)
            except Exception:
                return "Quantity must be numeric.", no_update

            if quantity <= 0:
                return "Quantity must be greater than zero.", no_update

            allow_short = str(position_mode or "long_only") == "allow_shorts"

            last_price, timestamp, source_label = _paper_current_price_and_time(
                symbol,
                source=price_source,
                replay_date=replay_date,
            )

            if last_price is None:
                return f"No price available from {source_label} for {symbol}.", no_update

            if trigger == "paper-buy":
                intent = TradeIntent(
                    symbol=symbol,
                    side="BUY",
                    quantity=quantity,
                    order_type="MARKET",
                    reason="Manual paper buy",
                    source=f"manual:{source_label}",
                )

            elif trigger == "paper-sell":
                intent = TradeIntent(
                    symbol=symbol,
                    side="SELL",
                    quantity=quantity,
                    order_type="MARKET",
                    reason="Manual paper sell",
                    source=f"manual:{source_label}",
                )

            elif trigger == "paper-short-sell":
                if not allow_short:
                    return "Short selling is disabled. Select Allow Shorts first.", no_update

                intent = TradeIntent(
                    symbol=symbol,
                    side="SELL",
                    quantity=quantity,
                    order_type="MARKET",
                    reason="Manual short sell",
                    source=f"manual_short:{source_label}",
                )

            elif trigger == "paper-short-buy":
                if not allow_short:
                    return "Short buying/covering is disabled. Select Allow Shorts first.", no_update

                intent = TradeIntent(
                    symbol=symbol,
                    side="BUY",
                    quantity=quantity,
                    order_type="MARKET",
                    reason="Manual short cover",
                    source=f"manual_short_cover:{source_label}",
                )

            else:
                return no_update, no_update

            print(
                f"[PAPER TRADE DEBUG] symbol={symbol} side={intent.side} "
                f"qty={quantity} price_source={price_source} "
                f"position_mode={position_mode} allow_short={allow_short}",
                flush=True,
            )

            decision, order = paper_trading_service.submit_intent(
                intent=intent,
                last_price=last_price,
                timestamp=timestamp,
                mode="simulated",
                allow_short=allow_short,
            )

            try:
                if paper_state_cache is not None:
                    paper_state_cache.save_from_service(
                        paper_trading_service,
                        prices={symbol: float(last_price)},
                    )
            except Exception as cache_exc:
                print(f"[PAPER CACHE SAVE ERROR] {cache_exc}", flush=True)


            if not decision.approved:
                return f"Risk rejected: {decision.message}", paper_trigger + 1

            if order is None:
                return "Order was approved but no order object was returned.", paper_trigger + 1

            fill_text = (
                f"{order.side} {order.quantity:g} {order.symbol} "
                f"@ {order.fill_price:,.2f}"
                if order.fill_price is not None
                else f"{order.side} {order.quantity:g} {order.symbol}"
            )

            mode_label = "Shorts allowed" if allow_short else "Long only"

            return (
                f"Paper order {order.status}: {fill_text} via {source_label} · {mode_label}",
                paper_trigger + 1,
            )

        except Exception as exc:
            print(f"[PAPER TRADE ERROR] {exc}", flush=True)
            return f"Paper trade error: {exc}", paper_trigger + 1

    def _paper_df_view(df, empty_message: str, max_rows: int = 8):
        if df is None or df.empty:
            return html.Div(empty_message, className="paper-empty")

        view = df.tail(max_rows).copy()

        datetime_cols = {
            "submitted_at",
            "filled_at",
            "timestamp",
        }

        for col in view.columns:
            col_lower = str(col).lower()

            if col_lower in datetime_cols:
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
            className="paper-table",
        )

    @app.callback(
        Output("paper-trade-status", "children", allow_duplicate=True),
        Input("paper-price-source", "value"),
        Input("replay-date", "date"),
        State("main-tabs", "value"),
        prevent_initial_call=True,
    )
    def warn_live_source_for_historical_date(price_source, replay_date, active_tab):
        if active_tab != "watch":
            return no_update

        if price_source == "live" and not _is_today_or_latest_replay_date(replay_date):
            return "Live Market paper trading is only available for today's date or latest mode."

        if price_source == "live":
            return "Live Market paper trading enabled for today's/current data."

        return "Replay Cursor paper trading enabled."

    @app.callback(
        Output("paper-active-review-status", "children"),
        Input("main-autolab-paper-review-store", "data"),
        Input("strategy-script-store", "data"),
        Input("paper-trade-trigger", "data"),
        Input("watch-ui-refresh-trigger", "data"),
        State("paper-price-source", "value"),
        State("replay-date", "date"),
        State("main-tabs", "value"),
        prevent_initial_call=False,
    )
    def render_active_paper_review(
        review_store,
        strategy_store,
        _paper_trigger,
        _watch_refresh,
        price_source,
        replay_date,
        active_tab,
    ):
        if active_tab != "watch":
            return no_update
        if paper_trading_service is None:
            return "Auto Lab paper review is unavailable because Paper Trading is disabled."

        status = paper_trading_service.review_status()
        if status.get("review_status") != "active_paper_review":
            return "Auto Lab paper review is inactive. Normal manual paper trading limits apply."

        symbol = str(status.get("symbol") or "").upper().strip()
        try:
            price, price_timestamp, _source_label = _paper_current_price_and_time(
                symbol,
                source=price_source,
                replay_date=replay_date,
            )
            if price is not None:
                status = paper_trading_service.review_status(
                    {symbol: float(price)},
                    timestamp=price_timestamp,
                )
        except Exception:
            pass

        policy = status.get("risk_policy") or {}
        daily_loss = float(status.get("daily_loss_pct") or 0.0)
        drawdown = float(status.get("drawdown_pct") or 0.0)
        orders_today = int(status.get("orders_today") or 0)
        lock_reasons = []
        if daily_loss >= float(policy.get("max_daily_loss_pct") or 0.0):
            lock_reasons.append("daily-loss lock")
        if drawdown >= float(policy.get("max_drawdown_pct") or 0.0):
            lock_reasons.append("drawdown lock")
        if orders_today >= int(policy.get("max_orders_per_day") or 0):
            lock_reasons.append("order-count lock")
        lock_text = ", ".join(lock_reasons) if lock_reasons else "new entries available within limits"
        strategy_store = dict(strategy_store or {})
        overlay_active = (
            strategy_store.get("source") == "auto_lab_paper_review"
            and bool(strategy_store.get("enabled"))
            and strategy_store.get("candidate_id") == status.get("candidate_id")
            and str(strategy_store.get("symbol") or "").upper() == symbol
        )
        overlay_text = "Watch overlay active" if overlay_active else "Watch overlay replaced or disabled"

        return (
            f"AUTO LAB REVIEW ACTIVE | {symbol} | {status.get('candidate_id')} | "
            f"daily loss {daily_loss:.2f}/{float(policy.get('max_daily_loss_pct') or 0):.2f}% | "
            f"drawdown {drawdown:.2f}/{float(policy.get('max_drawdown_pct') or 0):.2f}% | "
            f"orders {orders_today}/{int(policy.get('max_orders_per_day') or 0)} | "
            f"position cap {float(policy.get('max_position_pct') or 0):.2f}% | {lock_text} | {overlay_text}. "
            "Orders remain manual; exits stay available under a lock."
        )


    @app.callback(
        Output("paper-summary-panel", "children"),
        Output("paper-positions-panel", "children"),
        Output("paper-orders-panel", "children"),
        Output("paper-fills-panel", "children"),
        Input("paper-trade-trigger", "data"),
        Input("watch-ui-refresh-trigger", "data"),
        Input("ui-interval", "n_intervals"),
        State("watch-symbol-dropdown", "value"),
        State("paper-price-source", "value"),
        State("replay-date", "date"),
        State("main-tabs", "value"),
        prevent_initial_call=False,
    )
    def render_paper_trading_panels(
            _paper_trigger,
            _replay_trigger,
            _ui_n,
            symbol,
            price_source,
            replay_date,
            active_tab,
    ):

        if active_tab != "watch":
            return no_update, no_update, no_update, no_update

        trigger_id = ctx.triggered_id
        replay_source = str(price_source or "replay").lower().strip()

        if trigger_id == "ui-interval" and replay_source != "live":
            return no_update, no_update, no_update, no_update

        if paper_trading_service is None:
            disabled = html.Div("Paper trading service is disabled.", className="paper-empty")
            return disabled, disabled, disabled, disabled

        symbol = (symbol or DEFAULT_SYMBOL).upper().strip()

        prices = {}
        try:
            price, _timestamp, _source_label = _paper_current_price_and_time(
                symbol,
                source=price_source,
                replay_date=replay_date,
            )

            if price is not None:
                prices[symbol] = float(price)
        except Exception:
            pass

        summary = paper_trading_service.summary(prices=prices)

        summary_cards = html.Div(
            className="paper-summary-cards",
            children=[
                html.Div(
                    className="paper-summary-card",
                    children=[
                        html.Div("Starting Cash", className="paper-summary-label"),
                        html.Div(
                            accounting(summary.get("starting_cash", 0), prefix="$"),
                            # A balance is not a gain: no sign colour, only
                            # the figure alignment (bd ReEquity-3d0.8).
                            className=figure_class(None, extra="paper-summary-value"),
                        ),
                    ],
                ),
                html.Div(
                    className="paper-summary-card",
                    children=[
                        html.Div("Cash", className="paper-summary-label"),
                        html.Div(
                            accounting(summary.get("cash", 0), prefix="$"),
                            # A balance is not a gain: no sign colour, only
                            # the figure alignment (bd ReEquity-3d0.8).
                            className=figure_class(None, extra="paper-summary-value"),
                        ),
                    ],
                ),
                html.Div(
                    className="paper-summary-card",
                    children=[
                        html.Div("Equity", className="paper-summary-label"),
                        html.Div(
                            accounting(summary.get("equity", 0), prefix="$"),
                            # A balance is not a gain: no sign colour, only
                            # the figure alignment (bd ReEquity-3d0.8).
                            className=figure_class(None, extra="paper-summary-value"),
                        ),
                    ],
                ),
                html.Div(
                    className="paper-summary-card",
                    children=[
                        html.Div("Open Positions", className="paper-summary-label"),
                        html.Div(
                            f"{summary.get('open_positions', 0)}",
                            className=figure_class(None, extra="paper-summary-value"),
                        ),
                    ],
                ),
                html.Div(
                    className="paper-summary-card",
                    children=[
                        html.Div("Orders / Fills", className="paper-summary-label"),
                        html.Div(
                            f"{summary.get('orders', 0)} / {summary.get('fills', 0)}",
                            className="paper-summary-value",
                        ),
                    ],
                ),
            ],
        )

        positions = _paper_df_view(
            paper_trading_service.positions_df(),
            "No open positions.",
        )

        orders = _paper_df_view(
            paper_trading_service.orders_df(),
            "No orders yet.",
        )

        fills = _paper_df_view(
            paper_trading_service.fills_df(),
            "No fills yet.",
        )


        return summary_cards, positions, orders, fills


def _add_trade_markers_to_fig(fig, bars, fills_df):
    """
    Add paper-trade fill markers to a candlestick chart.

    v1G fix:
    - Supports timestamp, filled_at, submitted_at, or time columns.
    - Does not require order_id.
    - Works on resampled chart bars by mapping each fill to the current
      chart candle with merge_asof instead of exact minute equality.
    """
    if bars is None or bars.empty:
        return fig

    if fills_df is None or fills_df.empty:
        return fig

    fills = fills_df.copy()

    if "side" not in fills.columns or "price" not in fills.columns:
        return fig

    if "quantity" not in fills.columns:
        fills["quantity"] = 1

    time_col = None
    for candidate in ("timestamp", "filled_at", "submitted_at", "time"):
        if candidate in fills.columns:
            time_col = candidate
            break

    if time_col is None:
        return fig

    df_bars = bars.copy()

    if "time" not in df_bars.columns:
        return fig

    df_bars["bar_time"] = pd.to_datetime(
        df_bars["time"],
        errors="coerce",
        format="mixed",
    )

    for col in ("high", "low", "close"):
        if col not in df_bars.columns:
            return fig
        df_bars[col] = pd.to_numeric(df_bars[col], errors="coerce")

    df_bars = (
        df_bars
        .dropna(subset=["bar_time", "high", "low", "close"])
        .sort_values("bar_time")
        .reset_index(drop=True)
    )

    if df_bars.empty:
        return fig

    fills["_fill_time"] = pd.to_datetime(
        fills[time_col],
        errors="coerce",
        format="mixed",
    )

    fills["price"] = pd.to_numeric(fills["price"], errors="coerce")
    fills["quantity"] = pd.to_numeric(fills["quantity"], errors="coerce").fillna(0)

    fills = (
        fills
        .dropna(subset=["_fill_time", "price"])
        .sort_values("_fill_time")
        .reset_index(drop=True)
    )

    if fills.empty:
        return fig

    try:
        bar_steps = df_bars["bar_time"].diff().dropna()
        if not bar_steps.empty:
            median_step = bar_steps.median()
            tolerance = max(median_step * 2, pd.Timedelta(minutes=2))
        else:
            tolerance = pd.Timedelta(minutes=2)
    except Exception:
        tolerance = pd.Timedelta(minutes=2)

    try:
        merged = pd.merge_asof(
            fills,
            df_bars[["bar_time", "high", "low", "close"]],
            left_on="_fill_time",
            right_on="bar_time",
            direction="backward",
            tolerance=tolerance,
        )
    except Exception as marker_merge_exc:
        print(f"[WATCH TRADE MARKER MERGE ERROR] {marker_merge_exc}", flush=True)
        return fig

    merged = merged.dropna(subset=["bar_time", "high", "low", "close"]).copy()

    if merged.empty:
        return fig

    if "order_id" not in merged.columns:
        merged["order_id"] = range(1, len(merged) + 1)

    grouped_rows = []

    for (bar_time, side), group in merged.groupby(["bar_time", "side"]):
        side = str(side).upper().strip()

        if side not in {"BUY", "SELL"}:
            continue

        total_qty = float(group["quantity"].sum())
        if total_qty <= 0:
            continue

        try:
            avg_price = float((group["price"] * group["quantity"]).sum() / total_qty)
        except Exception:
            avg_price = float(group["price"].iloc[-1])

        order_ids = ", ".join(str(x) for x in group["order_id"].tolist())
        count = len(group)

        high = float(group["high"].iloc[0])
        low = float(group["low"].iloc[0])
        close = float(group["close"].iloc[0])

        candle_range = max(high - low, abs(close) * 0.002, 0.01)
        offset = candle_range * 0.45

        if side == "BUY":
            y = high + offset
            marker_symbol = "triangle-up"
            label = f"BUY x{count}" if count > 1 else "BUY"
            text_position = "top center"
        else:
            y = low - offset
            marker_symbol = "triangle-down"
            label = f"SELL x{count}" if count > 1 else "SELL"
            text_position = "bottom center"

        realized = 0.0
        if "realized_pnl" in group.columns:
            realized = float(
                pd.to_numeric(group["realized_pnl"], errors="coerce")
                .fillna(0)
                .sum()
            )

        sources = []
        if "source" in group.columns:
            sources = [
                str(s)
                for s in group["source"].dropna().tolist()
                if str(s).strip()
            ]

        reasons = []
        if "reason" in group.columns:
            reasons = [
                str(r)
                for r in group["reason"].dropna().tolist()
                if str(r).strip()
            ]

        hover = (
            f"<b>{label}</b><br>"
            f"Fill time: {group['_fill_time'].iloc[-1]}<br>"
            f"Chart candle: {bar_time}<br>"
            f"Orders: {order_ids}<br>"
            f"Quantity: {total_qty:g}<br>"
            f"Avg Fill: ${avg_price:,.2f}<br>"
            f"Realized PnL: ${realized:,.2f}<br>"
            f"Source: {', '.join(sorted(set(sources))) if sources else 'manual'}<br>"
            f"Reason: {' | '.join(reasons) if reasons else '--'}"
        )

        grouped_rows.append(
            {
                "time": bar_time,
                "side": side,
                "y": y,
                "symbol": marker_symbol,
                "label": label,
                "hover": hover,
                "textposition": text_position,
            }
        )

    if not grouped_rows:
        return fig

    marker_df = pd.DataFrame(grouped_rows)

    buys = marker_df[marker_df["side"] == "BUY"]
    sells = marker_df[marker_df["side"] == "SELL"]

    if not buys.empty:
        fig.add_trace(
            go.Scatter(
                x=buys["time"],
                y=buys["y"],
                mode="markers+text",
                marker=dict(
                    symbol="triangle-up",
                    size=16,
                    color=SIGNED_LINE[True],
                    line=dict(width=1, color=TOKENS["--ink"]),
                ),
                text=buys["label"],
                textposition="top center",
                hovertext=buys["hover"],
                hoverinfo="text",
                name="Paper Buys",
            )
        )

    if not sells.empty:
        fig.add_trace(
            go.Scatter(
                x=sells["time"],
                y=sells["y"],
                mode="markers+text",
                marker=dict(
                    symbol="triangle-down",
                    size=16,
                    color=SIGNED_LINE[False],
                    line=dict(width=1, color=TOKENS["--ink"]),
                ),
                text=sells["label"],
                textposition="bottom center",
                hovertext=sells["hover"],
                hoverinfo="text",
                name="Paper Sells",
            )
        )

    return fig
