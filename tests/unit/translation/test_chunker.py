import pytest

from tech_article_translator.models import ChunkConfig, NodeType
from tech_article_translator.parsers import MarkdownParser
from tech_article_translator.providers.tokens import TokenEstimator
from tech_article_translator.translation.chunker import Chunker

ARTICLE_ID = "article-1"


def make_chunker(**config_overrides) -> Chunker:
    values = {
        "max_input_tokens": 4000,
        "target_tokens_per_chunk": 500,
        "min_chunk_tokens": 50,
    }
    values.update(config_overrides)
    return Chunker(config=ChunkConfig(**values), estimator=TokenEstimator())


def paragraph(words: int, seed: int) -> str:
    body = " ".join(f"w{seed}{i:03d}" for i in range(words))
    return f"Chapter content {seed}. {body}.\n"


class TestChunkBoundaries:
    def test_no_chunk_crosses_chapters_when_sized(self):
        text = (
            "# A\n\n" + paragraph(120, 1)
            + "\n# B\n\n" + paragraph(120, 2)
            + "\n# C\n\n" + paragraph(120, 3)
        )
        doc = MarkdownParser().parse(text)
        chunks = make_chunker().build_chunks(doc, ARTICLE_ID)
        assert len(chunks) >= 3
        for chunk in chunks:
            member_chapters = {
                n.chapter_id for n in doc.top_level_nodes if n.node_id in chunk.source_node_ids
            }
            assert len(member_chapters) == 1, f"chunk {chunk.chunk_id} crosses chapters"

    def test_code_block_whole_in_exactly_one_chunk(self):
        code = "\n".join(f"    line{i} = {i}  # comment" for i in range(30))
        text = (
            "# T\n\nBefore block.\n\n```python\n" + code + "\n```\n\nAfter block.\n"
        )
        doc = MarkdownParser().parse(text)
        chunks = make_chunker(target_tokens_per_chunk=20).build_chunks(doc, ARTICLE_ID)
        code_nodes = [n for n in doc.top_level_nodes if n.node_type == NodeType.CODE_BLOCK]
        assert len(code_nodes) == 1
        owning = [
            c for c in chunks if code_nodes[0].node_id in c.source_node_ids
        ]
        assert len(owning) == 1
        # code contributes no segments
        seg_ids = {s.segment_id for c in chunks for s in c.segments}
        assert not any(s.startswith(code_nodes[0].node_id) for s in seg_ids)

    def test_top_level_coverage_no_dup_no_reorder(self):
        text = (
            "# A\n\n" + paragraph(80, 1) + paragraph(80, 2)
            + "\n# B\n\n" + paragraph(80, 3)
            + "\n```js\nlet x = 1;\n```\n\n" + paragraph(80, 4)
        )
        doc = MarkdownParser().parse(text)
        chunks = make_chunker().build_chunks(doc, ARTICLE_ID)
        joined_ids = [nid for c in chunks for nid in c.source_node_ids]
        expected = [n.node_id for n in doc.top_level_nodes]
        assert joined_ids == expected  # exact order, no dup, full coverage

    def test_every_chunk_within_max_input(self):
        text = "# A\n\n" + "\n\n".join(paragraph(100, i) for i in range(20))
        doc = MarkdownParser().parse(text)
        config_chunks = make_chunker(
            max_input_tokens=1500, target_tokens_per_chunk=400
        ).build_chunks(doc, ARTICLE_ID)
        for chunk in config_chunks:
            assert chunk.estimated_input_tokens <= 1500

    def test_long_article_multiple_chunks(self):
        text = "# A\n\n" + "\n\n".join(paragraph(150, i) for i in range(25))
        doc = MarkdownParser().parse(text)
        chunks = make_chunker().build_chunks(doc, ARTICLE_ID)
        assert len(chunks) >= 10


class TestSegments:
    def test_paragraph_and_heading_segments(self, sample_article_text):
        doc = MarkdownParser().parse(sample_article_text)
        chunks = make_chunker().build_chunks(doc, ARTICLE_ID)
        seg_ids = {s.segment_id for c in chunks for s in c.segments}
        headings = [n for n in doc.nodes if n.node_type == NodeType.HEADING]
        for heading in headings:
            assert heading.node_id in seg_ids
        # heading text excludes the "#" markers
        seg_by_id = {s.segment_id: s for c in chunks for s in c.segments}
        first_heading = headings[0]
        assert seg_by_id[first_heading.node_id].text.startswith("How CPU Cache Works")

    def test_table_segments_use_grid_ids(self, sample_article_text):
        doc = MarkdownParser().parse(sample_article_text)
        chunks = make_chunker().build_chunks(doc, ARTICLE_ID)
        seg_ids = {s.segment_id for c in chunks for s in c.segments}
        assert any("#r0c0" in sid for sid in seg_ids)
        assert any("#r3c2" in sid for sid in seg_ids)  # "Main memory" cell
        assert not any("#r2c2" in sid for sid in seg_ids)  # empty cell skipped

    def test_list_item_segments(self, sample_article_text):
        doc = MarkdownParser().parse(sample_article_text)
        chunks = make_chunker().build_chunks(doc, ARTICLE_ID)
        seg_ids = {s.segment_id for c in chunks for s in c.segments}
        items = [n for n in doc.nodes if n.node_type == NodeType.LIST_ITEM]
        assert all(f"{n.node_id}#it" in seg_ids for n in items)

    def test_image_alt_segment(self, sample_article_text):
        doc = MarkdownParser().parse(sample_article_text)
        chunks = make_chunker().build_chunks(doc, ARTICLE_ID)
        segs = {s.segment_id: s for c in chunks for s in c.segments}
        images = [n for n in doc.nodes if n.node_type == NodeType.IMAGE]
        assert segs[images[0].node_id].text == "CPU Architecture Diagram"
        assert segs[images[0].node_id].kind == "image_alt"

    def test_footnote_segment_strips_label(self, sample_article_text):
        doc = MarkdownParser().parse(sample_article_text)
        chunks = make_chunker().build_chunks(doc, ARTICLE_ID)
        segs = {s.segment_id: s for c in chunks for s in c.segments}
        footnote = [n for n in doc.nodes if n.node_type == NodeType.FOOTNOTE_DEF][0]
        text = segs[footnote.node_id].text
        assert "[^1]" not in text
        assert text.startswith("Hennessy")

    def test_inline_placeholders_in_segment_text(self):
        text = "# T\n\nUse `pip install` now.\n"
        doc = MarkdownParser().parse(text)
        chunks = make_chunker().build_chunks(doc, ARTICLE_ID)
        seg = chunks[0].segments[1]
        assert "pip install" not in seg.text
        assert "⟦P0⟧" in seg.text
        assert chunks[0].placeholder_map[seg.segment_id] == {"⟦P0⟧": "`pip install`"}

    def test_placeholder_map_covers_every_protected_segment(self, sample_article_text):
        doc = MarkdownParser().parse(sample_article_text)
        chunks = make_chunker().build_chunks(doc, ARTICLE_ID)
        for chunk in chunks:
            for seg in chunk.segments:
                if "⟦P" in seg.text:
                    assert seg.segment_id in chunk.placeholder_map
                    placeholders = chunk.placeholder_map[seg.segment_id]
                    assert placeholders and all(
                        token in seg.text for token in placeholders
                    )

    def test_overlong_paragraph_sentence_segments(self):
        sentences = " ".join(
            f"Sentence number {i} talks about caches and memory." for i in range(60)
        )
        text = "# T\n\n" + sentences + "\n"
        doc = MarkdownParser().parse(text)
        config = ChunkConfig(
            max_input_tokens=1000,
            target_tokens_per_chunk=800,
            min_chunk_tokens=50,
        )
        chunks = Chunker(config=config, estimator=TokenEstimator()).build_chunks(
            doc, ARTICLE_ID
        )
        seg_ids = [s.segment_id for c in chunks for s in c.segments]
        para = [n for n in doc.nodes if n.node_type == NodeType.PARAGRAPH][0]
        s_ids = [sid for sid in seg_ids if sid.startswith(para.node_id + "#s")]
        assert len(s_ids) >= 2
        assert para.node_id + "#s0" in s_ids

    def test_sequence_and_chunk_ids(self):
        text = "# A\n\n" + "\n\n".join(paragraph(120, i) for i in range(10))
        doc = MarkdownParser().parse(text)
        chunks = make_chunker().build_chunks(doc, ARTICLE_ID)
        assert [c.sequence for c in chunks] == list(range(1, len(chunks) + 1))
        assert len({c.chunk_id for c in chunks}) == len(chunks)
        assert all(c.article_id == ARTICLE_ID for c in chunks)


class TestOutputBudgetCoupling:
    def test_target_capped_by_half_output_budget(self):
        """分段目标必须受输出预算约束(中文输出 token 可达输入的约 2 倍,
        估算按 max_output_tokens//2 封顶),否则满载 chunk 必然 OUTPUT_TRUNCATED。
        默认 8192//2=4096 > 3800,默认行为不变。"""
        from tech_article_translator.models import ChunkConfig
        from tech_article_translator.parsers import MarkdownParser
        from tech_article_translator.providers.tokens import TokenEstimator
        from tech_article_translator.translation.chunker import Chunker

        paragraph = "word " * 60  # ~300 chars ≈ 75 tokens
        markdown = "\n\n".join([f"# T\n\n{paragraph}"] + [paragraph] * 30) + "\n"
        doc = MarkdownParser().parse(markdown)
        chunker = Chunker(
            ChunkConfig(target_tokens_per_chunk=3800, max_output_tokens=2000)
        )
        chunks = chunker.build_chunks(doc, "a-couple")
        assert len(chunks) > 1
        estimator = TokenEstimator()
        for chunk in chunks:
            if len(chunk.source_node_ids) > 1:  # 单节点是不可拆单元,允许超限
                assert chunk.estimated_input_tokens <= 1000, (
                    f"chunk {chunk.chunk_id} over half-output budget: "
                    f"{chunk.estimated_input_tokens}"
                )
