"""Async SQLite wrapper with versioned migrations (PRAGMA user_version).

Single connection; writes serialize through a lock; execute_many gives
multi-statement atomicity. Migrations are vNNN_*.py modules in
storage/migrations, each exporting VERSION and MIGRATION_SQL.
"""

import asyncio
import importlib
import logging
import sqlite3
from pathlib import Path

import aiosqlite

logger = logging.getLogger("tech_article_translator.storage")

_MIGRATIONS_DIR = Path(__file__).parent / "migrations"


class StorageError(Exception):
    """Raised when persistence operations fail."""


def _discover_migrations() -> list[tuple[int, object]]:
    modules = []
    candidates = sorted(_MIGRATIONS_DIR.glob("v[0-9][0-9][0-9]_*.py"))
    for path in candidates:
        module = importlib.import_module(
            f"tech_article_translator.storage.migrations.{path.stem}"
        )
        modules.append((module.VERSION, module))
    modules.sort(key=lambda item: item[0])
    return modules


class Database:
    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn: aiosqlite.Connection | None = None
        self._lock = asyncio.Lock()

    async def connect(self) -> None:
        self._conn = await aiosqlite.connect(self.db_path, timeout=5.0)
        self._conn.row_factory = aiosqlite.Row
        await self._conn.execute("PRAGMA foreign_keys = ON")
        # WAL 允许读写并发(直连 sqlite3 的 UI 删除路径与后台循环互不阻塞)
        await self._conn.execute("PRAGMA journal_mode = WAL")
        await self._conn.execute("PRAGMA busy_timeout = 5000")

    async def close(self) -> None:
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    @property
    def connection(self) -> aiosqlite.Connection:
        assert self._conn is not None, "call connect() first"
        return self._conn

    async def migrate(self) -> int:
        row = await self.fetch_one("PRAGMA user_version")
        current = row["user_version"]
        for version, module in _discover_migrations():
            if version <= current:
                continue
            async with self._lock:
                try:
                    await self._conn.executescript(module.MIGRATION_SQL)
                    await self._conn.execute(f"PRAGMA user_version = {version}")
                    await self._conn.commit()
                except sqlite3.Error as error:
                    await self._conn.rollback()
                    raise StorageError(f"migration v{version:03d} failed: {error}") from error
            logger.info("applied migration v%03d", version)
            current = version
        return current

    async def execute(self, sql: str, params: tuple = ()) -> None:
        async with self._lock:
            cursor = await self.connection.execute(sql, params)
            await self._conn.commit()
            return cursor

    async def fetch_one(self, sql: str, params: tuple = ()) -> dict | None:
        async with self._lock:
            cursor = await self.connection.execute(sql, params)
            row = await cursor.fetchone()
            return dict(row) if row is not None else None

    async def fetch_all(self, sql: str, params: tuple = ()) -> list[dict]:
        async with self._lock:
            cursor = await self.connection.execute(sql, params)
            rows = await cursor.fetchall()
            return [dict(row) for row in rows]

    async def execute_many(self, statements: list[tuple[str, tuple]]) -> None:
        """Run statements atomically: all-or-nothing, single lock."""
        async with self._lock:
            try:
                for sql, params in statements:
                    await self.connection.execute(sql, params)
                await self._conn.commit()
            except sqlite3.Error:
                await self._conn.rollback()
                raise
