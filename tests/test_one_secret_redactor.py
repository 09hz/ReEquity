"""One free-text secret redactor, covering everything the old four caught (bd ReEquity-882).

Four helpers each kept their own regex list for masking secrets in free text
before it reached an LLM or an export:

* ``services/ai/current_strategy_context.py:redact_secrets``
* ``services/ai/strategy_context.py:redact_sensitive_text``
* ``services/ai/advisor.py:_redact_secrets``
* ``services/research/research_context.py:redact_secrets``

They disagreed: ``token=`` leaked through two of them, ``secret:`` through
two, ``sk-`` keys through one, a bare ``Bearer`` token through three, and none
masked a BEA ``UserID`` or a BLS ``registrationkey`` in a URL. AGENTS.md rule
6: one concept, one implementation. They are now one function,
``services.net.redaction.redact_text_secrets``, which delegates URLs to
``redact_url_secrets``.

``UNION_CASES`` below is every pattern any of the four caught (characterized
against the old code before it was deleted; the table is on the bead), plus
the URL secrets ``redact_url_secrets`` already knew. A secret one helper
caught must stay caught.

FINGERPRINTS ARE TOKEN-BOUNDED REGEXES ON COMMENT-STRIPPED SOURCE, so a
docstring that names an old helper (like this one) does not trip the guard.
"""

from __future__ import annotations

import io
import re
import tokenize
from pathlib import Path

import pytest

from services.net.redaction import TEXT_MASK, redact_text_secrets

ROOT = Path(__file__).resolve().parents[1]
SERVICES = ROOT / "Live" / "services"
REDACTION_MODULE = SERVICES / "net" / "redaction.py"

SECRET = "Zq9SECRETvalue77"
SK_KEY = "sk-a1B2c3D4e5F6g7"  # 14 chars after "sk-": the shortest any old helper caught

#: (label, text, the secret that must not survive)
UNION_CASES = [
    ("api_key=V", f"api_key={SECRET}", SECRET),
    ("quoted and spaced", f'API_KEY = "{SECRET}"', SECRET),
    ("api-key: V", f"api-key: {SECRET}", SECRET),
    ("apikey=V", f"apikey={SECRET}", SECRET),
    ("api key: V (space in the name)", f"api key: {SECRET}", SECRET),
    ("OPENAI_API_KEY=V", f"OPENAI_API_KEY={SECRET}", SECRET),
    ("LLM_API_KEY=V", f"LLM_API_KEY={SECRET}", SECRET),
    ("TRADIER_ACCESS_TOKEN=V", f"TRADIER_ACCESS_TOKEN={SECRET}", SECRET),
    ("access_token: V", f"access_token: {SECRET}", SECRET),
    ("access-token=V", f"access-token={SECRET}", SECRET),
    ("token=V", f"token={SECRET}", SECRET),
    ("secret: V", f"secret: {SECRET}", SECRET),
    ("client_secret=V", f"client_secret={SECRET}", SECRET),
    ("password: V", f"password: {SECRET}", SECRET),
    ("PASSWORD=V", f"PASSWORD={SECRET}", SECRET),
    ("comma-joined value", f"password={SECRET},tail{SECRET}", SECRET),
    ("bearer=V", f"bearer={SECRET}", SECRET),
    ("Authorization: Bearer V", f"Authorization: Bearer {SECRET}", SECRET),
    ("authorization=bearer V", f"authorization=bearer {SECRET}", SECRET),
    ("bare Bearer V", f"sent Bearer {SECRET} upstream", SECRET),
    ("sk- key, 24 chars", "sk-a1B2c3D4e5F6g7H8i9J0k1L2", "a1B2c3D4e5F6g7H8i9J0k1L2"),
    ("sk- key, 14 chars", SK_KEY, SK_KEY),
    ("unnamed sk- key in prose", f"my key is {SK_KEY} ok", SK_KEY),
    ('JSON "token": "V"', f'{{"token": "{SECRET}"}}', SECRET),
    ("URL ?api_key=V", f"https://api.example.test/v1?series=DGS10&api_key={SECRET}", SECRET),
    ("URL ?key=V", f"https://api.example.test/v1?series=DGS10&key={SECRET}", SECRET),
    ("URL ?UserID=V (BEA)", f"https://apps.bea.gov/api/data?UserID={SECRET}&method=x", SECRET),
    ("URL ?registrationkey=V (BLS)", f"https://api.bls.gov/x?registrationkey={SECRET}", SECRET),
    ("URL ?sig=V", f"see https://cdn.example.test/f.csv?sig={SECRET}.", SECRET),
    ("URL userinfo", f"postgres://admin:{SECRET}@db.example.test/x", SECRET),
]


@pytest.mark.parametrize(("label", "text", "secret"), UNION_CASES, ids=[c[0] for c in UNION_CASES])
def test_every_secret_any_old_helper_caught_is_still_caught(label, text, secret):
    out = redact_text_secrets(text)
    assert secret not in out, f"{label}: {out!r}"
    assert TEXT_MASK in out, f"{label}: one replacement token, {TEXT_MASK!r}: {out!r}"
    assert "***" not in out, f"{label}: URLs in free text use the same token: {out!r}"


def test_only_the_secret_is_masked():
    assert redact_text_secrets(f'API_KEY = "{SECRET}"') == f'API_KEY = "{TEXT_MASK}"'
    assert (
        redact_text_secrets(f"Authorization: Bearer {SECRET}")
        == f"Authorization: Bearer {TEXT_MASK}"
    )
    assert (
        redact_text_secrets(
            f"GET https://api.example.test/v1?series_id=DGS10&api_key={SECRET}&file_type=json"
        )
        == f"GET https://api.example.test/v1?series_id=DGS10&api_key={TEXT_MASK}&file_type=json"
    )


def test_ordinary_code_and_prose_pass_through_unchanged():
    # ``key=`` outside a URL is Python, not a credential: the URL rules only
    # apply inside URLs.
    text = (
        "rows = sorted(rows, key=lambda r: r[1])\n"
        "max_tokens = 4000\n"
        "Sharpe 1.2, monkey=3, see https://example.test/docs?page=2\n"
    )
    assert redact_text_secrets(text) == text


def test_none_becomes_empty_and_redaction_is_idempotent():
    assert redact_text_secrets(None) == ""
    for _, text, _ in UNION_CASES:
        once = redact_text_secrets(text)
        assert redact_text_secrets(once) == once


# --- every caller masks through it --------------------------------------------


def test_research_context_pack_masks_prompt_and_strategy():
    from services.research.research_context import ResearchContextPack

    pack = ResearchContextPack(user_prompt=f"token={SECRET}", strategy_context=f"secret: {SECRET}")
    text = pack.to_markdown()
    assert SECRET not in text
    assert TEXT_MASK in text


def test_strategy_context_prompt_masks_secrets():
    from services.ai.strategy_context import build_ai_prompt_with_context, build_strategy_context

    ctx = build_strategy_context(
        strategy_text=f'API_KEY = "{SECRET}"\nclass S: pass\n',
        validation_messages=[f"Authorization: Bearer {SECRET}"],
    )
    prompt = build_ai_prompt_with_context(context=ctx, user_question=f"why? api_key={SECRET}")
    assert SECRET not in prompt
    assert "class S: pass" in prompt


def test_runtime_context_masks_secrets():
    from services.ai.current_strategy_context import build_strategy_runtime_context

    ctx = build_strategy_runtime_context(
        strategy_text=f"token={SECRET}",
        user_question=f"sent Bearer {SECRET}",
        validation_messages=[f"https://api.bls.gov/x?registrationkey={SECRET}"],
    )
    assert SECRET not in ctx.to_markdown()
    assert SECRET not in ctx.to_ai_context()


def test_advisor_masks_prompt_and_context_before_the_provider(monkeypatch):
    from services.ai import advisor
    from services.safety.ai_policy import AISafetyDecision

    class _Policy:
        def can_use_llm(self):
            return AISafetyDecision(allowed=True, reason="test")

        def to_safe_dict(self):
            return {}

    sent: list = []

    class _Provider:
        name = "fake"
        model = "fake"

        def generate(self, messages, **kwargs):
            sent.extend(messages)
            return type(
                "R", (), {"content": "ok", "provider": "fake", "model": "fake", "metadata": {}}
            )()

    monkeypatch.setattr(advisor, "get_ai_safety_policy", lambda: _Policy())
    monkeypatch.setattr(advisor, "build_llm_provider", lambda **kwargs: _Provider())
    monkeypatch.setattr(advisor, "describe_llm_provider", lambda provider: {})

    result = advisor.AIAdvisorService().ask(f"password: {SECRET}", context=f"secret={SECRET}")
    assert result.ok
    assert sent and SECRET not in repr(sent)


# --- the old helpers stay gone --------------------------------------------------

#: Names of the four deleted helpers and their private pattern lists.
_OLD_NAMES = (
    "redact_secrets",
    "redact_sensitive_text",
    "_redact_secrets",
    "SECRET_PATTERNS",
    "_SECRET_PATTERNS",
)

#: Defining a free-text redactor: a function whose name says it redacts.
_REDACTOR_DEF = re.compile(r"^\s*def\s+(\w*redact\w*)\s*\(", re.MULTILINE)


def _code_only(path: Path) -> str:
    """Source with comments and string literals removed (docstrings included)."""
    source = path.read_text(encoding="utf-8")
    kept = []
    for tok in tokenize.generate_tokens(io.StringIO(source).readline):
        if tok.type in (tokenize.COMMENT, tokenize.STRING):
            kept.append(" ")
        elif tok.type in (tokenize.NL, tokenize.NEWLINE):
            kept.append("\n")
        else:
            kept.append(tok.string + " ")
    return "".join(kept)


def _python_files():
    for base in (ROOT / "Live", ROOT / "tests"):
        for path in base.rglob("*.py"):
            if "docs" in path.relative_to(ROOT).parts:
                continue
            yield path


def test_the_old_helper_names_are_gone_everywhere():
    offenders = []
    for path in _python_files():
        code = _code_only(path)
        for name in _OLD_NAMES:
            if re.search(rf"(?<![\w.]){re.escape(name)}\b", code):
                offenders.append(f"{path.relative_to(ROOT)}: {name}")
    assert not offenders, "use services.net.redaction.redact_text_secrets: " + ", ".join(offenders)


def test_services_define_exactly_one_free_text_redactor():
    defined = {}
    for path in SERVICES.rglob("*.py"):
        for name in _REDACTOR_DEF.findall(_code_only(path)):
            defined.setdefault(name, []).append(str(path.relative_to(ROOT)))
    assert defined == {
        "redact_url_secrets": [str(REDACTION_MODULE.relative_to(ROOT))],
        "redact_text_secrets": [str(REDACTION_MODULE.relative_to(ROOT))],
    }
