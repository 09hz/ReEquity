from __future__ import annotations

from pathlib import Path
import ast
import inspect
import json
import sys
import tempfile


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[3]


def _collect_ids(component):
    found = set()
    stack = [component]
    while stack:
        item = stack.pop()
        if item is None:
            continue
        if isinstance(item, (list, tuple)):
            stack.extend(item)
            continue
        item_id = getattr(item, "id", None)
        if item_id:
            found.add(str(item_id))
        children = getattr(item, "children", None)
        if isinstance(children, (list, tuple)):
            stack.extend(children)
        elif children is not None:
            stack.append(children)
    return found


def main() -> int:
    repo_root = _repo_root()
    live_root = repo_root / "Live"
    files = [
        live_root / "ui" / "data_library_ui.py",
        live_root / "services" / "data_catalog" / "data_library_queries.py",
        live_root / "services" / "data_catalog" / "data_library_callbacks.py",
        live_root / "services" / "data_catalog" / "scanner.py",
        live_root / "services" / "data_catalog" / "storage.py",
        live_root / "app.py",
    ]

    for path in files:
        if not path.exists():
            print(f"Missing required file: {path}")
            return 2
        ast.parse(path.read_text(encoding="utf-8", errors="replace"))

    app_text = (live_root / "app.py").read_text(encoding="utf-8", errors="replace")
    if "v23.4 Data Library UI Integration" not in app_text:
        print("app.py missing v23.4 Data Library integration marker.")
        return 3

    if str(live_root) not in sys.path:
        sys.path.insert(0, str(live_root))

    from ui.data_library_ui import build_data_library_layout
    from services.data_catalog.storage import default_data_catalog_paths
    from services.data_catalog.data_library_queries import (
        ensure_catalog,
        get_artifact_preview,
        load_catalog_view,
    )
    from services.data_catalog.scanner import scan_data_folder

    layout = build_data_library_layout()
    ids = _collect_ids(layout)
    expected = {
        "data-library-root",
        "data-library-refresh-btn",
        "data-library-scan-btn",
        "data-library-scan-cancel-btn",
        "data-library-scan-progress",
        "data-library-scan-job-store",
        "data-library-scan-poll",
        "data-library-artifact-type-filter",
        "data-library-extension-filter",
        "data-library-search-input",
        "data-library-artifact-select",
        "data-library-preview",
    }
    missing = expected.difference(ids)
    if missing:
        print(f"Data Library layout missing IDs: {sorted(missing)}")
        return 4

    # Query the REAL catalog read-only, but ONLY if it already exists.
    #
    # load_catalog_view never writes ROWS, which is what bd ReEquity-5ut.5 fixed.
    # (It was refresh_or_scan_catalog(do_scan=False); the scanning half of that
    # function is gone -- see bd ReEquity-5ut.7.)
    # It used to open the store as a WRITER all the same: that created an absent
    # file with its schema (bd ReEquity-34h), and on a catalog holding only the
    # Research Loop's quant tables it added the catalog tables and switched the
    # file to WAL while this script printed "read but NOT written"
    # (bd ReEquity-ixx). The query layer now opens a read-only store
    # (data_library_queries.read_catalog), so the guard below is belt and braces
    # and keeps the message honest about which case ran.
    #
    # The test asks "is there a catalog?", not "is there a file?", and those
    # differ: a zero-byte data_catalog.sqlite is not a catalog, but it does
    # satisfy exists(), so the guard below would open it and the DDL would run
    # after all. Zero-byte files are not hypothetical here - any read path that
    # reaches sqlite3.connect() on that path plants one, and the Quant
    # Dashboard's load_quant_dashboard() does exactly that (bd ReEquity-bx7).
    real_db = default_data_catalog_paths(live_root)["db_path"]
    real_catalog_read = real_db.exists() and real_db.stat().st_size > 0
    if real_catalog_read:
        result = load_catalog_view(live_root=live_root, limit=25)
        if "counts" not in result or "artifacts" not in result:
            print(f"Bad refresh result: {result}")
            return 5
    else:
        print(f"No catalog at {real_db}; not creating one.")
        result = {"counts": {}, "artifacts": []}

    artifacts = result.get("artifacts", [])
    scanned_root = live_root
    real_catalog_note = (
        "The real catalog was read but NOT written."
        if real_catalog_read
        else "The real catalog does not exist and was NOT created."
    )

    if not artifacts:
        print("Real catalog is empty or absent; exercising the query layer on a synthetic tree.")
        with tempfile.TemporaryDirectory(
            prefix="data_library_self_test_", ignore_cleanup_errors=True
        ) as tmp:
            fake_live = Path(tmp) / "Live"
            fake_live.mkdir(parents=True, exist_ok=True)
            # find_live_root() (data_library_queries.py:12) only accepts a
            # directory named "Live" that CONTAINS app.py. Without this marker
            # both the scan and load_catalog_view raise RuntimeError, so the
            # synthetic tree needs it to be a valid root at all.
            (fake_live / "app.py").write_text(
                "# synthetic Live root marker for the data library self-test\n",
                encoding="utf-8",
            )
            exports = fake_live / "data" / "exports"
            exports.mkdir(parents=True, exist_ok=True)
            (exports / "packet.json").write_text(
                json.dumps({"symbols": ["AMD", "NVDA"], "note": "synthetic self-test fixture"}),
                encoding="utf-8",
            )
            (exports / "backtest.csv").write_text(
                "symbol,return\nAMD,0.12\nNVDA,0.18\n", encoding="utf-8"
            )
            reports = fake_live / "data" / "reports"
            reports.mkdir(parents=True, exist_ok=True)
            (reports / "note.md").write_text(
                "# Research Note\n\n## Findings\nAMD NVDA synthetic fixture text for preview.\n",
                encoding="utf-8",
            )

            # Scanned directly rather than through a job: this is a CLI
            # self-test, so there is no callback thread to keep free and
            # nothing to poll a snapshot. What bd ReEquity-5ut.7 moved onto a
            # background job is the Data Library's Rescan button, not every
            # caller of scan_data_folder.
            scan_data_folder(fake_live, store=ensure_catalog(fake_live))
            result = load_catalog_view(live_root=fake_live, limit=25)
            artifacts = result.get("artifacts", [])
            scanned_root = fake_live

            if not artifacts:
                print("Synthetic catalog has no artifacts after scan.")
                return 6

            preview = get_artifact_preview(
                live_root=fake_live, artifact_id=artifacts[0]["artifact_id"]
            )
            if not isinstance(preview, str) or len(preview) < 20:
                print("Artifact preview failed.")
                return 7

            print("v23.4 Data Library UI self-test: PASS (synthetic catalog)")
            print(f"artifact_count_visible: {len(artifacts)}")
            print(f"catalog_counts: {result.get('counts')}")
            print(f"first_artifact: {artifacts[0].get('file_name')}")
            print(real_catalog_note)
            print("No files were moved or deleted.")
            return 0

    preview = get_artifact_preview(live_root=scanned_root, artifact_id=artifacts[0]["artifact_id"])
    if not isinstance(preview, str) or len(preview) < 20:
        print("Artifact preview failed.")
        return 7

    print("v23.4 Data Library UI self-test: PASS")
    print(f"artifact_count_visible: {len(artifacts)}")
    print(f"catalog_counts: {result.get('counts')}")
    print(f"first_artifact: {artifacts[0].get('file_name')}")
    print(real_catalog_note)
    print("No files were moved or deleted.")
    print("Research/simulation only. No broker calls or trade execution were made.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
