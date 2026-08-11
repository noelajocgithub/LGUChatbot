"""The one module that reads wall time.

Everything else takes a ``ClockPort``, which is why temporal reasoning is
testable with plain function calls. This asserts only that the real clock
satisfies that port and returns present-tense values — nothing more can be
asserted about the wall clock without pinning it, which is the point.
"""

from __future__ import annotations

from datetime import date, datetime

from app.adapters.system.clock import SystemClock
from app.testing.fakes import FixedClock


class TestSystemClock:
    def test_today_is_a_date_and_now_is_a_datetime(self):
        clock = SystemClock()

        assert type(clock.today()) is date
        assert type(clock.now()) is datetime

    def test_today_agrees_with_now(self):
        clock = SystemClock()
        now = clock.now()

        assert abs((clock.today() - now.date()).days) <= 1  # midnight rollover

    def test_it_is_interchangeable_with_the_fake_used_everywhere_else(self):
        fake = FixedClock(date(2026, 8, 11))

        for clock in (SystemClock(), fake):
            assert isinstance(clock.today(), date)
            assert isinstance(clock.now(), datetime)
