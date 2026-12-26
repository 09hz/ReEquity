"""Auto Lab bars come from local cache, then IBKR, then yfinance.

bd ReEquity-ul4, OWNER DECISION 2026-12-26: "let Autolab load missing data from
IBKR if it exist if it does not then let yFinance take over. The feature does
not need a on/off switch the yfinance should be the main fall point if the data
isnt there."

Before this, ``bootstrap_bars_csv`` RAISED when a provider failed instead of
falling through, and the runners (subprocesses launched by the Auto Lab tab)
never passed a provider at all, so a symbol without local bars went straight to
Yahoo. These tests pin the order local -> IBKR -> yfinance, that the result says
which source supplied the bars and why IBKR was skipped, and the runner-side
rules: a runner owns its own lazily connected IBKR client, an unreachable
gateway means yfinance, csv mode never builds an IBKR client, and
``--local-only`` still refuses every download.

All offline: providers are fakes, ``yfinance`` is a fake module in
sys.modules, and the one real connection attempt targets a closed loopback port.
"""
from __future__ import annotations

import argparse
import socket
import sys
import time
import types

import pandas as pd
import pytest

from services.ai.auto_lab_orchestrator import runner_bars
from services.ai.auto_lab_orchestrator.bars_bootstrapper import bootstrap_bars_csv, output_csv_path
from services.market_data import provider_factory
from services.market_data.ibkr_provider import IBKRMarketDataProvider

START = "2024-01-02"
END = "2024-03-28"


def _bars(start: str = START, end: str = END) -> pd.DataFrame:
    days = pd.bdate_range(start, end)
    n = len(days)
    return pd.DataFrame(
        {
            "time": days,
            "open": [100.0 + i for i in range(n)],
            "high": [102.0 + i for i in range(n)],
            "low": [99.0 + i for i in range(n)],
            "close": [101.0 + i for i in range(n)],
            "volume": [1000 + i for i in range(n)],
        }
    )


class FakeYFinance(types.ModuleType):
    def __init__(self) -> None:
        super().__init__("yfinance")
        self.calls: list[dict] = []

    def download(self, **kwargs):
        self.calls.append(kwargs)
        frame = _bars().rename(
            columns={"time": "Date", "open": "Open", "high": "High", "low": "Low", "close": "Close", "volume": "Volume"}
        )
        return frame.set_index("Date")


class FakeProvider:
    name = "ibkr"

    def __init__(self, result=None, error: Exception | None = None) -> None:
        self.result = result
        self.error = error
        self.calls: list[dict] = []

    def get_history(self, **kwargs):
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        return self.result


class FakeRealTimeIB:
    """Stands in for core.RealTime.RealTimeIB inside OnDemandIBKRHistoryProvider."""

    instances: list["FakeRealTimeIB"] = []

    def __init__(self, **kwargs) -> None:
        self.kwargs = kwargs
        self.connected = False
        self.disconnected = False
        self.history_calls: list[tuple] = []
        FakeRealTimeIB.instances.append(self)

    @staticmethod
    def _sanitize_symbol(symbol: str) -> str:
        return str(symbol).upper().strip()

    def connect(self) -> None:
        self.connected = True

    def disconnect(self) -> None:
        self.disconnected = True

    def load_history_range(self, symbol, timeframe, start, end):
        self.history_calls.append((symbol, timeframe, start, end))
        return _bars()

    def load_history(self, symbol, timeframe):
        self.history_calls.append((symbol, timeframe, None, None))
        return _bars()


@pytest.fixture
def fake_yfinance(monkeypatch):
    module = FakeYFinance()
    monkeypatch.setitem(sys.modules, "yfinance", module)
    return module


@pytest.fixture(autouse=True)
def fresh_runner_provider():
    runner_bars.close_runner_history_provider()
    FakeRealTimeIB.instances.clear()
    yield
    runner_bars.close_runner_history_provider()


def _write_local(tmp_path, symbol: str = "TEST", frame: pd.DataFrame | None = None):
    path = output_csv_path(tmp_path, symbol=symbol, timeframe="1d")
    path.parent.mkdir(parents=True, exist_ok=True)
    (frame if frame is not None else _bars()).rename(columns={"time": "date"}).to_csv(path, index=False)
    return path


def _runner_args(**overrides) -> argparse.Namespace:
    values = {"timeframe": "1d", "local_only": False, "yfinance_first": False}
    values.update(overrides)
    return argparse.Namespace(**values)


def _closed_loopback_port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


# --- bootstrap_bars_csv: the order ------------------------------------------


def test_local_bars_are_used_without_asking_ibkr_or_yfinance(tmp_path, fake_yfinance):
    _write_local(tmp_path)
    provider = FakeProvider(result=_bars())

    result = bootstrap_bars_csv(tmp_path, "TEST", start=START, end=END, provider=provider)

    assert result.source.startswith("local_cache:")
    assert provider.calls == []
    assert fake_yfinance.calls == []


def test_ibkr_supplies_missing_bars_and_yfinance_is_not_called(tmp_path, fake_yfinance):
    provider = FakeProvider(result=_bars())

    result = bootstrap_bars_csv(tmp_path, "TEST", start=START, end=END, provider=provider)

    assert result.source == "provider:ibkr"
    assert result.coverage_ok and result.data_quality_ok
    assert len(provider.calls) == 1
    assert fake_yfinance.calls == []


def test_open_ended_window_asks_ibkr_through_today(tmp_path, fake_yfinance):
    # IBKR answers an open-ended request with only its default one-year lookback,
    # which can never cover a multi-year start; the window must be closed.
    provider = FakeProvider(result=_bars(START, pd.Timestamp.today().strftime("%Y-%m-%d")))

    bootstrap_bars_csv(tmp_path, "TEST", start=START, end="", provider=provider)

    assert provider.calls[0]["end"] == pd.Timestamp.today().strftime("%Y-%m-%d")


@pytest.mark.parametrize(
    ("provider", "reason"),
    [
        (FakeProvider(error=ConnectionError("gateway down")), "gateway down"),
        (FakeProvider(result=pd.DataFrame()), "returned no bars"),
        (FakeProvider(result=_bars("2024-02-15", END)), "failed coverage or quality"),
    ],
    ids=["provider-raises", "provider-returns-nothing", "provider-fails-coverage"],
)
def test_yfinance_takes_over_when_ibkr_does_not_have_the_bars(tmp_path, fake_yfinance, provider, reason):
    result = bootstrap_bars_csv(tmp_path, "TEST", start=START, end=END, provider=provider)

    assert result.source == "yfinance"
    assert len(fake_yfinance.calls) == 1
    skipped = [w for w in result.warnings if w.startswith("Skipped ibkr")]
    assert len(skipped) == 1 and reason in skipped[0], result.warnings


def test_rejected_ibkr_bars_do_not_overwrite_the_cached_csv(tmp_path, fake_yfinance):
    cached = _write_local(tmp_path, frame=_bars(START, "2024-02-01"))
    before = cached.read_bytes()

    with pytest.raises(ValueError, match="yfinance fallback is disabled"):
        bootstrap_bars_csv(
            tmp_path,
            "TEST",
            start=START,
            end=END,
            allow_yfinance=False,
            provider=FakeProvider(result=_bars("2024-02-15", END)),
        )

    assert cached.read_bytes() == before
    assert sorted(p.name for p in cached.parent.iterdir()) == [cached.name]


def test_ibkr_adapter_translates_auto_lab_timeframes_to_ib_bar_sizes():
    rt = FakeRealTimeIB()
    provider = IBKRMarketDataProvider(rt)

    provider.get_history("amd", timeframe="1d", start=START, end=END)
    provider.get_history("amd", timeframe="1 min", start=START, end=END)

    assert [call[1] for call in rt.history_calls] == ["1 day", "1 min"]


# --- the runners -------------------------------------------------------------


def test_runner_uses_its_own_ibkr_client_only_when_local_bars_are_missing(tmp_path, monkeypatch, fake_yfinance):
    import core.RealTime

    monkeypatch.setattr(core.RealTime, "RealTimeIB", FakeRealTimeIB)
    monkeypatch.setenv("MARKET_DATA_PROVIDER", "ibkr")
    monkeypatch.setenv("IBKR_CLIENT_ID", "7")
    _write_local(tmp_path, symbol="HAVE")

    have = runner_bars.load_runner_bars(live_root=tmp_path, symbol="HAVE", start=START, end=END, args=_runner_args())
    assert have.source.startswith("local_cache:")
    assert FakeRealTimeIB.instances == [], "connected to IBKR although local bars covered the window"

    missing = runner_bars.load_runner_bars(live_root=tmp_path, symbol="MISS", start=START, end=END, args=_runner_args())
    assert missing.source == "provider:ibkr"
    assert fake_yfinance.calls == []
    (rt,) = FakeRealTimeIB.instances
    assert rt.connected
    assert rt.kwargs["client_id"] != 7
    assert rt.kwargs["connect_timeout"] <= 10
    assert rt.history_calls[0][1] == "1 day"

    runner_bars.close_runner_history_provider()
    assert rt.disconnected


def test_runner_falls_back_to_yfinance_when_ibkr_is_unreachable(tmp_path, monkeypatch, fake_yfinance):
    monkeypatch.setenv("MARKET_DATA_PROVIDER", "ibkr")
    monkeypatch.setenv("IBKR_HOST", "127.0.0.1")
    monkeypatch.setenv("IBKR_PORT", str(_closed_loopback_port()))
    monkeypatch.delenv("IBKR_CLIENT_ID", raising=False)

    began = time.monotonic()
    first = runner_bars.load_runner_bars(live_root=tmp_path, symbol="ONE", start=START, end=END, args=_runner_args())
    second = runner_bars.load_runner_bars(live_root=tmp_path, symbol="TWO", start=START, end=END, args=_runner_args())
    elapsed = time.monotonic() - began

    for result in (first, second):
        assert result.source == "yfinance"
        assert any("IBKR not reachable" in w for w in result.warnings), result.warnings
    assert len(fake_yfinance.calls) == 2
    assert elapsed < 15


def test_an_unreachable_gateway_is_tried_once_per_run_not_once_per_symbol(tmp_path, monkeypatch, fake_yfinance):
    import core.RealTime

    class Unreachable(FakeRealTimeIB):
        def connect(self) -> None:
            raise TimeoutError("no gateway")

    monkeypatch.setattr(core.RealTime, "RealTimeIB", Unreachable)
    monkeypatch.setenv("MARKET_DATA_PROVIDER", "ibkr")

    for symbol in ("ONE", "TWO", "THREE"):
        result = runner_bars.load_runner_bars(live_root=tmp_path, symbol=symbol, start=START, end=END, args=_runner_args())
        assert result.source == "yfinance"

    assert len(FakeRealTimeIB.instances) == 1


def test_csv_mode_never_builds_an_ibkr_client(tmp_path, monkeypatch, fake_yfinance):
    def refuse(**_kwargs):
        raise AssertionError("csv mode built an IBKR provider")

    monkeypatch.setenv("MARKET_DATA_PROVIDER", "csv")
    monkeypatch.setattr(provider_factory, "OnDemandIBKRHistoryProvider", refuse)

    assert provider_factory.build_auto_lab_history_provider() is None
    result = runner_bars.load_runner_bars(live_root=tmp_path, symbol="TEST", start=START, end=END, args=_runner_args())
    assert result.source == "yfinance"
    assert not any(w.startswith("Skipped") for w in result.warnings)


def test_local_only_refuses_ibkr_and_yfinance(tmp_path, monkeypatch, fake_yfinance):
    import core.RealTime

    monkeypatch.setattr(core.RealTime, "RealTimeIB", FakeRealTimeIB)
    monkeypatch.setenv("MARKET_DATA_PROVIDER", "ibkr")

    with pytest.raises(FileNotFoundError):
        runner_bars.load_runner_bars(
            live_root=tmp_path, symbol="TEST", start=START, end=END, args=_runner_args(local_only=True)
        )

    assert fake_yfinance.calls == []
    assert FakeRealTimeIB.instances == []


def test_runner_client_ids_never_take_the_apps_id():
    app_ids = [None, 1, 999_999]
    for app_id in app_ids:
        assert provider_factory.auto_lab_ibkr_client_id(app_id, pid=4242) != app_id
    colliding = provider_factory.auto_lab_ibkr_client_id(None, pid=4242)
    assert provider_factory.auto_lab_ibkr_client_id(colliding, pid=4242) != colliding
    # Above RealTimeIB's random range, so an unset IBKR_CLIENT_ID cannot collide.
    assert colliding > 999_999
    assert provider_factory.auto_lab_ibkr_client_id(None, pid=1) != provider_factory.auto_lab_ibkr_client_id(None, pid=2)


@pytest.mark.parametrize(
    ("module_name", "pipeline", "kwargs"),
    [
        ("universe_runner", "run_symbol_pipeline", {}),
        ("walk_forward_runner", "run_symbol_walk_forward", {}),
    ],
)
def test_runner_pipelines_load_bars_through_the_ibkr_aware_path(
    tmp_path, monkeypatch, fake_yfinance, module_name, pipeline, kwargs
):
    import importlib

    # Offline even if the routing regresses: no gateway, no real Yahoo.
    monkeypatch.setenv("MARKET_DATA_PROVIDER", "csv")
    module = importlib.import_module(f"services.ai.auto_lab_orchestrator.{module_name}")
    seen: list[str] = []

    class Routed(Exception):
        pass

    def fake_load_runner_bars(*, live_root, symbol, start, end, args):
        seen.append(symbol)
        raise Routed

    monkeypatch.setattr(runner_bars, "load_runner_bars", fake_load_runner_bars)
    args = argparse.Namespace(
        start=START, end=END, train_start=START, test_end=END, timeframe="1d", local_only=False, yfinance_first=False
    )

    with pytest.raises(Routed):
        getattr(module, pipeline)(live_root=tmp_path, symbol="TEST", args=args, **kwargs)
    # The first bars load must already be the IBKR-aware one: nothing may have
    # reached a downloader around it.
    assert seen == ["TEST"]
    assert fake_yfinance.calls == []


@pytest.mark.parametrize(
    ("module_name", "argv"),
    [
        ("universe_runner", ["universe_runner.py", "--symbols", "AAA,BBB", "--workers", "2"]),
        ("walk_forward_runner", ["walk_forward_runner.py", "--symbols", "AAA,BBB", "--workers", "2"]),
    ],
)
def test_runner_drops_its_ibkr_connection_before_forking_workers(tmp_path, monkeypatch, module_name, argv):
    import importlib

    module = importlib.import_module(f"services.ai.auto_lab_orchestrator.{module_name}")
    events: list[str] = []

    class Connected:
        def close(self):
            events.append("closed")

    def fake_load_runner_bars(*, live_root, symbol, start, end, args):
        runner_bars._history_provider = Connected()
        runner_bars._history_provider_built = True
        events.append(f"loaded {symbol}")

    class Forked(Exception):
        pass

    def fake_pool(*_args, **_kwargs):
        events.append("fork")
        raise Forked

    monkeypatch.setattr(runner_bars, "load_runner_bars", fake_load_runner_bars)
    monkeypatch.setattr(module, "ProcessPoolExecutor", fake_pool)
    monkeypatch.setattr(module, "_bootstrap_import_path", lambda: tmp_path)
    monkeypatch.setattr(sys, "argv", argv)

    with pytest.raises(Forked):
        module.main()

    assert events[:4] == ["loaded AAA", "loaded BBB", "closed", "fork"], events


@pytest.mark.parametrize(
    ("module_name", "cli"),
    [
        ("universe_runner", "_run_universe_cli"),
        ("walk_forward_runner", "_run_walk_forward_cli"),
        ("bootstrap_bars_and_run", "_run_bootstrap_cli"),
    ],
)
def test_runner_main_disconnects_its_ibkr_client(monkeypatch, module_name, cli):
    import importlib

    module = importlib.import_module(f"services.ai.auto_lab_orchestrator.{module_name}")
    closed: list[bool] = []

    class Connected:
        def close(self):
            closed.append(True)

    def run():
        runner_bars._history_provider = Connected()
        runner_bars._history_provider_built = True
        raise RuntimeError("run failed mid-way")

    monkeypatch.setattr(module, cli, run)
    with pytest.raises(RuntimeError):
        module.main()
    assert closed == [True]
