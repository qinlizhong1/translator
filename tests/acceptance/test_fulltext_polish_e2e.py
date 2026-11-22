"""Fulltext deep polish end-to-end: structure byte-passthrough, paragraph
merging, heading rewrite, number preservation, export integrity, resume."""

import pytest

from tech_article_translator.export import MarkdownExporter
from tech_article_translator.models import Article, ArticleAnalysis, compute_content_hash
from tech_article_translator.parsers import MarkdownParser
from tech_article_translator.polishing.polishing_task_manager import (
    PolishingTaskManager,
)
from tech_article_translator.providers.mock_provider import MockProvider
from tech_article_translator.storage.database import Database
from tech_article_translator.storage.repositories.node_repo import DocumentNodeRepository
from tech_article_translator.translation.terminology_manager import TerminologyManager

SOURCE = (
    "---\n"
    "title: test-doc\n"
    "---\n\n"
    "# 理解缓存\n\n"
    "缓存是一种技术。它让数据离处理器更近一些。\n\n"
    "```python\n"
    "x = cache.get(\"k\")\n"
    "```\n\n"
    "## 缓存行\n\n"
    "缓存行的大小是 64 字节。\n\n"
    "缓存行会一次性载入整行数据进入缓存。\n\n"
    "| 项目 | 数值 |\n"
    "|---|---|\n"
    "| L1 | 4 |\n\n"
    "$$L = f(s)$$\n\n"
    "![架构图](images/a.png)\n"
)

# H1/H2 各自开批:frontmatter 单独成批(无活节点,不调用),
# 引言批 = [h1, para1, ⟦B1⟧代码],"缓存行"批 = [h2, para2, para3, ⟦B1⟧表格, ⟦B2⟧公式, ⟦B3⟧图片]
SCRIPTED_OUTPUTS = [
    (
        "# 读懂缓存\n\n"
        "缓存是一种让数据离处理器更近的技术。\n\n"
        "⟦B1⟧\n"
    ),
    (
        "## 缓存行\n\n"
        "缓存行的大小是 64 字节,一次载入整行数据。\n\n"
        "⟦B1⟧\n\n"
        "⟦B2⟧\n\n"
        "⟦B3⟧\n"
    ),
]


class ScriptedFulltextProvider(MockProvider):
    def __init__(self):
        super().__init__()
        self.outputs = list(SCRIPTED_OUTPUTS)
        self.calls = 0  # 全文批调用数
        self.node_calls = 0  # 结构化节点补润色调用数

    async def complete(self, system, user, *, json_mode=True):
        if "【待润色章节全文】" not in user:
            # 结构化节点(表格)补润色:回显待润色段落
            self.node_calls += 1
            marker = "【待润色段落】\n"
            idx = user.find(marker)
            text = user[idx + len(marker):] if idx >= 0 else user
            end = text.find("请直接输出")
            return text[:end].strip() if end > 0 else text.strip()
        self.calls += 1
        return self.outputs.pop(0)


@pytest.fixture
async def db(tmp_path):
    database = Database(tmp_path / "fulltext-e2e.sqlite3")
    await database.connect()
    await database.migrate()
    yield database
    await database.close()


async def test_fulltext_polish_end_to_end(db, tmp_path):
    provider = ScriptedFulltextProvider()
    manager = PolishingTaskManager(
        provider=provider,
        db=db,
        terminology_manager=TerminologyManager(),
        provider_name="mock",
        model_name="mock",
        level="deep",
        mode="fulltext",
    )
    doc = MarkdownParser().parse(SOURCE)
    article = Article(
        id=f"p-{compute_content_hash(SOURCE)[:12]}",
        title="理解缓存",
        source_type="paste",
        original_content=SOURCE,
        original_content_hash=compute_content_hash(SOURCE),
    )

    result = await manager.start_polish(
        article, doc, analysis=ArticleAnalysis(article_title="理解缓存", summary="缓存")
    )

    assert result.failed_nodes == 0
    assert provider.calls == 2  # 引言批 + 缓存行批(frontmatter 无活节点不调用)
    assert provider.node_calls == 2  # 表格 + 图片 alt 补润色

    nodes = {n.node_id: n for n in doc.nodes}
    by_type = {}
    # 表格经逐段引擎补润色后也有译文(原始字节结构不变,内容同形回显)

    for n in doc.top_level_nodes:
        by_type.setdefault(n.node_type.value, []).append(n)

    # (a) 受保护内容字节不变,translated_content 保持 None
    code = by_type["code_block"][0]
    assert code.raw == "```python\nx = cache.get(\"k\")\n```\n"
    assert code.translated_content is None
    table = by_type["table"][0]
    assert "| L1 | 4 |" in table.raw
    assert table.translated_content is not None  # 结构化节点补润色
    math = by_type["math_block"][0]
    assert math.raw == "$$L = f(s)$$\n" and math.translated_content is None
    image = by_type["image"][0]
    assert "images/a.png" in image.raw
    assert image.translated_content is not None  # 图片 alt 补润色
    frontmatter = by_type["yaml_front_matter"][0]
    assert frontmatter.translated_content is None

    # (c) 标题层级不变、文字已重写
    headings = by_type["heading"]
    assert headings[0].translated_content == "# 读懂缓存\n"
    assert headings[1].translated_content == "## 缓存行\n"

    # (b) 两段碎段被合并:一段拿到合并文本,另一段被吸收为空
    section_paras = by_type["paragraph"][1:]  # 跳过引言段
    merged = "缓存行的大小是 64 字节,一次载入整行数据。\n"
    contents = [p.translated_content for p in section_paras]
    assert contents.count(merged) == 1
    assert "" in contents
    intro = by_type["paragraph"][0]
    assert intro.translated_content == "缓存是一种让数据离处理器更近的技术。\n"

    # (e) 非 relaxed 导出:integrity ok,受保护内容与译文齐全,原文不泄漏
    export_result = MarkdownExporter().export(doc, tmp_path / "out", filename="读懂缓存")
    assert export_result.md_path is not None
    assert export_result.integrity == "ok"
    text = export_result.md_path.read_text(encoding="utf-8")
    assert "x = cache.get(\"k\")" in text
    assert "| L1 | 4 |" in text
    assert "$$L = f(s)$$" in text
    assert "images/a.png" in text
    assert "一次性载入整行数据进入缓存" not in text  # 被合并段落原文不泄漏
    assert "一次载入整行数据" in text
    assert "64 字节" in text  # (d) 数字保持

    # (f) 续传:从库重载文档再跑,零 provider 消耗
    reloaded = await DocumentNodeRepository(db).load_document(article.id)
    assert reloaded is not None
    provider2 = ScriptedFulltextProvider()
    manager2 = PolishingTaskManager(
        provider=provider2,
        db=db,
        terminology_manager=TerminologyManager(),
        provider_name="mock",
        model_name="mock",
        mode="fulltext",
    )
    result2 = await manager2.start_polish(
        article, reloaded, analysis=ArticleAnalysis(article_title="t", summary="s")
    )
    assert provider2.calls == 0
    assert provider2.node_calls == 0
    assert result2.polished_nodes == 0
