from tech_article_translator.models import NodeType
from tech_article_translator.parsers import MarkdownParser
from tech_article_translator.translation.reassembler import reassemble


def test_untranslated_document_is_byte_identical(sample_article_text):
    doc = MarkdownParser().parse(sample_article_text)
    assert reassemble(doc) == sample_article_text


def test_trailing_no_newline_byte_identical():
    text = "# Title\n\nLast line without newline"
    doc = MarkdownParser().parse(text)
    assert reassemble(doc) == text


def test_crlf_line_endings_byte_identical():
    text = "# Title\r\n\r\nParagraph one.\r\n\r\nParagraph two.\r\n"
    doc = MarkdownParser().parse(text)
    assert reassemble(doc) == text


def test_translated_paragraph_replaces_only_its_lines():
    text = "# Title\n\nFirst paragraph.\n\nSecond paragraph.\n"
    doc = MarkdownParser().parse(text)
    paragraphs = [
        n for n in doc.top_level_nodes if n.node_type == NodeType.PARAGRAPH
    ]
    paragraphs[0].translated_content = "第一段。\n"
    result = reassemble(doc)
    lines = result.splitlines(keepends=True)
    assert "第一段。" in lines[2]
    assert "Second paragraph." in lines[4]
    assert "# Title\n" == lines[0]
    # total line count unchanged
    assert len(lines) == len(text.splitlines(keepends=True))


def test_multiple_blank_lines_between_blocks_preserved():
    text = "Para one.\n\n\n\nPara two.\n"
    doc = MarkdownParser().parse(text)
    assert reassemble(doc) == text


def test_unsorted_nodes_do_not_crash():
    text = "# T\n\nA.\n\nB.\n"
    doc = MarkdownParser().parse(text)
    doc.nodes.reverse()
    doc.top_level_nodes  # noqa: B018 - property caches nothing, reverse affects nodes list
    result = reassemble(doc)
    # property derives order from nodes; reversed order must still be re-sorted by line
    assert "# T\n" in result


def test_nodes_property_sorted_by_line_start():
    text = "# T\n\nA.\n\nB.\n"
    doc = MarkdownParser().parse(text)
    doc.nodes.reverse()
    starts = [n.line_start for n in doc.top_level_nodes if n.line_start >= 0]
    assert starts == sorted(starts)


class TestAbsorbedNodeBlankLines:
    def test_absorbed_paragraphs_do_not_leave_blank_line_runs(self):
        """全文润色合并段落后,被吸收节点(translated_content="")原有的
        分隔空行不应残留成连续空行。"""
        src = "## 章\n\n第一段甲。\n\n第二段乙。\n\n第三段丙。\n"
        doc = MarkdownParser().parse(src)
        paragraphs = [n for n in doc.top_level_nodes if n.node_type.value == "paragraph"]
        paragraphs[0].translated_content = "合并后的整段。\n"
        paragraphs[1].translated_content = ""  # absorbed
        paragraphs[2].translated_content = ""  # absorbed
        out = reassemble(doc)
        assert "\n\n\n" not in out, repr(out)
        assert "合并后的整段。" in out
