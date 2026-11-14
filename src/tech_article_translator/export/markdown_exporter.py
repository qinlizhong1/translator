"""Markdown exporter: single-file export plus integrity report.

Integrity failure blocks the article file — never ship a broken package
that looks complete.
"""

import json
import logging
from dataclasses import dataclass
from pathlib import Path

from tech_article_translator.models import NodeType, ParsedDocument
from tech_article_translator.export.report_generator import ReportGenerator
from tech_article_translator.parsers import MarkdownParser
from tech_article_translator.translation.reassembler import reassemble
from tech_article_translator.translation.translation_engine import ChunkOutcome

logger = logging.getLogger("tech_article_translator.export")


@dataclass
class ExportResult:
    md_path: Path | None
    report_path: Path
    stats: dict
    integrity: str


class MarkdownExporter:
    def __init__(self) -> None:
        self.report_generator = ReportGenerator()

    def export(
        self,
        doc: ParsedDocument,
        out_dir: Path,
        outcomes: list[ChunkOutcome] | None = None,
        terminology_used: list[tuple[str, str]] | None = None,
    ) -> ExportResult:
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)

        output = reassemble(doc)
        integrity, integrity_issues = self._check_integrity(doc, output)
        report = self.report_generator.generate(doc, outcomes, terminology_used)
        report["integrity"] = integrity
        if integrity_issues:
            report["integrity_issues"] = integrity_issues

        report_path = out_dir / "translation-report.json"
        report_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )

        if integrity != "ok":
            logger.error("integrity check failed, article file not written: %s", integrity_issues)
            return ExportResult(None, report_path, report["totals"], integrity)

        md_path = out_dir / "article.zh-CN.md"
        md_path.write_text(output, encoding="utf-8")
        return ExportResult(md_path, report_path, report["totals"], integrity)

    def _check_integrity(self, doc: ParsedDocument, output: str) -> tuple[str, list[str]]:
        issues: list[str] = []
        output_doc = MarkdownParser().parse(output)

        original_types = [n.node_type for n in doc.top_level_nodes]
        output_types = [n.node_type for n in output_doc.top_level_nodes]
        if original_types != output_types:
            issues.append("top_level_structure_changed")

        original_urls = [
            n.meta.get("url")
            for n in doc.nodes
            if n.node_type == NodeType.IMAGE
        ]
        output_urls = [
            n.meta.get("url")
            for n in output_doc.nodes
            if n.node_type == NodeType.IMAGE
        ]
        if original_urls != output_urls:
            issues.append("image_urls_changed")

        for node in doc.nodes:
            if not n_is_protected(node.node_type):
                continue
            if node.raw.strip() and node.raw.strip() not in output:
                issues.append(f"protected_content_missing:{node.node_id}")
                break

        return ("failed" if issues else "ok"), issues


def n_is_protected(node_type: NodeType) -> bool:
    return node_type in {
        NodeType.CODE_BLOCK,
        NodeType.MATH_BLOCK,
        NodeType.MERMAID_BLOCK,
        NodeType.HTML_BLOCK,
        NodeType.YAML_FRONT_MATTER,
    }
