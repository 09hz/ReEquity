"""Collect subsystem registration outcomes at startup.

bd ReEquity-37j.3.

``Live/app.py`` registers roughly thirteen subsystems inside bare
``try/except`` blocks that print one line and carry on. **That property is
deliberate and is preserved here**: the app should always boot, and a broken
Newsroom should not take the whole platform down with it.

What this module fixes is the *signal*:

* Successes previously printed **nothing**, so "11 of 13 registered" looked
  exactly like "8 of 13" unless the reader knew every subsystem by name.
* The failure messages used six different formats, so they could not be
  counted or grepped as a class.
* With ``suppress_callback_exceptions=True`` and the Data Library's
  append-to-the-bottom-of-the-page fallback, a substantially broken app
  presents as a working one. AGENTS.md says it outright: "A line such as
  ``[NEWSROOM] callback registration skipped: ...`` is a failure, not a
  notice."

Deliberately **dash-free** so ``app.py`` can import it as its first act and so
its tests stay cheap. The Dash rendering lives in ``health_ui.py`` and is
imported by ``ui/settings_ui.py`` declaratively, per AGENTS.md rule 1 — this
package exposes its own builder rather than growing a block inside ``app.py``.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Iterator

#: One prefix for every line, so failures are countable as a class:
#:     python Live/app.py 2>&1 | grep '\[HEALTH\]' | grep FAILED
LINE_PREFIX = "[HEALTH]"

STATUS_REGISTERED = "registered"
STATUS_FAILED = "failed"
STATUS_DEGRADED = "degraded"


@dataclass
class SubsystemStatus:
    """The outcome of one subsystem's registration."""

    name: str
    status: str = STATUS_REGISTERED
    detail: str = ""
    error_type: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "status": self.status,
            "detail": self.detail,
            "error_type": self.error_type,
        }


class StartupHealth:
    """Records what registered, what failed, and what is degraded.

    Not a singleton class: ``app.py`` uses the module-level ``STARTUP_HEALTH``
    instance, while tests build their own so they cannot contaminate each
    other through shared state.
    """

    def __init__(self) -> None:
        self._records: list[SubsystemStatus] = []
        self._duplicates: list[str] = []

    # ---- recording -----------------------------------------------------

    def _note_if_duplicate(self, name: str) -> None:
        """Flag a second registration of the same subsystem.

        Lives here rather than in ``guard()`` so BOTH entry points share it:
        app.py's two Data Library blocks are large pre-existing try/except
        blocks that report via ``record()``, and a guard-only check reported
        "13 of 13 registered" for exactly the double-wiring this is meant to
        expose (bd ReEquity-68o.3 / 68o.5).
        """
        if self.find(name) is not None and name not in self._duplicates:
            self._duplicates.append(name)

    @contextmanager
    def guard(self, name: str) -> Iterator[SubsystemStatus]:
        """Wrap one registration site.

        Catches ``Exception`` and records a failure WITHOUT re-raising, exactly
        as the bare ``try/except`` blocks did. ``BaseException`` deliberately
        passes through, so ``KeyboardInterrupt`` during a slow startup and
        ``SystemExit`` still work.

        Yields the record, so a call site can annotate what it wired::

            with STARTUP_HEALTH.guard("NEWSROOM") as record:
                register_newsroom_callbacks(app)
                record.detail = "12 callbacks"
        """
        self._note_if_duplicate(name)

        record = SubsystemStatus(name=name)
        self._records.append(record)
        try:
            yield record
        except Exception as exc:  # noqa: BLE001 — intentional, see docstring
            record.status = STATUS_FAILED
            record.error_type = type(exc).__name__
            record.detail = str(exc) or repr(exc)

    def record(self, name: str, status: str, detail: str = "") -> SubsystemStatus:
        """Record an outcome directly, for sites that are not exception-shaped."""
        self._note_if_duplicate(name)
        entry = SubsystemStatus(name=name, status=status, detail=detail)
        self._records.append(entry)
        return entry

    def degrade(self, name: str, detail: str) -> None:
        """Mark a subsystem as registered-but-partly-unavailable.

        Distinct from ``failed`` on purpose: a subsystem can register fine
        yet be unable to do real work without its data (the Research Loop,
        before it was folded into Auto Lab, could not evaluate without bars), and collapsing those
        two states would either hide a real failure or cry wolf about a
        working one.
        """
        entry = self.find(name)
        if entry is None:
            entry = self.record(name, STATUS_DEGRADED, detail)
            return
        entry.status = STATUS_DEGRADED
        entry.detail = detail

    # ---- querying ------------------------------------------------------

    def find(self, name: str) -> SubsystemStatus | None:
        for entry in self._records:
            if entry.name == name:
                return entry
        return None

    @property
    def subsystems(self) -> list[SubsystemStatus]:
        return list(self._records)

    @property
    def duplicates(self) -> list[str]:
        """Subsystems registered more than once.

        Surfaces the double-wiring defect (bd ReEquity-68o.3: the Data Library
        is wired twice in app.py plus two more monkey-patch layers). Those are
        idempotent, so nothing errors and nothing reported it.
        """
        return list(self._duplicates)

    @property
    def counts(self) -> dict[str, int]:
        return {
            STATUS_REGISTERED: sum(1 for r in self._records if r.status == STATUS_REGISTERED),
            STATUS_FAILED: sum(1 for r in self._records if r.status == STATUS_FAILED),
            STATUS_DEGRADED: sum(1 for r in self._records if r.status == STATUS_DEGRADED),
        }

    @property
    def failures(self) -> list[SubsystemStatus]:
        return [r for r in self._records if r.status == STATUS_FAILED]

    @property
    def degraded(self) -> list[SubsystemStatus]:
        return [r for r in self._records if r.status == STATUS_DEGRADED]

    @property
    def ok(self) -> bool:
        """True only when something registered and nothing failed or degraded.

        An EMPTY report is not healthy: it means the collector was never wired
        in, which is itself the condition this module exists to detect.
        """
        if not self._records:
            return False
        counts = self.counts
        return counts[STATUS_FAILED] == 0 and counts[STATUS_DEGRADED] == 0

    # ---- reporting -----------------------------------------------------

    def summary_line(self) -> str:
        if not self._records:
            return f"{LINE_PREFIX} no subsystems recorded — the health collector was never wired in"

        counts = self.counts
        total = len(self._records)
        parts = [f"{LINE_PREFIX} {counts[STATUS_REGISTERED]} of {total} subsystems registered"]

        if counts[STATUS_FAILED]:
            parts.append("FAILED: " + ", ".join(r.name for r in self.failures))
        if counts[STATUS_DEGRADED]:
            parts.append("DEGRADED: " + ", ".join(r.name for r in self.degraded))
        if self._duplicates:
            parts.append("duplicate registrations: " + ", ".join(self._duplicates))

        return "; ".join(parts)

    def report_lines(self) -> list[str]:
        """One line per subsystem, single format, failures shouting."""
        lines: list[str] = []
        for entry in self._records:
            if entry.status == STATUS_REGISTERED:
                suffix = f" ({entry.detail})" if entry.detail else ""
                lines.append(f"{LINE_PREFIX} {entry.name}: registered{suffix}")
            elif entry.status == STATUS_DEGRADED:
                lines.append(f"{LINE_PREFIX} {entry.name}: DEGRADED — {entry.detail}")
            else:
                error = f"{entry.error_type}: " if entry.error_type else ""
                lines.append(f"{LINE_PREFIX} {entry.name}: FAILED — {error}{entry.detail}")
        return lines

    def print_report(self) -> None:
        """Print per-subsystem lines then the summary.

        The summary goes LAST so it is the final thing in the console, which is
        where a reader actually looks after a wall of Dash startup noise.
        """
        for line in self.report_lines():
            print(line, flush=True)
        print(self.summary_line(), flush=True)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "counts": self.counts,
            "duplicates": self.duplicates,
            "summary": self.summary_line(),
            "subsystems": [entry.to_dict() for entry in self._records],
        }


#: The instance ``Live/app.py`` records into, and that the Settings panel reads.
STARTUP_HEALTH = StartupHealth()
