"""Task orchestration with immediate per-chunk persistence (spec 10.3).

Every chunk terminal state hits SQLite before the next chunk starts;
crash between chunks loses nothing completed.
"""

import asyncio
import logging
import uuid
from datetime import UTC, datetime

from tech_article_translator.core.config import EngineConfig
from tech_article_translator.models import ChunkConfig
from tech_article_translator.core.exceptions import TranslationAppError
from tech_article_translator.models import (
    Article,
    ArticleAnalysis,
    ChunkStatus,
    NodeTranslationStatus,
    ParsedDocument,
    TranslationChunk,
)
from tech_article_translator.models.task import (
    TranslationTaskRecord,
    TranslationTaskStatus,
)
from tech_article_translator.providers.base import BaseLLMProvider
from tech_article_translator.storage.database import Database
from tech_article_translator.storage.repositories.article_repo import ArticleRepository
from tech_article_translator.storage.repositories.chunk_repo import ChunkRepository
from tech_article_translator.storage.repositories.history_repo import HistoryRepository
from tech_article_translator.storage.repositories.node_repo import DocumentNodeRepository
from tech_article_translator.storage.repositories.task_repo import TaskRepository
from tech_article_translator.tasks.checkpoint_manager import (
    CheckpointManager,
    ResumePlan,
)
from tech_article_translator.translation.analyzer import ArticleAnalyzer
from tech_article_translator.translation.translation_engine import (
    ChunkOutcome,
    EngineResult,
    TranslationEngine,
)
from tech_article_translator.translation.terminology_manager import (
    TerminologyManager,
    overlay_analysis_terms,
)

logger = logging.getLogger("tech_article_translator.tasks.manager")


class TranslationTaskManager:
    def __init__(
        self,
        provider: BaseLLMProvider,
        db: Database,
        terminology_manager: TerminologyManager,
        provider_name: str = "mock",
        model_name: str = "mock",
        chunk_config: ChunkConfig | None = None,
        engine_config: EngineConfig | None = None,
    ) -> None:
        self.provider = provider
        self.db = db
        self.terminology = terminology_manager
        # 必传:空默认值曾让 GUI 825 条库中术语静默失效(第五轮体检实证)
        self.provider_name = provider_name
        self.model_name = model_name
        self.chunk_config = chunk_config or ChunkConfig()
        self.engine_config = engine_config or EngineConfig()
        self.articles = ArticleRepository(db)
        self.nodes = DocumentNodeRepository(db)
        self.chunks = ChunkRepository(db)
        self.tasks = TaskRepository(db)
        self.history = HistoryRepository(db)
        self.checkpoints = CheckpointManager(db)
        self.last_task: TranslationTaskRecord | None = None

    async def start(
        self,
        article: Article,
        doc: ParsedDocument,
        analysis: ArticleAnalysis | None = None,
        task_id: str | None = None,
        cancel_event: asyncio.Event | None = None,
        progress_callback=None,
    ) -> EngineResult:
        task = TranslationTaskRecord(
            id=task_id or f"task-{uuid.uuid4().hex[:12]}",
            article_id=article.id,
            provider=self.provider_name,
            model=self.model_name,
            status=TranslationTaskStatus.CREATED,
            style=self.engine_config.style,
        )
        self.last_task = task
        await self.articles.upsert(article)
        await self.nodes.replace_for_article(article.id, doc.nodes)
        await self.tasks.create(task)

        if analysis is None:
            await self._set_status(task, TranslationTaskStatus.ANALYZING)
            analyzer = ArticleAnalyzer(provider=self.provider)
            try:
                analysis = await analyzer.analyze(doc)
            except TranslationAppError as error:
                # 分析只是上下文增强:降级为无摘要翻译(与 --no-db 路径、
                # 润色管理器一致),不让整个任务失败
                logger.warning("analysis failed, translating without context: %s", error)
                analysis = ArticleAnalysis(article_title=article.title, summary="")
            await self.checkpoints.save_analysis(article.id, analysis)
        else:
            await self.checkpoints.save_analysis(article.id, analysis)

        await self._set_status(task, TranslationTaskStatus.READY)
        try:
            chunks = TranslationEngine(
                provider=self.provider,
                terminology=self.terminology,
                chunk_config=self.chunk_config,
                engine_config=self.engine_config,
            ).chunker.build_chunks(doc, article.id)
            await self.chunks.replace_for_article(article.id, chunks)
            task.total_chunks = len(chunks)
            await self._set_status(task, TranslationTaskStatus.TRANSLATING)

            return await self._execute(
                task, doc, chunks, analysis, previous_context_seed="",
                cancel_event=cancel_event, progress_callback=progress_callback,
            )
        except Exception as error:
            task.status = TranslationTaskStatus.FAILED
            task.error_message = f"{type(error).__name__}:{error}"[:500]
            await self.tasks.update(task)
            raise

    async def resume(
        self,
        article_id: str,
        cancel_event: asyncio.Event | None = None,
        progress_callback=None,
    ) -> EngineResult:
        checkpoint = await self.checkpoints.load(article_id)
        if checkpoint is None:
            raise TranslationAppError(f"no checkpoint found for article {article_id}")
        plan: ResumePlan = await self.checkpoints.plan_resume(checkpoint)
        task = checkpoint.task
        self.last_task = task
        task.status = TranslationTaskStatus.TRANSLATING
        task.error_message = None
        await self.tasks.update(task)

        seed = ""
        last_completed = next(
            (
                c
                for c in reversed(checkpoint.chunks)
                if c.translation_status == ChunkStatus.COMPLETED
            ),
            None,
        )
        if last_completed is not None and last_completed.translated_result:
            seed = "\n".join(
                t.translated_text
                for t in last_completed.translated_result.translations
            )[-self.chunk_config.context_summary_chars:]

        return await self._execute(
            task, checkpoint.doc, plan.runnable_chunks, checkpoint.analysis,
            previous_context_seed=seed, cancel_event=cancel_event,
            progress_callback=progress_callback,
        )

    async def cancel(self, task_id: str) -> None:
        task = await self.tasks.get(task_id)
        if task is None:
            return
        task.status = TranslationTaskStatus.CANCELLED
        await self.tasks.update(task)

    async def _execute(
        self,
        task: TranslationTaskRecord,
        doc: ParsedDocument,
        chunks: list[TranslationChunk],
        analysis: ArticleAnalysis | None,
        previous_context_seed: str,
        cancel_event: asyncio.Event | None,
        progress_callback=None,
    ) -> EngineResult:
        prior_translations = {
            n.node_id: n.translated_content
            for n in await self.nodes.load_for_article(task.article_id)
        }
        task.total_chunks = task.total_chunks or len(chunks)
        # counters are NOT reset here: they are recomputed from the database
        # at each persist, and a resume with zero runnable chunks must keep
        # the already-correct persisted counters.

        engine = TranslationEngine(
            provider=self.provider,
            terminology=overlay_analysis_terms(self.terminology, analysis),
            chunk_config=self.chunk_config,
            engine_config=self._style_resolved_config(analysis),
        )

        async def on_chunk_done(chunk: TranslationChunk, outcome: ChunkOutcome) -> None:
            await self._persist_chunk(task, doc, chunk, outcome, prior_translations)
            if progress_callback is not None:
                progress_callback(chunk, outcome)

        result = await engine.translate_existing_chunks(
            doc,
            chunks,
            analysis,
            previous_context_seed=previous_context_seed,
            on_chunk_done=on_chunk_done,
            cancel_event=cancel_event,
        )

        if result.aborted_reason == "cancelled":
            task.status = TranslationTaskStatus.CANCELLED
        elif result.aborted_reason is not None:
            task.status = TranslationTaskStatus.FAILED
            task.error_message = f"aborted:{result.aborted_reason}"
        elif result.failed_nodes > 0 or any(
            o.status == ChunkStatus.FAILED for o in result.outcomes
        ):
            task.status = TranslationTaskStatus.FAILED
        else:
            task.status = TranslationTaskStatus.COMPLETED
        task.completed_at = datetime.now(UTC).isoformat()
        await self.tasks.update(task)
        await self.articles.update_status(
            task.article_id, task.status.value
        )
        logger.info(
            "task %s finished: status=%s completed=%d/%d aborted=%s",
            task.id, task.status.value, task.completed_chunks,
            task.total_chunks, result.aborted_reason,
        )
        return result

    async def _persist_chunk(
        self,
        task: TranslationTaskRecord,
        doc: ParsedDocument,
        chunk: TranslationChunk,
        outcome: ChunkOutcome,
        prior_translations: dict[str, str | None],
    ) -> None:
        chunk.retry_count = outcome.attempts
        chunk.error_message = "; ".join(outcome.issues)[:500] or None
        await self.chunks.update_chunk(chunk)

        updates = []
        for node in doc.nodes:
            if node.node_id in chunk.source_node_ids or any(
                node.parent_id == source_id for source_id in chunk.source_node_ids
            ):
                if not node.is_translatable or node.is_manually_edited:
                    continue
                if node.translated_content is not None:
                    prior = prior_translations.get(node.node_id)
                    if prior is not None and prior != node.translated_content:
                        await self.history.record(
                            task.article_id, node.node_id, prior,
                            node.translated_content, source="engine",
                        )
                    updates.append(
                        {
                            "node_id": node.node_id,
                            "translated_content": node.translated_content,
                            "status": node.translation_status,
                        }
                    )
        if updates:
            await self.nodes.update_many_translation(task.article_id, updates)

        # counters recomputed from the database: the source of truth across
        # resume boundaries (runnable subset excludes already-done chunks)
        row = await self.db.fetch_one(
            "SELECT"
            " SUM(CASE WHEN status = 'completed' THEN 1 ELSE 0 END) AS completed,"
            " SUM(CASE WHEN status = 'failed' THEN 1 ELSE 0 END) AS failed,"
            " COUNT(*) AS total"
            " FROM translation_chunks WHERE article_id = ?",
            (task.article_id,),
        )
        task.completed_chunks = row["completed"] or 0
        task.failed_chunks = row["failed"] or 0
        task.total_chunks = row["total"] or task.total_chunks
        task.progress = (
            task.completed_chunks / task.total_chunks if task.total_chunks else 0.0
        )
        await self.tasks.update(task)
        logger.info(
            "task %s chunk %s persisted: %s (attempt %d)",
            task.id, chunk.chunk_id, outcome.status.value, outcome.attempts,
        )

    def _style_resolved_config(self, analysis: ArticleAnalysis | None):
        """style="auto" 时按分析建议的风格翻译;显式选择不受影响。"""
        if self.engine_config.style != "auto":
            return self.engine_config
        suggested = (analysis.translation_style if analysis else "") or ""
        if suggested in ("professional", "natural", "faithful", "popular"):
            return self.engine_config.model_copy(update={"style": suggested})
        return self.engine_config.model_copy(update={"style": "professional"})

    async def _set_status(self, task: TranslationTaskRecord, status: TranslationTaskStatus) -> None:
        task.status = status
        if status == TranslationTaskStatus.TRANSLATING and not task.started_at:
            task.started_at = datetime.now(UTC).isoformat()
        await self.tasks.update(task)
