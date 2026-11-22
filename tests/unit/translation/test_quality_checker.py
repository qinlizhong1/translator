import pytest

from tech_article_translator.parsers import MarkdownParser
from tech_article_translator.translation.quality_checker import (
    QualityChecker,
    QualityReport,
    ValidationIssue,
)


def check_pair(original_text: str, translated_text: str) -> QualityReport:
    checker = QualityChecker()
    original = MarkdownParser().parse(original_text)
    translated = MarkdownParser().parse(translated_text)
    return checker.check(original, translated)


TEXT = (
    "# Title\n\n"
    "First paragraph body.\n\n"
    "```python\nx = 1\n```\n\n"
    "## Section\n\n"
    "Second paragraph body.\n"
)


def translated(text: str = TEXT, **node_edits) -> str:
    return text


class TestBasics:
    def test_identical_document_passes(self):
        report = check_pair(TEXT, TEXT)
        assert report.passed
        assert report.issues == []

    def test_translated_text_passes(self):
        translated_text = (
            "# 标题\n\n"
            "第一段内容。\n\n"
            "```python\nx = 1\n```\n\n"
            "## 小节\n\n"
            "第二段内容。\n"
        )
        report = check_pair(TEXT, translated_text)
        assert report.passed
        assert report.issues == []

    def test_missing_node_reports_error(self):
        broken = TEXT.replace("Second paragraph body.\n", "")
        report = check_pair(TEXT, broken)
        assert not report.passed
        assert any(issue.code == "node_count_mismatch" for issue in report.issues)

    def test_reordered_nodes_report_error(self):
        reordered = (
            "# Title\n\n"
            "First paragraph body.\n\n"
            "```python\nx = 1\n```\n\n"
            "## Section\n\n"
            "Second paragraph body.\n\n"
            "Tail paragraph.\n"
        )
        original_text = (
            "# Title\n\n"
            "Tail paragraph.\n\n"
            "First paragraph body.\n\n"
            "```python\nx = 1\n```\n\n"
            "## Section\n\n"
            "Second paragraph body.\n"
        )
        report = check_pair(original_text, reordered)
        issues = [i.code for i in report.issues]
        assert "node_count_mismatch" not in issues or report.passed is False
        # order between same-type blocks changed
        assert any(code in ("node_order_changed", "node_count_mismatch") for code in issues)

    def test_heading_level_change_reports_error(self):
        demoted = TEXT.replace("## Section", "### Section")
        report = check_pair(TEXT, demoted)
        assert not report.passed
        assert any(issue.code == "heading_level_changed" for issue in report.issues)

    def test_issues_carry_node_ids(self):
        demoted = TEXT.replace("## Section", "### Section")
        report = check_pair(TEXT, demoted)
        heading_issue = next(i for i in report.issues if i.code == "heading_level_changed")
        assert heading_issue.node_id.startswith("n")
        assert heading_issue.severity == "error"


class TestValidationIssue:
    def test_fields(self):
        issue = ValidationIssue(code="x", severity="error", node_id="n1", message="msg")
        assert issue.code == "x" and issue.node_id == "n1"


class TestImageChecks:
    def test_image_url_changed_is_error(self):
        original = "# T\n\n![alt](images/a.png)\n"
        translated = "# T\n\n![alt](images/b.png)\n"
        report = check_pair(original, translated)
        assert not report.passed
        assert any(i.code == "image_url_changed" for i in report.issues)

    def test_image_count_mismatch_is_error(self):
        original = "# T\n\n![a](x.png)\n\n![b](y.png)\n"
        translated = "# T\n\n![a](x.png)\n"
        report = check_pair(original, translated)
        assert any(i.code == "image_count_mismatch" for i in report.issues)

    def test_alt_translation_not_flagged(self):
        original = "# T\n\n![CPU diagram](images/a.png)\n"
        translated = "# T\n\n![CPU 架构图](images/a.png)\n"
        report = check_pair(original, translated)
        assert report.passed

    def test_alt_deleted_is_warning(self):
        original = "# T\n\n![CPU diagram](images/a.png)\n"
        translated = "# T\n\n![](images/a.png)\n"
        report = check_pair(original, translated)
        alt_issues = [i for i in report.issues if i.code == "image_alt_changed"]
        assert alt_issues and alt_issues[0].severity == "warning"
        assert report.passed  # warning 不阻断

    def test_missing_local_file_is_warning(self, tmp_path):
        (tmp_path / "a.png").write_bytes(b"x")
        original = "# T\n\n![a](a.png)\n\n![gone](missing.png)\n"
        translated = "# T\n\n![a](a.png)\n\n![gone](missing.png)\n"
        original_doc = MarkdownParser().parse(original)
        translated_doc = MarkdownParser().parse(translated)
        report = QualityChecker().check(
            original_doc, translated_doc, source_dir=tmp_path
        )
        issues = [i for i in report.issues if i.code == "image_file_missing"]
        assert issues and issues[0].severity == "warning"
        assert report.passed


class TestProtectedChecks:
    def test_code_changed_is_error(self):
        original = "# T\n\nText.\n\n```python\nx = 1\n```\n"
        translated = "# T\n\n译文。\n\n```python\nx = 2\n```\n"
        report = check_pair(original, translated)
        assert not report.passed
        assert any(i.code == "code_changed" for i in report.issues)

    def test_code_change_on_manual_node_is_info(self):
        original = "# T\n\nText.\n\n```python\nx = 1\n```\n"
        translated = "# T\n\n译文。\n\n```python\nx = 2\n```\n"
        original_doc = MarkdownParser().parse(original)
        translated_doc = MarkdownParser().parse(translated)
        code_node = next(n for n in translated_doc.nodes if n.node_type.value == "code_block")
        report = QualityChecker().check(original_doc, translated_doc, manual_edits={code_node.node_id})
        issues = [i for i in report.issues if "code" in i.code]
        assert issues and issues[0].severity == "info"
        assert issues[0].code == "manual_edit:code"
        assert report.passed  # info 不阻断

    def test_math_changed_is_error(self):
        original = "# T\n\n$$\nE=mc^2\n$$\n"
        translated = "# T\n\n$$\nE=mc^3\n$$\n"
        report = check_pair(original, translated)
        assert any(i.code == "math_changed" for i in report.issues)

    def test_mermaid_changed_is_error(self):
        original = "# T\n\n```mermaid\ngraph TD\n  A-->B\n```\n"
        translated = "# T\n\n```mermaid\ngraph TD\n  A-->C\n```\n"
        report = check_pair(original, translated)
        assert any(i.code == "mermaid_changed" for i in report.issues)

    def test_link_target_changed_is_error(self):
        original = "# T\n\nSee [docs](https://a.b/c) now.\n"
        translated = "# T\n\n见 [文档](https://a.b/d)。\n"
        report = check_pair(original, translated)
        assert not report.passed
        assert any(i.code == "link_target_changed" for i in report.issues)

    def test_link_text_translation_ok(self):
        original = "# T\n\nSee [docs](https://a.b/c) now.\n"
        translated = "# T\n\n见 [文档](https://a.b/c)。\n"
        report = check_pair(original, translated)
        assert report.passed

    def test_table_structure_changed_is_error(self):
        original = "# T\n\n| A | B |\n|---|---|\n| 1 | 2 |\n"
        translated = "# T\n\n| 甲 | 乙 |\n|---|---|\n| 1 |\n"
        report = check_pair(original, translated)
        assert any(i.code == "table_structure_changed" for i in report.issues)


class TestNumberAndResidueChecks:
    def _docs(self, translated_paragraph: str):
        source = "# Cache\n\nThe cache line is 64 bytes and costs 90% less.\n"
        original = MarkdownParser().parse(source)
        translated = MarkdownParser().parse(source)
        for node in translated.top_level_nodes:
            if node.node_type.value == "paragraph":
                node.translated_content = translated_paragraph + "\n"
        return original, translated

    def test_changed_number_flagged_as_error(self):
        original, translated = self._docs("缓存行为 46 字节,成本降低 90%。")
        report = QualityChecker().check(original, translated)
        codes = [i.code for i in report.issues if i.code == "number_mismatch"]
        assert codes and not report.passed

    def test_preserved_numbers_pass(self):
        original, translated = self._docs("缓存行为 64 字节,成本降低 90%。")
        report = QualityChecker().check(original, translated)
        assert not any(i.code == "number_mismatch" for i in report.issues)

    def test_manually_edited_nodes_exempt(self):
        original, translated = self._docs("缓存行为 46 字节。")
        for node in translated.top_level_nodes:
            if node.node_type.value == "paragraph":
                node.is_manually_edited = True
        report = QualityChecker().check(original, translated, manual_edits={"n0002"})
        assert not any(i.code == "number_mismatch" for i in report.issues)

    def test_english_residue_flagged_as_warning(self):
        original, translated = self._docs(
            "缓存很重要。The cache is a small fast memory located close to the CPU core."
        )
        report = QualityChecker().check(original, translated)
        residues = [i for i in report.issues if i.code == "english_residue"]
        assert residues and residues[0].severity == "warning"

    def test_short_english_terms_not_flagged(self):
        original, translated = self._docs("使用 CPU 缓存与 GPU 加速。")
        report = QualityChecker().check(original, translated)
        assert not any(i.code == "english_residue" for i in report.issues)
