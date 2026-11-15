import pytest

from tech_article_translator.core.exceptions import BlockStructureError
from tech_article_translator.models import NodeType
from tech_article_translator.parsers import MarkdownParser
from tech_article_translator.translation.block_codec import ListCodec, QuoteCodec


def parse_items_and_container(text: str):
    doc = MarkdownParser().parse(text)
    container = doc.top_level_nodes[0]
    items = [n for n in doc.nodes if n.node_type == NodeType.LIST_ITEM]
    return container, items


class TestListCodecExtract:
    def test_one_segment_per_leaf_item(self):
        container, items = parse_items_and_container(
            "- alpha\n- beta\n  - beta1\n  - beta2\n- gamma\n"
        )
        segments = ListCodec().extract(items)
        assert len(segments) == len(items) == 5
        assert all(s.segment_id.endswith("#it") for s in segments)
        texts = [s.text for s in segments]
        assert "alpha" in texts and "beta1" in texts

    def test_segment_text_excludes_marker(self):
        container, items = parse_items_and_container("1. first item\n2. second\n")
        segments = ListCodec().extract(items)
        assert segments[0].text == "first item"
        assert segments[1].text == "second"


class TestListCodecRebuild:
    def test_identity_backfill(self):
        for text in (
            "- alpha\n- beta\n  - beta1\n  - beta2\n- gamma\n",
            "1. one\n2. two\n3. three\n",
        ):
            container, items = parse_items_and_container(text)
            translations = {s.segment_id: s.text for s in ListCodec().extract(items)}
            assert ListCodec().rebuild(container.raw, items, translations) == text

    def test_ordered_marker_number_preserved(self):
        container, items = parse_items_and_container("1. one\n2. two\n3. three\n")
        translations = {s.segment_id: s.text for s in ListCodec().extract(items)}
        first_id = translations and ListCodec().extract(items)[2].segment_id
        translations[first_id] = "第三项"
        result = ListCodec().rebuild(container.raw, items, translations)
        assert result.splitlines()[2] == "3. 第三项"

    def test_nested_indent_preserved(self):
        text = "- alpha\n- beta\n  - beta1\n- gamma\n"
        container, items = parse_items_and_container(text)
        translations = {s.segment_id: s.text for s in ListCodec().extract(items)}
        beta1_id = [s.segment_id for s in ListCodec().extract(items) if s.text == "beta1"][0]
        translations[beta1_id] = "贝塔一"
        result = ListCodec().rebuild(container.raw, items, translations)
        assert "  - 贝塔一" in result.splitlines()

    def test_partial_items_translate_matching_lines_only(self):
        # 传入项子集:能对上的行照常替换,对不上的行保留原文,不报错
        text = "- aaa\n- bbb\n- ccc\n"
        container, items = parse_items_and_container(text)
        translations = {f"{i.node_id}#it": i.raw[2:].strip() + "译" for i in items}
        result = ListCodec().rebuild(container.raw, items[1:], translations)
        lines = result.splitlines()
        assert lines[0] == "- aaa"
        assert lines[1] == "- bbb译"
        assert lines[2] == "- ccc译"


def parse_quote(text: str):
    doc = MarkdownParser().parse(text)
    container = doc.top_level_nodes[0]
    children = [n for n in doc.nodes if n.parent_id == container.node_id]
    return container, children


class TestQuoteCodecRebuild:
    def test_simple_line(self):
        container, children = parse_quote("> simple line\n")
        result = QuoteCodec().rebuild(container.raw, children, ["简单行\n"])
        assert result == "> 简单行\n"

    def test_lazy_continuation_each_line_prefixed(self):
        container, children = parse_quote("> first\n> second\n")
        result = QuoteCodec().rebuild(container.raw, children, ["甲\n乙\n"])
        assert result == "> 甲\n> 乙\n"

    def test_prefix_variants_preserved(self):
        container, children = parse_quote(">tight\n>\n> spaced\n")
        finals = ["紧\n", "松\n"]
        result = QuoteCodec().rebuild(container.raw, children, finals)
        assert result == ">紧\n>\n> 松\n"

    def test_nested_quote_child_final(self):
        doc = MarkdownParser().parse("> outer\n> > inner\n")
        container = doc.top_level_nodes[0]
        inner_quote = [
            n for n in doc.nodes
            if n.parent_id == container.node_id and n.node_type == NodeType.BLOCKQUOTE
        ][0]
        inner_para = [
            n for n in doc.nodes
            if n.parent_id == inner_quote.node_id and n.node_type == NodeType.PARAGRAPH
        ][0]
        para = [
            n for n in doc.nodes
            if n.parent_id == container.node_id and n.node_type == NodeType.PARAGRAPH
        ][0]
        inner_final = QuoteCodec().rebuild(inner_quote.raw, [inner_para], ["内部\n"])
        assert inner_final == "内部\n"
        result = QuoteCodec().rebuild(
            container.raw, [para, inner_quote], ["外部\n", inner_final]
        )
        assert result == "> 外部\n> > 内部\n"

    def test_children_finals_length_mismatch_raises(self):
        container, children = parse_quote("> a\n>\n> b\n")
        assert len(children) == 2
        with pytest.raises(BlockStructureError):
            QuoteCodec().rebuild(container.raw, children, ["only one\n"])

    def test_child_without_rel_lines_raises(self):
        from tech_article_translator.models import DocumentNode

        container, children = parse_quote("> a\n")
        orphan = DocumentNode(
            node_id="n9999", node_type=NodeType.PARAGRAPH, sequence=999,
            chapter_id="ch000", raw="x",
        )
        with pytest.raises(BlockStructureError):
            QuoteCodec().rebuild(container.raw, [orphan], ["x\n"])


class TestListCodecRobustMatching:
    def test_reordered_items_still_map_by_fingerprint(self):
        # 复现 Kafka 文章的错位形态:项序与行序不一致时,按指纹各自落位
        text = "- alpha\n- Auto.offset.reset\n- gamma\n"
        container, items = parse_items_and_container(text)
        shuffled = [items[2], items[0], items[1]]
        wanted = {"alpha": "甲", "Auto.offset.reset": "乙", "gamma": "丙"}
        translations = {
            f"{i.node_id}#it": wanted[ListCodec._item_text(i)] for i in shuffled
        }
        result = ListCodec().rebuild(container.raw, shuffled, translations)
        lines = result.splitlines()
        assert lines[0] == "- 甲"
        assert lines[1] == "- 乙"
        assert lines[2] == "- 丙"

    def test_item_without_matching_line_raises(self):
        text = "- alpha\n- beta\n"
        container, items = parse_items_and_container(text)
        items[0] = items[0].model_copy(update={"raw": "- ghost\n"})
        translations = {f"{i.node_id}#it": f"译{i.sequence}" for i in items}
        with pytest.raises(BlockStructureError):
            ListCodec().rebuild(container.raw, items, translations)


class TestLazyContinuationItem:
    def test_first_line_fingerprint_matches_multiline_item(self):
        # 复现 Kafka 文章形态:项带惰性续行(第二行无标记)
        from tech_article_translator.models import DocumentNode, NodeType

        item = DocumentNode(
            node_id="n0065", node_type=NodeType.LIST_ITEM, sequence=65,
            chapter_id="ch000",
            raw="- Auto.offset.reset\nKafka consumer supports only at-most-once.\n",
            meta={"marker": "-", "indent": 0},
        )
        codec = ListCodec()
        assert codec._line_belongs_to("- Auto.offset.reset\n", item)

    def test_rebuild_translates_marker_line_keeps_continuation(self):
        from tech_article_translator.models import DocumentNode, NodeType

        item = DocumentNode(
            node_id="n0065", node_type=NodeType.LIST_ITEM, sequence=65,
            chapter_id="ch000",
            raw="- Auto.offset.reset\nKafka consumer supports only at-most-once.\n",
            meta={"marker": "-", "indent": 0},
        )
        container_raw = "- enable.auto.commit\n- Auto.offset.reset\nKafka consumer supports only at-most-once.\n"
        result = ListCodec().rebuild(
            container_raw, [item], {"n0065#it": "自动重置(说明见下)"}
        )
        lines = result.splitlines()
        assert lines[0] == "- enable.auto.commit"  # 其余行不动
        assert lines[1] == "- 自动重置(说明见下)"
        assert lines[2] == "Kafka consumer supports only at-most-once."  # 续行原样
