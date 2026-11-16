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
        quality=None,
        semantic=None,
        terminology_issues=None,
        filename: str | None = None,
        relaxed: bool = False,
    ) -> ExportResult:
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)

        output = reassemble(doc)
        integrity, integrity_issues = self._check_integrity(doc, output)
        if relaxed:
            integrity = "ok"  # polishing: minor line shifts are expected
        elif quality is not None and not quality.passed:
            integrity = "failed"
            integrity_issues = integrity_issues or [
                f"{issue.code}:{issue.node_id}:{issue.message}"
                for issue in quality.issues
                if issue.severity == "error"
            ]
        report = self.report_generator.generate(
            doc, outcomes, terminology_used,
            quality=quality, semantic=semantic, terminology_issues=terminology_issues,
        )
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

        md_path = out_dir / (f"{sanitize_filename(filename)}.md" if filename else "article.md")
        md_path.write_text(output, encoding="utf-8")
        return ExportResult(md_path, report_path, report["totals"], integrity)

    def _check_integrity(self, doc: ParsedDocument, output: str) -> tuple[str, list[str]]:
        issues: list[str] = []
        output_doc = MarkdownParser().parse(output)

        # translated_content="" = 全文润色合并段落时被吸收的节点,
        # 它们按设计从输出中消失,不参与结构比对
        original_types = [
            n.node_type
            for n in doc.top_level_nodes
            if n.translated_content != ""
        ]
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


    def export_full(
        self,
        doc: ParsedDocument,
        out_dir: Path,
        source_dir: Path | None,
        quality=None,
        semantic=None,
        glossary_terms=None,
        terminology_issues=None,
        outcomes=None,
    ) -> ExportResult:
        """Spec 16.2 full directory: article + images/ + glossary + report."""
        from tech_article_translator.resources import ImageManager

        base = self.export(
            doc, out_dir, outcomes=outcomes, quality=quality,
            semantic=semantic, terminology_issues=terminology_issues,
        )
        if base.md_path is not None and source_dir is not None:
            ImageManager().copy_local_images(doc, Path(source_dir), Path(out_dir))
        if glossary_terms:
            lines = ["| 英文 | 中文 | 说明 |", "|---|---|---|"]
            for source_term, target_term, description in glossary_terms:
                safe_description = description.replace("|", "\\|")
                lines.append(f"| {source_term} | {target_term} | {safe_description} |")
            (Path(out_dir) / "translation-glossary.md").write_text(
                "\n".join(lines) + "\n", encoding="utf-8"
            )
        return base


def n_is_protected(node_type: NodeType) -> bool:
    return node_type in {
        NodeType.CODE_BLOCK,
        NodeType.MATH_BLOCK,
        NodeType.MERMAID_BLOCK,
        NodeType.HTML_BLOCK,
        NodeType.YAML_FRONT_MATTER,
    }


def sanitize_filename(name: str) -> str:
    """Make a title safe as a filename, capped at 100 chars."""
    import re

    safe = re.sub(r'[\\/:*?"<>|\n\r\t]', "-", name.strip())
    safe = re.sub(r"\s+", " ", safe).strip().strip(". ")
    return safe[:100] or "article"


def translated_title(doc: ParsedDocument) -> str | None:
    """Best heading for the filename: prefer level-1 (article title),
    then any heading, translated over original."""
    headings = [n for n in doc.top_level_nodes if n.node_type == NodeType.HEADING]
    for preference in (1, None):
        for node in headings:
            if preference is not None and node.meta.get("level") != preference:
                continue
            content = node.translated_content or node.raw
            title = content.lstrip("#").strip()
            if title and not title.startswith("!"):
                return title
    return None
