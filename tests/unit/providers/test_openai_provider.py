import json

import httpx
import pytest
import respx
from httpx import Response

from tech_article_translator.core.config import ProviderConfig
from tech_article_translator.core.exceptions import ProviderError, ProviderErrorKind
from tech_article_translator.providers.openai_provider import OpenAIProvider

CONFIG = ProviderConfig(
    name="openai",
    model="gpt-4o-mini",
    api_key="sk-test",
    api_base="http://test.local/v1",
    timeout=5.0,
    extra_params={"temperature": 0.2},
)

URL = "http://test.local/v1/chat/completions"


def make_provider() -> OpenAIProvider:
    # trust_env=False: bypass macOS system proxy so respx intercepts traffic
    return OpenAIProvider(CONFIG, http_client=httpx.AsyncClient(trust_env=False))


def chat_body(content: str, finish_reason: str = "stop") -> dict:
    return {
        "id": "chatcmpl-1",
        "object": "chat.completion",
        "created": 0,
        "model": "gpt-4o-mini",
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": content},
                "finish_reason": finish_reason,
            }
        ],
        "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
    }


@respx.mock
async def test_success_returns_content_and_json_mode_flag():
    route = respx.post(URL).mock(return_value=Response(200, json=chat_body('{"ok": true}')))
    provider = make_provider()
    assert await provider.complete("sys", "usr") == '{"ok": true}'
    body = json.loads(route.calls.last.request.content)
    assert body["response_format"] == {"type": "json_object"}
    assert body["model"] == "gpt-4o-mini"
    assert body["temperature"] == 0.2  # extra_params passthrough


@respx.mock
async def test_json_mode_disabled_omits_response_format():
    route = respx.post(URL).mock(return_value=Response(200, json=chat_body("plain")))
    provider = make_provider()
    assert await provider.complete("s", "u", json_mode=False) == "plain"
    body = json.loads(route.calls.last.request.content)
    assert "response_format" not in body


@respx.mock
async def test_auth_error_maps_to_auth():
    respx.post(URL).mock(
        return_value=Response(
            401,
            json={"error": {"message": "Incorrect API key", "type": "invalid_request_error"}},
        )
    )
    provider = make_provider()
    with pytest.raises(ProviderError) as exc_info:
        await provider.complete("s", "u")
    assert exc_info.value.kind == ProviderErrorKind.AUTH


@respx.mock
async def test_rate_limit_maps_with_retry_after():
    respx.post(URL).mock(
        return_value=Response(
            429,
            headers={"retry-after": "7"},
            json={"error": {"message": "Rate limit reached", "type": "requests"}},
        )
    )
    provider = make_provider()
    with pytest.raises(ProviderError) as exc_info:
        await provider.complete("s", "u")
    assert exc_info.value.kind == ProviderErrorKind.RATE_LIMIT
    assert exc_info.value.retry_after == 7.0


@respx.mock
async def test_truncated_output_detected():
    respx.post(URL).mock(return_value=Response(200, json=chat_body('{"par', "length")))
    provider = make_provider()
    with pytest.raises(ProviderError) as exc_info:
        await provider.complete("s", "u")
    assert exc_info.value.kind == ProviderErrorKind.OUTPUT_TRUNCATED


@respx.mock
async def test_timeout_maps_to_timeout():
    respx.post(URL).mock(side_effect=httpx.ReadTimeout("timed out"))
    provider = make_provider()
    with pytest.raises(ProviderError) as exc_info:
        await provider.complete("s", "u")
    assert exc_info.value.kind == ProviderErrorKind.TIMEOUT


@respx.mock
async def test_network_error_maps_to_network():
    respx.post(URL).mock(side_effect=httpx.ConnectError("connection refused"))
    provider = make_provider()
    with pytest.raises(ProviderError) as exc_info:
        await provider.complete("s", "u")
    assert exc_info.value.kind == ProviderErrorKind.NETWORK


@respx.mock
async def test_context_overflow_bad_request_detected():
    respx.post(URL).mock(
        return_value=Response(
            400,
            json={
                "error": {
                    "message": "This model's maximum context length is 8192 tokens",
                    "type": "invalid_request_error",
                }
            },
        )
    )
    provider = make_provider()
    with pytest.raises(ProviderError) as exc_info:
        await provider.complete("s", "u")
    assert exc_info.value.kind == ProviderErrorKind.CONTEXT_OVERFLOW


@respx.mock
async def test_semantic_methods_delegate_to_complete():
    respx.post(URL).mock(return_value=Response(200, json=chat_body('{"x": 1}')))
    provider = make_provider()
    assert await provider.translate("s", "u") == '{"x": 1}'
    assert await provider.analyze_article("分析", "u") == '{"x": 1}'
    assert await provider.summarize_context("s", "u") == '{"x": 1}'
    assert await provider.check_translation("s", "u") == '{"x": 1}'


@respx.mock
@pytest.mark.parametrize(
    "status,hint",
    [
        (402, "余额不足"),
        (403, "无权限"),
        (404, "不存在"),
    ],
)
async def test_account_level_client_errors_abort_as_auth(status, hint):
    """402/403/404 是账户/模型级错误:重试永远不会成功,必须按 AUTH 中止
    整个任务,并给用户可读的中文原因(而不是 unknown 重试 3 次)。"""
    respx.post(URL).mock(
        return_value=Response(
            status,
            json={"error": {"message": f"HTTP {status}", "type": "client_error"}},
        )
    )
    provider = make_provider()
    with pytest.raises(ProviderError) as exc_info:
        await provider.complete("s", "u")
    assert exc_info.value.kind == ProviderErrorKind.AUTH
    assert hint in str(exc_info.value)
