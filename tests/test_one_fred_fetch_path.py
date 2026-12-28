"""No call site has re-grown its own FRED fetch (bd ReEquity-liz.11).

ReEquity had three independent FRED observation fetchers -- four, counting
``research_analyst_macro_anchors``, which the brief for this lane had not
measured. They disagreed on observation ORDER, so the same evidence pipeline
read ``[0]`` as "latest" in one module and ``[-1]`` in another. AGENTS.md
rule 6: two implementations of one concept is a bug, not a migration.

The repo's own history is why this is a mechanical test and not a note in a
doc: 72 of 204 patch notes here are remedial, and the mechanism was always the
same -- the correct implementation got pasted next to the old one instead of
replacing it.

FINGERPRINTS ARE WHOLE STRIPPED LINES, NOT SUBSTRINGS. ``"import re" in
source`` is satisfied by ``import register_existing_file``, so a loose
substring guard passes on a file that contains nothing of what you think. Every
check below is either an exact stripped line or a token-boundary regex.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from fake_http import FakeResponse, install_fake_session

from services.research.series import fetch_fred_observation_rows

#: Modules that fetched FRED observations themselves and now delegate.
DELEGATING_MODULES = (
    "Live/services/research/evidence_hydration.py",
    "Live/services/research/research_analyst_gap_fill.py",
    "Live/services/research/research_analyst_macro_anchors.py",
    "Live/services/research/macro_overlay/download_fred_macro.py",
)

#: The one module allowed to construct a FRED request.
SERIES_FETCH_MODULE = "Live/services/research/series/fred_series.py"

#: Endpoint spellings that mean "this file is fetching FRED itself".
#:
#: ``"series/observations"`` is the RELATIVE spelling. ``fred_connector`` built
#: its observation URL as ``f"{FRED_API_BASE_URL}/{endpoint}"`` with
#: ``_api_get_json("series/observations", ...)``, so the full-URL spelling never
#: appeared in its source and the sweep below could not have caught it -- the
#: known-exception entry it had was the only thing naming it (bd ReEquity-ul2).
FRED_ENDPOINTS = (
    "fredgraph.csv",
    "api.stlouisfed.org/fred/series/observations",
    "series/observations",
)

#: urllib call forms. Token-bounded so ``urlopen`` inside a WORD does not match
#: and a comment mentioning the name does not either (comments are stripped).
_REQUEST_FORMS = (
    re.compile(r"\burlopen\s*\("),
    re.compile(r"\bRequest\s*\("),
    re.compile(r"\brequests\.(get|post)\s*\("),
)


def _source(repo_root: Path, relative: str) -> str:
    path = repo_root / relative
    assert path.exists(), f"{relative} does not exist; update this guard's module list"
    return path.read_text(encoding="utf-8")


def _code_lines(source: str) -> list[str]:
    """Stripped, non-blank lines with whole-line comments removed.

    Docstrings are NOT stripped: they are prose and a module is allowed to name
    the endpoint it used to call. Every assertion below that would trip on
    prose is therefore scoped to a code construct, not to the bare name.
    """
    lines = []
    for raw in source.splitlines():
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        lines.append(stripped)
    return lines


@pytest.mark.parametrize("relative", DELEGATING_MODULES)
def test_a_delegating_module_builds_no_http_request(repo_root: Path, relative: str) -> None:
    source = _source(repo_root, relative)
    offenders = [line for line in _code_lines(source) if any(form.search(line) for form in _REQUEST_FORMS)]
    assert not offenders, (
        f"{relative} constructs an HTTP request again:\n  " + "\n  ".join(offenders) + "\n"
        "FRED observations have one fetch path, services.research.series.fred_series. "
        "Extract a helper both sites call; do not paste the implementation back in."
    )


@pytest.mark.parametrize("relative", DELEGATING_MODULES)
def test_a_delegating_module_imports_no_urllib_transport(repo_root: Path, relative: str) -> None:
    """Exact stripped lines, so this cannot be satisfied by a longer identifier."""
    forbidden = {
        "from urllib.request import Request, urlopen",
        "from urllib.request import urlopen",
        "from urllib.request import Request",
        "from urllib.parse import urlencode",
        "import requests",
    }
    present = sorted(forbidden & set(_code_lines(_source(repo_root, relative))))
    assert not present, f"{relative} re-imported a transport: {present}"


@pytest.mark.parametrize("relative", DELEGATING_MODULES)
def test_a_delegating_module_names_no_fred_endpoint_in_code(repo_root: Path, relative: str) -> None:
    """A URL literal in CODE means a fetch. In a docstring it is history."""
    offenders = [
        line
        for line in _code_lines(_source(repo_root, relative))
        for endpoint in FRED_ENDPOINTS
        if endpoint in line and not line.startswith(("*", '"""', "``"))
    ]
    assert not offenders, (
        f"{relative} names a FRED data endpoint in code:\n  " + "\n  ".join(offenders)
    )


@pytest.mark.parametrize("relative", DELEGATING_MODULES)
def test_a_delegating_module_actually_calls_the_series_layer(repo_root: Path, relative: str) -> None:
    """The other half of the guard: deleting the fetch is not enough.

    A module that stopped fetching AND stopped delegating would pass every
    absence check above while quietly doing nothing. ``bars_adapter.py`` in
    this repo is correct, shipped and imported by nothing -- the cautionary
    case AGENTS.md rule 4 cites.
    """
    lines = set(_code_lines(_source(repo_root, relative)))
    assert "from services.research.series import fetch_fred_observation_rows" in lines, (
        f"{relative} no longer imports the series layer"
    )
    source = _source(repo_root, relative)
    assert re.search(r"\bfetch_fred_observation_rows\s*\(", source), (
        f"{relative} imports the series layer but never calls it"
    )


def test_the_series_layer_is_the_only_module_that_fetches_fred_observations(repo_root: Path) -> None:
    """A whole-tree sweep, so a NEW module cannot quietly become the sixth.

    The series layer is the ONLY exception. ``fred_connector.py`` used to be
    listed here as a known fifth path; bd ReEquity-ul2 gave ``fetch_fred_series``
    the observation window it needed and folded it in, so it is no longer
    exempt.
    """
    known = {SERIES_FETCH_MODULE}
    live = repo_root / "Live"
    offenders: list[str] = []
    for path in sorted(live.rglob("*.py")):
        relative = path.relative_to(repo_root).as_posix()
        if relative in known:
            continue
        lines = _code_lines(path.read_text(encoding="utf-8", errors="replace"))
        for line in lines:
            if any(endpoint in line for endpoint in FRED_ENDPOINTS) and any(
                form.search(line) for form in _REQUEST_FORMS
            ):
                offenders.append(f"{relative}: {line}")
            elif any(endpoint in line for endpoint in FRED_ENDPOINTS) and "=" in line:
                offenders.append(f"{relative}: {line}")
    assert not offenders, (
        "a new module is fetching FRED observations on its own:\n  " + "\n  ".join(offenders)
    )


#: The FRED series-METADATA endpoint as a full URL: ``/fred/series`` ending at a
#: quote or a query string, so ``/fred/series/observations`` and
#: ``/fred/series/search`` are not this endpoint (bd ReEquity-5nm).
_METADATA_URL = re.compile(r"api\.stlouisfed\.org/fred/series(?=[\"'?])")

#: ``fred_connector`` asked for metadata as ``_api_get_json("series", ...)``: the
#: relative spelling, invisible to a URL sweep -- the same blind spot
#: ``"series/observations"`` closes above for observations.
_RELATIVE_METADATA_CALL = re.compile(r"""\b_api_get_json\(\s*["']/?series["']""")

FRED_CONNECTOR_MODULE = "Live/services/research/fred_connector.py"


def test_the_series_layer_is_the_only_module_that_fetches_fred_series_metadata(repo_root: Path) -> None:
    """FRED series metadata has one fetch path too (bd ReEquity-5nm).

    ``fred_connector.fetch_series_metadata`` requested it with its own
    transport and contract next to ``fred_series._metadata``. It is gone; the
    connector calls ``fetch_fred_series_metadata`` in the series layer.
    """
    live = repo_root / "Live"
    offenders: list[str] = []
    for path in sorted(live.rglob("*.py")):
        relative = path.relative_to(repo_root).as_posix()
        if relative == SERIES_FETCH_MODULE:
            continue
        lines = _code_lines(path.read_text(encoding="utf-8", errors="replace"))
        offenders.extend(f"{relative}: {line}" for line in lines if _METADATA_URL.search(line))
        # Joined, because the call spans lines: ``_api_get_json(`` then ``"series",``.
        for match in _RELATIVE_METADATA_CALL.finditer("\n".join(lines)):
            offenders.append(f"{relative}: {' '.join(match.group(0).split())}")
    assert not offenders, (
        "a module other than the series layer requests FRED series metadata:\n  "
        + "\n  ".join(offenders)
    )


def test_fred_connector_takes_series_metadata_from_the_series_layer(repo_root: Path) -> None:
    """The delegating half: the connector must still GET metadata, from one place."""
    source = _source(repo_root, FRED_CONNECTOR_MODULE)
    lines = _code_lines(source)
    assert not any(line.startswith("def fetch_series_metadata(") for line in lines), (
        "fred_connector grew its own metadata fetcher back"
    )
    assert re.search(r"\bfetch_fred_series_metadata\s*\(", source), (
        "fred_connector no longer calls the series layer's metadata fetch"
    )


def test_the_series_layer_itself_still_sends_identity_headers(monkeypatch) -> None:
    """The guard must not be satisfiable by a fetch path with no User-Agent."""
    agent = "ReEquity-guard/1.0 (+https://example.invalid)"
    monkeypatch.setenv("REEQUITY_USER_AGENT", agent)
    calls = install_fake_session(
        monkeypatch, lambda url: FakeResponse("observation_date,UNRATE\n2025-01-01,4.0\n")
    )
    fetch_fred_observation_rows("UNRATE", cache_ttl_seconds=0)

    assert calls[0]["headers"]["User-Agent"] == agent
    assert calls[0]["headers"]["Accept"] == "text/csv,*/*"
