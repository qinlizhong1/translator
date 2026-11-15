from datetime import datetime

import pytest
from pydantic import ValidationError

from tech_article_translator.models import (
    Article,
    ArticleAnalysis,
    Chapter,
    ChapterAnalysis,
    ChunkConfig,
    ChunkStatus,
    ChunkTranslationResult,
    DocumentNode,
    NodeType,
    NodeTranslationStatus,
    ParsedDocument,
    SegmentTranslation,
    TerminologyEntry,
    TerminologyScope,
    TerminologySuggestion,
    TranslatableSegment,
    TranslationChunk,
)


class TestNodeType:
    def test_enum_values_exact(self):
        assert NodeType.CODE_BLOCK == "code_block"
        assert NodeType.MERMAID_BLOCK == "mermaid_block"
        assert NodeType.MATH_BLOCK == "math_block"
        assert NodeType.YAML_FRONT_MATTER == "yaml_front_matter"
        assert NodeType.LIST_ITEM == "list_item"
        assert NodeType.FOOTNOTE_DEF == "footnote_def"
        assert NodeType.HTML_INLINE == "html_inline"

    def test_status_enums(self):
        assert NodeTranslationStatus.PENDING == "pending"
        assert NodeTranslationStatus.SKIPPED == "skipped"
        assert ChunkStatus.RETRYING == "retrying"
        assert ChunkStatus.CANCELLED == "cancelled"


class TestDocumentNode:
    def test_minimal_node_valid(self):
        node = DocumentNode(
            node_id="n0001",
            node_type=NodeType.PARAGRAPH,
            sequence=0,
            chapter_id="ch000",
            raw="hi",
        )
        assert node.parent_id is None
        assert node.translation_status == NodeTranslationStatus.PENDING
        assert node.translated_content is None
        assert node.line_start == -1 and node.line_end == -1
        assert node.is_translatable is True
        assert node.meta == {}

    def test_missing_node_id_raises(self):
        with pytest.raises(ValidationError):
            DocumentNode(
                node_type=NodeType.PARAGRAPH,
                sequence=0,
                chapter_id="ch000",
                raw="hi",
            )

    def test_empty_node_id_raises(self):
        with pytest.raises(ValidationError):
            DocumentNode(
                node_id="",
                node_type=NodeType.PARAGRAPH,
                sequence=0,
                chapter_id="ch000",
                raw="hi",
            )


class TestParsedDocument:
    def _make_doc(self):
        top1 = DocumentNode(
            node_id="n0001", node_type=NodeType.HEADING, sequence=0,
            chapter_id="ch000", raw="# Title",
        )
        top2 = DocumentNode(
            node_id="n0002", node_type=NodeType.PARAGRAPH, sequence=1,
            chapter_id="ch000", raw="text",
        )
        child = DocumentNode(
            node_id="n0003", node_type=NodeType.LIST_ITEM, sequence=2,
            chapter_id="ch000", raw="item", parent_id="n0004",
        )
        top3 = DocumentNode(
            node_id="n0004", node_type=NodeType.LIST, sequence=3,
            chapter_id="ch000", raw="- item",
        )
        return ParsedDocument(
            source_text="# Title\ntext\n- item",
            frontmatter_raw=None,
            nodes=[top1, top2, child, top3],
            chapters=[Chapter(chapter_id="ch000", title="Title", heading_node_id="n0001")],
        )

    def test_top_level_nodes_filters_children(self):
        doc = self._make_doc()
        assert [n.node_id for n in doc.top_level_nodes] == ["n0001", "n0002", "n0004"]

    def test_chapters_optional_summary(self):
        chapter = Chapter(chapter_id="ch001", title="Intro", heading_node_id="n0002")
        assert chapter.summary == ""


class TestTranslationModels:
    def test_segment_defaults(self):
        seg = TranslatableSegment(segment_id="n0001", node_id="n0001", text="hi")
        assert seg.kind == "text"
        st = SegmentTranslation(segment_id="n0001", translated_text="你好")
        assert st.issues == []

    def test_chunk_translation_result(self):
        result = ChunkTranslationResult(chunk_id="c001", translations=[])
        assert result.issues == []

    def test_article_analysis_roundtrip(self):
        analysis = ArticleAnalysis(
            article_title="T",
            domain="Computer Architecture",
            summary="s",
            translation_style="professional",
            chapters=[ChapterAnalysis(chapter_id="ch000", title="Intro", summary="i")],
            terminology=[TerminologySuggestion(source="Cache", target="缓存")],
        )
        dumped = analysis.model_dump()
        assert dumped["terminology"][0]["source"] == "Cache"

    def test_translation_chunk_defaults(self):
        chunk = TranslationChunk(
            chunk_id="c0001", article_id="a1", chapter_id="ch000", sequence=0,
            source_node_ids=["n0001"], source_text="hello",
            estimated_input_tokens=10, estimated_output_tokens=20,
        )
        assert chunk.translation_status == ChunkStatus.PENDING
        assert chunk.previous_context == ""
        assert chunk.terminology_snapshot == []
        assert chunk.segments == []
        assert chunk.translated_result is None

    def test_chunk_config_defaults(self):
        config = ChunkConfig()
        assert config.max_input_tokens == 60000
        assert config.target_tokens_per_chunk == 3800
        assert config.max_concurrency == 1


class TestTerminology:
    def test_entry_valid(self):
        entry = TerminologyEntry(id="t1", source_term="Cache", target_term="缓存")
        assert entry.scope == TerminologyScope.GLOBAL
        assert entry.enabled is True
        assert entry.priority == 0

    def test_empty_source_term_raises(self):
        with pytest.raises(ValidationError):
            TerminologyEntry(id="t1", source_term="", target_term="缓存")


class TestArticle:
    def test_article_defaults(self):
        article = Article(
            id="a1", title="T", source_type="markdown", original_content="abc",
            original_content_hash="x" * 64,
        )
        assert article.language == "en"
        assert article.status == "created"
        assert isinstance(article.created_at, datetime)
        assert article.source_path is None and article.source_url is None

    def test_invalid_source_type_raises(self):
        with pytest.raises(ValidationError):
            Article(
                id="a1", title="T", source_type="pdf", original_content="abc",
                original_content_hash="x" * 64,
            )
