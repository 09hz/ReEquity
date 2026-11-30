"""One CSV dialect sniffer, shared by the preview and ingestion paths.

WHY THIS MODULE EXISTS: the catalog used to read the same CSV two different
ways. The preview path (scanner._csv_preview) parsed with csv.DictReader's
default dialect and storage.upsert_csv_preview then wrote the literal ","
into the artifact_csv_datasets.delimiter column unconditionally, while the
ingestion path (database_ingestion._ingest_csv) sniffed the dialect properly.

A semicolon- or tab-delimited file therefore INGESTED correctly but PREVIEWED
as a single wide column, and the catalog recorded a comma that was never
there. The preview lied about data that had been stored fine. European
exports and several government CSVs are semicolon-delimited, so this was
reachable, not theoretical. See bd ReEquity-5ut.8.

Both paths now call sniff_dialect() here. Adding a third CSV reader that does
its own sniffing would re-open the same defect (AGENTS.md rule 6).
"""

from __future__ import annotations

import csv
from pathlib import Path

# csv.Sniffer happily "detects" a delimiter inside prose, so the candidates are
# restricted to the ones a real tabular export uses.
CANDIDATE_DELIMITERS = ",;\t|"

SAMPLE_BYTES = 8192


def sniff_dialect(path: Path, sample_bytes: int = SAMPLE_BYTES):
    """Return a csv dialect for ``path``, falling back to csv.excel.

    Never raises: an unsniffable file (empty, single column, or binary junk)
    is a comma file as far as the catalog is concerned, which is also what
    csv.DictReader would have assumed anyway.
    """
    try:
        sample = Path(path).read_text(encoding="utf-8", errors="replace")[:sample_bytes]
    except OSError:
        return csv.excel
    if not sample.strip():
        return csv.excel
    try:
        return csv.Sniffer().sniff(sample, delimiters=CANDIDATE_DELIMITERS)
    except csv.Error:
        # Unsniffable: one column, or no consistent delimiter.
        return csv.excel


def delimiter_of(dialect) -> str:
    """The delimiter character to record for a sniffed dialect."""
    return getattr(dialect, "delimiter", ",") or ","
