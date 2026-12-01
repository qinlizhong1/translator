"""Regression: node/chunk ids are unique per article, not globally.

Two articles share node ids (both parse to n0001...) and chunk ids (c001...)
— the schema must key them by (article_id, id)."""

import pytest

from tech_article_translator.models import (
    Article,
    TranslatableSegment,
    TranslationChunk,
    compute_content_hash,
)
from tech_article_translator.models.task import TranslationTaskRecord
from tech_article_translator.parsers import MarkdownParser
from tech_article_translator.storage.database import Database
from tech_article_translator.storage.repositories.article_repo import ArticleRepository
from tech_article_translator.storage.repositories.chunk_repo import ChunkRepository
from tech_article_translator.storage.repositories.node_repo import DocumentNodeRepository


@pytest.fixture
async def db(tmp_path):
    database = Database(tmp_path / "x.sqlite3")
    await database.connect()
    await database.migrate()
    yield database
    await database.close()


def make_article(article_id: str, content: str) -> Article:
    return Article(
        id=article_id,
        title=article_id,
        source_type="markdown",
        original_content=content,
        original_content_hash=compute_content_hash(content),
    )


async def test_same_node_ids_across_articles_coexist(db):
    text_a = "# A\n\nAlpha paragraph.\n"
    text_b = "# B\n\nBeta paragraph.\n"
    articles = ArticleRepository(db)
    nodes = DocumentNodeRepository(db)

    await articles.upsert(make_article("a-1", text_a))
    await nodes.replace_for_article("a-1", MarkdownParser().parse(text_a).nodes)
    await articles.upsert(make_article("a-2", text_b))
    await nodes.replace_for_article("a-2", MarkdownParser().parse(text_b).nodes)

    loaded_a = await nodes.load_for_article("a-1")
    loaded_b = await nodes.load_for_article("a-2")
    assert [n.raw for n in loaded_a] != [n.raw for n in loaded_b]
    assert all("Alpha" in n.raw or "A" == n.raw.strip() or n.node_type.value != "paragraph" for n in loaded_a)


async def test_same_chunk_ids_across_articles_coexist(db):
    def chunk(article_id: str, sequence: int) -> TranslationChunk:
        return TranslationChunk(
            chunk_id="c001",
            article_id=article_id,
            chapter_id="ch000",
            sequence=sequence,
            source_node_ids=["n0002"],
            source_text=f"chunk for {article_id}",
            segments=[TranslatableSegment(segment_id="n0002", node_id="n0002", text="x")],
        )

    for article_id in ("a-1", "a-2"):
        await ArticleRepository(db).upsert(make_article(article_id, f"# T {article_id}\n\nbody\n"))
        repo = ChunkRepository(db)
        await repo.replace_for_article(article_id, [chunk(article_id, 1)])

    repo = ChunkRepository(db)
    loaded = {c.article_id: c for c in await repo.load_for_article("a-1")}
    assert (await repo.load_for_article("a-1"))[0].source_text == "chunk for a-1"
    assert (await repo.load_for_article("a-2"))[0].source_text == "chunk for a-2"


async def test_v1_to_v2_migration_preserves_rows(tmp_path):
    """Build a v1 database manually, then migrate() must carry rows into v2."""
    import sqlite3

    from tech_article_translator.storage.migrations.v001_initial import (
        MIGRATION_SQL as V1,
    )

    db_path = tmp_path / "legacy.sqlite3"
    conn = sqlite3.connect(db_path)
    conn.executescript(V1)
    conn.execute("PRAGMA user_version = 1")
    conn.execute(
        "INSERT INTO articles VALUES ('a-old','T','markdown',NULL,NULL,'body',"
        "'hash','en','2026-01-01','2026-01-01','created')"
    )
    conn.execute(
        "INSERT INTO document_nodes (id, article_id, parent_id, node_type, sequence,"
        " chapter_id, original_content, translated_content, content_hash,"
        " is_translatable, translation_status, is_manually_edited, meta_json,"
        " created_at, updated_at)"
        " VALUES ('n0001','a-old',NULL,'paragraph',1,'ch000','body','译文','h',1,"
        "'completed',0,'{}','2026-01-01','2026-01-01')"
    )
    conn.commit()
    conn.close()

    database = Database(db_path)
    await database.connect()
    version = await database.migrate()
    assert version == 6
    row = await database.fetch_one(
        "SELECT translated_content FROM document_nodes WHERE article_id='a-old' AND id='n0001'"
    )
    assert row["translated_content"] == "译文"
    await database.close()


async def test_reset_stale_processing_scopes_to_article(db):
    """reset_stale_processing 的 UPDATE 必须带 article_id:chunk id 跨文章
    重复,不带作用域会把别的文章的同号 PROCESSING chunk 一并重置。"""
    def processing_chunk(article_id: str) -> TranslationChunk:
        chunk = TranslationChunk(
            chunk_id="c001",
            article_id=article_id,
            chapter_id="ch000",
            sequence=1,
            source_node_ids=["n0002"],
            source_text=f"chunk for {article_id}",
            segments=[TranslatableSegment(segment_id="n0002", node_id="n0002", text="x")],
        )
        chunk.translation_status = __import__(
            "tech_article_translator.models", fromlist=["ChunkStatus"]
        ).ChunkStatus.PROCESSING
        return chunk

    for article_id in ("a-1", "a-2"):
        await ArticleRepository(db).upsert(
            make_article(article_id, f"# T {article_id}\n\nbody\n")
        )
        await ChunkRepository(db).replace_for_article(
            article_id, [processing_chunk(article_id)]
        )

    reset = await ChunkRepository(db).reset_stale_processing("a-1")
    assert reset == 1
    status = {
        c.article_id: c.translation_status.value
        for c in [
            *(await ChunkRepository(db).load_for_article("a-1")),
            *(await ChunkRepository(db).load_for_article("a-2")),
        ]
    }
    assert status["a-1"] == "pending"
    assert status["a-2"] == "processing", (
        "reset_stale_processing leaked across articles: a-2 的 c001 被误重置"
    )
