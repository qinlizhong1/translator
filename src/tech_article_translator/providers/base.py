"""Abstract provider interface (spec 9.1).

Business code depends on this interface only; concrete providers must not
be imported outside the providers package and the CLI wiring.
"""

from abc import ABC, abstractmethod

from tech_article_translator.core.config import ProviderConfig
from tech_article_translator.providers.tokens import TokenEstimator


class BaseLLMProvider(ABC):
    name: str = "base"

    def __init__(self, config: ProviderConfig) -> None:
        self.config = config
        self._estimator = TokenEstimator()

    @abstractmethod
    async def complete(self, system: str, user: str, *, json_mode: bool = True) -> str:
        """Run one chat completion and return raw assistant text."""

    @abstractmethod
    async def translate(self, system: str, user: str) -> str:
        """Translate a chunk (prompts built by PromptManager)."""

    @abstractmethod
    async def analyze_article(self, system: str, user: str) -> str:
        """Analyze an article or chapter, returns JSON text."""

    @abstractmethod
    async def summarize_context(self, system: str, user: str) -> str:
        """Summarize previous context, returns plain text."""

    @abstractmethod
    async def check_translation(self, system: str, user: str) -> str:
        """Semantic quality check, returns JSON text."""

    def estimate_tokens(self, text: str) -> int:
        return self._estimator.estimate(text)
