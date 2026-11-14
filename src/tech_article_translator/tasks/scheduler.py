"""Request pacing: enforce a minimum interval between provider calls."""

import time
from typing import Awaitable, Callable


class RateLimiter:
    def __init__(
        self,
        min_interval: float = 0.0,
        clock: Callable[[], float] | None = None,
        sleep: Callable[[float], Awaitable[None]] | None = None,
    ) -> None:
        self.min_interval = min_interval
        self._monotonic = clock or time.monotonic
        self._sleep = sleep or self._default_sleep
        self._last_request: float | None = None

    async def acquire(self) -> None:
        if self.min_interval <= 0:
            self._last_request = self._monotonic()
            return
        now = self._monotonic()
        if self._last_request is not None:
            elapsed = now - self._last_request
            remaining = self.min_interval - elapsed
            if remaining > 0:
                await self._sleep(remaining)
        self._last_request = self._monotonic()

    @staticmethod
    async def _default_sleep(seconds: float) -> None:
        import asyncio

        await asyncio.sleep(seconds)
