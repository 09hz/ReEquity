"""AGENTS.md rule 2 and 3: names never encode a patch number.

A name like ``_v24_8_3_build_panel`` or a file like ``self_test_v24_9_5.py``
guarantees the next patch adds a parallel function instead of editing the old
one; this repo once carried 403 such identifiers across 21 prefix generations
(bd ReEquity-drp). This test scans every tracked Python file so they cannot
come back. ``docs/patches/`` is the historical log (rule 7) and is not code.
"""

from __future__ import annotations

import ast
import re
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]

# _v24_8_3_x, v22_1_x, _V23_x ... a leading v + digits (+ _digits) + underscore + word.
VERSION_PREFIX = re.compile(r"^_*[vV]\d+(?:_\d+)*_[A-Za-z]")
# ..._v22_1.py, v22_0_launcher.py, self_test_v24_9_5.py
VERSION_IN_FILENAME = re.compile(r"(?:^|_)[vV]\d+(?:_\d+)+(?:_|$)")


def _tracked_python_files() -> list[Path]:
    out = subprocess.run(
        ["git", "ls-files", "*.py"], cwd=REPO, capture_output=True, text=True, check=True
    ).stdout.split()
    return [REPO / p for p in out if not p.startswith("docs/patches/")]


def _defined_names(tree: ast.AST) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            names.add(node.id)
        elif isinstance(node, ast.arg):
            names.add(node.arg)
        elif isinstance(node, ast.alias):
            names.add((node.asname or node.name).split(".")[0])
        elif isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Store):
            names.add(node.attr)
    return names


def test_no_identifier_encodes_a_version():
    offenders = []
    for path in _tracked_python_files():
        if not path.exists():
            continue
        tree = ast.parse(path.read_text(encoding="utf-8-sig"), filename=str(path))
        for name in sorted(_defined_names(tree)):
            if VERSION_PREFIX.match(name):
                offenders.append(f"{path.relative_to(REPO)}: {name}")
    assert not offenders, "version-prefixed identifiers (AGENTS.md rule 2):\n" + "\n".join(
        offenders
    )


def test_no_python_file_name_encodes_a_version():
    offenders = [
        str(p.relative_to(REPO))
        for p in _tracked_python_files()
        if VERSION_IN_FILENAME.search(p.stem)
    ]
    assert not offenders, "version-stamped file names (AGENTS.md rules 2-3):\n" + "\n".join(
        offenders
    )


def test_the_detectors_recognise_the_historical_shapes():
    """Guard the guard: the regexes must match the names this repo really had."""
    for name in ("_v24_8_3_build_native_tab", "_v23_4_attach_to_tabs", "v22_1_helper"):
        assert VERSION_PREFIX.match(name), name
    for name in ("build_panel", "_value", "v_cache", "level_2_quote"):
        assert not VERSION_PREFIX.match(name), name
    for stem in (
        "self_test_v24_9_5",
        "diagnose_auto_lab_ui_overlap_v22_1",
        "v22_0_auto_lab_ui_launcher",
    ):
        assert VERSION_IN_FILENAME.search(stem), stem
    for stem in ("test_smoke_boot", "oauth2_client", "level_v2"):
        assert not VERSION_IN_FILENAME.search(stem), stem
