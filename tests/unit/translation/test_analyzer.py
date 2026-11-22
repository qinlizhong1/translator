import asyncio
import json

import pytest

from tech_article_translator.core.config import ProviderConfig
from tech_article_translator.core.exceptions import ProviderError, ProviderErrorKind
from tech_article_translator.models import ArticleAnalysis
from tech_article_translator.parsers import MarkdownParser
from tech_article_translator.providers.base import BaseLLMProvider
from tech_article_translator.providers.tokens import TokenEstimator
from tech_article_translator.translation.analyzer import ArticleAnalyzer
from tech_article_translator.translation.prompt_manager import PROMPT_MANAGER


class FakeProvider(BaseLLMProvider):
    name = "fake"

    def __init__(self, concurrency: int = 2, analysis_response: str | None = None,
                 merge_response: str | None = None, delay: float = 0.0):
        super().__init__(ProviderConfig(name="fake", model="fake", concurrency=concurrency))
        self.analysis_calls: list[str] = []
        self.merge_calls: list[str] = []
        self.max_concurrent = 0
        self._active = 0
        self._delay = delay
        self._analysis_response = analysis_response
        self._merge_response = merge_response

    async def complete(self, system, user, *, json_mode=True):
        if "汇总" in system:
            self.merge_calls.append(user)
            if self._merge_response:
                return self._merge_response
            return json.dumps(
                {
                    "article_title": "Long Article",
                    "domain": "Systems",
                    "summary": "全局摘要",
                    "translation_style": "professional",
                    "chapters": [],
                    "terminology": [{"source": "Cache", "target": "缓存", "description": ""}],
                },
                ensure_ascii=False,
            )
        self._active += 1
        self.max_concurrent = max(self.max_concurrent, self._active)
        if self._delay:
            await asyncio.sleep(self._delay)
        self._active -= 1
        self.analysis_calls.append(user)
        if self._analysis_response is not None:
            return self._analysis_response
        import re

        ids = re.findall(r"【章节 ID】(ch\d+)", user)
        chapters = [
            {"chapter_id": cid, "title": f"Chapter {cid}", "summary": f"摘要 {cid}"}
            for cid in ids
        ]
        return json.dumps(
            {
                "article_title": "Long Article",
                "domain": "Systems",
                "summary": "s",
                "translation_style": "professional",
                "chapters": chapters,
                "terminology": [
                    {"source": "Cache Line", "target": "缓存行", "description": ""}
                ],
            },
            ensure_ascii=False,
        )

    async def translate(self, system, user):
        return ""

    async def analyze_article(self, system, user):
        return await self.complete(system, user)

    async def summarize_context(self, system, user):
        return ""

    async def check_translation(self, system, user):
        return ""


def short_doc() -> "object":
    return MarkdownParser().parse("# Cache\n\nCache lines are 64 bytes.\n")


def long_doc(chapters: int = 12, words: int = 60) -> "object":
    parts = []
    for i in range(chapters):
        body = " ".join(f"memory{i}{j}" for j in range(words))
        parts.append(f"# Chapter {i}\n\n{body}.\n")
    return MarkdownParser().parse("\n".join(parts))


class TestShortArticles:
    async def test_single_call_for_short_article(self):
        provider = FakeProvider()
        analyzer = ArticleAnalyzer(provider=provider, estimator=TokenEstimator(),
                                   chapter_batch_tokens=12000)
        analysis = await analyzer.analyze(short_doc())
        assert len(provider.analysis_calls) == 1
        assert len(provider.merge_calls) == 0
        assert isinstance(analysis, ArticleAnalysis)
        assert analysis.terminology


class TestLongArticles:
    async def test_batched_chapters_plus_merge(self):
        provider = FakeProvider(concurrency=2)
        analyzer = ArticleAnalyzer(provider=provider, estimator=TokenEstimator(),
                                   chapter_batch_tokens=400)
        analysis = await analyzer.analyze(long_doc())
        assert len(provider.analysis_calls) >= 2
        assert len(provider.merge_calls) == 1
        # merge input contains chapter summaries from batches
        merge_user = provider.merge_calls[0]
        assert "ch001" in merge_user
        # all chapters represented in final analysis
        chapter_ids = {c.chapter_id for c in analysis.chapters}
        assert len(chapter_ids) >= 12

    async def test_concurrency_bounded_by_semaphore(self):
        provider = FakeProvider(concurrency=2, delay=0.01)
        analyzer = ArticleAnalyzer(provider=provider, estimator=TokenEstimator(),
                                   chapter_batch_tokens=200)
        await analyzer.analyze(long_doc())
        assert provider.max_concurrent <= 2

    async def test_terminology_dedupe_and_conflict_recorded(self):
        provider = FakeProvider()
        provider._merge_response_override = None

        analyzer = ArticleAnalyzer(provider=provider, estimator=TokenEstimator(),
                                   chapter_batch_tokens=400)

        # make two batches return conflicting translations for the same term
        original_complete = provider.complete

        conflict_shown = {"done": False}

        async def complete(system, user, *, json_mode=True):
            raw = await original_complete(system, user, json_mode=json_mode)
            if "汇总" in system:
                return raw
            data = json.loads(raw)
            if not conflict_shown["done"]:
                data["terminology"] = [
                    {"source": "Cache Line", "target": "缓存行", "description": ""},
                    {"source": "Cache Line", "target": "高速缓存行", "description": ""},
                ]
                conflict_shown["done"] = True
            else:
                data["terminology"] = [
                    {"source": "Cache Line", "target": "缓存行", "description": ""},
                    {"source": "Cache", "target": "缓存", "description": ""},
                ]
            return json.dumps(data, ensure_ascii=False)

        provider.complete = complete
        analysis = await analyzer.analyze(long_doc())
        sources = [t.source for t in analysis.terminology]
        assert sources.count("Cache Line") == 1
        assert analysis.issues

    async def test_bad_json_raises_without_fabrication(self):
        provider = FakeProvider(analysis_response="not json at all {{{")
        analyzer = ArticleAnalyzer(provider=provider, estimator=TokenEstimator(),
                                   chapter_batch_tokens=12000)
        with pytest.raises(ProviderError) as exc_info:
            await analyzer.analyze(short_doc())
        assert exc_info.value.kind == ProviderErrorKind.INVALID_RESPONSE

    async def test_analysis_prompt_carries_chapter_ids(self):
        provider = FakeProvider()
        analyzer = ArticleAnalyzer(provider=provider, estimator=TokenEstimator(),
                                   chapter_batch_tokens=200)
        await analyzer.analyze(long_doc(chapters=3))
        assert "【章节 ID】ch001" in provider.analysis_calls[0]


class TestAnalysisSanitization:
    DOC = "# 真实标题\n\n第一段正文内容,讲述缓存的概念。\n\n## 小节\n\n更多内容在此展开说明。\n"

    def _analyzer(self, junk_title):
        from tech_article_translator.translation.analyzer import ArticleAnalyzer

        class JunkProvider:
            config = type("C", (), {"concurrency": 1})()

            async def analyze_article(self, system, user):
                import json

                return json.dumps(
                    {
                        "article_title": junk_title,
                        "domain": "X",
                        "summary": "s",
                        "translation_style": "professional",
                        "chapters": [],
                        "terminology": [],
                    },
                    ensure_ascii=False,
                )

        return ArticleAnalyzer(provider=JunkProvider())

    async def test_image_markdown_title_replaced_by_first_heading(self):
        analyzer = self._analyzer("![一个标题](https://substackcdn.com/x)")
        analysis = await analyzer.analyze(
            __import__("tech_article_translator.parsers", fromlist=["MarkdownParser"]).MarkdownParser().parse(self.DOC)
        )
        assert analysis.article_title == "真实标题"

    async def test_empty_title_falls_back_to_heading(self):
        analyzer = self._analyzer("")
        analysis = await analyzer.analyze(
            __import__("tech_article_translator.parsers", fromlist=["MarkdownParser"]).MarkdownParser().parse(self.DOC)
        )
        assert analysis.article_title == "真实标题"

    async def test_good_title_kept(self):
        analyzer = self._analyzer("模型给的好标题")
        analysis = await analyzer.analyze(
            __import__("tech_article_translator.parsers", fromlist=["MarkdownParser"]).MarkdownParser().parse(self.DOC)
        )
        assert analysis.article_title == "模型给的好标题"


def test_analysis_prompt_is_language_neutral():
    from tech_article_translator.translation.prompt_manager import PROMPT_MANAGER

    system, _ = PROMPT_MANAGER.build_analysis("t", "body", ["ch000"])
    assert "英文技术文章" not in system
    assert "中文译文" in system or "语言" in system
