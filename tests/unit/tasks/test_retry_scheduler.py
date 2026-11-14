import asyncio

from tech_article_translator.core.exceptions import ProviderError, ProviderErrorKind
from tech_article_translator.tasks.retry_manager import RetryPolicy
from tech_article_translator.tasks.scheduler import RateLimiter


def error(kind, retry_after=None):
    return ProviderError(kind, "msg", retry_after=retry_after)


class TestRetryPolicy:
    def make(self, max_attempts=3, base=2.0):
        return RetryPolicy(max_attempts=max_attempts, backoff_base=base)

    def test_auth_aborts(self):
        decision = self.make().decide(error(ProviderErrorKind.AUTH), attempt=1)
        assert decision.action == "abort"

    def test_context_overflow_aborts(self):
        decision = self.make().decide(error(ProviderErrorKind.CONTEXT_OVERFLOW), attempt=1)
        assert decision.action == "abort"

    def test_rate_limit_uses_retry_after(self):
        decision = self.make().decide(
            error(ProviderErrorKind.RATE_LIMIT, retry_after=9.0), attempt=1
        )
        assert decision.action == "retry"
        assert decision.sleep_seconds == 9.0

    def test_rate_limit_without_retry_after_backs_off(self):
        decision = self.make(base=2.0).decide(
            error(ProviderErrorKind.RATE_LIMIT), attempt=2
        )
        assert decision.action == "retry"
        assert decision.sleep_seconds == 2.0 * 2 ** 1  # base * 2^(attempt-1)

    def test_output_truncated_retries_once_then_fails(self):
        policy = self.make(max_attempts=3)
        first = policy.decide(error(ProviderErrorKind.OUTPUT_TRUNCATED), attempt=1)
        assert first.action == "retry"
        second = policy.decide(error(ProviderErrorKind.OUTPUT_TRUNCATED), attempt=2)
        assert second.action == "fail"

    def test_transient_errors_back_off(self):
        for kind in (
            ProviderErrorKind.NETWORK,
            ProviderErrorKind.TIMEOUT,
            ProviderErrorKind.INVALID_RESPONSE,
        ):
            decision = self.make(base=1.5).decide(error(kind), attempt=2)
            assert decision.action == "retry"
            assert decision.sleep_seconds == 1.5 * 2

    def test_attempts_exhausted_fails(self):
        policy = self.make(max_attempts=2)
        assert policy.decide(error(ProviderErrorKind.NETWORK), attempt=2).action == "fail"

    def test_apply_issues_without_error_retry_then_fail(self):
        policy = self.make(max_attempts=2)
        assert policy.decide(None, attempt=1, had_issues=True).action == "retry"
        assert policy.decide(None, attempt=2, had_issues=True).action == "fail"
        assert policy.decide(None, attempt=1, had_issues=False).action == "proceed"


class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def monotonic(self) -> float:
        return self.now


class TestRateLimiter:
    def make_limiter(self, interval: float):
        sleeps: list[float] = []
        clock = FakeClock()

        async def fake_sleep(seconds):
            sleeps.append(seconds)
            clock.now += seconds

        limiter = RateLimiter(min_interval=interval, clock=clock.monotonic, sleep=fake_sleep)
        return limiter, sleeps, clock

    async def test_first_acquire_no_wait(self):
        limiter, sleeps, _ = self.make_limiter(5.0)
        await limiter.acquire()
        assert sleeps == []

    async def test_second_acquire_waits_remaining_interval(self):
        limiter, sleeps, clock = self.make_limiter(5.0)
        await limiter.acquire()
        clock.now += 1.0  # 1 second passes
        await limiter.acquire()
        assert len(sleeps) == 1
        assert 3.9 <= sleeps[0] <= 4.1  # ~interval minus elapsed

    async def test_enough_time_passed_no_wait(self):
        limiter, sleeps, clock = self.make_limiter(5.0)
        await limiter.acquire()
        clock.now += 6.0
        await limiter.acquire()
        assert sleeps == []

    async def test_zero_interval_never_sleeps(self):
        limiter, sleeps, _ = self.make_limiter(0.0)
        await limiter.acquire()
        await limiter.acquire()
        assert sleeps == []
