from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
from typing import Any


#: The only database backend. ReEquity is local-first and stores research data
#: in SQLite (owner decision 2026-12-26, bd ReEquity-vn8). There is no backend
#: selector any more (bd ReEquity-r8i); the name survives as RECORDED data --
#: ``db_ingestion_runs.backend``, ``db_ingested_artifacts.ingested_backend`` --
#: and in status output that reports where data lives.
SQLITE = "sqlite"


@dataclass(frozen=True)
class DatabaseConfig:
    sqlite_path: str | None = None


def _repo_root_path(repo_root: str | Path | None) -> Path | None:
    if repo_root is None:
        return None
    return Path(repo_root).resolve()


def load_database_config(repo_root: str | Path | None = None) -> DatabaseConfig:
    """Build a DatabaseConfig: the SQLite file location.

    ``ALGOTRADER_SQLITE_DB_PATH`` wins; otherwise the catalog database under
    ``<repo_root>/Live/data/catalog/``.
    """
    root = _repo_root_path(repo_root)
    sqlite_path = os.environ.get("ALGOTRADER_SQLITE_DB_PATH")
    if not sqlite_path and root is not None:
        sqlite_path = str(root / "Live" / "data" / "catalog" / "data_catalog.sqlite")
    return DatabaseConfig(sqlite_path=sqlite_path)


def masked_database_config(config: DatabaseConfig) -> dict[str, Any]:
    return {"backend": SQLITE, "sqlite_path": config.sqlite_path}
