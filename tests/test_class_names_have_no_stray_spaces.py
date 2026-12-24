"""A class string is compared literally, so stray whitespace in one is a defect.

Reads the source files under Live/ and checks every string written into a
``*className`` / ``class_name`` keyword, assignment or dict key. Class strings
built some other way (for example returned positionally from a callback) are
not seen here.
"""
from __future__ import annotations

import ast
from collections.abc import Iterator
from pathlib import Path

LIVE = Path(__file__).resolve().parents[1] / "Live"


def _is_class_name(name: object) -> bool:
    return isinstance(name, str) and name.lower().endswith(("classname", "class_name"))


def _class_expressions(tree: ast.AST) -> Iterator[ast.expr]:
    for node in ast.walk(tree):
        if isinstance(node, ast.keyword) and _is_class_name(node.arg):
            yield node.value
        elif isinstance(node, ast.Assign):
            if any(isinstance(t, ast.Name) and _is_class_name(t.id) for t in node.targets):
                yield node.value
        elif isinstance(node, ast.Dict):
            for key, value in zip(node.keys, node.values):
                if isinstance(key, ast.Constant) and _is_class_name(key.value):
                    yield value


def _strings(expr: ast.expr) -> Iterator[tuple[str, int]]:
    """Yield (text, line); f-string placeholders are stood in for by ``x``."""
    if isinstance(expr, ast.Constant):
        if isinstance(expr.value, str) and expr.value:
            yield expr.value, expr.lineno
    elif isinstance(expr, ast.JoinedStr):
        parts = (p.value if isinstance(p, ast.Constant) else "x" for p in expr.values)
        yield "".join(parts), expr.lineno
    else:
        for child in ast.iter_child_nodes(expr):
            if isinstance(child, ast.expr):
                yield from _strings(child)


def test_no_class_name_has_stray_whitespace() -> None:
    checked = 0
    offenders = []
    for path in sorted(LIVE.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8-sig"), filename=str(path))
        for expr in _class_expressions(tree):
            for text, line in _strings(expr):
                checked += 1
                if text != text.strip() or "  " in text:
                    offenders.append(f"{path.relative_to(LIVE.parent)}:{line}: {text!r}")

    assert checked, "found no class strings; the scan is not looking at anything"
    assert not offenders, "stray whitespace in class names:\n" + "\n".join(offenders)
