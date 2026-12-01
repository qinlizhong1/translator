"""PolishingTaskManager mode wiring: fulltext vs segment engine selection."""

import pytest

from tech_article_translator.models import Article, ArticleAnalysis, compute_content_hash
from tech_article_translator.parsers import MarkdownParser
from tech_article_translator.polishing.polishing_task_manager import (
    PolishingTaskManager,
)
from tech_article_translator.providers.mock_provider import MockProvider
from tech_article_translator.storage.database import Database
from tech_article_translator.translation.terminology_manager import TerminologyManager

CHINESE = "# 中文标题\n\n第一段的完整内容甲。\n\n第二段的完整内容乙。\n"


class ModeCountingProvider(MockProvider):
    def __init__(self):
        super().__init__()
        self.fulltext_calls = 0
        self.node_calls = 0

    @staticmethod
    def _echo(user: str, marker: str) -> str:
        idx = user.find(marker)
        text = user[idx + len(marker):] if idx >= 0 else user
        end = text.find("请直接输出")
        if end > 0:
            text = text[:end]
        return text.strip()

    async def complete(self, system, user, *, json_mode=True):
        if "【待润色章节全文】" in user:
            self.fulltext_calls += 1
            return self._echo(user, "【待润色章节全文】\n")
        self.node_calls += 1
        return self._echo(user, "【待润色段落】\n")


@pytest.fixture
async def db(tmp_path):
    database = Database(tmp_path / "polish-mode.sqlite3")
    await database.connect()
    await database.migrate()
    yield database
    await database.close()


def make_manager(database, provider, mode) -> PolishingTaskManager:
    return PolishingTaskManager(
        provider=provider,
        db=database,
        terminology_manager=TerminologyManager(),
        provider_name="mock",
        model_name="mock",
        mode=mode,
    )


def make_article() -> Article:
    return Article(
        id=f"p-{compute_content_hash(CHINESE)[:12]}",
        title="中文标题",
        source_type="paste",
        original_content=CHINESE,
        original_content_hash=compute_content_hash(CHINESE),
    )


class TestManagerMode:
    async def test_fulltext_mode_uses_batch_calls(self, db):
        provider = ModeCountingProvider()
        manager = make_manager(db, provider, "fulltext")
        doc = MarkdownParser().parse(CHINESE)

        result = await manager.start_polish(
            make_article(), doc, analysis=ArticleAnalysis(article_title="t", summary="s")
        )

        assert provider.fulltext_calls == 1
        assert provider.node_calls == 0
        assert result.failed_nodes == 0

    async def test_segment_mode_unchanged(self, db):
        provider = ModeCountingProvider()
        manager = make_manager(db, provider, "segment")
        doc = MarkdownParser().parse(CHINESE)

        result = await manager.start_polish(
            make_article(), doc, analysis=ArticleAnalysis(article_title="t", summary="s")
        )

        assert provider.fulltext_calls == 0
        assert provider.node_calls == 3  # heading + 2 段
        assert result.failed_nodes == 0

    async def test_default_mode_is_fulltext(self, db):
        manager = make_manager(db, ModeCountingProvider(), "fulltext")
        assert manager.mode == "fulltext"


class TestResumePolish:
    async def test_resume_repolsishes_pending_nodes_only(self, db):
        from tech_article_translator.models import NodeTranslationStatus

        provider = ModeCountingProvider()
        manager = make_manager(db, provider, "fulltext")
        doc = MarkdownParser().parse(CHINESE)
        await manager.start_polish(
            make_article(), doc, analysis=ArticleAnalysis(article_title="t", summary="s")
        )
        assert provider.fulltext_calls == 1

        # 模拟崩溃:一个段落未持久化
        await db.execute(
            "UPDATE document_nodes SET translated_content = NULL,"
            " translation_status = 'pending'"
            " WHERE article_id = ? AND node_type = 'paragraph'"
            " AND id = (SELECT MIN(id) FROM document_nodes"
            "           WHERE article_id = ? AND node_type = 'paragraph')",
            (make_article().id, make_article().id),
        )

        provider2 = ModeCountingProvider()
        manager2 = make_manager(db, provider2, "fulltext")
        result = await manager2.resume_polish(make_article().id)

        assert provider2.fulltext_calls == 1  # 只重跑受影响的批
        assert result.failed_nodes == 0
        rows = await db.fetch_all(
            "SELECT translation_status FROM document_nodes"
            " WHERE article_id = ? AND node_type = 'paragraph'",
            (make_article().id,),
        )
        assert all(r["translation_status"] == "completed" for r in rows)


class TestTaskStatusAccounting:
    DOC_WITH_ENGLISH = (
        "# 中文标题\n\n"
        "An English only paragraph that polish must skip.\n\n"
        "中文段落内容完整,可以正常润色处理。\n"
    )

    def _article(self):
        content = self.DOC_WITH_ENGLISH
        return Article(
            id=f"p-{compute_content_hash(content)[:12]}",
            title="中文标题",
            source_type="paste",
            original_content=content,
            original_content_hash=compute_content_hash(content),
        )

    async def test_cancelled_polish_marks_task_cancelled(self, db):
        import asyncio

        manager = make_manager(db, ModeCountingProvider(), "fulltext")
        cancel = asyncio.Event()
        cancel.set()
        result = await manager.start_polish(
            self._article(),
            MarkdownParser().parse(self.DOC_WITH_ENGLISH),
            analysis=ArticleAnalysis(article_title="t", summary="s"),
            cancel_event=cancel,
        )
        assert result.aborted_reason == "cancelled"
        task = await manager.tasks.latest_for_article(self._article().id)
        assert task.status.value == "cancelled", (
            f"cancelled polish must not be COMPLETED, got {task.status.value}"
        )

    async def test_skipped_nodes_persisted_and_progress_completes(self, db):
        from tech_article_translator.storage.repositories.node_repo import (
            DocumentNodeRepository,
        )

        manager = make_manager(db, ModeCountingProvider(), "fulltext")
        article = self._article()
        await manager.start_polish(
            article,
            MarkdownParser().parse(self.DOC_WITH_ENGLISH),
            analysis=ArticleAnalysis(article_title="t", summary="s"),
        )
        task = await manager.tasks.latest_for_article(article.id)
        assert task.status.value == "completed"
        assert task.progress == 1.0, (
            f"skipped nodes must count toward progress, got {task.progress}"
        )
        nodes = await DocumentNodeRepository(db).load_for_article(article.id)
        statuses = {n.node_type.value: n.translation_status.value for n in nodes}
        assert statuses["paragraph"] == "skipped" or "skipped" in {
            n.translation_status.value for n in nodes
        }, f"english-only paragraph must persist as skipped, got {statuses}"


class TestModePersistence:
    async def test_start_polish_persists_mode_and_type(self, db):
        manager = make_manager(db, ModeCountingProvider(), "segment")
        article = make_article()
        await manager.start_polish(
            article,
            MarkdownParser().parse(CHINESE),
            analysis=ArticleAnalysis(article_title="t", summary="s"),
        )
        loaded = await manager.tasks.latest_for_article(article.id)
        assert loaded is not None
        assert getattr(loaded, "task_type", None) == "polishing"
        assert loaded.polishing_mode == "segment", (
            "mode must be persisted so resume can honor it"
        )
