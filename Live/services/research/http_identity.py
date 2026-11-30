"""The single source of truth for how ReEquity identifies itself to data sources.

bd ReEquity-zna.5 (brand leak) and bd ReEquity-c9v (placeholder contact).

Before this module there were ten hard-coded User-Agent literals across eight
files, in six mutually different spellings, four of them carrying
``contact@example.com`` -- an address nobody owns -- to SEC endpoints. Two more
call sites sent no User-Agent at all, so BLS and parts of FRED received
``python-requests/x.y``. There was no shared header builder; every caller built
its own dict inline. That is why fixing the string had to mean fixing the
duplication (AGENTS.md rule 6: two implementations of one concept is a bug).

The policy, in one place
------------------------
SEC's access policy asks automated clients to declare who they are and offer a
way to be contacted about traffic. A URL satisfies that: it is contactable, it
is stable, and it does not publish a personal address in a public repository --
which is why the owner chose a project URL over an email. The format is the
conventional bot form, ``Name/Version (+URL)``, so it parses the way operators'
log tooling expects.

Read the environment at CALL time, never at import
--------------------------------------------------
``sec_newsroom_adapter`` previously built its header dict at module import, so
setting ``SEC_USER_AGENT`` after the first import had no effect and the
placeholder was sent anyway. Everything here is a function for that reason.
"""
from __future__ import annotations

import os

#: Where a source operator can find out what this traffic is. Contactable
#: without publishing a personal address.
PROJECT_URL = "https://github.com/09hz/ReEquity"

#: Bumped by hand. The repo has no version constant anywhere (pyproject.toml
#: deliberately omits a [project] table), so this is the only one; it describes
#: the HTTP client's identity, not the product release.
USER_AGENT_VERSION = "1.0"

DEFAULT_USER_AGENT = f"ReEquity/{USER_AGENT_VERSION} (+{PROJECT_URL})"

#: Checked in order. REEQUITY_USER_AGENT is the current name; SEC_USER_AGENT is
#: kept because it is the one the README already documents and may be set in a
#: live environment, so dropping it would silently revert a configured value.
_ENV_VARS = ("REEQUITY_USER_AGENT", "SEC_USER_AGENT")


def research_user_agent() -> str:
    """The User-Agent to send to any external research data source."""
    for name in _ENV_VARS:
        value = os.getenv(name, "").strip()
        if value:
            return value
    return DEFAULT_USER_AGENT


def research_headers(accept: str = "application/json", **extra: str) -> dict[str, str]:
    """Outbound headers for a research request, identity included.

    Callers pass ``accept`` rather than assembling a dict, so a new call site
    cannot forget the User-Agent -- which is how BLS ended up sending
    ``python-requests`` to a federal API.
    """
    headers = {"User-Agent": research_user_agent(), "Accept": accept}
    headers.update(extra)
    return headers
