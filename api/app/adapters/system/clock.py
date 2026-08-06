"""The real clock. The only place in the application that reads wall time."""

from __future__ import annotations

from datetime import date, datetime


class SystemClock:
    """Implements ClockPort."""

    def today(self) -> date:
        return date.today()

    def now(self) -> datetime:
        return datetime.now()
