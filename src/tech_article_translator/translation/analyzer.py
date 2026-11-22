"""Full-article analysis: short articles in one call, long articles in
chapter batches (concurrency-bounded) followed by a single merge call.

Failures raise; nothing is ever fabricated.
"""

import asyncio
import logging

from pydantic import ValidationError

from tech_article_translator.core.exceptions import ProviderError, ProviderErrorKind
from tech_article_translator.models import (
    ArticleAnalysis,
    ChapterAnalysis,
    ParsedDocument,
    TerminologySuggestion,
)
from tech_article_translator.providers.base import BaseLLMProvider
from tech_article_translator.providers.tokens import TokenEstimator
from tech_article_translator.translation.prompt_manager import PROMPT_MANAGER
from tech_article_translator.translation.response_parser import parse_json_payload

logger = logging.getLogger("tech_article_translator.translation.analyzer")


class ArticleAnalyzer:
    def __init__(
        self,
        provider: BaseLLMProvider,
        estimator: TokenEstimator | None = None,
        chapter_batch_tokens: int = 12000,
    ) -> None:
        self.provider = provider
        self.estimator = estimator or TokenEstimator()
        self.chapter_batch_tokens = chapter_batch_tokens

    async def analyze(self, doc: ParsedDocument) -> ArticleAnalysis:
        chapters = self._chapter_texts(doc)
        total_tokens = sum(tokens for _, _, tokens, _ in chapters)
        if total_tokens <= self.chapter_batch_tokens:
            return self._sanitized(await self._analyze_group(chapters), doc)

        groups = self._pack_groups(chapters)
        semaphore = asyncio.Semaphore(max(1, self.provider.config.concurrency))

        async def run(group):
            async with semaphore:
                return await self._analyze_group(group)

        results = await asyncio.gather(*(run(group) for group in groups))
        return self._sanitized(await self._merge(results), doc)

    @staticmethod
    def _sanitized(analysis: ArticleAnalysis, doc: ParsedDocument) -> ArticleAnalysis:
        """模型偶尔把图片/链接行当标题(实测:article_title 为 ![..](..))。
        标题被污染或缺失时回退到解析器给出的首个标题——它来自真实
        heading 节点,不可能被污染。"""
        title = (analysis.article_title or "").strip()
        if title and not title.startswith("!") and not title.startswith("http"):
            return analysis
        fallback = next(
            (c.title.strip() for c in doc.chapters if c.title.strip()), ""
        )
        if fallback:
            analysis = analysis.model_copy(update={"article_title": fallback})
        return analysis

    def _chapter_texts(self, doc: ParsedDocument) -> list[tuple[str, str, int, str]]:
        """Return (chapter_id, title, token_estimate, raw_text) per chapter."""
        by_chapter: dict[str, list[str]] = {}
        for node in doc.top_level_nodes:
            if node.node_type.value == "yaml_front_matter":
                continue
            by_chapter.setdefault(node.chapter_id, []).append(node.raw)
        chapters = []
        for chapter in doc.chapters:
            raw = "".join(by_chapter.get(chapter.chapter_id, []))
            chapters.append(
                (chapter.chapter_id, chapter.title, self.estimator.estimate(raw), raw)
            )
        return chapters

    def _pack_groups(
        self, chapters: list[tuple[str, str, int, str]]
    ) -> list[list[tuple[str, str, int, str]]]:
        groups: list[list[tuple[str, str, int, str]]] = []
        current: list[tuple[str, str, int, str]] = []
        current_tokens = 0
        for chapter in chapters:
            chapter_id, _, tokens, _ = chapter
            if current and current_tokens + tokens > self.chapter_batch_tokens:
                groups.append(current)
                current = []
                current_tokens = 0
            current.append(chapter)
            current_tokens += tokens
        if current:
            groups.append(current)
        return groups

    async def _analyze_group(
        self, chapters: list[tuple[str, str, int, str]]
    ) -> ArticleAnalysis:
        body = "\n\n".join(
            f"[{chapter_id}] {title}\n{raw}" for chapter_id, title, _, raw in chapters
        )
        title = chapters[0][1] if len(chapters) == 1 else "（多章节合并分析）"
        system, user = PROMPT_MANAGER.build_analysis(
            chapter_title=title,
            chapter_text=body,
            chapter_ids=[chapter_id for chapter_id, _, _, _ in chapters],
        )
        raw = await self.provider.analyze_article(system, user)
        return self._validated(raw, context=f"chapter group {[c[0] for c in chapters]}")

    async def _merge(self, results: list[ArticleAnalysis]) -> ArticleAnalysis:
        chapter_summaries = [
            (chapter.chapter_id, chapter.title, chapter.summary)
            for result in results
            for chapter in result.chapters
        ]
        system, user = PROMPT_MANAGER.build_analysis_merge(chapter_summaries)
        merged = self._validated(await self.provider.analyze_article(system, user), context="merge")

        issues: list[str] = list(merged.issues)
        terminology: list[TerminologySuggestion] = []
        by_source: dict[str, TerminologySuggestion] = {}
        for result in results:
            for suggestion in result.terminology:
                existing = by_source.get(suggestion.source)
                if existing is None:
                    by_source[suggestion.source] = suggestion
                    terminology.append(suggestion)
                elif existing.target != suggestion.target:
                    issues.append(
                        f"terminology_conflict:{suggestion.source}"
                        f"({existing.target} vs {suggestion.target})"
                    )
        for suggestion in merged.terminology:
            if suggestion.source not in by_source:
                by_source[suggestion.source] = suggestion
                terminology.append(suggestion)

        known_ids = {chapter_id for chapter_id, _, _ in chapter_summaries}
        chapters = [c for c in merged.chapters if c.chapter_id in known_ids]
        if not chapters:
            chapters = [
                ChapterAnalysis(chapter_id=cid, title=title, summary=summary)
                for cid, title, summary in chapter_summaries
            ]
        return ArticleAnalysis(
            article_title=merged.article_title,
            domain=merged.domain,
            summary=merged.summary,
            translation_style=merged.translation_style,
            chapters=chapters,
            terminology=terminology,
            issues=issues,
        )

    def _validated(self, raw: str, context: str) -> ArticleAnalysis:
        payload = parse_json_payload(raw)
        try:
            return ArticleAnalysis.model_validate(payload)
        except ValidationError as error:
            raise ProviderError(
                ProviderErrorKind.INVALID_RESPONSE,
                f"analysis schema invalid ({context}): {error}",
            ) from error
