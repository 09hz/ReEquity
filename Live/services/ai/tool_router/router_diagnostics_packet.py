from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from uuid import uuid4

from services.research.evidence_row import EvidenceRow, utc_now_iso


@dataclass
class RouterDiagnosticsPacket:
    """Diagnostics artifact for the router; nothing consumes its output today.

    This packet is an internal diagnostic container. Its JSON and Markdown
    files may be written for inspection, but no live callback or application
    surface consumes it at present.
    """

    question: str
    rows: list[EvidenceRow] = field(default_factory=list)
    plan: dict[str, Any] = field(default_factory=dict)
    markdown_summary: str = ""
    chart_ready_data: list[dict[str, Any]] = field(default_factory=list)
    created_at: str = field(default_factory=utc_now_iso)
    packet_id: str = field(default_factory=lambda: f"packet-{uuid4().hex[:12]}")

    def add_row(self, row: EvidenceRow) -> None:
        self.rows.append(row)

    def rows_by_source(self) -> dict[str, list[EvidenceRow]]:
        grouped: dict[str, list[EvidenceRow]] = {}
        for row in self.rows:
            grouped.setdefault(row.source_family, []).append(row)
        return grouped

    def to_dict(self) -> dict[str, Any]:
        return {
            "packet_id": self.packet_id,
            "question": self.question,
            "created_at": self.created_at,
            "plan": dict(self.plan),
            "rows": [row.to_dict() for row in self.rows],
            "markdown_summary": self.markdown_summary,
            "chart_ready_data": list(self.chart_ready_data),
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "RouterDiagnosticsPacket":
        packet = cls(
            packet_id=str(payload.get("packet_id") or f"packet-{uuid4().hex[:12]}"),
            question=str(payload.get("question") or ""),
            created_at=str(payload.get("created_at") or utc_now_iso()),
            plan=dict(payload.get("plan") or {}),
            markdown_summary=str(payload.get("markdown_summary") or ""),
            chart_ready_data=list(payload.get("chart_ready_data") or []),
        )
        packet.rows = [EvidenceRow.from_dict(row) for row in payload.get("rows") or []]
        return packet

    def to_markdown(self) -> str:
        lines = [
            "# Structured Evidence Packet",
            "",
            f"- Packet ID: {self.packet_id}",
            f"- Created at: {self.created_at}",
            f"- Question: {self.question}",
            f"- Row count: {len(self.rows)}",
            "",
            "## Source inventory",
        ]
        grouped = self.rows_by_source()
        if not grouped:
            lines.append("- No evidence rows yet.")
        else:
            for source, rows in sorted(grouped.items()):
                lines.append(f"- {source}: {len(rows)} row(s)")
        if self.markdown_summary:
            lines += ["", "## Summary", "", self.markdown_summary]
        lines += ["", "## Evidence Rows", ""]
        for idx, row in enumerate(self.rows, start=1):
            lines.append(row.to_markdown(idx))
            lines.append("")
        return "\n".join(lines).rstrip()
