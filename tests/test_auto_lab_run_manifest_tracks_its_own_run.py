"""A walk-forward run manifest describes the run it was written for.

The manifest is written when a run is queued, with the exact ``run_dir`` and
command, and refreshed when the run completes. The refresh must pick up the
strategy report the run produced and keep pointing at the Universe packet the
run was given, not whichever Universe run happens to be the latest.

Everything is written under ``tmp_path``; ``live_root`` is a synthetic tree.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from services.ai.auto_lab_orchestrator.script_viewer import (
    refresh_run_manifest,
    write_latest_manifest,
)


@pytest.fixture
def live_root(tmp_path):
    return tmp_path / "Live"


@pytest.fixture
def universe_packet_dir(live_root):
    packet_dir = live_root / "data" / "auto_lab_universe_runs" / "associated_universe"
    packet_dir.mkdir(parents=True)
    (packet_dir / "universe_results.json").write_text("{}", encoding="utf-8")
    (packet_dir / "top_universe_strategy_algorithm.md").write_text(
        "# Associated Universe strategy\n", encoding="utf-8"
    )
    return packet_dir


@pytest.fixture
def newer_unrelated_universe_dir(live_root, universe_packet_dir):
    """A Universe run that is the latest on disk but not the one this run used."""
    other = live_root / "data" / "auto_lab_universe_runs" / "unrelated_universe"
    other.mkdir(parents=True)
    (other / "universe_results.json").write_text("{}", encoding="utf-8")
    (other / "top_universe_strategy_algorithm.md").write_text("# Other\n", encoding="utf-8")
    return other


def _write(live_root, run_dir, candidate_packet):
    return write_latest_manifest(
        live_root,
        "walk_forward",
        {
            "symbols": "AMD",
            "train_start": "2020-01-01",
            "train_end": "2023-12-31",
            "candidate_packet": str(candidate_packet),
        },
        {"initial_cash": 12000, "target_cash": 24000},
        command=[sys.executable, "walk_forward_runner.py", "--run-id", "manifest_contract"],
        run_dir=run_dir,
    )


def _load(paths):
    return json.loads(Path(paths["manifest_path"]).read_text(encoding="utf-8"))


def test_the_queued_manifest_records_its_exact_run_dir_run_id_and_packet(
    live_root, universe_packet_dir, newer_unrelated_universe_dir
):
    run_dir = live_root / "data" / "auto_lab_walk_forward_runs" / "manifest_contract"
    payload = _load(_write(live_root, run_dir, universe_packet_dir / "universe_results.json"))

    assert Path(payload["run_dir"]).resolve() == run_dir.resolve()
    run_id_index = payload["command"].index("--run-id")
    assert payload["command"][run_id_index + 1] == "manifest_contract"
    latest_universe = payload["script_paths"]["latest_universe_dir"]
    assert Path(latest_universe).resolve() == universe_packet_dir.resolve()


def test_refreshing_after_completion_finds_the_report_and_keeps_the_packet_universe(
    live_root, universe_packet_dir, newer_unrelated_universe_dir
):
    run_dir = live_root / "data" / "auto_lab_walk_forward_runs" / "manifest_contract"
    _write(live_root, run_dir, universe_packet_dir / "universe_results.json")
    (run_dir / "top_walk_forward_strategy_algorithm.md").write_text(
        "# Completed strategy\n", encoding="utf-8"
    )

    payload = _load(refresh_run_manifest(live_root, run_dir))

    script_paths = payload["script_paths"]
    assert script_paths["walk_forward_script_report"].endswith(
        "top_walk_forward_strategy_algorithm.md"
    )
    assert Path(script_paths["latest_universe_dir"]).resolve() == universe_packet_dir.resolve()
