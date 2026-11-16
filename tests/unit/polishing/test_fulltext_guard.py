from tech_article_translator.polishing.fulltext_guard import FulltextGuard

WELL_FORMED_INPUT = (
    "## 原始标题\n\n"
    "第一段原始内容,讲述缓存的概念。\n\n"
    "⟦B1⟧\n\n"
    "第二段原始内容,数字是 42 个。\n"
)

WELL_FORMED_OUTPUT = (
    "## 润色后的标题\n\n"
    "第一段与第二段合并后的内容,讲述缓存的概念。\n\n"
    "⟦B1⟧\n\n"
    "新的第二段内容,数字是 42 个。\n"
)


class TestFulltextGuard:
    def setup_method(self):
        self.guard = FulltextGuard()

    def test_passes_on_well_formed_rewrite(self):
        result = self.guard.validate(WELL_FORMED_INPUT, WELL_FORMED_OUTPUT)
        assert result.passed, [v.detail for v in result.violations]

    def test_missing_block_placeholder_rejected(self):
        output = WELL_FORMED_OUTPUT.replace("⟦B1⟧\n\n", "")
        result = self.guard.validate(WELL_FORMED_INPUT, output)
        assert not result.passed
        assert any(v.check == "block_placeholder" for v in result.violations)

    def test_reordered_placeholders_rejected(self):
        source = "前文甲。\n\n⟦B1⟧\n\n中段文字。\n\n⟦B2⟧\n\n后文乙。\n"
        output = "前文甲。\n\n⟦B2⟧\n\n中段文字。\n\n⟦B1⟧\n\n后文乙。\n"
        result = self.guard.validate(source, output)
        assert not result.passed
        assert any(v.check == "block_placeholder" for v in result.violations)

    def test_heading_level_changed_rejected(self):
        output = WELL_FORMED_OUTPUT.replace("## 润色后的标题", "### 润色后的标题")
        result = self.guard.validate(WELL_FORMED_INPUT, output)
        assert not result.passed
        assert any(v.check == "heading_sequence" for v in result.violations)

    def test_heading_count_changed_rejected(self):
        output = WELL_FORMED_OUTPUT + "\n## 新增的小节\n\n新增内容。\n"
        result = self.guard.validate(WELL_FORMED_INPUT, output)
        assert not result.passed
        assert any(v.check == "heading_sequence" for v in result.violations)

    def test_length_inflation_rejected(self):
        inflated = (
            "## 润色后的标题\n\n"
            + "第一段与第二段合并后的内容,讲述缓存的概念。" * 10
            + "\n\n⟦B1⟧\n\n新的第二段内容,数字是 42 个。\n"
        )
        result = self.guard.validate(WELL_FORMED_INPUT, inflated)
        assert not result.passed
        assert any(v.check == "length_ratio" for v in result.violations)

    def test_changed_number_rejected(self):
        output = WELL_FORMED_OUTPUT.replace("42 个", "43 个")
        result = self.guard.validate(WELL_FORMED_INPUT, output)
        assert not result.passed
        assert any(v.check == "numbers" for v in result.violations)
