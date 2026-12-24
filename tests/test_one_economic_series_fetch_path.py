"""No site has re-grown its own fetch for a wired series source.

bd ReEquity-liz.11 slice B, the sibling of ``test_one_fred_fetch_path.py``.
That file protects FRED; this one protects BLS, Treasury Fiscal Data, the World
Bank and BEA, each of which now has exactly one fetch path in
``services/research/series/``.

The mechanism this repo keeps dying of is not writing the wrong code, it is
pasting the right code NEXT TO the old code: 72 of 204 patch notes here are
remedial, and slice A found a fourth FRED fetcher the bead had not counted. So
this is a mechanical whole-tree sweep rather than a note in a document.

FINGERPRINTS ARE WHOLE STRIPPED LINES OR TOKEN-BOUNDED REGEXES, NEVER BARE
SUBSTRINGS. ``"import re" in source`` is satisfied by
``import register_existing_file``, so a loose substring guard passes on a file
containing nothing of what you think it does.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from fake_http import FakeResponse, install_fake_session

from services.research.series.transport import read_url

#: The one module allowed to construct a request per source, and the one module
#: allowed to build the headers for all of them.
SERIES_PACKAGE = "Live/services/research/series"
TRANSPORT_MODULE = f"{SERIES_PACKAGE}/transport.py"
FRED_MODULE = f"{SERIES_PACKAGE}/fred_series.py"

#: Endpoint spellings that mean "this file fetches that source itself". Chosen
#: as API HOSTNAMES and query shapes rather than function names, because a
#: re-grown fetcher will not be called what the old one was called.
SOURCE_ENDPOINTS = {
    "BLS": ("api.bls.gov",),
    "Treasury Fiscal Data": ("api.fiscaldata.treasury.gov",),
    "World Bank": ("api.worldbank.org",),
    "BEA": ("apps.bea.gov/api",),
}

#: urllib and requests call forms. Token-bounded so ``urlopen`` inside a longer
#: word does not match, and comments are stripped before matching.
#:
#: The shared client's own call forms are listed too, since bd ReEquity-liz.7.
#: The rule this file enforces is "one fetch path in the series package", and
#: after that bead the way to break it is no longer a raw urlopen -- it is a new
#: series module calling ``http_client.get`` directly and bypassing
#: ``transport.read_url``, which would carry the identity headers and therefore
#: look entirely correct while making the second fetch path this test exists to
#: forbid.
_REQUEST_FORMS = (
    re.compile(r"\burlopen\s*\("),
    re.compile(r"\bRequest\s*\("),
    re.compile(r"\brequests\.(get|post|put|request)\s*\("),
    re.compile(r"\burlretrieve\s*\("),
    re.compile(r"\bhttp_client\.(get|post|request)\s*\("),
)

#: ``bls_newsroom_adapter`` posted to api.bls.gov itself until slice B. It now
#: builds its cards from the series layer, and that delegation is asserted
#: positively below -- deleting the fetch is only half the requirement, because
#: a module that stopped fetching AND stopped delegating would pass every
#: absence check while quietly doing nothing (``bars_adapter.py``, the
#: cautionary case AGENTS.md rule 4 cites).
DELEGATING_MODULES = ("Live/services/research/bls_newsroom_adapter.py",)


def _code_lines(source: str) -> list[str]:
    """Stripped, non-blank lines with whole-line comments removed.

    Docstrings are NOT stripped: prose is allowed to name the endpoint a module
    used to call, so every assertion here is scoped to a code construct.
    """
    lines = []
    for raw in source.splitlines():
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        lines.append(stripped)
    return lines


def _python_files(repo_root: Path) -> list[tuple[str, list[str]]]:
    files = []
    for path in sorted((repo_root / "Live").rglob("*.py")):
        relative = path.relative_to(repo_root).as_posix()
        files.append((relative, _code_lines(path.read_text(encoding="utf-8", errors="replace"))))
    return files


@pytest.mark.parametrize("source_name,endpoints", sorted(SOURCE_ENDPOINTS.items()))
def test_one_module_fetches_each_source(repo_root: Path, source_name: str, endpoints: tuple[str, ...]) -> None:
    """A whole-tree sweep: no second module may name the endpoint in CODE.

    Both halves of a fetch are caught -- a line that names the host while
    constructing a request, and a line that merely ASSIGNS a full URL to a
    constant, which is how every fetcher in this repo was actually spelled. The
    assignment arm requires a scheme, so an allowlist entry of a bare hostname
    (``evidence_packet`` has several) is not mistaken for a fetcher.
    """
    offenders: list[str] = []
    for relative, lines in _python_files(repo_root):
        if relative.startswith(SERIES_PACKAGE + "/"):
            continue
        for line in lines:
            if not any(endpoint in line for endpoint in endpoints):
                continue
            if any(form.search(line) for form in _REQUEST_FORMS) or (
                "=" in line and "http" in line
            ):
                offenders.append(f"{relative}: {line}")
    assert not offenders, (
        f"a module outside the series package is fetching {source_name} on its own:\n  "
        + "\n  ".join(offenders)
        + f"\n{source_name} has one fetch path in {SERIES_PACKAGE}/. Call it; do not "
        "paste a second implementation next to it."
    )


@pytest.mark.parametrize("relative", DELEGATING_MODULES)
def test_a_delegating_module_builds_no_http_request(repo_root: Path, relative: str) -> None:
    path = repo_root / relative
    assert path.exists(), f"{relative} does not exist; update this guard's module list"
    offenders = [
        line
        for line in _code_lines(path.read_text(encoding="utf-8"))
        if any(form.search(line) for form in _REQUEST_FORMS)
    ]
    assert not offenders, (
        f"{relative} constructs an HTTP request again:\n  " + "\n  ".join(offenders)
    )


@pytest.mark.parametrize("relative", DELEGATING_MODULES)
def test_a_delegating_module_imports_no_transport(repo_root: Path, relative: str) -> None:
    """Exact stripped lines, so a longer identifier cannot satisfy this."""
    forbidden = {
        "import requests",
        "import urllib.request",
        "from urllib.request import Request, urlopen",
        "from urllib.request import urlopen",
        "from urllib.request import Request",
    }
    present = sorted(forbidden & set(_code_lines((repo_root / relative).read_text(encoding="utf-8"))))
    assert not present, f"{relative} re-imported a transport: {present}"


def test_the_bls_adapter_actually_calls_the_series_layer(repo_root: Path) -> None:
    """The positive half: it must still DO the thing it stopped doing itself."""
    source = (repo_root / "Live/services/research/bls_newsroom_adapter.py").read_text(encoding="utf-8")
    assert "from services.research.series import (" in source or (
        "from services.research.series import" in source
    ), "the BLS adapter no longer imports the series layer"
    assert re.search(r"\bfetch_bls_series_batch\s*\(", source), (
        "the BLS adapter imports the series layer but never calls it; a module "
        "that fetches nothing and delegates nothing is bars_adapter.py again"
    )


def test_every_series_fetch_goes_through_the_one_transport(repo_root: Path) -> None:
    """Inside the package too: only ``transport`` builds a request.

    FRED used to be listed here as a known exception, because its ``_read_url``
    was the monkeypatch point a dozen slice A tests bound to and a line another
    test asserted on verbatim. bd ReEquity-liz.7 made ``_read_url`` a one-line
    delegate to ``transport.read_url``, so the exception has no subject left and
    is removed rather than kept as decoration -- a stale exemption reads as a
    live one, and this list may only ever shrink.
    """
    known = {TRANSPORT_MODULE}
    offenders: list[str] = []
    for path in sorted((repo_root / SERIES_PACKAGE).rglob("*.py")):
        relative = path.relative_to(repo_root).as_posix()
        if relative in known:
            continue
        for line in _code_lines(path.read_text(encoding="utf-8")):
            if any(form.search(line) for form in _REQUEST_FORMS):
                offenders.append(f"{relative}: {line}")
    assert not offenders, (
        "a series module builds its own request instead of calling transport.read_url:\n  "
        + "\n  ".join(offenders)
    )


def test_the_transport_builds_its_headers_inside_the_call(monkeypatch) -> None:
    """The guard must not be satisfiable by a fetch path with no User-Agent.

    Two different identities set after import: a header dict frozen at module
    level, the bug ``http_identity`` was written to end, could not send both.
    """
    calls = install_fake_session(monkeypatch, lambda url: FakeResponse("{}"))
    for agent in ("First/1.0 (+https://example.invalid)", "Second/2.0 (+https://example.invalid)"):
        monkeypatch.setenv("REEQUITY_USER_AGENT", agent)
        read_url(
            "https://example.invalid/series",
            accept="application/x-probe",
            data=b"{}",
            content_type="application/json",
        )
        sent = calls[-1]["headers"]
        assert sent["User-Agent"] == agent
        assert sent["Accept"] == "application/x-probe"
        assert sent["Content-Type"] == "application/json"


def test_every_wired_fetcher_is_reachable_through_the_catalog() -> None:
    """Rule 4: a module nothing imports is not progress.

    The series modules must be reachable the way a consumer actually reaches
    them -- by asking the catalog -- not only by importing them by name, which
    is how three independent FRED fetchers grew.
    """
    from services.research.sources import catalog

    wired = {source.key for source in catalog.all_sources() if source.has_series}
    assert wired == {"fred", "bls", "bea", "treasury", "worldbank"}
