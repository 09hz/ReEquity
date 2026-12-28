"""A deleted package counts as gone when only its __pycache__ is left behind.

git deletes tracked files but not the gitignored ``__pycache__/`` beside them,
so on any checkout that ever ran the old code the package directory survives
and ``find_spec`` resolves it as a namespace package (bd ReEquity-88o).
"""

from __future__ import annotations

import importlib
import sys

import pytest

from deleted_code import importable_code_remains


@pytest.fixture
def on_path(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(tmp_path))
    yield tmp_path
    importlib.invalidate_caches()
    for name in [n for n in sys.modules if n.startswith("gone_pkg")]:
        sys.modules.pop(name, None)


def test_a_package_reduced_to_its_pycache_is_gone(on_path):
    cache = on_path / "gone_pkg" / "__pycache__"
    cache.mkdir(parents=True)
    (cache / "__init__.cpython-312.pyc").write_bytes(b"stale")
    (cache / "ui.cpython-312.pyc").write_bytes(b"stale")
    importlib.invalidate_caches()

    assert importlib.util.find_spec("gone_pkg") is not None  # the trap
    assert not importable_code_remains("gone_pkg")


def test_a_package_with_a_source_file_is_not_gone(on_path):
    (on_path / "gone_pkg").mkdir()
    (on_path / "gone_pkg" / "__init__.py").write_text("")
    importlib.invalidate_caches()

    assert importable_code_remains("gone_pkg")


def test_a_namespace_directory_with_a_module_is_not_gone(on_path):
    (on_path / "gone_pkg" / "__pycache__").mkdir(parents=True)
    (on_path / "gone_pkg" / "ui.py").write_text("")
    importlib.invalidate_caches()

    assert importable_code_remains("gone_pkg")


def test_a_missing_module_and_a_missing_parent_are_gone():
    assert not importable_code_remains("gone_pkg_never_existed")
    assert not importable_code_remains("gone_pkg_never_existed.child")


def test_a_live_module_is_not_gone():
    assert importable_code_remains("services.experiments.ui")
