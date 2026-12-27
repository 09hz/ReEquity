"""Mask secrets in URLs before they go into a message (bd ReEquity-lot).

The one place that decides what counts as a secret in a URL. Every error, log
line or screen that shows a request URL -- the shared HTTP client's errors, the
LLM provider's endpoint, the Settings tab -- routes it through
:func:`redact_url_secrets`, so adding a parameter name here covers them all.

Only the VALUE is masked (``api_key=***``); the scheme, host, path and every
other parameter stay, because an error that hides where it came from cannot be
diagnosed.
"""

from __future__ import annotations

import re

#: Query/form parameter names whose values are credentials. Matched whole and
#: case-insensitively, so ``key`` is masked but ``monkey`` and ``sort_key`` are
#: not. ``UserID`` is BEA's key and ``registrationkey`` is BLS's.
SECRET_PARAMETER_NAMES = (
    "api_key",
    "apikey",
    "api-key",
    "key",
    "token",
    "access_token",
    "refresh_token",
    "id_token",
    "auth",
    "secret",
    "client_secret",
    "password",
    "passwd",
    "userid",
    "registrationkey",
    "signature",
    "sig",
)

_SECRET_PARAMETER = re.compile(
    r"(?i)(?<!\w)("
    + "|".join(re.escape(name) for name in SECRET_PARAMETER_NAMES)
    + r")=[^&#;\s'\"<>)]+"
)

#: ``scheme://user:password@host`` -- the whole userinfo is masked.
_USERINFO = re.compile(r"(?i)\b([a-z][a-z0-9+.\-]*://)[^/@\s'\"<>]+@")


def redact_url_secrets(text: object) -> str:
    """Return ``text`` with every URL secret replaced by ``***``.

    Works on a bare URL or on free text that contains URLs, so a whole error
    message (including a library's own exception text) can be passed in.
    """
    value = _USERINFO.sub(r"\1***@", str(text))
    return _SECRET_PARAMETER.sub(r"\1=***", value)
