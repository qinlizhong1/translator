import json

import httpx
import pytest
import respx
from httpx import Response

from tech_article_translator.core.exceptions import ProviderError
from tech_article_translator.providers.deepseek_provider import DeepSeekProvider
from tech_article_translator.providers.glm_provider import GLMProvider


def chat_body(content: str) -> dict:
    return {
        "id": "x", "object": "chat.completion", "created": 0, "model": "m",
        "choices": [{"index": 0, "message": {"role": "assistant", "content": content}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
    }


class TestDeepSeekProvider:
    def test_defaults(self):
        provider = DeepSeekProvider()
        assert provider.config.api_base == "https://api.deepseek.com"
        assert provider.config.model == "deepseek-chat"
        assert provider.name == "deepseek"

    @respx.mock
    async def test_requests_hit_deepseek_host(self):
        route = respx.post("https://api.deepseek.com/chat/completions").mock(
            return_value=Response(200, json=chat_body('{"ok": 1}'))
        )
        provider = DeepSeekProvider(
            DeepSeekProvider.make_config(api_key="sk-t"),
            http_client=httpx.AsyncClient(trust_env=False),
        )
        assert await provider.complete("s", "u") == '{"ok": 1}'
        assert route.called

    def test_missing_key_raises_friendly(self, monkeypatch):
        from tech_article_translator.core import secrets

        monkeypatch.delenv("TAT_DEEPSEEK_API_KEY", raising=False)
        monkeypatch.setattr(secrets, "get_api_key", lambda provider: None)
        from tech_article_translator.providers.factory import build_provider

        with pytest.raises(ProviderError) as exc_info:
            build_provider("deepseek")
        assert "DeepSeek" in str(exc_info.value)


class TestGLMProvider:
    def test_defaults(self):
        provider = GLMProvider()
        assert provider.config.api_base == "https://open.bigmodel.cn/api/paas/v4"
        assert provider.config.model == "glm-4-flash"
        assert provider.name == "glm"

    @respx.mock
    async def test_requests_hit_glm_host(self):
        route = respx.post("https://open.bigmodel.cn/api/paas/v4/chat/completions").mock(
            return_value=Response(200, json=chat_body("hi"))
        )
        provider = GLMProvider(
            GLMProvider.make_config(api_key="k"),
            http_client=httpx.AsyncClient(trust_env=False),
        )
        assert await provider.complete("s", "u", json_mode=False) == "hi"
        assert route.called


class TestFactory:
    def test_all_names(self, monkeypatch):
        from tech_article_translator.core import secrets
        from tech_article_translator.providers.factory import build_provider

        monkeypatch.setattr(secrets, "get_api_key", lambda provider: "sk-x")
        assert build_provider("mock").name == "mock"
        assert build_provider("openai").name == "openai"
        assert build_provider("deepseek").name == "deepseek"
        assert build_provider("glm").name == "glm"

    def test_unknown_name(self):
        # 未知名字现在是"自定义 provider"路径:无 Base URL 时给友好错误而非 ValueError
        from tech_article_translator.core.exceptions import ProviderError
        from tech_article_translator.providers.factory import build_provider

        with pytest.raises(ProviderError, match="Base URL"):
            build_provider("nope")
