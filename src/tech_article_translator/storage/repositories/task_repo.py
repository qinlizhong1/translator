from datetime import UTC, datetime

from tech_article_translator.models.task import (
    TranslationTaskRecord,
    TranslationTaskStatus,
)
from tech_article_translator.storage.database import Database


def _now() -> str:
    return datetime.now(UTC).isoformat()


class TaskRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def create(self, task: TranslationTaskRecord) -> None:
        now = _now()
        task.created_at = task.created_at or now
        task.updated_at = now
        await self.db.execute(
            """
            INSERT INTO translation_tasks (id, article_id, provider, model, status,
                total_chunks, completed_chunks, failed_chunks, progress,
                started_at, completed_at, error_message, task_type,
                polishing_level, polishing_mode, style, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            self._to_params(task),
        )

    async def update(self, task: TranslationTaskRecord) -> None:
        task.updated_at = _now()
        await self.db.execute(
            """
            UPDATE translation_tasks SET article_id=?, provider=?, model=?, status=?,
                total_chunks=?, completed_chunks=?, failed_chunks=?, progress=?,
                started_at=?, completed_at=?, error_message=?, task_type=?,
                polishing_level=?, polishing_mode=?, style=?, updated_at=?
            WHERE id = ?
            """,
            (
                task.article_id,
                task.provider,
                task.model,
                task.status.value,
                task.total_chunks,
                task.completed_chunks,
                task.failed_chunks,
                task.progress,
                task.started_at,
                task.completed_at,
                task.error_message,
                task.task_type,
                task.polishing_level,
                task.polishing_mode,
                task.style,
                task.updated_at,
                task.id,
            ),
        )

    async def get(self, task_id: str) -> TranslationTaskRecord | None:
        row = await self.db.fetch_one(
            "SELECT * FROM translation_tasks WHERE id = ?", (task_id,)
        )
        return self._from_row(row) if row else None

    async def list_recent(self, limit: int = 20) -> list[TranslationTaskRecord]:
        rows = await self.db.fetch_all(
            "SELECT * FROM translation_tasks ORDER BY created_at DESC LIMIT ?",
            (limit,),
        )
        return [self._from_row(row) for row in rows]

    async def list_by_status(self, status: TranslationTaskStatus) -> list[TranslationTaskRecord]:
        rows = await self.db.fetch_all(
            "SELECT * FROM translation_tasks WHERE status = ? ORDER BY created_at",
            (status.value,),
        )
        return [self._from_row(row) for row in rows]

    async def latest_for_article(self, article_id: str) -> TranslationTaskRecord | None:
        row = await self.db.fetch_one(
            "SELECT * FROM translation_tasks WHERE article_id = ? "
            "ORDER BY created_at DESC LIMIT 1",
            (article_id,),
        )
        return self._from_row(row) if row else None

    @staticmethod
    def _to_params(task: TranslationTaskRecord) -> tuple:
        return (
            task.id,
            task.article_id,
            task.provider,
            task.model,
            task.status.value,
            task.total_chunks,
            task.completed_chunks,
            task.failed_chunks,
            task.progress,
            task.started_at,
            task.completed_at,
            task.error_message,
            task.task_type,
            task.polishing_level,
            task.polishing_mode,
            task.style,
            task.created_at,
            task.updated_at,
        )

    @staticmethod
    def _from_row(row: dict) -> TranslationTaskRecord:
        return TranslationTaskRecord(
            id=row["id"],
            article_id=row["article_id"],
            provider=row["provider"],
            model=row["model"],
            status=TranslationTaskStatus(row["status"]),
            total_chunks=row["total_chunks"],
            completed_chunks=row["completed_chunks"],
            failed_chunks=row["failed_chunks"],
            progress=row["progress"],
            started_at=row["started_at"],
            completed_at=row["completed_at"],
            error_message=row["error_message"],
            task_type=row.get("task_type", "translation") or "translation",
            polishing_level=row.get("polishing_level"),
            polishing_mode=row.get("polishing_mode"),
            style=row.get("style"),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )
