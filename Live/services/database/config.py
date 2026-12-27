from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
from typing import Any


#: The only supported database backend. ReEquity is local-first and stores
#: research data in SQLite (owner decision 2026-12-26, bd ReEquity-vn8). The
#: name survives only as the value accepted by the ``backend`` arguments that
#: CLIs, the Research Loop and the Quant Dashboard still expose.
SQLITE = "sqlite"


@dataclass(frozen=True)
class DatabaseConfig:
    sqlite_path: str | None = None


def _repo_root_path(repo_root: str | Path | None) -> Path | None:
    if repo_root is None:
        return None
    return Path(repo_root).resolve()


def require_sqlite(backend: str | None) -> str:
    """Return ``"sqlite"`` for an empty or sqlite backend name; raise otherwise.

    Callers that still accept a ``backend`` argument route it through here so a
    stale request for another backend fails loudly instead of silently writing
    somewhere else.
    """
    name = str(backend or SQLITE).strip().lower()
    if name != SQLITE:
        raise ValueError(f"Unsupported database backend: {backend!r}. ReEquity runs on SQLite only.")
    return SQLITE


def load_database_config(
    repo_root: str | Path | None = None,
    backend: str | None = None,
) -> DatabaseConfig:
    """Build a DatabaseConfig: the SQLite file location.

    ``ALGOTRADER_SQLITE_DB_PATH`` wins; otherwise the catalog database under
    ``<repo_root>/Live/data/catalog/``.
    """
    require_sqlite(backend)
    root = _repo_root_path(repo_root)
    sqlite_path = os.environ.get("ALGOTRADER_SQLITE_DB_PATH")
    if not sqlite_path and root is not None:
        sqlite_path = str(root / "Live" / "data" / "catalog" / "data_catalog.sqlite")
    return DatabaseConfig(sqlite_path=sqlite_path)


def masked_database_config(config: DatabaseConfig) -> dict[str, Any]:
    return {"backend": SQLITE, "sqlite_path": config.sqlite_path}
