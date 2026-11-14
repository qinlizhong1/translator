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
