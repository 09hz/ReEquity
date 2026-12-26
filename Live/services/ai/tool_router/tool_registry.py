from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any

from services.research.sources import all_sources

from .source_policy import classify_source


@dataclass(frozen=True)
class ToolStatus:
    name: str
    source_family: str
    enabled: bool
    env_var: str | None = None
    required: bool = False
    official: bool = True
    auto_fetch_allowed: bool = False
    config_hint: str = ""
    notes: tuple[str, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "source_family": self.source_family,
            "enabled": self.enabled,
            "env_var": self.env_var,
            "required": self.required,
            "official": self.official,
            "auto_fetch_allowed": self.auto_fetch_allowed,
            "config_hint": self.config_hint,
            "notes": list(self.notes),
        }


@dataclass(frozen=True)
class ToolRegistryDiagnostics:
    tools: tuple[ToolStatus, ...]

    def enabled_tools(self) -> list[ToolStatus]:
        return [tool for tool in self.tools if tool.enabled]

    def disabled_tools(self) -> list[ToolStatus]:
        return [tool for tool in self.tools if not tool.enabled]

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled_tools": [tool.to_dict() for tool in self.enabled_tools()],
            "disabled_tools": [tool.to_dict() for tool in self.disabled_tools()],
            "tools": [tool.to_dict() for tool in self.tools],
        }

    def to_markdown(self) -> str:
        lines = ["# AI Research Tool Registry", ""]
        for tool in self.tools:
            status = "enabled" if tool.enabled else "not configured"
            lines.append(f"- {tool.name}: {status}")
            if not tool.enabled and tool.config_hint:
                lines.append(f"  - Hint: {tool.config_hint}")
            if tool.auto_fetch_allowed:
                lines.append("  - Auto-fetch: allowed for official-source requests")
            if tool.notes:
                for note in tool.notes:
                    lines.append(f"  - Note: {note}")
        return "\n".join(lines)


def _has_env(name: str | None) -> bool:
    if not name:
        return True
    return bool(os.getenv(name, "").strip())


def _catalog_tool_specs() -> list[dict[str, Any]]:
    """One diagnostics entry per catalog source that declares one.

    The env var is the one the source's health check sends, and "official"
    is the policy layer's verdict, so neither is restated per source.
    """
    specs: list[dict[str, Any]] = []
    for source in all_sources():
        spec = source.diagnostics
        if spec is None:
            continue
        policy = classify_source(source.key)
        specs.append({
            "name": spec.name,
            "source_family": policy.source_name,
            "env_var": (source.health_check.key_env_var if source.health_check else "") or None,
            "required": False,
            "official": policy.source_quality == "official_authoritative",
            "auto_fetch_allowed": spec.auto_fetch_allowed,
            "config_hint": spec.config_hint,
            "notes": spec.notes,
        })
    return specs


def get_tool_registry_diagnostics() -> ToolRegistryDiagnostics:
    tool_specs = _catalog_tool_specs() + [
        {
            "name": "OpenAI API",
            "source_family": "AI",
            "env_var": "OPENAI_API_KEY",
            "required": False,
            "official": False,
            "auto_fetch_allowed": False,
            "config_hint": "Set OPENAI_API_KEY to enable API-backed AI generation. Never expose keys in client/browser code.",
            "notes": ("bring-your-own-key only",),
        },
        {
            "name": "Third-party news",
            "source_family": "third_party_news",
            "env_var": "NEWS_API_KEY",
            "required": False,
            "official": False,
            "auto_fetch_allowed": False,
            "config_hint": "Set NEWS_API_KEY only if third-party context is enabled. Third-party news is context-only.",
            "notes": ("context-only; cannot override official facts",),
        },
        {
            "name": "Alpha Vantage",
            "source_family": "market_data",
            "env_var": "ALPHA_VANTAGE_API_KEY",
            "required": False,
            "official": False,
            "auto_fetch_allowed": False,
            "config_hint": "Set ALPHA_VANTAGE_API_KEY only if market-data features are enabled.",
            "notes": ("optional paid/free-tier market data; not authoritative for SEC filings",),
        },
        {
            "name": "Polygon",
            "source_family": "market_data",
            "env_var": "POLYGON_API_KEY",
            "required": False,
            "official": False,
            "auto_fetch_allowed": False,
            "config_hint": "Set POLYGON_API_KEY only if market-data features are enabled.",
            "notes": ("optional paid market data; no embedded shared keys",),
        },
    ]

    statuses: list[ToolStatus] = []
    for spec in tool_specs:
        enabled = _has_env(spec["env_var"])
        statuses.append(
            ToolStatus(
                name=spec["name"],
                source_family=spec["source_family"],
                enabled=enabled,
                env_var=spec["env_var"],
                required=spec["required"],
                official=spec["official"],
                auto_fetch_allowed=bool(enabled and spec["official"] and spec["auto_fetch_allowed"]),
                config_hint=spec["config_hint"],
                notes=tuple(spec["notes"]),
            )
        )
    return ToolRegistryDiagnostics(tools=tuple(statuses))


def available_auto_fetch_sources() -> list[str]:
    diagnostics = get_tool_registry_diagnostics()
    return sorted({tool.source_family for tool in diagnostics.enabled_tools() if tool.auto_fetch_allowed})
