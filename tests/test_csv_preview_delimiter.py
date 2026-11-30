"""The CSV preview must use the file's own delimiter (bd ReEquity-5ut.8).

A semicolon- or tab-delimited CSV used to INGEST correctly (that path sniffed)
but PREVIEW as a single wide column (that path assumed a comma), and the
catalog recorded a "," delimiter that was never in the file.

These tests assert on the preview's parsed shape and on the recorded
delimiter, not on the source text of the scanner, so they keep holding if the
implementation moves.
"""

from __future__ import annotations

import csv
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from services.data_catalog.csv_dialect import delimiter_of, sniff_dialect
from services.data_catalog.scanner import _csv_preview

ROWS = [
    ("date", "symbol", "close"),
    ("2026-01-02", "AMD", "121.50"),
    ("2026-01-03", "AMD", "123.75"),
    ("2026-01-06", "AMD", "119.20"),
]


def _write(path: Path, delimiter: str) -> Path:
    with path.open("w", encoding="utf-8", newline="") as handle:
        csv.writer(handle, delimiter=delimiter).writerows(ROWS)
    return path


@pytest.mark.parametrize(
    "delimiter",
    [",", ";", "\t", "|"],
    ids=["comma", "semicolon", "tab", "pipe"],
)
def test_preview_parses_every_supported_delimiter(delimiter: str) -> None:
    """Three columns must come back as three columns, whatever separates them."""
    with TemporaryDirectory() as tmp:
        path = _write(Path(tmp) / "bars.csv", delimiter)
        headers, rows, cols, sample, err, detected = _csv_preview(path)

    assert err == ""
    assert headers == ["date", "symbol", "close"], f"{delimiter!r} file parsed as {headers!r}"
    assert cols == 3, f"{delimiter!r} file previewed as {cols} column(s), not 3"
    assert rows == 3
    assert detected == delimiter, f"recorded {detected!r} for a {delimiter!r} file"
    # The row values must survive, not arrive glued together.
    assert sample[0]["symbol"] == "AMD"
    assert sample[0]["close"] == "121.50"


def test_recorded_delimiter_reaches_the_catalog_row() -> None:
    """The stored delimiter must be the detected one, not a hardcoded comma."""
    from services.data_catalog.storage import DataCatalogStore

    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        path = _write(root / "euro.csv", ";")
        store = DataCatalogStore(root / "catalog.sqlite")
        headers, rows, cols, sample, err, detected = _csv_preview(path)
        store.upsert_csv_preview("art-semicolon", headers, rows, cols, sample, err, detected)

        with store.session() as conn:
            stored = conn.execute(
                "SELECT delimiter, column_count FROM artifact_csv_datasets WHERE artifact_id=?",
                ("art-semicolon",),
            ).fetchone()

    assert stored is not None, "preview row was not written"
    assert stored[0] == ";", f"catalog recorded {stored[0]!r} for a semicolon file"
    assert stored[1] == 3


def test_rescan_corrects_a_previously_wrong_delimiter() -> None:
    """The ON CONFLICT clause must update delimiter, or old wrong rows stay wrong."""
    from services.data_catalog.storage import DataCatalogStore

    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        store = DataCatalogStore(root / "catalog.sqlite")
        # Simulate a row written by the old code: right shape, wrong delimiter.
        store.upsert_csv_preview("art-fix", ["a;b;c"], 3, 1, [], "", ",")
        path = _write(root / "euro.csv", ";")
        headers, rows, cols, sample, err, detected = _csv_preview(path)
        store.upsert_csv_preview("art-fix", headers, rows, cols, sample, err, detected)

        with store.session() as conn:
            stored = conn.execute(
                "SELECT delimiter, column_count FROM artifact_csv_datasets WHERE artifact_id=?",
                ("art-fix",),
            ).fetchone()

    assert stored[0] == ";", "a re-scan did not correct the stale delimiter"
    assert stored[1] == 3


def test_unsniffable_file_falls_back_to_comma_without_raising() -> None:
    """Single-column and empty files must not break the scan."""
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        single = root / "one.csv"
        single.write_text("symbol\nAMD\nNVDA\n", encoding="utf-8")
        headers, rows, cols, sample, err, detected = _csv_preview(single)
        assert err == ""
        assert headers == ["symbol"]
        assert rows == 2
        assert detected == ","

        empty = root / "empty.csv"
        empty.write_text("", encoding="utf-8")
        assert delimiter_of(sniff_dialect(empty)) == ","


def test_prose_is_not_mistaken_for_a_delimited_file() -> None:
    """Sniffing is restricted to real candidates, so prose does not sniff as ' '."""
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "notes.csv"
        path.write_text("this is a sentence with spaces\nand another line here\n", encoding="utf-8")
        assert delimiter_of(sniff_dialect(path)) in set(",;\t|")


def test_both_read_paths_share_one_sniffer() -> None:
    """The ingestion path must delegate, not keep a second Sniffer (rule 6)."""
    from services.data_catalog import database_ingestion

    with TemporaryDirectory() as tmp:
        path = _write(Path(tmp) / "bars.csv", ";")
        assert delimiter_of(database_ingestion._dialect(path)) == ";"
        assert delimiter_of(sniff_dialect(path)) == ";"

    source = Path(database_ingestion.__file__).read_text(encoding="utf-8")
    assert "csv.Sniffer()" not in source, (
        "database_ingestion re-grew its own Sniffer; both CSV read paths must "
        "use services.data_catalog.csv_dialect.sniff_dialect (bd ReEquity-5ut.8)"
    )
