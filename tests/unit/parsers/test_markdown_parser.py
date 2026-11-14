from tech_article_translator.models import NodeType
from tech_article_translator.parsers.markdown_parser import MarkdownParser


class TestFixtureArticle:
    def test_all_element_types_present(self, sample_article_text):
        doc = MarkdownParser().parse(sample_article_text)
        types = {n.node_type for n in doc.top_level_nodes}
        expected = {
            NodeType.YAML_FRONT_MATTER,
            NodeType.HEADING,
            NodeType.PARAGRAPH,
            NodeType.IMAGE,
            NodeType.CODE_BLOCK,
            NodeType.MERMAID_BLOCK,
            NodeType.MATH_BLOCK,
            NodeType.TABLE,
            NodeType.BLOCKQUOTE,
            NodeType.LIST,
            NodeType.FOOTNOTE_DEF,
            NodeType.HTML_BLOCK,
        }
        missing = expected - types
        assert not missing, f"missing node types: {missing}"

    def test_code_blocks(self, sample_article_text):
        doc = MarkdownParser().parse(sample_article_text)
        code_blocks = [
            n for n in doc.top_level_nodes if n.node_type == NodeType.CODE_BLOCK
        ]
        langs = {n.meta.get("lang") for n in code_blocks}
        assert langs == {"java", "python"}
        for node in code_blocks:
            assert node.is_translatable is False
            assert "System.out.println" in node.raw or "load_cache_line" in node.raw

    def test_mermaid_and_math_protected(self, sample_article_text):
        doc = MarkdownParser().parse(sample_article_text)
        mermaid = [n for n in doc.nodes if n.node_type == NodeType.MERMAID_BLOCK]
        assert len(mermaid) == 1
        assert mermaid[0].is_translatable is False
        assert "graph TD" in mermaid[0].raw
        math_blocks = [n for n in doc.nodes if n.node_type == NodeType.MATH_BLOCK]
        assert len(math_blocks) == 1
        assert math_blocks[0].is_translatable is False
        assert "E = mc^2" in math_blocks[0].raw

    def test_frontmatter_node(self, sample_article_text):
        doc = MarkdownParser().parse(sample_article_text)
        fm = [n for n in doc.top_level_nodes if n.node_type == NodeType.YAML_FRONT_MATTER]
        assert len(fm) == 1
        assert fm[0].is_translatable is False
        assert fm[0].line_start == 0
        assert 'title: "How CPU Cache Works"' in fm[0].raw

    def test_html_block_protected(self, sample_article_text):
        doc = MarkdownParser().parse(sample_article_text)
        html = [n for n in doc.nodes if n.node_type == NodeType.HTML_BLOCK]
        assert len(html) == 1
        assert html[0].is_translatable is False
        assert '<div class="warning">' in html[0].raw

    def test_line_ranges_disjoint_and_ordered(self, sample_article_text):
        doc = MarkdownParser().parse(sample_article_text)
        top = sorted(doc.top_level_nodes, key=lambda n: n.line_start)
        assert top[0].line_start == 0
        total_lines = len(sample_article_text.splitlines())
        for node in top:
            assert 0 <= node.line_start < node.line_end <= total_lines
        for first, second in zip(top, top[1:]):
            assert first.line_end <= second.line_start

    def test_node_ids_unique_and_ordered(self, sample_article_text):
        doc = MarkdownParser().parse(sample_article_text)
        ids = [n.node_id for n in doc.nodes]
        assert len(ids) == len(set(ids))
        sequences = [n.sequence for n in doc.nodes]
        assert sequences == sorted(sequences)
        assert ids[0] == "n0001"

    def test_chapters_follow_headings(self, sample_article_text):
        doc = MarkdownParser().parse(sample_article_text)
        headings = [
            n for n in doc.top_level_nodes if n.node_type == NodeType.HEADING
        ]
        # fixture has preamble (frontmatter before first heading) -> ch000 untitled
        assert doc.chapters[0].title == ""
        assert len(headings) == len(doc.chapters) - 1
        for node in headings:
            assert node.meta["level"] >= 1
        titles = [c.title for c in doc.chapters]
        assert "Cache Lines" in titles
        assert "References" in titles

    def test_images(self, sample_article_text):
        doc = MarkdownParser().parse(sample_article_text)
        images = [n for n in doc.top_level_nodes if n.node_type == NodeType.IMAGE]
        assert len(images) == 2
        assert images[0].meta["url"] == "images/cpu-arch.png"
        assert images[0].meta["alt"] == "CPU Architecture Diagram"
        assert images[1].meta["url"] == "https://example.com/assets/diagram.png"
        assert images[0].is_translatable is True

    def test_container_children_have_parent(self, sample_article_text):
        doc = MarkdownParser().parse(sample_article_text)
        children = [n for n in doc.nodes if n.parent_id is not None]
        assert children
        id_set = {n.node_id for n in doc.nodes}
        for child in children:
            assert child.parent_id in id_set
        # blockquote children are paragraphs stripped of ">" prefix
        quote_children = [
            c for c in children
            if doc.node_by_id(c.parent_id).node_type == NodeType.BLOCKQUOTE
        ]
        assert quote_children
        for child in quote_children:
            assert not child.raw.startswith(">")
        # list items
        item_children = [
            c for c in children
            if doc.node_by_id(c.parent_id).node_type == NodeType.LIST
        ]
        assert len(item_children) == 6  # 3 ordered + 3 unordered leaf items
        markers = {c.meta.get("marker") for c in item_children}
        assert "-" in markers

    def test_footnote_def(self, sample_article_text):
        doc = MarkdownParser().parse(sample_article_text)
        footnotes = [
            n for n in doc.nodes if n.node_type == NodeType.FOOTNOTE_DEF
        ]
        assert len(footnotes) == 1
        assert footnotes[0].is_translatable is True
        assert "Hennessy" in footnotes[0].raw

    def test_table_grid(self, sample_article_text):
        doc = MarkdownParser().parse(sample_article_text)
        tables = [n for n in doc.top_level_nodes if n.node_type == NodeType.TABLE]
        assert len(tables) == 1
        grid = tables[0].meta["grid"]
        assert grid[0][0] == "Operation"
        assert grid[1] == ["L1 hit", "4", "Very fast"]
        assert grid[2] == ["L2 hit", "12", ""]
        assert len(grid) == 4  # header + 3 body rows


class TestMinimalSnippets:
    def test_inline_math_stays_in_paragraph(self):
        doc = MarkdownParser().parse("Value $x_i$ here.\n")
        assert [n.node_type for n in doc.top_level_nodes] == [NodeType.PARAGRAPH]

    def test_standalone_math_block(self):
        doc = MarkdownParser().parse("$$\nE=mc^2\n$$\n")
        assert doc.top_level_nodes[0].node_type == NodeType.MATH_BLOCK

    def test_footnote_reference_inline(self):
        text = "See note[^1] here.\n\n[^1]: The note text.\n"
        doc = MarkdownParser().parse(text)
        types = [n.node_type for n in doc.top_level_nodes]
        assert NodeType.FOOTNOTE_DEF in types

    def test_hr_maps_to_protected_block(self):
        doc = MarkdownParser().parse("above\n\n---\n\nbelow\n")
        hr_nodes = [
            n for n in doc.top_level_nodes
            if n.raw.strip() == "---" and n.is_translatable is False
        ]
        assert len(hr_nodes) == 1

    def test_nested_list_items_are_leaf_nodes(self):
        text = "- a\n- b\n  - b1\n  - b2\n- c\n"
        doc = MarkdownParser().parse(text)
        items = [
            n for n in doc.nodes if n.node_type == NodeType.LIST_ITEM
        ]
        assert len(items) == 5
        assert all(n.meta.get("marker") for n in items)
        # all leaf items belong to a list container
        assert all(n.parent_id for n in items)

    def test_no_heading_preamble_chapter(self):
        doc = MarkdownParser().parse("Just a paragraph.\n\n## Section\n\nText.\n")
        assert doc.chapters[0].title == ""
        assert len(doc.chapters) == 2
        assert doc.chapters[1].title == "Section"
