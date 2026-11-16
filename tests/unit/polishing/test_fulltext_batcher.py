from tech_article_translator.models import NodeType
from tech_article_translator.parsers import MarkdownParser
from tech_article_translator.polishing.fulltext_batcher import build_batches
from tech_article_translator.providers.tokens import TokenEstimator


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
