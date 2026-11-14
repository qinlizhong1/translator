"""Centralized retry decisions (spec 10.4).

Every provider error maps to exactly one action: retry (with sleep),
abort (whole document), or fail (this chunk). The engine asks the policy
instead of encoding the ladder inline.
"""

from dataclasses import dataclass

from tech_article_translator.core.exceptions import ProviderError, ProviderErrorKind


@dataclass
class RetryDecision:
    action: str  # "retry" | "abort" | "fail" | "proceed"
    sleep_seconds: float = 0.0
    reason: str = ""


_FATAL_KINDS = {ProviderErrorKind.AUTH, ProviderErrorKind.CONTEXT_OVERFLOW}


class RetryPolicy:
    def __init__(self, max_attempts: int = 3, backoff_base: float = 2.0) -> None:
        self.max_attempts = max(1, max_attempts)
        self.backoff_base = backoff_base

    def decide(
        self,
        error: ProviderError | None,
        attempt: int,
        had_issues: bool = False,
    ) -> RetryDecision:
        if error is None:
            if not had_issues:
                return RetryDecision("proceed")
            if attempt >= self.max_attempts:
                return RetryDecision("fail", reason="apply_issues_exhausted")
            return RetryDecision("retry", self._backoff(attempt), "apply_issues")

        kind = error.kind
        if kind in _FATAL_KINDS:
            return RetryDecision("abort", reason=kind.value)
        if attempt >= self.max_attempts:
            return RetryDecision("fail", reason=f"{kind.value}_exhausted")
        if kind == ProviderErrorKind.RATE_LIMIT:
            sleep = error.retry_after if error.retry_after else self._backoff(attempt)
            return RetryDecision("retry", sleep, kind.value)
        if kind == ProviderErrorKind.OUTPUT_TRUNCATED and attempt >= 2:
            return RetryDecision("fail", reason="output_truncated_twice")
        return RetryDecision("retry", self._backoff(attempt), kind.value)

    def _backoff(self, attempt: int) -> float:
        return self.backoff_base * (2 ** (attempt - 1))
