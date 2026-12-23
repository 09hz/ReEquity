from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Any

from services.research.research_analyst_scope import plan_research_scope
from services.research.series import fetch_fred_observation_rows


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _clean_text(value: Any, *, max_len: int = 900) -> str:
    text = " ".join(str(value or "").strip().split())
    if len(text) > max_len:
        return text[: max_len - 1].rstrip() + "..."
    return text


def _to_float(value: Any) -> float | None:
    try:
        text = str(value).strip()
        if not text or text == ".":
            return None
        return float(text)
    except Exception:
        return None


def _fred_api_key() -> str:
    for key in ("FRED_API_KEY", "FRED_API_KEY_ID"):
        value = os.getenv(key)
        if value:
            return str(value).strip()
    return ""


def _series_item_from_observations(series: dict[str, Any], observations: list[dict[str, Any]]) -> dict[str, Any]:
    """Build the evidence dict from ASCENDING observations.

    This used to receive descending rows, because the fetch it owned asked FRED
    for ``sort_order=desc`` and it read ``[0]`` as latest. Ascending is now the
    invariant of ``services.research.series`` (bd ReEquity-liz.11), so latest
    is the LAST row. The emitted dict is unchanged -- see
    tests/test_fred_evidence_shape_is_stable.py, whose golden was captured
    before this change.
    """
    series_id = str(series.get("series_id") or "").strip()
    label = str(series.get("label") or series_id).strip()
    category = str(series.get("category") or "macro").strip()
    role = str(series.get("evidence_role") or "macro context").strip()
    url = str(series.get("url") or f"https://fred.stlouisfed.org/series/{series_id}").strip()

    latest = observations[-1] if observations else {}
    previous = observations[-2] if len(observations) > 1 else {}
    latest_value = latest.get("value")
    previous_value = previous.get("value")

    change_text = "not available"
    if isinstance(latest_value, (int, float)) and isinstance(previous_value, (int, float)):
        change = latest_value - previous_value
        change_text = f"{change:+.4g} vs prior observation"

    if observations:
        summary = (
            f"Structured FRED observation for {series_id} ({label}). "
            f"Latest available observation: {latest.get('date', '')} = {latest_value}. "
            f"Prior observation: {previous.get('date', '')} = {previous_value}. "
            f"Change: {change_text}. Evidence role: {role}. "
            "Use as confirmed FRED series data, but label market/sector conclusions as interpretation or proxy-only when appropriate."
        )
        confidence = "high"
        validity = "high"
    else:
        summary = (
            f"FRED structured observation for {series_id} ({label}) could not be loaded. "
            "This is a source-discovery item only; do not treat it as a confirmed data point."
        )
        confidence = "low"
        validity = "source-discovery"

    return {
        "id": f"fred-structured-{series_id}",
        "title": f"FRED structured data: {series_id} - {label}",
        "source": "FRED",
        "url": url,
        "summary": summary,
        "topic": category,
        "kind": "fred-structured-observation" if observations else "fred-source-discovery",
        "confidence": confidence,
        "validity": validity,
        "relevance": "high",
        "source_type": "official",
        "source_role": "structured-gap-fill" if observations else "source-discovery",
        "used_for_ai": True,
        "selectable": True,
        "published_at": str(latest.get("date", "")),
        "metadata": {
            "connector": "fred",
            "series_id": series_id,
            "series_label": label,
            "category": category,
            "evidence_role": role,
            "latest_observation": latest,
            "previous_observation": previous,
            "observation_count": len(observations),
            "generated_at": _now_iso(),
        },
    }


def build_structured_gap_fill_items(
    *,
    question: str = "",
    topic: str = "",
    symbol: str = "",
    selected_sources: list[str] | tuple[str, ...] | None = None,
    max_items: int = 18,
    fetch_live: bool = True,
) -> tuple[list[dict[str, Any]], dict[str, Any], str | None]:
    """
    Build structured official-data items for Research Analyst answers.

    This is deliberately limited to approved official source connectors. It does
    not give the LLM unrestricted browsing. Search landing pages remain
    source-discovery context only.
    """
    selected = {str(item).lower() for item in (selected_sources or [])}
    fred_allowed = not selected or "fred" in selected
    plan = plan_research_scope(question=question, topic=topic, symbol=symbol, max_series=max_items)

    if not fred_allowed:
        return [], plan, "FRED was not selected in the Newsroom source filter, so structured FRED gap-fill was skipped."

    api_key = _fred_api_key()
    items: list[dict[str, Any]] = []
    errors: list[str] = []

    for series in plan.get("series", [])[:max_items]:
        series_id = str(series.get("series_id") or "").strip()
        observations: list[dict[str, Any]] = []
        # The key gate is now about SCOPE, not capability: the series layer
        # reads fredgraph.csv and needs no key. It is kept unchanged in this
        # slice so the evidence dicts this function emits do not move
        # (bd ReEquity-liz.11); lifting it is a deliberate product decision
        # about what a keyless install should fetch, not a refactor.
        if fetch_live and api_key and series_id:
            try:
                observations = fetch_fred_observation_rows(series_id, limit=6)
            except Exception as exc:
                errors.append(f"{series_id}: {exc}")
        items.append(_series_item_from_observations(series, observations))

    if not api_key:
        errors.append("FRED_API_KEY is not available; structured gap-fill returned source-discovery cards only.")

    return items, plan, "; ".join(errors) if errors else None


build_research_analyst_gap_fill_items = build_structured_gap_fill_items
