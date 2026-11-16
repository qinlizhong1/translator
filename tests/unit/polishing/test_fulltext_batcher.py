from tech_article_translator.models import NodeType
from tech_article_translator.parsers import MarkdownParser
from tech_article_translator.polishing.fulltext_batcher import (
    FulltextBatch,
    build_batches,
    build_batch_input,
)
from tech_article_translator.providers.tokens import TokenEstimator
from tech_article_translator.translation.inline_protector import InlineProtector


def make_nodes(markdown: str):
    return MarkdownParser().parse(markdown).top_level_nodes


class TestBuildBatches:
    def test_h2_starts_new_batch(self):
        nodes = make_nodes("## A\n\n第一段。\n\n第二段。\n\n## B\n\n第三段。\n")
        batches = build_batches(nodes, TokenEstimator())
        assert len(batches) == 2
        assert [n.node_type for n in batches[0].nodes] == [
            NodeType.HEADING,
            NodeType.PARAGRAPH,
            NodeType.PARAGRAPH,
        ]
        assert batches[1].nodes[0].raw.startswith("## B")

    def test_oversize_batch_splits_at_budget(self):
        paragraph = "这是一段用来撑大批次体积的中文内容,反复重复以提高估算 token 数。" * 20
        markdown = f"## 章\n\n{paragraph}\n\n{paragraph}\n\n{paragraph}\n\n{paragraph}\n"
        nodes = make_nodes(markdown)
        batches = build_batches(nodes, TokenEstimator(), max_tokens=500)
        assert len(batches) > 1
        # 多节点批必须落在预算内;单节点批是不可拆单元,允许超限
        for batch in batches:
            if len(batch.nodes) > 1:
                total = sum(TokenEstimator().estimate(n.raw) for n in batch.nodes)
                assert total <= 500
        flat = [n for b in batches for n in b.nodes]
        assert flat == nodes

    def test_no_headings_single_batch(self):
        nodes = make_nodes("第一段。\n\n第二段。\n\n第三段。\n")
        batches = build_batches(nodes, TokenEstimator())
        assert len(batches) == 1
        assert len(batches[0].nodes) == 3

    def test_batches_cover_all_nodes_in_order(self):
        markdown = (
            "# 标题\n\n引言段。\n\n"
            "## A\n\n段一。\n\n```python\nx=1\n```\n\n"
            "### 小节\n\n段二。\n\n"
            "## B\n\n段三。\n\n![图](a.png)\n"
        )
        nodes = make_nodes(markdown)
        batches = build_batches(nodes, TokenEstimator())
        flat = [n for b in batches for n in b.nodes]
        assert flat == nodes


class TestBuildBatchInput:
    def _batch(self, markdown: str) -> FulltextBatch:
        nodes = MarkdownParser().parse(markdown).top_level_nodes
        return FulltextBatch(nodes=nodes)

    def test_protected_nodes_replaced_by_block_placeholders(self):
        batch = self._batch(
            "## 章\n\n这是段落一的完整内容。\n\n```python\nx = 1\n```\n\n"
            "- 列表项甲\n\n| a | b |\n|---|---|\n\n![图](a.png)\n"
        )
        result = build_batch_input(batch, InlineProtector())
        lines = [l for l in result.text.splitlines() if l.strip()]
        assert lines[0] == "## 章"
        assert lines[1] == "这是段落一的完整内容。"
        assert lines[2] == "⟦B1⟧"
        assert lines[3] == "⟦B2⟧"
        assert lines[4] == "⟦B3⟧"
        assert "```" not in result.text and "列表项" not in result.text

    def test_live_nodes_kept_verbatim_and_tracked(self):
        batch = self._batch("## 标题\n\n第一段内容完整保留。\n")
        result = build_batch_input(batch, InlineProtector())
        assert "## 标题" in result.text
        assert "第一段内容完整保留。" in result.text
        assert [n.node_type for n in result.live_nodes] == [
            NodeType.HEADING,
            NodeType.PARAGRAPH,
        ]

    def test_inline_code_protected_globally(self):
        batch = self._batch(
            "调用 `foo()` 函数。\n\n再调用 `bar()` 函数。\n"
        )
        result = build_batch_input(batch, InlineProtector())
        assert "`foo()`" not in result.text and "`bar()`" not in result.text
        assert "⟦P0⟧" in result.text and "⟦P1⟧" in result.text
        assert result.inline_placeholders["⟦P0⟧"] == "`foo()`"
        assert result.inline_placeholders["⟦P1⟧"] == "`bar()`"

    def test_english_and_tiny_fragments_skipped(self):
        batch = self._batch(
            "## 中文标题\n\nThis is pure English paragraph.\n\n好的\n\n真正的中文段落。\n"
        )
        result = build_batch_input(batch, InlineProtector())
        assert "pure English paragraph" not in result.text
        assert "好的" not in result.text
        assert "真正的中文段落。" in result.text
        skipped_ids = {n.node_id for n in result.skipped_nodes}
        english = [
            n for n in batch.nodes if "pure English" in n.raw
        ][0]
        tiny = [n for n in batch.nodes if n.raw.strip() == "好的"][0]
        assert skipped_ids == {english.node_id, tiny.node_id}

    def test_block_map_roundtrip(self):
        batch = self._batch("段落。\n\n```python\nx = 1\n```\n")
        result = build_batch_input(batch, InlineProtector())
        assert result.block_map["⟦B1⟧"] == "```python\nx = 1\n```\n"
