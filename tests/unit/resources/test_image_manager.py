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

    def test_copy_uses_clean_filename(self, tmp_path):
        source_dir = tmp_path / "src"
        self._write(source_dir / "images" / "a.png", b"png-bytes-a")
        output_dir = tmp_path / "out"

        doc = make_doc("# T\n\n![a](images/a.png)\n")
        result = ImageManager().copy_local_images(doc, source_dir, output_dir)

        images = list((output_dir / "images").glob("a-*.png"))
        assert images and images[0].read_bytes() == b"png-bytes-a"
        assert result.missing == []
        # 文档引用被改写为干净路径(无空格)
        assert "images/a-" in doc.nodes[1].raw and ".png" in doc.nodes[1].raw

    def test_same_name_different_content_copies_with_hash(self, tmp_path):
        source_dir = tmp_path / "src"
        self._write(source_dir / "images" / "a.png", b"new-content")
        output_dir = tmp_path / "out"
        self._write(output_dir / "images" / "a.png", b"old-content")

        doc = make_doc("# T\n\n![a](images/a.png)\n")
        result = ImageManager().copy_local_images(doc, source_dir, output_dir)

        assert len(result.copied) == 1
        copied = result.copied[0][1]
        assert copied.name.startswith("a-") and copied.name.endswith(".png")
        assert copied.read_bytes() == b"new-content"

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

    def test_output_images_dir_created(self, tmp_path):
        source_dir = tmp_path / "src"
        self._write(source_dir / "x.png", b"x")
        doc = make_doc("# T\n\n![x](x.png)\n")
        output_dir = tmp_path / "fresh" / "out"
        ImageManager().copy_local_images(doc, source_dir, output_dir)
        images = list((output_dir / "images").glob("x-*.png"))
        assert images
