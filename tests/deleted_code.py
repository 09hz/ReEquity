"""Shared check for tests asserting that deleted code is really gone.

``importlib.util.find_spec(name) is None`` is the obvious guard and the wrong
one for a deleted PACKAGE. git removes the package's tracked files but leaves
the untracked, gitignored ``__pycache__/`` directory on every checkout that
ever imported it, so the directory survives and ``find_spec`` returns a
namespace spec for it. No code can be imported from there (Python never
imports ``__pycache__/*.pyc`` without its source), yet the guard fails on the
owner's checkout and passes in every fresh worktree (bd ReEquity-88o).

The property the guards protect is "no importable code remains", so that is
what this checks.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path


def _holds_code(location: Path) -> bool:
    for path in location.rglob("*"):
        if "__pycache__" in path.parts:
            continue
        if path.suffix == ".py" or path.suffix == ".pyc":
            return True
    return False


def importable_code_remains(name: str) -> bool:
    """True when ``name`` still resolves to a module that could be imported.

    A spec with a real origin (a ``.py`` file or a package ``__init__``) is
    code. A namespace spec is code only if one of its directories still holds
    a source file or a legacy sourceless ``.pyc`` outside ``__pycache__``.
    """
    try:
        spec = importlib.util.find_spec(name)
    except ModuleNotFoundError:
        # A parent package is gone too, which is gone enough.
        return False
    if spec is None:
        return False
    if spec.origin not in (None, "namespace"):
        return True
    return any(_holds_code(Path(location)) for location in spec.submodule_search_locations or ())
