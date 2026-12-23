from __future__ import annotations

import argparse
import csv
from pathlib import Path
from urllib.error import HTTPError, URLError

from services.research.series import fetch_fred_observation_rows


DEFAULT_SERIES_IDS = (
    "CPIAUCSL,CPILFESL,PCEPI,PCEPILFE,DGS2,DGS10,FEDFUNDS,T10Y2Y,"
    "VIXCLS,SP500,NASDAQCOM,PAYEMS,UNRATE,UMCSENT,IPMAN,INDPRO,"
    "DGORDER,AMTMNO,DCOILWTICO"
)


def download_fred_graph_csv(series_id: str) -> list[dict[str, object]]:
    """Ascending ``{"date", "value"}`` rows for one FRED series.

    A delegation. The fetch, the CSV parsing and the column-name fallbacks now
    live in ``services.research.series.fred_series``, which is the single FRED
    fetch path (bd ReEquity-liz.11). This module keeps its CLI and its
    ``date,value`` on-disk output, which ``research_autolab`` reads back.

    Kept as a named function rather than inlined at both call sites because
    ``ui_callbacks`` imports it; the name is the module's published surface.
    """
    return fetch_fred_observation_rows(series_id, timeout_seconds=30.0)


def write_csv(path: Path, rows: list[dict[str, object]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=["date", "value"])
        writer.writeheader()
        writer.writerows(rows)


def main() -> int:
    parser = argparse.ArgumentParser(description="Download FRED macro series CSVs for Research Autolab.")
    parser.add_argument("--series-ids", default=DEFAULT_SERIES_IDS)
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=Path("Live") / "data" / "autolab_macro",
        help="Output folder for SERIES_ID.csv files.",
    )
    args = parser.parse_args()

    out_dir = args.out_dir.resolve()
    series_ids = [s.strip().upper() for s in args.series_ids.split(",") if s.strip()]

    ok: list[str] = []
    failed: dict[str, str] = {}

    for series_id in series_ids:
        try:
            rows = download_fred_graph_csv(series_id)
            path = out_dir / f"{series_id}.csv"
            write_csv(path, rows)
            ok.append(series_id)
            print(f"{series_id}: wrote {len(rows)} rows -> {path}")
        except (HTTPError, URLError, TimeoutError, RuntimeError, ValueError) as exc:
            failed[series_id] = str(exc)
            print(f"{series_id}: failed: {exc}")

    print()
    print(f"Output directory: {out_dir}")
    print(f"Downloaded: {len(ok)}")
    if failed:
        print(f"Failed: {len(failed)}")
        for series_id, err in failed.items():
            print(f"- {series_id}: {err}")

    if not ok:
        raise SystemExit(2)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
