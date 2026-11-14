import asyncio

from tech_article_translator.core.config import EngineConfig
from tech_article_translator.models import (
    ArticleAnalysis,
    ChunkConfig,
    ChunkStatus,
    NodeType,
)
from tech_article_translator.parsers import MarkdownParser
from tech_article_translator.providers.mock_provider import MockProvider
from tech_article_translator.translation.chunker import Chunker
from tech_article_translator.translation.terminology_manager import TerminologyManager
from tech_article_translator.translation.translation_engine import TranslationEngine

DOC_TEXT = (
    "# C1\n\nParagraph one about caches.\n\nParagraph two about memory.\n\n"
    "# C2\n\nParagraph three about threads.\n"
)

ANALYSIS = ArticleAnalysis(article_title="T", summary="s")


def make_engine(provider=None, **engine_kwargs) -> TranslationEngine:
    return TranslationEngine(
        provider=provider or MockProvider(),
        terminology=TerminologyManager(),
        chunk_config=ChunkConfig(
            max_input_tokens=4000, target_tokens_per_chunk=25, min_chunk_tokens=1
        ),
        engine_config=EngineConfig(max_attempts=1, **engine_kwargs),
    )


async def test_callback_receives_each_terminal_outcome():
    engine = make_engine()
    doc = MarkdownParser().parse(DOC_TEXT)
    seen = []

    async def on_done(chunk, outcome):
        seen.append((chunk.chunk_id, outcome.status, chunk.translation_status))

    result = await engine.translate_document(doc, ANALYSIS, on_chunk_done=on_done)
    assert result.failed_nodes == 0
    assert len(seen) >= 2
    for chunk_id, outcome_status, chunk_status in seen:
        assert outcome_status == ChunkStatus.COMPLETED
        assert chunk_status == ChunkStatus.COMPLETED


async def test_callback_error_aborts_and_preserves_completed():
    engine = make_engine()
    doc = MarkdownParser().parse(DOC_TEXT)

    async def on_done(chunk, outcome):
        if outcome.status == ChunkStatus.COMPLETED:
            raise RuntimeError("database exploded")

    result = await engine.translate_document(doc, ANALYSIS, on_chunk_done=on_done)
    assert result.aborted_reason == "callback_error"
    # the completed chunk's nodes keep their translations
    completed = [
        n for n in doc.nodes if n.translation_status.value == "completed"
    ]
    assert completed and all(n.translated_content for n in completed)


async def test_translate_existing_chunks_skips_chunker(monkeypatch):
    engine = make_engine()
    doc = MarkdownParser().parse(DOC_TEXT)
    chunks = Chunker(engine.chunk_config, engine.estimator).build_chunks(doc, "a")
    assert len(chunks) >= 2

    called = []

    def fail_build(*args, **kwargs):
        called.append(True)
        raise AssertionError("Chunker.build_chunks must not be called")

    monkeypatch.setattr(
        "tech_article_translator.translation.translation_engine.Chunker.build_chunks",
        fail_build,
    )
    result = await engine.translate_existing_chunks(doc, chunks, ANALYSIS)
    assert result.failed_nodes == 0
    assert not called
    # provided chunks carry statuses now
    assert all(c.translation_status == ChunkStatus.COMPLETED for c in chunks)


async def test_cancel_event_marks_remaining_cancelled():
    engine = make_engine()
    doc = MarkdownParser().parse(DOC_TEXT)
    cancel = asyncio.Event()

    async def on_done(chunk, outcome):
        if outcome.status == ChunkStatus.COMPLETED:
            cancel.set()

    result = await engine.translate_document(
        doc, ANALYSIS, on_chunk_done=on_done, cancel_event=cancel
    )
    assert result.aborted_reason == "cancelled"
    statuses = [o.status for o in result.outcomes]
    assert ChunkStatus.COMPLETED in statuses
    assert ChunkStatus.CANCELLED in statuses
    # completed nodes keep translations
    completed = [n for n in doc.nodes if n.translation_status.value == "completed"]
    assert completed and all(n.translated_content for n in completed)


async def test_existing_chunks_seed_context():
    engine = make_engine()
    doc = MarkdownParser().parse(DOC_TEXT)
    chunks = Chunker(engine.chunk_config, engine.estimator).build_chunks(doc, "a")
    result = await engine.translate_existing_chunks(
        doc, chunks, ANALYSIS, previous_context_seed="前文摘要：缓存。"
    )
    assert result.failed_nodes == 0
    assert chunks[0].previous_context == "前文摘要：缓存。"
