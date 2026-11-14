"""DeepSeek provider (OpenAI-compatible, spec 22 deliverable)."""

from tech_article_translator.core.config import ProviderConfig
from tech_article_translator.core import secrets
from tech_article_translator.providers.openai_provider import OpenAIProvider


class DeepSeekProvider(OpenAIProvider):
    name = "deepseek"
    DEFAULTS = {"api_base": "https://api.deepseek.com", "model": "deepseek-chat"}

    def __init__(self, config: ProviderConfig | None = None, http_client=None):
        if config is None:
            config = self.make_config()
        super().__init__(config, http_client=http_client)

    @classmethod
    def make_config(cls, api_key: str | None = None) -> ProviderConfig:
        resolved = api_key or secrets.get_api_key("deepseek")
        if not resolved:
            resolved = "not-configured"  # auth error surfaces on first call
        base = ProviderConfig.from_env("deepseek")
        return base.model_copy(
            update={
                "api_base": base.api_base or cls.DEFAULTS["api_base"],
                "model": base.model or cls.DEFAULTS["model"],
                "api_key": resolved,
            }
        )
