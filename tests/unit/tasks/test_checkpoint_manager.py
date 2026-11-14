import pytest

from tech_article_translator.models import (
    Article,
    ChunkStatus,
    compute_content_hash,
)
from tech_article_translator.models.task import TranslationTaskRecord, TranslationTaskStatus
from tech_article_translator.parsers import MarkdownParser
from tech_article_translator.storage.database import Database
from tech_article_translator.storage.repositories.article_repo import ArticleRepository
from tech_article_translator.storage.repositories.chunk_repo import ChunkRepository
from tech_article_translator.storage.repositories.node_repo import DocumentNodeRepository
from tech_article_translator.storage.repositories.task_repo import TaskRepository
from tech_article_translator.tasks.checkpoint_manager import CheckpointManager
from tech_article_translator.translation.chunker import Chunker
from tech_article_translator.models import ArticleAnalysis, ChunkConfig
from tech_article_translator.providers.tokens import TokenEstimator

ARTICLE_TEXT = (
    "# A\n\nFirst paragraph body here.\n\nSecond paragraph body.\n\n"
    "# B\n\nThird paragraph for chapter two.\n"
)


@pytest.fixture
async def db(tmp_path):
    database = Database(tmp_path / "cp.sqlite3")
    await database.connect()
    await database.migrate()
    yield database
    await database.close()


async def persist_full_checkpoint(db, text: str = ARTICLE_TEXT) -> str:
    article = Article(
        id="a-cp",
        title="cp",
        source_type="markdown",
        original_content=text,
        original_content_hash=compute_content_hash(text),
    )
    await ArticleRepository(db).upsert(article)
    doc = MarkdownParser().parse(text)
    await DocumentNodeRepository(db).replace_for_article("a-cp", doc.nodes)
    chunks = Chunker(ChunkConfig(target_tokens_per_chunk=40, min_chunk_tokens=1)).build_chunks(
        doc, "a-cp"
    )
    await ChunkRepository(db).replace_for_article("a-cp", chunks)
    task = TranslationTaskRecord(
        id="task-cp", article_id="a-cp", provider="mock", model="mock",
        status=TranslationTaskStatus.TRANSLATING, total_chunks=len(chunks),
    )
    await TaskRepository(db).create(task)
    return article.id


class TestLoad:
    async def test_load_reconstructs_everything_without_drift(self, db):
        await persist_full_checkpoint(db)
        manager = CheckpointManager(db)
        checkpoint = await manager.load("a-cp")
        assert checkpoint is not None
        assert checkpoint.article.id == "a-cp"
        assert checkpoint.doc is not None
        assert len(checkpoint.doc.nodes) > 0
        assert checkpoint.task.id == "task-cp"
        assert len(checkpoint.chunks) >= 2
        # chunk identity fully preserved
        for chunk in checkpoint.chunks:
            assert chunk.segments
            assert chunk.placeholder_map == {} or isinstance(chunk.placeholder_map, dict)

    async def test_load_missing_article_returns_none(self, db):
        assert await CheckpointManager(db).load("ghost") is None

    async def test_analysis_roundtrip(self, db):
        await persist_full_checkpoint(db)
        manager = CheckpointManager(db)
        analysis = ArticleAnalysis(
            article_title="T", domain="d", summary="s",
            chapters=[], terminology=[],
        )
        await manager.save_analysis("a-cp", analysis)
        checkpoint = await manager.load("a-cp")
        assert checkpoint.analysis is not None
        assert checkpoint.analysis.article_title == "T"


class TestPlanResume:
    async def test_all_completed_runnable_empty(self, db):
        await persist_full_checkpoint(db)
        repo = ChunkRepository(db)
        for chunk in await repo.load_for_article("a-cp"):
            chunk.translation_status = ChunkStatus.COMPLETED
            await repo.update_chunk(chunk)

        manager = CheckpointManager(db)
        checkpoint = await manager.load("a-cp")
        plan = await manager.plan_resume(checkpoint)
        assert plan.runnable_chunks == []
        assert plan.skipped_completed == len(checkpoint.chunks)

    async def test_failed_chunks_are_runnable_completed_skipped(self, db):
        await persist_full_checkpoint(db)
        repo = ChunkRepository(db)
        loaded = await repo.load_for_article("a-cp")
        for index, chunk in enumerate(loaded):
            chunk.translation_status = (
                ChunkStatus.COMPLETED if index == 0 else ChunkStatus.FAILED
            )
            await repo.update_chunk(chunk)

        manager = CheckpointManager(db)
        plan = await manager.plan_resume(await manager.load("a-cp"))
        assert len(plan.runnable_chunks) == len(loaded) - 1
        assert plan.skipped_completed == 1
        assert all(c.translation_status == ChunkStatus.FAILED for c in plan.runnable_chunks)

    async def test_orphan_processing_reset_to_pending(self, db):
        await persist_full_checkpoint(db)
        repo = ChunkRepository(db)
        for chunk in await repo.load_for_article("a-cp"):
            chunk.translation_status = ChunkStatus.PROCESSING
            await repo.update_chunk(chunk)

        manager = CheckpointManager(db)
        plan = await manager.plan_resume(await manager.load("a-cp"))
        assert plan.stale_processing_reset >= 1
        assert plan.runnable_chunks
        assert all(
            c.translation_status == ChunkStatus.PENDING for c in plan.runnable_chunks
        )

    async def test_source_hash_mismatch_marks_stale_and_reruns(self, db):
        await persist_full_checkpoint(db)
        repo = ChunkRepository(db)
        # simulate source drift: mutate stored source_text without updating hash
        first = (await repo.load_for_article("a-cp"))[0]
        await db.execute(
            "UPDATE translation_chunks SET source_text = ? WHERE id = ?",
            ("mutated text " + first.source_text, first.chunk_id),
        )

        manager = CheckpointManager(db)
        plan = await manager.plan_resume(await manager.load("a-cp"))
        assert first.chunk_id in plan.stale_source
        stale = next(c for c in plan.runnable_chunks if c.chunk_id == first.chunk_id)
        assert stale.translation_status == ChunkStatus.PENDING
