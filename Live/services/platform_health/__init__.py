"""Public surface of the platform health package.

bd ReEquity-37j.3. Kept to re-exports so importers do not reach into module
paths, and so ``startup_health`` stays dash-free (``health_ui`` is NOT imported
here — importing this package must never pull in Dash).
"""
from __future__ import annotations

from .startup_health import (
    STARTUP_HEALTH,
    STATUS_DEGRADED,
    STATUS_FAILED,
    STATUS_REGISTERED,
    StartupHealth,
    SubsystemStatus,
)

__all__ = [
    "STARTUP_HEALTH",
    "STATUS_DEGRADED",
    "STATUS_FAILED",
    "STATUS_REGISTERED",
    "StartupHealth",
    "SubsystemStatus",
]
