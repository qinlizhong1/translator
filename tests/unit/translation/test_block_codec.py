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

    def test_item_count_mismatch_raises(self):
        text = "- a\n- b\n- c\n"
        container, items = parse_items_and_container(text)
        translations = {s.segment_id: s.text for s in ListCodec().extract(items)}
        with pytest.raises(BlockStructureError):
            ListCodec().rebuild(container.raw, items[1:], translations)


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
