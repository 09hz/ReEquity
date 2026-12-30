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

SEC is the one exception, and not by preference: it answers HTTP 403 to that
identity (bd ReEquity-6ib). Requests to sec.gov carry a contact email instead,
built by :func:`sec_user_agent` from the address the setup panel saves. That
builder lives here too, so there is still exactly one place a User-Agent is
assembled.

Read the environment at CALL time, never at import
--------------------------------------------------
``sec_newsroom_adapter`` previously built its header dict at module import, so
setting ``SEC_USER_AGENT`` after the first import had no effect and the
placeholder was sent anyway. Everything here is a function for that reason.
"""
from __future__ import annotations

import os
import re
from urllib.parse import urlsplit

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
    """The User-Agent to send to any external research data source but SEC.

    SEC refuses this identity; see :func:`sec_user_agent`.
    """
    return configured_identity() or DEFAULT_USER_AGENT


def research_headers(accept: str = "application/json", **extra: str) -> dict[str, str]:
    """Outbound headers for a research request, identity included.

    Callers pass ``accept`` rather than assembling a dict, so a new call site
    cannot forget the User-Agent -- which is how BLS ended up sending
    ``python-requests`` to a federal API.
    """
    headers = {"User-Agent": research_user_agent(), "Accept": accept}
    headers.update(extra)
    return headers


# --------------------------------------------------------------------------
# SEC EDGAR (bd ReEquity-6ib)
# --------------------------------------------------------------------------
# SEC answered HTTP 403 to the URL-only identity above: its fair-access policy
# asks automated clients for a declared contact ADDRESS, in the form
# ``Sample Company Name AdminContact@example.com``, and it enforces that. The
# URL stays the right answer for every other source (owner decision,
# bd ReEquity-c9v), so SEC gets its own builder here rather than a second
# default -- this module is still the only place a User-Agent is assembled
# (AGENTS.md rule 6).
#
# The contact comes from the SEC contact field of the setup panel
# (bd ReEquity-bhp), which writes REEQUITY_USER_AGENT. With nothing configured
# the callers raise SecContactMissing instead of sending a request SEC will
# refuse: a clear instruction beats an opaque 403.

#: The name half of SEC's ``Name email@domain`` form.
SEC_PRODUCT_NAME = "ReEquity"

#: Shown to the user, so it names the screen that fixes it.
SEC_CONTACT_MISSING_MESSAGE = (
    "SEC EDGAR needs a contact email: set it in Settings > Setup"
)

#: ``sec.gov`` and every subdomain of it (www., data.).
SEC_HOST_SUFFIX = "sec.gov"

_EMAIL_PATTERN = re.compile(r"[A-Za-z0-9._%+'-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")

#: Characters that mark the conventional bot form ``Name/Version (+URL)``. A
#: configured value without them is already SEC's plain contact form.
_BOT_FORM_CHARACTERS = "/()"


class SecContactMissing(RuntimeError):
    """No contact email is configured, so no SEC request may be sent.

    Raised in place of the request itself. Every SEC caller already degrades on
    an exception (the Symbol Explorer falls back to its catalog, the newsroom
    writes an evidence card), so the message is what the user reads.
    """


def configured_identity() -> str:
    """The identity string the user configured, or ``""`` when there is none."""
    for name in _ENV_VARS:
        value = os.getenv(name, "").strip()
        if value:
            return value
    return ""


def sec_contact_email() -> str:
    """The contact address inside the configured identity, or ``""``.

    The setup panel stores either a bare address or a whole User-Agent, so the
    address is read out of whatever shape is there rather than assumed.
    """
    match = _EMAIL_PATTERN.search(configured_identity())
    return match.group(0) if match else ""


def sec_user_agent() -> str:
    """The User-Agent for sec.gov: ``"ReEquity you@example.org"``.

    A configured identity that is already SEC's plain ``Name email@domain``
    form is sent verbatim -- an explicit override wins. The bot form the rest
    of the app uses is rebuilt into the form SEC accepts.

    :raises SecContactMissing: when no contact email is configured.
    """
    email = sec_contact_email()
    if not email:
        raise SecContactMissing(SEC_CONTACT_MISSING_MESSAGE)
    configured = configured_identity()
    if configured != email and not any(c in configured for c in _BOT_FORM_CHARACTERS):
        return configured
    return f"{SEC_PRODUCT_NAME} {email}"


def sec_headers(accept: str = "application/json", **extra: str) -> dict[str, str]:
    """Outbound headers for a request to sec.gov.

    Raises before anything is sent when no contact is configured, so the caller
    reports a reason instead of a 403.
    """
    headers = {
        "User-Agent": sec_user_agent(),
        "Accept": accept,
        "Accept-Encoding": "gzip, deflate",
    }
    headers.update(extra)
    return headers


def is_sec_url(url: str) -> bool:
    """True for sec.gov and its subdomains, so the client can enforce the above."""
    host = urlsplit(str(url or "")).hostname or ""
    host = host.lower()
    return host == SEC_HOST_SUFFIX or host.endswith(f".{SEC_HOST_SUFFIX}")
