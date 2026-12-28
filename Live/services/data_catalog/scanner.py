from __future__ import annotations

from pathlib import Path, PurePosixPath
import csv
import hashlib
import json
import re
import sqlite3
import uuid
from datetime import datetime, timezone
from typing import Any

from .artifact_registry import classify_artifact, infer_symbol, infer_theme, source_module, tags_for
from .csv_dialect import delimiter_of, sniff_dialect
from .markdown_index import parse_markdown
from .models import dumps, utc_now_iso
from .storage import JOIN_KEYS_MARKER, PREVIEW_TABLES, DataCatalogStore, default_data_catalog_paths

# Files per commit during a scan. Bounds how long a scan holds the catalog's write
# lock against other writers; see the comment in the scan loop.
_COMMIT_EVERY = 200


SKIP_SUFFIXES = {".pyc", ".tmp", ".lock", ".sqlite-wal", ".sqlite-shm", ".db-wal", ".db-shm"}
SKIP_DIRS = {".git", "__pycache__", ".pytest_cache", "node_modules"}


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


# How often the per-file progress MESSAGE is refreshed. The counter itself
# advances on every file; only the human-readable line is throttled, so a
# 50,000-file scan does not spend its time formatting strings nobody reads
# between two polls of a 1-second dcc.Interval.
_PROGRESS_EVERY = 25


def _report(
    reporter: Any | None,
    current: int | None = None,
    total: int | None = None,
    message: str | None = None,
) -> None:
    """Forward progress to a job reporter if the caller supplied one."""
    if reporter is None:
        return
    reporter.set_progress(current=current, total=total, message=message)


def _iso_from_timestamp(value: float | None) -> str:
    """Format a stat() epoch timestamp as a UTC ISO string.

    Matches utc_now_iso()'s format so created_at, modified_at and indexed_at
    are directly comparable and sortable as text in SQL.

    These two columns were previously hardcoded to "" even though the caller
    had already taken a stat(). That made the Data Library's
    `ORDER BY modified_at DESC, indexed_at DESC, file_name ASC` collapse to
    indexed_at (near-identical across one scan) and then alphabetical — so
    "show my most recent research output", the main point of the tab, did not
    work. See bd ReEquity-5ut.4.
    """
    if value is None:
        return ""
    try:
        return datetime.fromtimestamp(float(value), timezone.utc).isoformat()
    except (OverflowError, OSError, ValueError):
        # Some filesystems report nonsense birth times; an empty string is the
        # documented "unknown" value for these columns.
        return ""


def _rel(path: Path, live_root: Path) -> str:
    try:
        return str(path.relative_to(live_root)).replace("\\", "/")
    except Exception:
        return str(path).replace("\\", "/")


MANAGED_DIR = "managed_artifacts"
# The Artifact Writer's id is a 24-char slice of a sha256 hex digest
# (artifact_writer.make_path), appended as the final underscore-separated
# component of the filename stem.
_MANAGED_ID_RE = re.compile(r"^[0-9a-f]{24}$")


def managed_artifact_id(path: Path) -> str:
    """Recover the Artifact Writer's own id from a managed artifact's filename.

    Returns "" for anything that is not clearly an Artifact Writer file, so the
    caller falls back to the path-derived id.

    WHY: the typed quant_schema tables store the Artifact Writer's id, while the
    Data Library reads this catalog. The catalog used to mint its OWN
    content-derived id for every file, including the ones under
    Live/data/managed_artifacts/ that the writer had already registered. One
    physical file therefore had two ids in two databases, and resolving an
    experiment's artifact from the Data Library was impossible — it returned
    zero rows rather than failing loudly. See bd ReEquity-5ut.11.

    artifact_writer.make_path builds the stem as
    ``<utc_timestamp>_[prefix_][symbol_][theme_]<artifact_id>``, so the id is
    the last component. The match is deliberately strict — exactly 24 lowercase
    hex characters — because adopting a WRONG id would be worse than minting a
    new one: it would silently point a catalog row at another run's artifact.
    """
    if MANAGED_DIR not in path.parts:
        return ""
    candidate = path.stem.rsplit("_", 1)[-1]
    return candidate if _MANAGED_ID_RE.match(candidate) else ""


def path_artifact_id(path: Path, live_root: Path) -> str:
    """Derive a stable artifact id from the normalized catalog file path."""
    relative_path = _rel(Path(path), Path(live_root))
    return hashlib.sha256(relative_path.encode("utf-8")).hexdigest()[:24]


# The run-id keys the research runners write, most specific first. The order is
# behaviour: a walk-forward payload also carries the universe_run_id of the
# universe it was built from (walk_forward_runner records that lineage), so
# walk_forward_run_id must win or every walk-forward run would be filed under
# its parent universe run. Names taken from the capture_research_run extra=
# dicts in universe_runner.py and walk_forward_runner.py, plus the
# experiment_id / run_id used by the Auto Lab reporters.
RUN_ID_KEYS = ("walk_forward_run_id", "universe_run_id", "experiment_id", "run_id")

# Where those keys sit. A runner's own results file has them at the top level;
# a managed capture document (result_capture._payload_document) nests the
# capture_research_run extra= under "context" and the runner payload under
# "payload".
_JOIN_KEY_SECTIONS = ("context", "payload")


def _join_key_value(value) -> str:
    # bool is an int subclass; True is not a run id.
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        return ""
    return str(value).strip()


def payload_join_keys(obj) -> tuple[str, str]:
    """Return ``(run_id, strategy_family)`` from a parsed JSON artifact.

    These are the catalog's secondary join keys: the way to group the Data
    Library by run, and the only join available for files outside
    managed_artifacts, where artifact_id adoption does not apply. They used to
    be written as "" for every row (bd ReEquity-5ut.13).

    strategy_family is taken only from an explicit ``strategy_family`` key.
    It is deliberately NOT defaulted from the path: source_module already
    records the module, and copying it here would file every plain CSV under a
    "data_catalog" strategy family. An empty key joins nothing, which is
    better than a key that joins the wrong rows.
    """
    if not isinstance(obj, dict):
        return "", ""
    sections = [obj] + [
        obj[name] for name in _JOIN_KEY_SECTIONS if isinstance(obj.get(name), dict)
    ]

    def first(keys) -> str:
        for key in keys:
            for section in sections:
                value = _join_key_value(section.get(key))
                if value:
                    return value
        return ""

    return first(RUN_ID_KEYS), first(("strategy_family",))


#: metadata_json key naming the evidence a row's run_id was inferred from.
RUN_ID_INFERRED_FROM = "run_id_inferred_from"


def attach_inferred_run_ids(conn: sqlite3.Connection) -> int:
    """Give run-less catalog rows the run_id their run DECLARES; return the count.

    The Experiments tab lists a run's artifacts by ``data_artifacts.run_id``,
    but only JSON payloads carry a run id, so every Markdown report a runner
    writes next to its results file was orphaned (bd ReEquity-3d0.6). Two
    rules, both resting on a run id some JSON file in the catalog declares:

    1. sidecar: ``report.md`` inherits from ``report.json`` beside it (same
       directory, same stem) - how the Theme run's feedback note is written;
    2. run directory: a file inherits the NAME of its nearest ancestor
       directory when a JSON file directly inside that directory declares that
       very name as its run id - the per-run layout the Universe,
       Walk-Forward and Theme runners use (``<runs dir>/<run_id>/...``).

    Nothing is guessed: a directory merely *looking* like a run id attaches
    nothing, and a row with a run id of its own is never touched. The evidence
    is recorded under ``metadata_json[RUN_ID_INFERRED_FROM]``.

    Runs over the whole catalog on every scan, so legacy rows are attached by
    a rescan without being re-hashed, and a re-indexed file (whose upsert
    resets run_id to its payload's) is re-attached in the same scan.
    """
    rows = conn.execute(
        "SELECT artifact_id, file_path, extension, run_id, metadata_json FROM data_artifacts"
    ).fetchall()
    by_stem: dict[tuple[str, str], str] = {}
    in_dir: dict[str, set[str]] = {}
    for row in rows:
        run_id = str(row["run_id"] or "").strip()
        if row["extension"] != "json" or not run_id:
            continue
        path = PurePosixPath(str(row["file_path"]))
        by_stem[(str(path.parent), path.stem)] = run_id
        in_dir.setdefault(str(path.parent), set()).add(run_id)

    attached = 0
    for row in rows:
        if str(row["run_id"] or "").strip():
            continue
        path = PurePosixPath(str(row["file_path"]))
        run_id, evidence = "", ""
        sidecar = by_stem.get((str(path.parent), path.stem))
        if sidecar:
            run_id, evidence = sidecar, f"sidecar:{path.parent / (path.stem + '.json')}"
        else:
            for parent in path.parents:
                if parent.name and parent.name in in_dir.get(str(parent), ()):
                    run_id, evidence = parent.name, f"run_directory:{parent}"
                    break
        if not run_id:
            continue
        try:
            metadata = json.loads(row["metadata_json"] or "{}")
        except ValueError:
            metadata = {}
        if not isinstance(metadata, dict):
            metadata = {}
        metadata[RUN_ID_INFERRED_FROM] = evidence
        conn.execute(
            "UPDATE data_artifacts SET run_id = ?, metadata_json = ? WHERE artifact_id = ?",
            [run_id, dumps(metadata), row["artifact_id"]],
        )
        attached += 1
    return attached


def _skip(path: Path) -> bool:
    if any(part in SKIP_DIRS for part in path.parts):
        return True
    if path.name.startswith("data_catalog.sqlite"):
        return True
    return path.suffix.lower() in SKIP_SUFFIXES


def _catalog_artifacts(conn: sqlite3.Connection) -> dict[str, str]:
    return {
        row["file_path"]: row["artifact_type"]
        for row in conn.execute("SELECT file_path, artifact_type FROM data_artifacts")
    }


def _artifact_type_counts(artifacts: dict[str, str]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for artifact_type in artifacts.values():
        counts[artifact_type] = counts.get(artifact_type, 0) + 1
    return counts


# How much serialized JSON a single artifact "preview" may occupy.
#
# This bound exists because its absence cost 352 MB. _json_preview used to cap
# the NUMBER of top-level keys at 20 while keeping each value whole, so an Auto
# Lab experiment_run.json with one 11 MB "results" array was stored complete -
# in a column storage.py stamps `payload_status = "preview_only"`. 123 such
# rows took the owner's catalog to 372 MB (bd ReEquity-2ii).
#
# 64 KB is far more than the Data Library's preview pane renders and still
# leaves the file's shape legible.
JSON_PREVIEW_MAX_CHARS = 65_536

_TRUNCATION_NOTE = "__truncated__"


def _fits(value) -> bool:
    try:
        return len(json.dumps(value)) <= JSON_PREVIEW_MAX_CHARS
    except (TypeError, ValueError):
        return False


def _shrink(value, budget: int):
    """Return a representation of `value` that serializes within `budget`.

    Containers are shortened element-wise and long strings clipped, so the
    SHAPE of the data survives even when the volume cannot. Anything dropped is
    replaced by a marker containing the word "truncated", because a silently
    clipped preview is indistinguishable from the real payload.
    """
    if budget <= 0:
        return _TRUNCATION_NOTE

    if isinstance(value, str):
        if len(value) <= budget:
            return value
        keep = max(budget - 40, 0)
        return value[:keep] + f"...[truncated, {len(value)} chars total]"

    if isinstance(value, dict):
        out = {}
        used = 0
        for key, item in value.items():
            if used >= budget:
                out[_TRUNCATION_NOTE] = f"{len(value) - len(out)} more keys truncated"
                break
            share = max((budget - used) // 2, 64)
            shrunk = _shrink(item, share)
            out[str(key)] = shrunk
            used = len(json.dumps(out))
        return out

    if isinstance(value, list):
        out = []
        used = 0
        for item in value:
            if used >= budget:
                out.append(f"...[truncated, {len(value)} items total]")
                break
            share = max((budget - used) // 2, 64)
            out.append(_shrink(item, share))
            used = len(json.dumps(out))
        return out

    # Numbers, booleans and None are already small.
    return value


def _bounded_preview(value):
    if _fits(value):
        return value

    # _shrink can overshoot its budget, because both container branches append
    # an element and only then re-measure, and each nested call can overshoot
    # in the same way. The excess is usually tiny -- measured on the owner's
    # catalog, one 11.8 MB payload shrank to 65,677 chars, 141 over the bound.
    #
    # Retry with a smaller budget rather than giving up on the first miss. The
    # previous code dropped straight to the describe-only fallback, which threw
    # away the whole structure for an overshoot of 0.2%: 16 of the 65 oversized
    # rows in the real catalog lost their shape entirely and became a 49-char
    # string. Shape is the entire point of a preview, so trade a smaller
    # preview for a present one.
    budget = JSON_PREVIEW_MAX_CHARS
    for _ in range(8):
        shrunk = _shrink(value, budget)
        if _fits(shrunk):
            return shrunk
        budget //= 2

    # Last resort: describe rather than store.
    return {
        _TRUNCATION_NOTE: f"payload truncated; type {type(value).__name__}"
    }


def _read_json(path: Path):
    """Parse a JSON file once; return ``(obj, preview_tuple)``.

    The scan needs the whole object for the join keys and a bounded preview of
    it, so the file is read and parsed a single time for both. ``obj`` is None
    when the file does not parse.
    """
    try:
        obj = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except Exception as exc:
        return None, ("", [], {}, str(exc))
    return obj, _json_preview_of(obj)


def _json_preview(path: Path):
    return _read_json(path)[1]


def _json_preview_of(obj):
    try:
        if isinstance(obj, dict):
            keys = [str(k) for k in list(obj.keys())[:100]]
            preview = {k: obj[k] for k in list(obj.keys())[:20]}
            return "object", keys, _bounded_preview(preview), ""
        if isinstance(obj, list):
            keys = [str(k) for k in obj[0].keys()] if obj and isinstance(obj[0], dict) else []
            return "array", keys[:100], _bounded_preview(obj[:20]), ""
        return type(obj).__name__, [], _bounded_preview(obj), ""
    except Exception as exc:
        return "", [], {}, str(exc)


def _csv_preview(path: Path):
    """Preview a CSV using its OWN delimiter, not an assumed comma.

    Returns the detected delimiter so the catalog records what was actually
    parsed. Previously this used DictReader's default dialect while the
    ingestion path sniffed, so a semicolon file previewed as one wide column.
    See bd ReEquity-5ut.8.
    """
    try:
        dialect = sniff_dialect(path)
        delimiter = delimiter_of(dialect)
        with path.open("r", encoding="utf-8", errors="replace", newline="") as handle:
            reader = csv.DictReader(handle, dialect=dialect)
            headers = list(reader.fieldnames or [])
            sample = []
            count = 0
            for row in reader:
                count += 1
                if len(sample) < 25:
                    sample.append(dict(row))
        return headers, count, len(headers), sample, "", delimiter
    except Exception as exc:
        return [], 0, 0, [], str(exc), ","


def _unchanged_since_last_scan(
    fingerprint: dict | None,
    derived: dict,
    size_bytes: int,
    modified_at: str,
    preview_ids: dict[str, set[str]],
) -> bool:
    """True when the catalog already holds this exact file and nothing derived
    from its PATH has changed either, so re-reading it would be wasted I/O.

    (size, mtime) is the identity test. Size is part of the key because mtime
    alone misses an edit that preserves the timestamp -- an archive extracted
    with `-m`, a restore from backup, or any write within the filesystem's
    timestamp granularity.

    mtime is compared as the SAME ISO string the catalog stores, formatted by
    _iso_from_timestamp, not as a float against text. A raw `st_mtime` can
    never equal an ISO string, so that comparison would be false for every
    file forever: the short-circuit would be a silent no-op that still passed
    any test which only checked the scan's output rows.

    Everything else in the key is derived from the path, not the bytes, so it
    is free to recompute. It is compared because those derivations live in
    artifact_registry and DO change between releases: a file that stopped
    being classified as a generic data_file must be re-indexed even though its
    bytes never moved. Without this, a classifier fix would only reach files
    that happened to be edited afterwards.
    """
    if fingerprint is None:
        return False
    # An empty sha256 means an earlier scan recorded the row without ever
    # hashing it. Treat it as unknown content and hash it now.
    if not fingerprint.get("sha256"):
        return False
    if fingerprint.get("size_bytes") != int(size_bytes):
        return False
    if fingerprint.get("modified_at") != modified_at:
        return False
    for field in ("artifact_id", "artifact_type", "source_module", "symbol", "theme", "tags_json"):
        if fingerprint.get(field) != derived[field]:
            return False
    extension = derived["extension"]
    if extension in PREVIEW_TABLES:
        if derived["artifact_id"] not in preview_ids.get(extension, set()):
            return False
    # run_id/strategy_family come from the payload, not the path, so the
    # path-derived comparison above cannot see that they were never derived.
    if extension == "json" and not fingerprint.get(JOIN_KEYS_MARKER):
        return False
    return True


def _rekey_legacy_artifact_ids(
    live_root: Path,
    store: DataCatalogStore,
    conn: sqlite3.Connection,
    result: dict,
) -> None:
    """Bring pre-path-addressed artifact ids up to date before the walk.

    data_artifacts keys on artifact_id and holds file_path UNIQUE. A row
    written before identity became path-addressed (bd ReEquity-5ut.11) still
    carries its old content-derived id, so upsert_artifact's
    ON CONFLICT(artifact_id) never fires for it: the statement is an INSERT of
    a NEW id for a path the table already has, and SQLite raises
    "UNIQUE constraint failed: data_artifacts.file_path". The owner's catalog
    produced 197 of those, and because the colliding row never refreshed, no
    JSON row in a legacy run directory ever got the run_id its payload
    declares -- which then starves attach_inferred_run_ids of the evidence
    every run-less file beside it depends on (bd ReEquity-6js).

    The re-key itself is migrations.migrate_artifact_ids_to_paths, which also
    moves the dependent preview rows with the artifact. It is called, not
    reimplemented (AGENTS.md rule 6); its CLI stays as the manual tool. It is
    idempotent and cheap when nothing needs changing -- one SELECT over
    data_artifacts and no writes -- so running it on every scan is affordable.

    WHY THIS SEAM: it is the one place every live rescan passes through (the
    Data Library's scan button via scan_job_manager, the self-tests, and
    scanner.main()), and it is the first statement of the scan's own session,
    so the re-key lands before artifact_fingerprints reads the ids the walk
    compares against -- on the scan's single connection and inside its
    transaction, which keeps the scan one connection and one transaction. Read
    paths never reach it: the Experiments tab opens the store with
    read_only=True and only queries, and the guard below means even a
    read-only store handed to a scan writes nothing.
    """
    if store.read_only or not store.db_path.is_file():
        return
    # Imported here, not at module scope: migrations imports this module for
    # managed_artifact_id / path_artifact_id.
    from .migrations import migrate_artifact_ids_to_paths

    changes_before = conn.total_changes
    try:
        migration = migrate_artifact_ids_to_paths(
            live_root, dry_run=False, conn=conn
        )
    except Exception as exc:
        if conn.total_changes != changes_before:
            # It failed PART WAY THROUGH its UPDATEs. Half a re-key must never
            # be committed with the rest of the scan, so let it escape: nothing
            # else has run yet (this is the session's first statement), so
            # store.session() closes without committing and the catalog is left
            # exactly as it was.
            raise
        # It failed before writing anything -- a path-derived id collision is
        # detected up front, from the SELECT alone. Record it like a per-file
        # failure instead: the walk still runs and the scan reports
        # PASS_WITH_ERRORS rather than raising.
        result["errors"].append({
            "path": str(store.db_path),
            "error": f"legacy artifact id re-key failed: {exc}",
        })
        return
    result["artifacts_rekeyed"] = int(migration["artifacts_changed"])


def scan_data_folder(
    live_root: Path,
    data_root: Path | None = None,
    store: DataCatalogStore | None = None,
    reporter: Any | None = None,
) -> dict:
    """Index Live/data into the catalog.

    ``reporter`` is the progress/cancel helper from
    ``services/jobs/background_job_manager.py``. It is duck-typed on purpose --
    this module must stay importable without the jobs package, and the CLI in
    main() passes nothing -- but when present it is how the Data Library's
    background scan job reports progress and observes cancellation and its
    timeout. See bd ReEquity-5ut.7.

    The whole scan is one connection and one transaction (bd ReEquity-0nf): an
    exception that escapes it, including a cancel or timeout, leaves the catalog
    as it was. A failure confined to one file is recorded in ``errors`` and the
    rest of the scan still commits.
    """
    live_root = Path(live_root).resolve()
    data_root = Path(data_root or live_root / "data").resolve()
    store = store or DataCatalogStore(default_data_catalog_paths(live_root)["db_path"])
    result = {
        "run_id": "scan_" + uuid.uuid4().hex[:12],
        "started_at": utc_now_iso(),
        "completed_at": "",
        "status": "running",
        "root_path": str(data_root),
        "files_seen": 0,
        "files_indexed": 0,
        "files_skipped": 0,
        # Files already in the catalog with an identical (size, mtime) and
        # identical path-derived fields. Reported separately from
        # files_skipped, which means "not a catalog file at all", so a rescan
        # that legitimately indexes nothing does not read as a scan that saw
        # nothing. Not persisted by record_scan: data_catalog_scan_runs has no
        # column for it and adding one would need a migration for every
        # existing catalog.
        "files_unchanged": 0,
        # Run-less rows this scan attached to the run their directory or
        # sidecar JSON declares (attach_inferred_run_ids). Like files_unchanged,
        # reported but not persisted by record_scan.
        "runs_attached": 0,
        # Rows whose pre-path-addressed artifact_id this scan re-keyed
        # (_rekey_legacy_artifact_ids). Reported, not persisted, for the same
        # reason as the two fields above.
        "artifacts_rekeyed": 0,
        "errors": [],
        "artifact_type_counts": {},
    }
    indexed_types: dict[str, str] = {}

    if not data_root.exists():
        # files_indexed stays 0: this scan indexed nothing. Reporting the rows
        # the catalog already holds would answer a different question than the
        # field name asks, and record_scan persists it as a per-run number.
        result["status"] = "missing_data_root"
        result["completed_at"] = utc_now_iso()
        store.record_scan(result)
        return result

    with store.session() as conn:
        # First, before anything reads an id: a legacy row must already hold
        # its path-derived id when the first upsert computes that id, or the
        # upsert collides on file_path instead of updating the row.
        _rekey_legacy_artifact_ids(live_root, store, conn, result)

        # One query each, before the walk, instead of a SELECT per file. Both are
        # the inputs to the re-hash decision below.
        fingerprints = store.artifact_fingerprints(conn=conn)
        preview_ids = store.preview_artifact_ids(conn=conn)

        # Materialized rather than streamed so the walk has a TOTAL, which is what
        # makes a percentage meaningful to the UI. rglob already walks the whole
        # tree; this holds one Path per file while it does.
        paths = sorted(path for path in data_root.rglob("*") if path.is_file())
        _report(reporter, 0, len(paths), f"Scanning {len(paths)} file(s) under {data_root}...")

        for index, path in enumerate(paths, start=1):
            # Commit in bounded batches rather than once at the end. One
            # transaction for the whole walk was the first shape of this fix and it
            # traded connection churn for a write lock held for the entire scan --
            # on a large tree, minutes during which a finishing backtest cannot
            # write its rows. A scan is idempotent (every file is an upsert keyed by
            # path), so a partial scan is recoverable by re-running it, which is
            # also what the per-file-connection version did. A blocked concurrent
            # writer is not recoverable.
            if index > 1 and (index - 1) % _COMMIT_EVERY == 0:
                conn.commit()
            if reporter is not None:
                # Checked per file: this is the only point at which a cancel or a
                # timeout can stop a scan, since a thread cannot be interrupted
                # from outside.
                reporter.raise_if_cancelled()
                _report(
                    reporter,
                    index,
                    len(paths),
                    f"Indexing {path.name} ({index} of {len(paths)})"
                    if index % _PROGRESS_EVERY == 0 or index == len(paths)
                    else None,
                )
            result["files_seen"] += 1
            if _skip(path):
                result["files_skipped"] += 1
                continue
            try:
                artifact_type = classify_artifact(path)
                if artifact_type == "catalog_internal":
                    result["files_skipped"] += 1
                    continue
                stat = path.stat()
                managed_id = managed_artifact_id(path)
                file_path = _rel(path, live_root)
                derived = {
                    # One physical file must have ONE id. For files the Artifact
                    # Writer produced, adopt ITS id instead of minting a second,
                    # path-derived one — otherwise the typed quant_schema tables
                    # (which store the writer's id) can never be joined to the Data
                    # Library (which reads this catalog), and the join fails as an
                    # empty result rather than an error. See bd ReEquity-5ut.11.
                    "artifact_id": managed_id or path_artifact_id(path, live_root),
                    "artifact_type": artifact_type,
                    "extension": path.suffix.lower().lstrip("."),
                    "source_module": source_module(path),
                    "symbol": infer_symbol(path),
                    "theme": infer_theme(path),
                    "tags_json": dumps(tags_for(path, artifact_type)),
                }
                modified_at = _iso_from_timestamp(stat.st_mtime)

                # The point of bd ReEquity-5ut.7: every scan used to SHA256 every
                # byte of every file unconditionally, and then re-read the whole
                # file again to rebuild its preview. Live/data accumulates replay
                # caches, Auto Lab run bundles and market bars, so that grew
                # without bound. mtime was already being recorded here and never
                # consulted.
                if _unchanged_since_last_scan(
                    fingerprints.get(file_path), derived, stat.st_size, modified_at, preview_ids
                ):
                    result["files_unchanged"] += 1
                    # Deliberately NOT added to indexed_types: this scan indexed
                    # nothing for this file, and files_indexed is a per-run number
                    # that record_scan persists.
                    continue

                ext = derived["extension"]
                parsed = None
                metadata = {"absolute_path": str(path), "policy": "metadata_preview_only_no_move_no_delete"}
                if ext == "json":
                    parsed, json_preview = _read_json(path)
                    metadata[JOIN_KEYS_MARKER] = True
                run_id, strategy_family = payload_join_keys(parsed)

                row = {
                    **derived,
                    "file_path": file_path,
                    "file_name": path.name,
                    "size_bytes": int(stat.st_size),
                    "sha256": _sha256(path),
                    "created_at": _iso_from_timestamp(
                        getattr(stat, "st_birthtime", None) or stat.st_ctime
                    ),
                    "modified_at": modified_at,
                    "indexed_at": utc_now_iso(),
                    "strategy_family": strategy_family,
                    "run_id": run_id,
                    "metadata_json": dumps(metadata),
                }
                store.upsert_artifact(row, conn=conn)
                indexed_types[row["file_path"]] = artifact_type

                if ext == "json":
                    kind, keys, preview, err = json_preview
                    store.upsert_json_preview(row["artifact_id"], kind, keys, preview, err, conn=conn)
                elif ext == "csv":
                    headers, rows, cols, sample, err, delimiter = _csv_preview(path)
                    store.upsert_csv_preview(row["artifact_id"], headers, rows, cols, sample, err, delimiter, conn=conn)
                elif ext == "md":
                    store.upsert_markdown(row["artifact_id"], parse_markdown(path), conn=conn)

            except Exception as exc:
                # Some SQLite errors (disk full, I/O) abort the whole transaction.
                # Carrying on would commit only the files that came after.
                if conn.total_changes and not conn.in_transaction:
                    raise
                result["errors"].append({"path": str(path), "error": str(exc)})

        # After the walk, so every JSON row's declared run_id is in place
        # before the run-less rows beside it look for one (bd ReEquity-3d0.6).
        result["runs_attached"] = attach_inferred_run_ids(conn)

        # The bug this closes: files_indexed used to be incremented per upsert, so a
        # row that collided away was still counted. Count what the TABLE actually
        # holds for the paths this scan touched -- intersecting with indexed_types
        # rather than taking the whole catalog, so a scan of a subset never inherits
        # rows from an earlier scan of a different root.
        persisted = _catalog_artifacts(conn)
        missing_paths = sorted(set(indexed_types) - set(persisted))
        for file_path in missing_paths:
            result["errors"].append({
                "path": file_path,
                "error": "artifact row is missing after the scan upsert",
            })
        confirmed = {
            file_path: artifact_type
            for file_path, artifact_type in indexed_types.items()
            if file_path in persisted
        }
        result["files_indexed"] = len(confirmed)
        result["artifact_type_counts"] = _artifact_type_counts(confirmed)
        result["status"] = "PASS" if not result["errors"] else "PASS_WITH_ERRORS"
        result["completed_at"] = utc_now_iso()
        store.record_scan(result, conn=conn)
    _report(
        reporter,
        len(paths),
        len(paths),
        f"Indexed {result['files_indexed']}, unchanged {result['files_unchanged']}, "
        f"skipped {result['files_skipped']} of {result['files_seen']} file(s).",
    )
    return result


def main() -> int:
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo-root", type=Path, default=None)
    parser.add_argument("--live-root", type=Path, default=None)
    args = parser.parse_args()
    live_root = args.live_root or ((args.repo_root / "Live") if args.repo_root else Path.cwd())
    if live_root.name.lower() != "live" and (live_root / "Live").exists():
        live_root = live_root / "Live"
    result = scan_data_folder(live_root)
    print(result)
    return 0 if result["status"] in {"PASS", "PASS_WITH_ERRORS"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
