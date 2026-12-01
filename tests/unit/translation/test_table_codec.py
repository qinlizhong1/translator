import pytest

from tech_article_translator.core.exceptions import TableStructureError
from tech_article_translator.models import DocumentNode, NodeType
from tech_article_translator.translation.table_codec import TableCodec

RAW = (
    "| Name | Value | Note |\n"
    "|:-----|------:|:----:|\n"
    "| alpha | 1 | |\n"
    "| beta | x\\|y | last |\n"
)
GRID = [
    ["Name", "Value", "Note"],
    ["alpha", "1", ""],
    ["beta", "x\\|y", "last"],
]


def make_table_node() -> DocumentNode:
    return DocumentNode(
        node_id="n0042",
        node_type=NodeType.TABLE,
        sequence=42,
        chapter_id="ch000",
        raw=RAW,
        meta={"grid": [row[:] for row in GRID]},
    )


class TestExtract:
    def test_segments_skip_empty_cells(self):
        segments = TableCodec().extract(make_table_node())
        ids = [s.segment_id for s in segments]
        assert len(segments) == 8  # 9 cells minus 1 empty
        assert "n0042#r0c0" in ids
        assert "n0042#r1c2" not in ids  # empty cell skipped
        assert "n0042#r2c1" in ids

    def test_segment_texts_match_grid(self):
        segments = {s.segment_id: s.text for s in TableCodec().extract(make_table_node())}
        assert segments["n0042#r2c1"] == "x\\|y"
        assert segments["n0042#r0c0"] == "Name"


class TestRebuild:
    def test_identity_backfill(self):
        node = make_table_node()
        original = {s.segment_id: s.text for s in TableCodec().extract(node)}
        assert TableCodec().rebuild(node, original) == node.raw

    def test_empty_translations_raises(self):
        with pytest.raises(TableStructureError):
            TableCodec().rebuild(make_table_node(), {})

    def test_alignment_row_unchanged(self):
        node = make_table_node()
        original = {s.segment_id: s.text for s in TableCodec().extract(node)}
        translated = {k: ("中文" + v) if v else v for k, v in original.items()}
        result = TableCodec().rebuild(node, translated)
        result_lines = result.splitlines()
        assert result_lines[1] == "|:-----|------:|:----:|"

    def test_translated_cells_preserve_padding_and_escaped_pipe(self):
        node = make_table_node()
        original = {s.segment_id: s.text for s in TableCodec().extract(node)}
        translated = dict(original)
        translated["n0042#r0c0"] = "名称"
        translated["n0042#r2c1"] = "甲\\|乙"
        result_lines = TableCodec().rebuild(node, translated).splitlines()
        assert result_lines[0] == "| 名称 | Value | Note |"
        assert result_lines[3] == "| beta | 甲\\|y | last |".replace("甲\\|y", "甲\\|乙")

    def test_column_count_mismatch_raises(self):
        node = make_table_node()
        node.raw = RAW.replace("| beta | x\\|y | last |", "| beta | x\\|y |")
        original = {s.segment_id: s.text for s in TableCodec().extract(make_table_node())}
        with pytest.raises(TableStructureError):
            TableCodec().rebuild(node, original)

    def test_partial_missing_raises(self):
        node = make_table_node()
        original = {s.segment_id: s.text for s in TableCodec().extract(node)}
        del original["n0042#r2c1"]
        with pytest.raises(TableStructureError):
            TableCodec().rebuild(node, original)


class TestPipeInsideCodeSpan:
    def test_rebuild_tolerates_pipes_inside_code_spans(self):
        """GFM 规定代码段内的 | 不是列分隔符;当前实现按裸 | 切列,
        导致这种表格永远翻译失败(row width mismatch)。"""
        from tech_article_translator.models import DocumentNode, NodeType
        from tech_article_translator.translation.table_codec import TableCodec
        from tech_article_translator.parsers import MarkdownParser

        raw = "| a | b |\n|---|---|\n| `x|y` | plain |\n"
        node = next(
            n for n in MarkdownParser().parse(raw).nodes
            if n.node_type == NodeType.TABLE
        )
        cells = {
            segment.segment_id: segment.text
            for segment in TableCodec().extract(node)  # identity translations
        }
        rebuilt = TableCodec().rebuild(node, cells)
        assert rebuilt == raw
