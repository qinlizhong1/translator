"""Checkpoint restore: rebuild in-memory state from SQLite and plan a resume.

Resume rules (spec 10.3): completed chunks whose source is unchanged are
never re-translated; orphan PROCESSING rows reset to PENDING; source drift
(hashed) forces a chunk re-run.
"""

import logging
from dataclasses import dataclass, field

from tech_article_translator.models import (
    Article,
    ArticleAnalysis,
    ChunkStatus,
    ParsedDocument,
    TranslationChunk,
)
from tech_article_translator.models.task import TranslationTaskRecord
from tech_article_translator.storage.database import Database
from tech_article_translator.storage.repositories.article_repo import ArticleRepository
from tech_article_translator.storage.repositories.chunk_repo import (
    ChunkRepository,
    source_hash,
)
from tech_article_translator.storage.repositories.node_repo import DocumentNodeRepository
from tech_article_translator.storage.repositories.settings_repo import SettingsRepository
from tech_article_translator.storage.repositories.task_repo import TaskRepository

logger = logging.getLogger("tech_article_translator.tasks.checkpoint")


@dataclass
class Checkpoint:
    article: Article
    doc: ParsedDocument
    chunks: list[TranslationChunk]
    task: TranslationTaskRecord
    analysis: ArticleAnalysis | None = None


@dataclass
class ResumePlan:
    runnable_chunks: list[TranslationChunk] = field(default_factory=list)
    skipped_completed: int = 0
    stale_processing_reset: int = 0
    stale_source: list[str] = field(default_factory=list)


class CheckpointManager:
    def __init__(self, db: Database) -> None:
        self.db = db
        self.articles = ArticleRepository(db)
        self.nodes = DocumentNodeRepository(db)
        self.chunks = ChunkRepository(db)
        self.tasks = TaskRepository(db)
        self.settings = SettingsRepository(db)

    async def load(self, article_id: str) -> Checkpoint | None:
        article = await self.articles.get(article_id)
        if article is None:
            return None
        doc = await self.nodes.load_document(article_id)
        if doc is None:
            return None
        chunks = await self.chunks.load_for_article(article_id)
        task = await self.tasks.latest_for_article(article_id)
        if task is None:
            task = TranslationTaskRecord(
                id=f"task-{article_id}", article_id=article_id,
                provider="unknown", model="unknown",
            )
        analysis = await self.load_analysis(article_id)
        return Checkpoint(
            article=article, doc=doc, chunks=chunks, task=task, analysis=analysis
        )

    async def load_analysis(self, article_id: str) -> ArticleAnalysis | None:
        payload = await self.settings.get(f"analysis:{article_id}")
        if not payload:
            return None
        try:
            return ArticleAnalysis.model_validate(payload)
        except Exception as error:
            logger.warning("stored analysis for %s invalid, ignoring: %s", article_id, error)
            return None

    async def save_analysis(self, article_id: str, analysis: ArticleAnalysis) -> None:
        await self.settings.set(
            f"analysis:{article_id}", json_safe(analysis.model_dump())
        )

    async def plan_resume(self, checkpoint: Checkpoint) -> ResumePlan:
        plan = ResumePlan()
        plan.stale_processing_reset = await self.chunks.reset_stale_processing(
            checkpoint.article.id
        )
        if plan.stale_processing_reset:
            checkpoint.chunks = await self.chunks.load_for_article(checkpoint.article.id)

        for chunk in checkpoint.chunks:
            current_hash = source_hash(chunk.source_text)
            hash_stale = bool(chunk.source_hash) and chunk.source_hash != current_hash
            if hash_stale:
                plan.stale_source.append(chunk.chunk_id)
                chunk.translation_status = ChunkStatus.PENDING
                await self.chunks.update_chunk(chunk)

            if chunk.translation_status == ChunkStatus.COMPLETED and not hash_stale:
                plan.skipped_completed += 1
                continue
            if chunk.translation_status not in (
                ChunkStatus.PENDING,
                ChunkStatus.FAILED,
                ChunkStatus.RETRYING,
            ):
                chunk.translation_status = ChunkStatus.PENDING
            plan.runnable_chunks.append(chunk)

        logger.info(
            "resume plan for %s: runnable=%d skipped=%d stale_reset=%d stale_source=%d",
            checkpoint.article.id, len(plan.runnable_chunks), plan.skipped_completed,
            plan.stale_processing_reset, len(plan.stale_source),
        )
        return plan


def json_safe(payload: dict) -> dict:
    import json

    return json.loads(json.dumps(payload, ensure_ascii=False, default=str))
