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
        quality=None,
        semantic=None,
        terminology_issues=None,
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
        structure = [
            {
                "code": issue.code,
                "severity": issue.severity,
                "node_id": issue.node_id,
                "message": issue.message,
            }
            for issue in (quality.issues if quality is not None else [])
        ]
        semantic_list = [
            {
                "node_id": issue.node_id,
                "type": issue.type,
                "source": issue.source,
                "current": issue.current,
                "suggestion": issue.suggestion,
                "severity": issue.severity,
            }
            for issue in (semantic or [])
        ]
        has_error = quality is not None and not quality.passed
        has_high = any(issue.severity == "high" for issue in (semantic or []))
        if has_error:
            summary = "fail"
        elif has_high or semantic_list or structure:
            summary = "warn"
        else:
            summary = "good"
        return {
            "totals": totals,
            "chunks": [
                {
                    "chunk_id": outcome.chunk_id,
                    "status": outcome.status.value,
                    "attempts": outcome.attempts,
                    "issues": outcome.issues,
                    "diagnostics": getattr(outcome, "diagnostics", []),
                }
                for outcome in (outcomes or [])
            ],
            "terminology_used": [
                {"source": source, "target": target}
                for source, target in (terminology_used or [])
            ],
            "structure": structure,
            "semantic": semantic_list,
            "terminology_issues": [
                {
                    "code": issue.code,
                    "severity": issue.severity,
                    "node_id": issue.node_id,
                    "message": issue.message,
                }
                for issue in (terminology_issues or [])
            ],
            "quality_summary": summary,
        }
