"""Translation report content builder."""

from tech_article_translator.models import (
    NodeTranslationStatus,
    ParsedDocument,
)
from tech_article_translator.translation.translation_engine import ChunkOutcome


class ReportGenerator:
    def generate(
        self,
        doc: ParsedDocument,
        outcomes: list[ChunkOutcome] | None = None,
        terminology_used: list[tuple[str, str]] | None = None,
    ) -> dict:
        translatable = [n for n in doc.nodes if n.is_translatable]
        totals = {
            "nodes": len(doc.nodes),
            "translatable": len(translatable),
            "completed": sum(
                1 for n in translatable if n.translation_status == NodeTranslationStatus.COMPLETED
            ),
            "failed": sum(
                1 for n in translatable if n.translation_status == NodeTranslationStatus.FAILED
            ),
            "pending": sum(
                1 for n in translatable if n.translation_status == NodeTranslationStatus.PENDING
            ),
            "skipped_protected": sum(1 for n in doc.nodes if not n.is_translatable),
            "manually_edited": sum(1 for n in doc.nodes if n.is_manually_edited),
        }
        return {
            "totals": totals,
            "chunks": [
                {
                    "chunk_id": outcome.chunk_id,
                    "status": outcome.status.value,
                    "attempts": outcome.attempts,
                    "issues": outcome.issues,
                }
                for outcome in (outcomes or [])
            ],
            "terminology_used": [
                {"source": source, "target": target}
                for source, target in (terminology_used or [])
            ],
        }
