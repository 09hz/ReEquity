from __future__ import annotations

import json
from pathlib import Path
import sqlite3
from typing import Any

from .storage import DataCatalogStore, default_data_catalog_paths


def find_live_root(start: Path | None = None) -> Path:
    start = (start or Path(__file__)).resolve()
    for candidate in [start, *start.parents]:
        if candidate.name.lower() == "live" and (candidate / "app.py").exists():
            return candidate
        if (candidate / "Live" / "app.py").exists():
            return candidate / "Live"
    raise RuntimeError("Could not locate Live root containing app.py")


def _db_path(live_root: Path | None = None) -> Path:
    live_root = find_live_root(live_root)
    return default_data_catalog_paths(live_root)["db_path"]


def _loads(value: str | None, default: Any = None) -> Any:
    if value in (None, ""):
        return default
    try:
        return json.loads(value)
    except Exception:
        return default


def ensure_catalog(live_root: Path | None = None) -> DataCatalogStore:
    """The catalog for WRITING: creates the file and its schema. Scanners only."""
    live_root = find_live_root(live_root)
    return DataCatalogStore(_db_path(live_root))


def read_catalog(live_root: Path | None = None) -> DataCatalogStore:
    """The catalog for READING. Every query below uses this, never ensure_catalog.

    A read must not change the file: the catalog may be absent, zero bytes, or
    hold only the quant-schema tables an Auto Lab Theme run wrote, and opening it as a writer
    would create it, or add the catalog schema and switch it to WAL
    (bd ReEquity-ixx). Each query checks ``tables()`` and treats a missing
    table as empty.
    """
    live_root = find_live_root(live_root)
    return DataCatalogStore(_db_path(live_root), read_only=True)


def _row_to_artifact(row: sqlite3.Row) -> dict[str, Any]:
    item = dict(row)
    item["tags"] = _loads(item.pop("tags_json", "[]"), [])
    item["metadata"] = _loads(item.pop("metadata_json", "{}"), {})
    return item


def get_catalog_filter_options(live_root: Path | None = None) -> dict[str, list[dict[str, str]]]:
    store = read_catalog(live_root)
    types: list[str] = []
    exts: list[str] = []
    if "data_artifacts" not in store.tables():
        return _filter_options(types, exts)
    with store.session() as conn:
        types = [
            row[0]
            for row in conn.execute(
                "SELECT DISTINCT artifact_type FROM data_artifacts WHERE artifact_type != 'catalog_internal' ORDER BY artifact_type"
            ).fetchall()
            if row[0]
        ]
        exts = [
            row[0]
            for row in conn.execute(
                "SELECT DISTINCT extension FROM data_artifacts WHERE extension != '' ORDER BY extension"
            ).fetchall()
            if row[0]
        ]
    return _filter_options(types, exts)


def _filter_options(types: list[str], exts: list[str]) -> dict[str, list[dict[str, str]]]:
    return {
        "artifact_types": [{"label": "All artifact types", "value": ""}]
        + [{"label": item.replace("_", " ").title(), "value": item} for item in types],
        "extensions": [{"label": "All extensions", "value": ""}]
        + [{"label": item.upper(), "value": item} for item in exts],
    }


#: "All artifacts" run filter values (bd ReEquity-3d0.6). "" lists everything.
RUN_FILTER_UNATTACHED = "unattached"
RUN_FILTER_ATTACHED = "attached"


def query_artifacts(
    live_root: Path | None = None,
    artifact_type: str = "",
    extension: str = "",
    search: str = "",
    limit: int = 100,
    run_filter: str = "",
) -> list[dict[str, Any]]:
    """Catalog rows for the All artifacts view, newest first.

    ``run_filter`` narrows to files not tied to any run (``"unattached"``) -
    orphans and files written outside a run - or to files that are
    (``"attached"``); anything else lists both.
    """
    store = read_catalog(live_root)
    if "data_artifacts" not in store.tables():
        return []
    clauses = ["artifact_type != 'catalog_internal'"]
    values: list[Any] = []

    if artifact_type:
        clauses.append("artifact_type = ?")
        values.append(str(artifact_type))

    if extension:
        clauses.append("extension = ?")
        values.append(str(extension).lower().lstrip("."))

    if run_filter == RUN_FILTER_UNATTACHED:
        clauses.append("COALESCE(run_id, '') = ''")
    elif run_filter == RUN_FILTER_ATTACHED:
        clauses.append("COALESCE(run_id, '') != ''")

    search = str(search or "").strip()
    if search:
        like = f"%{search}%"
        clauses.append(
            "("
            "file_name LIKE ? OR file_path LIKE ? OR artifact_type LIKE ? OR "
            "symbol LIKE ? OR theme LIKE ? OR source_module LIKE ? OR tags_json LIKE ? OR metadata_json LIKE ?"
            ")"
        )
        values.extend([like, like, like, like.upper(), like, like, like, like])

    limit = max(10, min(int(limit or 100), 500))
    values.append(limit)

    sql = f"""
        SELECT *
        FROM data_artifacts
        WHERE {" AND ".join(clauses)}
        ORDER BY modified_at DESC, indexed_at DESC, file_name ASC
        LIMIT ?
    """

    with store.session() as conn:
        rows = conn.execute(sql, values).fetchall()

    return [_row_to_artifact(row) for row in rows]


def query_run_artifacts(
    store: DataCatalogStore,
    run_ids: list[str] | set[str] | tuple[str, ...],
    artifact_ids: list[str] | set[str] | tuple[str, ...] = (),
) -> list[dict[str, Any]]:
    """The catalog rows that belong to one run: the Experiments detail pane.

    ``run_ids`` are the run's own ids (its experiment_id); ``artifact_ids`` are
    the ids its typed quant rows recorded. A row belongs to the run when

    * its artifact_id is one the run recorded, or
    * its run_id is one of the run's ids, or
    * its run_id is the run id *declared by* a row matched above - one hop.

    The hop is what joins a capture to its runner's files: a Universe run's
    managed capture document is recorded by artifact_id and declares
    ``universe_run_id``; the run directory's results and reports declare (or
    inherit, see ``scanner.attach_inferred_run_ids``) that same id. Every link
    is a declared id, never a name match or a guess (bd ReEquity-3d0.6).

    Read-only, like every query here; a catalog with no data_artifacts table
    reads as no artifacts.
    """
    wanted_runs = {str(item).strip() for item in run_ids if str(item or "").strip()}
    wanted_ids = {str(item).strip() for item in artifact_ids if str(item or "").strip()}
    if not (wanted_runs or wanted_ids) or "data_artifacts" not in store.tables():
        return []

    def select(column: str, values: set[str]) -> list[sqlite3.Row]:
        if not values:
            return []
        marks = ",".join("?" for _ in values)
        with store.session() as conn:
            return conn.execute(
                f"SELECT * FROM data_artifacts WHERE artifact_type != 'catalog_internal' "
                f"AND {column} IN ({marks})",
                sorted(values),
            ).fetchall()

    found: dict[str, sqlite3.Row] = {}
    for row in select("artifact_id", wanted_ids) + select("run_id", wanted_runs):
        found[row["artifact_id"]] = row
    declared = {str(row["run_id"] or "").strip() for row in found.values()} - {""} - wanted_runs
    for row in select("run_id", declared):
        found[row["artifact_id"]] = row

    artifacts = [_row_to_artifact(row) for row in found.values()]
    artifacts.sort(key=lambda item: str(item.get("file_name") or ""))
    artifacts.sort(key=lambda item: str(item.get("modified_at") or ""), reverse=True)
    return artifacts


def artifact_dropdown_options(artifacts: list[dict[str, Any]]) -> list[dict[str, str]]:
    options = []
    for item in artifacts:
        label = (
            f"{item.get('artifact_type', '')} | "
            f"{item.get('file_name', '')} | "
            f"{item.get('size_bytes', 0)} bytes"
        )
        options.append({"label": label[:180], "value": item.get("artifact_id", "")})
    return options


#: Shown for an empty markdown cell. An empty code span renders as a literal
#: "``" (bd ReEquity-3x0, audit M4), so an empty value is never wrapped.
EMPTY_CELL = "—"


def _code(value: Any, *, in_table: bool = False) -> str:
    """``value`` as an inline code span, or EMPTY_CELL when there is nothing."""
    text = str(value if value is not None else "").strip()
    if not text:
        return EMPTY_CELL
    if in_table:
        # GFM splits table cells on "|" even inside a code span.
        text = text.replace("|", "\\|")
    return f"`` {text} ``" if "`" in text else f"`{text}`"


def _markdown_table(rows: list[dict[str, Any]]) -> str:
    if not rows:
        return "No artifacts found."
    lines = [
        "| Type | File | Ext | Size | Symbol | Theme | Run |",
        "|---|---|---:|---:|---|---|---|",
    ]
    for item in rows[:50]:
        cell = {
            key: _code(item.get(key), in_table=True)
            for key in ("artifact_type", "file_name", "extension", "symbol", "theme", "run_id")
        }
        lines.append(
            f"| {cell['artifact_type']} | {cell['file_name']} | {cell['extension']} | "
            f"{int(item.get('size_bytes') or 0)} | "
            f"{cell['symbol']} | {cell['theme']} | {cell['run_id']} |"
        )
    if len(rows) > 50:
        lines.append(
            f"| ... | {len(rows) - 50} more rows not shown in table preview |  |  |  |  |  |"
        )
    return "\n".join(lines)


def format_artifact_table_markdown(artifacts: list[dict[str, Any]]) -> str:
    return _markdown_table(artifacts)


def _get_artifact_by_id(store: DataCatalogStore, artifact_id: str) -> dict[str, Any] | None:
    if "data_artifacts" not in store.tables():
        return None
    with store.session() as conn:
        row = conn.execute(
            "SELECT * FROM data_artifacts WHERE artifact_id = ?", [artifact_id]
        ).fetchone()
    return _row_to_artifact(row) if row else None


def _read_text_preview(live_root: Path, artifact: dict[str, Any], max_chars: int = 12000) -> str:
    rel = str(artifact.get("file_path") or "")
    path = (live_root / rel).resolve()
    try:
        if not path.exists():
            return "File path no longer exists on disk."
        text = path.read_text(encoding="utf-8", errors="replace")
        if len(text) > max_chars:
            text = text[:max_chars].rstrip() + "\n\n<!-- preview truncated -->"
        return text
    except Exception as exc:
        return f"Could not read text preview: {exc}"


def _preview_row(store: DataCatalogStore, table: str, artifact_id: str) -> sqlite3.Row | None:
    if table not in store.tables():
        return None
    with store.session() as conn:
        return conn.execute(
            f"SELECT * FROM {table} WHERE artifact_id = ?", [artifact_id]
        ).fetchone()


def _format_json_preview(store: DataCatalogStore, artifact_id: str) -> str:
    row = _preview_row(store, "artifact_json_payloads", artifact_id)
    if not row:
        return "No JSON preview indexed yet. Click **Rescan Live/data**."
    item = dict(row)
    keys = _loads(item.get("top_level_keys_json"), [])
    preview = _loads(item.get("preview_json"), {})
    lines = [
        "## JSON preview",
        "",
        f"- JSON kind: `{item.get('json_kind') or 'unknown'}`",
        f"- Payload status: `{item.get('payload_status')}`",
        f"- Top-level keys: `{', '.join(keys) if keys else 'none'}`",
    ]
    if item.get("error"):
        lines.append(f"- Error: `{item.get('error')}`")
    lines.extend(
        [
            "",
            "```json",
            json.dumps(preview, indent=2, ensure_ascii=False, default=str)[:12000],
            "```",
        ]
    )
    return "\n".join(lines)


def _format_csv_preview(store: DataCatalogStore, artifact_id: str) -> str:
    row = _preview_row(store, "artifact_csv_datasets", artifact_id)
    if not row:
        return "No CSV preview indexed yet. Click **Rescan Live/data**."
    item = dict(row)
    headers = _loads(item.get("headers_json"), [])
    sample = _loads(item.get("sample_rows_json"), [])
    lines = [
        "## CSV preview",
        "",
        f"- Rows: `{item.get('row_count')}`",
        f"- Columns: `{item.get('column_count')}`",
        f"- Headers: `{', '.join(headers) if headers else 'none'}`",
    ]
    if item.get("error"):
        lines.append(f"- Error: `{item.get('error')}`")
    if headers and sample:
        lines.extend(
            [
                "",
                "| " + " | ".join(headers[:12]) + " |",
                "|" + "|".join(["---"] * min(len(headers), 12)) + "|",
            ]
        )
        for row in sample[:20]:
            lines.append(
                "| " + " | ".join(str(row.get(header, ""))[:80] for header in headers[:12]) + " |"
            )
    return "\n".join(lines)


def _format_markdown_preview(
    store: DataCatalogStore, artifact_id: str, live_root: Path, artifact: dict[str, Any]
) -> str:
    row = _preview_row(store, "markdown_documents", artifact_id)
    if row:
        item = dict(row)
        headings = _loads(item.get("headings_json"), [])
        lines = [
            f"# {item.get('title') or artifact.get('file_name')}",
            "",
            f"- Word count: `{item.get('word_count')}`",
            f"- Line count: `{item.get('line_count')}`",
            f"- Headings: `{', '.join(headings[:15]) if headings else 'none'}`",
            "",
            "---",
            "",
            item.get("preview_text") or "",
        ]
        return "\n".join(lines)
    return _read_text_preview(live_root, artifact)


def get_artifact_preview(live_root: Path | None = None, artifact_id: str = "") -> str:
    live_root = find_live_root(live_root)
    store = read_catalog(live_root)
    artifact = _get_artifact_by_id(store, artifact_id)
    if not artifact:
        return "No artifact selected."

    header = [
        f"# {artifact.get('file_name', '')}",
        "",
        f"- Artifact type: {_code(artifact.get('artifact_type'))}",
        f"- Extension: {_code(artifact.get('extension'))}",
        f"- Size: `{artifact.get('size_bytes', 0)} bytes`",
        f"- Path: {_code(artifact.get('file_path'))}",
        f"- Source module: {_code(artifact.get('source_module'))}",
        f"- Symbol: {_code(artifact.get('symbol'))}",
        f"- Theme: {_code(artifact.get('theme'))}",
        f"- Tags: {_code(', '.join(artifact.get('tags') or []))}",
        "",
        "---",
        "",
    ]

    ext = str(artifact.get("extension") or "").lower()
    if ext == "md":
        body = _format_markdown_preview(store, artifact_id, live_root, artifact)
    elif ext == "json":
        body = _format_json_preview(store, artifact_id)
    elif ext == "csv":
        body = _format_csv_preview(store, artifact_id)
    elif ext in {"txt", "log", "html"}:
        body = "```text\n" + _read_text_preview(live_root, artifact) + "\n```"
    else:
        body = (
            "Preview is not available for this file type yet.\n\n"
            "The artifact is indexed in the catalog, but the raw file remains on disk."
        )

    return "\n".join(header) + body


def load_catalog_view(
    live_root: Path | None = None,
    artifact_type: str = "",
    extension: str = "",
    search: str = "",
    limit: int = 100,
    run_filter: str = "",
) -> dict[str, Any]:
    """Read the catalog for the Experiments tab's All artifacts view. Never scans.

    This was ``refresh_or_scan_catalog(do_scan=...)``. The scanning half is
    gone, not bypassed (bd ReEquity-5ut.7): with ``do_scan=True`` the whole walk
    of ``Live/data`` ran synchronously on a Dash callback thread, with no
    progress, no cancel and no timeout. Scans now go through
    ``scan_job_manager.CatalogScanJobManager``, and the name no longer offers a
    choice that should not exist on a callback path.
    """
    live_root = find_live_root(live_root)
    store = read_catalog(live_root)

    artifacts = query_artifacts(
        live_root=live_root,
        artifact_type=artifact_type,
        extension=extension,
        search=search,
        limit=limit,
        run_filter=run_filter,
    )
    options = artifact_dropdown_options(artifacts)
    filters = get_catalog_filter_options(live_root)
    counts = store.counts()

    return {
        "artifacts": artifacts,
        "artifact_options": options,
        "filter_options": filters,
        "counts": counts,
        "table_markdown": format_artifact_table_markdown(artifacts),
    }
