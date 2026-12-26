"""The lint ratchet passes existing violations and fails only on new ones.

bd ReEquity-37j.6. scripts/lint_ratchet.py gates ruff, ruff-format and mypy by
comparing per-file, per-rule counts against scripts/lint_baseline.json. These
tests exercise the comparison and parsing logic with canned tool output, so
they need neither ruff nor mypy installed and pytest is not gated on either.
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "lint_ratchet.py"


@pytest.fixture(scope="module")
def ratchet():
    spec = importlib.util.spec_from_file_location("lint_ratchet", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


BASELINE = {
    "ruff": {"Live/a.py": {"F401": 2}},
    "ruff-format": {"Live/a.py": {"unformatted": 1}},
    "mypy": {"Live/a.py": {"arg-type": 1}},
}


def _copy(counts):
    return json.loads(json.dumps(counts))


def test_unchanged_violations_pass(ratchet):
    assert ratchet.regressions(BASELINE, _copy(BASELINE)) == []


def test_a_higher_count_for_a_baselined_rule_fails(ratchet):
    current = _copy(BASELINE)
    current["ruff"]["Live/a.py"]["F401"] = 3
    assert ratchet.regressions(BASELINE, current) == ["ruff: Live/a.py: F401: 3 (baseline 2)"]


def test_a_new_rule_in_a_baselined_file_fails(ratchet):
    current = _copy(BASELINE)
    current["mypy"]["Live/a.py"]["assignment"] = 1
    assert ratchet.regressions(BASELINE, current) == ["mypy: Live/a.py: assignment: 1 (baseline 0)"]


def test_a_new_file_must_be_clean_and_formatted(ratchet):
    current = _copy(BASELINE)
    current["ruff-format"]["Live/new.py"] = {"unformatted": 1}
    assert ratchet.regressions(BASELINE, current) == [
        "ruff-format: Live/new.py: unformatted: 1 (baseline 0)"
    ]


def test_fixing_violations_passes_and_is_counted(ratchet):
    current = _copy(BASELINE)
    current["ruff"]["Live/a.py"]["F401"] = 1
    del current["ruff-format"]["Live/a.py"]
    assert ratchet.regressions(BASELINE, current) == []
    assert ratchet.improvements(BASELINE, current) == 2


def test_mypy_errors_are_counted_per_file_and_code_and_notes_ignored(ratchet):
    output = "\n".join(
        [
            "Live/a.py:3: error: Incompatible types in assignment  [assignment]",
            'Live/a.py:9: error: Argument 1 has incompatible type "str"; expected "int"  [arg-type]',
            "Live/a.py:12: error: Incompatible types  [assignment]",
            "Live/b.py:1: note: By default the bodies of untyped functions are not checked  [annotation-unchecked]",
        ]
    )
    assert ratchet.parse_mypy_output(output) == {"Live/a.py": {"assignment": 2, "arg-type": 1}}


def test_ruff_findings_are_counted_relative_to_the_repo(ratchet):
    root = ratchet.REPO_ROOT
    payload = json.dumps(
        [
            {"filename": str(root / "Live" / "a.py"), "code": "F401"},
            {"filename": str(root / "Live" / "a.py"), "code": "F401"},
            {"filename": str(root / "Live" / "a.py"), "code": "E741"},
        ]
    )
    assert ratchet.parse_ruff_json(payload) == {"Live/a.py": {"F401": 2, "E741": 1}}


def test_an_unformatted_file_counts_once_however_many_hunks(ratchet):
    path = str(ratchet.REPO_ROOT / "Live" / "a.py")
    payload = json.dumps([{"filename": path, "code": "unformatted"}] * 4)
    assert ratchet.parse_ruff_format_json(payload) == {"Live/a.py": {"unformatted": 1}}


def test_update_refuses_to_raise_the_baseline(ratchet, tmp_path, monkeypatch):
    baseline_file = tmp_path / "lint_baseline.json"
    ratchet.write_baseline(BASELINE, baseline_file)
    monkeypatch.setattr(ratchet, "BASELINE_PATH", baseline_file)
    worse = _copy(BASELINE)
    worse["ruff"]["Live/a.py"]["F401"] = 5
    monkeypatch.setattr(ratchet, "collect", lambda: worse)

    assert ratchet.main(["--update"]) == 1
    assert ratchet.load_baseline(baseline_file) == BASELINE


def test_update_lowers_the_baseline_after_a_fix(ratchet, tmp_path, monkeypatch):
    baseline_file = tmp_path / "lint_baseline.json"
    ratchet.write_baseline(BASELINE, baseline_file)
    monkeypatch.setattr(ratchet, "BASELINE_PATH", baseline_file)
    better = _copy(BASELINE)
    better["ruff"]["Live/a.py"]["F401"] = 1
    monkeypatch.setattr(ratchet, "collect", lambda: better)

    assert ratchet.main(["--update"]) == 0
    assert ratchet.load_baseline(baseline_file)["ruff"] == {"Live/a.py": {"F401": 1}}


def test_init_cannot_overwrite_an_existing_baseline(ratchet, tmp_path, monkeypatch):
    baseline_file = tmp_path / "lint_baseline.json"
    ratchet.write_baseline(BASELINE, baseline_file)
    monkeypatch.setattr(ratchet, "BASELINE_PATH", baseline_file)
    monkeypatch.setattr(ratchet, "collect", lambda: pytest.fail("must not collect"))

    assert ratchet.main(["--init"]) == 2
    assert ratchet.load_baseline(baseline_file) == BASELINE


def test_check_refuses_to_run_without_the_tools(ratchet, monkeypatch):
    # A missing tool must stop the gate (exit 2), never read as "zero findings".
    monkeypatch.setattr(ratchet, "missing_tools", lambda: ["ruff"])
    with pytest.raises(SystemExit) as excinfo:
        ratchet.collect()
    assert excinfo.value.code == 2


# --- Parser compatibility with the REAL tools ---------------------------------
# The canned output above pins the parsing logic; these pin it to what the
# pinned tool versions actually print. They run each tool on a throwaway file
# in tmp_path (never on the repo, so pytest is not gated on the repo's lint
# state) and skip cleanly when the tool is not installed in this interpreter.


def _tool(name: str) -> None:
    if importlib.util.find_spec(name) is None:
        pytest.skip(f"{name} not installed in this interpreter (see requirements-dev.txt)")


def _run_tool(args, cwd):
    return subprocess.run(
        [sys.executable, "-m", *args], cwd=cwd, capture_output=True, text=True, check=False
    )


def test_real_ruff_check_output_is_counted(ratchet, tmp_path):
    _tool("ruff")
    (tmp_path / "probe.py").write_text("import os\nimport sys\n", encoding="utf-8")
    proc = _run_tool(
        [
            "ruff",
            "check",
            "--isolated",
            "--select",
            "F401",
            "--output-format",
            "json",
            "--exit-zero",
            "probe.py",
        ],
        tmp_path,
    )
    counts = ratchet.parse_ruff_json(proc.stdout)
    assert list(counts.values()) == [{"F401": 2}]


def test_real_ruff_format_output_is_counted(ratchet, tmp_path):
    _tool("ruff")
    (tmp_path / "probe.py").write_text("x=1\ny =  [1,2]\n", encoding="utf-8")
    proc = _run_tool(
        ["ruff", "format", "--isolated", "--check", "--output-format", "json", "probe.py"],
        tmp_path,
    )
    counts = ratchet.parse_ruff_format_json(proc.stdout)
    assert list(counts.values()) == [{"unformatted": 1}]


def test_real_mypy_output_is_counted(ratchet, tmp_path):
    _tool("mypy")
    (tmp_path / "probe.py").write_text('x: int = "a"\ny: str = 1\n', encoding="utf-8")
    proc = _run_tool(
        [
            "mypy",
            "--no-site-packages",
            "--no-error-summary",
            "--no-pretty",
            "--show-error-codes",
            "--no-incremental",
            "--config-file",
            "/dev/null",
            "probe.py",
        ],
        tmp_path,
    )
    assert ratchet.parse_mypy_output(proc.stdout) == {"probe.py": {"assignment": 2}}


def test_committed_baseline_covers_every_tool(ratchet):
    data = json.loads(ratchet.BASELINE_PATH.read_text(encoding="utf-8"))
    for tool in ratchet.TOOLS:
        assert tool in data
        assert data["_totals"][tool] == sum(sum(c.values()) for c in data[tool].values())
