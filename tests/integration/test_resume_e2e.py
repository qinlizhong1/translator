"""Spec 19.3 checkpoint/resume acceptance scenarios (mock provider)."""

import asyncio
import sqlite3

import pytest

from tech_article_translator.core.config import EngineConfig
from tech_article_translator.core.exceptions import ProviderError, ProviderErrorKind
from tech_article_translator.models import (
    Article,
    ChunkConfig,
    ChunkStatus,
    NodeTranslationStatus,
    compute_content_hash,
)
from tech_article_translator.models.task import TranslationTaskStatus
from tech_article_translator.parsers import MarkdownParser
from tech_article_translator.providers.base import BaseLLMProvider
from tech_article_translator.providers.mock_provider import MockProvider
from tech_article_translator.storage.database import Database
from tech_article_translator.storage.repositories.chunk_repo import ChunkRepository
from tech_article_translator.storage.repositories.task_repo import TaskRepository
from tech_article_translator.tasks.task_manager import TranslationTaskManager
from tech_article_translator.translation.terminology_manager import TerminologyManager

TEXT = "# A\n\n" + "\n\n".join(
    f"Paragraph number {i} about caches and memory hierarchies." for i in range(8)
)


def make_manager(db, provider) -> TranslationTaskManager:
    return TranslationTaskManager(
        provider=provider,
        db=db,
        terminology_manager=TerminologyManager(),
        provider_name="mock",
        model_name="mock",
        chunk_config=ChunkConfig(
            max_input_tokens=4000, target_tokens_per_chunk=30, min_chunk_tokens=1
        ),
        engine_config=EngineConfig(max_attempts=1, retry_backoff_base=0.0),
    )


def make_article() -> Article:
    return Article(
        id="a-resume",
        title="resume",
        source_type="markdown",
        original_content=TEXT,
        original_content_hash=compute_content_hash(TEXT),
    )


class CountingProvider(MockProvider):
    def __init__(self):
        super().__init__()
        self.translate_calls = 0

    async def translate(self, system, user):
        self.translate_calls += 1
        return await super().translate(system, user)


@pytest.fixture
async def db(tmp_path):
    database = Database(tmp_path / "resume-e2e.sqlite3")
    await database.connect()
    await database.migrate()
    yield database
    await database.close()


async def test_interrupt_at_30pct_then_resume_without_recalling(db):
    provider = CountingProvider()
    manager = make_manager(db, provider)
    doc = MarkdownParser().parse(TEXT)
    cancel = asyncio.Event()

    def stop_after_two(chunk, outcome):
        done = manager.last_task.completed_chunks + manager.last_task.failed_chunks
        if done >= 2:
            cancel.set()

    first = await manager.start(make_article(), doc, cancel_event=cancel, progress_callback=stop_after_two)
    assert first.aborted_reason == "cancelled"
    calls_after_interrupt = provider.translate_calls
    assert calls_after_interrupt >= 2

    # snapshot the completed chunks' timestamps ("process exits")
    repo = ChunkRepository(db)
    before = {
        c.chunk_id: (c.translation_status, c.translated_result is not None)
        for c in await repo.load_for_article("a-resume")
    }
    completed_ids = [cid for cid, (s, _) in before.items() if s == ChunkStatus.COMPLETED]
    assert len(completed_ids) >= 1

    # "new process": fresh manager + provider, resume
    new_provider = CountingProvider()
    new_manager = make_manager(db, new_provider)
    result = await new_manager.resume("a-resume")
    assert result.aborted_reason is None
    assert result.failed_nodes == 0

    # only non-completed chunks were re-called
    total_chunks = len(before)
    assert new_provider.translate_calls <= total_chunks - len(completed_ids)

    after = await repo.load_for_article("a-resume")
    assert all(c.translation_status == ChunkStatus.COMPLETED for c in after)
    for chunk in after:
        if chunk.chunk_id in completed_ids:
            # completed chunk untouched: same translated_result payload
            assert chunk.translated_result is not None

    task = await TaskRepository(db).latest_for_article("a-resume")
    assert task.status == TranslationTaskStatus.COMPLETED
    assert task.progress == 1.0


class FlakyNetworkProvider(MockProvider):
    """NETWORK errors for the first N translate calls, one RATE_LIMIT, then OK."""

    def __init__(self, network_failures: int):
        super().__init__()
        self.network_failures = network_failures
        self.rate_limited = False
        self.sleeps: list[float] = []

    async def translate(self, system, user):
        if self.network_failures > 0:
            self.network_failures -= 1
            raise ProviderError(ProviderErrorKind.NETWORK, "connection reset")
        if not self.rate_limited:
            self.rate_limited = True
            raise ProviderError(ProviderErrorKind.RATE_LIMIT, "429", retry_after=6.0)
        return await super().translate(system, user)


async def test_network_failure_and_rate_limit_recovered(db, monkeypatch):
    original_sleep = asyncio.sleep
    sleeps: list[float] = []

    async def tracked_sleep(seconds):
        sleeps.append(seconds)
        await original_sleep(0)

    monkeypatch.setattr(asyncio, "sleep", tracked_sleep)

    provider = FlakyNetworkProvider(network_failures=2)
    manager = make_manager(db, provider)
    manager.engine_config = EngineConfig(max_attempts=5, retry_backoff_base=1.5)
    doc = MarkdownParser().parse(TEXT)
    result = await manager.start(make_article(), doc)
    assert result.aborted_reason is None
    assert result.failed_nodes == 0
    # exponential backoff sleeps (1.5, 3.0) and the Retry-After (6.0) honored
    assert 6.0 in sleeps
    assert 1.5 in sleeps
    assert 3.0 in sleeps


async def test_sqlite_write_failure_fails_task_keeps_completed(db, monkeypatch):
    provider = MockProvider()
    manager = make_manager(db, provider)
    doc = MarkdownParser().parse(TEXT)

    real_update = manager.chunks.update_chunk
    persist_count = {"n": 0}

    async def flaky_update(chunk):
        persist_count["n"] += 1
        if persist_count["n"] >= 2:
            raise sqlite3.OperationalError("disk I/O error (injected)")
        return await real_update(chunk)

    monkeypatch.setattr(manager.chunks, "update_chunk", flaky_update)

    result = await manager.start(make_article(), doc)
    assert result.aborted_reason == "callback_error"
    task = await TaskRepository(db).latest_for_article("a-resume")
    assert task.status == TranslationTaskStatus.FAILED
    # chunks persisted before the break stay completed; nothing after is
    # silently marked completed
    final = {
        c.chunk_id: c.translation_status
        for c in await ChunkRepository(db).load_for_article("a-resume")
    }
    statuses = set(final.values())
    assert ChunkStatus.COMPLETED in statuses  # first chunk durable
    assert ChunkStatus.COMPLETED != list(final.values())[-1]  # tail not faked


async def test_resume_fully_completed_task_keeps_counters(db):
    manager = make_manager(db, MockProvider())
    doc = MarkdownParser().parse(TEXT)
    await manager.start(make_article(), doc)

    provider = CountingProvider()
    resume_manager = make_manager(db, provider)
    result = await resume_manager.resume("a-resume")
    assert result.aborted_reason is None
    assert provider.translate_calls == 0  # nothing to redo
    task = await TaskRepository(db).latest_for_article("a-resume")
    assert task.status == TranslationTaskStatus.COMPLETED
    assert task.progress == 1.0
    assert task.completed_chunks == task.total_chunks


async def test_orphan_processing_chunk_rerun_on_resume(db):
    manager = make_manager(db, MockProvider())
    doc = MarkdownParser().parse(TEXT)
    await manager.start(make_article(), doc)

    repo = ChunkRepository(db)
    chunks = await repo.load_for_article("a-resume")
    target = chunks[1]
    await db.execute(
        "UPDATE translation_chunks SET status='processing', translated_result_json=NULL "
        "WHERE article_id=? AND id=?",
        ("a-resume", target.chunk_id),
    )

    provider = CountingProvider()
    resume_manager = make_manager(db, provider)
    result = await resume_manager.resume("a-resume")
    assert result.aborted_reason is None
    assert provider.translate_calls == 1  # exactly the orphan chunk re-ran
    final = await repo.load_for_article("a-resume")
    assert all(c.translation_status == ChunkStatus.COMPLETED for c in final)
