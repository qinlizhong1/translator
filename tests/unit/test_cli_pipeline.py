"""Regression: the CLI pipeline must run analysis and translation inside a
single event loop — AsyncOpenAI's connection pool is bound to the loop that
created it, and a second asyncio.run crashes with 'Event loop is closed'."""

import asyncio

from tech_article_translator.models import ArticleAnalysis, ChunkConfig
from tech_article_translator.parsers import MarkdownParser
from tech_article_translator.providers.mock_provider import MockProvider
from tech_article_translator.translation.analyzer import ArticleAnalyzer
from tech_article_translator.translation.terminology_manager import TerminologyManager
from tech_article_translator.translation.translation_engine import (
    EngineConfig,
    TranslationEngine,
)


class LoopProbeProvider(MockProvider):
    def __init__(self):
        super().__init__()
        self.loops = []

    async def analyze_article(self, system, user):
        self.loops.append(asyncio.get_running_loop())
        return await super().analyze_article(system, user)

    async def translate(self, system, user):
        self.loops.append(asyncio.get_running_loop())
        return await super().translate(system, user)


def test_pipeline_runs_analysis_and_translation_in_one_loop():
    from tech_article_translator.main import _run_pipeline

    provider = LoopProbeProvider()
    doc = MarkdownParser().parse("# T\n\nSomething to translate here.\n")
    analyzer = ArticleAnalyzer(provider=provider)
    engine = TranslationEngine(
        provider=provider,
        terminology=TerminologyManager(),
        chunk_config=ChunkConfig(),
        engine_config=EngineConfig(),
    )

    analysis, result = asyncio.run(_run_pipeline(analyzer, engine, doc))

    assert isinstance(analysis, ArticleAnalysis)
    assert result.failed_nodes == 0
    assert len(provider.loops) >= 2
    assert all(loop is provider.loops[0] for loop in provider.loops), (
        "analysis and translation ran on different event loops"
    )
