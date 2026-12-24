from __future__ import annotations
from dataclasses import dataclass, field
from typing import Any

from services.net import http_client

@dataclass(frozen=True)
class ValidationResult:
    status: str
    confidence: str
    message: str
    http_status: int | None = None
    final_url: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def is_usable(self) -> bool:
        return self.status in {"ok", "manual-search"}

def validate_research_url(url: str, *, timeout: float = 8, user_agent: str = "", fetch: bool = False) -> ValidationResult:
    url = str(url or "").strip()
    if not url:
        return ValidationResult(status="failed", confidence="failed", message="Missing URL.")
    if not (url.startswith("https://") or url.startswith("http://")):
        return ValidationResult(status="failed", confidence="failed", message="URL must start with http:// or https://.")
    if not fetch:
        return ValidationResult(status="manual-search", confidence="manual-search", message="Not network-validated. Open the link or enable validation to verify live availability.", final_url=url)
    try:
        headers = {"User-Agent": user_agent} if user_agent else {}
        response = http_client.get(url, headers=headers, timeout=timeout, max_bytes=4096)
        status = response.status
        final_url = response.url
        sample = response.text.lower()
        not_found_markers = ["page not found", "404", "not found", "does not exist"]
        if any(marker in sample for marker in not_found_markers):
            return ValidationResult(status="failed", confidence="failed", message="The page appears to contain a not-found marker.", http_status=status, final_url=final_url)
        return ValidationResult(status="ok", confidence="medium", message="HTTP check succeeded.", http_status=status, final_url=final_url)
    except http_client.NetworkError as exc:
        return ValidationResult(status="failed", confidence="failed", message=f"URL error: {exc}", final_url=url)
    except http_client.HttpError as exc:
        return ValidationResult(status="failed", confidence="failed", message=f"HTTP error {exc.status}", http_status=exc.status, final_url=url)
    except Exception as exc:
        return ValidationResult(status="failed", confidence="failed", message=f"Validation failed: {exc}", final_url=url)
