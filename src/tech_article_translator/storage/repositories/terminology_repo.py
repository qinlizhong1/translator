from datetime import UTC, datetime

from tech_article_translator.models import (
    TerminologyEntry,
    TerminologyScope,
)
from tech_article_translator.storage.database import Database
from tech_article_translator.translation.terminology_manager import TerminologyManager


def _now() -> str:
    return datetime.now(UTC).isoformat()


class TerminologyRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def upsert(self, entries: list[TerminologyEntry]) -> None:
        now = _now()
        statements = [
            (
                """
                INSERT INTO terminology (id, source_term, target_term, scope, domain,
                    description, priority, enabled, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(source_term, scope, domain) DO UPDATE SET
                    target_term=excluded.target_term, description=excluded.description,
                    priority=excluded.priority, enabled=excluded.enabled,
                    updated_at=excluded.updated_at
                """,
                (
                    entry.id,
                    entry.source_term,
                    entry.target_term,
                    entry.scope.value,
                    entry.domain,
                    entry.description,
                    entry.priority,
                    int(entry.enabled),
                    now,
                    now,
                ),
            )
            for entry in entries
        ]
        if statements:
            await self.db.execute_many(statements)

    async def list_entries(
        self,
        scope: TerminologyScope | None = None,
        enabled: bool | None = None,
    ) -> list[TerminologyEntry]:
        sql = "SELECT * FROM terminology WHERE 1=1"
        params: list = []
        if scope is not None:
            sql += " AND scope = ?"
            params.append(scope.value)
        if enabled is not None:
            sql += " AND enabled = ?"
            params.append(int(enabled))
        rows = await self.db.fetch_all(sql + " ORDER BY source_term", tuple(params))
        return [
            TerminologyEntry(
                id=row["id"],
                source_term=row["source_term"],
                target_term=row["target_term"],
                scope=TerminologyScope(row["scope"]),
                domain=row["domain"],
                description=row["description"],
                priority=row["priority"],
                enabled=bool(row["enabled"]),
            )
            for row in rows
        ]

    async def delete(self, entry_id: str) -> None:
        await self.db.execute("DELETE FROM terminology WHERE id = ?", (entry_id,))

    async def to_manager(self) -> TerminologyManager:
        manager = TerminologyManager()
        for entry in await self.list_entries():
            manager.add(entry)
        return manager

    async def from_manager(self, manager: TerminologyManager) -> None:
        await self.upsert(manager.list_entries())
