from __future__ import annotations

from dataclasses import dataclass, asdict
from typing import Iterable

from services.research.sources import all_sources


@dataclass(frozen=True)
class ResearchSource:
    """Trusted research/news/data source registry entry."""

    key: str
    name: str
    category: str
    url: str
    description: str
    ai_use: str
    requires_key: bool = False
    enabled_by_default: bool = True
    priority: int = 50

    def to_dict(self) -> dict:
        return asdict(self)


class TrustedSourceRegistry:
    def __init__(self, sources: Iterable[ResearchSource] | None = None) -> None:
        self._sources: dict[str, ResearchSource] = {}
        for source in sources or []:
            self.add(source)

    def add(self, source: ResearchSource) -> None:
        self._sources[source.key] = source

    def __iter__(self):
        """Iterate over all sources for UI compatibility."""
        return iter(self.all(enabled_only=False))

    def __len__(self) -> int:
        return len(self._sources)

    def get(self, key: str) -> ResearchSource | None:
        return self._sources.get(key)

    def all(self, enabled_only: bool = False) -> list[ResearchSource]:
        values = list(self._sources.values())
        if enabled_only:
            values = [source for source in values if source.enabled_by_default]
        return sorted(values, key=lambda src: (src.priority, src.category, src.name))

    def to_manifest(self, enabled_only: bool = True) -> list[dict]:
        return [source.to_dict() for source in self.all(enabled_only=enabled_only)]

    def to_markdown(self, enabled_only: bool = True) -> str:
        lines = ["# Trusted Research Sources", ""]
        for source in self.all(enabled_only=enabled_only):
            locked = "requires key" if source.requires_key else "public/website"
            lines.append(f"## {source.name}")
            lines.append(f"- Key: `{source.key}`")
            lines.append(f"- Category: {source.category}")
            lines.append(f"- Access: {locked}")
            lines.append(f"- URL: {source.url}")
            lines.append(f"- Why AI may use it: {source.ai_use}")
            lines.append("")
        return "\n".join(lines).strip() + "\n"


def build_default_source_registry() -> TrustedSourceRegistry:
    return TrustedSourceRegistry(
        [
            ResearchSource(
                key=source.key,
                name=source.display_name,
                category=source.category,
                url=source.homepage_url,
                description=source.description,
                ai_use=source.ai_use,
                requires_key=source.requires_key,
                enabled_by_default=source.enabled_by_default,
                priority=source.priority,
            )
            for source in all_sources()
        ]
    )
