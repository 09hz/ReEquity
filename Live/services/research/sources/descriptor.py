from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable


LinkBuilder = Callable[..., list[Any]]
RouteBuilder = Callable[[set[str], str], tuple[str, str, bool]]
HintMatcher = Callable[[str, bool], bool]


def _default_route(topics: set[str], name: str) -> tuple[str, str, bool]:
    return "low", f"{name} may be useful for broad context.", True


def _no_hint(query: str, has_ticker: bool) -> bool:
    return False


@dataclass(frozen=True)
class SourceDescriptor:
    key: str
    display_name: str
    category: str
    homepage_url: str
    description: str
    ai_use: str
    link_builder: LinkBuilder
    aliases: tuple[str, ...] = field(default_factory=tuple)
    requires_key: bool = False
    enabled_by_default: bool = True
    priority: int = 50
    selector_label: str | None = None
    route_name: str | None = None
    selected_by_default: bool = False
    route_builder: RouteBuilder = _default_route
    hint_matcher: HintMatcher = _no_hint
    hint_priority: int = 100
    route_priority: int = 100
