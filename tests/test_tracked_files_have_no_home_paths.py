"""Regression guard: no tracked text file may hard-code a user's home directory.

bd ReEquity-37j.20. This repository is public, and tracked docs had accumulated
absolute paths into individual machines: a Linux home directory pointing at an
out-of-repo note vault and at pruned scratch files, and ~190 Windows profile
paths in PowerShell recipes. None of them resolve for any other reader, and the
scratch ones no longer resolved even for their author. A home path in a tracked
file is therefore always a broken reference, whatever else it is.

The scan covers every file ``git ls-files`` reports, so new files are covered
without anyone remembering to add them. Binary files are skipped. Nothing is
allow-listed: write ``<repo-root>``, ``<venv>`` or a relative path instead.
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]

# A home directory is "/home/<name>/" or "/Users/<name>/" at the start of a
# path (not mid-URL, so "https://example.com/home/news/" is not a hit), or a
# Windows profile "<drive>:\\Users\\" with any run of back- or forward slashes, which
# also catches the doubled and quadrupled escapes found in JSON and in Python
# string literals.
HOME_PATH = re.compile(
    r"(?<![\w.:/~-])/(?:home|Users)/[A-Za-z0-9_.-]+/"
    r"|\b[A-Za-z]:(?:\\+|/)Users(?:\\+|/)",
    re.IGNORECASE,
)


def find_home_paths(text: str) -> list[str]:
    return [m.group(0) for m in HOME_PATH.finditer(text)]


def _tracked_files() -> list[Path]:
    if shutil.which("git") is None or not (REPO_ROOT / ".git").exists():
        pytest.skip("not a git checkout; there is no tracked-file set to scan")
    out = subprocess.run(
        ["git", "ls-files", "-z"],
        cwd=REPO_ROOT,
        check=True,
        capture_output=True,
    ).stdout
    return [REPO_ROOT / p.decode("utf-8") for p in out.split(b"\0") if p]


def _is_binary(data: bytes) -> bool:
    return b"\0" in data[:8192]


# The positive examples are assembled from pieces so this file does not itself
# contain the thing it forbids.
_H = "/" + "home"
_U = "/" + "Users"
_W = "C:" + "\\" + "Users"


@pytest.mark.parametrize(
    "text",
    [
        f"see {_H}/alice/notes/x.md",
        f"`{_U}/bob/Documents/repo`",
        f'cd "{_W}\\carol\\Documents\\GitHub\\repo"',
        '"package": "' + _W.replace("\\", "\\\\") + '\\\\dave\\\\repo"',
        "c:/" + "users/erin/repo",
    ],
)
def test_home_paths_are_recognised(text):
    assert find_home_paths(text), text


@pytest.mark.parametrize(
    "text",
    [
        "https://example.com/home/news/today",
        "cd <repo-root>/Live",
        '$PY = "<venv>\\Scripts\\python.exe"',
        "Live/data/catalog/data_catalog.sqlite",
        "~/.config/reequity/settings.toml",
        "/home/<user>/ is the placeholder form",
    ],
)
def test_ordinary_paths_are_not_flagged(text):
    assert find_home_paths(text) == []


@pytest.mark.slow
def test_no_tracked_text_file_contains_a_home_path():
    hits: list[str] = []
    scanned: set[str] = set()
    for path in _tracked_files():
        try:
            data = path.read_bytes()
        except (FileNotFoundError, IsADirectoryError):
            continue  # deleted in the working tree, or a submodule entry
        if _is_binary(data):
            continue
        text = data.decode("utf-8", errors="replace")
        scanned.add(path.relative_to(REPO_ROOT).as_posix())
        for lineno, line in enumerate(text.splitlines(), start=1):
            for match in find_home_paths(line):
                rel = path.relative_to(REPO_ROOT).as_posix()
                hits.append(f"{rel}:{lineno}: {match}")
    # A scan that silently reads nothing would pass; prove it read real docs.
    assert {"README.md", "CLAUDE.md", "AGENTS.md"} <= scanned, sorted(scanned)[:20]
    assert not hits, (
        f"{len(hits)} absolute home path(s) in tracked files; replace them with "
        "<repo-root>, <venv> or a relative path:\n  " + "\n  ".join(hits[:50])
    )
