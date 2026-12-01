import hashlib
import json
from datetime import UTC, datetime

from tech_article_translator.models import (
    ChunkStatus,
    ChunkTranslationResult,
    TerminologyEntry,
    TranslatableSegment,
    TranslationChunk,
)
from tech_article_translator.storage.database import Database


def _now() -> str:
    return datetime.now(UTC).isoformat()


def source_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class ChunkRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def replace_for_article(self, article_id: str, chunks: list[TranslationChunk]) -> None:
        statements = [("DELETE FROM translation_chunks WHERE article_id = ?", (article_id,))]
        now = _now()
        for chunk in chunks:
            statements.append(
                (
                    """
                    INSERT INTO translation_chunks (id, article_id, chapter_id, sequence,
                        source_node_ids_json, source_text, source_hash, context_summary,
                        terminology_snapshot_json, segments_json, placeholder_map_json,
                        estimated_tokens, translated_result_json, status, retry_count,
                        error_message, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        chunk.chunk_id,
                        article_id,
                        chunk.chapter_id,
                        chunk.sequence,
                        json.dumps(chunk.source_node_ids),
                        chunk.source_text,
                        source_hash(chunk.source_text),
                        chunk.previous_context,
                        json.dumps(
                            [t.model_dump() for t in chunk.terminology_snapshot],
                            ensure_ascii=False,
                        ),
                        json.dumps(
                            [s.model_dump() for s in chunk.segments], ensure_ascii=False
                        ),
                        json.dumps(chunk.placeholder_map, ensure_ascii=False),
                        chunk.estimated_input_tokens,
                        (
                            chunk.translated_result.model_dump_json()
                            if chunk.translated_result
                            else None
                        ),
                        chunk.translation_status.value,
                        chunk.retry_count if hasattr(chunk, "retry_count") else 0,
                        chunk.error_message if hasattr(chunk, "error_message") else None,
                        now,
                        now,
                    ),
                )
            )
        await self.db.execute_many(statements)

    async def load_for_article(self, article_id: str) -> list[TranslationChunk]:
        rows = await self.db.fetch_all(
            "SELECT * FROM translation_chunks WHERE article_id = ? ORDER BY sequence",
            (article_id,),
        )
        return [self._from_row(row) for row in rows]

    async def update_chunk(self, chunk: TranslationChunk) -> None:
        await self.db.execute(
            """
            UPDATE translation_chunks SET status = ?, translated_result_json = ?,
                retry_count = ?, error_message = ?, context_summary = ?,
                source_hash = ?, updated_at = ?
            WHERE article_id = ? AND id = ?
            """,
            (
                chunk.translation_status.value,
                (
                    chunk.translated_result.model_dump_json()
                    if chunk.translated_result
                    else None
                ),
                chunk.retry_count,
                chunk.error_message,
                chunk.previous_context,
                source_hash(chunk.source_text),
                _now(),
                chunk.article_id,
                chunk.chunk_id,
            ),
        )

    async def reset_stale_processing(self, article_id: str) -> int:
        rows = await self.db.fetch_all(
            "SELECT id FROM translation_chunks WHERE article_id = ? AND status = 'processing'",
            (article_id,),
        )
        if not rows:
            return 0
        statements = [
            (
                "UPDATE translation_chunks SET status = 'pending', updated_at = ? "
                "WHERE article_id = ? AND id = ?",
                (_now(), article_id, row["id"]),
            )
            for row in rows
        ]
        await self.db.execute_many(statements)
        return len(rows)

    @staticmethod
    def _from_row(row: dict) -> TranslationChunk:
        translated_result = None
        if row["translated_result_json"]:
            translated_result = ChunkTranslationResult.model_validate_json(
                row["translated_result_json"]
            )
        chunk = TranslationChunk(
            chunk_id=row["id"],
            article_id=row["article_id"],
            chapter_id=row["chapter_id"],
            sequence=row["sequence"],
            source_node_ids=json.loads(row["source_node_ids_json"]),
            source_text=row["source_text"],
            previous_context=row["context_summary"],
            terminology_snapshot=[
                TerminologyEntry.model_validate(item)
                for item in json.loads(row["terminology_snapshot_json"])
            ],
            segments=[
                TranslatableSegment.model_validate(item)
                for item in json.loads(row["segments_json"])
            ],
            placeholder_map=json.loads(row["placeholder_map_json"]),
            estimated_input_tokens=row["estimated_tokens"],
            translated_result=translated_result,
            translation_status=ChunkStatus(row["status"]),
        )
        chunk.source_hash = row["source_hash"]
        chunk.retry_count = row["retry_count"]
        chunk.error_message = row["error_message"]
        return chunk
