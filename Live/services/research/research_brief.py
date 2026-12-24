from __future__ import annotations

from dataclasses import dataclass, field, asdict
from datetime import datetime
from typing import Any

from .source_registry import TrustedSourceRegistry, build_default_source_registry
from .news_feeds import fetch_default_news


@dataclass
class ResearchBrief:
    title: str
    generated_at: str
    sources: list[dict[str, Any]] = field(default_factory=list)
    news: list[dict[str, Any]] = field(default_factory=list)
    # Feeds that failed, on their own channel. These must never be merged into
    # `news`: a failure used to be appended there as a now()-stamped pseudo-item
    # and so became the freshest "evidence" in the brief. bd ReEquity-liz.1.
    feed_errors: list[dict[str, Any]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def to_markdown(self) -> str:
        lines = [
            f"# {self.title}",
            "",
            f"Generated at: {self.generated_at}",
            "",
            "## Safety Notes",
        ]

        for note in self.notes:
            lines.append(f"- {note}")

        lines.extend(["", "## Trusted Sources"])
        for source in self.sources:
            lines.append(f"- **{source.get('name', source.get('key'))}** ({source.get('category')}): {source.get('ai_use')}")

        if self.news:
            lines.extend(["", "## Recent News Feed Items"])
            for item in self.news:
                title = item.get("title", "")
                source = item.get("source", "")
                published = item.get("published", "")
                url = item.get("url", "")
                lines.append(f"- **{title}** — {source} {published}".strip())
                if url:
                    lines.append(f"  - URL: {url}")
                carried_by = [str(n) for n in (item.get("carried_by") or []) if str(n).strip()]
                if len(carried_by) > 1:
                    # One story, several publishers. Said explicitly so a reader
                    # (and the AI prompt) can tell corroboration from repetition.
                    lines.append(
                        f"  - Carried by {len(carried_by)} publishers: "
                        + ", ".join(carried_by)
                    )

        if self.feed_errors:
            # Report degraded coverage explicitly. Without this, a brief built
            # during an outage is indistinguishable from a quiet news day.
            lines.extend(["", "## Feed Failures (not evidence)"])
            for err in self.feed_errors:
                lines.append(
                    f"- **{err.get('source', '')}** could not be fetched: "
                    f"{err.get('error', '')}".rstrip()
                )
                if err.get("failed_at"):
                    lines.append(f"  - Failed at: {err['failed_at']}")

        return "\n".join(lines).strip() + "\n"

    def to_ai_context(self, max_chars: int = 12000) -> str:
        text = self.to_markdown()
        if len(text) > max_chars:
            return text[: max_chars - 200] + "\n\n[Research brief truncated for token safety.]\n"
        return text


class ResearchBriefBuilder:
    def __init__(self, registry: TrustedSourceRegistry | None = None) -> None:
        self.registry = registry or build_default_source_registry()

    def build(
        self,
        *,
        include_news: bool = False,
        per_feed: int = 2,
        title: str = "Research Context Brief",
    ) -> ResearchBrief:
        news: list[dict[str, Any]] = []
        feed_errors: list[dict[str, Any]] = []
        if include_news:
            # fetch_default_news returns items and failures on SEPARATE
            # channels. Feed outages must not land in `news`: they used to be
            # appended as now()-stamped pseudo-items, so an outage became the
            # freshest "evidence" in the brief. See bd ReEquity-liz.1.
            fetched = fetch_default_news(per_feed=per_feed)
            # `stories`, not `items`: one press release carried by the issuer, a
            # wire and an aggregator is one piece of evidence, and the surviving
            # row names all of its carriers. bd ReEquity-liz.5.
            news = [item.to_dict() for item in fetched.stories]
            feed_errors = [err.to_dict() for err in fetched.errors]

        notes = [
            "Research context is advisory only and is not a trading signal.",
            "The AI must not place orders or access broker/account tools.",
            "Prefer primary/official sources for macro, filings and policy context.",
            "News items can be incomplete or delayed; verify material facts before acting.",
        ]
        if feed_errors:
            # Make degraded coverage visible to whoever reads the brief, rather
            # than letting a silently short news list look like a quiet day.
            failed = ", ".join(e["source"] for e in feed_errors)
            notes.append(
                f"COVERAGE WARNING: {len(feed_errors)} news feed(s) could not be "
                f"fetched ({failed}). This brief is based on incomplete news."
            )

        return ResearchBrief(
            title=title,
            generated_at=datetime.now().isoformat(timespec="seconds"),
            sources=self.registry.to_manifest(enabled_only=True),
            news=news,
            feed_errors=feed_errors,
            notes=notes,
        )
