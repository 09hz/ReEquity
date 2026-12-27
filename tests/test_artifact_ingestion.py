"""Tests for artifact_writer ingestion on the default SQLite backend.

bd ReEquity-5ut.1. `ingest_to_db` used to force a separate database server
backend, overriding the sqlite default. On a stock install with no server
running, `connect_db` raised, so nothing was ever ingested and the retry queue
could never drain. SQLite is now the only backend (bd ReEquity-vn8).

These tests drive the real public entry point, `save_json(..., ingest=True)`,
which writes the artifact and then calls `ingest_to_db`.

All tests use a fake repo root (`repo_root()` just searches upward for a
`Live/app.py` marker), so the real catalog at
`Live/data/catalog/data_catalog.sqlite` is never touched.
"""
from __future__ import annotations

import json
import sqlite3

import pytest

from services.artifacts.artifact_writer import save_json

pytestmark = pytest.mark.smoke


@pytest.fixture
def fake_repo(tmp_path, monkeypatch):
    (tmp_path / "Live").mkdir()
    (tmp_path / "Live" / "app.py").write_text("# marker for repo_root()\n")
    # Make sure no ambient operator config leaks in.
    monkeypatch.setenv("ALGOTRADER_DB_BACKEND", "sqlite")
    monkeypatch.delenv("ALGOTRADER_DATABASE_URL", raising=False)
    monkeypatch.delenv("ALGOTRADER_DB_PASSWORD", raising=False)
    # Ingestion is ON by default (bd ReEquity-5ut.12) but conftest.py sets
    # ALGOTRADER_ARTIFACT_DB_INGEST=0 for the whole suite so no test writes into
    # the real catalog. Re-enable it here, against this tmp_path repo root.
    monkeypatch.setenv("ALGOTRADER_ARTIFACT_DB_INGEST", "1")
    return tmp_path


def _catalog(fake_repo):
    return fake_repo / "Live" / "data" / "catalog" / "data_catalog.sqlite"


def _save(fake_repo, run_id, rows=None):
    return save_json(
        module="tests.artifact_ingestion",
        artifact_type="universe",
        payload={"universe_run_id": run_id, "rows": rows or []},
        repo_root=fake_repo,
        ingest=True,
    )


class TestIngestionOnSqliteDefault:
    def test_ingest_succeeds_on_the_sqlite_default(self, fake_repo):
        """The regression: this could not succeed while a server was forced."""
        result = _save(fake_repo, "T-1", [{"symbol": "AAA"}])
        assert result.artifact_id, "no artifact was written at all"
        assert result.db_status == "ingested", (
            f"ingestion failed on the sqlite default: "
            f"{result.db_status} / {result.db_error}"
        )

    def test_a_row_lands_in_the_catalog(self, fake_repo):
        result = _save(fake_repo, "T-2")
        db = _catalog(fake_repo)
        assert db.exists(), "ingestion created no database"

        with sqlite3.connect(db) as conn:
            conn.row_factory = sqlite3.Row
            rows = [
                dict(r)
                for r in conn.execute(
                    "SELECT artifact_id, ingested_backend, status "
                    "FROM db_ingested_artifacts"
                )
            ]
        assert rows, "ingestion reported success but wrote no row"
        assert any(r["artifact_id"] == result.artifact_id for r in rows)

    def test_the_recorded_backend_is_sqlite(self, fake_repo):
        """The stored backend must reflect reality.

        A row claiming any other ingested_backend while sitting in a SQLite
        file is exactly the kind of untrue record that makes the two artifact
        registries impossible to reconcile.
        """
        _save(fake_repo, "T-3")
        with sqlite3.connect(_catalog(fake_repo)) as conn:
            backends = {
                r[0]
                for r in conn.execute(
                    "SELECT ingested_backend FROM db_ingested_artifacts"
                )
            }
        assert backends == {"sqlite"}, f"expected sqlite, recorded {backends}"

    def test_json_payload_is_stored_and_readable(self, fake_repo):
        result = _save(fake_repo, "T-4", [{"symbol": "ZZZ", "score": 2.5}])
        with sqlite3.connect(_catalog(fake_repo)) as conn:
            stored = conn.execute(
                "SELECT payload_json FROM db_json_payloads WHERE artifact_id = ?",
                (result.artifact_id,),
            ).fetchone()
        assert stored is not None, "no JSON payload row was written"
        assert json.loads(stored[0])["universe_run_id"] == "T-4"

    def test_retry_queue_does_not_accumulate_on_success(self, fake_repo):
        """The symptom that made this bug visible: a queue that never drained."""
        for i in range(3):
            result = _save(fake_repo, f"T-queue-{i}")
            assert result.db_status == "ingested", (
                f"{result.db_status}: {result.db_error}"
            )
            assert result.pending is False, "successful ingest still queued a retry"


class TestIngestIsOnByDefaultForLocalFirst:
    """bd ReEquity-5ut.12 — decided: ReEquity stays a local-first tool.

    Ingestion is ON by default and works on the SQLite default, so the Data
    Library fills up on a stock install with no database server anywhere.

    These tests replaced an earlier set that pinned the old server-only
    behaviour and were written to fail loudly when this decision was made.
    """

    def _repo(self, tmp_path, monkeypatch, **env):
        (tmp_path / "Live").mkdir()
        (tmp_path / "Live" / "app.py").write_text("# marker\n")
        for var in (
            "ALGOTRADER_ARTIFACT_DB_INGEST",
            "ALGOTRADER_ARTIFACT_POSTGRES_INGEST",
            "ALGOTRADER_DB_BACKEND",
            "ALGOTRADER_DB_PASSWORD",
            "ALGOTRADER_DATABASE_URL",
        ):
            monkeypatch.delenv(var, raising=False)
        for k, v in env.items():
            monkeypatch.setenv(k, v)
        return save_json(
            module="tests.artifact_ingestion",
            artifact_type="universe",
            payload={"universe_run_id": "GATE"},
            repo_root=tmp_path,
            ingest=True,
        )

    def test_sqlite_default_now_ingests(self, tmp_path, monkeypatch):
        """The decision. With NO env vars set at all, ingestion happens."""
        result = self._repo(tmp_path, monkeypatch)
        assert result.db_status == "ingested", (
            f"{result.db_status}: {result.db_error} — a stock local install must "
            "fill the catalog"
        )

    def test_kill_switch_opts_out(self, tmp_path, monkeypatch):
        result = self._repo(tmp_path, monkeypatch, ALGOTRADER_ARTIFACT_DB_INGEST="0")
        assert result.db_status == "skipped"
        assert result.artifact_id, "opting out of DB ingest must still write the file"

    def test_removed_server_era_alias_is_ignored(self, tmp_path, monkeypatch):
        """bd ReEquity-vn8 removed the server-era alias of the kill switch.

        This replaces a test that pinned the alias as honoured; the owner
        decision removed it, so only ALGOTRADER_ARTIFACT_DB_INGEST opts out.
        """
        result = self._repo(
            tmp_path, monkeypatch, ALGOTRADER_ARTIFACT_POSTGRES_INGEST="0"
        )
        assert result.db_status == "ingested", f"{result.db_status}: {result.db_error}"

    def test_explicit_call_site_false_always_wins(self, tmp_path, monkeypatch):
        (tmp_path / "Live").mkdir()
        (tmp_path / "Live" / "app.py").write_text("# marker\n")
        monkeypatch.setenv("ALGOTRADER_ARTIFACT_DB_INGEST", "1")
        result = save_json(
            module="tests.artifact_ingestion",
            artifact_type="universe",
            payload={"universe_run_id": "GATE-OFF"},
            repo_root=tmp_path,
            ingest=False,
        )
        assert result.db_status == "skipped"

    def test_the_suite_itself_is_guarded(self):
        """conftest.py must neutralise the new default for the whole suite.

        Without this, any test calling save_json() without ingest=False writes
        into the real catalog — the mechanism behind the historical 102
        stray artifacts.
        """
        import os

        assert os.environ.get("ALGOTRADER_ARTIFACT_DB_INGEST") == "0"


class TestNoHardcodedBackend:
    def test_ingest_to_db_does_not_force_a_backend(self, repo_root):
        """Static guard so the hardcode cannot quietly return."""
        text = (
            repo_root / "Live" / "services" / "artifacts" / "artifact_writer.py"
        ).read_text()
        for lineno, line in enumerate(text.splitlines(), 1):
            stripped = line.strip()
            if stripped.startswith("#"):
                continue
            assert 'backend="postgres"' not in stripped, (
                f"artifact_writer.py:{lineno} forces a backend again: {stripped}\n"
                "Let load_database_config default to sqlite. See bd ReEquity-5ut.1."
            )

    def test_non_sqlite_backend_is_rejected(self, fake_repo):
        """SQLite is the only backend (bd ReEquity-vn8).

        This replaces a test that pinned ALGOTRADER_DB_BACKEND selecting a
        server backend. That selection was removed by owner decision; a stale
        request for another backend must fail loudly rather than be honoured
        or silently redirected.

        bd ReEquity-r8i removed the ``backend`` argument itself, so "fails
        loudly" is now Python's own TypeError for an unknown keyword -- for
        ``"sqlite"`` too, since a selector with one value is not a selector.
        """
        from services.database.config import load_database_config

        cfg = load_database_config(repo_root=str(fake_repo))
        assert cfg.sqlite_path.endswith("data_catalog.sqlite")
        for name in ("mysql", "sqlite"):
            with pytest.raises(TypeError, match="backend"):
                load_database_config(repo_root=str(fake_repo), backend=name)
