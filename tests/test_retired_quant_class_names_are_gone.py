"""The ``quant-native-*`` / ``quant-dashboard-*`` class families stay retired.

bd ReEquity-zna.10. "Quant" was a brand name, not domain vocabulary, and these
two families were the last place it survived in markup: ``quant-native-*`` was
still emitted by the Experiments tab, and ``quant-dashboard-*`` was dead CSS
left behind when the injected Quant Dashboard tab was folded into Experiments.
They were renamed to ``experiments-*`` with no aliases, so a reappearance means
someone copied an old layout block back in.

The guard is textual on purpose: a class string is only ever compared
literally, and both the Python that writes it and the CSS that matches it have
to agree. Both sides are checked here. ``docs/patches/`` is a historical log
(AGENTS.md rule 7) and is deliberately not scanned.

"Quant" as an *identifier prefix* is what is banned. ``quantitative`` as an
ordinary English adjective is correct and is not matched by these patterns.
"""

from __future__ import annotations

import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
LIVE = REPO / "Live"
TESTS = REPO / "tests"
STYLESHEET = LIVE / "assets" / "style.workstation.css"

RETIRED = re.compile(r"quant-(native|dashboard)-")

# tests/test_no_database_backend_selector.py names
# ``quant-dashboard-native-backend`` in an assert-it-is-ABSENT guard. That is
# the one legitimate mention: it pins the id as removed.
ALLOWED_MENTIONS = {TESTS / "test_no_database_backend_selector.py"}


def _sources() -> list[Path]:
    return sorted(LIVE.rglob("*.py")) + sorted(TESTS.rglob("*.py"))


def test_no_python_source_mentions_a_retired_quant_class() -> None:
    offenders = []
    for path in _sources():
        if path in ALLOWED_MENTIONS or path == Path(__file__):
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
            if RETIRED.search(line):
                offenders.append(f"{path.relative_to(REPO)}:{number}: {line.strip()}")
    assert not offenders, "retired quant-* class names are back:\n" + "\n".join(offenders)


def test_the_stylesheet_has_no_retired_quant_selector() -> None:
    css = STYLESHEET.read_text(encoding="utf-8-sig")
    assert not RETIRED.search(css), "style.workstation.css still carries a retired quant-* selector"


def test_the_experiments_page_is_styled_under_its_own_name() -> None:
    """The rename is only safe if every renamed selector still has a rule."""
    css = STYLESHEET.read_text(encoding="utf-8-sig")
    required = [
        ".experiments-page",
        ".experiments-header",
        ".experiments-card",
        ".experiments-controls",
        ".experiments-table",
        ".experiments-table-card",
        ".experiments-count-grid",
        ".experiments-count-tile",
        ".experiments-count-label",
        ".experiments-count-value",
        ".experiments-eval-badge",
        ".experiments-eval-proxy",
        ".experiments-eval-real",
        ".experiments-eval-other",
        ".experiments-row-proxy",
        ".experiments-safety-pill",
        ".experiments-muted",
    ]
    missing = [selector for selector in required if selector not in css]
    assert not missing, f"renamed Experiments selectors have no rule: {missing}"


def test_every_experiments_class_the_layout_emits_is_styled() -> None:
    """Catches the other direction: a class written but never matched."""
    from services.experiments.ui import build_experiments_layout

    css = STYLESHEET.read_text(encoding="utf-8-sig")
    emitted: set[str] = set()
    stack = [build_experiments_layout()]
    while stack:
        node = stack.pop()
        if isinstance(node, (list, tuple)):
            stack.extend(node)
            continue
        class_name = getattr(node, "className", None)
        if isinstance(class_name, str):
            emitted.update(
                token for token in class_name.split() if token.startswith("experiments-")
            )
        children = getattr(node, "children", None)
        if children is not None and not isinstance(children, str):
            stack.append(children)

    assert emitted, "the Experiments layout emitted no experiments-* class at all"
    unstyled = sorted(token for token in emitted if f".{token}" not in css)
    assert not unstyled, f"Experiments classes with no CSS rule: {unstyled}"
