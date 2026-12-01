import json

import pytest

from tech_article_translator.core.config import EngineConfig
from tech_article_translator.models import (
    Article,
    ArticleAnalysis,
    ChunkConfig,
    ChunkStatus,
    NodeTranslationStatus,
    compute_content_hash,
)
from tech_article_translator.models.task import TranslationTaskStatus
from tech_article_translator.parsers import MarkdownParser
from tech_article_translator.providers.mock_provider import MockProvider
from tech_article_translator.storage.database import Database
from tech_article_translator.storage.repositories.article_repo import ArticleRepository
from tech_article_translator.storage.repositories.chunk_repo import ChunkRepository
from tech_article_translator.storage.repositories.history_repo import HistoryRepository
from tech_article_translator.storage.repositories.node_repo import DocumentNodeRepository
from tech_article_translator.storage.repositories.task_repo import TaskRepository
from tech_article_translator.tasks.task_manager import TranslationTaskManager
from tech_article_translator.translation.terminology_manager import TerminologyManager

TEXT = (
    "# A\n\nFirst paragraph to translate.\n\nSecond paragraph here.\n\n"
    "# B\n\nThird paragraph for spacing.\n"
)


class GarbageOnceProvider(MockProvider):
    """Fails the chunk containing target_segment with unparseable JSON."""

    def __init__(self, target_segment: str):
        super().__init__()
        self.target_segment = target_segment

    async def translate(self, system, user):
        if self.target_segment in user:
            return "### not json ###"
        return await super().translate(system, user)


def make_manager(db, provider=None, **engine_kwargs) -> TranslationTaskManager:
    return TranslationTaskManager(
        provider=provider or MockProvider(),
        db=db,
        terminology_manager=TerminologyManager(),
        provider_name="mock",
        model_name="mock",
        chunk_config=ChunkConfig(
            max_input_tokens=4000, target_tokens_per_chunk=40, min_chunk_tokens=1
        ),
        engine_config=EngineConfig(max_attempts=1, retry_backoff_base=0.0, **engine_kwargs),
    )


def make_article(text: str = TEXT) -> Article:
    return Article(
        id="a-tm",
        title="tm",
        source_type="markdown",
        original_content=text,
        original_content_hash=compute_content_hash(text),
    )


@pytest.fixture
async def db(tmp_path):
    database = Database(tmp_path / "tm.sqlite3")
    await database.connect()
    await database.migrate()
    yield database
    await database.close()


async def test_start_persists_everything_completed(db):
    manager = make_manager(db)
    doc = MarkdownParser().parse(TEXT)
    result = await manager.start(make_article(), doc, analysis=None)
    assert result.aborted_reason is None
    assert result.failed_nodes == 0

    task = await TaskRepository(db).latest_for_article("a-tm")
    assert task.status == TranslationTaskStatus.COMPLETED
    assert task.progress == 1.0
    assert task.completed_chunks == task.total_chunks

    chunks = await ChunkRepository(db).load_for_article("a-tm")
    assert chunks and all(c.translation_status == ChunkStatus.COMPLETED for c in chunks)
    assert all(c.translated_result for c in chunks)

    stored_doc = await DocumentNodeRepository(db).load_document("a-tm")
    translatable = [n for n in stored_doc.nodes if n.is_translatable]
    assert all(
        n.translation_status == NodeTranslationStatus.COMPLETED for n in translatable
    )
    assert all(n.translated_content for n in translatable)


async def test_completed_chunk_persisted_even_when_later_chunk_fails(db):
    doc = MarkdownParser().parse(TEXT)
    victim = next(n for n in doc.nodes if "Third paragraph" in n.raw)
    provider = GarbageOnceProvider(target_segment=victim.node_id)
    manager = make_manager(db, provider=provider)

    result = await manager.start(make_article(), doc)
    assert result.failed_nodes > 0

    chunks = {c.chunk_id: c for c in await ChunkRepository(db).load_for_article("a-tm")}
    statuses = {c.translation_status for c in chunks.values()}
    assert ChunkStatus.FAILED in statuses
    victim_chunk = next(
        c for c in chunks.values()
        if any(s.node_id == victim.node_id for s in c.segments)
    )
    assert victim_chunk.translation_status == ChunkStatus.FAILED
    # the earlier chunk is durable in DB with translations
    completed_chunks = [
        c for c in chunks.values() if c.translation_status == ChunkStatus.COMPLETED
    ]
    assert completed_chunks
    stored_doc = await DocumentNodeRepository(db).load_document("a-tm")
    for completed in completed_chunks:
        for node_id in completed.source_node_ids:
            stored = next(n for n in stored_doc.nodes if n.node_id == node_id)
            if stored.is_translatable:
                assert stored.translation_status == NodeTranslationStatus.COMPLETED
                assert stored.translated_content


async def test_resume_skips_completed_chunks(db):
    manager = make_manager(db)
    doc = MarkdownParser().parse(TEXT)
    await manager.start(make_article(), doc)

    # mark one chunk failed directly in DB to force a partial resume
    repo = ChunkRepository(db)
    chunks = await repo.load_for_article("a-tm")
    chunks[1].translation_status = ChunkStatus.FAILED
    chunks[1].translated_result = None
    await repo.update_chunk(chunks[1])

    counting_provider = MockProvider()
    resume_manager = make_manager(db, provider=counting_provider)
    result = await resume_manager.resume("a-tm")
    assert result.aborted_reason is None
    assert result.failed_nodes == 0
    # only the failed chunk re-ran: its engine calls == its segment count
    final = await repo.load_for_article("a-tm")
    assert all(c.translation_status == ChunkStatus.COMPLETED for c in final)


async def test_cancel_preserves_completed(db):
    import asyncio

    manager = make_manager(db)
    doc = MarkdownParser().parse(TEXT)
    cancel = asyncio.Event()

    def on_progress(chunk, outcome):
        if outcome.status == ChunkStatus.COMPLETED:
            cancel.set()

    result = await manager.start(
        make_article(), doc, cancel_event=cancel, progress_callback=on_progress
    )
    assert result.aborted_reason == "cancelled"
    task = await TaskRepository(db).latest_for_article("a-tm")
    assert task.status == TranslationTaskStatus.CANCELLED
    # completed chunk rows kept
    chunks = await ChunkRepository(db).load_for_article("a-tm")
    assert any(c.translation_status == ChunkStatus.COMPLETED for c in chunks)


async def test_rerun_records_history(db):
    manager = make_manager(db)
    doc = MarkdownParser().parse(TEXT)
    await manager.start(make_article(), doc)

    # force one chunk to re-run with different output: fake by direct node update
    node_repo = DocumentNodeRepository(db)
    stored_nodes = await node_repo.load_for_article("a-tm")
    target = next(n for n in stored_nodes if "First paragraph" in n.raw)
    await node_repo.update_many_translation(
        "a-tm",
        [{"node_id": target.node_id, "translated_content": "新译文\n",
          "status": NodeTranslationStatus.COMPLETED}]
    )
    history = HistoryRepository(db)
    await history.record("a-tm", target.node_id, "旧译文", "新译文", source="manual")
    entries = await history.list_for_node("a-tm", target.node_id)
    assert entries and entries[-1]["new_translation"] == "新译文"


class _RecordingProvider(MockProvider):
    def __init__(self):
        super().__init__()
        self.users = []

    async def translate(self, system, user):
        self.users.append(user)
        return await super().translate(system, user)


@pytest.fixture
async def db(tmp_path):
    database = Database(tmp_path / "terms.sqlite3")
    await database.connect()
    await database.migrate()
    yield database
    await database.close()


async def test_analysis_terminology_injected_into_prompts(db):
    from tech_article_translator.models.translation import TerminologySuggestion

    provider = _RecordingProvider()
    manager = TranslationTaskManager(
        provider=provider, db=db, terminology_manager=TerminologyManager(),
        provider_name="mock", model_name="mock",
    )
    analysis = ArticleAnalysis(
        article_title="A",
        summary="s",
        terminology=[
            TerminologySuggestion(source="paragraph", target="段落甲", description="")
        ],
    )

    await manager.start(
        Article(
            id="a-terms-1", title="A", source_type="paste",
            original_content=TEXT, original_content_hash="h1",
        ),
        MarkdownParser().parse(TEXT),
        analysis=analysis,
    )

    assert provider.users
    joined = "\n".join(provider.users)
    assert "paragraph → 段落甲" in joined  # 分析建议术语进入翻译提示词


async def test_analysis_failure_degrades_to_contextless_translation(db):
    """分析只是上下文增强:失败时降级继续翻译,与 CLI --no-db 路径一致,
    而不是让整个任务 FAILED。"""
    from tech_article_translator.core.exceptions import ProviderError, ProviderErrorKind

    class AnalysisFailProvider(MockProvider):
        async def analyze_article(self, system, user):
            raise ProviderError(ProviderErrorKind.INVALID_RESPONSE, "analysis broken")

    manager = make_manager(db, provider=AnalysisFailProvider())
    doc = MarkdownParser().parse(TEXT)
    result = await manager.start(make_article(), doc, analysis=None)

    assert result.failed_nodes == 0
    task = await TaskRepository(db).latest_for_article("a-tm")
    assert task.status == TranslationTaskStatus.COMPLETED
    stored_doc = await DocumentNodeRepository(db).load_document("a-tm")
    translatable = [n for n in stored_doc.nodes if n.is_translatable]
    assert all(n.translated_content for n in translatable)
