from __future__ import annotations

import os
from typing import Any

from services.market_data.base import MarketDataProvider
from services.market_data.csv_provider import CSVMarketDataProvider
from services.market_data.ibkr_provider import (
    IBKRMarketDataProvider,
    OnDemandIBKRHistoryProvider,
)


IBKR_PROVIDER_NAMES = {"ibkr", "ib", "interactive_brokers", "interactive-brokers"}
CSV_PROVIDER_NAMES = {"csv", "local", "file", "files"}

# The shipping default is IB Gateway's paper port. IBKR is a required
# dependency by design (AGENTS.md), so these defaults must keep pointing at a
# real local gateway - they are not placeholders to be softened.
DEFAULT_IBKR_HOST = "127.0.0.1"
DEFAULT_IBKR_PORT = 4001

# Auto Lab runners are subprocesses with their own IBKR connection. Their client
# ids start above RealTimeIB's random range (1000-999999) so they can never take
# the Dash app's id, and are offset by pid so concurrent runners differ too.
AUTO_LAB_IBKR_CLIENT_ID_BASE = 1_000_000
# A runner only asks IBKR for bars it lacks locally; when no gateway answers it
# moves on to yfinance, so it must not sit through RealTimeIB's 30s default.
AUTO_LAB_IBKR_CONNECT_TIMEOUT_SECONDS = 5.0


class IBKRSettingsError(ValueError):
    """Raised when IBKR connection settings are present but unusable."""


def get_ibkr_connection_settings(
    env: "dict[str, str] | None" = None,
) -> "tuple[str, int, int | None]":
    """Return (host, port, client_id) for the IBKR connection.

    Reads IBKR_HOST, IBKR_PORT and IBKR_CLIENT_ID. Live/ui/settings_ui.py has
    always DISPLAYED these three as configuration, but nothing read them: the
    connection target was hardcoded as RealTimeIB(host="127.0.0.1", port=4001)
    in Live/app.py, so the Settings panel showed values that had no effect.
    See bd ReEquity-04q and bd ReEquity-37j.5.

    client_id is None when unset, which preserves RealTimeIB's existing
    behaviour of picking a random id to avoid colliding with another client.

    A malformed port or client id RAISES rather than falling back to the
    default. Silently ignoring a typo would connect to a different gateway
    than the operator configured and report success - the same class of
    failure as booting degraded, which AGENTS.md forbids.
    """
    source = os.environ if env is None else env

    host = str(source.get("IBKR_HOST") or DEFAULT_IBKR_HOST).strip() or DEFAULT_IBKR_HOST

    raw_port = str(source.get("IBKR_PORT") or "").strip()
    if raw_port:
        try:
            port = int(raw_port)
        except ValueError:
            raise IBKRSettingsError(
                f"IBKR_PORT={raw_port!r} is not an integer. Expected a TWS or IB "
                f"Gateway port, e.g. {DEFAULT_IBKR_PORT} (Gateway paper), 4002 "
                "(Gateway live), 7497 (TWS paper) or 7496 (TWS live)."
            ) from None
        if not 1 <= port <= 65535:
            raise IBKRSettingsError(
                f"IBKR_PORT={port} is outside the valid TCP port range 1-65535."
            )
    else:
        port = DEFAULT_IBKR_PORT

    raw_client = str(source.get("IBKR_CLIENT_ID") or "").strip()
    if raw_client:
        try:
            client_id = int(raw_client)
        except ValueError:
            raise IBKRSettingsError(
                f"IBKR_CLIENT_ID={raw_client!r} is not an integer."
            ) from None
    else:
        client_id = None

    return host, port, client_id


def get_market_data_provider_name(default: str = "ibkr") -> str:
    """
    Return the configured market data provider name.

    This project is currently limited to:
        ibkr
        csv/local

    Tradier is intentionally disabled in this revert patch until the UI and
    provider layers are stable again.
    """
    return str(os.getenv("MARKET_DATA_PROVIDER", default) or default).strip().lower()


def should_start_ibkr(provider_name: str | None = None) -> bool:
    provider = str(provider_name or get_market_data_provider_name()).strip().lower()
    return provider in IBKR_PROVIDER_NAMES


def should_autostart_ibkr(provider_name: str | None = None) -> bool:
    """Compatibility alias used by older app code."""
    return should_start_ibkr(provider_name)


def should_start_ibkr_connection(provider_name: str | None = None) -> bool:
    """Compatibility alias used by older app code."""
    return should_start_ibkr(provider_name)


def build_market_data_provider(
    *,
    rt: Any | None = None,
    provider_name: str | None = None,
) -> MarketDataProvider:
    """
    Build the active market data provider.

    IBKR mode wraps the existing RealTimeIB object.
    CSV mode reads local cache/replay files.
    """
    provider = str(provider_name or get_market_data_provider_name()).strip().lower()

    if provider in IBKR_PROVIDER_NAMES:
        if rt is None:
            raise ValueError("IBKR market data provider requires rt=RealTimeIB(...).")
        return IBKRMarketDataProvider(rt)

    if provider in CSV_PROVIDER_NAMES:
        root_dir = os.getenv("CSV_MARKET_DATA_ROOT", "cache/replay")
        return CSVMarketDataProvider(root_dir=root_dir)

    if provider == "tradier":
        raise ValueError(
            "Tradier provider is currently disabled by the revert patch. "
            "Use MARKET_DATA_PROVIDER=ibkr or MARKET_DATA_PROVIDER=csv until "
            "Tradier is reintroduced in a clean provider-only patch."
        )

    raise ValueError(
        f"Unsupported MARKET_DATA_PROVIDER={provider!r}. "
        "Supported providers: ibkr, csv."
    )


def auto_lab_ibkr_client_id(app_client_id: int | None, pid: int) -> int:
    """Return an IBKR client id for an Auto Lab runner process.

    Distinct from the app's id (IBKR_CLIENT_ID, or RealTimeIB's random pick)
    because IB Gateway rejects a second connection that reuses a client id.
    """
    client_id = AUTO_LAB_IBKR_CLIENT_ID_BASE + (int(pid) % AUTO_LAB_IBKR_CLIENT_ID_BASE)
    if app_client_id is not None and client_id == app_client_id:
        client_id += 1
    return client_id


def build_auto_lab_history_provider() -> MarketDataProvider | None:
    """Build the IBKR bars source for an Auto Lab runner subprocess.

    Returns None when MARKET_DATA_PROVIDER is not IBKR (csv mode is for tests
    and offline work and must never reach a gateway). Otherwise returns a
    historical-bars-only provider that connects on first use with a short
    timeout; see OnDemandIBKRHistoryProvider.
    """
    if not should_start_ibkr():
        return None
    host, port, app_client_id = get_ibkr_connection_settings()
    return OnDemandIBKRHistoryProvider(
        host=host,
        port=port,
        client_id=auto_lab_ibkr_client_id(app_client_id, os.getpid()),
        connect_timeout=AUTO_LAB_IBKR_CONNECT_TIMEOUT_SECONDS,
    )


def describe_market_data_provider(provider: MarketDataProvider) -> dict[str, Any]:
    return {
        "name": getattr(provider, "name", provider.__class__.__name__),
        "class": provider.__class__.__name__,
    }
