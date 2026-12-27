"""Watch replay callbacks: loading, range jobs, controls, clock, slider sync.

Moved out of Live/callbacks.py (bd ReEquity-37j.4): the clientside loading
overlay and load request, the single-day and stitched-range replay loader, the
background range-job poll and cancel, replay speed, Play/Pause/Step/Rewind,
the slider seek, the replay clock, the buffered Watch UI refresh and the
replay slider sync.

These callbacks were registered in two places, with strategy, dashboard and
watch callbacks between them, so there are two register functions.
register_callbacks() in callbacks.py calls each one at the position its code
used to occupy, so the callback registration order is unchanged.
"""
from __future__ import annotations

import time

import pandas as pd
from dash import Input, Output, State, no_update, ctx

from config import DEFAULT_SYMBOL

from callbacks_common import (
    CallbackContext,
    WATCH_UI_REFRESH_MIN_SECONDS,
    _replay_background_range_jobs_enabled,
    _replay_job_cancel_pending_view,
    _replay_job_display_percent,
    _replay_job_progress_children,
    _replay_job_snapshot_to_store,
)


def register_replay_callbacks(app, context: CallbackContext):
    """Replay loading, range jobs, speed, controls, slider seek, clock, UI refresh buffer."""
    replay_service = context.replay_service

    def _trading_days_between(start_date, end_date):
        start = pd.to_datetime(start_date, errors="coerce")
        end = pd.to_datetime(end_date, errors="coerce")

        if pd.isna(start) or pd.isna(end):
            return []

        if end < start:
            start, end = end, start

        days = []
        current = start.normalize()

        while current <= end.normalize():
            if int(current.weekday()) < 5:
                days.append(current.date().isoformat())

            current = current + pd.Timedelta(days=1)

        return days

    # ------------------------------------------------------------
    # Watch replay loading/control/clock
    # ------------------------------------------------------------
    app.clientside_callback(
        """
        function(activeTab, symbol, replayDate, loadRangeClicks, replayEndDate, timeframe, currentRequest) {
            if (activeTab !== "watch") {
                return [
                    dash_clientside.no_update,
                    dash_clientside.no_update
                ];
            }

            const ctx = dash_clientside.callback_context;
            let trigger = null;

            if (ctx && ctx.triggered && ctx.triggered.length > 0) {
                trigger = ctx.triggered[0].prop_id.split(".")[0];
            }

            // The interval dropdown is intentionally a State, not an Input.
            // Changing interval should redraw/resample the chart, not reload IB data.
            const req = currentRequest || {};
            const nonce = (req.nonce || 0) + 1;
            const mode = trigger === "replay-load-range" ? "range" : "single";

            return [
                "watch-loading-overlay",
                {
                    nonce: nonce,
                    symbol: symbol || "MSFT",
                    replay_date: replayDate || null,
                    replay_end_date: replayEndDate || replayDate || null,
                    timeframe: timeframe || "1 min",
                    load_mode: mode
                }
            ];
        }
        """,
        Output("watch-loading-overlay", "className", allow_duplicate=True),
        Output("watch-load-request", "data", allow_duplicate=True),
        Input("main-tabs", "value"),
        Input("watch-symbol-dropdown", "value"),
        Input("replay-date", "date"),
        Input("replay-load-range", "n_clicks"),
        State("replay-end-date", "date"),
        State("watch-timeframe-dropdown", "value"),
        State("watch-load-request", "data"),
        prevent_initial_call=True,
    )

    # ------------------------------------------------------------------
    # WATCH REPLAY SERVER LOADER - SINGLE DAY + STITCHED DATE RANGE
    # ------------------------------------------------------------------
    # Replace your current load_watch_symbol_from_request callback with this
    # version. Its outputs match the 5-output callback you pasted.


    @app.callback(
        Output("watch-status", "children", allow_duplicate=True),
        Output("replay-slider", "max", allow_duplicate=True),
        Output("replay-slider", "value", allow_duplicate=True),
        Output("watch-loading-overlay", "className", allow_duplicate=True),
        Output("replay-render-trigger", "data", allow_duplicate=True),
        Output("replay-range-job-store", "data", allow_duplicate=True),
        Input("watch-load-request", "data"),
        State("replay-speed", "value"),
        State("main-tabs", "value"),
        State("replay-render-trigger", "data"),
        prevent_initial_call=True,
    )
    def load_watch_symbol_from_request(load_request, replay_speed, active_tab, render_trigger):
        if active_tab != "watch":
            return no_update, no_update, no_update, no_update, no_update, no_update

        if not load_request:
            return no_update, no_update, no_update, no_update, no_update, no_update

        symbol = (load_request.get("symbol") or DEFAULT_SYMBOL).upper().strip()
        replay_date = load_request.get("replay_date")
        replay_end_date = load_request.get("replay_end_date") or replay_date

        try:
            from services.replay.timeframe_routing import normalize_replay_timeframe

            display_timeframe = normalize_replay_timeframe(load_request.get("timeframe") or "1 min")
        except Exception:
            display_timeframe = str(load_request.get("timeframe") or "1 min").strip() or "1 min"

        load_mode = load_request.get("load_mode") or "single"

        try:
            print(
                f"[WATCH LOAD REQUEST] symbol={symbol} timeframe={display_timeframe} "
                f"load_mode={load_mode} start={replay_date} end={replay_end_date}",
                flush=True,
            )
        except Exception:
            pass

        if str(load_mode or "").lower().strip() == "range":
            replay_range_decision = None
            try:
                from services.replay.range_safety import (
                    format_replay_range_decision,
                    validate_interactive_replay_range,
                )

                replay_range_decision = validate_interactive_replay_range(
                    symbol=symbol,
                    timeframe=display_timeframe,
                    start_date=replay_date,
                    end_date=replay_end_date,
                    load_mode=load_mode,
                )
            except Exception as guard_exc:
                print(f"[REPLAY RANGE GUARD ERROR] {guard_exc}", flush=True)
                replay_range_decision = None

            if replay_range_decision is not None:
                print(f"[REPLAY RANGE GUARD] {replay_range_decision.message}", flush=True)

            if replay_range_decision is not None and not replay_range_decision.allowed:
                return (
                    format_replay_range_decision(replay_range_decision),
                    no_update,
                    no_update,
                    "watch-loading-overlay hidden",
                    render_trigger or 0,
                    None,
                )

        try:
            if load_mode == "range":
                trading_days = _trading_days_between(replay_date, replay_end_date)

                if not trading_days:
                    render_trigger = int(render_trigger or 0) + 1
                    return (
                        "No weekday trading days found in selected replay range.",
                        100,
                        1,
                        "watch-loading-overlay hidden",
                        render_trigger,
                        None,
                    )

                if _replay_background_range_jobs_enabled():
                    try:
                        from services.replay.range_job_manager import get_replay_range_job_manager

                        manager = get_replay_range_job_manager()
                        active_jobs = manager.active_jobs()
                        if active_jobs:
                            snapshot = active_jobs[0]
                            store = _replay_job_snapshot_to_store(snapshot)
                            active_req = snapshot.request
                            percent = _replay_job_display_percent(snapshot)
                            percent_text = "" if percent is None else f" · {percent:.0f}%"
                            print(
                                f"[REPLAY RANGE JOB ACTIVE] job_id={snapshot.job_id} "
                                f"symbol={active_req.symbol} timeframe={active_req.timeframe} "
                                f"start={active_req.start_date} end={active_req.end_date}",
                                flush=True,
                            )
                            return (
                                (
                                    f"Replay range job already running for {active_req.symbol} "
                                    f"{active_req.start_date} -> {active_req.end_date} "
                                    f"({active_req.timeframe}){percent_text}."
                                ),
                                no_update,
                                no_update,
                                "watch-loading-overlay",
                                render_trigger or 0,
                                store,
                            )

                        snapshot = manager.start_for_replay_service(
                            replay_service=replay_service,
                            symbol=symbol,
                            timeframe=display_timeframe,
                            start_date=replay_date,
                            end_date=replay_end_date,
                            speed=replay_speed or 1,
                            force_refresh=False,
                            metadata={
                                "source": "watch",
                                "trading_days": len(trading_days),
                            },
                        )
                        store = _replay_job_snapshot_to_store(snapshot)
                        print(
                            f"[REPLAY RANGE JOB STARTED] job_id={snapshot.job_id} "
                            f"symbol={symbol} timeframe={display_timeframe} "
                            f"start={replay_date} end={replay_end_date}",
                            flush=True,
                        )
                        return (
                            (
                                f"Started background replay range load for {symbol} "
                                f"{replay_date} → {replay_end_date} · "
                                f"{len(trading_days)} trading day(s) · {display_timeframe}."
                            ),
                            no_update,
                            no_update,
                            "watch-loading-overlay",
                            render_trigger or 0,
                            store,
                        )
                    except Exception as job_exc:
                        print(f"[REPLAY RANGE JOB START ERROR] {job_exc}", flush=True)
                        return (
                            f"Could not start background replay range job: {job_exc}",
                            no_update,
                            no_update,
                            "watch-loading-overlay hidden",
                            render_trigger or 0,
                            None,
                        )

                stitched = replay_service.load_date_range(
                    symbol=symbol,
                    start_date=replay_date,
                    end_date=replay_end_date,
                    timeframe=display_timeframe,
                    speed=replay_speed or 1,
                )

                info = replay_service.info()
                max_idx = max(1, int(info.get("max_index", len(stitched))))
                idx = max(1, int(info.get("current_index", 1)))
                render_trigger = int(render_trigger or 0) + 1

                return (
                    (
                        f"Loaded {symbol} replay range {replay_date} → {replay_end_date} · "
                        f"{len(trading_days)} trading day(s) · {len(stitched):,} bars · "
                        f"display {display_timeframe}."
                    ),
                    max_idx,
                    idx,
                    "watch-loading-overlay hidden",
                    render_trigger,
                    None,
                )

            status, info = replay_service.load_replay(
                symbol=symbol,
                timeframe=display_timeframe,
                replay_date=replay_date,
                speed=replay_speed or 1,
            )

            max_idx = max(1, int(info.get("max_index", 1)))
            idx = max(1, int(info.get("current_index", 1)))
            render_trigger = int(render_trigger or 0) + 1

            return (
                f"{status} · display {display_timeframe}",
                max_idx,
                idx,
                "watch-loading-overlay hidden",
                render_trigger,
                None,
            )

        except Exception as exc:
            print(f"[REPLAY LOAD ERROR] {exc}", flush=True)
            render_trigger = int(render_trigger or 0) + 1

            return (
                f"Replay load error: {exc}",
                100,
                1,
                "watch-loading-overlay hidden",
                render_trigger,
                None,
            )


    @app.callback(
        Output("watch-status", "children", allow_duplicate=True),
        Output("watch-loading-overlay", "className", allow_duplicate=True),
        Output("replay-slider", "max", allow_duplicate=True),
        Output("replay-slider", "value", allow_duplicate=True),
        Output("replay-render-trigger", "data", allow_duplicate=True),
        Output("replay-range-job-store", "data", allow_duplicate=True),
        Output("replay-range-progress", "children"),
        Output("replay-range-cancel", "disabled"),
        Input("ui-interval", "n_intervals"),
        Input("replay-range-cancel", "n_clicks"),
        State("replay-range-job-store", "data"),
        State("main-tabs", "value"),
        State("replay-render-trigger", "data"),
        prevent_initial_call=True,
    )
    def poll_replay_range_job(_ui_n, _cancel_clicks, job_store, active_tab, render_trigger):
        if active_tab != "watch":
            return (
                no_update,
                no_update,
                no_update,
                no_update,
                no_update,
                no_update,
                no_update,
                no_update,
            )

        # The handle may be missing even though a job is running: the tab was
        # closed or reloaded mid-load and the worker thread kept going. The
        # manager is asked what to follow, so a reopened tab reattaches to the
        # running job instead of leaving it orphaned with its slot held
        # (bd ReEquity-guc).
        held = job_store if isinstance(job_store, dict) else {}
        job_id = str(held.get("job_id") or "").strip()

        try:
            from services.replay.range_job_manager import get_replay_range_job_manager

            manager = get_replay_range_job_manager()
        except Exception as exc:
            if not held:
                return (
                    no_update,
                    no_update,
                    no_update,
                    no_update,
                    no_update,
                    no_update,
                    "",
                    True,
                )
            return (
                f"Replay range job manager unavailable: {exc}",
                "watch-loading-overlay hidden",
                no_update,
                no_update,
                no_update,
                None,
                "",
                True,
            )

        try:
            if ctx.triggered_id == "replay-range-cancel" and job_id:
                snapshot = manager.cancel(job_id)
            else:
                snapshot = manager.job_to_follow(job_id)
        except Exception as exc:
            return (
                f"Replay range job error: {exc}",
                "watch-loading-overlay hidden",
                no_update,
                no_update,
                no_update,
                None,
                "",
                True,
            )

        if snapshot is None:
            if not held:
                # Nothing held and nothing running: the idle state.
                return (
                    no_update,
                    no_update,
                    no_update,
                    no_update,
                    no_update,
                    no_update,
                    "",
                    True,
                )
            return (
                "Replay range job was not found." if job_id else no_update,
                "watch-loading-overlay hidden",
                no_update,
                no_update,
                no_update,
                None,
                "",
                True,
            )

        progress_children = _replay_job_progress_children(snapshot)
        store = _replay_job_snapshot_to_store(snapshot)

        if snapshot.status == "running" and getattr(snapshot, "cancel_requested", False):
            label, cancel_disabled = _replay_job_cancel_pending_view(snapshot)
            return (
                label,
                "watch-loading-overlay",
                no_update,
                no_update,
                no_update,
                store,
                progress_children,
                cancel_disabled,
            )

        if snapshot.status in {"queued", "running"}:
            percent = _replay_job_display_percent(snapshot)
            label = "Replay range loading"
            if percent is not None:
                label += f": {percent:.0f}%"
            return (
                f"{label} · {snapshot.message}",
                "watch-loading-overlay",
                no_update,
                no_update,
                no_update,
                store,
                progress_children,
                False,
            )

        if snapshot.status == "succeeded":
            info = replay_service.info()
            max_idx = max(1, int(info.get("max_index", 1) or 1))
            idx = max(1, int(info.get("current_index", 1) or 1))
            render_trigger = int(render_trigger or 0) + 1

            summary = snapshot.result_summary or {}
            rows = summary.get("rows")
            try:
                rows_text = f"{int(rows):,} bars"
            except Exception:
                rows_text = f"{rows} bars" if rows is not None else "bars loaded"

            req = snapshot.request
            message = (
                f"Loaded {req.symbol} replay range {req.start_date} → {req.end_date} · "
                f"{rows_text} · {req.timeframe}."
            )

            try:
                manager.cleanup_finished(max_age_seconds=0)
            except Exception:
                pass

            return (
                message,
                "watch-loading-overlay hidden",
                max_idx,
                idx,
                render_trigger,
                None,
                progress_children,
                True,
            )

        if snapshot.status == "cancelled":
            try:
                manager.cleanup_finished(max_age_seconds=0)
            except Exception:
                pass

            return (
                "Replay range load cancelled.",
                "watch-loading-overlay hidden",
                no_update,
                no_update,
                no_update,
                None,
                progress_children,
                True,
            )

        if snapshot.done:
            # Every other terminal status -- failed, timed_out -- ends here.
            # Matching only "failed" left a timed-out job polled forever with
            # its handle kept and the cancel button live.
            try:
                manager.cleanup_finished(max_age_seconds=0)
            except Exception:
                pass

            outcome = "timed out" if snapshot.status == "timed_out" else "failed"
            return (
                f"Replay range load {outcome}: {snapshot.error or snapshot.message}",
                "watch-loading-overlay hidden",
                no_update,
                no_update,
                no_update,
                None,
                progress_children,
                True,
            )

        # Unreachable while JobStatus is queued/running plus TERMINAL_STATUSES;
        # kept so an unknown status keeps polling instead of raising.
        return (
            f"Replay range job status: {snapshot.status}",
            no_update,
            no_update,
            no_update,
            no_update,
            store,
            progress_children,
            False,
        )
    @app.callback(
        Output("watch-status", "children", allow_duplicate=True),
        Input("replay-speed", "value"),
        State("main-tabs", "value"),
        prevent_initial_call=True,
    )
    def update_replay_speed(speed, active_tab):
        if active_tab != "watch":
            return no_update

        try:
            replay_service.set_speed(speed or 1)
            return f"Replay speed set to {speed or 1}x"
        except Exception as exc:
            return f"Replay speed error: {exc}"

    @app.callback(
        Output("watch-status", "children", allow_duplicate=True),
        Output("replay-render-trigger", "data", allow_duplicate=True),
        Input("replay-play", "n_clicks"),
        Input("replay-pause", "n_clicks"),
        Input("replay-step", "n_clicks"),
        Input("replay-rewind", "n_clicks"),
        State("replay-render-trigger", "data"),
        State("main-tabs", "value"),
        prevent_initial_call=True,
    )
    def control_replay(
            play_clicks,
            pause_clicks,
            step_clicks,
            rewind_clicks,
            render_trigger,
            active_tab,
    ):
        if active_tab != "watch":
            return no_update, no_update

        trigger = ctx.triggered_id
        render_trigger = int(render_trigger or 0)

        try:
            info = replay_service.info()
            max_index = max(1, int(info.get("max_index", 1)))

            if max_index <= 1:
                return "No replay data loaded.", no_update

            if trigger == "replay-play":
                replay_service.play()
                return "Replay playing", render_trigger + 1

            if trigger == "replay-pause":
                replay_service.pause()
                return "Replay paused", render_trigger + 1

            if trigger == "replay-step":
                replay_service.forward(1)
                idx = max(1, int(replay_service.info().get("current_index", 1)))
                return f"Replay stepped to {idx}", render_trigger + 1

            if trigger == "replay-rewind":
                replay_service.rewind(1)
                idx = max(1, int(replay_service.info().get("current_index", 1)))
                return f"Replay rewound to {idx}", render_trigger + 1

            return no_update, no_update

        except Exception as exc:
            print(f"[REPLAY CONTROL ERROR] {exc}", flush=True)
            return f"Replay control error: {exc}", no_update

    @app.callback(
        Output("watch-status", "children", allow_duplicate=True),
        Output("replay-render-trigger", "data", allow_duplicate=True),
        Input("replay-slider", "value"),
        State("replay-render-trigger", "data"),
        State("main-tabs", "value"),
        prevent_initial_call=True,
    )
    def seek_replay_from_slider(slider_value, render_trigger, active_tab):
        """
        Manual replay seek.

        Moving the slider should immediately move the replay cursor and redraw the
        chart, even while replay is paused. This keeps user control separate from
        Play/Pause/Step button logic.
        """
        if active_tab != "watch":
            return no_update, no_update

        if slider_value is None:
            return no_update, no_update

        try:
            info = replay_service.info()
            max_index = max(1, int(info.get("max_index", 1) or 1))
            current_idx = max(1, int(info.get("current_index", 1) or 1))

            idx = max(1, min(int(slider_value or 1), max_index))

            if idx == current_idx:
                return no_update, no_update

            # Manual slider movement should give the user control.
            # Pause playback so the clock does not immediately fight the seek.
            try:
                replay_service.pause()
            except Exception:
                pass

            replay_service.set_index(idx)

            return (
                f"Replay moved to {idx:,} / {max_index:,}",
                int(render_trigger or 0) + 1,
            )

        except Exception as exc:
            print(f"[REPLAY SLIDER SEEK ERROR] {exc}", flush=True)
            return f"Replay slider error: {exc}", no_update
        
    @app.callback(
        Output("replay-render-trigger", "data", allow_duplicate=True),
        Input("replay-clock", "n_intervals"),
        State("replay-render-trigger", "data"),
        State("main-tabs", "value"),
        prevent_initial_call=True,
    )
    def advance_replay_clock(_n, render_trigger, active_tab):
        if active_tab != "watch":
            return no_update

        try:
            info_before = replay_service.info()

            if not info_before.get("playing"):
                return no_update

            before_idx = max(1, int(info_before.get("current_index", 1) or 1))
            before_max_idx = max(1, int(info_before.get("max_index", 1) or 1))

            replay_service.tick()

            info_after = replay_service.info()
            after_idx = max(1, int(info_after.get("current_index", 1) or 1))
            after_max_idx = max(1, int(info_after.get("max_index", before_max_idx) or before_max_idx))

            if after_idx >= after_max_idx:
                try:
                    replay_service.pause()
                except Exception:
                    pass
                return int(render_trigger or 0) + 1

            playing_before = bool(info_before.get("playing"))
            playing_after = bool(info_after.get("playing"))

            if after_idx != before_idx or playing_before != playing_after:
                return int(render_trigger or 0) + 1

            return no_update

        except Exception as exc:
            print(f"[REPLAY CLOCK ERROR] {exc}", flush=True)
            return no_update

    @app.callback(
        Output("watch-ui-refresh-trigger", "data"),
        Input("replay-render-trigger", "data"),
        Input("watch-load-request", "data"),
        State("watch-ui-refresh-trigger", "data"),
        State("main-tabs", "value"),
        prevent_initial_call=True,
    )
    def buffer_watch_ui_refresh(_replay_trigger, _load_request, current_value, active_tab):
        if active_tab != "watch":
            return no_update

        trigger_id = ctx.triggered_id
        next_value = int(current_value or 0) + 1

        if trigger_id == "watch-load-request":
            buffer_watch_ui_refresh._last_emit_at = time.perf_counter()
            return next_value

        try:
            replay_info = replay_service.info()
            replay_playing = bool(replay_info.get("playing"))
            replay_idx = max(1, int(replay_info.get("current_index", 1) or 1))
            replay_max_idx = max(1, int(replay_info.get("max_index", 1) or 1))
        except Exception:
            replay_playing = False
            replay_idx = 1
            replay_max_idx = 1

        if not replay_playing or replay_idx >= replay_max_idx:
            buffer_watch_ui_refresh._last_emit_at = time.perf_counter()
            return next_value

        now = time.perf_counter()
        last_emit_at = float(getattr(buffer_watch_ui_refresh, "_last_emit_at", 0.0) or 0.0)

        if last_emit_at <= 0.0 or (now - last_emit_at) >= WATCH_UI_REFRESH_MIN_SECONDS:
            buffer_watch_ui_refresh._last_emit_at = now
            return next_value

        return no_update



def register_replay_slider_sync_callbacks(app, context: CallbackContext):
    """Keeps the replay slider's max and value in step with the replay cursor."""
    replay_service = context.replay_service

    # ------------------------------------------------------------
    # Watch replay slider sync
    # ------------------------------------------------------------
    @app.callback(
        Output("replay-slider", "max", allow_duplicate=True),
        Output("replay-slider", "value", allow_duplicate=True),
        Input("watch-ui-refresh-trigger", "data"),
        Input("watch-load-request", "data"),
        State("main-tabs", "value"),
        prevent_initial_call=True,
    )
    def sync_watch_replay_slider(_render_trigger, _load_request, active_tab):
        if active_tab != "watch":
            return no_update, no_update

        try:
            info = replay_service.info()
            max_idx = max(1, int(info.get("max_index", 1) or 1))
            idx = max(1, int(info.get("current_index", 1) or 1))
            return max_idx, idx

        except Exception as exc:
            print(f"[WATCH SLIDER SYNC ERROR] {exc}", flush=True)
            return no_update, no_update
