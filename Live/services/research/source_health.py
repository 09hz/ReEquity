"""Do the research sources answer, and do they accept our keys? (bd ReEquity-liz.6)

The result has the shape of ``services.market_data.provider_health``: a name,
``ok``, a status message, ``details``, ``warnings``, ``errors``, ``to_lines``.

Which sources can be checked is declared on their descriptors
(``SourceDescriptor.health_check``), so there is no list of sources here.

``ok`` is true for one verdict only, ``HEALTHY``: the source answered 200 with a
body of the expected shape and, where it takes a key, the key was sent with that
request. Anything this module could not establish is ``UNKNOWN``.

Nothing here writes to disk, to a series cache or to the catalog: every probe
goes to the shared HTTP client uncached and its body is discarded.
"""
from __future__ import annotations

import json
import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Any, Callable

from services.net import http_client
from services.research.series import bea_series, bls_series, fred_series

if TYPE_CHECKING:
    from services.research.sources.descriptor import SourceDescriptor

HEALTHY = "HEALTHY"
NO_KEY = "NO KEY"
KEY_REJECTED = "KEY REJECTED"
UNREACHABLE = "UNREACHABLE"
UNKNOWN = "UNKNOWN"

PROBE_TIMEOUT_SECONDS = 10.0


@dataclass
class SourceHealthResult:
    source_name: str
    verdict: str
    status: str
    details: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.verdict == HEALTHY

    def to_lines(self) -> list[str]:
        lines = [
            "Research Source Check",
            f"Source: {self.source_name}",
            f"Status: {self.verdict}",
            f"Message: {self.status}",
        ]
        for title, entries in (
            ("Details", [f"{key}: {value}" for key, value in self.details.items()]),
            ("Warnings", [f"- {warning}" for warning in self.warnings]),
            ("Errors", [f"- {error}" for error in self.errors]),
        ):
            if entries:
                lines += ["", f"{title}:", *(f"  {entry}" for entry in entries)]
        return lines


def _no_special_rejection(status: int, body: str) -> bool:
    return False


@dataclass(frozen=True)
class HealthCheck:
    """One cheap request and how to read its answer.

    ``send`` takes the key ("" when none). ``judge`` takes a 2xx response and
    returns a verdict and a reason; raising means the body was unreadable.
    ``rejects_key`` recognises a rejection the source reports with a status
    other than 401/403. ``data_host`` is a second, keyless check for a source
    that serves its data from a different host than the one taking the key.
    """

    endpoint: str
    send: Callable[[str], http_client.HttpResponse]
    judge: Callable[[http_client.HttpResponse], tuple[str, str]]
    key_env_var: str = ""
    rejects_key: Callable[[int, str], bool] = _no_special_rejection
    data_host: HealthCheck | None = None


@dataclass
class _Answer:
    verdict: str
    reason: str
    reachable: str
    key_accepted: bool | None = None
    http_status: int | None = None
    error_class: str = ""


def _ask(check: HealthCheck, key: str) -> _Answer:
    """Send one probe and classify what came back. Never raises."""
    try:
        response = check.send(key)
    except http_client.NetworkError as exc:
        cause = exc.cause_name or type(exc).__name__
        return _Answer(
            UNREACHABLE,
            f"Cannot reach the host (outage or network): {exc}",
            reachable="no",
            error_class=cause,
        )
    except http_client.HttpError as exc:
        status = exc.status or 0
        body = exc.body.decode("utf-8", errors="replace")
        answer = _Answer(
            UNKNOWN,
            f"The host answered HTTP {status}, so the check could not be completed.",
            reachable="yes",
            http_status=exc.status,
            error_class=type(exc).__name__,
        )
        if key and (status in (401, 403) or check.rejects_key(status, body)):
            answer.verdict, answer.key_accepted = KEY_REJECTED, False
            answer.reason = f"The server rejected the key (HTTP {status}). It is wrong or revoked."
        elif status == 429:
            answer.reason = "Rate limited (HTTP 429). Nothing was learned about the key."
        elif status >= 500:
            answer.reason = f"Server error (HTTP {status}); the source may be having an outage."
        elif status in (401, 403):
            answer.reason = f"The host refused the request (HTTP {status})."
        return answer
    except Exception as exc:  # noqa: BLE001 - a broken probe is UNKNOWN, not healthy
        return _Answer(
            UNKNOWN,
            f"The check itself failed: {exc}",
            reachable="not established",
            error_class=type(exc).__name__,
        )

    try:
        verdict, reason = check.judge(response)
    except Exception as exc:  # noqa: BLE001 - an unreadable body is UNKNOWN
        return _Answer(
            UNKNOWN,
            f"The host answered, but the body could not be understood: {exc}",
            reachable="yes",
            http_status=response.status,
            error_class=type(exc).__name__,
        )
    accepted = {HEALTHY: True, KEY_REJECTED: False}.get(verdict) if key else None
    return _Answer(verdict, reason, "yes", accepted, response.status)


def check_source_health(source: SourceDescriptor) -> SourceHealthResult:
    """Check one source that declares a ``health_check``."""
    check = source.health_check
    if check is None:
        raise ValueError(f"source {source.key!r} declares no health check")

    name = source.selector_label or source.display_name
    key = os.getenv(check.key_env_var, "").strip() if check.key_env_var else ""
    no_key_text = f"No key configured. Set {check.key_env_var}."

    if source.requires_key and not key:
        answer = _Answer(NO_KEY, f"{no_key_text} The key check was not sent.", "not checked")
    else:
        answer = _ask(check, key)
        if check.key_env_var and not key and answer.verdict == HEALTHY:
            answer.verdict = NO_KEY
            answer.reason = f"{no_key_text} The keyless public access answered."

    if not check.key_env_var:
        key_state = "not needed"
    elif not key:
        key_state = "not configured"
    elif answer.key_accepted is None:
        key_state = "configured, not verified"
    else:
        key_state = "configured, accepted" if answer.key_accepted else "configured, rejected"

    details: dict[str, Any] = {
        "endpoint": check.endpoint,
        "reachable": answer.reachable,
        "key": key_state,
    }
    if answer.http_status is not None:
        details["http_status"] = answer.http_status
    if answer.error_class:
        details["error_class"] = answer.error_class

    verdict, status = answer.verdict, answer.reason
    errors: list[str] = []

    if check.data_host is not None:
        data = _ask(check.data_host, "")
        details["data_endpoint"] = check.data_host.endpoint
        details["data_reachable"] = data.reachable
        if data.http_status is not None:
            details["data_http_status"] = data.http_status
        if data.error_class:
            details["data_error_class"] = data.error_class
        if data.verdict != HEALTHY:
            problem = f"Data download host: {data.reason}"
            # The data host is what research actually reads, so its failure
            # outranks a good or missing key.
            if verdict in (HEALTHY, NO_KEY):
                if verdict == NO_KEY:
                    errors.append(status)
                verdict, status = data.verdict, problem
            else:
                errors.append(problem)

    warnings: list[str] = []
    if verdict == NO_KEY:
        warnings.append(status)
    elif verdict != HEALTHY:
        errors.insert(0, status)
    details["checked_at"] = datetime.now().astimezone().isoformat(timespec="seconds")

    def scrub(text: str) -> str:
        """A server can echo the key back in its error message."""
        return text.replace(key, "***") if key else text

    return SourceHealthResult(
        source_name=name,
        verdict=verdict,
        status=scrub(status),
        details=details,
        warnings=[scrub(text) for text in warnings],
        errors=[scrub(text) for text in errors],
    )


def check_all_sources() -> list[SourceHealthResult]:
    """Every source that declares a check, asked concurrently."""
    from services.research.sources import catalog

    sources = [source for source in catalog.all_sources() if source.health_check]
    if not sources:
        return []
    with ThreadPoolExecutor(max_workers=len(sources)) as pool:
        return list(pool.map(check_source_health, sources))


# Each probe below names its endpoint and reads the answer. Where a source has a
# series fetcher, the request itself lives in that fetcher's module.

# --------------------------------------------------------------------------
# FRED
# --------------------------------------------------------------------------
# Two hosts: the key is only presented to the JSON API, while observations are
# downloaded keyless from another host, so one answer says nothing about the
# other.


def _send_fred_api(key: str) -> http_client.HttpResponse:
    return fred_series.probe_fred_key(key, timeout_seconds=PROBE_TIMEOUT_SECONDS)


def _judge_fred_api(response: http_client.HttpResponse) -> tuple[str, str]:
    if not response.json()["categories"]:
        raise ValueError("no categories in the answer")
    return HEALTHY, "The server accepted the key."


def _fred_rejects_key(status: int, body: str) -> bool:
    # FRED answers 400, not 401, for an unregistered or malformed key; its
    # message names the api_key variable.
    return status == 400 and "api_key" in body


def _send_fred_data(key: str) -> http_client.HttpResponse:
    return fred_series.probe_fred_data(timeout_seconds=PROBE_TIMEOUT_SECONDS)


def _judge_fred_data(response: http_client.HttpResponse) -> tuple[str, str]:
    header = response.text.lstrip("\ufeff").split("\n", 1)[0].strip()
    if not header.endswith(f",{fred_series.PROBE_SERIES_ID}"):
        raise ValueError("expected a CSV header naming the series")
    return HEALTHY, "The data download answered."


FRED_HEALTH = HealthCheck(
    endpoint=fred_series.KEY_CHECK_URL,
    send=_send_fred_api,
    judge=_judge_fred_api,
    key_env_var="FRED_API_KEY",
    rejects_key=_fred_rejects_key,
    data_host=HealthCheck(
        endpoint=fred_series.GRAPH_CSV_URL, send=_send_fred_data, judge=_judge_fred_data
    ),
)

# --------------------------------------------------------------------------
# SEC
# --------------------------------------------------------------------------
# One XBRL concept for one filer, the example SEC's own API page documents: far
# smaller than companyfacts or the ticker map. The shared client declares the
# User-Agent SEC requires. There is no key.
_SEC_URL = (
    "https://data.sec.gov/api/xbrl/companyconcept/CIK0000320193/us-gaap/"
    "AccountsPayableCurrent.json"
)


def _send_sec(key: str) -> http_client.HttpResponse:
    return http_client.get(
        _SEC_URL,
        headers={"Accept": "application/json"},
        timeout=PROBE_TIMEOUT_SECONDS,
        cache=False,
    )


def _judge_sec(response: http_client.HttpResponse) -> tuple[str, str]:
    if not response.json()["units"]:
        raise ValueError("no units in the answer")
    return HEALTHY, "The host answered. No key is needed."


SEC_HEALTH = HealthCheck(endpoint=_SEC_URL, send=_send_sec, judge=_judge_sec)

# --------------------------------------------------------------------------
# BLS
# --------------------------------------------------------------------------


def _send_bls(key: str) -> http_client.HttpResponse:
    return bls_series.probe_bls(key, timeout_seconds=PROBE_TIMEOUT_SECONDS)


def _judge_bls(response: http_client.HttpResponse) -> tuple[str, str]:
    # BLS answers 200 for failures too; the outcome is in ``status``.
    payload = response.json()
    if payload["status"] == "REQUEST_SUCCEEDED":
        if not payload["Results"]["series"]:
            raise ValueError("no series in the answer")
        return HEALTHY, "The server accepted the key."
    message = "; ".join(str(item) for item in payload.get("message") or []) or payload["status"]
    lowered = message.lower()
    if "key" in lowered and "invalid" in lowered:
        return KEY_REJECTED, f"The server rejected the key: {message}"
    return UNKNOWN, f"BLS did not process the request: {message}"


BLS_HEALTH = HealthCheck(
    endpoint=bls_series.BLS_API_URL,
    send=_send_bls,
    judge=_judge_bls,
    key_env_var="BLS_API_KEY",
)

# --------------------------------------------------------------------------
# BEA
# --------------------------------------------------------------------------


def _send_bea(key: str) -> http_client.HttpResponse:
    return bea_series.probe_bea(key, timeout_seconds=PROBE_TIMEOUT_SECONDS)


def _judge_bea(response: http_client.HttpResponse) -> tuple[str, str]:
    # BEA answers 200 for a bad key, with the error at either of two depths.
    envelope = response.json()["BEAAPI"]
    results = envelope.get("Results") or {}
    error = envelope.get("Error") or results.get("Error")
    if error:
        text = json.dumps(error)
        lowered = text.lower()
        if "userid" in lowered and "invalid" in lowered:
            return KEY_REJECTED, f"The server rejected the key: {text}"
        return UNKNOWN, f"BEA reported an error: {text}"
    if not results["Dataset"]:
        raise ValueError("no datasets in the answer")
    return HEALTHY, "The server accepted the key."


BEA_HEALTH = HealthCheck(
    endpoint=bea_series.API_URL, send=_send_bea, judge=_judge_bea, key_env_var="BEA_API_KEY"
)
