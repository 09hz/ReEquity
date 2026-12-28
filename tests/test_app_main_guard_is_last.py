"""The app you import must be the app you run.

``Live/app.py`` ends with ``if __name__ == "__main__": app.run(debug=False)``.
``app.run()`` blocks for the lifetime of the server, so any top-level statement
placed BELOW that guard has two different fates:

* ``python Live/app.py`` — never reaches it, because the server is still running
* ``import app``         — executes it, because ``__name__ != "__main__"``

That is exactly the state the repo was in (bd ReEquity-68o.5): a second, full
"v23.4 Data Library UI Integration" block sat after the guard, so the test suite
and every other importer got a Data Library wired TWICE while the user running
the app got it once. Every assertion in ``tests/test_smoke_boot.py`` was made
against a module the user never actually runs.

These tests pin the structural invariant rather than the symptom, because the
symptom was invisible: the duplicate registration was idempotent and the
callback count came out identical either way.
"""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

pytestmark = pytest.mark.smoke

APP_PATH = Path(__file__).resolve().parent.parent / "Live" / "app.py"


def _module_body() -> list[ast.stmt]:
    return ast.parse(APP_PATH.read_text(encoding="utf-8"), filename=str(APP_PATH)).body


def _is_main_guard(node: ast.stmt) -> bool:
    """True for ``if __name__ == "__main__":`` in its usual spellings."""
    if not isinstance(node, ast.If):
        return False
    test = node.test
    if not isinstance(test, ast.Compare) or len(test.comparators) != 1:
        return False
    if not isinstance(test.ops[0], ast.Eq):
        return False
    left, right = test.left, test.comparators[0]
    names = set()
    for side in (left, right):
        if isinstance(side, ast.Name):
            names.add(side.id)
        elif isinstance(side, ast.Constant):
            names.add(side.value)
    return {"__name__", "__main__"} <= names


def _describe(node: ast.stmt) -> str:
    return f"{type(node).__name__} at Live/app.py:{node.lineno}"


class TestMainGuardIsLast:
    def test_app_py_has_exactly_one_main_guard(self):
        guards = [n for n in _module_body() if _is_main_guard(n)]
        assert len(guards) == 1, (
            "expected exactly one `if __name__ == \"__main__\":` in Live/app.py, "
            f"found {len(guards)} at lines {[g.lineno for g in guards]}"
        )

    def test_nothing_executable_follows_the_main_guard(self):
        """The guard must be the LAST top-level statement in the module.

        Anything after it runs on import and not on ``python Live/app.py``.
        Comments are not AST nodes, so a tombstone comment explaining what was
        deleted is still allowed — and is the intended way to record it.
        """
        body = _module_body()
        index = next(i for i, n in enumerate(body) if _is_main_guard(n))
        trailing = body[index + 1:]
        assert not trailing, (
            "top-level code follows the __main__ guard in Live/app.py, so "
            "`import app` executes it and `python Live/app.py` does not "
            "(bd ReEquity-68o.5). Move it above the guard or delete it:\n  "
            + "\n  ".join(_describe(n) for n in trailing)
        )

    def test_the_guard_only_runs_the_server(self):
        """Keeps real wiring from migrating INTO the guard to dodge the test above.

        Code inside the guard runs only under ``python Live/app.py`` and never
        under import, which is the same divergence pointing the other way.
        """
        body = _module_body()
        guard = next(n for n in body if _is_main_guard(n))
        assert isinstance(guard, ast.If)  # _is_main_guard only matches ast.If
        for stmt in guard.body:
            assert isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call), (
                "the __main__ guard should contain only the server call; found "
                f"{_describe(stmt)}. Subsystem wiring belongs above the guard so "
                "importers and runners see the same app."
            )


class TestImportWiresEachSubsystemOnce:
    """The behavioural consequence, measured on the real import.

    ``StartupHealth.duplicates`` was written for this defect: it records any
    subsystem name registered twice. It must be empty on a clean import.
    """

    def test_no_subsystem_registers_twice_on_import(self, app_module):
        duplicates = app_module.STARTUP_HEALTH.duplicates
        assert duplicates == [], (
            f"subsystems registered more than once on import: {duplicates}. "
            "A duplicate registration means two wiring paths for one concept "
            "(AGENTS.md rule 6)."
        )

    def test_experiments_is_recorded_exactly_once(self, app_module):
        """The Data Library was wired twice; it is now part of EXPERIMENTS
        (bd ReEquity-3d0.6), which must be recorded once and alone."""
        names = [r.name for r in app_module.STARTUP_HEALTH.subsystems]
        assert names.count("EXPERIMENTS") == 1, (
            f"EXPERIMENTS appears {names.count('EXPERIMENTS')} times in the "
            f"startup report: {names}"
        )
        assert "DATA LIBRARY" not in names and "QUANT DASHBOARD" not in names, names

    def test_no_version_prefixed_trailing_symbols(self, app_module):
        """The deleted block's symbols must not come back on the module.

        ``_v23_4_*`` names existed ONLY in the post-guard block, so their
        presence on an imported module is a direct signal it returned. The
        surviving in-guard block uses ``_v23_4_1_*``, which is a different
        prefix and is excluded here deliberately (it is bd ReEquity-68o.3's
        work, not this test's).
        """
        leaked = sorted(
            name for name in vars(app_module)
            if name.startswith("_v23_4_") and not name.startswith("_v23_4_1_")
        )
        assert leaked == [], (
            "the v23.4 trailing Data Library block is back on the imported "
            f"module: {leaked} (bd ReEquity-68o.5)"
        )
