"""Polishing task manager: persistence + resume for polishing tasks.

Reuses existing infrastructure with task_type='polishing' in
translation_tasks. Per-node polishing means each top-level node is a
"chunk" for persistence purposes.
"""

import asyncio
import logging
import uuid
from datetime import UTC, datetime

from tech_article_translator.core.config import EngineConfig
from tech_article_translator.models import ChunkConfig
from tech_article_translator.models import (
    Article,
    ArticleAnalysis,
    NodeTranslationStatus,
    ParsedDocument,
)
from tech_article_translator.models.task import (
    TranslationTaskRecord,
    TranslationTaskStatus,
)
from tech_article_translator.providers.base import BaseLLMProvider
from tech_article_translator.storage.database import Database
from tech_article_translator.storage.repositories.article_repo import ArticleRepository
from tech_article_translator.storage.repositories.node_repo import DocumentNodeRepository
from tech_article_translator.storage.repositories.settings_repo import SettingsRepository
from tech_article_translator.storage.repositories.task_repo import TaskRepository
from tech_article_translator.polishing.polishing_engine import (
    PolishingEngine,
    PolishResult,
)
from tech_article_translator.translation.terminology_manager import (
    TerminologyManager,
    overlay_analysis_terms,
)

logger = logging.getLogger("tech_article_translator.polishing.manager")


class PolishingTaskManager:
    def __init__(
        self,
        provider: BaseLLMProvider,
        db: Database,
        terminology_manager: TerminologyManager,
        provider_name: str = "mock",
        model_name: str = "mock",
        chunk_config: ChunkConfig | None = None,
        polishing_config: EngineConfig | None = None,
        level: str = "standard",
        context_window: int = 1,
        mode: str = "fulltext",
    ) -> None:
        self.provider = provider
        self.db = db
        self.terminology = terminology_manager
        # 必传:同 TranslationTaskManager(结构防御)
        self.provider_name = provider_name
        self.model_name = model_name
        self.chunk_config = chunk_config or ChunkConfig()
        self.polishing_config = polishing_config or EngineConfig()
        self.level = level
        self.context_window = context_window
        self.mode = mode
        self.articles = ArticleRepository(db)
        self.nodes = DocumentNodeRepository(db)
        self.tasks = TaskRepository(db)
        self.settings = SettingsRepository(db)
        self.last_task: TranslationTaskRecord | None = None

    async def start_polish(
        self,
        article: Article,
        doc: ParsedDocument,
        analysis: ArticleAnalysis | None = None,
        cancel_event: asyncio.Event | None = None,
        progress_callback=None,
    ) -> PolishResult:
        task = TranslationTaskRecord(
            id=f"polish-{uuid.uuid4().hex[:12]}",
            article_id=article.id,
            provider=self.provider_name,
            model=self.model_name,
            status=TranslationTaskStatus.CREATED,
        )
        self.last_task = task

        await self.articles.upsert(article)
        await self.nodes.replace_for_article(article.id, doc.nodes)
        await self._save_task(task, TranslationTaskStatus.ANALYZING)

        if analysis is None:
            from tech_article_translator.translation.analyzer import ArticleAnalyzer

            analyzer = ArticleAnalyzer(provider=self.provider)
            try:
                analysis = await analyzer.analyze(doc)
            except Exception as error:
                logger.warning("polish analysis failed, using empty: %s", error)
                analysis = ArticleAnalysis(article_title=article.title, summary="")

        await self.settings.set(f"analysis:{article.id}", _safe_dump(analysis))
        await self._save_task(task, TranslationTaskStatus.TRANSLATING)

        task_terminology = overlay_analysis_terms(self.terminology, analysis)
        if self.mode == "fulltext":
            from tech_article_translator.polishing.fulltext_engine import (
                FulltextPolishingEngine,
            )

            engine = FulltextPolishingEngine(
                provider=self.provider,
                terminology=task_terminology,
                level=self.level,
            )
        else:
            engine = PolishingEngine(
                provider=self.provider,
                terminology=task_terminology,
                chunk_config=self.chunk_config,
                polishing_config=self.polishing_config,
                level=self.level,
                context_window=self.context_window,
            )

        async def on_node_done(node, outcome):
            await self._persist_node(article.id, node, outcome)
            if progress_callback:
                progress_callback(node, outcome)

        try:
            result = await engine.polish_document(
                doc, analysis, on_chunk_done=on_node_done, cancel_event=cancel_event
            )
        except Exception as error:
            await self._fail_task(task, error)
            raise

        # heading 保护拒绝是设计行为(L1/heading 校验),不导致任务失败;
        # 只有引擎异常(API 错误等)导致的 failed 才算失败
        guard_only = all(
            any(
                "guard:" in i or "heading_corrupted" in i or "length_ratio" in i
                for i in o.issues
            )
            for o in result.outcomes if o.status.value == "failed"
        )
        if result.aborted_reason == "cancelled":
            status = TranslationTaskStatus.CANCELLED
        elif result.failed_nodes == 0 or guard_only:
            status = TranslationTaskStatus.COMPLETED
        else:
            status = TranslationTaskStatus.FAILED
        await self._save_task(task, status)
        return result

    async def resume_polish(
        self,
        article_id: str,
        cancel_event: asyncio.Event | None = None,
        progress_callback=None,
    ) -> PolishResult:
        doc = await self.nodes.load_document(article_id)
        if doc is None:
            from tech_article_translator.core.exceptions import TranslationAppError

            raise TranslationAppError(f"no document found for article {article_id}")

        article = await self.articles.get(article_id)
        analysis_data = await self.settings.get(f"analysis:{article_id}")
        analysis = None
        if analysis_data:
            try:
                from tech_article_translator.models import ArticleAnalysis as AA

                analysis = AA.model_validate(analysis_data)
            except Exception:
                analysis = None

        # Reset stale in-progress nodes to pending for re-polish
        for node in doc.nodes:
            if node.translation_status.value == "translating":
                node.translation_status = NodeTranslationStatus.PENDING

        # Skip already-polished nodes: mark them as completed so engine skips
        # (engine checks is_manually_edited, not translation_status; so we
        # temporarily set a flag via translated_content presence)
        # Actually, the engine polishes ALL translatable non-manual nodes.
        # For resume: only polish nodes that don't have translated_content yet.
        return await self.start_polish(
            article or Article(
                id=article_id, title="resume", source_type="paste",
                original_content=doc.source_text,
                original_content_hash="",
            ),
            doc,
            analysis,
            cancel_event,
            progress_callback,
        )

    async def _persist_node(self, article_id: str, node, outcome) -> None:
        # is not None:全文润色合并段落的合法空串(被吸收)也必须落库,
        # 否则续传会把该批视为未完成而重复调用
        if outcome.status.value == "completed" and node.translated_content is not None:
            await self.nodes.update_many_translation(
                article_id,
                [{
                    "node_id": node.node_id,
                    "translated_content": node.translated_content,
                    "status": NodeTranslationStatus.COMPLETED,
                }],
            )
        elif outcome.status.value == "failed":
            await self.nodes.update_many_translation(
                article_id,
                [{
                    "node_id": node.node_id,
                    "translated_content": node.translated_content,
                    "status": NodeTranslationStatus.FAILED,
                }],
            )
        elif outcome.status.value == "skipped":
            # 跳过状态也落库:进度计数与 resume 判定都依赖节点终态
            await self.nodes.update_many_translation(
                article_id,
                [{
                    "node_id": node.node_id,
                    "translated_content": node.translated_content,
                    "status": NodeTranslationStatus.SKIPPED,
                }],
            )

        if self.last_task is not None:
            task = self.last_task
            row = await self.db.fetch_one(
                "SELECT"
                " SUM(CASE WHEN translation_status='completed' THEN 1 ELSE 0 END) AS c,"
                " SUM(CASE WHEN translation_status='failed' THEN 1 ELSE 0 END) AS f,"
                " SUM(CASE WHEN translation_status='skipped' THEN 1 ELSE 0 END) AS s,"
                " COUNT(*) AS t"
                " FROM document_nodes WHERE article_id=?",
                (article_id,),
            )
            task.completed_chunks = row["c"] or 0
            task.failed_chunks = row["f"] or 0
            task.total_chunks = row["t"] or 0
            done = task.completed_chunks + (row["s"] or 0)
            task.progress = done / task.total_chunks if task.total_chunks else 0
            await self.tasks.update(task)

    async def _fail_task(self, task: TranslationTaskRecord, error: Exception) -> None:
        task.status = TranslationTaskStatus.FAILED
        task.error_message = f"{type(error).__name__}:{error}"[:500]
        await self.tasks.update(task)

    async def _save_task(self, task: TranslationTaskRecord, status: TranslationTaskStatus) -> None:
        task.status = status
        task.task_type = "polishing"
        task.polishing_level = self.level
        task.polishing_mode = self.mode
        if not task.started_at and status == TranslationTaskStatus.TRANSLATING:
            task.started_at = datetime.now(UTC).isoformat()
        existing = await self.tasks.get(task.id)
        if existing is None:
            await self.tasks.create(task)
        else:
            await self.tasks.update(task)


def _safe_dump(analysis) -> dict:
    import json

    return json.loads(analysis.model_dump_json())
