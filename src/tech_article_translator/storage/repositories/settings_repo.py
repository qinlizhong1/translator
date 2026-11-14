import json
import re

from tech_article_translator.storage.database import Database

_FORBIDDEN_KEY_RE = re.compile(r"api[_-]?key|secret|password|token", re.IGNORECASE)


class SettingsRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def get(self, key: str, default=None):
        row = await self.db.fetch_one(
            "SELECT value_json FROM app_settings WHERE key = ?", (key,)
        )
        if row is None:
            return default
        return json.loads(row["value_json"])

    async def set(self, key: str, value) -> None:
        if _FORBIDDEN_KEY_RE.search(key):
            raise ValueError(
                f"refusing to store secret-like key in app_settings: {key}"
            )
        await self.db.execute(
            """
            INSERT INTO app_settings (key, value_json) VALUES (?, ?)
            ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json
            """,
            (key, json.dumps(value, ensure_ascii=False)),
        )

    async def all_settings(self) -> dict:
        rows = await self.db.fetch_all("SELECT key, value_json FROM app_settings")
        return {row["key"]: json.loads(row["value_json"]) for row in rows}
