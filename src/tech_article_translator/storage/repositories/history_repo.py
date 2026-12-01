from datetime import UTC, datetime

from tech_article_translator.storage.database import Database


class HistoryRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def record(
        self,
        article_id: str,
        node_id: str,
        old_translation: str | None,
        new_translation: str,
        source: str,
    ) -> None:
        await self.db.execute(
            """
            INSERT INTO translation_history (article_id, node_id, old_translation,
                new_translation, source, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                article_id,
                node_id,
                old_translation,
                new_translation,
                source,
                datetime.now(UTC).isoformat(),
            ),
        )

    async def list_for_node(self, article_id: str, node_id: str) -> list[dict]:
        return await self.db.fetch_all(
            "SELECT * FROM translation_history WHERE article_id = ? AND node_id = ? "
            "ORDER BY id",
            (article_id, node_id),
        )
