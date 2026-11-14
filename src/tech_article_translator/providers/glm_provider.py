"""Zhipu GLM provider (OpenAI-compatible, spec 22 deliverable)."""

from tech_article_translator.core.config import ProviderConfig
from tech_article_translator.core import secrets
from tech_article_translator.providers.openai_provider import OpenAIProvider


class GLMProvider(OpenAIProvider):
    name = "glm"
    DEFAULTS = {"api_base": "https://open.bigmodel.cn/api/paas/v4", "model": "glm-4-flash"}

    def __init__(self, config: ProviderConfig | None = None, http_client=None):
        if config is None:
            config = self.make_config()
        super().__init__(config, http_client=http_client)

    @classmethod
    def make_config(cls, api_key: str | None = None) -> ProviderConfig:
        resolved = api_key or secrets.get_api_key("glm")
        if not resolved:
            resolved = "not-configured"  # auth error surfaces on first call
        base = ProviderConfig.from_env("glm")
        return base.model_copy(
            update={
                "api_base": base.api_base or cls.DEFAULTS["api_base"],
                "model": base.model or cls.DEFAULTS["model"],
                "api_key": resolved,
            }
        )
