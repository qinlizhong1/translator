"""Single place that turns a provider name into a configured provider."""

from tech_article_translator.providers.base import BaseLLMProvider


def build_provider(name: str) -> BaseLLMProvider:
    from tech_article_translator.core import secrets
    from tech_article_translator.core.config import ProviderConfig
    from tech_article_translator.providers.mock_provider import MockProvider
    from tech_article_translator.providers.openai_provider import OpenAIProvider

    if name == "mock":
        return MockProvider()
    if name == "deepseek":
        from tech_article_translator.core.exceptions import ProviderError, ProviderErrorKind
        from tech_article_translator.providers.deepseek_provider import DeepSeekProvider

        if not secrets.get_api_key("deepseek"):
            raise ProviderError(
                ProviderErrorKind.AUTH,
                "未配置 DeepSeek API Key:config set-key deepseek 或环境变量 TAT_DEEPSEEK_API_KEY",
            )
        return DeepSeekProvider()
    if name == "glm":
        from tech_article_translator.core.exceptions import ProviderError, ProviderErrorKind
        from tech_article_translator.providers.glm_provider import GLMProvider

        if not secrets.get_api_key("glm"):
            raise ProviderError(
                ProviderErrorKind.AUTH,
                "未配置 GLM API Key:config set-key glm 或环境变量 TAT_GLM_API_KEY",
            )
        return GLMProvider()
    if name == "openai":
        config = ProviderConfig.from_env("openai")
        if not config.api_key:
            config = config.model_copy(update={"api_key": secrets.get_api_key("openai")})
        if not config.api_key:
            from tech_article_translator.core.exceptions import ProviderError, ProviderErrorKind

            raise ProviderError(
                ProviderErrorKind.AUTH,
                "未配置 OpenAI API Key:config set-key openai 或环境变量 TAT_OPENAI_API_KEY",
            )
        return OpenAIProvider(config)
    raise ValueError(f"unknown provider: {name}")
