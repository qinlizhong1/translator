import hashlib
import json
import logging
from datetime import UTC, datetime

from tech_article_translator.models import (
    DocumentNode,
    NodeTranslationStatus,
    ParsedDocument,
)
from tech_article_translator.parsers import MarkdownParser
from tech_article_translator.storage.database import Database

logger = logging.getLogger("tech_article_translator.storage.nodes")


def _now() -> str:
    return datetime.now(UTC).isoformat()


class DocumentNodeRepository:
    def __init__(self, db: Database) -> None:
        self.db = db
        self._parser = MarkdownParser()

    async def replace_for_article(self, article_id: str, nodes: list[DocumentNode]) -> None:
        statements = [("DELETE FROM document_nodes WHERE article_id = ?", (article_id,))]
        now = _now()
        for node in nodes:
            statements.append(
                (
                    """
                    INSERT INTO document_nodes (id, article_id, parent_id, node_type,
                        sequence, chapter_id, original_content, translated_content,
                        content_hash, is_translatable, translation_status,
                        is_manually_edited, meta_json, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        node.node_id,
                        article_id,
                        node.parent_id,
                        node.node_type.value,
                        node.sequence,
                        node.chapter_id,
                        node.raw,
                        node.translated_content,
                        hashlib.sha256(node.raw.encode("utf-8")).hexdigest(),
                        int(node.is_translatable),
                        node.translation_status.value,
                        int(node.is_manually_edited),
                        json.dumps(node.meta, ensure_ascii=False),
                        now,
                        now,
                    ),
                )
            )
        await self.db.execute_many(statements)

    async def load_for_article(self, article_id: str) -> list[DocumentNode]:
        rows = await self.db.fetch_all(
            "SELECT * FROM document_nodes WHERE article_id = ? ORDER BY sequence",
            (article_id,),
        )
        return [self._from_row(row) for row in rows]

    async def update_many_translation(self, article_id: str, updates: list[dict]) -> None:
        """updates: dicts with node_id / translated_content / status / is_manually_edited?"""
        now = _now()
        statements = []
        for update in updates:
            status = update["status"]
            status_value = status.value if hasattr(status, "value") else str(status)
            statements.append(
                (
                    """
                    UPDATE document_nodes SET translated_content = ?,
                        translation_status = ?, updated_at = ?
                        WHERE article_id = ? AND id = ?
                    """,
                    (
                        update["translated_content"],
                        status_value,
                        now,
                        article_id,
                        update["node_id"],
                    ),
                )
            )
            if "is_manually_edited" in update:
                statements.append(
                    (
                        "UPDATE document_nodes SET is_manually_edited = ?, updated_at = ? "
                        "WHERE article_id = ? AND id = ?",
                        (
                            int(update["is_manually_edited"]),
                            now,
                            article_id,
                            update["node_id"],
                        ),
                    ),
                )
        if statements:
            await self.db.execute_many(statements)

    async def load_document(self, article_id: str) -> ParsedDocument | None:
        """Re-parse the stored original content, then overlay persisted
        translation state for matching node ids."""
        from tech_article_translator.storage.repositories.article_repo import ArticleRepository

        article = await ArticleRepository(self.db).get(article_id)
        if article is None:
            return None
        doc = self._parser.parse(article.original_content)
        stored = {n.node_id: n for n in await self.load_for_article(article_id)}
        for node in doc.nodes:
            persisted = stored.get(node.node_id)
            if persisted is None:
                logger.warning(
                    "article %s: node %s missing from storage, using parsed state",
                    article_id,
                    node.node_id,
                )
                continue
            node.translated_content = persisted.translated_content
            node.translation_status = persisted.translation_status
            node.is_manually_edited = persisted.is_manually_edited
        return doc

    @staticmethod
    def _from_row(row: dict) -> DocumentNode:
        from tech_article_translator.models import NodeType

        meta = json.loads(row["meta_json"] or "{}")
        if "rel_lines" in meta:
            meta["rel_lines"] = tuple(meta["rel_lines"])
        return DocumentNode(
            node_id=row["id"],
            node_type=NodeType(row["node_type"]),
            parent_id=row["parent_id"],
            sequence=row["sequence"],
            chapter_id=row["chapter_id"],
            raw=row["original_content"],
            translated_content=row["translated_content"],
            is_translatable=bool(row["is_translatable"]),
            translation_status=NodeTranslationStatus(row["translation_status"]),
            is_manually_edited=bool(row["is_manually_edited"]),
            meta=meta,
        )
