"""Polishing feature acceptance tests (mock provider)."""

from tech_article_translator.main import main

CHINESE_ARTICLE = """# CPU 缓存的工作原理

CPU 缓存行的大小通常为 64 字节。当 CPU 读取数据的时候,如果缓存命中的话,延迟为 4 纳秒。

## 缓存层级

L1 缓存是最快的一层,但它的容量也是最小的。L2 缓存比 L1 要慢一些,但容量更大。

```python
cache_line = memory[addr:addr+64]
```

| 层级 | 容量 | 延迟 |
|---|---|---|
| L1 | 32KB | 1ns |
| L2 | 256KB | 4ns |
"""


class TestPolishCLI:
    def test_polish_standard_level(self, tmp_path):
        source = tmp_path / "article.md"
        source.write_text(CHINESE_ARTICLE, encoding="utf-8")
        out = tmp_path / "polished"
        code = main([
            "polish", str(source), "-o", str(out),
            "--mock", "--level", "standard",
        ])
        assert code == 0
        md_files = list(out.glob("*.md"))
        assert md_files
        content = md_files[0].read_text(encoding="utf-8")
        # 结构保真
        assert "# CPU 缓存" in content
        assert "## 缓存层级" in content
        assert "cache_line = memory" in content
        assert "| 层级 | 容量 | 延迟 |" in content or "| 层级" in content
        # 数字保真
        assert "64" in content
        assert "4" in content

    def test_polish_light_level(self, tmp_path):
        source = tmp_path / "article.md"
        source.write_text(CHINESE_ARTICLE, encoding="utf-8")
        out = tmp_path / "polished"
        code = main([
            "polish", str(source), "-o", str(out),
            "--mock", "--level", "light",
        ])
        assert code == 0

    def test_polish_deep_level(self, tmp_path):
        source = tmp_path / "article.md"
        source.write_text(CHINESE_ARTICLE, encoding="utf-8")
        out = tmp_path / "polished"
        code = main([
            "polish", str(source), "-o", str(out),
            "--mock", "--level", "deep",
        ])
        assert code == 0


def test_polish_copies_local_images(tmp_path):
    (tmp_path / "images").mkdir()
    (tmp_path / "images" / "a.png").write_bytes(b"png-bytes-cli")
    source = tmp_path / "img-article.md"
    source.write_text(
        "# 图片润色测试\n\n这一段正文内容用于润色流程。\n\n![示意图](images/a.png)\n",
        encoding="utf-8",
    )
    out = tmp_path / "polished-img"
    code = main(["polish", str(source), "-o", str(out), "--mock"])
    assert code == 0
    copied = list((out / "images").glob("a-*.png"))
    assert copied, "CLI 润色应把本地图片复制进输出目录"
    md_files = list(out.glob("*.md"))
    content = md_files[0].read_text(encoding="utf-8")
    assert "images/a-" in content  # 引用改写为干净路径
