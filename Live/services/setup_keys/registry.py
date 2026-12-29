"""The one list of keys the setup form asks for (bd ReEquity-bhp).

Both the first-run "Connect your data sources" prompt and the Settings
"API keys and identity" section render from ``SETUP_KEYS``; there is no second
list. Each name is the exact environment variable its consumer reads -- a test
(tests/test_setup_keys_registry_matches_consumers.py) proves that by setting the
variable and asking the consumer, so a rename on either side fails loudly.

Broker credentials are deliberately absent. ReEquity is a research tool, not a
broker (AGENTS.md, bd ReEquity-8ez): IBKR appears only as the market-data
connection (host, port, client id), and no order or account key is collected.
"""

from __future__ import annotations

from dataclasses import dataclass, field

GROUP_DATA = "Research data"
GROUP_AI = "AI advisor"
GROUP_IBKR = "IBKR market data connection"

GROUPS: tuple[str, ...] = (GROUP_DATA, GROUP_AI, GROUP_IBKR)

GROUP_NOTES: dict[str, str] = {
    GROUP_AI: (
        "The advisor also needs AI_FEATURES_ENABLED=true, a safety lock that "
        "is not set from here. LLM_API_KEY wins over OPENAI_API_KEY; "
        "OPENAI_API_KEY is still honoured when LLM_API_KEY is empty."
    ),
    GROUP_IBKR: (
        "The connection is made when the app starts, so these apply on restart. "
        "IBKR stays required: the app does not boot without a gateway."
    ),
}


@dataclass(frozen=True)
class SetupKey:
    #: The environment variable, exactly as the consumer reads it.
    name: str
    label: str
    #: Write-only from the browser: password input, never pre-filled, and the
    #: server only ever reports "set" / "not set".
    secret: bool
    #: Who reads it, shown next to the field.
    consumer: str
    #: True when the value is read once at startup, so saving needs a restart.
    restart: bool
    group: str
    placeholder: str = ""
    #: Field width class from the stylesheet (field-num / -md / -lg).
    width: str = "field-lg"
    #: A fixed set of values renders as a dropdown instead of a text box.
    choices: tuple[str, ...] = field(default_factory=tuple)
    #: Non-secret values that may still embed a credential (``?key=``) are
    #: shown through services.net.redaction rather than verbatim.
    redact_display: bool = False
    #: "int" for values that must parse as an integer.
    kind: str = "text"


SETUP_KEYS: tuple[SetupKey, ...] = (
    SetupKey(
        name="FRED_API_KEY",
        label="FRED API key",
        secret=True,
        consumer="Economic Trends, Newsroom and Research Analyst FRED series",
        restart=False,
        group=GROUP_DATA,
        placeholder="32-character key from fred.stlouisfed.org",
    ),
    SetupKey(
        name="REEQUITY_USER_AGENT",
        label="Contact for SEC EDGAR / OpenAlex",
        secret=False,
        consumer="User-Agent sent to SEC EDGAR, OpenAlex and other research sources",
        restart=False,
        group=GROUP_DATA,
        placeholder="you@example.com, or a full User-Agent string",
    ),
    SetupKey(
        name="LLM_PROVIDER",
        label="AI provider",
        secret=False,
        consumer="AI advisor and Research Analyst",
        restart=False,
        group=GROUP_AI,
        width="field-md",
        choices=("openai", "openai-compatible", "ollama", "lmstudio", "none"),
    ),
    SetupKey(
        name="LLM_API_KEY",
        label="AI provider API key",
        secret=True,
        consumer="AI advisor and Research Analyst",
        restart=False,
        group=GROUP_AI,
    ),
    SetupKey(
        name="LLM_MODEL",
        label="AI model",
        secret=False,
        consumer="AI advisor and Research Analyst",
        restart=False,
        group=GROUP_AI,
        width="field-md",
        placeholder="e.g. gpt-4o-mini or llama3.1",
    ),
    SetupKey(
        name="LLM_BASE_URL",
        label="AI base URL",
        secret=False,
        consumer="AI advisor and Research Analyst (blank uses the provider default)",
        restart=False,
        group=GROUP_AI,
        placeholder="e.g. http://127.0.0.1:11434/v1",
        redact_display=True,
    ),
    SetupKey(
        name="IBKR_HOST",
        label="IBKR host",
        secret=False,
        consumer="Market data connection (TWS / IB Gateway)",
        restart=True,
        group=GROUP_IBKR,
        width="field-md",
        placeholder="127.0.0.1",
    ),
    SetupKey(
        name="IBKR_PORT",
        label="IBKR port",
        secret=False,
        consumer="Market data connection (TWS / IB Gateway)",
        restart=True,
        group=GROUP_IBKR,
        width="field-num",
        placeholder="4001",
        kind="int",
    ),
    SetupKey(
        name="IBKR_CLIENT_ID",
        label="IBKR client id",
        secret=False,
        consumer="Market data connection (blank picks a random id per session)",
        restart=True,
        group=GROUP_IBKR,
        width="field-num",
        placeholder="random",
        kind="int",
    ),
)

KEYS_BY_NAME: dict[str, SetupKey] = {key.name: key for key in SETUP_KEYS}


def keys_in_group(group: str) -> list[SetupKey]:
    return [key for key in SETUP_KEYS if key.group == group]
