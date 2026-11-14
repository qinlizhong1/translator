"""End-to-end engine test over the comprehensive fixture (spec 19.1 acceptance)."""

from tech_article_translator.core.config import EngineConfig
from tech_article_translator.models import (
    ArticleAnalysis,
    ChunkConfig,
    NodeTranslationStatus,
    NodeType,
)
from tech_article_translator.parsers import MarkdownParser
from tech_article_translator.providers.mock_provider import MockProvider
from tech_article_translator.translation.reassembler import reassemble
from tech_article_translator.translation.terminology_manager import TerminologyManager
from tech_article_translator.translation.translation_engine import TranslationEngine


def collect_inline_links(text: str) -> list[str]:
    """Cheap deterministic link-target extraction for verification."""
    import re

    return re.findall(r"\]\(([^)]+)\)", text)


async def test_fixture_end_toend_structural_acceptance(sample_article_text):
    engine = TranslationEngine(
        provider=MockProvider(),
        terminology=TerminologyManager(),
        chunk_config=ChunkConfig(
            max_input_tokens=60000,
            target_tokens_per_chunk=2800,
            min_chunk_tokens=100,
        ),
        engine_config=EngineConfig(),
    )
    doc = MarkdownParser().parse(sample_article_text)
    analysis = ArticleAnalysis(
        article_title="How CPU Cache Works",
        domain="Computer Architecture",
        summary="Caches and cache lines.",
    )
    result = await engine.translate_document(doc, analysis)
    assert result.aborted_reason is None
    assert result.failed_nodes == 0

    translatable = [n for n in doc.nodes if n.is_translatable]
    assert all(n.translation_status == NodeTranslationStatus.COMPLETED for n in translatable)

    output = reassemble(doc)

    # re-parse output: same top-level node type sequence and counts
    output_doc = MarkdownParser().parse(output)
    original_types = [n.node_type for n in doc.top_level_nodes]
    output_types = [n.node_type for n in output_doc.top_level_nodes]
    assert original_types == output_types

    # images: count, order, urls identical
    original_images = [n for n in doc.nodes if n.node_type == NodeType.IMAGE]
    output_images = [n for n in output_doc.nodes if n.node_type == NodeType.IMAGE]
    assert [i.meta["url"] for i in original_images] == [i.meta["url"] for i in output_images]

    # code blocks byte-identical
    original_code = [n.raw for n in doc.nodes if n.node_type == NodeType.CODE_BLOCK]
    output_code = [n.raw for n in output_doc.nodes if n.node_type == NodeType.CODE_BLOCK]
    assert original_code == output_code
    assert any("System.out.println" in c for c in output_code)

    # math block identical
    original_math = [n.raw for n in doc.nodes if n.node_type == NodeType.MATH_BLOCK]
    output_math = [n.raw for n in output_doc.nodes if n.node_type == NodeType.MATH_BLOCK]
    assert original_math == output_math
    assert "E = mc^2" in output

    # mermaid identical
    assert "graph TD" in output and "B{L1 Cache}" in output

    # html block identical
    assert '<div class="warning">' in output

    # link targets identical in order
    assert collect_inline_links(sample_article_text) == collect_inline_links(output)

    # heading levels sequence identical
    original_levels = [
        n.meta["level"] for n in doc.nodes if n.node_type == NodeType.HEADING
    ]
    output_levels = [
        n.meta["level"] for n in output_doc.nodes if n.node_type == NodeType.HEADING
    ]
    assert original_levels == output_levels

    # table dimensions identical
    original_tables = [n for n in doc.nodes if n.node_type == NodeType.TABLE]
    output_tables = [n for n in output_doc.nodes if n.node_type == NodeType.TABLE]
    assert len(original_tables) == len(output_tables) == 1
    assert [len(r) for r in original_tables[0].meta["grid"]] == [
        len(r) for r in output_tables[0].meta["grid"]
    ]
    original_alignment = next(
        line for line in original_tables[0].raw.splitlines()
        if set(line) <= set("|:- ")
    )
    assert original_alignment in output  # alignment row byte-identical

    # frontmatter preserved
    assert 'title: "How CPU Cache Works"' in output

    # translation actually happened (mock marked)
    assert "【MOCK】" in output

    # footnote survived with label
    assert "[^1]:" in output

    # list markers preserved
    output_lines = output.splitlines()
    assert any(line.startswith("1. ") for line in output_lines)
    assert any(line.startswith("- ") for line in output_lines)
