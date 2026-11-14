"""Tests for final-review fixes: analysis=None tolerance and partial-apply revert."""

import json

from tech_article_translator.core.config import EngineConfig
from tech_article_translator.models import (
    ArticleAnalysis,
    ChunkConfig,
    ChunkStatus,
    NodeTranslationStatus,
)
from tech_article_translator.parsers import MarkdownParser
from tech_article_translator.providers.mock_provider import MockProvider
from tech_article_translator.translation.translation_engine import TranslationEngine
from tech_article_translator.translation.terminology_manager import TerminologyManager


async def test_engine_tolerates_none_analysis():
    engine = TranslationEngine(
        provider=MockProvider(),
        terminology=TerminologyManager(),
        chunk_config=ChunkConfig(target_tokens_per_chunk=2800),
        engine_config=EngineConfig(),
    )
    doc = MarkdownParser().parse("# T\n\nSome text here.\n")
    result = await engine.translate_document(doc, None)
    assert result.aborted_reason is None
    assert result.failed_nodes == 0


class DamagedPlaceholderProvider(MockProvider):
    """Returns valid JSON coverage but drops a placeholder in one segment."""

    def __init__(self, target_segment_id: str):
        super().__init__()
        self.target_segment_id = target_segment_id

    async def translate(self, system, user):
        raw = await super().translate(system, user)
        data = json.loads(raw)
        for item in data["translations"]:
            if item["segment_id"] == self.target_segment_id:
                item["translated_text"] = "模型弄丢了占位符的内容"
        return json.dumps(data, ensure_ascii=False)


async def test_failed_chunk_partial_writes_are_reverted(monkeypatch):
    doc = MarkdownParser().parse(
        "# T\n\nLead paragraph.\n\n- item one\n- item two\n"
    )
    paragraph = [n for n in doc.nodes if "Lead paragraph" in n.raw][0]

    from tech_article_translator.core.exceptions import BlockStructureError

    def broken_rebuild(self, container_raw, items, translations):
        raise BlockStructureError("injected failure")

    monkeypatch.setattr(
        "tech_article_translator.translation.translation_engine.ListCodec.rebuild",
        broken_rebuild,
    )

    engine = TranslationEngine(
        provider=MockProvider(),
        terminology=TerminologyManager(),
        chunk_config=ChunkConfig(target_tokens_per_chunk=2800),
        engine_config=EngineConfig(max_attempts=1),
    )
    result = await engine.translate_document(doc, ArticleAnalysis(article_title="t"))
    assert result.outcomes[0].status == ChunkStatus.FAILED
    # the paragraph WAS written before the list rebuild failed — must be reverted
    assert paragraph.translated_content is None
    assert paragraph.translation_status == NodeTranslationStatus.FAILED
