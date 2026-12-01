import sqlite3

import pytest

from tech_article_translator.storage.database import Database


async def test_v3_adds_task_type_column(tmp_path):
    database = Database(tmp_path / "v3.sqlite3")
    await database.connect()
    version = await database.migrate()
    assert version == 6

    columns = await database.fetch_all("PRAGMA table_info(translation_tasks)")
    names = {col["name"] for col in columns}
    assert "task_type" in names
    assert "polishing_level" in names

    default = next(col for col in columns if col["name"] == "task_type")
    assert default["dflt_value"] == "'translation'"
    await database.close()


async def test_v3_preserves_v2_data(tmp_path):
    from tech_article_translator.storage.migrations.v001_initial import MIGRATION_SQL as V1
    from tech_article_translator.storage.migrations.v002_composite_keys import MIGRATION_SQL as V2

    db_path = tmp_path / "legacy.sqlite3"
    conn = sqlite3.connect(db_path)
    conn.executescript(V1)
    conn.execute("PRAGMA user_version = 1")
    conn.executescript(V2)
    conn.execute("PRAGMA user_version = 2")
    conn.execute(
        "INSERT INTO articles VALUES ('a-old','T','markdown',NULL,NULL,'body','hash','en',"
        "'2026-01-01','2026-01-01','completed')"
    )
    conn.execute(
        "INSERT INTO translation_tasks (id, article_id, provider, model, status, "
        "total_chunks, completed_chunks, failed_chunks, progress, created_at, updated_at) "
        "VALUES ('task-old','a-old','mock','mock','completed',1,1,0,1.0,'2026-01-01','2026-01-01')"
    )
    conn.commit()
    conn.close()

    database = Database(db_path)
    await database.connect()
    assert await database.migrate() == 6
    row = await database.fetch_one(
        "SELECT task_type, polishing_level FROM translation_tasks WHERE id='task-old'"
    )
    assert row["task_type"] == "translation"
    assert row["polishing_level"] is None
    await database.close()


async def test_v3_idempotent(tmp_path):
    database = Database(tmp_path / "idem.sqlite3")
    await database.connect()
    await database.migrate()
    assert await database.migrate() == 6
    await database.close()
