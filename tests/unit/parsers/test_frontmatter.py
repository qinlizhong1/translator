from tech_article_translator.parsers.frontmatter import split_frontmatter


class TestSplitFrontmatter:
    def test_extracts_frontmatter(self):
        text = "---\ntitle: Hello\nauthor: Jane\n---\n\nBody starts here.\n"
        fm, rest = split_frontmatter(text)
        assert fm is not None
        assert fm.startswith("---\n")
        assert fm.rstrip().endswith("---")
        assert "title: Hello" in fm
        assert rest.startswith("\n") or rest.startswith("Body")
        assert "title" not in rest

    def test_no_frontmatter(self):
        text = "# Title\n\nSome content.\n"
        fm, rest = split_frontmatter(text)
        assert fm is None
        assert rest == text

    def test_mid_document_divider_not_frontmatter(self):
        text = "# Title\n\nParagraph one.\n\n---\n\nParagraph two.\n"
        fm, rest = split_frontmatter(text)
        assert fm is None
        assert rest == text

    def test_unclosed_frontmatter_returns_none(self):
        text = "---\ntitle: Hello\n\nBody without closing fence.\n"
        fm, rest = split_frontmatter(text)
        assert fm is None
        assert rest == text
