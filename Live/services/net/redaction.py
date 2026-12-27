"""Mask secrets before text goes into a message, an export or an LLM prompt.

The one place that decides what counts as a secret. Two entry points:

* :func:`redact_url_secrets` (bd ReEquity-lot) -- for a URL, or an error
  message that contains URLs. Every error, log line or screen that shows a
  request URL -- the shared HTTP client's errors, the LLM provider's endpoint,
  the Settings tab -- routes it through here, so adding a parameter name to
  :data:`SECRET_PARAMETER_NAMES` covers them all. Only the VALUE is masked
  (``api_key=***``); the scheme, host, path and every other parameter stay,
  because an error that hides where it came from cannot be diagnosed.

* :func:`redact_text_secrets` (bd ReEquity-882) -- for free text: a strategy
  script, backtest output, a user's question, an AI context pack. It masks
  ``name=value`` / ``name: value`` credentials, bearer tokens and ``sk-`` API
  keys, and hands every URL inside the text to :func:`redact_url_secrets`.
  It replaced four helpers that each kept their own pattern list (in
  ``services/ai/current_strategy_context``, ``services/ai/strategy_context``,
  ``services/ai/advisor`` and ``services/research/research_context``) and
  covers the UNION of what they caught.
"""

from __future__ import annotations

import re

#: What :func:`redact_url_secrets` puts in place of a secret by default.
URL_MASK = "***"

#: What :func:`redact_text_secrets` puts in place of a secret -- in free text
#: and in any URL inside it, so one output never mixes two tokens. Nothing
#: downstream parses it; it is there for a person or an LLM to read.
TEXT_MASK = "[REDACTED]"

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

#: A URL inside free text. Only these spans get the URL parameter rules: in
#: prose or code, ``key=`` is ``sorted(rows, key=...)``, not a credential.
_URL = re.compile(r"(?i)\b[a-z][a-z0-9+.\-]*://[^\s'\"<>]+")

#: Credential names in free text. Deliberately NOT word-bounded on the left, so
#: ``OPENAI_API_KEY``, ``LLM_API_KEY``, ``TRADIER_ACCESS_TOKEN`` and
#: ``client_secret`` are all caught by the name they end in.
_TEXT_SECRET_NAMES = r"(?:api[_\- ]?key|access[_\-]?token|token|secret|password|bearer)"

#: The characters a masked value runs over. Stops at whitespace, quotes and URL
#: delimiters; commas and semicolons are swallowed, because a value one of the
#: old helpers masked whole (``password=abc,def``) must not leak its tail.
_VALUE = r"[^\s'\"&#<>]+"

#: ``name = value``, ``name: "value"``, ``"name": "value"`` (JSON / dict
#: literal). The name, separator and opening quote are kept and the closing
#: quote is left alone, so ``API_KEY = "sk-..."`` stays valid Python.
_TEXT_SECRET_ASSIGNMENT = re.compile(
    r"(?i)(" + _TEXT_SECRET_NAMES + r"['\"]?\s*[:=]\s*['\"]?)" + _VALUE
)

#: ``Authorization: Bearer <token>`` and a bare ``Bearer <token>``.
_BEARER_TOKEN = re.compile(r"(?i)(bearer\s+)" + _VALUE)

#: OpenAI-style keys wherever they appear, named or not.
_SK_KEY = re.compile(r"sk-[A-Za-z0-9_\-]{12,}")


def redact_url_secrets(text: object, mask: str = URL_MASK) -> str:
    """Return ``text`` with every URL secret replaced by ``mask``.

    Works on a bare URL or on free text that contains URLs, so a whole error
    message (including a library's own exception text) can be passed in.
    """
    value = _USERINFO.sub(lambda m: f"{m.group(1)}{mask}@", str(text))
    return _SECRET_PARAMETER.sub(lambda m: f"{m.group(1)}={mask}", value)


def redact_text_secrets(text: object) -> str:
    """Return free text with every credential replaced by :data:`TEXT_MASK`.

    ``None`` becomes ``""``. Only the secret is masked: the name it was
    assigned to and the text around it stay, so a redacted strategy script or
    prompt still reads the same to a person or an LLM.
    """
    value = "" if text is None else str(text)
    value = _URL.sub(lambda m: redact_url_secrets(m.group(0), mask=TEXT_MASK), value)
    value = _SK_KEY.sub(TEXT_MASK, value)
    value = _TEXT_SECRET_ASSIGNMENT.sub(lambda m: m.group(1) + TEXT_MASK, value)
    return _BEARER_TOKEN.sub(lambda m: m.group(1) + TEXT_MASK, value)
