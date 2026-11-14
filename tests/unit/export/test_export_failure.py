"""Spec 十八-17/18: export failures surface, never crash or fake success."""

import pytest

from tech_article_translator.export import MarkdownExporter
from tech_article_translator.models import NodeTranslationStatus
from tech_article_translator.parsers import MarkdownParser

DOC = "# T\n\nBody paragraph.\n"


def completed_doc():
    doc = MarkdownParser().parse(DOC)
    for node in doc.nodes:
        if node.is_translatable:
            node.translated_content = "【MOCK】" + node.raw
            node.translation_status = NodeTranslationStatus.COMPLETED
    return doc


def test_disk_write_failure_blocks_output_and_reports(tmp_path, monkeypatch):
    from pathlib import Path

    def broken_write(self, *args, **kwargs):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(Path, "write_text", broken_write)
    with pytest.raises(OSError):
        MarkdownExporter().export(completed_doc(), tmp_path)
    # 不产出半成品文章文件
    assert not (tmp_path / "article.zh-CN.md").exists()


@pytest.mark.parametrize("code", [500, 502, 503])
async def test_server_error_maps_to_unknown(code):
    import httpx

    from tech_article_translator.core.config import ProviderConfig
    from tech_article_translator.core.exceptions import ProviderError, ProviderErrorKind
    from tech_article_translator.providers.openai_provider import OpenAIProvider

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            code, json={"error": {"message": "boom", "type": "server_error"}}
        )

    config = ProviderConfig(
        name="openai", model="m", api_key="k",
        api_base="http://test.local/v1", timeout=5.0,
    )
    provider = OpenAIProvider(
        config,
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler), trust_env=False),
    )
    with pytest.raises(ProviderError) as exc_info:
        await provider.complete("s", "u")
    assert exc_info.value.kind == ProviderErrorKind.UNKNOWN


async def test_unknown_error_engine_fails_after_retries():
    from tech_article_translator.core.config import EngineConfig
    from tech_article_translator.core.exceptions import ProviderError, ProviderErrorKind
    from tech_article_translator.models import ChunkConfig
    from tech_article_translator.providers.mock_provider import MockProvider
    from tech_article_translator.translation.terminology_manager import TerminologyManager
    from tech_article_translator.translation.translation_engine import TranslationEngine

    class ServerDeadProvider(MockProvider):
        async def translate(self, system, user):
            raise ProviderError(ProviderErrorKind.UNKNOWN, "Error code: 500")

    engine = TranslationEngine(
        provider=ServerDeadProvider(),
        terminology=TerminologyManager(),
        chunk_config=ChunkConfig(),
        engine_config=EngineConfig(max_attempts=2, retry_backoff_base=0.0),
    )
    from tech_article_translator.parsers import MarkdownParser

    doc = MarkdownParser().parse("# T\n\nBody.\n")
    result = await engine.translate_document(doc, None)
    assert result.failed_nodes > 0
    assert any(
        "unknown" in issue
        for outcome in result.outcomes
        for issue in outcome.issues
    )
