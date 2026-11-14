import pytest

from tech_article_translator.models import (
    Article,
    ChunkStatus,
    ChunkTranslationResult,
    SegmentTranslation,
    TerminologyEntry,
    TerminologyScope,
    TranslatableSegment,
    TranslationChunk,
    compute_content_hash,
)
from tech_article_translator.storage.database import Database
from tech_article_translator.storage.repositories.article_repo import ArticleRepository
from tech_article_translator.storage.repositories.chunk_repo import ChunkRepository
from tech_article_translator.storage.repositories.terminology_repo import (
    TerminologyRepository,
)


@pytest.fixture
async def db(tmp_path):
    database = Database(tmp_path / "repo.sqlite3")
    await database.connect()
    await database.migrate()
    content = "# T\n\nbody\n"
    await ArticleRepository(database).upsert(
        Article(
            id="a-1",
            title="t",
            source_type="markdown",
            original_content=content,
            original_content_hash=compute_content_hash(content),
        )
    )
    yield database
    await database.close()


def make_chunks() -> list[TranslationChunk]:
    return [
        TranslationChunk(
            chunk_id="c001",
            article_id="a-1",
            chapter_id="ch001",
            sequence=1,
            source_node_ids=["n0002"],
            source_text="hello world",
            estimated_input_tokens=3,
            estimated_output_tokens=4,
            segments=[
                TranslatableSegment(segment_id="n0002", node_id="n0002", text="hi ⟦P0⟧"),
            ],
            placeholder_map={"n0002": {"⟦P0⟧": "`code`"}},
            terminology_snapshot=[
                TerminologyEntry(id="t1", source_term="Cache", target_term="缓存")
            ],
        ),
        TranslationChunk(
            chunk_id="c002",
            article_id="a-1",
            chapter_id="ch002",
            sequence=2,
            source_node_ids=["n0005"],
            source_text="second chunk",
            estimated_input_tokens=3,
            estimated_output_tokens=2,
        ),
    ]


class TestChunkRepository:
    async def test_roundtrip_preserves_everything(self, db):
        repo = ChunkRepository(db)
        chunks = make_chunks()
        await repo.replace_for_article("a-1", chunks)

        loaded = await repo.load_for_article("a-1")
        assert [c.chunk_id for c in loaded] == ["c001", "c002"]
        first = loaded[0]
        assert first.source_node_ids == ["n0002"]
        assert first.segments == chunks[0].segments
        assert first.placeholder_map == {"n0002": {"⟦P0⟧": "`code`"}}
        assert first.terminology_snapshot == chunks[0].terminology_snapshot
        assert first.translation_status == ChunkStatus.PENDING
        assert first.source_hash  # computed at save time

    async def test_update_chunk_partial_fields(self, db):
        repo = ChunkRepository(db)
        await repo.replace_for_article("a-1", make_chunks())
        chunk = (await repo.load_for_article("a-1"))[0]
        chunk.translation_status = ChunkStatus.COMPLETED
        chunk.retry_count = 2
        chunk.error_message = "boom"
        chunk.translated_result = ChunkTranslationResult(
            chunk_id="c001",
            translations=[SegmentTranslation(segment_id="n0002", translated_text="你好")],
        )
        await repo.update_chunk(chunk)

        loaded = (await repo.load_for_article("a-1"))[0]
        assert loaded.translation_status == ChunkStatus.COMPLETED
        assert loaded.retry_count == 2
        assert loaded.error_message == "boom"
        assert loaded.translated_result.translations[0].translated_text == "你好"
        assert loaded.source_text == "hello world"  # untouched fields persist

    async def test_reset_stale_processing(self, db):
        repo = ChunkRepository(db)
        await repo.replace_for_article("a-1", make_chunks())
        for chunk in await repo.load_for_article("a-1"):
            chunk.translation_status = ChunkStatus.PROCESSING
            await repo.update_chunk(chunk)

        reset = await repo.reset_stale_processing("a-1")
        assert reset == 2
        loaded = await repo.load_for_article("a-1")
        assert all(c.translation_status == ChunkStatus.PENDING for c in loaded)
        assert await repo.reset_stale_processing("a-1") == 0


class TestTerminologyRepository:
    async def test_upsert_conflict_updates(self, db):
        repo = TerminologyRepository(db)
        await repo.upsert(
            [TerminologyEntry(id="t1", source_term="Cache", target_term="缓存")]
        )
        await repo.upsert(
            [
                TerminologyEntry(
                    id="t2", source_term="Cache", target_term="高速缓存", priority=5
                )
            ]
        )
        entries = await repo.list_entries()
        assert len(entries) == 1
        assert entries[0].target_term == "高速缓存"
        assert entries[0].priority == 5

    async def test_list_filters(self, db):
        repo = TerminologyRepository(db)
        await repo.upsert(
            [
                TerminologyEntry(id="a", source_term="A", target_term="甲"),
                TerminologyEntry(
                    id="b", source_term="B", target_term="乙",
                    scope=TerminologyScope.ARTICLE, enabled=False,
                ),
            ]
        )
        assert len(await repo.list_entries()) == 2
        assert len(await repo.list_entries(enabled=True)) == 1
        assert len(await repo.list_entries(scope=TerminologyScope.ARTICLE)) == 1

    async def test_delete(self, db):
        repo = TerminologyRepository(db)
        await repo.upsert([TerminologyEntry(id="a", source_term="A", target_term="甲")])
        await repo.delete("a")
        assert await repo.list_entries() == []

    async def test_to_from_manager_interop(self, db):
        repo = TerminologyRepository(db)
        await repo.upsert(
            [
                TerminologyEntry(id="a", source_term="Cache Line", target_term="缓存行"),
            ]
        )
        manager = await repo.to_manager()
        selected = manager.select_for_text("the cache line is hot")
        assert [e.source_term for e in selected] == ["Cache Line"]

        manager.add(
            TerminologyEntry(id="b", source_term="Thread", target_term="线程")
        )
        await repo.from_manager(manager)
        entries = {e.source_term for e in await repo.list_entries()}
        assert entries == {"Cache Line", "Thread"}
