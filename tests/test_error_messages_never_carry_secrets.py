"""No API key, token or password reaches an error message, log line or screen (bd ReEquity-lot).

Error text from the shared HTTP client travels far: into ``str(exc)`` in a
FRED summary that lands in the Newsroom brief, into a source-health reason on
the Settings tab, into a background job's stored traceback. Every one of those
is user-visible, so a secret in a request URL must be masked before the URL is
put into any message -- while the scheme, host, path and harmless parameters
stay, because an error that hides where it came from is useless.

Entirely offline: the ``requests.Session`` is a fake.
"""

from __future__ import annotations

import traceback

import pytest
import requests
from fake_http import FakeResponse, install_fake_session
from requests.structures import CaseInsensitiveDict

from services.net import http_client
from services.net.redaction import redact_url_secrets

SECRET = "SECRET123"

#: Every parameter name the brief requires masked, in more than one case.
SECRET_PARAMETERS = [
    "api_key",
    "API_KEY",
    "apikey",
    "ApiKey",
    "api-key",
    "key",
    "Key",
    "token",
    "access_token",
    "Access_Token",
    "secret",
    "password",
    "client_secret",
    "CLIENT_SECRET",
    "UserID",
    "registrationkey",
]


class _Raw:
    def __init__(self, status: int, url: str) -> None:
        self.status_code = status
        self.content = b"Bad Request"
        self.headers = CaseInsensitiveDict()
        self.url = url

    def close(self) -> None:
        pass


class _Session:
    def __init__(self, answer) -> None:
        self.answer = answer

    def request(self, method, url, **kwargs):
        if isinstance(self.answer, Exception):
            raise self.answer
        return _Raw(self.answer, url)


def _client(answer) -> http_client.HttpClient:
    return http_client.HttpClient(
        session=_Session(answer), sleep=lambda seconds: None, jitter=lambda low, high: 0.0
    )


def _assert_masked(text: str, name: str) -> None:
    assert SECRET not in text
    assert "example.test" in text and "/v1/data" in text, "the host and path must survive"
    assert f"{name}=***" in text
    assert "series_id=DGS10" in text, "a harmless parameter must survive"


# --- the helper ---------------------------------------------------------------


@pytest.mark.parametrize("name", SECRET_PARAMETERS)
def test_every_secret_looking_parameter_is_masked(name: str) -> None:
    text = redact_url_secrets(
        f"https://example.test/v1/data?series_id=DGS10&{name}={SECRET}&file_type=json"
    )
    _assert_masked(text, name)
    assert "file_type=json" in text


def test_parameters_that_merely_end_in_key_are_not_masked() -> None:
    url = "https://example.test/v1/data?monkey=1&sort_key=date&series_id=DGS10"
    assert redact_url_secrets(url) == url


def test_credentials_in_the_authority_are_masked() -> None:
    text = redact_url_secrets(f"https://user:{SECRET}@example.test/v1/data?series_id=DGS10")
    assert SECRET not in text
    assert "example.test/v1/data?series_id=DGS10" in text


def test_a_secret_is_masked_up_to_the_fragment() -> None:
    text = redact_url_secrets(f"https://example.test/v1/data?key={SECRET}#top")
    assert SECRET not in text
    assert text.endswith("key=***#top")


# --- every error the client raises ---------------------------------------------


@pytest.mark.parametrize("name", SECRET_PARAMETERS)
def test_an_http_error_status_never_carries_the_secret(name: str) -> None:
    url = f"https://example.test/v1/data?series_id=DGS10&{name}={SECRET}"
    with pytest.raises(http_client.StatusError) as caught:
        _client(400).get(url)
    _assert_masked(str(caught.value), name)
    _assert_masked(caught.value.url, name)


def test_a_secret_passed_as_params_never_reaches_the_message() -> None:
    with pytest.raises(http_client.StatusError) as caught:
        _client(403).get(
            "https://example.test/v1/data",
            params={"series_id": "DGS10", "access_token": SECRET},
        )
    _assert_masked(str(caught.value), "access_token")


def test_exhausted_retries_never_carry_the_secret() -> None:
    with pytest.raises(http_client.RetriesExhausted) as caught:
        _client(503).get(f"https://example.test/v1/data?series_id=DGS10&client_secret={SECRET}")
    _assert_masked(str(caught.value), "client_secret")


def test_a_network_failure_never_carries_the_secret_even_in_its_traceback() -> None:
    """requests puts the full URL into its own exception text; chaining that
    exception as ``__cause__`` would print the key in every logged traceback."""
    url = f"https://example.test/v1/data?series_id=DGS10&key={SECRET}"
    failure = requests.ConnectionError(f"Max retries exceeded with url: {url}")
    with pytest.raises(http_client.NetworkError) as caught:
        _client(failure).get(url)
    _assert_masked(str(caught.value), "key")
    rendered = "".join(traceback.format_exception(caught.value))
    assert SECRET not in rendered
    assert caught.value.cause_name == "ConnectionError"


def test_an_unpreparable_url_with_params_never_carries_the_secret() -> None:
    with pytest.raises(http_client.HttpError) as caught:
        _client(200).get(f"example.test/v1/data?password={SECRET}", params={"series_id": "DGS10"})
    assert SECRET not in str(caught.value)
    assert SECRET not in "".join(traceback.format_exception(caught.value))


# --- callers that put the error in front of the user --------------------------


def test_the_fred_summary_error_does_not_contain_the_key(monkeypatch) -> None:
    from services.research import fred_connector
    from services.research.series import clear_series_cache

    clear_series_cache()
    install_fake_session(monkeypatch, lambda url: FakeResponse("Bad Request", status=400))
    try:
        summary = fred_connector.summarize_fred_series("DGS10", title="t", api_key=SECRET)
    finally:
        clear_series_cache()

    assert summary.error
    assert SECRET not in summary.error
    assert "https://api.stlouisfed.org/fred/series?" in summary.error
    assert "api_key=***" in summary.error


def _provider(base_url: str):
    from services.llm.openai_compatible_provider import OpenAICompatibleLLMProvider

    return OpenAICompatibleLLMProvider(base_url=base_url, api_key="bearer-secret", model="m")


KEYED_LLM_URL = f"https://llm.example.test/v1?key={SECRET}"


def test_an_llm_connection_failure_does_not_contain_a_key_in_the_base_url(monkeypatch) -> None:
    def refuse(url):
        raise requests.ConnectionError(f"refused: {url}")

    install_fake_session(monkeypatch, refuse)
    with pytest.raises(RuntimeError) as caught:
        _provider(KEYED_LLM_URL).generate([{"role": "user", "content": "hi"}])
    assert SECRET not in str(caught.value)
    assert "llm.example.test" in str(caught.value)
    assert SECRET not in "".join(traceback.format_exception(caught.value))


def test_an_llm_http_error_does_not_contain_a_key_in_the_base_url(monkeypatch) -> None:
    from services.llm.openai_compatible_provider import LLMProviderHTTPError

    install_fake_session(monkeypatch, lambda url: FakeResponse("{}", status=401))
    with pytest.raises(LLMProviderHTTPError) as caught:
        _provider(KEYED_LLM_URL).generate([{"role": "user", "content": "hi"}])
    assert SECRET not in str(caught.value)
    assert SECRET not in caught.value.endpoint
    assert "llm.example.test" in caught.value.endpoint


def test_the_llm_provider_description_does_not_contain_a_key() -> None:
    described = str(_provider(KEYED_LLM_URL).describe())
    assert SECRET not in described
    assert "llm.example.test" in described


def test_the_settings_tab_does_not_show_a_key_in_the_llm_base_url(monkeypatch) -> None:
    from ui.settings_ui import build_settings_tab

    monkeypatch.setenv("LLM_BASE_URL", KEYED_LLM_URL)
    rendered = str(build_settings_tab())
    assert SECRET not in rendered
    assert "llm.example.test" in rendered
