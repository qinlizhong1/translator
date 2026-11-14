# 翻译流水线

```
输入(md 文本 / html→BS4 转换 / URL→NetGuard+Trafilatura)
→ frontmatter 分离 → markdown-it(gfm-like + footnote + dollarmath)
→ 节点树(唯一 ID、顶层 [行号区间)、章节、可译标记)
→ InlineProtector:行内代码/公式/URL/脚注/HTML → ⟦Pn⟧
→ ArticleAnalyzer:短文单次 / 长文章节分批 + 合并(ArticleAnalysis + 术语建议)
→ TerminologyManager:按 chunk 文本检索相关术语快照(文章>领域>全局)
→ Chunker:章节>标题>段落边界;token 预算(ASCII/4+非ASCII);超长段落按句切 #s 段
→ TranslationEngine(逐 chunk):
    PromptManager(15 条规则逐字 + 风格 + 占位符规则 + JSON 契约)
    → Provider(factory:openai/deepseek/glm/mock;RateLimiter)
    → response_parser(修复阶梯:直解/剥围栏/截取/去尾逗马;缺失如实记录)
    → InlineProtector.restore 校验占位符(损坏即重试,最终失败回滚半成品)
    → codec 写回:TableCodec(逐格)、ListCodec(标记保留)、QuoteCodec(前缀重建)
→ TaskManager:on_chunk_done 即时落盘(SQLite)
→ Reassembler:按行号区间回写;未翻译字节级还原
→ QualityChecker(结构/图片/链接/表格) + TerminologyChecker + SemanticChecker(仅建议)
→ MarkdownExporter(article.zh-CN.md + report;质量 fail 阻断)/ ZipExporter
```

## 保真不变量
- 受保护节点(代码/公式/Mermaid/HTML/frontmatter)最终内容=原始字节。
- 占位符还原校验 missing/altered;失败重试,重试耗尽该分段 FAILED 且不残留半改内容。
- 人工编辑节点(is_manually_edited)永不被引擎/重译覆盖。
