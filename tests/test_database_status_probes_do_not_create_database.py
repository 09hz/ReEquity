"""The database status CLIs must not create the database they report on.

bd ReEquity-888, same defect class as bd ReEquity-bx7. ``sqlite3.connect(path)``
creates an empty database when the path is absent, and the writing default of
``connect_database`` also creates its parent directory. Two command-line status
probes used that default even when they were only asked to report:

- ``python -m services.database.status``
- ``python -m services.quant_schema.status`` (which additionally ran
  ``mkdir`` on the catalog directory unconditionally)

Run on a fresh install, each answered "is there a database?" by making one: a
zero-byte ``data_catalog.sqlite`` that satisfies ``Path.exists()`` and so
defeats the existence guard in ``data_library_self_test.py`` (bd ReEquity-34h).
``services.database.status`` then printed ``database status: PASS`` over a
column of "no such table" errors.

Both probes take ``--migrate``, which is an explicit request to create the
schema; that path must keep writing. Without it they are reads, and open the
database with ``read_only=True``.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest


def _catalog_path(root: Path) -> Path:
    return root / "Live" / "data" / "catalog" / "data_catalog.sqlite"


def _files_and_dirs_under(root: Path) -> set[Path]:
    return set(root.rglob("*"))


@pytest.fixture
def isolated_db_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make the catalog location depend only on --repo-root."""
    monkeypatch.delenv("ALGOTRADER_SQLITE_DB_PATH", raising=False)
    monkeypatch.delenv("ALGOTRADER_DB_BACKEND", raising=False)
    monkeypatch.delenv("ALGOTRADER_DATABASE_URL", raising=False)


def _run(monkeypatch, module_main, prog: str, *argv: str) -> int:
    monkeypatch.setattr(sys, "argv", [prog, *argv])
    return module_main()


def _database_status(monkeypatch, root: Path, *extra: str) -> int:
    from services.database.status import main

    return _run(monkeypatch, main, "status", "--repo-root", str(root), "--backend", "sqlite", *extra)


def _quant_schema_status(monkeypatch, root: Path, *extra: str) -> int:
    from services.quant_schema.status import main

    return _run(monkeypatch, main, "status", "--repo-root", str(root), "--backend", "sqlite", *extra)


class TestDatabaseStatusProbe:
    def test_probe_of_a_repo_with_no_database_creates_nothing(
        self, tmp_path: Path, isolated_db_env: None, monkeypatch, capsys
    ) -> None:
        before = _files_and_dirs_under(tmp_path)

        code = _database_status(monkeypatch, tmp_path)

        created = sorted(str(p.relative_to(tmp_path)) for p in _files_and_dirs_under(tmp_path) - before)
        assert not created, f"a status probe created {created}"
        out = capsys.readouterr().out
        assert code != 0
        assert "database status: PASS" not in out
        assert "--migrate" in out, "the probe should say how to create the database"

    def test_migrate_still_creates_the_database_and_the_probe_then_reads_it(
        self, tmp_path: Path, isolated_db_env: None, monkeypatch, capsys
    ) -> None:
        assert _database_status(monkeypatch, tmp_path, "--migrate") == 0
        assert _catalog_path(tmp_path).is_file()
        capsys.readouterr()

        code = _database_status(monkeypatch, tmp_path)

        out = capsys.readouterr().out
        assert code == 0
        assert "db_ingestion_runs: 0" in out
        assert "database status: PASS" in out


class TestQuantSchemaStatusProbe:
    def test_probe_of_a_repo_with_no_database_creates_nothing(
        self, tmp_path: Path, isolated_db_env: None, monkeypatch, capsys
    ) -> None:
        before = _files_and_dirs_under(tmp_path)

        code = _quant_schema_status(monkeypatch, tmp_path)

        created = sorted(str(p.relative_to(tmp_path)) for p in _files_and_dirs_under(tmp_path) - before)
        assert not created, f"a status probe created {created}"
        report = json.loads(capsys.readouterr().out)
        assert code == 1
        assert report["status"] == "FAIL"
        assert report["migrated"] is False

    def test_migrate_still_creates_the_schema_and_the_probe_then_reads_it(
        self, tmp_path: Path, isolated_db_env: None, monkeypatch, capsys
    ) -> None:
        assert _quant_schema_status(monkeypatch, tmp_path, "--migrate") == 0
        assert _catalog_path(tmp_path).is_file()
        capsys.readouterr()

        code = _quant_schema_status(monkeypatch, tmp_path)

        report = json.loads(capsys.readouterr().out)
        assert code == 0
        assert report["status"] == "PASS"
        assert report["counts"], "an existing schema should report its table counts"
