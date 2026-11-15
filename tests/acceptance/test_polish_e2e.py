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
