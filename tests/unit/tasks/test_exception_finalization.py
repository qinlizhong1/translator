"""Unexpected engine/manager exceptions must finalize the task row
(FAILED + error_message) instead of leaving it stuck in a running state."""

import pytest

from tech_article_translator.models import Article, ArticleAnalysis, compute_content_hash
from tech_article_translator.parsers import MarkdownParser
from tech_article_translator.polishing.polishing_task_manager import (
    PolishingTaskManager,
)
from tech_article_translator.providers.mock_provider import MockProvider
from tech_article_translator.storage.database import Database
from tech_article_translator.tasks.task_manager import TranslationTaskManager
from tech_article_translator.translation.terminology_manager import TerminologyManager

CHINESE = "# 中文标题\n\n第一段的完整内容甲。\n\n第二段的完整内容乙。\n"


@pytest.fixture
async def db(tmp_path):
    database = Database(tmp_path / "exc.sqlite3")
    await database.connect()
    await database.migrate()
    yield database
    await database.close()


def make_article(prefix: str) -> Article:
    return Article(
        id=f"{prefix}-{compute_content_hash(CHINESE)[:12]}",
        title="t",
        source_type="paste",
        original_content=CHINESE,
        original_content_hash=compute_content_hash(CHINESE),
    )


async def test_polish_start_marks_task_failed_on_unexpected_error(db, monkeypatch):
    from tech_article_translator.polishing.fulltext_engine import (
        FulltextPolishingEngine,
    )

    async def boom(self, doc, analysis, on_chunk_done=None, cancel_event=None):
        raise RuntimeError("engine exploded")

    monkeypatch.setattr(FulltextPolishingEngine, "polish_document", boom)
    manager = PolishingTaskManager(
        provider=MockProvider(), db=db, terminology_manager=TerminologyManager(),
        provider_name="mock", model_name="mock", mode="fulltext",
    )

    with pytest.raises(RuntimeError, match="engine exploded"):
        await manager.start_polish(
            make_article("p"), MarkdownParser().parse(CHINESE),
            analysis=ArticleAnalysis(article_title="t", summary="s"),
        )

    row = await db.fetch_one(
        "SELECT status, error_message FROM translation_tasks"
        " WHERE article_id = ? ORDER BY rowid DESC LIMIT 1",
        (make_article("p").id,),
    )
    assert row["status"] == "failed"
    assert "engine exploded" in (row["error_message"] or "")


async def test_translation_start_marks_task_failed_on_unexpected_error(db, monkeypatch):
    from tech_article_translator.translation.translation_engine import TranslationEngine

    async def boom(self, doc, chunks, analysis, previous_context_seed="", on_chunk_done=None, cancel_event=None):
        raise RuntimeError("translation engine exploded")

    monkeypatch.setattr(TranslationEngine, "translate_existing_chunks", boom)
    manager = TranslationTaskManager(
        provider=MockProvider(), db=db, terminology_manager=TerminologyManager(),
        provider_name="mock", model_name="mock",
    )

    with pytest.raises(RuntimeError, match="translation engine exploded"):
        await manager.start(make_article("a"), MarkdownParser().parse(CHINESE))

    row = await db.fetch_one(
        "SELECT status, error_message FROM translation_tasks"
        " WHERE article_id = ? ORDER BY rowid DESC LIMIT 1",
        (make_article("a").id,),
    )
    assert row["status"] == "failed"
    assert "translation engine exploded" in (row["error_message"] or "")
