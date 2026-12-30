"""Screen code asks ``ui.figures`` for a signed number; it does not spell one.

Why (bd ReEquity-3d0.8): the sign-is-not-only-colour rule only holds if every
panel goes through ``Live/ui/figures.py``. A fresh ``f"{delta:+.2f}"`` in a
callback is the regression -- it produces a plus sign today and silently
diverges from the module's NaN, blank and parenthesis behaviour tomorrow.

Scope is the screen layer: ``Live/ui/``, the ``Live/callbacks*.py`` modules,
and the callback/UI modules under ``Live/services/``. Report writers
(Markdown and log text under ``services/ai/``) are prose, not figure columns,
and are deliberately out of scope -- see ALLOWED.
"""

from __future__ import annotations

import re
from pathlib import Path

LIVE = Path(__file__).resolve().parents[1] / "Live"

#: A Python format spec that writes a sign: ``{x:+.2f}``, ``{x:+,.0f}``.
SIGNED_SPEC = re.compile(r":\+[,.0-9]*[fdeg]")

#: path -> why it may still write its own sign.
ALLOWED: dict[str, str] = {
    # Markdown run reports, not a rendered panel: no CSS, no colour, and the
    # reader is a file rather than a screen.
    "services/ai/auto_lab_orchestrator/mutation_reporter.py": "Markdown mutation report text",
}


def _screen_files() -> list[Path]:
    candidates: list[Path] = []
    candidates += sorted((LIVE / "ui").rglob("*.py"))
    candidates += sorted(LIVE.glob("callbacks*.py"))
    candidates += [
        path
        for path in sorted((LIVE / "services").rglob("*.py"))
        if "callbacks" in path.name or path.name.endswith("_ui.py") or path.name == "ui.py"
    ]
    return [
        path
        for path in candidates
        if "docs" not in path.parts
        and not path.name.startswith("test_")
        and "self_test" not in path.name
    ]


def test_no_screen_module_writes_its_own_sign() -> None:
    offenders: dict[str, list[str]] = {}
    for path in _screen_files():
        key = str(path.relative_to(LIVE))
        if key in ALLOWED:
            continue
        found = SIGNED_SPEC.findall(path.read_text(encoding="utf-8"))
        if found:
            offenders[key] = found
    assert not offenders, (
        "screen code formatting its own signed figure: "
        f"{offenders}. Use ui.figures.signed(), or justify the file in ALLOWED."
    )


def test_the_scope_actually_covers_the_panels_that_print_direction() -> None:
    # A regex that matches nothing because the glob is wrong would pass
    # silently; pin the files the rule is meant to hold for.
    covered = {str(path.relative_to(LIVE)) for path in _screen_files()}
    for expected in (
        "callbacks_common.py",
        "callbacks_strategy.py",
        "callbacks_paper.py",
        "ui/auto_lab_ui.py",
        "ui/figures.py",
        "services/research/macro_overlay/ui_callbacks.py",
        "services/research/trends/callbacks.py",
    ):
        assert expected in covered, expected


def test_every_allowed_file_still_exists() -> None:
    for key in ALLOWED:
        assert (LIVE / key).exists(), f"ALLOWED names a file that is gone: {key}"
