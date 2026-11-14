from tech_article_translator.models import TerminologyEntry
from tech_article_translator.parsers import MarkdownParser
from tech_article_translator.translation.terminology_checker import (
    TerminologyConsistencyChecker,
)


def term(source, target):
    return TerminologyEntry(id=f"t-{source}", source_term=source, target_term=target)


def check(original_text, translated_text, terms):
    original = MarkdownParser().parse(original_text)
    translated = MarkdownParser().parse(translated_text)
    return TerminologyConsistencyChecker().check(original, translated, terms)


class TestConsistency:
    def test_consistent_translation_no_issue(self):
        original = "# T\n\nThe cache line one. The cache line two.\n\nAnother cache line.\n"
        translated = "# T\n\n缓存行一。缓存行二。\n\n另一个缓存行。\n"
        issues = check(original, translated, [term("cache line", "缓存行")])
        assert issues == []

    def test_inconsistent_translations_flagged(self):
        original = "# T\n\nThe cache line is fast.\n\nThe cache line is safe.\n"
        translated = "# T\n\n缓存行很快。\n\n快取行很安全。\n"
        issues = check(original, translated, [term("cache line", "缓存行")])
        codes = [i.code for i in issues]
        assert "terminology_inconsistent" in codes
        issue = next(i for i in issues if i.code == "terminology_inconsistent")
        assert "缓存行" in issue.message

    def test_missing_required_translation_flagged(self):
        original = "# T\n\nThe cache line is fast.\n\nThe cache line is safe.\n"
        translated = "# T\n\n存储线很快。\n\n存储线很安全。\n"
        issues = check(original, translated, [term("cache line", "缓存行")])
        assert any(i.code == "terminology_missing" for i in issues)

    def test_term_appearing_once_is_skipped(self):
        original = "# T\n\nOnly one cache line mention.\n"
        translated = "# T\n\n只提了一次存储线。\n"
        issues = check(original, translated, [term("cache line", "缓存行")])
        assert issues == []

    def test_severity_is_warning(self):
        original = "# T\n\nThe cache line is fast.\n\nThe cache line is safe.\n"
        translated = "# T\n\n缓存行很快。\n\n快取行很安全。\n"
        issues = check(original, translated, [term("cache line", "缓存行")])
        assert all(i.severity == "warning" for i in issues)
