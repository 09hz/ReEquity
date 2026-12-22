from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


@dataclass
class EvidenceRow:
    source_family: str
    source_quality: str
    evidence_type: str
    title: str
    url: str = ""
    row_id: str = field(default_factory=lambda: f"evidence-{uuid4().hex[:12]}")
    tool_name: str = ""
    fetched_at: str = field(default_factory=utc_now_iso)
    values: dict[str, Any] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)
    confidence: str = "unknown"
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "row_id": self.row_id,
            "source_family": self.source_family,
            "source_quality": self.source_quality,
            "evidence_type": self.evidence_type,
            "title": self.title,
            "url": self.url,
            "tool_name": self.tool_name,
            "fetched_at": self.fetched_at,
            "values": dict(self.values),
            "metadata": dict(self.metadata),
            "confidence": self.confidence,
            "notes": list(self.notes),
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "EvidenceRow":
        return cls(
            row_id=str(payload.get("row_id") or f"evidence-{uuid4().hex[:12]}"),
            source_family=str(payload.get("source_family") or "unknown"),
            source_quality=str(payload.get("source_quality") or "unknown"),
            evidence_type=str(payload.get("evidence_type") or "unknown"),
            title=str(payload.get("title") or "Untitled evidence"),
            url=str(payload.get("url") or ""),
            tool_name=str(payload.get("tool_name") or ""),
            fetched_at=str(payload.get("fetched_at") or utc_now_iso()),
            values=dict(payload.get("values") or {}),
            metadata=dict(payload.get("metadata") or {}),
            confidence=str(payload.get("confidence") or "unknown"),
            notes=list(payload.get("notes") or []),
        )

    def numeric_value(self) -> Any:
        for key in ("latest_value", "value", "amount"):
            if key in self.values:
                return self.values[key]
        return None

    def to_markdown(self, index: int | None = None) -> str:
        prefix = f"{index}. " if index is not None else ""
        lines = [
            f"### {prefix}{self.source_family}: {self.title}",
            f"- Source quality: {self.source_quality}",
            f"- Evidence type: {self.evidence_type}",
            f"- Confidence: {self.confidence}",
        ]
        if self.url:
            lines.append(f"- URL: {self.url}")
        if self.fetched_at:
            lines.append(f"- Fetched at: {self.fetched_at}")
        for key, value in self.values.items():
            lines.append(f"- {key}: {value}")
        for key, value in self.metadata.items():
            if key not in self.values:
                lines.append(f"- {key}: {value}")
        if self.notes:
            lines.append("- Notes:")
            for note in self.notes:
                lines.append(f"  - {note}")
        return "\n".join(lines)
