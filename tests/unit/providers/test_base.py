import pytest

from tech_article_translator.core.config import ProviderConfig
from tech_article_translator.core.exceptions import ProviderError, ProviderErrorKind
from tech_article_translator.providers.base import BaseLLMProvider


class TestProviderError:
    def test_kinds_exist(self):
        for kind in (
            ProviderErrorKind.AUTH,
            ProviderErrorKind.RATE_LIMIT,
            ProviderErrorKind.CONTEXT_OVERFLOW,
            ProviderErrorKind.OUTPUT_TRUNCATED,
            ProviderErrorKind.INVALID_RESPONSE,
            ProviderErrorKind.NETWORK,
            ProviderErrorKind.TIMEOUT,
            ProviderErrorKind.UNKNOWN,
        ):
            assert isinstance(kind.value, str)

    def test_error_carries_kind_and_retry_after(self):
        error = ProviderError(ProviderErrorKind.RATE_LIMIT, retry_after=7.0)
        assert error.kind == ProviderErrorKind.RATE_LIMIT
        assert error.retry_after == 7.0


class TestProviderConfig:
    def test_defaults(self):
        config = ProviderConfig(name="openai", model="gpt-4o-mini")
        assert config.api_base is None
        assert config.api_key is None
        assert config.max_output_tokens == 8192
        assert config.timeout == 120.0
        assert config.max_retries == 3
        assert config.concurrency == 1
        assert config.extra_params == {}

    def test_from_env_reads_key_and_base(self, monkeypatch):
        monkeypatch.setenv("TAT_OPENAI_API_KEY", "sk-test")
        monkeypatch.setenv("TAT_OPENAI_BASE_URL", "https://api.example.com/v1")
        monkeypatch.setenv("TAT_OPENAI_MODEL", "gpt-x")
        config = ProviderConfig.from_env("openai")
        assert config.api_key == "sk-test"
        assert config.api_base == "https://api.example.com/v1"
        assert config.model == "gpt-x"

    def test_default_model_per_name(self):
        config = ProviderConfig.from_env("openai")
        assert config.model == "gpt-4o-mini"


class TestBaseProvider:
    def test_cannot_instantiate_abstract(self):
        with pytest.raises(TypeError):
            BaseLLMProvider(ProviderConfig(name="x", model="m"))

    def test_estimate_tokens_default(self):
        class Minimal(BaseLLMProvider):
            async def complete(self, system, user, json_mode=True):
                return ""

            async def translate(self, system, user):
                return ""

            async def analyze_article(self, system, user):
                return ""

            async def summarize_context(self, system, user):
                return ""

            async def check_translation(self, system, user):
                return ""

        provider = Minimal(ProviderConfig(name="x", model="m"))
        assert provider.estimate_tokens("a" * 400) == 100
