"""Modules whose every function was a stub stay deleted.

``services.research.structured_evidence_callbacks`` had zero importers and its
``register_structured_evidence_callbacks`` returned None without registering
anything; every helper beside it did the same. It was deleted by quarantine
under bd ReEquity-0ih.5 (owner decision: TIGHT - unreferenced AND never
executed). A stub module that reappears is a second, inert implementation of
the evidence-card surface, so this guard keeps it gone.
"""

from __future__ import annotations

import pytest

from deleted_code import importable_code_remains

DELETED = ["services.research.structured_evidence_callbacks"]


@pytest.mark.parametrize("name", DELETED)
def test_stub_only_module_is_not_importable(name):
    assert not importable_code_remains(name), f"{name} was deleted (bd ReEquity-0ih.5) and is back"
