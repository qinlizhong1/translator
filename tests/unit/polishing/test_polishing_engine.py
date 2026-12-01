"""PolishingEngine: end-to-end polish with SemanticGuard + StructureGuard."""

import pytest

from tech_article_translator.core.config import EngineConfig
from tech_article_translator.models import ChunkConfig
from tech_article_translator.models import ArticleAnalysis
from tech_article_translator.parsers import MarkdownParser
from tech_article_translator.providers.mock_provider import MockProvider
from tech_article_translator.polishing.polishing_engine import (
    PolishResult,
    PolishingEngine,
)
from tech_article_translator.translation.terminology_manager import TerminologyManager

CHINESE_DOC = (
    "# CPU 缓存的工作原理\n\n"
    "CPU 缓存行的大小通常为 64 字节。\n\n"
    "当 CPU 读取数据的时候,如果缓存命中的话,延迟为 4 纳秒。\n\n"
    "## 缓存层级\n\n"
    "L1 缓存是最快的一层,但它的容量也是最小的。\n\n"
    "L2 缓存比 L1 要慢一些,但容量更大,通常为 256 KB。\n\n"
    "L3 缓存由多个核心共享,容量可以达到 8 MB。\n"
)


class PolishingMockProvider(MockProvider):
    """Deterministic polish: prefix 【POLISH】 and swap some phrasing."""

    async def complete(self, system, user, *, json_mode=True):
        return await super().complete(system, user, json_mode=False)

    async def translate(self, system, user):
        return await super().translate(system, user)


class PassThroughMock(MockProvider):
    """Echo the input text as a valid 'polish' (identity = safest mock)."""

    async def complete(self, system, user, *, json_mode=True):
        # 提取【待润色段落】之后的内容并原样返回
        marker = "【待润色段落】\n"
        idx = user.find(marker)
        if idx >= 0:
            text = user[idx + len(marker):]
            # 截取到"请直接输出"提示之前
            end = text.find("请直接输出")
            if end > 0:
                text = text[:end].strip()
            return text
        return user


def make_engine(provider=None) -> PolishingEngine:
    return PolishingEngine(
        provider=provider or PassThroughMock(),
        terminology=TerminologyManager(),
        chunk_config=ChunkConfig(target_tokens_per_chunk=3800),
        polishing_config=EngineConfig(style="professional"),
    )


def make_analysis() -> ArticleAnalysis:
    return ArticleAnalysis(
        article_title="CPU 缓存的工作原理",
        domain="Computer Architecture",
        summary="关于 CPU 缓存体系结构的中文技术文章。",
    )


class TestPolishDocument:
    async def test_polish_completes_all_translatable_nodes(self):
        engine = make_engine()
        doc = MarkdownParser().parse(CHINESE_DOC)
        result = await engine.polish_document(doc, make_analysis())
        assert result.aborted_reason is None
        assert result.failed_nodes == 0
        leaf_types = {'paragraph', 'heading', 'list_item', 'image', 'footnote_def'}
        leaves = [n for n in doc.nodes if n.is_translatable and n.node_type.value in leaf_types]
        assert all(n.translated_content for n in leaves), (
            f'unpolished: {[(n.node_id, n.node_type.value) for n in leaves if not n.translated_content]}'
        )

    async def test_structure_preserved(self):
        engine = make_engine()
        doc = MarkdownParser().parse(CHINESE_DOC)
        await engine.polish_document(doc, make_analysis())
        from tech_article_translator.translation.reassembler import reassemble
        output = reassemble(doc)
        output_doc = MarkdownParser().parse(output)
        orig_types = [n.node_type for n in MarkdownParser().parse(CHINESE_DOC).top_level_nodes]
        out_types = [n.node_type for n in output_doc.top_level_nodes]
        assert orig_types == out_types

    async def test_semantic_guard_rejects_number_change(self):
        class BadPolishProvider(MockProvider):
            async def complete(self, system, user, *, json_mode=True):
                # 返回篡改数字的润色结果
                return "缓存行的大小通常为 128 字节,延迟为 8 纳秒。"

        engine = make_engine(BadPolishProvider())
        doc = MarkdownParser().parse(CHINESE_DOC)
        result = await engine.polish_document(doc, make_analysis())
        # L1 应拒绝含数字变化的段落
        assert result.failed_nodes > 0 or result.guard_rejections > 0
        # 原文保留
        assert "64 字节" in doc.source_text

    async def test_on_chunk_done_callback(self):
        engine = make_engine()
        doc = MarkdownParser().parse(CHINESE_DOC)
        outcomes = []
        await engine.polish_document(
            doc, make_analysis(), on_chunk_done=lambda c, o: outcomes.append(o)
        )
        assert outcomes  # at least one chunk processed

    async def test_protected_nodes_untouched(self):
        code_doc = (
            "# T\n\n段落文字。\n\n```python\nx = 1\n```\n\n另一个段落。\n"
        )
        engine = make_engine()
        doc = MarkdownParser().parse(code_doc)
        await engine.polish_document(doc, make_analysis())
        from tech_article_translator.models import NodeType
        code = [n for n in doc.nodes if n.node_type == NodeType.CODE_BLOCK][0]
        assert code.translated_content is None  # 不润色受保护节点
        assert code.raw == "```python\nx = 1\n```\n"


class TestPolishNodes:
    async def test_polish_nodes_targets_subset(self):
        calls = []

        class CountingPassThrough(PassThroughMock):
            async def complete(self, system, user, *, json_mode=True):
                calls.append(user)
                return await super().complete(system, user)

        engine = make_engine(CountingPassThrough())
        doc = MarkdownParser().parse(CHINESE_DOC)
        paragraphs = [
            n for n in doc.top_level_nodes if n.node_type.value == "paragraph"
        ]
        subset = paragraphs[:2]

        result = await engine.polish_nodes(subset, doc, make_analysis())

        assert len(calls) == 2
        assert result.polished_nodes == 2
        assert all(n.translated_content for n in subset)
        untouched = [
            n
            for n in doc.top_level_nodes
            if n not in subset and n.node_type.value == "paragraph"
        ]
        assert untouched
        assert all(n.translated_content is None for n in untouched)


class TestCancel:
    async def test_cancel_before_start_skips_everything(self):
        import asyncio

        calls = []

        class Counting(PassThroughMock):
            async def complete(self, system, user, *, json_mode=True):
                calls.append(user)
                return await super().complete(system, user)

        engine = make_engine(Counting())
        doc = MarkdownParser().parse(CHINESE_DOC)
        event = asyncio.Event()
        event.set()

        result = await engine.polish_document(doc, make_analysis(), cancel_event=event)

        assert calls == []
        assert result.aborted_reason == "cancelled"
        assert result.polished_nodes == 0

    async def test_cancel_midway_stops_remaining_nodes(self):
        import asyncio

        event = asyncio.Event()

        class CancelAfterFirst(PassThroughMock):
            async def complete(self, system, user, *, json_mode=True):
                event.set()
                return await super().complete(system, user)

        engine = make_engine(CancelAfterFirst())
        doc = MarkdownParser().parse(CHINESE_DOC)

        result = await engine.polish_document(doc, make_analysis(), cancel_event=event)

        assert result.aborted_reason == "cancelled"
        assert result.polished_nodes == 1  # 第一个节点完成后取消,其余不再调用


class TestProviderRetry:
    async def test_rate_limited_node_retries_then_succeeds(self):
        from tech_article_translator.core.exceptions import ProviderError, ProviderErrorKind

        state = {"calls": 0}

        class RateLimitedOnce(PassThroughMock):
            async def complete(self, system, user, *, json_mode=True):
                state["calls"] += 1
                if state["calls"] == 1:
                    raise ProviderError(
                        ProviderErrorKind.RATE_LIMIT, "limited", retry_after=0.0
                    )
                return await super().complete(system, user, json_mode=json_mode)

        provider = RateLimitedOnce()
        engine = PolishingEngine(
            provider=provider,
            terminology=TerminologyManager(),
            polishing_config=EngineConfig(
                max_attempts=2, retry_backoff_base=0.0, style="professional"
            ),
        )
        doc = MarkdownParser().parse(CHINESE_DOC)
        result = await engine.polish_document(doc, make_analysis())
        assert state["calls"] >= 2
        assert result.failed_nodes == 0
        assert result.polished_nodes > 0
