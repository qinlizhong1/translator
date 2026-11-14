from pathlib import Path

from tech_article_translator.models import NodeType
from tech_article_translator.parsers import MarkdownParser
from tech_article_translator.resources.image_manager import ImageManager


def make_doc(text: str):
    return MarkdownParser().parse(text)


class TestCollect:
    def test_only_local_relative_collected(self):
        doc = make_doc(
            "# T\n\n"
            "![a](images/a.png)\n\n"
            "![b](https://example.com/b.png)\n\n"
            "![c](data:image/png;base64,AAAA)\n\n"
            "![d](/absolute/path/d.png)\n\n"
            "Inline ![e](assets/e.jpg) in text.\n"
        )
        urls = ImageManager().collect_local_images(doc)
        assert urls == ["images/a.png", "assets/e.jpg"]


class TestCopy:
    def _write(self, path: Path, content: bytes) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return path

    def test_copy_preserves_relative_path(self, tmp_path):
        source_dir = tmp_path / "src"
        self._write(source_dir / "images" / "a.png", b"png-bytes-a")
        output_dir = tmp_path / "out"

        doc = make_doc("# T\n\n![a](images/a.png)\n")
        result = ImageManager().copy_local_images(doc, source_dir, output_dir)

        copied_path = output_dir / "images" / "a.png"
        assert copied_path.read_bytes() == b"png-bytes-a"
        assert ("images/a.png", copied_path) in result.copied
        assert result.missing == [] and result.renamed == []

    def test_same_name_different_content_renames(self, tmp_path):
        source_dir = tmp_path / "src"
        self._write(source_dir / "images" / "a.png", b"new-content")
        output_dir = tmp_path / "out"
        self._write(output_dir / "images" / "a.png", b"old-content")

        doc = make_doc("# T\n\n![a](images/a.png)\n")
        result = ImageManager().copy_local_images(doc, source_dir, output_dir)

        assert result.renamed
        # original untouched, renamed copy has new content
        assert (output_dir / "images" / "a.png").read_bytes() == b"old-content"
        renamed_path = Path(result.renamed[0])
        assert renamed_path.name != "a.png"
        assert renamed_path.read_bytes() == b"new-content"

    def test_same_name_same_content_skipped_silently(self, tmp_path):
        source_dir = tmp_path / "src"
        self._write(source_dir / "images" / "a.png", b"same")
        output_dir = tmp_path / "out"
        self._write(output_dir / "images" / "a.png", b"same")

        doc = make_doc("# T\n\n![a](images/a.png)\n")
        result = ImageManager().copy_local_images(doc, source_dir, output_dir)
        assert result.renamed == []
        assert (output_dir / "images" / "a.png").read_bytes() == b"same"

    def test_missing_source_recorded_not_raised(self, tmp_path):
        doc = make_doc("# T\n\n![ghost](images/ghost.png)\n")
        result = ImageManager().copy_local_images(doc, tmp_path / "src", tmp_path / "out")
        assert result.missing == ["images/ghost.png"]
        assert result.copied == []

    def test_output_dir_created(self, tmp_path):
        source_dir = tmp_path / "src"
        self._write(source_dir / "x.png", b"x")
        doc = make_doc("# T\n\n![x](x.png)\n")
        output_dir = tmp_path / "fresh" / "out"
        ImageManager().copy_local_images(doc, source_dir, output_dir)
        assert (output_dir / "x.png").exists()
