"""The source card badge must report a real per-source judgement (bd ReEquity-d9i).

The card used to probe the source for four attribute names that did not exist
and fall back to "trusted", so every source carried the same endorsement.
"""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

import pytest

from services.research.sources import SourceAuthority, SourceDescriptor, all_sources, catalog
from ui import newsroom_ui

AUTHORITY_LIKE_NAMES = {"authority", "trust_level", "quality", "reliability"}


def _descriptor(key: str, **fields: Any) -> SourceDescriptor:
    return SourceDescriptor(
        key=key,
        display_name=key,
        category="probe",
        homepage_url="https://example.invalid/",
        description="Synthetic card.",
        ai_use="Test only.",
        link_builder=lambda planned, relevance, reason: [],
        **fields,
    )


def _walk(node: Any):
    yield node
    children = getattr(node, "children", None)
    if isinstance(children, (list, tuple)):
        for child in children:
            yield from _walk(child)
    elif children is not None:
        yield from _walk(children)


def _badges(monkeypatch: pytest.MonkeyPatch, *sources: SourceDescriptor) -> dict[str, tuple[str, str]]:
    """Render the cards and return {source name: (badge text, badge classes)}."""
    monkeypatch.setattr(catalog, "_SOURCES", {source.key: source for source in sources})
    badges = {}
    for card in newsroom_ui._load_source_cards():
        nodes = list(_walk(card))
        name = next(
            n.children for n in nodes
            if getattr(n, "className", "") == "newsroom-source-name"
        )
        badge = next(
            n for n in nodes
            if "newsroom-authority-" in getattr(n, "className", "")
        )
        badges[name] = (badge.children, badge.className)
    return badges


def test_every_descriptor_has_an_authority_member():
    for source in all_sources():
        assert isinstance(source.authority, SourceAuthority), source.key


def test_authority_defaults_to_unrated():
    assert _descriptor("probe").authority is SourceAuthority.UNRATED


def test_primary_and_aggregator_badges_differ(monkeypatch):
    badges = _badges(
        monkeypatch,
        _descriptor("first", authority=SourceAuthority.PRIMARY),
        _descriptor("second", authority=SourceAuthority.AGGREGATOR),
    )
    assert badges["first"][0] == "primary"
    assert badges["second"][0] == "aggregator"
    assert badges["first"][1] != badges["second"][1]


def test_catalog_filings_and_news_feed_are_told_apart():
    assert catalog.get("sec").authority is SourceAuthority.PRIMARY
    assert catalog.get("news").authority is SourceAuthority.AGGREGATOR


def test_unrated_source_says_unrated_and_never_trusted(monkeypatch):
    badges = _badges(monkeypatch, _descriptor("probe"))
    assert badges["probe"][0] == "unrated"
    assert "trusted" not in str(newsroom_ui._load_source_cards()).lower()


def test_each_tier_has_its_own_style_rule(live_root: Path):
    css = (live_root / "assets" / "style.workstation.css").read_text(encoding="utf-8")
    for tier in SourceAuthority:
        assert f".newsroom-authority-{tier.value} {{" in css, tier


def test_card_rendering_does_not_probe_for_authority_by_name(live_root: Path):
    tree = ast.parse((live_root / "ui" / "newsroom_ui.py").read_text(encoding="utf-8"))
    probes = [
        node.lineno
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and getattr(node.func, "id", "") in {"_safe_get", "getattr"}
        and any(
            isinstance(arg, ast.Constant) and arg.value in AUTHORITY_LIKE_NAMES
            for arg in node.args
        )
    ]
    assert not probes, f"newsroom_ui.py probes for an authority attribute at lines {probes}"
