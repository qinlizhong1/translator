import json
from datetime import UTC, datetime

from tech_article_translator.models import Article
from tech_article_translator.storage.database import Database


def _now() -> str:
    return datetime.now(UTC).isoformat()


class ArticleRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def upsert(self, article: Article) -> None:
        await self.db.execute(
            """
            INSERT INTO articles (id, title, source_type, source_path, source_url,
                                  original_content, original_content_hash, language,
                                  created_at, updated_at, status)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                title=excluded.title, source_path=excluded.source_path,
                source_url=excluded.source_url, original_content=excluded.original_content,
                original_content_hash=excluded.original_content_hash,
                language=excluded.language, updated_at=excluded.updated_at,
                status=excluded.status
            """,
            (
                article.id,
                article.title,
                article.source_type,
                article.source_path,
                article.source_url,
                article.original_content,
                article.original_content_hash,
                article.language,
                article.created_at.isoformat(),
                _now(),
                article.status,
            ),
        )

    async def get(self, article_id: str) -> Article | None:
        row = await self.db.fetch_one("SELECT * FROM articles WHERE id = ?", (article_id,))
        if row is None:
            return None
        return self._from_row(row)

    async def find_by_hash(self, content_hash: str) -> Article | None:
        row = await self.db.fetch_one(
            "SELECT * FROM articles WHERE original_content_hash = ?", (content_hash,)
        )
        return self._from_row(row) if row else None

    async def update_status(self, article_id: str, status: str) -> None:
        await self.db.execute(
            "UPDATE articles SET status = ?, updated_at = ? WHERE id = ?",
            (status, _now(), article_id),
        )

    @staticmethod
    def _from_row(row: dict) -> Article:
        return Article(
            id=row["id"],
            title=row["title"],
            source_type=row["source_type"],
            source_path=row["source_path"],
            source_url=row["source_url"],
            original_content=row["original_content"],
            original_content_hash=row["original_content_hash"],
            language=row["language"],
            status=row["status"],
            created_at=datetime.fromisoformat(row["created_at"]),
            updated_at=datetime.fromisoformat(row["updated_at"]),
        )


def dumps(value) -> str:
    return json.dumps(value, ensure_ascii=False)
