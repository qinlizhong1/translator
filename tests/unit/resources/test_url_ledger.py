"""URL 台账:已处理文章的 URL 清单(一行一个 URL,可手动编辑),用于查重。

文件是查重的权威来源;删除一行即可允许重新翻译/润色。"""

import pytest

from tech_article_translator.resources.url_ledger import UrlLedger, normalize_url


class TestNormalizeUrl:
    @pytest.mark.parametrize(
        "raw,expected",
        [
            ("https://Example.com/Post/", "https://example.com/Post"),
            ("http://example.com/a?utm_source=x&id=2", "http://example.com/a?id=2"),
            ("https://example.com/a?fbclid=abc&utm_medium=rss", "https://example.com/a"),
            ("https://example.com/a#section", "https://example.com/a"),
            ("https://example.com", "https://example.com"),
            ("https://example.com/a/?ref=news", "https://example.com/a"),
        ],
    )
    def test_normalization_rules(self, raw, expected):
        assert normalize_url(raw) == expected

    def test_plain_url_unchanged(self):
        assert normalize_url("https://example.com/a/b") == "https://example.com/a/b"


class TestLedger:
    def test_record_and_contains_roundtrip(self, tmp_path):
        ledger = UrlLedger(tmp_path / "url_history.tsv")
        assert ledger.contains("https://example.com/post") is False
        ledger.record("https://example.com/post/")
        assert ledger.contains("https://example.com/post?utm_source=rss") is True

    def test_record_is_idempotent(self, tmp_path):
        ledger = UrlLedger(tmp_path / "url_history.tsv")
        ledger.record("https://example.com/a")
        ledger.record("https://example.com/a")  # 重复:不新增
        ledger.record("https://example.com/a/")  # 归一化后同一条:不新增
        assert (tmp_path / "url_history.tsv").read_text(encoding="utf-8").count(
            "https://example.com/a"
        ) == 1

    def test_file_holds_only_urls(self, tmp_path):
        ledger = UrlLedger(tmp_path / "url_history.tsv")
        ledger.record("https://example.com/a")
        content = (tmp_path / "url_history.tsv").read_text(encoding="utf-8")
        lines = [
            line
            for line in content.splitlines()
            if line.strip() and not line.startswith("#")
        ]
        assert lines == ["https://example.com/a"], "文件只允许 URL,不得有类型/标题/日期"

    def test_comments_and_blank_lines_ignored(self, tmp_path):
        path = tmp_path / "url_history.tsv"
        path.write_text(
            "# 注释\n"
            "\n"
            "https://example.com/a\n"
            "  https://example.com/b  \n",
            encoding="utf-8",
        )
        ledger = UrlLedger(path)
        assert ledger.contains("https://example.com/a")
        assert ledger.contains("https://example.com/b")
        assert ledger.contains("https://example.com/c") is False

    def test_manually_added_unnormalized_url_still_matches(self, tmp_path):
        path = tmp_path / "url_history.tsv"
        path.write_text("https://Example.com/Old/?utm_source=rss\n", encoding="utf-8")
        ledger = UrlLedger(path)
        assert ledger.contains("https://example.com/Old") is True

    def test_missing_file_is_empty(self, tmp_path):
        ledger = UrlLedger(tmp_path / "none.tsv")
        assert ledger.load() == []
        assert ledger.contains("https://example.com") is False


class TestEnsureFile:
    def test_ensure_creates_header_only_file(self, tmp_path):
        ledger = UrlLedger(tmp_path / "url_history.tsv")
        ledger.ensure_file()
        text = (tmp_path / "url_history.tsv").read_text(encoding="utf-8")
        assert text.startswith("#")
        assert ledger.load() == []

    def test_ensure_is_idempotent_and_keeps_records(self, tmp_path):
        ledger = UrlLedger(tmp_path / "url_history.tsv")
        ledger.record("https://example.com/a")
        before = (tmp_path / "url_history.tsv").read_text(encoding="utf-8")
        ledger.ensure_file()
        assert (tmp_path / "url_history.tsv").read_text(encoding="utf-8") == before
