import pytest

from tech_article_translator.storage.database import Database

EXPECTED_TABLES = {
    "articles",
    "document_nodes",
    "translation_chunks",
    "terminology",
    "translation_tasks",
    "translation_history",
    "app_settings",
}


@pytest.fixture
async def db(tmp_path):
    database = Database(tmp_path / "test.sqlite3")
    await database.connect()
    yield database
    await database.close()


async def test_migrate_creates_all_tables_and_sets_version(tmp_path):
    database = Database(tmp_path / "fresh.sqlite3")
    await database.connect()
    version = await database.migrate()
    assert version == 6
    rows = await database.fetch_all(
        "SELECT name FROM sqlite_master WHERE type='table'"
    )
    tables = {row["name"] for row in rows}
    assert EXPECTED_TABLES <= tables
    pragma = await database.fetch_one("PRAGMA user_version")
    assert pragma["user_version"] == 6
    await database.close()


async def test_migrate_idempotent(db):
    assert await db.migrate() == 6
    assert await db.migrate() == 6  # second run is a no-op


async def test_execute_fetch_roundtrip(db):
    await db.migrate()
    await db.execute(
        "INSERT INTO app_settings (key, value_json) VALUES (?, ?)",
        ("k", '"v"'),
    )
    row = await db.fetch_one("SELECT key, value_json FROM app_settings WHERE key = ?", ("k",))
    assert row == {"key": "k", "value_json": '"v"'}


async def test_indexes_created(db):
    await db.migrate()
    rows = await db.fetch_all("SELECT name FROM sqlite_master WHERE type='index'")
    index_names = {row["name"] for row in rows}
    assert "idx_document_nodes_article" in index_names
    assert "idx_translation_chunks_article" in index_names
    assert "idx_translation_tasks_article" in index_names


async def test_terminology_unique_constraint(db):
    import sqlite3

    await db.migrate()
    await db.execute(
        "INSERT INTO terminology (id, source_term, target_term, scope, enabled, created_at, updated_at)"
        " VALUES ('t1', 'Cache', '缓存', 'global', 1, '2026-01-01', '2026-01-01')"
    )
    with pytest.raises(sqlite3.IntegrityError):
        await db.execute(
            "INSERT INTO terminology (id, source_term, target_term, scope, enabled, created_at, updated_at)"
            " VALUES ('t2', 'Cache', '高速缓存', 'global', 1, '2026-01-01', '2026-01-01')"
        )


class TestConnectionPragmas:
    async def test_wal_and_busy_timeout_enabled(self, tmp_path):
        import sqlite3

        from tech_article_translator.storage.database import Database

        db = Database(tmp_path / "pragma.sqlite3")
        await db.connect()
        try:
            mode = await db.fetch_one("PRAGMA journal_mode")
            timeout = await db.fetch_one("PRAGMA busy_timeout")
            assert mode["journal_mode"] == "wal"
            assert timeout["timeout"] == 5000
        finally:
            await db.close()
