"""DeepSeek end-to-end live smoke (skipped without a key).

Run: TAT_DEEPSEEK_API_KEY=sk-... uv run pytest -m live tests/live/test_deepseek_e2e.py
"""

import os

import pytest

pytestmark = pytest.mark.live

pytest.importorskip("pytest_asyncio")


@pytest.fixture
def deepseek_key() -> str:
    key = os.environ.get("TAT_DEEPSEEK_API_KEY")
    if not key:
        pytest.skip("TAT_DEEPSEEK_API_KEY not set")
    return key


async def test_translate_small_document_end_to_end(deepseek_key, tmp_path):
    from tech_article_translator.core.config import EngineConfig
    from tech_article_translator.models import ChunkConfig
    from tech_article_translator.parsers import MarkdownParser
    from tech_article_translator.providers.deepseek_provider import DeepSeekProvider
    from tech_article_translator.translation.reassembler import reassemble
    from tech_article_translator.translation.terminology_manager import TerminologyManager
    from tech_article_translator.translation.translation_engine import TranslationEngine

    text = (
        "# Cache Lines\n\n"
        "A cache line is typically 64 bytes. The `cache controller` loads it fully.\n\n"
        "```python\nline = memory[addr:addr+64]\n```\n"
    )
    provider = DeepSeekProvider()
    engine = TranslationEngine(
        provider=provider,
        terminology=TerminologyManager(),
        chunk_config=ChunkConfig(),
        engine_config=EngineConfig(style="professional"),
    )
    doc = MarkdownParser().parse(text)
    result = await engine.translate_document(doc, None)
    assert result.aborted_reason is None
    assert result.failed_nodes == 0

    output = reassemble(doc)
    assert "缓存" in output
    assert "line = memory[addr:addr+64]" in output  # 代码逐字节保留
    assert "# " in output  # 标题结构保留
