import json
import zipfile
from dataclasses import dataclass
from pathlib import Path

from tech_article_translator.export.zip_exporter import ZipExporter


@dataclass
class FakeExportResult:
    md_path: Path | None
    report_path: Path
    stats: dict
    integrity: str


def build_package(out_dir: Path) -> FakeExportResult:
    out_dir.mkdir(parents=True)
    (out_dir / "article.zh-CN.md").write_text("# 译文\n", encoding="utf-8")
    (out_dir / "translation-report.json").write_text("{}", encoding="utf-8")
    (out_dir / "translation-glossary.md").write_text("|en|zh|", encoding="utf-8")
    return FakeExportResult(
        md_path=out_dir / "article.zh-CN.md",
        report_path=out_dir / "translation-report.json",
        stats={},
        integrity="ok",
    )


def test_pack_includes_all_files(tmp_path):
    out_dir = tmp_path / "pkg"
    result = build_package(out_dir)
    zip_path = ZipExporter().pack(result)
    assert zip_path is not None and zip_path.exists()
    with zipfile.ZipFile(zip_path) as zf:
        names = set(zf.namelist())
    assert "article.zh-CN.md" in names
    assert "translation-report.json" in names
    assert "translation-glossary.md" in names


def test_pack_custom_path(tmp_path):
    out_dir = tmp_path / "pkg2"
    result = build_package(out_dir)
    target = tmp_path / "custom.zip"
    assert ZipExporter().pack(result, zip_path=target) == target


def test_integrity_failure_refuses(tmp_path):
    out_dir = tmp_path / "pkg3"
    result = build_package(out_dir)
    result.md_path = None
    assert ZipExporter().pack(result) is None
    assert not (out_dir.parent / "article.zip").exists()
