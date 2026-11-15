import json

from tech_article_translator.export.markdown_exporter import MarkdownExporter
from tech_article_translator.models import ChunkStatus, NodeType
from tech_article_translator.parsers import MarkdownParser


DOC_TEXT = (
    "---\ntitle: Demo\n---\n\n"
    "# Demo\n\n"
    "Hello `world` and [link](https://a.b/c).\n\n"
    "```python\nx = 1\n```\n\n"
    "![alt](images/a.png)\n"
)


def translated_doc():
    from tech_article_translator.models import NodeTranslationStatus

    doc = MarkdownParser().parse(DOC_TEXT)
    for node in doc.nodes:
        if node.is_translatable and node.node_type == NodeType.HEADING:
            node.translated_content = "# 演示\n"
        elif node.is_translatable and node.node_type == NodeType.PARAGRAPH:
            node.translated_content = "【MOCK】" + node.raw
        elif node.is_translatable and node.node_type == NodeType.IMAGE:
            node.translated_content = "![图](images/a.png)\n"
        if node.is_translatable:
            node.translation_status = NodeTranslationStatus.COMPLETED
    return doc


class TestExport:
    def test_writes_markdown_and_report(self, tmp_path):
        doc = translated_doc()
        result = MarkdownExporter().export(doc, tmp_path)
        assert result.md_path is not None
        assert result.md_path.exists()
        assert result.report_path.exists()
        assert result.md_path.name == "article.zh-CN.md"
        assert result.integrity == "ok"

    def test_untranslated_nodes_kept_original(self, tmp_path):
        doc = MarkdownParser().parse(DOC_TEXT)  # nothing translated
        result = MarkdownExporter().export(doc, tmp_path)
        content = result.md_path.read_text(encoding="utf-8")
        assert content == DOC_TEXT
        report = json.loads(result.report_path.read_text(encoding="utf-8"))
        assert report["totals"]["completed"] == 0
        assert report["totals"]["pending"] == report["totals"]["translatable"]

    def test_report_stats_match_document(self, tmp_path):
        doc = translated_doc()
        result = MarkdownExporter().export(doc, tmp_path)
        report = json.loads(result.report_path.read_text(encoding="utf-8"))
        translatable = sum(1 for n in doc.nodes if n.is_translatable)
        assert report["totals"]["translatable"] == translatable
        assert report["totals"]["completed"] == translatable

    def test_report_carries_chunk_outcomes_and_terms(self, tmp_path):
        from tech_article_translator.translation.translation_engine import ChunkOutcome

        doc = translated_doc()
        outcome = ChunkOutcome("c001", ChunkStatus.COMPLETED, 1, ["x"])
        result = MarkdownExporter().export(
            doc, tmp_path, outcomes=[outcome], terminology_used=[("Cache", "缓存")]
        )
        report = json.loads(result.report_path.read_text(encoding="utf-8"))
        assert report["chunks"][0]["chunk_id"] == "c001"
        assert report["chunks"][0]["status"] == "completed"
        assert report["terminology_used"] == [{"source": "Cache", "target": "缓存"}]

    def test_integrity_failure_blocks_markdown_output(self, tmp_path):
        doc = translated_doc()
        # simulate structural damage: translated node injected garbage removing image
        for node in doc.nodes:
            if node.node_type == NodeType.IMAGE:
                node.translated_content = "![别的](images/other.png)\n"
        result = MarkdownExporter().export(doc, tmp_path)
        assert result.integrity == "failed"
        assert result.md_path is None
        report = json.loads(result.report_path.read_text(encoding="utf-8"))
        assert report["integrity"] == "failed"


class TestTitleFilename:
    def test_custom_filename_used(self, tmp_path):
        doc = MarkdownParser().parse("# Hello\n\nWorld\n")
        result = MarkdownExporter().export(doc, tmp_path, filename="Kafka 投递语义")
        assert result.md_path.name == "Kafka 投递语义.zh-CN.md"

    def test_filename_sanitized(self, tmp_path):
        doc = MarkdownParser().parse("# Hello\n\nWorld\n")
        result = MarkdownExporter().export(
            doc, tmp_path, filename="How CPU/Cache:Works?"
        )
        assert "/" not in result.md_path.name
        assert ":" not in result.md_path.name
        assert result.md_path.name.endswith(".zh-CN.md")

    def test_default_filename_unchanged(self, tmp_path):
        doc = MarkdownParser().parse("# Hello\n\nWorld\n")
        result = MarkdownExporter().export(doc, tmp_path)
        assert result.md_path.name == "article.zh-CN.md"

    def test_long_title_truncated(self, tmp_path):
        doc = MarkdownParser().parse("# Hello\n\nWorld\n")
        result = MarkdownExporter().export(
            doc, tmp_path, filename="A" * 200
        )
        assert len(result.md_path.name) <= 110
