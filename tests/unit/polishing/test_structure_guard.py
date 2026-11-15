"""StructureGuard: paragraph count, order, and heading hierarchy protection."""

import pytest

from tech_article_translator.models import NodeType
from tech_article_translator.parsers import MarkdownParser
from tech_article_translator.polishing.structure_guard import StructureGuard


DOC = (
    "# Title\n\n"
    "First paragraph body.\n\n"
    "```python\nx = 1\n```\n\n"
    "## Section\n\n"
    "Second paragraph body.\n\n"
    "- item one\n- item two\n"
)


class TestStructureGuard:
    def setup_method(self):
        self.guard = StructureGuard()
        self.original = MarkdownParser().parse(DOC)

    def test_same_structure_passes(self):
        polished = MarkdownParser().parse(
            DOC.replace("First paragraph body.", "第一段内容。")
               .replace("Second paragraph body.", "第二段内容。")
        )
        result = self.guard.check(self.original, polished)
        assert result.passed

    def test_paragraph_removed_rejected(self):
        polished = MarkdownParser().parse(
            DOC.replace("First paragraph body.\n\n", "")
        )
        result = self.guard.check(self.original, polished)
        assert not result.passed
        assert any("node_count" in v.check for v in result.violations)

    def test_paragraph_added_rejected(self):
        polished = MarkdownParser().parse(DOC + "\nExtra paragraph.\n")
        result = self.guard.check(self.original, polished)
        assert not result.passed

    def test_heading_level_changed_rejected(self):
        polished = MarkdownParser().parse(DOC.replace("## Section", "### Section"))
        result = self.guard.check(self.original, polished)
        assert not result.passed
        assert any("heading" in v.check for v in result.violations)

    def test_text_change_with_same_structure_passes(self):
        polished = MarkdownParser().parse(
            DOC.replace("item one", "项目一").replace("item two", "项目二")
        )
        result = self.guard.check(self.original, polished)
        assert result.passed

    def test_node_type_sequence_changed_rejected(self):
        polished = MarkdownParser().parse(
            DOC.replace("```python\nx = 1\n```\n\n", "Code block text.\n\n")
        )
        result = self.guard.check(self.original, polished)
        assert not result.passed
