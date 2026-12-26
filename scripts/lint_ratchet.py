#!/usr/bin/env python3
"""Lint / format / type-check ratchet: existing violations pass, new ones fail.

bd ReEquity-37j.6. The repo adopted ruff and mypy late, with ~700 findings
already on disk (137 ruff, 324 unformatted files, 243 mypy). Fixing them all
first would be a codebase-wide reformat (and a review nobody can do); gating
on a clean run would mean a gate that never passes. So the gate is a ratchet
instead:

* ``scripts/lint_baseline.json`` records, per file and per rule, how many
  violations exist today -- for ``ruff check``, ``ruff format --check`` and
  ``mypy``.
* This script re-runs the three tools and FAILS if any (file, rule) count is
  higher than its baseline. A file or rule absent from the baseline has a
  baseline of zero, so new files must be clean and formatted.
* Counts, not line numbers, are compared, so editing a file around an old
  violation does not trip the gate.
* ``--update`` rewrites the baseline after you fix things. It refuses to run
  while there is any regression, so the baseline can only ever go DOWN.

All tool configuration (rule selection, mypy leniency) lives in pyproject.toml;
this script only counts. It is wired as the pre-commit hook in
.pre-commit-config.yaml and is deliberately NOT part of pytest.

Usage:
    python scripts/lint_ratchet.py            # check (exit 1 on regression)
    python scripts/lint_ratchet.py --update   # lower the baseline after fixes

ruff and mypy must be importable by the running interpreter (pip install -r
requirements-dev.txt, or ``uv run --no-project --with ruff==0.17.8 --with
mypy==2.5.0 python scripts/lint_ratchet.py``), or run it via pre-commit, which
installs them itself.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
BASELINE_PATH = REPO_ROOT / "scripts" / "lint_baseline.json"

# tool -> {relative posix path -> {rule code -> count}}
Counts = dict[str, dict[str, dict[str, int]]]

TOOLS = ("ruff", "ruff-format", "mypy")

_MYPY_LINE = re.compile(
    r"^(?P<path>[^:\n]+?):\d+(?::\d+)?: error: .*?(?:\s+\[(?P<code>[a-z0-9-]+)\])?$"
)


def _relative(path: str) -> str:
    p = Path(path)
    if p.is_absolute():
        try:
            p = p.relative_to(REPO_ROOT)
        except ValueError:
            pass
    return p.as_posix()


def _bump(counts: dict[str, dict[str, int]], path: str, code: str) -> None:
    per_file = counts.setdefault(_relative(path), {})
    per_file[code] = per_file.get(code, 0) + 1


def parse_ruff_json(text: str) -> dict[str, dict[str, int]]:
    """Count ``ruff check``/``ruff format --check`` JSON findings per file and code."""
    counts: dict[str, dict[str, int]] = {}
    for item in json.loads(text or "[]"):
        _bump(counts, item["filename"], item.get("code") or "syntax-error")
    return counts


def parse_ruff_format_json(text: str) -> dict[str, dict[str, int]]:
    """A file is either formatted or not; collapse per-hunk findings to one."""
    counts = parse_ruff_json(text)
    return {path: {"unformatted": 1} for path in counts}


def parse_mypy_output(text: str) -> dict[str, dict[str, int]]:
    """Count mypy ``error:`` lines per file and error code (notes are ignored)."""
    counts: dict[str, dict[str, int]] = {}
    for line in text.splitlines():
        m = _MYPY_LINE.match(line.strip())
        if m:
            _bump(counts, m.group("path"), m.group("code") or "uncoded")
    return counts


def _run(args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", *args],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )


def _require_ok(
    proc: subprocess.CompletedProcess[str], tool: str, ok_codes: tuple[int, ...]
) -> None:
    if proc.returncode not in ok_codes:
        sys.stderr.write(
            f"{tool} failed to run (exit {proc.returncode}):\n{proc.stderr}{proc.stdout}\n"
        )
        raise SystemExit(2)


def missing_tools() -> list[str]:
    """The pinned tools the running interpreter cannot import."""
    return [name for name in ("ruff", "mypy") if importlib.util.find_spec(name) is None]


def collect() -> Counts:
    """Run the three tools over the whole repo and count their findings."""
    missing = missing_tools()
    if missing:
        sys.stderr.write(
            f"{', '.join(missing)} not importable by {sys.executable}.\n"
            "Run through an interpreter that has the pinned dev tools, e.g.:\n"
            "  uv run --no-project --python 3.13 --with ruff==0.17.8 --with mypy==2.5.0 "
            "python scripts/lint_ratchet.py\n"
            "or `pre-commit run lint-ratchet --all-files`, which installs them itself.\n"
        )
        raise SystemExit(2)
    ruff = _run(["ruff", "check", "--output-format", "json", "--exit-zero", "."])
    _require_ok(ruff, "ruff check", (0,))
    fmt = _run(["ruff", "format", "--check", "--output-format", "json", "."])
    _require_ok(fmt, "ruff format", (0, 1))
    mypy = _run(["mypy", "--no-error-summary", "--no-pretty", "--show-error-codes"])
    _require_ok(mypy, "mypy", (0, 1))
    return {
        "ruff": parse_ruff_json(ruff.stdout),
        "ruff-format": parse_ruff_format_json(fmt.stdout),
        "mypy": parse_mypy_output(mypy.stdout),
    }


def regressions(baseline: Counts, current: Counts) -> list[str]:
    """Every (tool, file, rule) whose count rose above its baseline."""
    found: list[str] = []
    for tool in TOOLS:
        base_tool = baseline.get(tool, {})
        for path, codes in sorted(current.get(tool, {}).items()):
            base_codes = base_tool.get(path, {})
            for code, n in sorted(codes.items()):
                allowed = base_codes.get(code, 0)
                if n > allowed:
                    found.append(f"{tool}: {path}: {code}: {n} (baseline {allowed})")
    return found


def improvements(baseline: Counts, current: Counts) -> int:
    """How many baseline violations have disappeared."""
    gone = 0
    for tool in TOOLS:
        cur_tool = current.get(tool, {})
        for path, codes in baseline.get(tool, {}).items():
            for code, n in codes.items():
                gone += max(0, n - cur_tool.get(path, {}).get(code, 0))
    return gone


def totals(counts: Counts) -> dict[str, int]:
    return {tool: sum(sum(c.values()) for c in counts.get(tool, {}).values()) for tool in TOOLS}


def load_baseline(path: Path | None = None) -> Counts:
    path = path or BASELINE_PATH
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    return {tool: data.get(tool, {}) for tool in TOOLS}


def write_baseline(counts: Counts, path: Path | None = None) -> None:
    path = path or BASELINE_PATH
    ordered = {
        tool: {p: dict(sorted(c.items())) for p, c in sorted(counts.get(tool, {}).items()) if c}
        for tool in TOOLS
    }
    payload = {"_totals": totals(counts), **ordered}
    path.write_text(json.dumps(payload, indent=1, sort_keys=False) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument(
        "--update", action="store_true", help="lower the baseline to the current counts"
    )
    parser.add_argument(
        "--init",
        action="store_true",
        help="write the baseline from scratch, accepting every current violation (first adoption only)",
    )
    args = parser.parse_args(argv)

    if args.init and BASELINE_PATH.exists():
        print(
            f"{BASELINE_PATH.name} already exists; --init is for first adoption only. Use --update."
        )
        return 2

    current = collect()
    if args.init:
        write_baseline(current)
        print(f"baseline initialised: {totals(current)}")
        return 0

    baseline = load_baseline()
    bad = regressions(baseline, current)
    if bad:
        print("New lint/format/type violations (the ratchet only goes down):")
        for line in bad:
            print(f"  {line}")
        print("Fix them, or run `ruff format <file>` for format findings.")
        return 1

    gone = improvements(baseline, current)
    if args.update:
        write_baseline(current)
        print(f"baseline lowered by {gone}: {totals(current)}")
    elif gone:
        print(
            f"ratchet OK; {gone} baseline violation(s) fixed -- run with --update to lock that in."
        )
    else:
        print(f"ratchet OK: {totals(current)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
