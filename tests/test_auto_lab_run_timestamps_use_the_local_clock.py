"""Auto Lab run ids and timestamps use the local clock with an explicit offset.

Run folders are named by ``local_run_timestamp()``; it must be filesystem-safe
(no ``:`` or ``+``) and still carry the UTC offset. ``local_now_iso()`` must be
the same instant as ``utc_now_iso()``, only expressed in local time.
"""

from __future__ import annotations

import re
from datetime import datetime

from services.ai.auto_lab_orchestrator.models import (
    local_now_iso,
    local_run_timestamp,
    utc_now_iso,
)


def test_the_run_id_is_filesystem_safe_and_carries_the_offset():
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{6}[mp]\d{4}", local_run_timestamp())


def test_local_time_is_offset_aware_and_the_same_instant_as_utc():
    local_time = datetime.fromisoformat(local_now_iso())
    utc_time = datetime.fromisoformat(utc_now_iso())
    assert local_time.utcoffset() is not None
    assert abs(local_time.timestamp() - utc_time.timestamp()) < 2
