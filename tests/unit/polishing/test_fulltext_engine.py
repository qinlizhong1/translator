"""FulltextPolishingEngine: batching orchestration, retry, fallback."""

import pytest

from tech_article_translator.models import (
    ArticleAnalysis,
    NodeTranslationStatus,
)
from tech_article_translator.parsers import MarkdownParser
from tech_article_translator.providers.mock_provider import MockProvider
from tech_article_translator.polishing.fulltext_engine import (
    FulltextPolishingEngine,
)
from tech_article_translator.translation.terminology_manager import TerminologyManager

FULLTEXT_MARKER = "【待润色章节全文】\n"
NODE_MARKER = "【待润色段落】\n"
ECHO = "ECHO"


def _extract_after(user: str, marker: str) -> str:
    idx = user.find(marker)
    assert idx >= 0, f"marker {marker!r} not in prompt"
    text = user[idx + len(marker):]
    end = text.find("请直接输出")
    if end > 0:
        text = text[:end]
    return text.strip()


class HybridProvider(MockProvider):
    """Fulltext calls consume a scripted queue ('ECHO' = echo the section);
    per-node fallback calls echo the segment like PassThroughMock."""

    def __init__(self, fulltext_outputs):
        super().__init__()
        self.fulltext_outputs = list(fulltext_outputs)
        self.fulltext_calls = 0
        self.node_calls = 0

    async def complete(self, system, user, *, json_mode=True):
        if FULLTEXT_MARKER in user:
            self.fulltext_calls += 1
            scripted = self.fulltext_outputs.pop(0)
            if scripted == ECHO:
                return _extract_after(user, FULLTEXT_MARKER)
            return scripted
        self.node_calls += 1
        return _extract_after(user, NODE_MARKER)


def make_engine(provider) -> FulltextPolishingEngine:
    return FulltextPolishingEngine(
        provider=provider,
        terminology=TerminologyManager(),
        level="deep",
    )


def make_analysis() -> ArticleAnalysis:
    return ArticleAnalysis(article_title="测试", summary="测试摘要。")


MERGE_DOC = "# 中文标题甲\n\n第一段的完整内容在此。\n\n第二段的完整内容在此。\n"
MERGED_OUTPUT = "# 中文标题甲\n\n第一段与第二段合并后的完整内容。\n"


class TestFulltextEngine:
    async def test_successful_rewrite_grafts_nodes(self):
        provider = HybridProvider([MERGED_OUTPUT])
        engine = make_engine(provider)
        doc = MarkdownParser().parse(MERGE_DOC)

        done = []
        result = await engine.polish_document(
            doc, make_analysis(), on_chunk_done=lambda n, o: done.append(n.node_id)
        )

        assert provider.fulltext_calls == 1
        paras = [
            n for n in doc.top_level_nodes if n.node_type.value == "paragraph"
        ]
        heading = [
            n for n in doc.top_level_nodes if n.node_type.value == "heading"
        ][0]
        assert heading.translated_content == "# 中文标题甲\n"
        contents = [p.translated_content for p in paras]
        assert "第一段与第二段合并后的完整内容。\n" in contents
        assert "" in contents
        assert all(
            p.translation_status == NodeTranslationStatus.COMPLETED for p in paras
        )
        assert result.failed_nodes == 0
        assert len(done) == 3  # heading + 两个段落(含被吸收者)

    async def test_guard_failure_falls_back_to_per_node(self):
        bad = "这段输出丢掉了标题和结构,完全不符合要求。"
        provider = HybridProvider([bad, bad])
        engine = make_engine(provider)
        doc = MarkdownParser().parse(MERGE_DOC)

        result = await engine.polish_document(doc, make_analysis())

        assert provider.fulltext_calls == 2  # 初次 + 重试
        assert provider.node_calls == 3  # 回退逐段:heading + 2 段
        live = [
            n
            for n in doc.top_level_nodes
            if n.node_type.value in ("heading", "paragraph")
        ]
        assert all(n.translated_content for n in live)
        assert result.polished_nodes >= 3

    async def test_retry_succeeds_after_bad_first_response(self):
        bad = "结构不符的第一次输出。"
        provider = HybridProvider([bad, ECHO])
        engine = make_engine(provider)
        doc = MarkdownParser().parse(MERGE_DOC)

        result = await engine.polish_document(doc, make_analysis())

        assert provider.fulltext_calls == 2
        assert provider.node_calls == 0  # 无回退
        paras = [
            n for n in doc.top_level_nodes if n.node_type.value == "paragraph"
        ]
        assert all(
            p.translation_status == NodeTranslationStatus.COMPLETED for p in paras
        )
        assert all(p.translated_content for p in paras)

    async def test_manual_edit_batch_skipped(self):
        provider = HybridProvider([ECHO])
        engine = make_engine(provider)
        doc = MarkdownParser().parse(MERGE_DOC)
        manual = [
            n for n in doc.top_level_nodes if n.node_type.value == "paragraph"
        ][0]
        manual.is_manually_edited = True
        manual.translated_content = "人工定稿内容。\n"

        result = await engine.polish_document(doc, make_analysis())

        assert provider.fulltext_calls == 0
        assert manual.translated_content == "人工定稿内容。\n"  # 不被覆盖
        heading = [
            n for n in doc.top_level_nodes if n.node_type.value == "heading"
        ][0]
        assert heading.translated_content is None  # 整批跳过,其余节点也不动

    async def test_resume_skips_completed_batches(self):
        provider = HybridProvider([ECHO])
        engine = make_engine(provider)
        doc = MarkdownParser().parse(MERGE_DOC)
        for node in doc.top_level_nodes:
            if node.node_type.value in ("heading", "paragraph"):
                node.translated_content = node.raw
                node.translation_status = NodeTranslationStatus.COMPLETED

        result = await engine.polish_document(doc, make_analysis())

        assert provider.fulltext_calls == 0
        assert result.polished_nodes == 0

    async def test_no_heading_article_single_batch(self):
        provider = HybridProvider([ECHO])
        engine = make_engine(provider)
        doc = MarkdownParser().parse(
            "第一段完整内容甲。\n\n第二段完整内容乙。\n\n第三段完整内容丙。\n"
        )

        result = await engine.polish_document(doc, make_analysis())

        assert provider.fulltext_calls == 1
        assert result.failed_nodes == 0
        paras = [
            n for n in doc.top_level_nodes if n.node_type.value == "paragraph"
        ]
        assert all(p.translated_content and p.translated_content.strip() for p in paras)

    async def test_block_placeholders_do_not_trigger_fallback(self):
        # ⟦Bn⟧ 块锚点曾被 InlineProtector.restore 误报为 altered 行内占位符
        provider = HybridProvider([ECHO])
        engine = make_engine(provider)
        doc = MarkdownParser().parse(
            "# 标题甲\n\n完整段落内容在这里。\n\n```python\nx = 1\n```\n\n另一段完整内容。\n"
        )

        result = await engine.polish_document(doc, make_analysis())

        assert provider.fulltext_calls == 1
        assert provider.node_calls == 0
        assert result.failed_nodes == 0
        code = [n for n in doc.nodes if n.node_type.value == "code_block"][0]
        assert code.translated_content is None
        paras = [
            n for n in doc.top_level_nodes if n.node_type.value == "paragraph"
        ]
        assert all(p.translated_content and p.translated_content.strip() for p in paras)


class TestFulltextCancel:
    async def test_cancel_between_batches(self):
        import asyncio

        markdown = (
            "# 中文标题甲\n\n第一段完整内容在此说明。\n\n"
            "## 第二节标题乙\n\n第二段完整内容在此说明。\n"
        )
        event = asyncio.Event()

        class CancelAfterFirstBatch(HybridProvider):
            def __init__(self):
                super().__init__([ECHO, ECHO])

            async def complete(self, system, user, *, json_mode=True):
                result = await super().complete(system, user)
                if FULLTEXT_MARKER in user:
                    event.set()
                return result

        provider = CancelAfterFirstBatch()
        engine = make_engine(provider)
        doc = MarkdownParser().parse(markdown)

        result = await engine.polish_document(
            doc, make_analysis(), cancel_event=event
        )

        assert result.aborted_reason == "cancelled"
        assert provider.fulltext_calls == 1  # 第二批(H2)不再调用


class TestCrossBatchContext:
    async def test_second_batch_receives_first_batch_tail(self):
        markdown = (
            "# 中文标题甲\n\n第一章的完整内容在此说明清楚。\n\n"
            "## 第二章标题乙\n\n第二章的完整内容在此说明清楚。\n"
        )

        class CapturingProvider(HybridProvider):
            def __init__(self):
                super().__init__([ECHO, ECHO])
                self.fulltext_users = []

            async def complete(self, system, user, *, json_mode=True):
                if FULLTEXT_MARKER in user:
                    self.fulltext_users.append(user)
                return await super().complete(system, user)

        provider = CapturingProvider()
        engine = make_engine(provider)
        doc = MarkdownParser().parse(markdown)

        await engine.polish_document(doc, make_analysis())

        assert provider.fulltext_calls == 2
        second = provider.fulltext_users[1]
        assert "第一章的完整内容在此说明清楚" in second  # 上一批润色尾部注入


class TestStructuredNodePolish:
    DOC = (
        "# 中文标题甲\n\n第一段的完整内容在此。\n\n"
        "- 缓存是一种保存数据的计算机技术。\n"
        "- 缓存让数据离处理器更加接近。\n"
    )

    async def test_list_polished_after_graft(self):
        provider = HybridProvider([ECHO])
        engine = make_engine(provider)
        doc = MarkdownParser().parse(self.DOC)

        result = await engine.polish_document(doc, make_analysis())

        lists = [n for n in doc.top_level_nodes if n.node_type.value == "list"]
        assert lists, "fixture must contain a top-level list"
        assert lists[0].translated_content is not None  # 列表也被润色
        assert provider.node_calls == 1
        assert lists[0].translation_status.value == "completed"

    async def test_resume_polishes_missing_structured_nodes(self):
        provider = HybridProvider([ECHO])
        engine = make_engine(provider)
        doc = MarkdownParser().parse(self.DOC)
        for node in doc.top_level_nodes:
            if node.node_type.value in ("heading", "paragraph"):
                node.translated_content = node.raw
                node.translation_status = NodeTranslationStatus.COMPLETED
        # 模拟崩溃:列表未润色

        result = await engine.polish_document(doc, make_analysis())

        assert provider.fulltext_calls == 0  # 活节点已完成,不重跑全文
        assert provider.node_calls == 1  # 但列表补润色
        lists = [n for n in doc.top_level_nodes if n.node_type.value == "list"]
        assert lists[0].translated_content is not None


class TestProviderRetry:
    async def test_rate_limited_fulltext_batch_retries_then_succeeds(self):
        from tech_article_translator.core.exceptions import ProviderError, ProviderErrorKind

        class RateLimitedOnce(MockProvider):
            def __init__(self):
                super().__init__()
                self.fulltext_calls = 0

            async def complete(self, system, user, *, json_mode=True):
                if FULLTEXT_MARKER in user:
                    self.fulltext_calls += 1
                    if self.fulltext_calls == 1:
                        raise ProviderError(
                            ProviderErrorKind.RATE_LIMIT, "limited", retry_after=0.0
                        )
                    return _extract_after(user, FULLTEXT_MARKER)
                return _extract_after(user, NODE_MARKER)

        provider = RateLimitedOnce()
        engine = FulltextPolishingEngine(
            provider=provider,
            terminology=TerminologyManager(),
            level="deep",
            max_attempts=2,
            retry_backoff_base=0.0,
        )
        doc = MarkdownParser().parse("## 章节\n\n这是需要润色的中文段落内容。\n")
        result = await engine.polish_document(doc, make_analysis())
        assert provider.fulltext_calls == 2
        assert result.failed_nodes == 0
        assert result.polished_nodes > 0

    async def test_auth_error_still_aborts_whole_polish(self):
        from tech_article_translator.core.exceptions import ProviderError, ProviderErrorKind

        class AuthFail(MockProvider):
            async def complete(self, system, user, *, json_mode=True):
                raise ProviderError(ProviderErrorKind.AUTH, "bad key")

        engine = FulltextPolishingEngine(
            provider=AuthFail(),
            terminology=TerminologyManager(),
            level="deep",
            max_attempts=3,
            retry_backoff_base=0.0,
        )
        doc = MarkdownParser().parse("## 章节\n\n这是需要润色的中文段落内容。\n")
        with pytest.raises(ProviderError):
            await engine.polish_document(doc, make_analysis())
