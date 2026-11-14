import pytest

from tech_article_translator.models import (
    Article,
    NodeTranslationStatus,
    compute_content_hash,
)
from tech_article_translator.parsers import MarkdownParser
from tech_article_translator.storage.database import Database
from tech_article_translator.storage.repositories.article_repo import ArticleRepository
from tech_article_translator.storage.repositories.node_repo import DocumentNodeRepository


@pytest.fixture
async def db(tmp_path):
    database = Database(tmp_path / "repo.sqlite3")
    await database.connect()
    await database.migrate()
    yield database
    await database.close()


def make_article(content: str = "# T\n\nBody.\n") -> Article:
    return Article(
        id="a-001",
        title="Test Article",
        source_type="markdown",
        source_path="/tmp/x.md",
        original_content=content,
        original_content_hash=compute_content_hash(content),
    )


class TestArticleRepository:
    async def test_upsert_get_roundtrip(self, db):
        repo = ArticleRepository(db)
        article = make_article()
        await repo.upsert(article)
        loaded = await repo.get("a-001")
        assert loaded is not None
        assert loaded.title == article.title
        assert loaded.source_url is None
        assert loaded.original_content_hash == article.original_content_hash
        assert loaded.created_at == article.created_at

    async def test_upsert_twice_updates(self, db):
        repo = ArticleRepository(db)
        await repo.upsert(make_article())
        changed = make_article().model_copy(update={"title": "Renamed"})
        await repo.upsert(changed)
        loaded = await repo.get("a-001")
        assert loaded.title == "Renamed"

    async def test_find_by_hash(self, db):
        repo = ArticleRepository(db)
        await repo.upsert(make_article())
        found = await repo.find_by_hash(compute_content_hash("# T\n\nBody.\n"))
        assert found is not None and found.id == "a-001"
        assert await repo.find_by_hash("nope") is None

    async def test_update_status(self, db):
        repo = ArticleRepository(db)
        await repo.upsert(make_article())
        await repo.update_status("a-001", "completed")
        assert (await repo.get("a-001")).status == "completed"


class TestDocumentNodeRepository:
    async def test_replace_and_load_roundtrip(self, db, sample_article_text):
        await ArticleRepository(db).upsert(make_article(sample_article_text))
        doc = MarkdownParser().parse(sample_article_text)
        node_repo = DocumentNodeRepository(db)
        await node_repo.replace_for_article("a-001", doc.nodes)

        loaded = await node_repo.load_for_article("a-001")
        assert len(loaded) == len(doc.nodes)
        by_id = {n.node_id: n for n in doc.nodes}
        for node in loaded:
            original = by_id[node.node_id]
            assert node.node_type == original.node_type
            assert node.raw == original.raw
            assert node.parent_id == original.parent_id
            assert node.meta == original.meta  # rel_lines / grid survive JSON
            assert node.is_translatable == original.is_translatable
            assert node.translation_status == original.translation_status

    async def test_update_many_translation(self, db, sample_article_text):
        await ArticleRepository(db).upsert(make_article(sample_article_text))
        doc = MarkdownParser().parse(sample_article_text)
        node_repo = DocumentNodeRepository(db)
        await node_repo.replace_for_article("a-001", doc.nodes)

        target = doc.nodes[1]
        await node_repo.update_many_translation(
            "a-001",
            [
                {
                    "node_id": target.node_id,
                    "translated_content": "第一段。\n",
                    "status": NodeTranslationStatus.COMPLETED,
                }
            ]
        )
        loaded = {n.node_id: n for n in await node_repo.load_for_article("a-001")}
        assert loaded[target.node_id].translated_content == "第一段。\n"
        assert loaded[target.node_id].translation_status == NodeTranslationStatus.COMPLETED

    async def test_replace_deletes_old_rows(self, db, tmp_path):
        await ArticleRepository(db).upsert(make_article("old"))
        node_repo = DocumentNodeRepository(db)
        doc = MarkdownParser().parse("old")
        await node_repo.replace_for_article("a-001", doc.nodes)
        new_doc = MarkdownParser().parse("# B\n\nnew\n")
        await node_repo.replace_for_article("a-001", new_doc.nodes)
        loaded = await node_repo.load_for_article("a-001")
        assert len(loaded) == len(new_doc.nodes)


class TestLoadDocument:
    async def test_load_document_overlays_db_state(self, db, sample_article_text):
        await ArticleRepository(db).upsert(make_article(sample_article_text))
        doc = MarkdownParser().parse(sample_article_text)
        node_repo = DocumentNodeRepository(db)
        await node_repo.replace_for_article("a-001", doc.nodes)

        paragraph = next(n for n in doc.nodes if n.node_type.value == "paragraph")
        await node_repo.update_many_translation(
            "a-001",
            [
                {
                    "node_id": paragraph.node_id,
                    "translated_content": "已译段落\n",
                    "status": NodeTranslationStatus.COMPLETED,
                }
            ]
        )

        restored = await node_repo.load_document("a-001")
        assert restored is not None
        restored_para = next(
            n for n in restored.nodes if n.node_id == paragraph.node_id
        )
        assert restored_para.translated_content == "已译段落\n"
        assert restored_para.translation_status == NodeTranslationStatus.COMPLETED
        # untouched nodes keep parsed defaults
        code = next(n for n in restored.nodes if n.node_type.value == "code_block")
        assert code.translation_status == NodeTranslationStatus.SKIPPED

    async def test_load_document_missing_article_returns_none(self, db):
        assert await DocumentNodeRepository(db).load_document("ghost") is None
