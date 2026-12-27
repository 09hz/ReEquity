# Managed Output Router

The Managed Output Router scans existing `Live/data` outputs and routes them through the Central Artifact Writer.

It is a bridge for files produced before every module is fully patched to call `save_json`, `save_csv`, or `save_markdown` directly.

## Dry run

```powershell
cd "<repo-root>\Live"

$PY = "<venv>\Scripts\python.exe"

& $PY -m services.artifacts.route_existing_outputs `
  --repo-root "<repo-root>" `
  --dry-run `
  --limit 50
```

## Route without database ingestion

```powershell
& $PY -m services.artifacts.route_existing_outputs `
  --repo-root "<repo-root>" `
  --no-ingest
```

## Route and ingest into the SQLite research database

Ingestion is on by default (`ALGOTRADER_ARTIFACT_DB_INGEST=0` opts out):

```powershell
& $PY -m services.artifacts.route_existing_outputs `
  --repo-root "<repo-root>"
```

## Route only recent files

```powershell
& $PY -m services.artifacts.route_existing_outputs `
  --repo-root "<repo-root>" `
  --since-minutes 120
```

## What it skips

- `Live/data/managed_artifacts`
- SQLite catalog databases
- raw SQLite/database files
- image/binary/archive files
- files above the configured max size

## Safety

The router does not move, delete, or rewrite existing files. It registers and optionally ingests them.
Research/simulation only.
