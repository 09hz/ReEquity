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
from services.data_catalog.scanner import (
    managed_artifact_id,
    path_artifact_id,
    scan_data_folder,
)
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

    def test_unmanaged_files_get_a_path_derived_id(self, fake_repo):
        """Ordinary data files are identified by their normalized catalog path."""
        plain = fake_repo / "Live" / "data" / "exports" / "note.json"
        plain.parent.mkdir(parents=True, exist_ok=True)
        plain.write_text('{"hello": "world"}')

        self._scan(fake_repo)
        db = default_data_catalog_paths(fake_repo / "Live")["db_path"]
        with sqlite3.connect(db) as conn:
            row = conn.execute(
                "SELECT artifact_id FROM data_artifacts WHERE file_name = ?",
                ("note.json",),
            ).fetchone()

        assert row is not None, "plain file was not indexed"
        assert row[0] == path_artifact_id(plain, fake_repo / "Live")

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


class TestSecondaryJoinKeys:
    """bd ReEquity-5ut.13: run_id and strategy_family were written as "" for
    every catalog row, so the Data Library could not group by run and files
    outside managed_artifacts had no join key at all."""

    def _scan(self, fake_repo):
        store = DataCatalogStore(default_data_catalog_paths(fake_repo / "Live")["db_path"])
        return scan_data_folder(live_root=fake_repo / "Live", store=store)

    def _rows(self, fake_repo):
        db = default_data_catalog_paths(fake_repo / "Live")["db_path"]
        with sqlite3.connect(db) as conn:
            conn.row_factory = sqlite3.Row
            return {
                r["file_name"]: dict(r)
                for r in conn.execute(
                    "SELECT artifact_id, file_name, run_id, strategy_family FROM data_artifacts"
                )
            }

    def test_universe_runner_capture_carries_its_universe_run_id(self, fake_repo, monkeypatch):
        """The acceptance case: the artifact universe_runner.main() captures,
        built with the same payload builder and the same extra= it passes."""
        from services.ai.auto_lab_orchestrator.universe_reporter import build_universe_payload
        from services.quant_schema.capture_api import capture_research_run

        monkeypatch.setenv("ALGOTRADER_ENABLE_QUANT_WIRING", "1")
        monkeypatch.setenv("ALGOTRADER_ENABLE_DIRECT_PRODUCER_WIRING", "1")
        payload = build_universe_payload(
            universe_run_id="universe_20261226_join",
            symbols=["AAA"],
            settings={},
            symbol_results=[{"symbol": "AAA", "status": "ok"}],
        )
        capture = capture_research_run(
            category="universe",
            payload=payload,
            reason="test: universe run completed",
            source="tests.test_artifact_id_space",
            extra={"universe_run_id": "universe_20261226_join", "symbols_requested": 1},
            repo_root=fake_repo,
        )
        assert capture is not None and capture.artifact_id, capture

        self._scan(fake_repo)
        rows = {r["artifact_id"]: r for r in self._rows(fake_repo).values()}
        assert capture.artifact_id in rows, sorted(rows)
        assert rows[capture.artifact_id]["run_id"] == "universe_20261226_join"

    def test_a_runner_results_file_outside_managed_artifacts_gets_its_run_id(self, fake_repo):
        """The fallback join: write_universe_artifacts writes universe_results.json
        under data/auto_lab_universe_runs/, where artifact_id adoption cannot apply."""
        from services.ai.auto_lab_orchestrator.universe_reporter import (
            build_universe_payload,
            write_universe_artifacts,
        )

        payload = build_universe_payload(
            universe_run_id="universe_plain_7",
            symbols=["AAA"],
            settings={},
            symbol_results=[{"symbol": "AAA", "status": "ok"}],
        )
        write_universe_artifacts(
            payload, fake_repo / "Live" / "data" / "auto_lab_universe_runs" / "universe_plain_7"
        )
        self._scan(fake_repo)
        assert self._rows(fake_repo)["universe_results.json"]["run_id"] == "universe_plain_7"

    def test_a_walk_forward_run_is_not_filed_under_its_parent_universe(self, fake_repo):
        """A walk-forward payload also names the universe run it came from."""
        save_json(
            module="walk_forward",
            artifact_type="walk_forward_capture",
            payload={
                "category": "walk_forward",
                "context": {"walk_forward_run_id": "wf_9"},
                "payload": {"universe_run_id": "universe_parent", "walk_forward_run_id": "wf_9"},
            },
            repo_root=fake_repo,
            ingest=False,
        )
        self._scan(fake_repo)
        (row,) = self._rows(fake_repo).values()
        assert row["run_id"] == "wf_9"

    def test_strategy_family_comes_from_the_payload_and_is_never_invented(self, fake_repo):
        exports = fake_repo / "Live" / "data" / "exports"
        exports.mkdir(parents=True)
        (exports / "candidate.json").write_text('{"strategy_family": "mean_reversion", "run_id": 42}')
        (exports / "plain.json").write_text('{"hello": "world", "flag": true}')
        (exports / "table.csv").write_text("a,b\n1,2\n")

        self._scan(fake_repo)
        rows = self._rows(fake_repo)
        assert rows["candidate.json"]["strategy_family"] == "mean_reversion"
        assert rows["candidate.json"]["run_id"] == "42"
        for name in ("plain.json", "table.csv"):
            assert rows[name]["run_id"] == "" and rows[name]["strategy_family"] == "", rows[name]

    def test_rows_catalogued_before_the_keys_existed_are_filled_on_rescan(self, fake_repo):
        """An unchanged file is normally skipped. A row written by the scanner
        that hard-coded "" must still get its keys, or the fix would only reach
        files that happen to be edited afterwards."""
        written = save_json(
            module="tests.id_space",
            artifact_type="universe",
            payload={"universe_run_id": "OLD-ROW"},
            repo_root=fake_repo,
            ingest=False,
        )
        self._scan(fake_repo)
        db = default_data_catalog_paths(fake_repo / "Live")["db_path"]
        with sqlite3.connect(db) as conn:
            # Exactly what the previous scanner left behind.
            conn.execute(
                "UPDATE data_artifacts SET run_id = '', strategy_family = '', "
                "metadata_json = '{\"policy\": \"metadata_preview_only_no_move_no_delete\"}'"
            )

        self._scan(fake_repo)
        rows = {r["artifact_id"]: r for r in self._rows(fake_repo).values()}
        assert rows[written.artifact_id]["run_id"] == "OLD-ROW"

        # ...and once filled, the file is unchanged again.
        assert self._scan(fake_repo)["files_unchanged"] == 1
