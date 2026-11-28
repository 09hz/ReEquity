"""Tests for the explicit capture API and the absence of import-time wiring.

bd ReEquity-0ih.9. Capture used to happen by monkey-patching modules at import
time, which could not distinguish a research run from a test run. It is now an
explicit call at the orchestration site.
"""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

from services.quant_schema.capture_api import (
    VALID_CATEGORIES,
    capture_enabled,
    capture_research_run,
)

pytestmark = pytest.mark.smoke


class TestCaptureContract:
    """The argument contract is the mechanism that keeps captures attributable."""

    def test_reason_and_source_are_required_keywords(self):
        with pytest.raises(TypeError):
            capture_research_run(category="universe", payload={})  # type: ignore[call-arg]

    def test_empty_reason_is_rejected(self):
        with pytest.raises(ValueError, match="reason is required"):
            capture_research_run(
                category="universe", payload={}, reason="   ", source="test"
            )

    def test_empty_source_is_rejected(self):
        with pytest.raises(ValueError, match="source is required"):
            capture_research_run(
                category="universe", payload={}, reason="because", source=""
            )

    def test_unknown_category_is_rejected(self):
        with pytest.raises(ValueError, match="unknown capture category"):
            capture_research_run(
                category="not_a_category", payload={}, reason="r", source="s"
            )

    def test_validation_precedes_the_env_kill_switch(self):
        """A bad call must fail loudly even when capture is switched off.

        Otherwise the test suite (which disables capture) would never catch a
        malformed call site, and it would only fail in production.
        """
        assert not capture_enabled(), "conftest should disable capture"
        with pytest.raises(ValueError):
            capture_research_run(
                category="universe", payload={}, reason="", source="s"
            )


class TestKillSwitch:
    def test_conftest_disables_capture(self):
        assert capture_enabled() is False

    def test_disabled_capture_returns_none_and_writes_nothing(self, repo_root):
        managed = repo_root / "Live" / "data" / "managed_artifacts"
        before = set(managed.rglob("*")) if managed.exists() else set()
        result = capture_research_run(
            category="universe",
            payload={"universe_run_id": "test", "rows": []},
            reason="unit test of the kill switch",
            source="tests.test_capture_api",
        )
        after = set(managed.rglob("*")) if managed.exists() else set()
        assert result is None
        assert before == after, "capture wrote something while disabled"

    @pytest.mark.parametrize(
        "var",
        ["ALGOTRADER_ENABLE_QUANT_WIRING", "ALGOTRADER_ENABLE_DIRECT_PRODUCER_WIRING"],
    )
    def test_either_guard_alone_disables_capture(self, monkeypatch, var):
        monkeypatch.setenv("ALGOTRADER_ENABLE_QUANT_WIRING", "1")
        monkeypatch.setenv("ALGOTRADER_ENABLE_DIRECT_PRODUCER_WIRING", "1")
        assert capture_enabled() is True
        monkeypatch.setenv(var, "0")
        assert capture_enabled() is False


class TestEnabledPathActuallyCaptures:
    """Prove the ENABLED path works, not just that the kill switch works.

    Everything else in this file runs with capture disabled, so without this
    test a totally broken capture implementation would still go green. Uses a
    fake repo root (artifact_writer.repo_root() just looks upward for a
    Live/app.py marker) so nothing is ever written into the real tree.
    """

    @pytest.fixture
    def fake_repo(self, tmp_path):
        (tmp_path / "Live").mkdir()
        (tmp_path / "Live" / "app.py").write_text("# marker for repo_root()\n")
        return tmp_path

    def test_capture_writes_an_artifact(self, fake_repo, monkeypatch):
        monkeypatch.setenv("ALGOTRADER_ENABLE_QUANT_WIRING", "1")
        monkeypatch.setenv("ALGOTRADER_ENABLE_DIRECT_PRODUCER_WIRING", "1")

        result = capture_research_run(
            category="universe",
            payload={
                "universe_run_id": "TEST-1",
                "symbols": ["AAA"],
                "rows": [{"symbol": "AAA", "score": 1.0}],
            },
            reason="pytest check of the enabled capture path",
            source="tests.test_capture_api",
            repo_root=fake_repo,
        )

        assert result is not None
        assert result.status == "captured", f"{result.status}: {result.error}"
        assert result.artifact_id
        written = list((fake_repo / "Live" / "data" / "managed_artifacts").rglob("*.json"))
        assert written, "capture reported success but wrote no artifact"

    def test_the_reason_is_persisted_in_the_artifact(self, fake_repo, monkeypatch):
        """The decision's core requirement: a capture records WHY it happened.

        The deleted monkey-patching recorded nothing of the kind, which is how
        102 test-generated rows became indistinguishable from real experiments.
        """
        monkeypatch.setenv("ALGOTRADER_ENABLE_QUANT_WIRING", "1")
        monkeypatch.setenv("ALGOTRADER_ENABLE_DIRECT_PRODUCER_WIRING", "1")
        sentinel = "pytest-attribution-sentinel-7f3a"

        result = capture_research_run(
            category="walk_forward",
            payload={"walk_forward_run_id": "TEST-2", "rows": []},
            reason=sentinel,
            source="tests.test_capture_api",
            repo_root=fake_repo,
        )
        assert result is not None and result.status == "captured", result

        blobs = list((fake_repo / "Live" / "data" / "managed_artifacts").rglob("*.json"))
        assert blobs, "nothing written"
        joined = "\n".join(p.read_text() for p in blobs)
        assert sentinel in joined, (
            "the reason was not persisted; captured rows are then unattributable"
        )
        assert "tests.test_capture_api" in joined, "the source was not persisted"


class TestNoImportTimeWiring:
    """Static guard across ALL of Live/, not just core/.

    The first sweep for these blocks only checked three files and missed six
    more, so this test walks the whole tree. A module-level call to
    wire_current_module() is the exact shape of the deleted v24.6 blocks.
    """

    def test_no_module_level_wire_current_module_call(self, repo_root):
        offenders = []
        for path in (repo_root / "Live").rglob("*.py"):
            if "producer_runtime.py" in str(path) or ".venv" in str(path):
                continue
            try:
                tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
            except SyntaxError:
                continue
            for node in tree.body:  # module level only
                for sub in ast.walk(node):
                    if not isinstance(sub, ast.Call):
                        continue
                    func = sub.func
                    name = getattr(func, "id", None) or getattr(func, "attr", None)
                    if name == "wire_current_module":
                        rel = path.relative_to(repo_root)
                        offenders.append(f"{rel}:{sub.lineno}")
        assert not offenders, (
            "import-time producer wiring reintroduced:\n  "
            + "\n  ".join(offenders)
            + "\nCapture belongs at the orchestration site via "
            "capture_api.capture_research_run(). See bd ReEquity-0ih.9."
        )


class TestOrchestrationSitesAreWired:
    """The runners must actually call the capture API.

    Deleting the wiring without adding the explicit calls would silently stop
    recording research runs — the exact "shipped but not integrated" failure
    AGENTS.md rule 4 is about.
    """

    @pytest.mark.parametrize(
        "rel,category",
        [
            ("Live/services/ai/auto_lab_orchestrator/universe_runner.py", "universe"),
            (
                "Live/services/ai/auto_lab_orchestrator/walk_forward_runner.py",
                "walk_forward",
            ),
        ],
    )
    def test_runner_calls_capture_research_run(self, repo_root, rel, category):
        text = (repo_root / rel).read_text()
        assert "capture_research_run(" in text, f"{rel} does not call the capture API"
        assert f'category="{category}"' in text, f"{rel} wrong capture category"
        assert "reason=" in text and "source=" in text, f"{rel} missing attribution"
