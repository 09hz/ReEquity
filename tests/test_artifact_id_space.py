"""The Data Library catalog and the Artifact Writer must agree on artifact ids.

bd ReEquity-5ut.11. The typed quant_schema tables (experiment_runs,
strategy_runs, universe_runs, ...) store the Artifact Writer's id. The Data
Library UI reads the data catalog. The catalog scanner used to mint its OWN
content-derived id -- sha256(file content)[:24] -- for every file it indexed,
INCLUDING the files under Live/data/managed_artifacts/ that the Artifact Writer
had already registered under a time+random id.

One physical file therefore had two different ids in two different databases, so
resolving an experiment's artifact from the Data Library returned zero rows. It
failed as an empty result rather than an error, which is why it went unnoticed.

Every test here runs inside tmp_path. The real catalog at
Live/data/catalog/data_catalog.sqlite is never touched.
"""
from __future__ import annotations

import sqlite3

import pytest

from services.artifacts.artifact_writer import save_json
from services.data_catalog.scanner import managed_artifact_id, scan_data_folder
from services.data_catalog.storage import (
    DataCatalogStore,
    default_data_catalog_paths,
)

pytestmark = pytest.mark.smoke


@pytest.fixture
def fake_repo(tmp_path, monkeypatch):
    (tmp_path / "Live").mkdir()
    (tmp_path / "Live" / "app.py").write_text("# marker for repo_root()\n")
    monkeypatch.setenv("ALGOTRADER_DB_BACKEND", "sqlite")
    monkeypatch.delenv("ALGOTRADER_DATABASE_URL", raising=False)
    monkeypatch.delenv("ALGOTRADER_DB_PASSWORD", raising=False)
    return tmp_path


class TestIdExtraction:
    """managed_artifact_id() must be strict: a wrong id is worse than none."""

    def test_recovers_id_from_a_managed_artifact_path(self, tmp_path):
        p = (
            tmp_path
            / "managed_artifacts"
            / "mod"
            / "universe"
            / "2026-11-28"
            / "2026-11-28T043721.500997Z0000_0b32ee9b9ca02f9eacbb6da2.json"
        )
        assert managed_artifact_id(p) == "0b32ee9b9ca02f9eacbb6da2"

    def test_ignores_files_outside_managed_artifacts(self, tmp_path):
        """A coincidental hex-looking stem elsewhere must NOT be adopted."""
        p = tmp_path / "exports" / "report_0b32ee9b9ca02f9eacbb6da2.json"
        assert managed_artifact_id(p) == ""

    @pytest.mark.parametrize(
        "stem",
        [
            "2026-11-28T000000Z_notahexid",          # not hex
            "2026-11-28T000000Z_0B32EE9B9CA02F9EACBB6DA2",  # uppercase
            "2026-11-28T000000Z_0b32ee9b9ca02f9eacbb6da",   # 23 chars
            "2026-11-28T000000Z_0b32ee9b9ca02f9eacbb6da2a",  # 25 chars
            "nounderscores",
        ],
    )
    def test_rejects_anything_not_exactly_24_lowercase_hex(self, tmp_path, stem):
        p = tmp_path / "managed_artifacts" / "m" / "t" / "d" / f"{stem}.json"
        assert managed_artifact_id(p) == "", stem


class TestOneFileOneId:
    def _scan(self, fake_repo):
        paths = default_data_catalog_paths(fake_repo / "Live")
        store = DataCatalogStore(paths["db_path"])
        # Guard against the dict-vs-tuple mistake that once wrote a stray
        # ./catalog_dir into the repo root.
        assert str(paths["db_path"]).startswith(str(fake_repo))
        result = scan_data_folder(live_root=fake_repo / "Live", store=store)
        return store, result

    def test_catalog_adopts_the_writers_id(self, fake_repo):
        """The core of the bug: both registries must name the file identically."""
        written = save_json(
            module="tests.id_space",
            artifact_type="universe",
            payload={"universe_run_id": "JOIN-1", "rows": []},
            repo_root=fake_repo,
            ingest=False,
        )
        assert written.artifact_id

        store, result = self._scan(fake_repo)
        assert result["files_indexed"] >= 1

        with sqlite3.connect(default_data_catalog_paths(fake_repo / "Live")["db_path"]) as conn:
            conn.row_factory = sqlite3.Row
            ids = {r["artifact_id"] for r in conn.execute(
                "SELECT artifact_id FROM data_artifacts"
            )}
        assert written.artifact_id in ids, (
            "the catalog minted its own id instead of adopting the Artifact "
            f"Writer's {written.artifact_id}; catalog holds {sorted(ids)}"
        )

    def test_the_join_the_data_library_needs_returns_a_row(self, fake_repo):
        """End-to-end: this join was guaranteed to return ZERO rows before.

        Simulates what the merged Data Library + Experiments surface must do --
        take an artifact_id recorded by the writer (as the typed schema does)
        and look it up in the catalog the UI reads.
        """
        written = save_json(
            module="tests.id_space",
            artifact_type="universe",
            payload={"universe_run_id": "JOIN-2", "rows": [{"symbol": "AAA"}]},
            repo_root=fake_repo,
            ingest=False,
        )
        self._scan(fake_repo)

        db = default_data_catalog_paths(fake_repo / "Live")["db_path"]
        with sqlite3.connect(db) as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                "SELECT artifact_id, file_name, artifact_type FROM data_artifacts "
                "WHERE artifact_id = ?",
                (written.artifact_id,),
            ).fetchone()

        assert row is not None, (
            "the Data Library cannot resolve an artifact the writer registered "
            "-- the two id spaces are still divergent"
        )
        assert written.artifact_id in row["file_name"]

    def test_unmanaged_files_still_get_a_content_hash_id(self, fake_repo):
        """The fallback must survive: ordinary data files are content-addressed."""
        plain = fake_repo / "Live" / "data" / "exports" / "note.json"
        plain.parent.mkdir(parents=True, exist_ok=True)
        plain.write_text('{"hello": "world"}')

        self._scan(fake_repo)
        db = default_data_catalog_paths(fake_repo / "Live")["db_path"]
        with sqlite3.connect(db) as conn:
            conn.row_factory = sqlite3.Row
            rows = [dict(r) for r in conn.execute(
                "SELECT artifact_id, file_name, sha256 FROM data_artifacts"
            )]

        note = [r for r in rows if r["file_name"] == "note.json"]
        assert note, f"plain file was not indexed; rows={rows}"
        # id is the first 24 chars of the content hash
        assert note[0]["artifact_id"] == note[0]["sha256"][:24]

    def test_rescanning_does_not_duplicate_the_artifact(self, fake_repo):
        """Two ids for one file also meant two ROWS once both registries ran."""
        written = save_json(
            module="tests.id_space",
            artifact_type="universe",
            payload={"universe_run_id": "JOIN-3"},
            repo_root=fake_repo,
            ingest=False,
        )
        self._scan(fake_repo)
        self._scan(fake_repo)

        db = default_data_catalog_paths(fake_repo / "Live")["db_path"]
        with sqlite3.connect(db) as conn:
            count = conn.execute(
                "SELECT COUNT(*) FROM data_artifacts WHERE artifact_id = ?",
                (written.artifact_id,),
            ).fetchone()[0]
        assert count == 1, f"rescan produced {count} rows for one file"
