import json

import pytest

from tech_article_translator.export.markdown_exporter import MarkdownExporter
from tech_article_translator.export.report_generator import ReportGenerator
from tech_article_translator.models import NodeTranslationStatus
from tech_article_translator.parsers import MarkdownParser
from tech_article_translator.translation.quality_checker import (
    QualityChecker,
    QualityReport,
    ValidationIssue,
)
from tech_article_translator.translation.semantic_checker import SemanticIssue

DOC = (
    "# Title\n\n"
    "First paragraph body.\n\n"
    "```python\nx = 1\n```\n\n"
    "![pic](images/pic.png)\n"
)


def make_docs(translated_text: str = DOC):
    original = MarkdownParser().parse(DOC)
    translated = MarkdownParser().parse(translated_text)
    for node in translated.nodes:
        if node.is_translatable:
            node.translated_content = node.raw
            node.translation_status = NodeTranslationStatus.COMPLETED
    return original, translated


MERGED_DOC = (
    "# 标题\n\n"
    "第一段原文。\n\n"
    "第二段原文。\n\n"
    "```python\nx = 1\n```\n"
)


class TestAbsorbedNodeExport:
    """全文润色合并段落后,被吸收节点 translated_content="":导出不得判结构损坏。"""

    def test_absorbed_paragraph_exports_without_integrity_failure(self, tmp_path):
        doc = MarkdownParser().parse(MERGED_DOC)
        paragraphs = [
            n for n in doc.top_level_nodes if n.node_type.value == "paragraph"
        ]
        assert len(paragraphs) == 2
        for node in doc.top_level_nodes:
            if node.node_type.value == "heading":
                node.translated_content = node.raw
            elif node.node_type.value == "paragraph":
                node.translation_status = NodeTranslationStatus.COMPLETED
        paragraphs[0].translated_content = "两段合并后的内容。\n"
        paragraphs[1].translated_content = ""  # 被合并吸收

        result = MarkdownExporter().export(doc, tmp_path / "out")

        assert result.integrity == "ok"
        assert result.md_path is not None
        text = result.md_path.read_text(encoding="utf-8")
        assert "两段合并后的内容。" in text
        assert "第二段原文" not in text
        assert "```python\nx = 1\n```" in text


class TestReportGenerator:
    def test_quality_error_summary_fail(self):
        report = ReportGenerator().generate(
            MarkdownParser().parse(DOC),
            quality=QualityReport(
                issues=[ValidationIssue("code_changed", "error", "n3", "code changed")]
            ),
        )
        assert report["quality_summary"] == "fail"
        assert report["structure"][0]["code"] == "code_changed"

    def test_high_semantic_issue_prevents_good_summary(self):
        original, translated = make_docs()
        quality = QualityChecker().check(original, translated)
        report = ReportGenerator().generate(
            translated,
            quality=quality,
            semantic=[
                SemanticIssue("n2", "mistranslation", "s", "c", "fix", "high")
            ],
        )
        assert report["quality_summary"] != "good"
        assert report["semantic"][0]["severity"] == "high"

    def test_clean_run_is_good(self):
        original, translated = make_docs("# 标题\n\n第一段。\n\n```python\nx = 1\n```\n\n![图](images/pic.png)\n")
        quality = QualityChecker().check(original, translated)
        report = ReportGenerator().generate(translated, quality=quality, semantic=[])
        assert report["quality_summary"] == "good"


class TestExportFull:
    @pytest.fixture
    def prepared(self, tmp_path):
        (tmp_path / "src" / "images").mkdir(parents=True)
        (tmp_path / "src" / "images" / "pic.png").write_bytes(b"png")
        source = tmp_path / "src" / "doc.md"
        source.write_text(DOC, encoding="utf-8")
        original, translated = make_docs()
        return tmp_path, source, original, translated

    def test_export_full_writes_four_artifacts(self, prepared):
        tmp_path, source, original, translated = prepared
        out_dir = tmp_path / "out"
        quality = QualityChecker().check(original, translated)
        result = MarkdownExporter().export_full(
            translated,
            out_dir,
            source_dir=source.parent,
            quality=quality,
            semantic=[],
            glossary_terms=[("Cache Line", "缓存行", "缓存与内存的传输单位")],
        )
        assert result.md_path is not None
        assert list(out_dir.glob("*.md")) != []
        assert list((out_dir / "images").glob("pic-*.png"))
        glossary = (out_dir / "translation-glossary.md").read_text(encoding="utf-8")
        assert "| Cache Line | 缓存行 |" in glossary
        report = json.loads((out_dir / "translation-report.json").read_text(encoding="utf-8"))
        assert report["integrity"] == "ok"
        assert report["quality_summary"] == "good"

    def test_export_full_blocks_on_integrity_failure(self, prepared):
        tmp_path, source, original, translated = prepared
        out_dir = tmp_path / "out2"
        # damage: drop the code block from translated
        broken_text = "# 标题\n\n第一段。\n\n![图](images/pic.png)\n"
        broken = MarkdownParser().parse(broken_text)
        for node in broken.nodes:
            if node.is_translatable:
                node.translated_content = node.raw
                node.translation_status = NodeTranslationStatus.COMPLETED
        quality = QualityChecker().check(original, broken)
        assert not quality.passed
        result = MarkdownExporter().export_full(
            broken, out_dir, source_dir=source.parent,
            quality=quality, semantic=[], glossary_terms=[],
        )
        assert result.md_path is None
        report = json.loads((out_dir / "translation-report.json").read_text(encoding="utf-8"))
        assert report["integrity"] == "failed"
