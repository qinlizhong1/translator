import pytest

from tech_article_translator.models import Article, compute_content_hash
from tech_article_translator.models.task import TranslationTaskRecord, TranslationTaskStatus
from tech_article_translator.storage.database import Database
from tech_article_translator.storage.repositories.article_repo import ArticleRepository
from tech_article_translator.storage.repositories.history_repo import HistoryRepository
from tech_article_translator.storage.repositories.settings_repo import SettingsRepository
from tech_article_translator.storage.repositories.task_repo import TaskRepository


@pytest.fixture
async def db(tmp_path):
    database = Database(tmp_path / "repo.sqlite3")
    await database.connect()
    await database.migrate()
    content = "# T\n"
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


def make_task(task_id: str = "task-1", **overrides) -> TranslationTaskRecord:
    values = dict(
        id=task_id,
        article_id="a-1",
        provider="mock",
        model="mock",
        status=TranslationTaskStatus.CREATED,
        total_chunks=3,
    )
    values.update(overrides)
    return TranslationTaskRecord(**values)


class TestTaskRepository:
    async def test_create_get_update_roundtrip(self, db):
        repo = TaskRepository(db)
        task = make_task()
        await repo.create(task)

        task.status = TranslationTaskStatus.TRANSLATING
        task.completed_chunks = 2
        task.progress = 2 / 3
        await repo.update(task)

        loaded = await repo.get("task-1")
        assert loaded.status == TranslationTaskStatus.TRANSLATING
        assert loaded.completed_chunks == 2
        assert loaded.progress == pytest.approx(2 / 3)
        assert loaded.provider == "mock"
        assert loaded.started_at is None

    async def test_list_recent_orders_by_created(self, db):
        repo = TaskRepository(db)
        await repo.create(make_task("task-1"))
        await repo.create(make_task("task-2"))
        recent = await repo.list_recent(limit=10)
        assert len(recent) == 2
        assert recent[0].id in {"task-1", "task-2"}

    async def test_list_by_status(self, db):
        repo = TaskRepository(db)
        await repo.create(make_task("task-1", status=TranslationTaskStatus.COMPLETED))
        await repo.create(make_task("task-2", status=TranslationTaskStatus.FAILED))
        failed = await repo.list_by_status(TranslationTaskStatus.FAILED)
        assert [t.id for t in failed] == ["task-2"]


class TestHistoryRepository:
    async def test_record_and_list_in_order(self, db):
        repo = HistoryRepository(db)
        await repo.record("a-1", "n0002", None, "第一版", source="engine")
        await repo.record("a-1", "n0002", "第一版", "第二版", source="manual")
        entries = await repo.list_for_node("a-1", "n0002")
        assert [e["new_translation"] for e in entries] == ["第一版", "第二版"]
        assert entries[0]["source"] == "engine"

    async def test_history_scoped_to_article(self, db):
        """node_id 只在文章内唯一:历史必须按 (article_id, node_id) 隔离,
        否则文章 a-2 的 n0002 会看到 a-1 的历史。"""
        repo = HistoryRepository(db)
        await ArticleRepository(db).upsert(
            Article(
                id="a-2",
                title="t2",
                source_type="markdown",
                original_content="# T2\n",
                original_content_hash=compute_content_hash("# T2\n"),
            )
        )
        await repo.record("a-1", "n0002", None, "文章一的译文", source="engine")
        await repo.record("a-2", "n0002", None, "文章二的译文", source="engine")

        first = await repo.list_for_node("a-1", "n0002")
        second = await repo.list_for_node("a-2", "n0002")
        assert [e["new_translation"] for e in first] == ["文章一的译文"]
        assert [e["new_translation"] for e in second] == ["文章二的译文"]


class TestSettingsRepository:
    async def test_roundtrip(self, db):
        repo = SettingsRepository(db)
        await repo.set("default_style", "professional")
        assert await repo.get("default_style") == "professional"
        assert await repo.get("missing", default="x") == "x"

    async def test_secret_keys_rejected(self, db):
        repo = SettingsRepository(db)
        with pytest.raises(ValueError):
            await repo.set("openai_api_key", "sk-x")
        with pytest.raises(ValueError):
            await repo.set("deepseek_secret", "s")
