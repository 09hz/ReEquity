#!/usr/bin/env python3
"""One-shot repair: shrink the oversized JSON previews in the data catalog.

bd ReEquity-2ii. The scanner's preview builder used to cap only the NUMBER of
top-level keys at 20 while keeping every VALUE whole, so an Auto Lab
experiment_run.json whose single "results" key held an 11 MB array was stored
complete -- in a column storage.py stamps ``payload_status = 'preview_only'``.
The writer is fixed (scanner.JSON_PREVIEW_MAX_CHARS and _bounded_preview), but
that bounds FUTURE scans only. Rows already written stay oversized forever,
because nothing rescans an artifact whose sha256 has not changed.

This script repairs them in place and is expected to run exactly once.

Why it does not need the original files
---------------------------------------
``preview_json`` currently holds the complete, un-shrunk preview object -- that
IS the bug. For json_kind='object' it is the first 20 top-level keys with whole
values, for 'array' the first 20 elements: precisely the inputs
``_bounded_preview`` receives during a fresh scan. So re-previewing is a pure
function of the stored column, with no disk read, no re-hash, and no dependence
on files having stayed put.

It deliberately calls ``scanner._bounded_preview`` rather than reimplementing
the shrink logic: AGENTS.md rule 6 ("two implementations of one concept is a
bug"), and a second copy would drift from the writer the moment either changed.
A migration whose output differs from what a rescan would write is worse than
no migration.

Usage (dry-run is the default; nothing is written without --apply):

    .venv/bin/python scripts/shrink_catalog_json_previews.py
    .venv/bin/python scripts/shrink_catalog_json_previews.py --apply --vacuum

STOP THE DASH APP FIRST. DataCatalogStore opens the catalog in WAL mode with no
advisory lock and nothing prevents a Rescan being triggered from the UI
mid-run.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sqlite3
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
LIVE_ROOT = REPO_ROOT / "Live"
DEFAULT_DB = LIVE_ROOT / "data" / "catalog" / "data_catalog.sqlite"

# Live/ is the import root for the application's own packages (pyproject.toml
# sets pythonpath = ["Live"], which pytest honours but a plain script does not).
if str(LIVE_ROOT) not in sys.path:
    sys.path.insert(0, str(LIVE_ROOT))

# Imported for their behaviour, not copied. models.dumps is the same serializer
# upsert_json_preview uses, so the text written here is byte-identical to a
# fresh scan's. Note _bounded_preview measures with bare json.dumps while
# models.dumps uses ensure_ascii=False, which is never longer -- the bound holds.
from services.data_catalog.models import dumps  # noqa: E402
from services.data_catalog.scanner import (  # noqa: E402
    JSON_PREVIEW_MAX_CHARS,
    _bounded_preview,
)

SELECT_OVERSIZED = (
    "SELECT artifact_id, LENGTH(preview_json) FROM artifact_json_payloads "
    "WHERE LENGTH(preview_json) > ? ORDER BY 2 DESC"
)


def _measure(conn: sqlite3.Connection) -> tuple[int, int, int, int]:
    """(row count, total preview chars, oversized count, oversized chars)."""
    return conn.execute(
        """
        SELECT COUNT(*),
               COALESCE(SUM(LENGTH(preview_json)), 0),
               COALESCE(SUM(LENGTH(preview_json) > ?), 0),
               COALESCE(SUM(CASE WHEN LENGTH(preview_json) > ?
                                 THEN LENGTH(preview_json) ELSE 0 END), 0)
          FROM artifact_json_payloads
        """,
        (JSON_PREVIEW_MAX_CHARS, JSON_PREVIEW_MAX_CHARS),
    ).fetchone()


def _refuse_if_app_is_running(db: Path) -> None:
    """A live WAL sidecar means another connection is, or recently was, open.

    Not a lock -- a tripwire. Writing 65 rows under a concurrent scan risks a
    long writer stall and an enormous -wal file.
    """
    wal = db.with_name(db.name + "-wal")
    if wal.exists() and wal.stat().st_size > 1_000_000:
        raise SystemExit(
            f"refusing to run: {wal} is {wal.stat().st_size} bytes, which "
            "suggests the Dash app or a scan is holding the catalog. Stop it "
            "and re-run."
        )


def _shrink_one(old: str) -> str:
    """Re-preview a single stored payload. Pure; raises on unusable input."""
    new = dumps(_bounded_preview(json.loads(old)))
    if len(new) > JSON_PREVIEW_MAX_CHARS:
        raise ValueError(f"still {len(new)} chars after shrinking")
    if not new:
        raise ValueError("empty result; preview_json is NOT NULL")
    if "truncat" not in new:
        # _bounded_preview marks every truncation point. A shrunk payload with
        # no marker would be indistinguishable from real data downstream.
        raise ValueError("shrunk but carries no truncation marker")
    return new


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default=str(DEFAULT_DB), type=Path)
    parser.add_argument(
        "--apply",
        action="store_true",
        help="actually write; omit for a dry run (the default)",
    )
    parser.add_argument(
        "--vacuum",
        action="store_true",
        help="VACUUM after a successful apply, to return freed pages to the "
             "filesystem. Needs roughly 2x the DB size in transient free space.",
    )
    parser.add_argument(
        "--no-backup",
        action="store_true",
        help="skip the pre-flight copy (NOT recommended)",
    )
    args = parser.parse_args()

    db: Path = args.db.resolve()
    if not db.exists():
        raise SystemExit(f"no such database: {db}")
    _refuse_if_app_is_running(db)

    size_before = db.stat().st_size
    print(f"catalog: {db}")
    print(f"size:    {size_before:,} bytes")
    print(f"bound:   JSON_PREVIEW_MAX_CHARS = {JSON_PREVIEW_MAX_CHARS:,}")

    mode = "" if args.apply else "?mode=ro"
    conn = sqlite3.connect(f"file:{db}{mode}", uri=True)
    try:
        rows, total, over_n, over_chars = _measure(conn)
        print(
            f"\nbefore: {rows} payload rows, {total:,} preview chars total; "
            f"{over_n} over the bound holding {over_chars:,} chars"
        )
        if not over_n:
            print("nothing to do.")
            return 0

        # Stream one payload at a time. SELECTing them together would pull
        # ~350 MB of text into memory for no reason.
        planned: list[tuple[str, int, str]] = []
        failed: list[tuple[str, str]] = []
        for artifact_id, old_len in conn.execute(
            SELECT_OVERSIZED, (JSON_PREVIEW_MAX_CHARS,)
        ).fetchall():
            old = conn.execute(
                "SELECT preview_json FROM artifact_json_payloads WHERE artifact_id = ?",
                (artifact_id,),
            ).fetchone()[0]
            try:
                new = _shrink_one(old)
            except Exception as exc:  # noqa: BLE001 - report and skip, never abort
                failed.append((artifact_id, f"{type(exc).__name__}: {exc}"))
                continue
            planned.append((artifact_id, old_len, new))
            print(f"  {artifact_id}  {old_len:>12,} -> {len(new):>6,}")

        saved = sum(old_len for _, old_len, _ in planned) - sum(
            len(new) for _, _, new in planned
        )
        print(
            f"\n{len(planned)} rows shrinkable, "
            f"{saved:,} chars reclaimable ({saved / 1048576:.1f} MiB)"
        )
        for artifact_id, why in failed:
            print(f"  SKIPPED {artifact_id}: {why}")

        if not args.apply:
            print("\nDRY RUN - nothing written. Re-run with --apply.")
            return 0

        if not args.no_backup:
            backup = db.with_name(f"{db.name}.pre-2ii-{time.strftime('%Y%m%dT%H%M%S')}.bak")
            print(f"\nbacking up to {backup} ...", flush=True)
            shutil.copy2(db, backup)
            print(f"backup is {backup.stat().st_size:,} bytes")

        # One transaction. Only preview_json is touched: json_kind and
        # top_level_keys_json are already correct for every row, and
        # payload_status is a hardcoded literal in the writer, so rewriting
        # either would risk inventing a difference from a real scan.
        with conn:
            conn.executemany(
                "UPDATE artifact_json_payloads SET preview_json = ? WHERE artifact_id = ?",
                [(new, artifact_id) for artifact_id, _, new in planned],
            )
            rows_after, total_after, over_after, _ = _measure(conn)
            if over_after:
                conn.rollback()
                raise SystemExit(
                    f"rolled back: {over_after} rows still exceed the bound"
                )
            if rows_after != rows:
                conn.rollback()
                raise SystemExit(
                    f"rolled back: row count changed {rows} -> {rows_after}"
                )
        print(
            f"\nafter:  {rows_after} payload rows, {total_after:,} preview chars "
            f"total; {over_after} over the bound"
        )

        statuses = conn.execute(
            "SELECT payload_status, COUNT(*) FROM artifact_json_payloads GROUP BY 1"
        ).fetchall()
        print(f"payload_status: {statuses}")

        if args.vacuum:
            print("\nVACUUM ...", flush=True)
            conn.execute("VACUUM")
    finally:
        conn.close()

    size_after = db.stat().st_size
    print(f"\nfile size: {size_before:,} -> {size_after:,} bytes")
    if not args.vacuum and size_after >= size_before:
        print(
            "unchanged on disk as expected: the UPDATE moved ~"
            f"{saved / 1048576:.0f} MiB to the freelist. Re-run with --vacuum "
            "to return it to the filesystem."
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
