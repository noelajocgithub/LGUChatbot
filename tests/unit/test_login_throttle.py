"""Failed-login throttling, on a fake clock so nothing sleeps."""

from __future__ import annotations

import pytest

from app.api.throttle import LoginThrottle


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def throttle(clock: FakeClock) -> LoginThrottle:
    return LoginThrottle(max_failures=3, window_seconds=60, lockout_seconds=120, clock=clock)


class TestLockout:
    def test_an_unseen_client_may_try(self, throttle):
        assert throttle.retry_after("10.0.0.1") is None

    def test_failures_below_the_limit_do_not_lock(self, throttle):
        throttle.record_failure("10.0.0.1")
        throttle.record_failure("10.0.0.1")
        assert throttle.retry_after("10.0.0.1") is None

    def test_the_limit_locks_the_client_out(self, throttle):
        for _ in range(3):
            throttle.record_failure("10.0.0.1")
        assert throttle.retry_after("10.0.0.1") == 120

    def test_the_lockout_is_per_client(self, throttle):
        for _ in range(3):
            throttle.record_failure("10.0.0.1")
        assert throttle.retry_after("10.0.0.2") is None

    def test_the_lockout_expires(self, throttle, clock):
        for _ in range(3):
            throttle.record_failure("10.0.0.1")
        clock.advance(121)
        assert throttle.retry_after("10.0.0.1") is None

    def test_failures_outside_the_window_do_not_accumulate(self, throttle, clock):
        """A typo a month ago must not count towards today's lockout."""
        throttle.record_failure("10.0.0.1")
        throttle.record_failure("10.0.0.1")
        clock.advance(61)
        throttle.record_failure("10.0.0.1")
        assert throttle.retry_after("10.0.0.1") is None

    def test_success_clears_the_count(self, throttle):
        throttle.record_failure("10.0.0.1")
        throttle.record_failure("10.0.0.1")
        throttle.record_success("10.0.0.1")
        throttle.record_failure("10.0.0.1")
        assert throttle.retry_after("10.0.0.1") is None


class TestBookkeeping:
    def test_the_table_is_bounded(self, clock):
        throttle = LoginThrottle(max_failures=3, max_clients=4, clock=clock)
        for index in range(50):
            throttle.record_failure(f"10.0.0.{index}")
        assert len(throttle._clients) <= 4

    def test_a_spray_of_addresses_cannot_clear_a_live_lockout(self, clock):
        """Eviction must prefer unlocked entries, or the limit means nothing."""
        throttle = LoginThrottle(max_failures=3, max_clients=4, clock=clock)
        for _ in range(3):
            throttle.record_failure("10.0.0.1")
        for index in range(100, 140):
            throttle.record_failure(f"10.0.0.{index}")
        assert throttle.retry_after("10.0.0.1") is not None
