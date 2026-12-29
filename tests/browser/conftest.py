"""Fixtures for the browser tests: boot Live/app.py, drive it with Playwright.

bd ReEquity-rf5. The app runs in a SUBPROCESS, not in-process like
``app_module``: a browser needs a real HTTP server, and a subprocess also gets
a fresh ``STARTUP_HEALTH`` whose boot log we can read.

Missing Playwright (package or Chromium build) skips these tests with the
install command as the reason. Nothing else skips them: a boot that never
answers is a failure.
"""

from __future__ import annotations

import hashlib
import os
import re
import socket
import subprocess
import sys
import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
APP_PATH = REPO_ROOT / "Live" / "app.py"
REAL_CATALOG = REPO_ROOT / "Live" / "data" / "catalog" / "data_catalog.sqlite"

BOOT_TIMEOUT_S = 60
LOG_TAIL_LINES = 40
INSTALL_HINT = (
    "Playwright or its Chromium build is missing: run `.venv/bin/python -m pip install -r "
    "requirements-dev.txt` and `.venv/bin/python -m playwright install chromium`"
)
_HEALTH_LINE = re.compile(r"\[HEALTH\] (\d+) of (\d+) subsystems registered")


@dataclass
class LiveApp:
    url: str
    log_path: Path
    #: (registered, total) from the boot log's "[HEALTH] N of M" line.
    health: tuple[int, int] | None


@dataclass
class AppPage:
    """A Playwright page on the live app, recording every browser-side error."""

    page: Any  # playwright.sync_api.Page; Any so this module imports without it
    errors: list[str] = field(default_factory=list)

    def settle(self, timeout_ms: int = 15_000) -> None:
        """Wait for Dash to finish every in-flight callback on this screen."""
        self.page.wait_for_function(
            "() => !document.querySelector('[data-dash-is-loading=\"true\"]')",
            timeout=timeout_ms,
        )
        self.page.wait_for_timeout(300)


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _port_answers(port: int) -> bool:
    try:
        socket.create_connection(("127.0.0.1", port), timeout=1).close()
    except OSError:
        return False
    return True


def _tail(path: Path, lines: int = LOG_TAIL_LINES) -> str:
    text = path.read_text(encoding="utf-8", errors="replace")
    return "\n".join(text.splitlines()[-lines:])


def _md5(path: Path) -> str | None:
    return hashlib.md5(path.read_bytes()).hexdigest() if path.exists() else None


def parse_health(log_text: str) -> tuple[int, int] | None:
    match = _HEALTH_LINE.search(log_text)
    return (int(match.group(1)), int(match.group(2))) if match else None


@contextmanager
def serve_app(env_overrides: Mapping[str, str | None], log_path: Path) -> Iterator[LiveApp]:
    """Live/app.py serving on a free port with ``env_overrides``; stopped on exit.

    A value of ``None`` in ``env_overrides`` removes that variable.
    """
    port = _free_port()
    merged = {**os.environ, **env_overrides, "PORT": str(port), "PYTHONUNBUFFERED": "1"}
    env = {key: value for key, value in merged.items() if value is not None}

    with log_path.open("w", encoding="utf-8") as log:
        proc = subprocess.Popen(
            [sys.executable, str(APP_PATH)],
            cwd=REPO_ROOT,
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
        )
    try:
        deadline = time.monotonic() + BOOT_TIMEOUT_S
        while not _port_answers(port):
            if proc.poll() is not None:
                pytest.fail(
                    f"Live/app.py exited with {proc.returncode} before serving:\n" + _tail(log_path)
                )
            if time.monotonic() > deadline:
                pytest.fail(
                    f"Live/app.py did not answer on port {port} within "
                    f"{BOOT_TIMEOUT_S}s:\n" + _tail(log_path)
                )
            time.sleep(0.25)
        health = parse_health(log_path.read_text(encoding="utf-8", errors="replace"))
        yield LiveApp(url=f"http://127.0.0.1:{port}/", log_path=log_path, health=health)
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


@pytest.fixture(scope="session")
def live_app(tmp_path_factory, safety_env) -> Iterator[LiveApp]:
    """Live/app.py serving on a free port, with the suite's safety env forced."""
    catalog_before = _md5(REAL_CATALOG)
    log_path = tmp_path_factory.mktemp("live_app") / "app.log"
    with serve_app(safety_env, log_path) as app:
        yield app

    assert _md5(REAL_CATALOG) == catalog_before, (
        f"the browser session changed the real catalog {REAL_CATALOG}; app log: {log_path}"
    )


@pytest.fixture(scope="session")
def chromium() -> Iterator[Any]:
    """A headless Chromium, or a skip naming the install command."""
    try:
        from playwright.sync_api import sync_playwright  # noqa: PLC0415
    except ImportError:
        pytest.skip(INSTALL_HINT)

    with sync_playwright() as pw:
        try:
            browser = pw.chromium.launch()
        except Exception as exc:  # noqa: BLE001 - re-raised unless it is the install gap
            if "Executable doesn't exist" in str(exc):
                pytest.skip(INSTALL_HINT)
            raise
        yield browser
        browser.close()


@contextmanager
def open_app_page(chromium: Any, url: str) -> Iterator[AppPage]:
    """A fresh page on ``url``'s first screen; browser errors land in ``errors``."""
    context = chromium.new_context(viewport={"width": 1600, "height": 1000})
    page = context.new_page()
    result = AppPage(page=page)

    def record_console(msg: Any) -> None:
        if msg.type == "error":
            result.errors.append(f"console: {msg.text}")

    page.on("console", record_console)
    page.on("pageerror", lambda exc: result.errors.append(f"pageerror: {exc}"))
    try:
        page.goto(url)
        page.wait_for_selector("#nav-groups .tab")
        result.settle()
        yield result
    finally:
        context.close()


@pytest.fixture
def app_page(chromium, live_app) -> Iterator[AppPage]:
    """A fresh page on the app's first screen; browser errors land in ``errors``."""
    with open_app_page(chromium, live_app.url) as result:
        yield result
