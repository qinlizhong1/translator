from tech_article_translator.models import NodeType
from tech_article_translator.parsers import MarkdownParser
from tech_article_translator.polishing.fulltext_batcher import (
    FulltextBatch,
    build_batches,
    build_batch_input,
    graft_batch_output,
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


class TestGraftBatchOutput:
    def _setup(self, markdown: str):
        nodes = MarkdownParser().parse(markdown).top_level_nodes
        batch = FulltextBatch(nodes=nodes)
        batch_input = build_batch_input(batch, InlineProtector())
        return batch, batch_input

    def _updates_by_node(self, markdown: str, output: str):
        batch, batch_input = self._setup(markdown)
        updates = graft_batch_output(batch, batch_input, output)
        return {u.node_id: u for u in updates}

    def test_one_to_one_mapping(self):
        markdown = "第一段内容甲。\n\n```python\nx = 1\n```\n\n第二段内容乙。\n"
        output = "第一段内容甲(润色)。\n\n⟦B1⟧\n\n第二段内容乙(润色)。\n"
        updates = self._updates_by_node(markdown, output)
        paras = [
            n for n in MarkdownParser().parse(markdown).top_level_nodes
            if n.node_type == NodeType.PARAGRAPH
        ]
        assert updates[paras[0].node_id].content == "第一段内容甲(润色)。\n"
        assert updates[paras[1].node_id].content == "第二段内容乙(润色)。\n"
        assert updates[paras[0].node_id].status == "completed"

    def test_two_sources_merged_into_one(self):
        markdown = "卷积是一种数学运算。\n\n卷积描述了系统对输入的响应过程。\n"
        output = "卷积是一种数学运算,它描述了一个系统对输入信号的响应过程。\n"
        updates = self._updates_by_node(markdown, output)
        paras = [
            n for n in MarkdownParser().parse(markdown).top_level_nodes
            if n.node_type == NodeType.PARAGRAPH
        ]
        # 贪心对齐按相似度决定合并文本落在哪个槽位(S2 相似度更高);
        # 不变量是:内容恰好出现一次,另一槽被吸收为空
        contents = [updates[p.node_id].content for p in paras]
        merged = "卷积是一种数学运算,它描述了一个系统对输入信号的响应过程。\n"
        assert contents.count(merged) == 1
        assert "" in contents

    def test_one_source_split_into_two(self):
        markdown = "这是原始段落的完整内容,包含前后两个部分,前半部分讲概念,后半部分讲应用场景。\n"
        output = (
            "这是原始段落的完整内容,包含前后两个部分,前半部分讲概念。\n\n"
            "后半部分讲应用场景。\n"
        )
        updates = self._updates_by_node(markdown, output)
        para = [
            n for n in MarkdownParser().parse(markdown).top_level_nodes
            if n.node_type == NodeType.PARAGRAPH
        ][0]
        assert updates[para.node_id].content == (
            "这是原始段落的完整内容,包含前后两个部分,前半部分讲概念。\n\n"
            "后半部分讲应用场景。\n"
        )

    def test_heading_updated_placeholder_nodes_untouched(self):
        markdown = "## 原始标题\n\n段落内容甲乙丙丁。\n\n| a | b |\n|---|---|\n"
        output = "## 润色后的标题\n\n段落内容甲乙丙丁(润色)。\n\n⟦B1⟧\n"
        batch, batch_input = self._setup(markdown)
        updates = graft_batch_output(batch, batch_input, output)
        by_node = {u.node_id: u for u in updates}
        heading = [n for n in batch.nodes if n.node_type == NodeType.HEADING][0]
        table = [n for n in batch.nodes if n.node_type == NodeType.TABLE][0]
        para = [n for n in batch.nodes if n.node_type == NodeType.PARAGRAPH][0]
        assert by_node[heading.node_id].content == "## 润色后的标题\n"
        assert table.node_id not in by_node  # 占位符节点字节透传,无 update
        assert by_node[para.node_id].content == "段落内容甲乙丙丁(润色)。\n"


class TestGlobalInlineRenumber:
    def test_across_node_renumber_never_collides_with_local_ids(self):
        """节点内 P0..Pk 重编号为全局编号时,逐 token replace 会链式污染
        (P0→P2 之后原 P2 又被改成 P4)。必须单趟替换,占位符一一对应。"""
        batch = FulltextBatch(
            nodes=MarkdownParser().parse(
                "看 `甲` 与 `乙` 两处代码。\n\n"
                "再看 `丙` 和 `丁` 和 `戊` 和 `己` 四处代码标记。\n"
            ).top_level_nodes
        )
        result = build_batch_input(batch, InlineProtector())

        assert len(result.inline_placeholders) == 6
        restoration = InlineProtector().restore(result.text, result.inline_placeholders)
        assert restoration.ok, (
            f"placeholder round-trip broken: missing={restoration.missing} "
            f"altered={restoration.altered} text={result.text}"
        )
        assert "看 `甲` 与 `乙`" in restoration.text
        assert "再看 `丙` 和 `丁` 和 `戊` 和 `己`" in restoration.text
